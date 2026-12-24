"""A request without a Host header is refused. A DNS-rebinding page can omit it."""
import asyncio

from trainer.json_body import JsonBodyGuard


def _call(headers):
    seen = {"passed": False}

    async def app(scope, receive, send):
        seen["passed"] = True
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "GET", "path": "/status", "headers": headers}
    asyncio.run(JsonBodyGuard(app)(scope, receive, send))
    return seen["passed"], sent


def test_a_request_without_host_is_refused():
    passed, sent = _call([])
    assert passed is False
    assert sent[0]["status"] == 400


def test_a_local_host_still_passes():
    passed, sent = _call([(b"host", b"127.0.0.1:8788")])
    assert passed is True
    assert sent[0]["status"] == 200
