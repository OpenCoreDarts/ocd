"""Killer "Pick by hand": the numbers Play's setup sends are the numbers
played, the weak-hand claim phase is skipped, and a duplicate is refused at /game/new (Play's
picker never offers one; the server still says no)."""
import numpy as np
from fastapi.testclient import TestClient

from trainer.server import create_app


def _cl(tmp_path):
    def frames():
        return {c: np.zeros((720, 1280, 3), np.uint8) for c in range(3)}

    return TestClient(create_app(str(tmp_path), capture_fn=frames, ts_fn=lambda: "1",
                                 telemetry_start=False))


def test_picked_numbers_are_played_and_skip_the_claim(tmp_path):
    r = _cl(tmp_path).post("/game/new", json={"mode": "killer", "player": "a", "config": {
        "players": ["a", "b", "c"], "lives": 3, "assign": "pick", "numbers": [7, 13, 20]}})
    assert r.status_code == 200, r.text
    s = r.json()["state"]
    assert s["game"] == "killer" and s["numbers"] == [7, 13, 20]
    assert not s.get("opening_phase")


def test_a_duplicate_pick_is_refused(tmp_path):
    r = _cl(tmp_path).post("/game/new", json={"mode": "killer", "player": "a", "config": {
        "players": ["a", "b", "c"], "assign": "pick", "numbers": [7, 7, 20]}})
    assert r.status_code == 400 and "unique" in r.text
