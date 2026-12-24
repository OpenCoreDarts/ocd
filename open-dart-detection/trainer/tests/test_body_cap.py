"""The trainer refuses a body over the route's limit before the handler reads it."""
import asyncio
import json

from fastapi.testclient import TestClient

from trainer.json_body import BODY_DEFAULT, JsonBodyGuard, body_limit
from trainer.server import create_app
from trainer.tests.test_every_player_an_id import _ClaimSub
from trainer.tests.test_identity_endpoints import _frames


def _app(tmp_path):
    return create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                      submitter=_ClaimSub(), telemetry_start=False, rig_id="seat-n1")


def test_default_limit_is_one_mebibyte():
    assert BODY_DEFAULT == 1 * 1024 * 1024
    assert body_limit("/guest/open") == BODY_DEFAULT
    assert body_limit("/identity/scan") > BODY_DEFAULT
    assert body_limit("/guest/answer-scan") > body_limit("/identity/scan")
    assert body_limit("/identity/archive/import") == 32 * 1024 * 1024


def _guard_call(path, headers, chunks, method="POST"):
    seen = {"passed": False}

    async def app(scope, receive, send):
        seen["passed"] = True
        while True:
            message = await receive()
            if not message.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    sent = []
    pending = list(chunks)

    async def receive():
        if pending:
            body, more = pending.pop(0)
            return {"type": "http.request", "body": body, "more_body": more}
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": method, "path": path, "headers": headers}
    asyncio.run(JsonBodyGuard(app)(scope, receive, send))
    return seen["passed"], sent


def test_content_length_over_the_limit_is_413_without_the_handler():
    for path in ("/guest/open", "/identity/scan"):
        limit = body_limit(path)
        headers = [
            (b"host", b"127.0.0.1:8788"),
            (b"content-type", b"application/json"),
            (b"content-length", str(limit + 1).encode("ascii")),
        ]
        passed, sent = _guard_call(path, headers, [(b"{}", False)])
        assert passed is False, path
        assert sent[0]["status"] == 413, path


def test_a_chunked_body_over_the_limit_is_413_without_the_handler():
    for path in ("/guest/open", "/identity/scan"):
        limit = body_limit(path)
        headers = [
            (b"host", b"127.0.0.1:8788"),
            (b"content-type", b"application/json"),
        ]
        passed, sent = _guard_call(path, headers, [(b"x" * (limit + 1), False)])
        assert passed is False, path
        assert sent[0]["status"] == 413, path


def test_guest_open_and_identity_scan_refuse_oversize_on_the_real_app(tmp_path):
    c = TestClient(_app(tmp_path))
    over = b'{"pad":"' + b"x" * BODY_DEFAULT + b'"}'
    r = c.post("/guest/open", content=over, headers={"Content-Type": "application/json"})
    assert r.status_code == 413
    scan_limit = body_limit("/identity/scan")
    scan_over = b'{"player":"tester","image_b64":"' + b"A" * scan_limit + b'"}'
    r = c.post("/identity/scan", content=scan_over, headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_a_body_at_the_route_limit_reaches_the_handler():
    for path in ("/guest/open", "/identity/scan", "/guest/answer-scan", "/identity/archive/import"):
        limit = body_limit(path)
        headers = [
            (b"host", b"127.0.0.1:8788"),
            (b"content-type", b"application/json"),
            (b"content-length", str(limit).encode("ascii")),
        ]
        passed, sent = _guard_call(path, headers, [(b"x" * limit, False)])
        assert passed is True, path
        assert sent[0]["status"] == 200, path


def test_an_unauthenticated_archive_import_is_refused_before_the_body_is_read(tmp_path):
    """A PIN board checks the admin before it buffers a large archive body."""
    from trainer import identity
    if not identity.AVAILABLE:
        import pytest
        pytest.skip("crypto libraries not installed")
    from trainer.tests.test_every_player_an_id import _npub_of

    app = _app(tmp_path)
    c = TestClient(app)
    assert c.post("/identity/new", json={"player": "tester"}).status_code == 200
    owner = _npub_of(tmp_path, "tester")
    assert c.post("/api/admin/v1/pin", json={"npub": owner, "pin": "2580"}).status_code == 200

    async def refused(declared):
        sent = []

        async def receive():
            raise AssertionError("the body was read before the admin check")

        async def send(message):
            sent.append(message)

        headers = [
            (b"host", b"127.0.0.1:8788"),
            (b"content-type", b"application/octet-stream"),
            (b"x-ocd-player", b"tester"),
        ]
        if declared is not None:
            headers.append((b"content-length", str(declared).encode("ascii")))
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": "POST", "scheme": "http", "path": "/identity/archive/import",
            "raw_path": b"/identity/archive/import", "query_string": b"",
            "headers": headers, "client": ("127.0.0.1", 9), "server": ("127.0.0.1", 8788),
            "app": app,
        }
        await app(scope, receive, send)
        return sent

    for declared in (8 * 1024 * 1024, None):
        sent = asyncio.run(refused(declared))
        assert sent[0]["status"] == 409, declared


def test_large_routes_accept_their_maximum(tmp_path):
    c = TestClient(_app(tmp_path))
    scan_limit = body_limit("/identity/scan")
    body = json.dumps({"player": "tester", "image_b64": "A"}).encode()
    assert len(body) < scan_limit
    r = c.post("/identity/scan", content=body, headers={"Content-Type": "application/json"})
    assert r.status_code != 413
    archive_limit = body_limit("/identity/archive/import")
    r = c.post("/identity/archive/import", content=b"x" * 64, headers={
        "Content-Type": "application/octet-stream",
        "X-OCD-Player": "tester",
        "X-OCD-Passphrase": "long-enough-phrase",
    })
    assert r.status_code != 413
    assert archive_limit == 32 * 1024 * 1024
