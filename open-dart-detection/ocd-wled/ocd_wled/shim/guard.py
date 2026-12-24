"""Refuse a request whose Host is not local, whose Origin does not match Host,
or whose body is over the cap.

A browser can send a mutating request to another origin. The Host check blocks a
DNS-rebinding page. An Origin header on a mutating request or a websocket
handshake must match Host. GET /win changes state (WLED compatibility): a
cross-site fetch is refused, and an Origin that does not match Host is refused.
WLED apps and curl send neither header, so they keep working.
"""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

BODY_LIMIT = 256 * 1024
_MUTATING = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_LOCAL_SUFFIXES = (".local", ".lan", ".home", ".home.arpa", ".internal", ".localdomain")
_LABEL_RX = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_CGNAT = ipaddress.ip_network("100.64.0.0/10")
_BAD_HOST = b'{"detail":"Invalid Host header"}'
_BAD_ORIGIN = b'{"detail":"Cross-origin request refused"}'
_TOO_LARGE = b'{"detail":"Request body too large","code":"too_large"}'


def _headers(scope: dict) -> dict:
    out: dict = {}
    for key, value in scope.get("headers") or []:
        name = key.decode("latin1").lower()
        if name not in out:
            out[name] = value.decode("latin1")
    return out


def _parse_host(raw: str) -> tuple[str, int | None] | None:
    s = (raw or "").strip()
    if not s or any(ch.isspace() or ch in "/@\\?" for ch in s):
        return None
    port: int | None = None
    if s.startswith("["):
        end = s.find("]")
        if end < 0:
            return None
        host = s[1:end]
        rest = s[end + 1:]
        if rest:
            if not rest.startswith(":") or not rest[1:].isdigit():
                return None
            port = int(rest[1:])
    elif ":" in s:
        if s.count(":") != 1:
            return None
        host, port_s = s.split(":", 1)
        if not port_s.isdigit():
            return None
        port = int(port_s)
    else:
        host = s
    if port is not None and not (1 <= port <= 65535):
        return None
    host = host.lower().rstrip(".")
    if not host:
        return None
    return host, port


def _labels_valid(host: str) -> bool:
    parts = host.split(".")
    return bool(parts) and all(_LABEL_RX.match(part) is not None for part in parts)


def host_allowed(raw_host: str) -> bool:
    """True when Host is a local/private IP, a single-label name, or a local suffix."""
    parsed = _parse_host(raw_host)
    if parsed is None:
        return False
    host, _port = parsed
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if ip.is_loopback or ip.is_private or ip.is_link_local:
            return True
        return ip.version == 4 and ip in _CGNAT
    if "." not in host:
        return _LABEL_RX.match(host) is not None
    if any(host.endswith(sfx) for sfx in _LOCAL_SUFFIXES):
        return _labels_valid(host)
    return False


def origin_allowed(raw_origin: str, raw_host: str) -> bool:
    """True when an Origin header matches the request's Host header."""
    s = (raw_origin or "").strip()
    if not s or s.lower() == "null":
        return False
    try:
        parts = urlsplit(s)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return False
    if parts.path not in ("", "/") or parts.query or parts.fragment or parts.username or parts.password:
        return False
    orig = _parse_host(parts.netloc)
    req = _parse_host(raw_host)
    if orig is None or req is None:
        return False
    orig_host, orig_port = orig
    req_host, req_port = req
    if orig_host != req_host:
        return False
    eff_orig_port = orig_port if orig_port is not None else (443 if parts.scheme == "https" else 80)
    if req_port is not None:
        return eff_orig_port == req_port
    return eff_orig_port in (80, 443)


async def _json_error(send, status: int, body: bytes) -> None:
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
        ],
    })
    await send({"type": "http.response.body", "body": body})


async def _read_capped(receive, limit: int) -> tuple[list[dict] | None, bool]:
    chunks: list[dict] = []
    total = 0
    while True:
        message = await receive()
        if message.get("type") == "http.disconnect":
            return None, False
        body = message.get("body") or b""
        total += len(body)
        if total > limit:
            return None, True
        more = bool(message.get("more_body"))
        chunks.append({"type": "http.request", "body": body, "more_body": more})
        if not more:
            return chunks, False


def _replay(chunks: list[dict], receive):
    pending = list(chunks)

    async def replay():
        if pending:
            return pending.pop(0)
        return await receive()

    return replay


async def _refuse_websocket(receive, send) -> None:
    try:
        await receive()
    except Exception:
        pass
    await send({"type": "websocket.close", "code": 1008})


class RequestGuard:
    """ASGI wrapper: Host on every request, Origin on writes and websockets, body cap."""

    def __init__(self, app):
        self.app = app

    def __getattr__(self, name):
        return getattr(self.app, name)

    async def __call__(self, scope, receive, send):
        kind = scope.get("type")
        if kind == "websocket":
            headers = _headers(scope)
            if "host" not in headers or not host_allowed(headers["host"]):
                await _refuse_websocket(receive, send)
                return
            if "origin" in headers and not origin_allowed(headers["origin"], headers.get("host", "")):
                await _refuse_websocket(receive, send)
                return
            await self.app(scope, receive, send)
            return
        if kind != "http":
            await self.app(scope, receive, send)
            return
        headers = _headers(scope)
        if "host" not in headers or not host_allowed(headers["host"]):
            await _json_error(send, 400, _BAD_HOST)
            return
        raw_len = headers.get("content-length")
        if raw_len is not None:
            try:
                declared = int(raw_len)
            except (TypeError, ValueError):
                declared = None
            if declared is not None and declared > BODY_LIMIT:
                await _json_error(send, 413, _TOO_LARGE)
                return
        method = scope.get("method", "")
        path = scope.get("path") or ""
        if path == "/win" or path.rstrip("/") == "/win":
            site = (headers.get("sec-fetch-site") or "").strip().lower()
            if site == "cross-site":
                await _json_error(send, 403, _BAD_ORIGIN)
                return
            if "origin" in headers and not origin_allowed(headers["origin"], headers.get("host", "")):
                await _json_error(send, 403, _BAD_ORIGIN)
                return
        if method in _MUTATING and "origin" in headers:
            if not origin_allowed(headers["origin"], headers.get("host", "")):
                await _json_error(send, 403, _BAD_ORIGIN)
                return
        chunks, over = await _read_capped(receive, BODY_LIMIT)
        if over:
            await _json_error(send, 413, _TOO_LARGE)
            return
        if chunks is None:
            return
        await self.app(scope, _replay(chunks, receive), send)
