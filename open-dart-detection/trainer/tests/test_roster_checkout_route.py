"""POST /roster/checkout — pick/clear a player's checkout style. Local only."""
import numpy as np
from fastapi.testclient import TestClient

from trainer.server import create_app


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


def _cl(tmp_path):
    return TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1"))


def test_set_checkout_and_roster_returns_it(tmp_path):
    cl = _cl(tmp_path)
    r = cl.post("/roster/checkout", json={"player": "Ann", "checkout": "D16"})
    assert r.status_code == 200
    assert next(p for p in r.json()["players"] if p["name"] == "Ann")["checkout"] == "d16"
    got = cl.get("/roster").json()["players"]
    assert next(p for p in got if p["name"] == "Ann")["checkout"] == "d16"


def test_bad_style_422(tmp_path):
    cl = _cl(tmp_path)
    assert cl.post("/roster/checkout", json={"player": "Ann", "checkout": "cascade"}).status_code == 422


def test_reserved_name_422(tmp_path):
    cl = _cl(tmp_path)
    assert cl.post("/roster/checkout", json={"player": "player", "checkout": "d16"}).status_code == 422


def test_clear_checkout(tmp_path):
    cl = _cl(tmp_path)
    cl.post("/roster/checkout", json={"player": "Ann", "checkout": "aggressive"})
    r = cl.post("/roster/checkout", json={"player": "Ann", "checkout": None})
    assert r.status_code == 200
    assert "checkout" not in next(p for p in r.json()["players"] if p["name"] == "Ann")
