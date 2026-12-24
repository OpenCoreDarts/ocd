"""The monitor exposes BOTH trigger arms for the shadow A/B: raw instantaneous a_now/b_now, and
event-bounded episode peaks (dual last_peak — snapshot at emit, reset on commit/takeout/suppress).
pick_trigger normalizes each arm by its OWN threshold (A and B are on different pixel scales) so the
FSM can fire at >= 1.0 and `union` is a scale-correct OR. All tested without threads/hardware."""
import numpy as np

from trainer.monitor import CameraMonitor, pick_trigger


def _mon():
    return CameraMonitor({0: "/dev/null", 1: "/dev/null", 2: "/dev/null"})


def test_pick_trigger_normalizes_each_arm_and_unions_correctly():
    # A quiet (10/40 = 0.25), B loud (200/100 = 2.0) — different scales, compared only after /thresh.
    assert pick_trigger(10, 200, "maxcam", 40, 100) == 0.25
    assert pick_trigger(10, 200, "composite", 40, 100) == 2.0
    assert pick_trigger(10, 200, "union", 40, 100) == 2.0          # OR: fires because B crosses
    assert pick_trigger(200, 10, "union", 40, 100) == 5.0          # OR: fires because A crosses
    assert pick_trigger(10, None, "composite", 40, 100) == 0.25    # B unavailable -> degrade to A


def test_set_composite_builds_and_enables_b(tmp_path):
    from trainer.composite import CompositeMotion
    from calibration.canonical import board_mm_to_canonical_affine
    S = board_mm_to_canonical_affine(178.0, 448)
    U = np.array([[1280 / 320, 0, 0], [0, 720 / 180, 0], [0, 0, 1]], float)
    R = np.array([[448 / 320, 0, 0], [0, 448 / 180, 0], [0, 0, 1]], float)
    hc = np.linalg.inv(S) @ R @ np.linalg.inv(U)
    m = _mon()
    assert m._composite is None and m.signals(emitted=False)["motion_b"] is None
    m.set_composite({0: hc, 1: hc, 2: hc})
    assert isinstance(m._composite, CompositeMotion)
    assert m._b_run == 0 and m.signals(emitted=False)["peak_b"] == 0    # B now enabled


def test_signals_emitted_uses_last_peak_live_uses_running():
    m = _mon()
    m._composite = object()
    m._a_run, m._b_run = 55, 300
    m._a_last, m._b_last = 12, 90
    live = m.signals(emitted=False)
    assert live["peak_a"] == 55 and live["peak_b"] == 300            # running (flight still present)
    emitted = m.signals(emitted=True)
    assert emitted["peak_a"] == 12 and emitted["peak_b"] == 90       # snapshot at emit
    assert emitted["thresh_a"] == m.motion_thresh and emitted["thresh_b"] == m.composite_thresh
    assert emitted["driver"] == "maxcam"


def test_reset_peak_and_suppress_clear_running_episode_peaks():
    m = _mon()
    m._composite = object()
    m._a_run, m._b_run = 99, 400
    m.reset_peak()
    assert m._a_run == 0 and m._b_run == 0
    m._a_run, m._b_run = 99, 400
    m.suppress(0.0)
    assert m._a_run == 0 and m._b_run == 0
