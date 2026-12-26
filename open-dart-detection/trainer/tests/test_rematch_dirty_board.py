"""rematch with finishing darts still standing.

After game_new on a dirty board the empty judge must stay clean, residual pull must
re-baseline (not invent dart 1), and /detect must count held darts toward the visit cap.
"""
from trainer.monitor_port import MonitorBase
import json

import cv2
import numpy as np
from fastapi.testclient import TestClient

from trainer.monitor import board_change
from trainer.server import create_app
from trainer.params import _EMPTY_THRESH
from trainer.throw_source import Proposal
from trainer.central_client import NullCentral


def _empty():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


def _busy():
    f = np.zeros((720, 1280, 3), np.uint8)
    cv2.rectangle(f, (200, 300), (240, 420), (200, 200, 200), -1)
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


class _Model:
    source = "model"

    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model")


class _PullMonitor(MonitorBase):
    """One settle: board goes from busy → empty (residual pull after dirty rematch)."""
    motion = 0
    last_peak = 0

    def __init__(self):
        self._ev = None

    def arm_pull(self):
        self._ev = _empty()

    def poll_event(self):
        ev, self._ev = self._ev, None
        return ev

    def poll_event_bundle(self):
        ev = self.poll_event()
        if ev is None:
            return None
        return {"frames": ev, "flight": None, "peak": 20.0, "landed_at": 0.0}

    def snapshot(self):
        return _busy()

    def fps(self):
        return {0: 30.0, 1: 30.0, 2: 30.0}

    def suppress(self, seconds): pass
    def reset_peak(self): pass
    def reset_states(self): pass
    def pop_flight(self): return None
    def signals(self, emitted):
        return {"motion_a": 0, "motion_b": 0, "peak_a": 0, "peak_b": 0,
                "thresh_a": 0, "thresh_b": 0, "driver": "stub"}


def _lines(tmp_path):
    paths = list(tmp_path.glob("events-*.jsonl"))
    if not paths:
        return []
    return [json.loads(l) for l in paths[0].read_text().splitlines() if l.strip()]


def test_dirty_rematch_preserves_empty_anchor_and_awaits_pull(tmp_path, monkeypatch):
    from trainer import params as _params
    monkeypatch.setattr(_params, "_CLEAN_BOARD_WAIT_S", 0.0)
    monkeypatch.setattr(_params, "_CLEAN_BOARD_TRIES", 2)
    calls = {"n": 0}

    def cap():
        calls["n"] += 1
        return _empty() if calls["n"] == 1 else _busy()

    mon = _PullMonitor()
    app = create_app(str(tmp_path), capture_fn=cap, ts_fn=lambda: "1",
                     submitter=_Sub(), monitor=mon, throw_source=_Model(),
                     batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "player": "ann",
                               "config": {"rounds": 3}})
    st = app.state.test_hooks["st"]
    anchor = st.empty_anchor
    assert board_change(anchor, _empty()) < _EMPTY_THRESH

    r = cl.post("/game/new", json={"mode": "count_up", "player": "ann",
                                   "config": {"rounds": 3}})
    assert r.json().get("warning") == "board not empty?"
    assert st.empty_anchor is anchor
    assert r.json().get("awaiting_pull") is True
    assert st.awaiting_pull is True


def test_residual_pull_after_dirty_rematch_rebaselines_without_hold(
        tmp_path, monkeypatch):
    """With a preserved empty judge, pulling leftover darts must re-baseline — not hold."""
    from trainer import params as _params
    monkeypatch.setattr(_params, "_CLEAN_BOARD_WAIT_S", 0.0)
    monkeypatch.setattr(_params, "_CLEAN_BOARD_TRIES", 2)
    calls = {"n": 0}

    def cap():
        calls["n"] += 1
        return _empty() if calls["n"] == 1 else _busy()

    mon = _PullMonitor()
    app = create_app(str(tmp_path), capture_fn=cap, ts_fn=lambda: "1",
                     submitter=_Sub(), monitor=mon, throw_source=_Model(),
                     batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "player": "ann",
                               "config": {"rounds": 3}})
    cl.post("/game/new", json={"mode": "count_up", "player": "ann",
                               "config": {"rounds": 3}})
    st = app.state.test_hooks["st"]
    pipe = app.state.test_hooks["pipe"]
    assert st.awaiting_pull is True
    # Point the visit baseline at the busy board so content_before is high vs empty_anchor.
    st.ref_frames = _busy()
    mon.arm_pull()
    out = pipe.decide_once()
    assert not out.get("held") and len(st.held) == 0, \
        "residual pull must not invent a phantom hold: %s" % out
    assert st.awaiting_pull is False
    assert board_change(st.ref_frames, _empty()) < _EMPTY_THRESH
    types = [e["type"] for e in _lines(tmp_path)]
    assert "residual_pull_clear" in types
    assert "poll_throw" not in types
    assert "hold" not in types


def test_detect_counts_held_toward_visit_cap(tmp_path):
    """Batch: throw_in_visit stays 0 until commit — /detect must use held slots too."""
    app = create_app(str(tmp_path), capture_fn=_empty, ts_fn=lambda: "1",
                     submitter=_Sub(), throw_source=_Model(), batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "player": "ann",
                               "config": {"rounds": 3}})
    for i in range(3):
        r = cl.post("/detect")
        assert r.status_code == 200, r.text
        assert len(r.json()["held"]) == i + 1
    r = cl.post("/detect")
    assert r.status_code == 409
    assert "visit full" in r.json()["detail"].lower()
    assert len(cl.get("/status").json()["held"]) == 3


def test_second_dirty_game_new_rewrites_stale_judge(tmp_path, monkeypatch):
    """dirty_new_streak escape: second consecutive dirty start regains rewrite authority."""
    from trainer import params as _params
    monkeypatch.setattr(_params, "_CLEAN_BOARD_WAIT_S", 0.0)
    monkeypatch.setattr(_params, "_CLEAN_BOARD_TRIES", 2)
    calls = {"n": 0}

    def cap():
        calls["n"] += 1
        return _empty() if calls["n"] == 1 else _busy()

    app = create_app(str(tmp_path), capture_fn=cap, ts_fn=lambda: "1",
                     submitter=_Sub(), monitor=_PullMonitor(), throw_source=_Model(),
                     batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "player": "ann",
                               "config": {"rounds": 3}})
    st = app.state.test_hooks["st"]
    anchor1 = st.empty_anchor
    r2 = cl.post("/game/new", json={"mode": "count_up", "player": "ann",
                                    "config": {"rounds": 3}})
    assert r2.json().get("warning") == "board not empty?"
    assert st.empty_anchor is anchor1
    assert st.dirty_new_streak == 1
    # Second dirty rematch with judge never confirmed → rewrite
    r3 = cl.post("/game/new", json={"mode": "count_up", "player": "ann",
                                    "config": {"rounds": 3}})
    assert r3.json().get("warning") == "board not empty?"
    assert st.empty_anchor is not anchor1
    assert st.awaiting_pull is False
    assert st.dirty_new_streak == 0
    types = [e["type"] for e in _lines(tmp_path)]
    assert "game_new_anchor_rewrite" in types


def test_bulloff_bounce_hold_does_not_block_rethrow_detect(tmp_path):
    """Bull-off bounce_rethrows: a held bounce frees its slot for the re-throw."""
    app = create_app(str(tmp_path), capture_fn=_empty, ts_fn=lambda: "1",
                     submitter=_Sub(), throw_source=_Model(), batch_review=True)
    cl = TestClient(app)
    r = cl.post("/game/new", json={
        "mode": "match501", "player": "ann",
        "config": {"players": ["ann", "bob"], "legs": 2,
                   "starter_mode": "bulloff_official"}})
    assert r.status_code == 200
    assert r.json().get("visit_cap") == 2
    st = app.state.test_hooks["st"]
    # One real hold + one bounce hold: without bounce_rethrows, detect would 409 at cap 2.
    cl.post("/detect")
    st.held.append({
        "frames": None, "proposed": None, "confirmed": None,
        "source": "auto-bounce", "late_add": True, "bounce": True,
        "confidence": 1.0, "flight": None, "capture_source": "auto",
        "model_version": st.model_version,
    })
    assert len(st.held) == 2
    assert app.state.test_hooks["pipe"].darts_down_now() == 1  # bounce free
    r = cl.post("/detect")
    assert r.status_code == 200, r.text


def _darted():
    """_busy + one more dart-sized blob: something NEW arrived during the clean-board retries."""
    f = np.zeros((720, 1280, 3), np.uint8)
    cv2.rectangle(f, (200, 300), (240, 420), (200, 200, 200), -1)
    cv2.rectangle(f, (700, 200), (760, 520), (200, 200, 200), -1)
    return {0: f, 1: f.copy(), 2: f.copy()}


def test_stale_judge_escape_refuses_a_board_that_changed_during_the_retries(tmp_path, monkeypatch):
    """The second dirty start's retries read 65, 68, 65, 564 — the player's first dart landed
    during them — and the escape wrote that photograph, dart included, as the empty anchor. Every later pull then read
    ~500 'dirty' (4 s confirm waits) until offset_heal. A residual that jumps during the retries means something new
    is on the board: keep the prior judge."""
    from trainer import params as _params
    monkeypatch.setattr(_params, "_CLEAN_BOARD_WAIT_S", 0.0)
    monkeypatch.setattr(_params, "_CLEAN_BOARD_TRIES", 2)
    calls = {"n": 0}

    def cap():
        calls["n"] += 1
        if calls["n"] == 1:
            return _empty()
        return _darted() if calls["n"] >= 5 else _busy()     # captures 4,5 = the 3rd start; its last retry sees a new dart

    app = create_app(str(tmp_path), capture_fn=cap, ts_fn=lambda: "1",
                     submitter=_Sub(), monitor=_PullMonitor(), throw_source=_Model(),
                     batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "player": "ann", "config": {"rounds": 3}})
    st = app.state.test_hooks["st"]
    anchor1 = st.empty_anchor
    cl.post("/game/new", json={"mode": "count_up", "player": "ann", "config": {"rounds": 3}})
    assert st.dirty_new_streak == 1
    r3 = cl.post("/game/new", json={"mode": "count_up", "player": "ann", "config": {"rounds": 3}})
    assert r3.json().get("warning") == "board not empty?"
    assert st.empty_anchor is anchor1, "a photograph taken while a dart arrived must never become the empty judge"
    assert "game_new_anchor_rewrite" not in [e["type"] for e in _lines(tmp_path)]
    assert any(e["type"] == "game_new_anchor_kept" and e.get("reason") == "unsteady_during_retries"
               for e in _lines(tmp_path))
