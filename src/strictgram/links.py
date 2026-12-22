"""URL checks, ported from TDLib (LinkManager.cpp and HttpUrl.cpp).

Telegram silently drops links it considers invalid and rejects buttons that carry
them, so tests need the same idea of what a valid URL is.
"""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass

_HEX = "0123456789abcdefABCDEF"
_ALLOWED = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-_!$,~*'();&+=")
_TG_HOST = re.compile(r"[A-Za-z0-9_-]*")


class LinkError(ValueError):
    """The URL is not acceptable to Telegram."""


@dataclass
class _Url:
    protocol: str
    explicit_protocol: bool
    userinfo: str
    host: str
    ipv6: bool
    port: int
    query: str

    def __str__(self) -> str:
        userinfo = f"{self.userinfo}@" if self.userinfo else ""
        port = f":{self.port}" if self.port else ""
        return f"{self.protocol}://{userinfo}{self.host}{port}{self.query}"


def _check_part(part: str, name: str, allow_colon: bool) -> None:
    i = 0
    while i < len(part):
        char = part[i]
        if char in _ALLOWED or (allow_colon and char == ":") or ord(char) >= 128:
            i += 1
        elif char == "%":
            digits = part[i + 1 : i + 3]
            if len(digits) != 2 or any(digit not in _HEX for digit in digits):
                raise LinkError(f"Wrong percent-encoded symbol in URL {name}")
            i += 3
        else:
            raise LinkError(f"Disallowed character in URL {name}")


def _parse_url(url: str) -> _Url:
    head = re.match(r"[^:/?#@\[\]]*", url)
    assert head is not None
    protocol = "http"
    explicit = url.startswith("://", head.end())
    if explicit:
        protocol = head.group().lower()
        if protocol not in ("http", "https"):
            raise LinkError("Unsupported URL protocol")
        url = url[head.end() + 3 :]
    split = re.search(r"[/?#]", url)
    authority, query = (url[: split.start()], url[split.start() :]) if split else (url, "")

    port = 0
    host_part = authority
    # The port follows the last ':' that is not inside "[...]" or before '@'.
    colon = max(authority.rfind(":"), authority.rfind("]"), authority.rfind("@"))
    if colon > 0 and authority[colon] == ":":
        host_part, port_text = authority[:colon], authority[colon + 1 :]
        if not re.fullmatch(r"[0-9]+", port_text) or not 0 < int(port_text) <= 65535:
            raise LinkError("Wrong port number specified in the URL")
        port = int(port_text)

    userinfo, _, host = host_part.rpartition("@")
    ipv6 = host.startswith("[") and host.endswith("]")
    if ipv6:
        try:
            ipaddress.IPv6Address(host[1:-1])
        except ValueError:
            raise LinkError("Wrong IPv6 address specified in the URL") from None
    if not host:
        raise LinkError("URL host is empty")
    if host == ".":
        raise LinkError("Host is invalid")

    query = query.rstrip(" \t\r\n\0\v") or "/"
    if query[0] != "/":
        query = "/" + query
    query = "".join(f"%{ord(char):02X}" if ord(char) <= 0x20 else char for char in query)

    host = "".join(char.lower() if char.isascii() else char for char in host)
    if not ipv6:
        _check_part(host, "host", False)
        _check_part(userinfo, "userinfo", True)
    return _Url(protocol, explicit, userinfo, host, ipv6, port, query)


def check_link(link: str) -> str:
    """Return the normalized URL, or raise LinkError with Telegram's explanation."""
    scheme = re.match(r"(tg|ton|tonsite):(//)?", link, re.IGNORECASE)
    kind = scheme.group(1).lower() if scheme else ""
    url = _parse_url(link[scheme.end() :] if scheme else link)
    if kind == "tonsite" and url.explicit_protocol:
        raise LinkError("Wrong TON Site URL")
    if kind in ("tg", "ton"):
        if url.explicit_protocol or url.userinfo or url.port or url.ipv6:
            raise LinkError(f"Wrong {kind} URL")
        if not _TG_HOST.fullmatch(url.host):
            raise LinkError("Unallowed characters in URL host")
        query = url.query[1:] if url.query.startswith("/?") else url.query
        return f"{kind}://{url.host}{query}"
    if "." not in url.host and not url.ipv6:
        raise LinkError("Wrong TON Site URL" if kind else "Wrong HTTP URL")
    return f"tonsite://{str(url)[7:]}" if kind else str(url)


def checked_link(link: str) -> str:
    """Return the normalized URL, or an empty string if Telegram would drop it."""
    try:
        return check_link(link)
    except LinkError:
        return ""


def tg_params(url: str, host: str) -> dict[str, str] | None:
    """Parse the query of tg://<host>?a=b, or return None for any other URL."""
    match = re.fullmatch(rf"tg:(?://)?{host}/?\?([^#]*)(?:#.*)?", url, re.IGNORECASE | re.DOTALL)
    if match is None:
        return None
    params: dict[str, str] = {}
    for item in match.group(1).split("&"):
        key, _, value = item.partition("=")
        params.setdefault(key, value)
    return params


def link_user_id(url: str) -> int:
    """Return the user id of a tg://user?id=... mention link, or 0."""
    value = (tg_params(url, "user") or {}).get("id", "")
    return int(value) if re.fullmatch(r"0|[1-9][0-9]{0,18}", value) else 0
