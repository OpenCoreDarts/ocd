"""New game after GAME OVER must not abandon a finished run.

confirmAbandonIfPlaying used to always POST /game/abandon; the server always published
game_abandon. Finished rows stay finished in SQL (active-only), but the event + UX lied,
and a missed finish_game permanently mislabelled a completed game as abandoned.
"""
import json

from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.stats.store import StatsStore
from trainer.central_client import NullCentral


def _frames():
    import numpy as np
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


class _Sub(NullCentral):
    configured = True               # stands in for a real central
    def submit_throw(self, *a, **k): pass
    def post_highscore(self, *a, **k): pass
    def post_elo(self, *a, **k): pass
    def post_events(self, *a, **k): pass
    def post_feedback(self, *a, **k): pass
    def post_calibration(self, *a, **k): pass
    def post_identity_claim(self, *a, **k): pass
    def pending(self): return 0
    def get_leaderboard(self, *a, **k): return None
    def get_insights(self, *a, **k): return None
    def get_profile(self, *a, **k): return None


def _app(tmp_path):
    return create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                      submitter=_Sub())


def _elog(tmp_path):
    paths = list(tmp_path.glob("events-*.jsonl"))
    if not paths:
        return []
    return [json.loads(l) for l in paths[0].read_text().splitlines() if l.strip()]


def test_abandon_finished_game_keeps_finished_and_skips_abandon_event(tmp_path):
    """POST /game/abandon after is_over must clear live state without game_abandon /
    without flipping finished → abandoned."""
    cl = TestClient(_app(tmp_path))
    # treble20 with 1 dart: one throw finishes
    r = cl.post("/game/new", json={
        "mode": "treble20", "player": "cat",
        "config": {"darts": 1, "target": 20},
    })
    assert r.status_code == 200
    run_id = r.json()["run_id"]
    # S20 is not T20 — still counts as a dart and ends the game
    tr = cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 50.0}})
    assert tr.status_code == 200
    st = cl.get("/status").json()
    assert st["is_over"] is True

    ab = cl.post("/game/abandon", json={"reason": "post_game"}).json()
    assert ab["ok"] is True
    assert ab.get("cleared_finished") is True
    assert ab.get("n", 0) == 0

    store = StatsStore(str(tmp_path))
    g = [x for x in store.games() if x["run_id"] == run_id][0]
    assert g["status"] == "finished", g
    store.close()

    types = [e["type"] for e in _elog(tmp_path)]
    assert "game_abandon" not in types, types
    assert "game_clear" in types

    # Live game is gone
    assert cl.get("/status").json().get("state") is None


def test_new_game_after_finished_keeps_prior_finished(tmp_path):
    cl = TestClient(_app(tmp_path))
    r = cl.post("/game/new", json={
        "mode": "treble20", "player": "cat",
        "config": {"darts": 1, "target": 20},
    })
    run_id = r.json()["run_id"]
    cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 50.0}})
    assert cl.get("/status").json()["is_over"] is True

    # Soft release then start another game (UI path for finished games)
    cl.post("/game/abandon", json={"reason": "post_game"})
    r2 = cl.post("/game/new", json={
        "mode": "treble20", "player": "cat",
        "config": {"darts": 1, "target": 20},
    })
    assert r2.status_code == 200
    store = StatsStore(str(tmp_path))
    by = {g["run_id"]: g["status"] for g in store.games()}
    assert by[run_id] == "finished"
    assert by[r2.json()["run_id"]] == "active"
    store.close()


def test_mid_game_abandon_still_abandons(tmp_path):
    """Regression: unfinished New game still abandons the active run."""
    cl = TestClient(_app(tmp_path))
    r = cl.post("/game/new", json={
        "mode": "count_up", "player": "ann",
        "config": {"rounds": 3},
    })
    run_id = r.json()["run_id"]
    cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 50.0}})
    ab = cl.post("/game/abandon", json={"reason": "new_game"}).json()
    assert ab["ok"] is True
    assert ab.get("cleared_finished") is not True
    store = StatsStore(str(tmp_path))
    g = [x for x in store.games() if x["run_id"] == run_id][0]
    assert g["status"] == "abandoned"
    store.close()
    assert any(e["type"] == "game_abandon" for e in _elog(tmp_path))


def test_explicit_run_ids_hard_abandon_even_if_live_is_over(tmp_path):
    """Discard-resume path: explicit run_ids always abandon_runs — never soft-release
    based on a live finished game."""
    cl = TestClient(_app(tmp_path))
    r = cl.post("/game/new", json={
        "mode": "treble20", "player": "cat",
        "config": {"darts": 1, "target": 20},
    })
    run_id = r.json()["run_id"]
    cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 50.0}})
    assert cl.get("/status").json()["is_over"] is True
    # Explicit run_id (resume Discard shape) → hard abandon, not game_clear soft path.
    # Note: finished row is active-only in abandon_runs, so status stays finished —
    # but the RESPONSE must not claim cleared_finished / soft path.
    ab = cl.post("/game/abandon", json={"run_id": run_id, "reason": "discard_resume"}).json()
    assert ab["ok"] is True
    assert ab.get("cleared_finished") is not True
    assert "game_abandon" in [e["type"] for e in _elog(tmp_path)]
