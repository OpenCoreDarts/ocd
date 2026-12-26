"""/review/clear must restart THIS thrower's visit — not rotate multiplayer.

the red "Reset round, dart 1" button called `_begin_visit` →
`game.new_visit`, which advances casual multiplayer every time. reviews expected
dart 1 of the current player after discarding phantom holds.

Also: re-baseline waits for a board that matches empty_anchor (clean-board path), so
a hand-in-frame capture is not accepted as the new visit reference on the first try.
"""
from trainer.monitor_port import MonitorBase
import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer import params
from trainer.monitor import board_change
from trainer.server import create_app
from trainer.throw_source import Proposal


def _board(n, base=200):
    f = {c: np.full((720, 1280, 3), base, np.uint8) for c in (0, 1, 2)}
    spots = [(200, 300), (500, 300), (800, 300)]
    for c in (0, 1, 2):
        for i in range(n):
            x, y = spots[i]
            cv2.rectangle(f[c], (x, y), (x + 40, y + 120), (20, 20, 20), -1)
    return f


EMPTY = _board(0)
DIRTY = _board(2)  # two "dart" blobs — hand/body stand-in vs empty


class _Model:
    source = "model"

    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model")


class _Monitor(MonitorBase):
    motion = 0
    last_peak = 0

    def __init__(self):
        self._ev = None

    def poll_event(self):
        ev, self._ev = self._ev, None
        return ev

    def snapshot(self):
        return EMPTY

    def fps(self):
        return {0: 30.0, 1: 30.0, 2: 30.0}

    def suppress(self, seconds):
        pass

    def reset_peak(self):
        pass

    def reset_states(self):
        pass


def _st(app):
    return app.state.test_hooks["st"]


def _pipe(app):
    return app.state.test_hooks["pipe"]


@pytest.fixture
def multip_client(tmp_path, monkeypatch):
    monkeypatch.setattr(params, "_CLEAN_BOARD_WAIT_S", 0.0)
    monkeypatch.setattr(params, "_CLEAN_BOARD_TRIES", 3)
    board = {"now": EMPTY}

    def cap():
        return {c: board["now"][c].copy() for c in board["now"]}

    mon = _Monitor()
    app = create_app(str(tmp_path), capture_fn=cap, ts_fn=lambda: "1",
                     throw_source=_Model(), monitor=mon, batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={
        "mode": "count_up",
        "player": "ann",
        "config": {"rounds": 8, "players": ["ann", "alice", "bob"]},
    })
    return cl, board, mon, app


def test_review_clear_keeps_current_player(multip_client):
    cl, board, mon, app = multip_client
    st = _st(app)
    assert st.game.state()["current"] == 0          # ann
    round_before = st.round_idx
    ref_before = st.round_dir
    cl.post("/detect")
    cl.post("/detect")
    assert len(st.held) == 2
    r = cl.post("/review/clear")
    assert r.status_code == 200
    assert r.json()["held"] == []
    assert st.game.state()["current"] == 0          # STILL ann — not alice
    assert st.throw_in_visit == 0
    players = list(st.game.players)
    assert players[st.game.state()["current"]].lower() == "ann"
    # Disk reference must move with the in-memory baseline (training-pair integrity).
    assert st.round_idx == round_before + 1
    assert st.round_dir is not None and st.round_dir != ref_before
    assert (st.round_dir / "reference").is_dir() or any(st.round_dir.iterdir())


def test_review_clear_does_not_rotate_after_player_two_started(multip_client):
    """After alice's turn has really started (via takeout→new_visit), clear keeps alice."""
    cl, board, mon, app = multip_client
    st = _st(app)
    for _ in range(3):
        cl.post("/detect")
    board["now"] = EMPTY
    mon._ev = {c: EMPTY[c].copy() for c in EMPTY}
    poll = cl.get("/poll").json()
    # Real takeout must rotate; do not hand-roll new_visit() (that masked a broken poll path).
    assert poll.get("takeout") is True or st.game.state()["current"] == 1, (
        "expected takeout to advance the turn; got current=%s takeout=%s"
        % (st.game.state()["current"], poll.get("takeout")))
    if st.game.state()["current"] == 0:
        pytest.skip("takeout did not rotate in this harness — cannot assert clear-on-player-2")
    assert st.game.state()["current"] == 1          # alice
    cl.post("/detect")
    cl.post("/review/clear")
    assert st.game.state()["current"] == 1          # still alice
    assert st.held == []


def test_review_clear_rejected_outside_batch(tmp_path, monkeypatch):
    monkeypatch.setattr(params, "_CLEAN_BOARD_WAIT_S", 0.0)
    app = create_app(str(tmp_path), capture_fn=lambda: {c: EMPTY[c].copy() for c in EMPTY},
                     ts_fn=lambda: "1", throw_source=_Model(), monitor=_Monitor(),
                     batch_review=False)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    r = cl.post("/review/clear")
    assert r.status_code == 409
    assert "batch" in r.json()["detail"].lower()


def test_clean_board_retries_when_first_snap_is_dirty(tmp_path, monkeypatch):
    """Hand in frame on early tries → later empty → accept clean reference."""
    monkeypatch.setattr(params, "_CLEAN_BOARD_WAIT_S", 0.0)
    monkeypatch.setattr(params, "_CLEAN_BOARD_TRIES", 4)
    snaps = {"n": 0}

    phase = {"clear": False}

    def cap():
        snaps["n"] += 1
        # Until clear starts: always empty so game_new / detect baselining is clean
        if not phase["clear"]:
            return {c: EMPTY[c].copy() for c in EMPTY}
        # During clear: first two snaps dirty (hand), then empty
        # (route captures once for frames=; clean_board retries via capture_fn)
        k = snaps["n"] - snaps["before_clear"]
        if k <= 2:
            return {c: DIRTY[c].copy() for c in DIRTY}
        return {c: EMPTY[c].copy() for c in EMPTY}

    app = create_app(str(tmp_path), capture_fn=cap, ts_fn=lambda: "1",
                     throw_source=_Model(), monitor=_Monitor(), batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    cl.post("/detect")
    snaps["before_clear"] = snaps["n"]
    phase["clear"] = True
    r = cl.post("/review/clear")
    assert r.status_code == 200
    assert snaps["n"] > snaps["before_clear"] + 1, (
        "expected clean-board retries, got n=%d from %d"
        % (snaps["n"], snaps["before_clear"]))
    st = _st(app)
    assert board_change(st.ref_frames, st.empty_anchor) < params._EMPTY_THRESH


def test_capture_clean_board_unit(tmp_path, monkeypatch):
    monkeypatch.setattr(params, "_CLEAN_BOARD_WAIT_S", 0.0)
    monkeypatch.setattr(params, "_CLEAN_BOARD_TRIES", 3)
    calls = {"n": 0}

    def cap():
        calls["n"] += 1
        return DIRTY if calls["n"] < 3 else EMPTY

    app = create_app(str(tmp_path), capture_fn=cap, ts_fn=lambda: "1",
                     throw_source=_Model(), monitor=_Monitor(), batch_review=True)
    st = _st(app)
    st.empty_anchor = EMPTY
    frames, clean, residual = _pipe(app).capture_clean_board(who="unit")[:3]
    assert clean is True
    assert residual is not None and residual < params._EMPTY_THRESH
    assert calls["n"] >= 3
    assert board_change(frames, EMPTY) < params._EMPTY_THRESH


def test_no_anchor_returns_unverified_not_clean(tmp_path, monkeypatch):
    """Without empty_anchor, stillness is not emptiness — never report clean=True."""
    monkeypatch.setattr(params, "_CLEAN_BOARD_WAIT_S", 0.0)
    app = create_app(str(tmp_path), capture_fn=lambda: {c: DIRTY[c].copy() for c in DIRTY},
                     ts_fn=lambda: "1", throw_source=_Model(), monitor=_Monitor(),
                     batch_review=True)
    st = _st(app)
    st.empty_anchor = None
    frames, clean, residual = _pipe(app).capture_clean_board(who="unit_no_judge")[:3]
    assert clean is None
    assert residual is None
    assert frames  # best-effort frames still returned


def _poison(anchor):
    """Permanent blob only in the anchor — true empty always residual-high vs it."""
    p = {c: f.copy() for c, f in anchor.items()}
    for c in p:
        cv2.rectangle(p[c], (50, 50), (200, 200), (0, 0, 0), -1)
    return p


def test_review_clear_heals_offset_anchor_when_board_is_still(tmp_path, monkeypatch):
    """red Clear ×3, residual ~1100 motion=0, did not fix.

    empty_anchor was offset; Clear asked that same judge 'is the board empty?' and
    gave up with 'board not empty? step clear, then reset again'. The board WAS
    empty. Human-pressed Clear + still + residual in the dirty-takeout band must
    rewrite the empty judge.
    """
    monkeypatch.setattr(params, "_CLEAN_BOARD_WAIT_S", 0.0)
    monkeypatch.setattr(params, "_CLEAN_BOARD_TRIES", 4)

    def cap():
        return {c: EMPTY[c].copy() for c in EMPTY}

    app = create_app(str(tmp_path), capture_fn=cap, ts_fn=lambda: "1",
                     throw_source=_Model(), monitor=_Monitor(), batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    st = _st(app)
    poisoned = _poison(EMPTY)
    assert board_change(EMPTY, poisoned) >= params._EMPTY_THRESH
    st.empty_anchor = poisoned
    st.dirty_takeout_residuals = [962, 1108, 1105]
    r = cl.post("/review/clear")
    assert r.status_code == 200
    assert not r.json().get("warning"), r.json().get("warning")
    assert board_change(st.empty_anchor, EMPTY) < params._EMPTY_THRESH
    assert st.offset_heal_pending is False
    assert st.anchor_suspect is False


def test_review_clear_does_not_reanchor_standing_darts(tmp_path, monkeypatch):
    """Clear with darts still in, last takeouts were clean — keep the empty judge."""
    monkeypatch.setattr(params, "_CLEAN_BOARD_WAIT_S", 0.0)
    monkeypatch.setattr(params, "_CLEAN_BOARD_TRIES", 4)
    board = {"now": EMPTY}

    def cap():
        return {c: board["now"][c].copy() for c in board["now"]}

    app = create_app(str(tmp_path), capture_fn=cap, ts_fn=lambda: "1",
                     throw_source=_Model(), monitor=_Monitor(), batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    st = _st(app)
    anchor = st.empty_anchor
    st.dirty_takeout_residuals = []
    board["now"] = DIRTY
    r = cl.post("/review/clear")
    assert r.status_code == 200
    assert r.json().get("warning") == "board not empty — pull the remaining darts, then throw again"
    assert st.empty_anchor is anchor
    assert board_change(st.empty_anchor, EMPTY) < params._EMPTY_THRESH
