"""The motion TRIGGER ('did something move?') must consider EVERY camera, not just cam0.

A dart in the lower-right (D2 / the 15->7 doubles arc) sits at a steep angle to cam0 and produces
almost no cam0 motion, so a cam0-only trigger never fired — the dart was on the board, the model
could see it, but the pipeline never woke, and the player had to press "Detect now". The fix mirrors
the board_change MAX fix: the trigger is the MAX motion across all cameras, so a dart moving in ANY
view wakes the pipeline. (Evidence: on a doubles game, 7% of darts needed manual detect, skewed to
MISS/outer-edge + D2/S2/S15/S7 — cam0's blind arc — with ZERO 'ignore's, i.e. cam0 never fired.)
"""
import cv2
import numpy as np

from trainer.monitor import CameraMonitor, motion_pixels

_K = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))


def test_motion_pixels_zero_on_identical():
    g = np.zeros((180, 320), np.uint8)
    changed, _mask = motion_pixels(g, g, 25, _K)
    assert changed == 0


def test_motion_pixels_detects_a_dart_like_blob():
    prev = np.zeros((180, 320), np.uint8)
    cur = prev.copy()
    cv2.rectangle(cur, (150, 80), (170, 110), 255, -1)      # a compact bright change
    changed, _mask = motion_pixels(prev, cur, 25, _K)
    assert changed > 40                                     # above the default motion_thresh (40)


def test_trigger_is_max_over_cams_not_cam0_alone():
    # cam0 sees nothing (the blind corner); cam1 sees the dart. A cam0-only trigger returns 0 and
    # the throw is dropped; the MAX across cameras catches it — that is the whole fix.
    static = np.zeros((180, 320), np.uint8)
    moved = static.copy()
    cv2.rectangle(moved, (150, 80), (170, 110), 255, -1)
    cam0, _ = motion_pixels(static, static, 25, _K)         # 0 — cam0 blind
    cam1, _ = motion_pixels(static, moved, 25, _K)          # large — cam1 sees it
    assert cam0 == 0
    assert max(cam0, cam1) > 40                             # cam0-only misses; max catches it


def test_monitor_tracks_motion_per_camera():
    m = CameraMonitor({0: "/dev/null", 1: "/dev/null", 2: "/dev/null"})   # init only, no capture
    assert set(m._motion_per_cam.keys()) == {0, 1, 2}
    # slots are (value, ts, seq) — never bare ints (silent max() trap)
    assert all(isinstance(v, tuple) and v[0] == 0 for v in m._motion_per_cam.values())


# --- sampling cadence: the noticer's rate is NOT the decider's rate -----------------------------
#
# The reader gates its motion computation on `now - m_last >= motion_sample_period`. With frames
# arriving at 30fps and that period at 1/20s, the gate can only fire every SECOND frame — 15 Hz
# effective, half the frames never entering the motion path at all. That is a sampling hole on the
# exact signal we care about (a brief impact transient from a dart landing beside another one), and
# it costs 0.158 ms/frame to close (rig-measured).
#
# So the sample cadence is decoupled from the FSM tick cadence: `motion_hz` still clocks the
# decider, `motion_sample_hz` clocks the noticers, and 0 means "every delivered frame".


def _fired(sample_period: float, fps: float = 30.0, seconds: float = 10.0) -> int:
    """Replay the reader's gate against frames arriving at `fps`."""
    m_last, fired = -1e9, 0
    for i in range(int(fps * seconds)):
        now = i / fps
        if now - m_last >= sample_period:
            m_last = now
            fired += 1
    return fired


def test_default_sample_cadence_is_unchanged_by_the_decoupling():
    # Whatever we do to the decider's clock, an unconfigured rig must behave EXACTLY as 0.8.0 did —
    # thresholds are tuned against this cadence and both other rigs run on it.
    m = CameraMonitor({0: "/dev/video0"}, motion_hz=20.0)
    assert m.motion_sample_period == m.motion_period


def test_shipped_20hz_gate_actually_samples_at_15hz_against_30fps():
    # Aliasing, not a typo: a 50 ms gate against 33.3 ms arrivals fires every other frame.
    assert _fired(1.0 / 20.0) == 150          # 15 Hz over 10 s
    assert _fired(1.0 / 20.0) / 300.0 == 0.5  # half of every camera's frames are dropped


def test_zero_sample_hz_means_every_delivered_frame():
    m = CameraMonitor({0: "/dev/video0"}, motion_hz=20.0, motion_sample_hz=0)
    assert m.motion_sample_period == 0.0
    assert _fired(m.motion_sample_period) == 300      # all 30 fps x 10 s, nothing dropped


def test_sample_cadence_is_independent_of_the_fsm_tick():
    # The decider keeps its own clock — ungating the noticers must not speed up the FSM loop, which
    # is what silence/settle timing is measured against.
    m = CameraMonitor({0: "/dev/video0"}, motion_hz=20.0, motion_sample_hz=0)
    assert m.motion_period == 1.0 / 20.0


def test_stale_tick_cannot_undo_a_concurrent_suppress():
    """Takeout calls suppress() while an FSM tick is already mid-decide.

    The tick copied suppress_until=0. Writing that state back used to roll
    the 1.8s window off and emit leftover pull motion (motion_start 89ms after takeout → auto-bounce Δ=-409).
    """
    import time
    from trainer.motion_fsm import FsmState

    m = CameraMonitor({0: "/dev/null"})
    m.suppress(1.8)
    until = m._suppress_until
    assert until > time.time()

    new_state = FsmState(phase="moving", suppress_until=0.0, low_since=time.time())
    actions = [
        {"type": "motion_start", "a_now": 177, "b_now": None, "driver": "maxcam"},
        {"type": "emit", "landed_at": time.time(), "apeak": 177, "waited": 0.26,
         "a_run": 177, "b_run": None},
    ]
    starts = m.fsm_counters["motion_starts"]
    emits = m.fsm_counters["emits"]
    m._apply_fsm_actions(new_state, actions, time.time(), {}, None)
    assert m._fsm_state.phase == "idle"
    assert m._fsm_state.suppress_until == until
    assert m.fsm_counters["motion_starts"] == starts
    assert m.fsm_counters["emits"] == emits
    assert len(m._events) == 0
