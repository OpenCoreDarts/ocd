"""A bull-off runs as a real (tiny) game and hands over to the match.

The run_id invariant is the load-bearing one: tournament/runner.py journals
ctx.st.run_id immediately after start_game returns, so if that were ever the BULL-OFF's
id the bracket would permanently link the match to the wrong run."""
import numpy as np
from fastapi.testclient import TestClient

from trainer.server import create_app


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


def _cl(tmp_path):
    return TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                                 telemetry_start=False))


def _start_bulloff(cl, mode="bulloff_official"):
    return cl.post("/game/new", json={
        "mode": "match501", "player": "ann",
        "config": {"players": ["ann", "bob"], "legs": 2, "starter_mode": mode}})


def test_a_bulloff_mode_starts_the_bulloff_not_the_match(tmp_path):
    r = _start_bulloff(_cl(tmp_path))
    assert r.status_code == 200
    assert r.json()["state"]["game"] == "bulloff"


def test_run_id_is_the_matchs_not_the_bulloffs(tmp_path):
    cl = _cl(tmp_path)
    _start_bulloff(cl)
    st = cl.app.state.test_hooks["st"]
    assert st.run_id and not st.run_id.endswith("-bull")


def test_verdict_hands_over_to_the_match_with_the_winner_starting(tmp_path):
    cl = _cl(tmp_path)
    _start_bulloff(cl)
    st = cl.app.state.test_hooks["st"]
    run_before = st.run_id
    # Use confirmed_mm like other tests — score is derived from geometry.
    # Force order: who throws first is random. Read current_player and throw
    # so the SECOND player lands the better dart (inner bull) and wins.
    s0 = cl.get("/status").json()["state"]
    first = s0["current_player"]
    second = "bob" if first == "ann" else "ann"
    # first throws wide, second throws bull → second wins
    cl.post("/throw", json={"confirmed_mm": {"x": 60.0, "y": 20.0}})
    cl.post("/throw", json={"confirmed_mm": {"x": 2.0, "y": 1.0}})
    v = cl.get("/status").json()
    assert v["state"]["game"] == "match501"
    assert v["state"]["current_player"] == second
    assert st.run_id == run_before
    assert st.pending_match is None


def test_a_bulloff_never_posts_a_board_or_elo(tmp_path):
    cl = _cl(tmp_path)
    _start_bulloff(cl)
    cl.post("/throw", json={"confirmed_mm": {"x": 2.0, "y": 1.0}})
    cl.post("/throw", json={"confirmed_mm": {"x": 60.0, "y": 20.0}})
    lb = cl.get("/leaderboard?mode=bulloff").json()
    assert not (lb.get("entries") or [])


def test_resolved_leg_starter_skips_bulloff_even_if_starter_mode_says_bulloff(tmp_path):
    """Pure: an int leg_starter means start the match — not another bull-off.

    /game/new rewrites leg_starter via match_rules, so hit start_game directly (handover
    / tournament-style callers pass both keys).
    """
    cl = _cl(tmp_path)
    pipe = cl.app.state.test_hooks["pipe"]
    view = pipe.start_game(
        "match501", "ann",
        {"players": ["ann", "bob"], "legs": 2,
         "starter_mode": "bulloff_official", "leg_starter": 1})
    st = cl.app.state.test_hooks["st"]
    assert st.mode == "match501"
    assert st.pending_match is None
    assert view["state"]["game"] == "match501"
    assert view["state"]["current_player"] == "bob"


def test_throw_during_bulloff_records_under_bull_run_id(tmp_path):
    """Match run_id stays on st; bull-off throws ride <run_id>-bull (stats + visit_buf)."""
    cl = _cl(tmp_path)
    _start_bulloff(cl)
    st = cl.app.state.test_hooks["st"]
    match_run = st.run_id
    assert match_run and not match_run.endswith("-bull")
    cl.post("/throw", json={"confirmed_mm": {"x": 60.0, "y": 20.0}})
    assert st.visit_buf and st.visit_buf[-1]["meta"]["run_id"] == match_run + "-bull"
