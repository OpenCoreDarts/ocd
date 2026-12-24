"""/game/new resolves the starter BEFORE starting and keeps its 400 contract."""
import numpy as np
from fastapi.testclient import TestClient

from trainer.games.match_rules import BLOCKER_MESSAGES
from trainer.server import create_app


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


def _cl(tmp_path):
    return TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                                 telemetry_start=False))


def _new(cl, **cfg):
    body = {"mode": "match501", "player": "ann",
            "config": {"players": ["ann", "bob"], "legs": 2, **cfg}}
    return cl.post("/game/new", json=body)


def test_random_starter_can_pick_either_player(tmp_path):
    starters = set()
    for i in range(24):
        cl = _cl(tmp_path / ("r%d" % i))
        r = _new(cl, starter_mode="random")
        assert r.status_code == 200
        starters.add(r.json()["state"]["current_player"])
    assert starters == {"ann", "bob"}


def test_off_keeps_slot_zero_for_a_friendly(tmp_path):
    r = _new(_cl(tmp_path), starter_mode="off")
    assert r.json()["state"]["current_player"] == "ann"


def test_ranked_400_messages_are_unchanged(tmp_path):
    r = _new(_cl(tmp_path), ranked=True, legs=1, starter_mode="random")
    assert r.status_code == 400 and r.json()["detail"] == BLOCKER_MESSAGES["legs"]


def test_ranked_double_in_and_warmup_return_the_blocker_text(tmp_path):
    r = _new(_cl(tmp_path / "di"), ranked=True, legs=2, starter_mode="random", double_in=True)
    assert r.status_code == 400 and r.json()["detail"] == BLOCKER_MESSAGES["double_in"]
    r = _new(_cl(tmp_path / "wu"), ranked=True, legs=2, starter_mode="random", warmup=True)
    assert r.status_code == 400 and r.json()["detail"] == BLOCKER_MESSAGES["warmup"]
