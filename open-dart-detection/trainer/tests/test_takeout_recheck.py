"""Takeout-recheck forensics for the pull-confirmation wait.

The cascade: a pull verdict at vs-anchor 710 re-baselined on the
player's arm; the poisoned reference then fake-bounced the next dart. Observe-only
instrumentation: ~0.7s after every executed takeout, measure how far the board has
drifted from the reference the takeout just captured. drift ≈ 0 = clean pull;
drift ≥ empty-thresh = reference captured mid-transition (the poison signature).
Surfaced in /status.takeouts — journald on the rig only retains ~an hour, so
in-memory counters are the only evidence that survives a session."""
from trainer.monitor_port import MonitorBase
import time
from collections import deque

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import trainer.params as params
from trainer.monitor import CameraMonitor
from trainer.server import create_app
from trainer.pipeline import decide as pipeline_decide
from trainer.tests._clock import FakeClock
from trainer.throw_source import Proposal


def _recheck_due():
    """Clock advance after which the post-takeout recheck is due (read from the code, not copied)."""
    return pipeline_decide._RECHECK_AFTER_S + 0.05


def _board(n):
    f = {c: np.full((720, 1280, 3), 200, np.uint8) for c in (0, 1, 2)}
    for i in range(n):
        for c in (0, 1, 2):
            cv2.rectangle(f[c], (200 + 300 * i, 300), (240 + 300 * i, 420),
                          (20, 20, 20), -1)
    return f


def test_recent_board_is_fresh_fast_median():
    m = CameraMonitor({})
    m._caps = {0: None}
    now = time.time()
    m._buf[0] = deque([(now - 0.05 + 0.02 * i, np.full((4, 4, 3), 7, np.uint8))
                       for i in range(3)], maxlen=5)
    rb = m.recent_board()
    assert rb is not None and 0 in rb
    assert rb[0][0, 0, 0] == 7


class _Mon(MonitorBase):
    motion = 0
    last_peak = 0

    def __init__(self, board_now):
        self.board_now = board_now

    def recent_board(self):
        return self.board_now

    def poll_event_bundle(self):
        return None

    def poll_event(self):
        return None

    def pop_near_misses(self):
        return []

    def pop_flight(self):
        return None

    def fps(self):
        return {0: 30.0, 1: 30.0, 2: 30.0}

    def suppress(self, seconds):
        pass

    def snapshot(self):
        return _board(0)

    def signals(self, emitted):
        return {}

    def states(self):
        return []

    def reset_states(self):
        pass

    def reset_peak(self):
        pass


class _Model:
    source = "model"

    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model")


def _mk(tmp_path, board_now):
    mon = _Mon(board_now)
    app = create_app(str(tmp_path), capture_fn=lambda: _board(0), ts_fn=lambda: "1",
                     throw_source=_Model(), monitor=mon, batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    return cl, cl.app.state.test_hooks["pipe"]


@pytest.mark.parametrize("board_now,poisoned", [(0, 0), (1, 1)],
                         ids=["clean-pull", "poisoned-ref"])
def test_recheck_measures_reference_drift(tmp_path, monkeypatch, board_now, poisoned):
    cl, pipe = _mk(tmp_path, _board(board_now))
    clock = FakeClock(monkeypatch)
    pipe.do_takeout(_board(0), "test_pull", {"empty_change": 710})
    s = cl.get("/status").json()["takeouts"]
    assert s["n"] == 1 and s["dirty_at_verdict"] == 1     # 710 >= empty thresh
    assert s["rechecks"] == 0                             # not yet — needs the wait
    pipe.decide_once()                                    # too early: no recheck
    assert cl.get("/status").json()["takeouts"]["rechecks"] == 0
    clock.advance(_recheck_due())
    pipe.decide_once()                                    # quiet tick after the wait
    s = cl.get("/status").json()["takeouts"]
    assert s["rechecks"] == 1
    assert s["poisoned_refs"] == poisoned
    if poisoned:
        assert s["drift_worst"] >= params._EMPTY_THRESH


def test_clean_takeout_zero_residual_not_dirty(tmp_path):
    cl, pipe = _mk(tmp_path, _board(0))
    pipe.do_takeout(_board(0), "test_pull", {"empty_change": 0})
    s = cl.get("/status").json()["takeouts"]
    assert s["n"] == 1 and s["dirty_at_verdict"] == 0


def test_recheck_waits_for_motion_quiet(tmp_path, monkeypatch):
    """First field game: 17/17 rechecks flagged 'poisoned' because they fired while
    the PLAYER was still retreating — the drift was their silhouette, not the
    reference. The recheck must wait for a motion-quiet tick."""
    cl, pipe = _mk(tmp_path, _board(0))
    clock = FakeClock(monkeypatch)
    pipe.do_takeout(_board(0), "test_pull", {"empty_change": 0})
    clock.advance(_recheck_due())
    _Mon.motion = params._THROW_THRESH + 100          # scene busy: player walking away
    try:
        pipe.decide_once()
        assert cl.get("/status").json()["takeouts"]["rechecks"] == 0
    finally:
        _Mon.motion = 0
    pipe.decide_once()                                # quiet now
    assert cl.get("/status").json()["takeouts"]["rechecks"] == 1


def test_recheck_waits_for_celebration_rainbow_to_end(tmp_path, monkeypatch):
    """`_takeout_recheck` checked `flash_lit()` (1.8 s) but
    not `celebrate_lit()` (3.5 s), so it ran mid-rainbow and adopted a rainbow-lit frame
    as `ref_frames`; when the rainbow ended 0.3 s later, the snap read as a 954 px phantom."""
    cl, pipe = _mk(tmp_path, _board(0))
    clock = FakeClock(monkeypatch)
    pipe.do_takeout(_board(0), "test_pull", {"empty_change": 0})
    pipe.st.celebrate_until = time.time() + params._CELEBRATE_GUARD_S
    clock.advance(params._ANCHOR_FLASH_GUARD_S + 0.5)   # past flash_lit, still inside rainbow
    assert pipe.celebrate_lit() is True
    pipe.decide_once()
    assert cl.get("/status").json()["takeouts"]["rechecks"] == 0
    clock.advance(params._CELEBRATE_GUARD_S)            # rainbow finished
    assert pipe.celebrate_lit() is False
    pipe.decide_once()
    assert cl.get("/status").json()["takeouts"]["rechecks"] == 1
