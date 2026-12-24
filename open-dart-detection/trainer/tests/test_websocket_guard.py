"""A websocket handshake gets the same Host check, and Origin when the header is present."""
import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from trainer.json_body import JsonBodyGuard


def _guarded():
    app = FastAPI()

    @app.websocket("/ws")
    async def _ws(websocket: WebSocket):
        await websocket.accept()
        await websocket.send_text("ok")
        await websocket.close()

    return JsonBodyGuard(app)


def _refused(headers):
    c = TestClient(_guarded())
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws", headers=headers) as ws:
            got = ws.receive_text()
            raise AssertionError("handshake was accepted: %r" % got)


def test_a_websocket_without_a_local_host_is_closed():
    _refused({"Host": "evil.example"})


def test_a_websocket_with_a_foreign_origin_is_closed():
    _refused({
        "Host": "192.168.1.50:8788",
        "Origin": "https://evil.example",
    })


def test_a_websocket_with_a_local_host_and_matching_origin_connects():
    c = TestClient(_guarded())
    with c.websocket_connect("/ws", headers={
        "Host": "192.168.1.50:8788",
        "Origin": "http://192.168.1.50:8788",
    }) as ws:
        assert ws.receive_text() == "ok"
