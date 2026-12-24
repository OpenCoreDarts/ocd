"""POST /roster/color — pick/clear a player's color. Local only."""
import numpy as np
from fastapi.testclient import TestClient

from trainer.server import create_app


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


def _cl(tmp_path):
    return TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1"))


def test_set_color_and_roster_returns_it(tmp_path):
    cl = _cl(tmp_path)
    r = cl.post("/roster/color", json={"player": "Ann", "color": "#FF5200"})
    assert r.status_code == 200
    assert next(p for p in r.json()["players"] if p["name"] == "Ann")["color"] == "#ff5200"
    got = cl.get("/roster").json()["players"]
    assert next(p for p in got if p["name"] == "Ann")["color"] == "#ff5200"


def test_bad_hex_422(tmp_path):
    cl = _cl(tmp_path)
    assert cl.post("/roster/color", json={"player": "Ann", "color": "red"}).status_code == 422
    assert cl.post("/roster/color", json={"player": "Ann", "color": "#12345"}).status_code == 422
    assert cl.post("/roster/color", json={"player": "Ann", "color": "#12345g"}).status_code == 422


def test_reserved_name_422(tmp_path):
    cl = _cl(tmp_path)
    assert cl.post("/roster/color", json={"player": "player", "color": "#ff5200"}).status_code == 422


def test_clear_color(tmp_path):
    cl = _cl(tmp_path)
    cl.post("/roster/color", json={"player": "Ann", "color": "#ff5200"})
    r = cl.post("/roster/color", json={"player": "Ann", "color": None})
    assert r.status_code == 200
    assert "color" not in next(p for p in r.json()["players"] if p["name"] == "Ann")
