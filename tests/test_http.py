"""The wire format: every encoding that bot libraries use."""

from __future__ import annotations

import http.client
import threading
import time

import pytest


@pytest.fixture
def post(tg):
    def post(body, headers, path="sendMessage"):
        connection = http.client.HTTPConnection("127.0.0.1", tg._server.server_port, timeout=10)
        connection.request("POST", f"/bot{tg.token}/{path}", body, headers)
        response = connection.getresponse()
        data = response.read().decode()
        connection.close()
        return response.status, data

    return post


def multipart(*parts):
    body = b"".join(b"--XX\r\n" + head + b"\r\n\r\n" + data + b"\r\n" for head, data in parts)
    return body + b"--XX--\r\n"


def test_form(tg, alice, post):
    body = f"chat_id={alice.id}&text=a%26b+%D1%8F"
    status, _ = post(body, {"Content-Type": "application/x-www-form-urlencoded"})
    assert status == 200
    assert alice.expect().text == "a&b я"


@pytest.mark.parametrize("chunked", [False, True])
def test_multipart(tg, alice, post, chunked):
    content = b"\r\n--XY\r\n\x00\xff--XX"  # looks like a boundary, but is not
    name = 'filename="отчёт \\"1\\".txt"'.encode()
    body = multipart(
        (b'Content-Disposition: form-data; name="chat_id"', str(alice.id).encode()),
        (b'Content-Disposition: form-data; name="document"; ' + name, content),
    )
    chunks = iter([body[:40], body[40:]]) if chunked else body
    status, _ = post(chunks, {"Content-Type": "multipart/form-data; boundary=XX"}, "sendDocument")
    assert status == 200
    file = alice.expect(kind="document").file
    assert file.name == 'отчёт "1".txt'
    assert file.data == content


def test_get_with_query(tg, alice):
    connection = http.client.HTTPConnection("127.0.0.1", tg._server.server_port, timeout=10)
    connection.request("GET", f"/bot{tg.token}/sendMessage?chat_id={alice.id}&text=hi")
    assert connection.getresponse().status == 200
    alice.expect("hi")


def test_download(tg, api, alice):
    sent = alice.send_document(b"data", "a.txt")
    path = api("getFile", file_id=sent.file.file_id)["file_path"]
    assert path.startswith("documents/file_")
    connection = http.client.HTTPConnection("127.0.0.1", tg._server.server_port, timeout=10)
    connection.request("GET", f"/file/bot{tg.token}/{path}")
    assert connection.getresponse().read() == b"data"
    connection.request("GET", f"/file/bot{tg.token}/documents/none.txt")
    assert connection.getresponse().status == 404


def test_too_large_upload(tg, post):
    tg.allow_error("Request Entity Too Large")
    headers = {"Content-Type": "multipart/form-data; boundary=XX", "Content-Length": "60000000"}
    status, _ = post(b"", headers, "sendDocument")
    assert status == 413


def test_long_polling_wakes_up_at_once(tg, api, alice):
    result = []
    thread = threading.Thread(target=lambda: result.extend(api("getUpdates", timeout=30)))
    thread.start()
    time.sleep(0.2)
    begin = time.monotonic()
    alice.send("hi")
    thread.join(5)
    assert time.monotonic() - begin < 1
    assert result[0]["message"]["text"] == "hi"


def test_second_poller_stops_the_first(tg, api):
    tg.allow_error("Conflict")
    result = []
    thread = threading.Thread(target=lambda: result.append(api("getUpdates", timeout=30)))
    thread.start()
    time.sleep(0.2)
    api("getUpdates")
    thread.join(5)
    assert result[0].code == 409
    assert "only one bot instance is running" in result[0].text
