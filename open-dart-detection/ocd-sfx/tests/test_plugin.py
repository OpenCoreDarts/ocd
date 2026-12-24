"""ocd-sfx routes, against a bare FastAPI app. No trainer, no board."""
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ocd_sfx import register  # noqa: E402

_ON = ("1", "true", "yes", "on", "TRUE", "Yes")
_OFF = ("", "maybe", "2", "0", "false", "off", "no")


def _app(ctx=None):
    app = FastAPI()
    if ctx is None:
        ctx = SimpleNamespace(ui_extensions=[])
    assert register(app, ctx, None) is True
    return TestClient(app), ctx


def test_health_names_the_version_and_the_default():
    c, _ctx = _app()
    body = c.get("/plugins/sfx/health").json()
    assert body["ok"] is True
    assert body["default"] is False
    want = (Path(__file__).resolve().parents[1] / "VERSION").read_text().strip()
    assert body["version"] == want


def test_scripts_and_manifest_are_served():
    c, _ctx = _app()
    widget = c.get("/plugins/sfx/widget.js")
    cues = c.get("/plugins/sfx/cues.js")
    manifest = c.get("/plugins/sfx/manifest.json")
    levels = c.get("/plugins/sfx/levels.json")
    assert widget.status_code == 200 and "OCDSfx" in widget.text and "pointerdown" in widget.text
    assert "onEvent" in widget.text and "EventSource" not in widget.text
    assert cues.status_code == 200 and "OCDSfxCues" in cues.text
    assert manifest.status_code == 200 and "celebration-popper" in manifest.json()
    assert levels.status_code == 200 and "celebration-popper" in levels.json()["sounds"]
    assert widget.headers["content-type"].startswith("application/javascript")
    assert cues.headers["content-type"].startswith("application/javascript")
    assert manifest.headers["content-type"].startswith("application/json")
    assert levels.headers["content-type"].startswith("application/json")
    assert widget.headers["cache-control"] == "no-cache"
    assert levels.headers["cache-control"] == "no-cache"


def test_sound_effects_are_off_unless_the_switch_is_on(monkeypatch):
    monkeypatch.delenv("DT_SFX_DEFAULT", raising=False)
    _c, ctx = _app()
    assert ctx.ui_extensions == [{
        "id": "sfx",
        "label": "Sound effects",
        "script": "/plugins/sfx/widget.js",
        "default_enabled": False,
    }]
    for value in _ON:
        monkeypatch.setenv("DT_SFX_DEFAULT", value)
        client, turned = _app()
        assert turned.ui_extensions[-1]["default_enabled"] is True
        assert client.get("/plugins/sfx/health").json()["default"] is True
    for value in _OFF:
        monkeypatch.setenv("DT_SFX_DEFAULT", value)
        client, turned = _app()
        assert turned.ui_extensions[-1]["default_enabled"] is False, value
        assert client.get("/plugins/sfx/health").json()["default"] is False


def _raw_get(app, path: str) -> tuple[int, bytes]:
    """Ask the app with the path left intact. The HTTP client collapses ".." before send."""
    got: dict = {}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            got["status"] = message["status"]
        elif message["type"] == "http.response.body":
            got["body"] = got.get("body", b"") + message.get("body", b"")

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": [],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
        "root_path": "",
    }
    asyncio.run(app(scope, receive, send))
    return got["status"], got.get("body", b"")


def test_an_allowlisted_sound_is_a_wav_and_anything_else_is_missing():
    app = FastAPI()
    assert register(app, SimpleNamespace(ui_extensions=[]), None) is True
    c = TestClient(app)
    got = c.get("/plugins/sfx/sounds/celebration-popper")
    assert got.status_code == 200
    assert got.headers["content-type"].startswith("audio/wav")
    assert got.content[:4] == b"RIFF"
    assert got.headers["cache-control"] == "no-cache"
    for path in (
        "/plugins/sfx/sounds/not-a-sound",
        "/plugins/sfx/sounds/..%2F..%2Fwidget.js",
        "/plugins/sfx/sounds/%2e%2e",
        "/plugins/sfx/sounds/..\\..\\widget.js",
        "/plugins/sfx/sounds/celebration-popper.wav",
    ):
        denied = c.get(path)
        assert denied.status_code == 404, path
        assert b"OCDSfx" not in denied.content
        assert b"RIFF" not in denied.content
    status, body = _raw_get(app, "/plugins/sfx/sounds/../widget.js")
    assert status == 404
    assert b"OCDSfx" not in body
    assert b"RIFF" not in body


def test_register_without_a_list_still_serves():
    c, ctx = _app(SimpleNamespace())
    assert getattr(ctx, "ui_extensions", None) is None
    assert c.get("/plugins/sfx/health").status_code == 200
    assert c.get("/plugins/sfx/cues.js").status_code == 200
