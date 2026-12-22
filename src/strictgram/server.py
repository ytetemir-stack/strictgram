"""The HTTP side: request parsing, long polling and file downloads."""

from __future__ import annotations

import json
import re
import socket
import sys
import time
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

from .errors import ApiError
from .methods import Methods, Params, Unsupported
from .state import State

MAX_BODY = 50 << 20

_PATH = re.compile(r"/bot([^/]+)/([A-Za-z]+)/?")
_FILE_PATH = re.compile(r"/file/bot([^/]+)/(.+)")


def _parse_header(line: str) -> tuple[str, dict[str, str]]:
    message = Message()
    message["Content-Type"] = line
    params = message.get_params(failobj=[], unquote=True)
    return params[0][0].lower() if params else "", {key.lower(): value for key, value in params[1:]}


def _disposition(line: str) -> dict[str, str]:
    """Parse Content-Disposition. File names arrive as raw UTF-8 or as filename*=."""
    fields = {}
    for key, quoted, plain in re.findall(r';\s*([\w*]+)=(?:"((?:[^"\\]|\\.)*)"|([^;]*))', line):
        fields[key.lower()] = re.sub(r"\\(.)", r"\1", quoted) or plain.strip()
    if "filename*" in fields:
        fields["filename"] = unquote(fields["filename*"].rpartition("''")[2])
    elif "%" in fields.get("filename", ""):
        fields["filename"] = unquote(fields["filename"])
    return fields


def parse_multipart(
    body: bytes, boundary: str
) -> tuple[dict[str, str], dict[str, tuple[str, str, bytes]]]:
    """Split a multipart/form-data body into text values and files."""
    values: dict[str, str] = {}
    files: dict[str, tuple[str, str, bytes]] = {}
    delimiter = b"\r\n--" + boundary.encode()
    for part in (b"\r\n" + body).split(delimiter)[1:]:
        if part.startswith(b"--"):
            break
        head, _, content = part.partition(b"\r\n\r\n")
        headers = {}
        for line in head.decode("utf-8", "replace").split("\r\n"):
            name, _, value = line.partition(":")
            headers[name.strip().lower()] = value.strip()
        fields = _disposition(headers.get("content-disposition", ""))
        name = fields.get("name", "")
        if "filename" in fields:
            mime = headers.get("content-type", "").partition(";")[0]
            files[name] = (fields["filename"], mime, content)
        else:
            values[name] = content.decode("utf-8", "replace")
    return values, files


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: Server

    def setup(self) -> None:
        super().setup()
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def log_message(self, format: str, *args: Any) -> None:
        """Keep the test output clean."""

    def do_GET(self) -> None:
        self._handle()

    def do_POST(self) -> None:
        self._handle()

    def _read_body(self) -> bytes:
        if "chunked" not in self.headers.get("Transfer-Encoding", "").lower():
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                raise ApiError(413, "Request Entity Too Large")
            return self.rfile.read(length)
        chunks = []
        total = 0
        while size := int(self.rfile.readline().partition(b";")[0], 16):
            total += size
            if total > MAX_BODY:
                raise ApiError(413, "Request Entity Too Large")
            chunks.append(self.rfile.read(size))
            self.rfile.readline()
        while self.rfile.readline().strip():
            pass  # trailers
        return b"".join(chunks)

    def _read_params(self, query: str) -> Params:
        body = self._read_body()
        values = dict(parse_qsl(query, keep_blank_values=True))
        files: dict[str, tuple[str, str, bytes]] = {}
        content_type, options = _parse_header(self.headers.get("Content-Type", ""))
        if content_type == "multipart/form-data":
            fields, files = parse_multipart(body, options.get("boundary", ""))
            values.update(fields)
        elif content_type == "application/json" and body:
            try:
                data = json.loads(body)
            except ValueError:
                raise ApiError(400, "Bad Request: can't parse JSON body") from None
            for key, value in data.items():
                if value is not None:
                    values[key] = value if isinstance(value, str) else json.dumps(value)
        elif content_type == "application/x-www-form-urlencoded":
            values.update(parse_qsl(body.decode("utf-8", "replace"), keep_blank_values=True))
        return Params(values, files)

    def _handle(self) -> None:
        url = urlsplit(self.path)
        try:
            params = self._read_params(url.query)
        except ApiError as error:
            self.close_connection = True  # the rest of the body was not read
            self.server.report(url.path.rpartition("/")[2], Params({}, {}), error)
            self._reply_error(error)
            return
        path = unquote(url.path)
        if match := _FILE_PATH.fullmatch(path):
            self._send_file(match[1], match[2])
        elif match := _PATH.fullmatch(path):
            try:
                result = self.server.call(match[1], match[2], params)
            except ApiError as error:
                self._reply_error(error)
            else:
                self._reply(200, {"ok": True, "result": result})
        else:
            self._reply_error(ApiError(404, "Not Found"))

    def _send_file(self, token: str, path: str) -> None:
        state = self.server.state
        with state.lock:
            file = next((file for file in state.files.values() if file.path == path), None)
        if token != state.token or file is None:
            self._reply_error(ApiError(404, "Not Found"))
            return
        self._write(200, "application/octet-stream", file.data)

    def _reply_error(self, error: ApiError) -> None:
        body = {"ok": False, "error_code": error.code, "description": error.description}
        if error.retry_after is not None:
            body["parameters"] = {"retry_after": error.retry_after}
        self._reply(error.code, body)

    def _reply(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body, ensure_ascii=False).encode()
        self._write(status, "application/json", data)

    def _write(self, status: int, content_type: str, data: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Server(ThreadingHTTPServer):
    """Serves one bot on a free local port."""

    daemon_threads = True
    block_on_close = False

    def __init__(self, state: State, port: int = 0) -> None:
        super().__init__(("127.0.0.1", port), _Handler)
        self.state = state
        self.methods = Methods(state)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}"

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A bot that is killed in the middle of a request is not an error."""
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)

    def call(self, token: str, method: str, params: Params) -> Any:
        state = self.state
        if token != state.token:
            error = ApiError(401, "Unauthorized")
            if ":" not in token or not token.partition(":")[0].isdigit():
                error = ApiError(401, "Unauthorized: invalid token specified")
            self.report(method, params, error)
            raise error
        with state.lock:
            if method.lower() != "getupdates":
                state.calls.append((method, dict(params.values)))
                state.last_call = time.monotonic()
            try:
                for fault in state.faults:
                    if fault.times > 0 and fault.method.lower() in ("*", method.lower()):
                        fault.times -= 1
                        raise fault.error
                return self.methods._call(method, params)
            except ApiError as error:
                self.report(method, params, error)
                raise

    def report(self, method: str, params: Params, error: ApiError) -> None:
        """Remember an error, so that the test sees it even if the bot hides it."""
        state = self.state
        with state.lock:
            injected = any(fault.error is error for fault in state.faults)
            chat_id = params.number("chat_id")
            query = state.callbacks.get(params.text("callback_query_id"))
            if query is not None:
                chat_id = query["chat_id"]
            state.record(
                "error",
                chat_id,
                {
                    "method": method,
                    "code": error.code,
                    "description": error.description,
                    "params": dict(params.values),
                    "injected": injected,
                    "unsupported": isinstance(error, Unsupported),
                },
            )
