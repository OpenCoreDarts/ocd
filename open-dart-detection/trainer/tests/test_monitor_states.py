"""The settled-state chain is retained per visit, DECOUPLED from the cooldown-gated trigger: a motion
burst that the live FSM's cooldown suppressed still contributes its settled state to the chain, so a
cooldown-swallowed dart is recoverable (with frames) at visit end. Chain lifecycle is tested by direct
calls (the reader thread that appends is hardware-verified on-rig, per the 0.3.91/0.3.92 pattern)."""
import numpy as np

from trainer.monitor import CameraMonitor, settled_now


def _mon():
    return CameraMonitor({0: "/dev/null", 1: "/dev/null", 2: "/dev/null"})


def test_settled_now_needs_consecutive_low_frames():
    assert settled_now(low_frames=1, need=2) is False          # one low frame is not settled
    assert settled_now(low_frames=2, need=2) is True           # N consecutive low frames == settled
    assert settled_now(low_frames=5, need=3) is True


def test_states_start_empty_and_reset_clears():
    m = _mon()
    assert m.states() == []
    m._states.append({0: np.zeros((4, 4, 3), np.uint8)})       # stand in for a reader append
    m._fsm_state.low_trig_since = 1.0
    m._seg_armed = True                                       # mid-burst at visit boundary
    assert len(m.states()) == 1
    m.reset_states()
    assert m.states() == []
    assert m._fsm_state.low_trig_since is None and m._seg_armed is False


def test_a_monitor_without_the_shadow_keeps_no_chain_and_takes_no_median(monkeypatch):
    """DT_SHADOW_RECONCILE off: a motion segment costs nothing (it medianed every segment before)."""
    import trainer.monitor as mon_mod
    m = CameraMonitor({0: "/dev/null", 1: "/dev/null", 2: "/dev/null"}, shadow_states=False)
    calls = []
    monkeypatch.setattr(mon_mod, "_median_of", lambda *a, **k: calls.append(a) or np.zeros((4, 4, 3)))
    m._buf[0].append((2.0, np.zeros((4, 4, 3), np.uint8)))
    m._on_segment({"landed_at": 1.0}, {})
    assert calls == [] and m.states() == []
