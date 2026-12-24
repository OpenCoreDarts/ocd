"""State-changing requests must not be a cross-site form or a DNS-rebound page.

A browser can POST text/plain, urlencoded, or multipart to another origin
without a CORS preflight. application/json cannot, and neither can a custom
header. Every POST, PUT, PATCH and DELETE therefore requires
Content-Type: application/json. A charset parameter is accepted.

In addition, every HTTP request must carry a Host header that names a
local/private address or local hostname (or an entry in DT_ALLOWED_HOSTS),
blocking DNS-rebinding pages on the LAN. A request with no Host header is
refused. Any Origin header sent on a mutating request must match the request Host.

A websocket handshake gets the same Host check, and the Origin check when an
Origin header is present.

Every request body is capped. A Content-Length over the route's limit is refused
before the body is read. A streamed body is counted and cut off at the limit.
The default limit is 1 MiB. A few routes that carry a photo, a voice note, or an
archive have a named larger limit.

POST /identity/archive/import is the one raw body. It requires X-OCD-Player,
which a form cannot set, instead of a JSON content type.
"""
from __future__ import annotations

import ipaddress
import os
import re
from collections.abc import Iterable
from urllib.parse import urlsplit

ARCHIVE_IMPORT = "/identity/archive/import"
BODY_DEFAULT = 1 * 1024 * 1024
# /identity/scan accepts an 8_000_000-character photo plus the JSON around it.
BODY_SCAN = 8_000_000 + 65_536
# /guest/answer-scan accepts a 16_000_000-character photo plus the JSON around it.
BODY_ANSWER_SCAN = 16_000_000 + 4096
# Archive import keeps its own 32 MiB streaming cap; the guard uses the same ceiling.
BODY_ARCHIVE = 32 * 1024 * 1024
# A feedback note may carry a screen PNG and a voice clip of up to 2 MiB.
BODY_FEEDBACK = 12 * 1024 * 1024
_BODY_LIMITS = {
    "/identity/scan": BODY_SCAN,
    "/guest/answer-scan": BODY_ANSWER_SCAN,
    ARCHIVE_IMPORT: BODY_ARCHIVE,
    "/feedback": BODY_FEEDBACK,
}
_MUTATING = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_LOCAL_SUFFIXES = (".local", ".lan", ".home", ".home.arpa", ".internal", ".localdomain")
_LABEL_RX = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_CGNAT = ipaddress.ip_network("100.64.0.0/10")
_TOO_LARGE = b'{"detail":"Request body too large","code":"too_large"}'
_ARCHIVE_TOO_LARGE = b'{"detail":"archive too large","code":"archive_too_large"}'


def _too_large_body(path: str) -> bytes:
    if path == ARCHIVE_IMPORT:
        return _ARCHIVE_TOO_LARGE
    return _TOO_LARGE


def body_limit(path: str) -> int:
    """The largest body this path may send."""
    return _BODY_LIMITS.get(path, BODY_DEFAULT)


def _media_type(value: str) -> str:
    return (value or "").split(";", 1)[0].strip().lower()


def _headers(scope: dict) -> dict:
    out: dict = {}
    for key, value in scope.get("headers") or []:
        name = key.decode("latin1").lower()
        if name not in out:
            out[name] = value.decode("latin1")
    return out


def host_and_port(raw: str, default_port: str) -> tuple[str, str]:
    """Split a Host header into the name a URL uses and a port.

    An IPv6 literal keeps its brackets: `[fd00::1]:8788` → (`[fd00::1]`, `8788`).
    """
    s = (raw or "").strip()
    port = str(default_port)
    if s.startswith("["):
        end = s.find("]")
        if end > 0:
            name = s[:end + 1]
            rest = s[end + 1:]
            if rest.startswith(":") and rest[1:]:
                port = rest[1:]
            return name, port
    if s.count(":") == 1:
        name, maybe = s.split(":", 1)
        return name, maybe or port
    return s, port


def _parse_host(raw: str) -> tuple[str, int | None] | None:
    """Parse an HTTP Host / Origin authority into (lower_host, port_or_None)."""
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


def _extra_allowed_hosts() -> tuple[str, ...]:
    raw = os.environ.get("DT_ALLOWED_HOSTS", "")
    if not raw.strip():
        return ()
    return tuple(p.strip().lower().rstrip(".") for p in raw.split(",") if p.strip())


def _labels_valid(host: str) -> bool:
    parts = host.split(".")
    return bool(parts) and all(_LABEL_RX.match(part) is not None for part in parts)


def host_allowed(raw_host: str, *, extra_hosts: Iterable[str] | None = None) -> bool:
    """True when Host is a local/private IP, single-label/local hostname, or listed in DT_ALLOWED_HOSTS."""
    parsed = _parse_host(raw_host)
    if parsed is None:
        return False
    host, _port = parsed
    extras = tuple(extra_hosts) if extra_hosts is not None else _extra_allowed_hosts()
    for pat in extras:
        p = pat.strip().lower().rstrip(".")
        if not p:
            continue
        if p == host:
            return True
        if p.startswith("*.") and host.endswith(p[1:]) and len(host) > len(p) - 1:
            return True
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


def _large_route_refusal(scope: dict, path: str, headers: dict):
    """Admin precheck for a large-limit route, before the body is read.

    Archive import and feedback ask for an admin on a PIN board. Answer-scan stays
    open; its header check is the JSON content type, already done. A guard with no
    app (a unit call) has no admins store and leaves the route to the handler.
    """
    action = {ARCHIVE_IMPORT: "backup_restore", "/feedback": "feedback_send"}.get(path)
    if action is None:
        return None
    app = scope.get("app")
    ctx = getattr(getattr(app, "state", None), "ctx", None)
    if ctx is None or getattr(ctx, "admins", None) is None:
        return None
    from starlette.requests import Request
    from trainer.admins import AdminRefusal, require_admin
    if path == ARCHIVE_IMPORT and (headers.get("x-ocd-words") or "").strip():
        action = "identity_import"
    try:
        require_admin(Request(scope), ctx, action)
    except AdminRefusal as exc:
        return exc.response
    return None


def allows(method: str, path: str, headers: dict) -> bool:
    if method not in _MUTATING:
        return True
    ctype = _media_type(headers.get("content-type", ""))
    if path == ARCHIVE_IMPORT:
        if ctype == "application/json":
            return True
        return bool((headers.get("x-ocd-player") or "").strip())
    return ctype == "application/json"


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
    """Buffer the body up to `limit`. (None, True) when it is over the limit.
    (None, False) when the client disconnected before the body ended."""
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


def _with_frame_headers(headers):
    """Add anti-framing headers. If a CSP is already present, add the directive."""
    out = list(headers or [])
    names = {k.lower() for k, _v in out}
    if b"x-frame-options" not in names:
        out.append((b"x-frame-options", b"DENY"))
    csp_idx = None
    for i, (k, v) in enumerate(out):
        if k.lower() == b"content-security-policy":
            csp_idx = i
            break
    if csp_idx is None:
        out.append((b"content-security-policy", b"frame-ancestors 'none'"))
    else:
        k, v = out[csp_idx]
        text = v.decode("latin1")
        if "frame-ancestors" not in text:
            out[csp_idx] = (k, (text.rstrip("; ") + "; frame-ancestors 'none'").encode("latin1"))
    return out


class FrameGuard:
    """Every HTTP response refuses to be framed."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        async def send_framed(message):
            if message.get("type") == "http.response.start":
                message = dict(message)
                message["headers"] = _with_frame_headers(message.get("headers"))
            await send(message)

        await self.app(scope, receive, send_framed)


class JsonBodyGuard:
    def __init__(self, app):
        self.app = app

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
            await _json_error(send, 400, b'{"detail":"Invalid Host header"}')
            return
        path = scope.get("path", "")
        limit = body_limit(path)
        raw_len = headers.get("content-length")
        if raw_len is not None:
            try:
                declared = int(raw_len)
            except (TypeError, ValueError):
                declared = None
            if declared is not None and declared > limit:
                await _json_error(send, 413, _too_large_body(path))
                return
        method = scope.get("method", "")
        if method in _MUTATING and "origin" in headers:
            if not origin_allowed(headers["origin"], headers.get("host", "")):
                await _json_error(send, 403, b'{"detail":"Cross-origin request refused"}')
                return
        if not allows(method, path, headers):
            await _json_error(send, 415, b'{"detail":"Content-Type must be application/json"}')
            return
        refused = _large_route_refusal(scope, path, headers)
        if refused is not None:
            await refused(scope, receive, send)
            return
        chunks, over = await _read_capped(receive, limit)
        if over:
            await _json_error(send, 413, _too_large_body(path))
            return
        if chunks is None:
            return
        await self.app(scope, _replay(chunks, receive), send)
