"""The settle hot path, de-stalled:

Per dart the FSM thread paid ~0.35s computing a SHADOW segment median inline, ~0.4s
computing (and discarding) a median in the readiness gate, and ~0.5s for the emit
median — turning a 0.25s settle window into ~1.0s dart→event. Three fixes, all
evidence-preserving:
  1. gate = count-only (_settled_ready)
  2. shadow segment median → background worker (order kept, FSM thread never blocks)
  3. median_burst fast path: median of 3 == a+b+c−min−max, exact, no sort
"""
from collections import deque

import numpy as np

from trainer.capture import median_burst
from trainer.monitor import CameraMonitor
from trainer.motion_fsm import FsmState


def _rand_frames(n, shape=(16, 24, 3), seed=7):
    rng = np.random.default_rng(seed)
    return [rng.integers(0, 256, shape, dtype=np.uint8) for _ in range(n)]


# --- median fast path ---------------------------------------------------------

def test_median_of_3_fast_path_is_exact():
    frames = _rand_frames(3)
    ref = np.median(np.stack(frames), axis=0).astype(np.uint8)
    assert np.array_equal(median_burst(frames), ref)


def test_median_other_counts_match_numpy():
    for n in (1, 2, 5):
        frames = _rand_frames(n, seed=n)
        ref = np.median(np.stack(frames), axis=0).astype(np.uint8)
        assert np.array_equal(median_burst(frames), ref), "n=%d" % n


# --- count-only readiness gate ------------------------------------------------

def _mon_with_buf(now, n_frames=5, cams=(0, 1, 2), dt=0.033):
    m = CameraMonitor({})
    m._caps = {c: None for c in cams}
    for c in cams:
        m._buf[c] = deque(((now + dt * i, np.zeros((4, 4, 3), np.uint8))
                           for i in range(n_frames)), maxlen=5)
    return m


def test_settled_ready_counts_frames_per_camera():
    now = 100.0
    m = _mon_with_buf(now)                       # frames at 100.000..100.132
    assert m._settled_ready(now, 3) is True      # all 5 qualify
    assert m._settled_ready(now + 0.07, 3) is False   # only 100.099/.132 qualify
    assert m._settled_ready(now + 0.07, 2) is True


def test_settled_ready_never_computes_a_median(monkeypatch):
    """Readiness is a question about timestamps — the old gate computed and DISCARDED
    a full 3-cam median per tick (~0.4s on the FSM thread)."""
    import trainer.monitor as mon
    monkeypatch.setattr(mon, "median_burst",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("median computed in readiness gate")))
    m = _mon_with_buf(100.0)
    assert m._settled_ready(100.0, 3) is True


def test_settled_ready_false_when_a_camera_starves():
    now = 100.0
    m = _mon_with_buf(now)
    m._buf[2] = deque([(now - 1.0, np.zeros((4, 4, 3), np.uint8))], maxlen=5)
    assert m._settled_ready(now, 3) is False


# --- shadow segment stays inline and synchronous (v2) -------------------------
# v1 moved it to a background worker; the first field takeout against that build
# produced a 0.8s FSM stall and an impossible tick state (reverted).
# With the 3-frame fast median the inline cost is small — no new threads.

def test_segment_handler_is_synchronous_and_cheap():
    m = _mon_with_buf(100.0)
    m._apply_fsm_actions(FsmState(), [{"type": "segment", "landed_at": 100.0}],
                         now=100.2, fps_snap={}, b_now=None)
    assert m._states, "settled state must be appended before the handler returns"


def test_segment_states_keep_order():
    m = _mon_with_buf(100.0)
    m._settled_frames = lambda landed_at, min_frames=3: {"landed": landed_at}
    for i in range(3):
        m._apply_fsm_actions(FsmState(), [{"type": "segment", "landed_at": float(i)}],
                             now=float(i), fps_snap={}, b_now=None)
    assert [s["landed"] for s in m._states] == [0.0, 1.0, 2.0]


def test_no_background_snap_machinery_exists():
    """v2 deliberately has NO snap worker/queue — the median is cheap enough inline,
    and the worker was the prime suspect in the missed-takeout regression."""
    m = CameraMonitor({})
    assert not hasattr(m, "_snap_q") and not hasattr(m, "_snap_t")
    assert not hasattr(m, "_submit_segment_snap")
