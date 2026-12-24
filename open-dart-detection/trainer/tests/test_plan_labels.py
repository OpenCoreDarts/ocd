"""Suggestion-slot labels: 'segment' target games accept ANY ring — the plan must say '5', not 'S5'
(from Around the Clock: 'S1, S1, S1'; progression itself is the game's plan())."""
import numpy as np
from fastapi.testclient import TestClient

from trainer.server import create_app


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


def _plan(tmp_path, mode, config):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1")
    cl = TestClient(app)
    v = cl.post("/game/new", json={"mode": mode, "config": config}).json()
    return v["plan"]


def test_around_the_clock_plan_is_bare_progression(tmp_path):
    assert _plan(tmp_path, "around_the_clock", {"bull_finish": False}) == ["1", "2", "3"]


def test_around_the_world_plan_is_three_on_current_number(tmp_path):
    # Scoring World: 3 darts sit on the same number (always advance after the visit).
    assert _plan(tmp_path, "around_the_world", {"bull_finish": False}) == ["1", "1", "1"]


def test_hs3_fallback_plan_is_empty_when_no_target(tmp_path):
    # hs3 has no plan() and no current target — server fallback yields []
    assert _plan(tmp_path, "hs3", {}) == []
