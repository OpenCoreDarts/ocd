"""Regression instrumentation for the settle path (ship-gate for 0.9.5 → beta):

The 0.445s invariant hid for weeks because nothing aggregated settle timing, and
v1's takeout regression (FSM stuck in moving, no emit) had no counter. Now:
- monitor.settle_stats(): rolling p50s + episode counters, surfaced in /status
- stuck-watchdog: moving >15s without emit increments stuck_episodes (observe-only)
- signals() carries settled_s so every gate-decision elog row ships it to central
"""
from collections import deque

import numpy as np

from trainer.monitor import CameraMonitor
from trainer.motion_fsm import FsmState


def _mon(now=100.0, cams=(0, 1, 2)):
    m = CameraMonitor({})
    m._caps = {c: None for c in cams}
    for c in cams:
        m._buf[c] = deque(((now + 0.033 * i, np.zeros((4, 4, 3), np.uint8))
                           for i in range(5)), maxlen=5)
    return m


def _emit_action(landed_at, waited=0.26):
    return {"type": "emit", "landed_at": landed_at, "apeak": 500, "waited": waited,
            "a_run": 500, "b_run": None, "fallback_min_frames": 3}


def _tick(m, actions, now, phase="idle"):
    st = FsmState()
    st.phase = phase
    m._apply_fsm_actions(st, actions, now=now, fps_snap={}, b_now=None)


def test_counters_and_history_track_episodes():
    m = _mon()
    _tick(m, [{"type": "motion_start", "a_now": 500, "b_now": None, "driver": "maxcam"}],
          now=100.0, phase="moving")
    _tick(m, [{"type": "segment", "landed_at": 100.0}], now=100.15, phase="moving")
    _tick(m, [_emit_action(100.0, waited=0.26)], now=100.3)
    s = m.settle_stats()
    assert s["motion_starts"] == 1 and s["emits"] == 1 and s["stuck_episodes"] == 0
    assert s["n"] == 1 and s["settled_s_p50"] == 0.26
    assert s["emit_ms_p50"] is not None and s["segment_ms_p50"] is not None


def test_stuck_watchdog_fires_once_per_episode():
    m = _mon()
    _tick(m, [], now=100.0, phase="moving")
    _tick(m, [], now=116.0, phase="moving")          # >15s in moving, no emit
    assert m.settle_stats()["stuck_episodes"] == 1
    _tick(m, [], now=117.0, phase="moving")          # still stuck: no double count
    assert m.settle_stats()["stuck_episodes"] == 1
    _tick(m, [_emit_action(100.0)], now=118.0)       # emit resolves the episode
    _tick(m, [], now=120.0, phase="moving")
    _tick(m, [], now=136.5, phase="moving")          # a NEW stuck episode counts again
    assert m.settle_stats()["stuck_episodes"] == 2


def test_healthy_fast_episodes_never_trip_the_watchdog():
    m = _mon()
    for i in range(5):
        base = 100.0 + i * 3
        _tick(m, [], now=base, phase="moving")
        _tick(m, [_emit_action(base, waited=0.25)], now=base + 0.3)
    assert m.settle_stats()["stuck_episodes"] == 0
    assert m.settle_stats()["emits"] == 5


def test_emit_median_fallback_does_not_self_deadlock():
    """When no buffer frame is newer than landed_at, emit falls back to _median_frames.

    _median_frames acquires self._lock. An outer with self._lock around that call
    deadlocks a non-reentrant Lock — motion-FSM dies, auto-detect silent-green.
    Regression for the outer-acquire slip; hangs forever if reintroduced.
    """
    import threading

    m = _mon(now=100.0)
    # Buffer times are ~100.0…100.13; emit landed_at far in the future → no "fresh"
    # frames → both _settled_frames paths return None → must take _median_frames.
    landed = 200.0
    done = []

    def run():
        _tick(m, [_emit_action(landed, waited=0.25)], now=200.3)
        done.append(True)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout=3.0)
    assert not t.is_alive(), (
        "emit path deadlocked on self._lock (outer acquire around _median_frames)"
    )
    assert done and m.settle_stats()["emits"] == 1


def test_signals_carry_settled_s():
    m = _mon()
    assert m.signals(emitted=True).get("settled_s") is None
    _tick(m, [_emit_action(100.0, waited=0.27)], now=100.3)
    assert m.signals(emitted=True)["settled_s"] == 0.27


def test_settle_stats_reports_last_tick_age(monkeypatch):
    """A hung FSM and an idle board freeze the same counters. last_tick_age_s is
    the one field that distinguishes them."""
    import time
    m = _mon()
    assert "last_tick_age_s" in m.settle_stats()
    assert m.settle_stats()["last_tick_age_s"] is None     # never ticked
    monkeypatch.setattr(time, "time", lambda: 1000.0)
    m._fsm_step(1000.0)
    monkeypatch.setattr(time, "time", lambda: 1000.4)
    age = m.settle_stats()["last_tick_age_s"]
    assert age is not None and 0.39 <= age <= 0.41


def test_status_exposes_settle_stats(tmp_path):
    from fastapi.testclient import TestClient
    from trainer.server import create_app
    app = create_app(str(tmp_path), capture_fn=lambda: {}, ts_fn=lambda: "1")
    r = TestClient(app).get("/status").json()
    assert "settle" in r                      # {} without a monitor — key must exist
