"""Speculative inference during the settle window (DT_SPECULATE).

Rollout discipline: level 1 = SHADOW (speculate + real propose, log agreement,
zero behavioral change) soaks on the rig first; level 2 = ARMED (use the cached
proposal when the event frames match) only after shadow numbers justify it.
Correlation is exact: the monitor's low_since is both the speculation key and the
emit bundle's landed_at."""
from trainer.monitor_port import MonitorBase
import json
import threading
from collections import deque

import cv2
import numpy as np
from fastapi.testclient import TestClient

from trainer.monitor import CameraMonitor
from trainer.server import create_app
from trainer.throw_source import Proposal


# --- monitor: key plumbing ----------------------------------------------------

def test_emit_bundle_carries_landed_at():
    m = CameraMonitor({})
    m._emit({}, flight=None, peak=7, settled_s=0.25, landed_at=123.456)
    b = m.poll_event_bundle()
    assert b["landed_at"] == 123.456


def test_spec_frames_none_when_idle():
    m = CameraMonitor({})
    assert m.spec_frames() is None


def test_spec_frames_returns_low_window_evidence():
    m = CameraMonitor({})
    m._caps = {0: None}
    now = 50.0
    m._buf[0] = deque([(now + 0.03 * i, np.full((4, 4, 3), i, np.uint8))
                       for i in range(5)], maxlen=5)
    m._fsm_state.phase = "moving"
    m._fsm_state.low_since = now + 0.05
    sf = m.spec_frames()
    assert sf is not None
    frames, key = sf
    assert key == now + 0.05 and 0 in frames


def test_low_window_open_kicks_the_worker():
    kick = threading.Semaphore(0)
    m = CameraMonitor({}, kick=kick)
    m._motion_per_cam = {0: (0, 60.0, 3)}          # fresh, LOW motion
    m._fsm_state.phase = "moving"
    m._fsm_state.low_since = 0.0
    m._fsm_step(60.0)                              # trig < 1 -> low window opens
    assert kick.acquire(timeout=0.2), "low-window open must wake the worker"


# --- pipeline: shadow and armed flows ----------------------------------------

def _board(n):
    f = {c: np.full((720, 1280, 3), 200, np.uint8) for c in (0, 1, 2)}
    for i in range(n):
        cv2.rectangle(f[0], (200 + 300 * i, 300), (240 + 300 * i, 420), (20, 20, 20), -1)
        cv2.rectangle(f[1], (200 + 300 * i, 300), (240 + 300 * i, 420), (20, 20, 20), -1)
        cv2.rectangle(f[2], (200 + 300 * i, 300), (240 + 300 * i, 420), (20, 20, 20), -1)
    return f


class _SpecMonitor(MonitorBase):
    """Quiet tick with a settle in progress, then the matching event."""
    motion = 0
    last_peak = 0

    def __init__(self):
        self.bundle = None
        self.spec = None

    def poll_event_bundle(self):
        b, self.bundle = self.bundle, None
        return b

    def poll_event(self):
        b = self.poll_event_bundle()
        return b["frames"] if b else None

    def spec_frames(self):
        return self.spec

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


class _CountingModel:
    source = "model"

    def __init__(self):
        self.calls = 0

    def propose(self, frames, prev=None):
        self.calls += 1
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model")


def _mk(tmp_path, level, monkeypatch):
    from trainer import params
    monkeypatch.setenv("DT_SPECULATE", str(level))
    monkeypatch.setenv("DT_STEP3", "off")                  # speculation tests exercise the legacy propose path
    monkeypatch.setattr(params, "STEP3", "off")
    mon = _SpecMonitor()
    model = _CountingModel()
    app = create_app(str(tmp_path), capture_fn=lambda: _board(0), ts_fn=lambda: "1",
                     throw_source=model, monitor=mon, batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    pipe = cl.app.state.test_hooks["pipe"]
    return cl, pipe, mon, model


def _elog_rows(tmp_path):
    rows = []
    for p in sorted(tmp_path.glob("events-*.jsonl")):
        rows += [json.loads(l) for l in p.read_text().splitlines() if l.strip()]
    return rows


def _drive(pipe, mon, key=5.0, ev_frames=None):
    mon.spec = (_board(1), key)
    pipe.decide_once()                              # quiet tick -> speculate
    mon.spec = None
    mon.bundle = {"frames": ev_frames if ev_frames is not None else _board(1),
                  "flight": None, "peak": 500, "landed_at": key}
    return pipe.decide_once()                       # the event


def test_shadow_runs_both_and_logs_agreement(tmp_path, monkeypatch):
    cl, pipe, mon, model = _mk(tmp_path, 1, monkeypatch)
    out = _drive(pipe, mon)
    assert out.get("event") is True
    assert model.calls == 2, "shadow must run speculation AND the real propose"
    rows = [r for r in _elog_rows(tmp_path) if r["type"] == "spec_shadow"]
    assert len(rows) == 1
    assert rows[0]["agree_mm"] == 0.0 and rows[0]["frames_diff"] == 0.0


def test_armed_uses_cache_when_frames_match(tmp_path, monkeypatch):
    cl, pipe, mon, model = _mk(tmp_path, 2, monkeypatch)
    out = _drive(pipe, mon)
    assert out.get("event") is True
    assert model.calls == 1, "armed + matching frames must skip the second inference"
    assert any(r["type"] == "spec_used" for r in _elog_rows(tmp_path))


def test_armed_falls_back_when_board_changed(tmp_path, monkeypatch):
    cl, pipe, mon, model = _mk(tmp_path, 2, monkeypatch)
    out = _drive(pipe, mon, ev_frames=_board(2))    # board changed since speculation
    assert out.get("event") is True
    assert model.calls == 2, "frame mismatch must re-run the real inference"
    assert not any(r["type"] == "spec_used" for r in _elog_rows(tmp_path))


def test_key_mismatch_never_uses_stale_speculation(tmp_path, monkeypatch):
    cl, pipe, mon, model = _mk(tmp_path, 2, monkeypatch)
    mon.spec = (_board(1), 5.0)
    pipe.decide_once()
    mon.spec = None
    mon.bundle = {"frames": _board(1), "flight": None, "peak": 500, "landed_at": 9.0}
    pipe.decide_once()                              # different low-window
    assert model.calls == 2
    assert not any(r["type"] == "spec_used" for r in _elog_rows(tmp_path))


def test_default_off_never_speculates(tmp_path, monkeypatch):
    cl, pipe, mon, model = _mk(tmp_path, 0, monkeypatch)
    out = _drive(pipe, mon)
    assert out.get("event") is True
    assert model.calls == 1, "DT_SPECULATE unset must be exactly today's behavior"


def test_status_carries_promote_evidence_in_memory(tmp_path, monkeypatch):
    """The elog ships to central and CLEARS — a whole shadow round's rows vanished
    before they could be read. /status.speculate must survive on-rig."""
    cl, pipe, mon, model = _mk(tmp_path, 1, monkeypatch)
    _drive(pipe, mon)
    s = cl.get("/status").json()["speculate"]
    assert s["level"] == 1 and s["runs"] == 1 and s["shadow_n"] == 1
    assert s["agree_worst_mm"] == 0.0 and s["one_none"] == 0


def test_status_counts_armed_usage(tmp_path, monkeypatch):
    cl, pipe, mon, model = _mk(tmp_path, 2, monkeypatch)
    _drive(pipe, mon)
    s = cl.get("/status").json()["speculate"]
    assert s["level"] == 2 and s["used"] == 1
