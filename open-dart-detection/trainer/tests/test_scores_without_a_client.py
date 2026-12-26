"""A finished game stopped scoring once the tablet went silent.

A finished ATW game, Repeat, three darts thrown, nothing scored, darts left in
the board. The rig logged [monitor] THROW event at 16:33:18, :21 and :23 — and the
tablet had gone silent at 16:33:12 and never asked again. GET /poll was what ran
gate.classify, the ONNX propose and hold/commit, so a dozing tablet stopped the
BOARD from scoring.

Nothing ships if this test does not pass.
"""
from trainer.monitor_port import MonitorBase
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.throw_source import Proposal
from trainer.central_client import NullCentral


class _Sub(NullCentral):
    configured = True               # stands in for a real central
    def __init__(self):
        self.jobs = []
    def post_throw(self, *a, **k): self.jobs.append(("throw", a, k))
    def post_calibration(self, *a, **k): pass
    def post_game(self, *a, **k): pass
    def post_feedback(self, *a, **k): pass
    def post_events(self, *a, **k): pass
    def post_health(self, *a, **k): pass
    def pending(self): return 0
    def close(self): pass


class _Model:
    source = "model"
    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model")


def _board(n: int) -> dict:
    """test_poll_gate recipe: 200-light frame with n large dark dart rectangles."""
    import cv2
    f = {c: np.full((720, 1280, 3), 200, np.uint8) for c in (0, 1, 2)}
    spots = [(200, 300), (500, 300), (800, 300), (1100, 300)]
    for c in (0, 1, 2):
        for i in range(n):
            x, y = spots[i]
            cv2.rectangle(f[c], (x, y), (x + 40, y + 120), (20, 20, 20), -1)
    return f


class _Mon(MonitorBase):
    motion = 0
    last_peak = 0
    def __init__(self):
        from collections import deque
        from trainer import monitor as mon_mod
        self._events = deque(maxlen=mon_mod._EVENT_QUEUE_DEPTH)
        self.dropped_events = 0
        self._flight = None
        self._last = None
        self._lock = __import__("threading").Lock()
    def _emit(self, frames, *, flight=None, peak=100.0):
        self._events.append({"frames": frames, "flight": flight, "peak": peak})
    def poll_event(self):
        if not self._events:
            return None
        b = self._events.popleft()
        self.last_peak = b["peak"]
        self._flight = b["flight"]
        return b["frames"]
    def poll_event_bundle(self):
        if not self._events:
            return None
        b = self._events.popleft()
        self.last_peak = b["peak"]
        self._flight = b["flight"]
        return b
    def snapshot(self):
        return _board(0)
    def fps(self):
        return {0: 30.0, 1: 30.0, 2: 30.0}
    def suppress(self, seconds):
        self._events.clear()
    def pop_flight(self):
        return None
    def pop_near_misses(self):
        return []
    def signals(self, emitted):
        return {"motion_a": 0, "motion_b": 0, "peak_a": 0, "peak_b": 0,
                "thresh_a": 0, "thresh_b": 0, "driver": "stub"}
    def set_composite(self, *a, **k): pass
    def start(self): pass
    def stop(self): pass


@pytest.fixture
def ghost_rig(tmp_path):
    mon = _Mon()
    app = create_app(
        str(tmp_path),
        capture_fn=lambda: _board(0),
        ts_fn=lambda: "1",
        submitter=_Sub(),
        throw_source=_Model(),
        monitor=mon,
        batch_review=True,
    )
    st = app.state.test_hooks["st"]
    pipe = app.state.test_hooks["pipe"]
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "player": "ghosttest",
                               "config": {"players": ["ghosttest"], "rounds": 10}})
    # baseline empty board as ref/anchor so stepped boards are THROW-sized deltas
    st.ref_frames = _board(0)
    st.empty_anchor = _board(0)
    return type("R", (), {"app": app, "monitor": mon, "pipe": pipe, "st": st, "tmp": tmp_path})()


def _event_log_text(app):
    from pathlib import Path
    # elog on stage under app - use tmp from create_app via st.session_dir parent
    roots = []
    st = app.state.test_hooks["st"]
    if st.session_dir:
        roots.append(Path(st.session_dir).parent)
    text = []
    for root in roots:
        for p in root.rglob("events-*.jsonl"):
            text.append(p.read_text())
    # also search cwd-relative stage
    for p in Path("/tmp").glob("**/events-*.jsonl"):
        try:
            text.append(p.read_text())
        except Exception:
            pass
    return "".join(text)


def test_three_darts_are_scored_with_no_client_connected(ghost_rig, tmp_path):
    """Fixture shape matters more than the assertion — gate needs real board deltas."""
    rig = ghost_rig
    # No TestClient request AT ALL — decide_once is the only driver (16:33 config).
    # Emit+decide interleaved so _prev_frames advances like a real visit (three queued
    # boards measured against the same baseline can collapse to one THROW).
    for n in (1, 2, 3):
        rig.monitor._emit(_board(n), flight=None, peak=100.0 + n)
        rig.pipe.decide_once()

    assert len(rig.st.held) + rig.st.throw_in_visit == 3, (
        "darts thrown at a board nobody was watching were lost: held=%s tiv=%s"
        % (rig.st.held, rig.st.throw_in_visit))


def test_the_worker_thread_actually_ticks(ghost_rig):
    from trainer.worker import DecisionWorker
    rig = ghost_rig
    w = DecisionWorker(rig.app.state.ctx, rig.pipe, interval=0.05)
    w.start()
    try:
        rig.monitor._emit(_board(1), flight=None, peak=100.0)
        deadline = time.time() + 5
        while time.time() < deadline and not (rig.st.held or rig.st.throw_in_visit):
            time.sleep(0.05)
        assert rig.st.held or rig.st.throw_in_visit, "worker never picked the throw up"
    finally:
        w.stop()


def test_a_dispute_still_times_out_with_no_client(ghost_rig):
    """Quiet tick path: dispute timeout must fire without a client polling."""
    rig = ghost_rig
    st = rig.st
    st.disputed = True
    st.disputed_at = time.monotonic() - 120
    for _ in range(3):
        rig.pipe.decide_once()
    # After timeout re-eval against empty board, takeout may clear dispute
    assert not st.disputed or st.disputed_at > time.monotonic() - 10, (
        "dispute timeout never re-stamped / re-evaluated")
