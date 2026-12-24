"""0.7.64 UX follow-ups from the 0.7.50 cluster leftovers.

1. Visit-shrinking routes clear st.disputed (stale amber bar).
2. Resume+Confirm on empty board must not double-rotate MultiPlayer preview.
3. /visit/resume keeps post-takeout held darts (auto-bounce) on the restored card.
"""

import pytest
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.tests.test_poll_gate import (
    _Sub, _Model, _Monitor, _board,
    _frames_matching, _inject_settled_event,
)


@pytest.fixture
def batch_client(tmp_path):
    mon = _Monitor()
    board = {"now": _board(0)}
    app = create_app(
        str(tmp_path),
        capture_fn=lambda: board["now"],
        ts_fn=lambda: "1",
        submitter=_Sub(),
        throw_source=_Model(),
        monitor=mon,
        batch_review=True,
    )
    tc = TestClient(app)
    tc.mon = mon
    tc.board = board
    return tc


@pytest.fixture
def st(batch_client):
    return batch_client.app.state.test_hooks["st"]


def test_undo_clears_stale_dispute(batch_client, st):
    batch_client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    for _ in range(2):
        batch_client.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 50.0}})
    st.disputed = True
    r = batch_client.post("/undo")
    assert r.status_code == 200
    assert st.disputed is False
    assert r.json().get("disputed") is False


def test_review_remove_clears_stale_dispute(batch_client, st):
    batch_client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    batch_client.post("/detect")
    st.disputed = True
    r = batch_client.post("/review/remove", json={"idx": 0, "reason": "phantom"})
    assert r.status_code == 200
    assert st.disputed is False
    assert r.json().get("disputed") is False


def test_review_clear_clears_stale_dispute(batch_client, st):
    batch_client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    batch_client.post("/detect")
    st.disputed = True
    r = batch_client.post("/review/clear")
    assert r.status_code == 200
    assert st.disputed is False
    assert r.json().get("disputed") is False


def test_resume_commit_on_empty_board_does_not_double_rotate_multiplayer(batch_client, st):
    """Casual MultiPlayer.new_visit always rotates. After resume→Confirm on a provably empty
    board, _end_resumed_visit already called new_visit; preview must not call it again or the
    UI shows the player-after-next."""
    batch_client.post(
        "/game/new",
        json={"mode": "count_up", "player": "ann",
              "config": {"rounds": 4, "players": ["Ann", "Bob"]}},
    )
    assert st.game.state()["current"] == 0          # Ann to throw
    for _ in range(3):
        batch_client.post("/detect")
    # Real pull: takeout snapshots Ann's visit, commits, begins Bob's visit.
    _inject_settled_event(batch_client, frames=_frames_matching(st.empty_anchor))
    assert batch_client.get("/poll").json().get("takeout") is True
    assert st.game.state()["current"] == 1          # Bob after takeout new_visit
    # review reverts to fix a dart, then re-confirms with board still empty.
    assert batch_client.post("/visit/resume").status_code == 200
    assert st.game.state()["current"] == 0          # Ann restored
    assert st.resumed_takeout is True
    # Board empty vs anchor (capture_fn returns board["now"]).
    batch_client.board["now"] = _frames_matching(st.empty_anchor)
    v = batch_client.post("/visit/commit").json()
    # Live game must be on Bob (one rotation from Ann), NOT Ann again (double).
    assert st.game.state()["current"] == 1, "live after resume+empty commit is Bob"
    assert v["state"]["current"] == 1
    # preview_target comes from the live post-boundary game (no second new_visit).
    # count_up has no current_target; multiplayer still advances cur — state is the check.
    assert st.resumed_takeout is False


def test_resume_keeps_post_takeout_auto_bounce(batch_client, st, monkeypatch):
    """Auto-bounce after takeout used to vanish on /visit/resume (snap['held'] overwrite).
    Resume must restore the pre-takeout card AND keep the bounce that landed after the pull."""
    import trainer.params as params
    from trainer import gate as gate_mod
    monkeypatch.setattr(params, "_BOUNCE_PEAK", 1)
    monkeypatch.setattr(params, "_BOUNCE_PEAK_AUTO", 1)
    monkeypatch.setattr(params, "AUTO_BOUNCE", True)
    batch_client.post("/game/new", json={"mode": "count_up", "player": "ann"})
    for _ in range(2):
        batch_client.post("/detect")
    n_pre = len(st.held)
    _inject_settled_event(batch_client, frames=_frames_matching(st.empty_anchor))
    assert batch_client.get("/poll").json().get("takeout") is True
    assert st.takeout_snapshot is not None
    monkeypatch.setattr(gate_mod, "classify", lambda *a, **k: gate_mod.IGNORE)
    # v11 lockout: a bounce 0s after the takeout is now (correctly) suppressed as pull-tail —
    # model a REAL post-takeout bounce instead (>2.5s; field p5 of real first darts is 3.5s).
    import time as _t
    st.last_takeout_ts = _t.time() - 3.0
    batch_client.mon.last_peak = 999
    batch_client.mon._ev = _board(0)
    assert batch_client.get("/poll").json().get("auto_bounce") is True
    assert st.takeout_snapshot is not None          # bounce does not kill the resume window
    assert any(h.get("source") == "auto-bounce" for h in st.held)
    r = batch_client.post("/visit/resume")
    assert r.status_code == 200
    sources = [h.get("source") for h in st.held]
    assert sources.count("auto-bounce") == 1, sources
    # Pre-takeout held restored + the bounce.
    assert len(st.held) == n_pre + 1
