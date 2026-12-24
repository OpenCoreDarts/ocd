"""The half-rate camera watchdog's detector (trainer.monitor.detect_halfrate).

The OV9732 latch — one camera well under its peers while v4l2 still reports the negotiated
30fps — was invisible until someone read delivered frames (docs/PERFORMANCE_PI.md). This is
the pure core of the watchdog that notices it: no cameras, no threads, just the fps arithmetic
and the persistence timer. OBSERVE-ONLY — it flags, it never acts. Re-open is plan_reopens.
"""
from trainer.monitor import detect_halfrate


def _run(seq, **kw):
    """Feed a sequence of (now, fps) samples through one persistent low_since dict."""
    low_since = {}
    last = None
    for now, fps in seq:
        low_since, stuck, health = detect_halfrate(fps, low_since, now, **kw)
        last = (dict(low_since), list(stuck), dict(health))
    return last


def test_all_cameras_healthy_flags_nothing():
    _, stuck, health = _run([(0.0, {0: 29.9, 1: 30.0, 2: 29.8})])
    assert stuck == [] and set(health.values()) == {"ok"}


def test_a_half_rate_camera_must_PERSIST_before_it_is_stuck():
    # cam1 at ~half rate the whole time, peers at 30. persist window = one 10s watchdog tick.
    fps = {0: 29.9, 1: 14.9, 2: 29.9}
    # at t=0 it just went low, at t=5 still within the window -> "low", not stuck
    _, stuck, health = _run([(0.0, fps), (5.0, fps)])
    assert stuck == [] and health[1] == "low"
    # held across the next tick -> stuck
    _, stuck, health = _run([(0.0, fps), (5.0, fps), (10.0, fps)])
    assert stuck == [1] and health[1] == "half_rate"
    assert health[0] == "ok" and health[2] == "ok"


def test_a_momentary_dip_that_recovers_never_latches():
    seq = [
        (0.0, {0: 29.9, 1: 14.0, 2: 29.9}),     # cam1 dips
        (10.0, {0: 29.9, 1: 29.9, 2: 29.9}),    # ...and recovers well before the window
        (60.0, {0: 29.9, 1: 29.9, 2: 29.9}),
    ]
    low_since, stuck, health = _run(seq)
    assert stuck == [] and health[1] == "ok" and low_since[1] is None


def test_twenty_fps_vs_healthy_peers_is_low():
    """Cam1 sat at ~20 fps while peers held 30. ocd-dartswitch already
    called that unhealthy; detect_halfrate called it ok because 20 >= 0.6*30 = 18."""
    _, stuck, health = _run([(0.0, {0: 30.0, 1: 20.0, 2: 30.2})])
    assert stuck == [] and health[1] == "low"
    assert health[0] == "ok" and health[2] == "ok"


def test_twenty_fps_held_across_a_watchdog_tick_is_stuck():
    """Watchdog period is 10s; a parked 20 fps must latch on the second tick, not after 45s."""
    fps = {0: 30.0, 1: 20.0, 2: 30.0}
    _, stuck, health = _run([(0.0, fps), (10.0, fps)])
    assert stuck == [1] and health[1] == "half_rate"


def test_flap_below_the_cut_does_not_reset():
    """Same night: cam1 flapped 16↔23. Both are below a ~25 fps cut, but 23 was above the
    old 18 fps line so every bounce cleared low_since and the 45s window never elapsed."""
    seq = [
        (0.0, {0: 30.0, 1: 16.0, 2: 30.0}),
        (8.0, {0: 30.0, 1: 23.0, 2: 30.0}),
        (12.0, {0: 30.0, 1: 16.5, 2: 30.0}),
    ]
    _, stuck, health = _run(seq)
    assert stuck == [1] and health[1] == "half_rate"


def test_near_peer_rate_is_not_low():
    """27 fps vs 30 is ordinary jitter, not a latch. Do not reopen a healthy camera."""
    _, stuck, health = _run([(0.0, {0: 30.0, 1: 27.0, 2: 30.0}),
                             (20.0, {0: 30.0, 1: 27.0, 2: 30.0})])
    assert stuck == [] and health[1] == "ok"


def test_a_26fps_bounce_does_not_clear_an_active_low():
    """Same night, after the 20 fps park: one 26.3 sample sat just above the 25.5 enter-cut
    and would reset the timer. Recovery is back at peer rate, not a bounce through 26."""
    seq = [
        (0.0, {0: 30.0, 1: 20.0, 2: 30.0}),
        (8.0, {0: 30.0, 1: 26.3, 2: 30.0}),
        (12.0, {0: 30.0, 1: 19.5, 2: 30.0}),
    ]
    _, stuck, health = _run(seq)
    assert stuck == [1] and health[1] == "half_rate"


def test_global_slowness_is_not_a_single_camera_latch():
    # everything at ~half (a CPU stall, a stalled queue): the median of peers is below the floor,
    # so nothing is stuck — this is not the one-camera latch the watchdog is for. After the
    # persist window it is reported as observe-only low_global (never a reopen candidate).
    fps = {0: 14.0, 1: 14.0, 2: 14.0}
    _, stuck, health = _run([(0.0, fps), (100.0, fps)])
    assert stuck == []
    assert health[0] == "ok" and health[1] == "ok" and health[2] == "ok"
    assert health["_global"] == "low_global"


def test_momentary_all_slow_does_not_latch_low_global():
    fps = {0: 14.0, 1: 14.0, 2: 14.0}
    _, stuck, health = _run([(0.0, fps), (5.0, fps)])
    assert stuck == [] and health["_global"] == "ok"


def test_camera_health_surfaces_low_global():
    """/poll reads camera_health(); the tablet banner keys off cameras._global.status."""
    from trainer.monitor import CameraMonitor
    m = CameraMonitor({})
    m._cam_health["_global"] = "low_global"
    assert m.camera_health()["_global"]["status"] == "low_global"
    m._cam_health["_global"] = "ok"
    assert m.camera_health()["_global"]["status"] == "ok"


def test_recovery_after_a_stuck_flag_clears_it():
    fps_bad = {0: 29.9, 1: 14.9, 2: 29.9}
    fps_ok = {0: 29.9, 1: 29.9, 2: 29.9}
    low_since = {}
    for now in (0.0, 50.0):
        low_since, stuck, health = detect_halfrate(fps_bad, low_since, now)
    assert stuck == [1]                                  # latched
    low_since, stuck, health = detect_halfrate(fps_ok, low_since, 60.0)
    assert stuck == [] and health[1] == "ok" and low_since[1] is None


# --- V2: the re-open decision (plan_reopens) ---------------------------------------------------
from trainer.monitor import cam_reopen_enabled, plan_reopens


def test_cam_reopen_enabled_defaults_on_when_unset():
    """An off-by-default fixer protects nobody. DT_CAM_REOPEN=0 is the kill switch."""
    assert cam_reopen_enabled({}) is True
    assert cam_reopen_enabled({"DT_CAM_REOPEN": "1"}) is True
    assert cam_reopen_enabled({"DT_CAM_REOPEN": "true"}) is True
    assert cam_reopen_enabled({"DT_CAM_REOPEN": "0"}) is False
    assert cam_reopen_enabled({"DT_CAM_REOPEN": "false"}) is False
    assert cam_reopen_enabled({"DT_CAM_REOPEN": "no"}) is False
    assert cam_reopen_enabled({"DT_CAM_REOPEN": "off"}) is False


def test_reopen_only_when_enabled_and_quiet():
    stuck, reopens = [1], {}
    assert plan_reopens(stuck, reopens, quiet=True, enabled=True) == [1]
    assert plan_reopens(stuck, reopens, quiet=False, enabled=True) == []   # mid-throw: never
    assert plan_reopens(stuck, reopens, quiet=True, enabled=False) == []   # DT_CAM_REOPEN=0


def test_reopen_stops_after_max_tries():
    # a camera re-opened the max number of times without recovering is left alone (surfaced instead)
    assert plan_reopens([1], {1: 2}, quiet=True, enabled=True, max_reopens=3) == [1]
    assert plan_reopens([1], {1: 3}, quiet=True, enabled=True, max_reopens=3) == []


def test_reopen_only_targets_stuck_cameras():
    assert plan_reopens([2], {0: 0, 1: 0, 2: 0}, quiet=True, enabled=True) == [2]
    assert plan_reopens([], {0: 0}, quiet=True, enabled=True) == []


# --- a camera that STOPS must not read as healthy --------------------------------------------------

def test_a_dead_camera_is_seen_as_zero_not_as_its_last_good_fps():
    """Pulling cam2's USB live showed a frozen 30.2 fps for the whole two minutes it was
    unplugged: _fps is computed inside the reader loop, and cap.read() BLOCKS on a dead handle, so the
    loop never runs again and the counter never moves. Fed a 0, the detector flags it — and the
    re-open path (the right recovery for a replugged camera) can act on it."""
    fps = {0: 29.9, 1: 29.9, 2: 0.0}          # what the watchdog now substitutes for a stale camera
    low_since = {}
    for now in (0.0, 60.0):
        low_since, stuck, health = detect_halfrate(fps, low_since, now)
    assert stuck == [2] and health[2] == "half_rate"
    assert health[0] == "ok" and health[1] == "ok"


def test_a_stale_camera_is_reopenable():
    """The recovery for a camera that stopped is exactly a re-open, so it must not be excluded."""
    assert plan_reopens([2], {}, quiet=True, enabled=True) == [2]
