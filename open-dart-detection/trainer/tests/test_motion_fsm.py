"""Pure detection FSM. No cameras, no threads, no sleeps. Fake clock + published latest-value slots only.

Input model for cadence tests:
  1. one wall-clock ground-truth motion signal
  2. each camera samples that truth at its simulated fps (latest-value hold between publishes)
  3. FSM ticks at fixed fsm_period on the fake clock
  4. decisions/events must be identical across fps schedules
"""
from __future__ import annotations

import pytest

from trainer.motion_fsm import (
    FsmConfig,
    FsmState,
    DEFAULT_MIN_POST_LAND_FRAMES,
    DEFAULT_SETTLE_LOW_S,
    settled_for,
    tick,
)


# ---------------------------------------------------------------------------
# Helpers — publish simulator
# ---------------------------------------------------------------------------

def ground_truth_motion(t: float, *, start: float = 1.0, end: float = 1.35,
                        peak: int = 120, floor: int = 0) -> int:
    """A single dart-like burst on the wall clock: high while in [start, end), else floor."""
    return peak if start <= t < end else floor


def sample_publish(truth_fn, cam_fps: dict[int, float], t_end: float,
                   t0: float = 0.0) -> dict[float, dict[int, tuple[int, float, int]]]:
    """Build a timeline of per-camera publishes: each cam updates only at its own period.

    Returns {publish_time: {cam: (value, ts, seq)}} for every publish event. Between a cam's
    publishes its last value is held by the *consumer* (we re-emit the held slot at every
    FSM tick via `held_at`).
    """
    # last slot per cam
    last: dict[int, tuple[int, float, int]] = {
        c: (0, 0.0, 0) for c in cam_fps
    }
    seq = {c: 0 for c in cam_fps}
    next_t = {c: t0 for c in cam_fps}
    events: dict[float, dict[int, tuple[int, float, int]]] = {}

    # walk in small steps so multi-cam publish times interleave correctly
    t = t0
    step = 0.001
    while t <= t_end + 1e-9:
        for c, fps in cam_fps.items():
            if t + 1e-12 >= next_t[c]:
                seq[c] += 1
                val = int(truth_fn(t))
                last[c] = (val, t, seq[c])
                events[t] = dict(last)  # snapshot of all held values after this publish
                next_t[c] = next_t[c] + 1.0 / fps
        t += step
    return events


def held_at(events: dict[float, dict], now: float, cams: list[int]
            ) -> dict[int, tuple[int, float, int]]:
    """Latest publish snapshot at or before `now` (latest-value hold)."""
    times = [tt for tt in events if tt <= now + 1e-12]
    if not times:
        return {c: (0, 0.0, 0) for c in cams}
    return dict(events[max(times)])


def run_fsm(cam_fps: dict[int, float], *,
            truth_fn=ground_truth_motion,
            fsm_period: float = 0.05,
            t_end: float = 3.0,
            config: FsmConfig | None = None,
            post_land_ok: bool = True) -> list[dict]:
    """Tick the pure FSM; return the list of emit / motion_start / near_miss actions."""
    config = config or FsmConfig()
    cams = sorted(cam_fps)
    events = sample_publish(truth_fn, cam_fps, t_end)
    state = FsmState()
    out = []
    t = 0.0
    while t <= t_end + 1e-9:
        published = held_at(events, t, cams)
        state, actions = tick(published, state, t, config, post_land_ok=post_land_ok)
        for a in actions:
            if a["type"] in ("emit", "motion_start", "near_miss", "segment"):
                out.append({"t": round(t, 4), **a})
        t += fsm_period
    return out


def decision_signature(actions: list[dict]) -> list[tuple]:
    """Comparable view of decisions: type + rounded time + key payload."""
    sig = []
    for a in actions:
        if a["type"] == "emit":
            sig.append(("emit", a["t"], a["apeak"], round(a["landed_at"], 3)))
        elif a["type"] == "motion_start":
            sig.append(("motion_start", a["t"], a["a_now"]))
        elif a["type"] == "near_miss":
            sig.append(("near_miss", a["t"], a["trig_peak"]))
        elif a["type"] == "segment":
            sig.append(("segment", a["t"], round(a["landed_at"], 3)))
    return sig


# ---------------------------------------------------------------------------
# test 1 — cadence independence
# ---------------------------------------------------------------------------

def test_cadence_independence_fixed_fsm_never_misses_burst_under_slow_cam():
    """Fixed FSM cadence + latest-value publish.

    One wall-clock ground truth; cameras sample at 30/30/30, 17/30/30, 9/30/30. The FSM always
    ticks at 20 Hz. Every schedule must produce the same *throw* (one motion_start, one emit,
    same apeak). Settle *timing* may lag by up to one slow-cam period — a slow camera that
    last saw the peak holds that value until its next sample, so max() stays high briefly.
    That is real physics of latest-value hold, not the owner bug.

    What this kills: an owner-coupled FSM that only ticks when cam0 publishes at 9 Hz can miss
    short bursts entirely (see test_owner_rate_ticking_can_miss_short_burst).
    """
    schedules = [
        {0: 30.0, 1: 30.0, 2: 30.0},
        {0: 17.0, 1: 30.0, 2: 30.0},
        {0: 9.0, 1: 30.0, 2: 30.0},
    ]
    results = [run_fsm(s) for s in schedules]
    for acts, sched in zip(results, schedules):
        starts = [a for a in acts if a["type"] == "motion_start"]
        emits = [a for a in acts if a["type"] == "emit"]
        assert len(starts) == 1, "missed motion_start under %s: %s" % (sched, acts)
        assert len(emits) == 1, "missed emit under %s: %s" % (sched, acts)
        assert emits[0]["apeak"] == 120

    # Settle timing within one slowest-cam period of the healthy schedule.
    emit_ts = [next(a["t"] for a in acts if a["type"] == "emit") for acts in results]
    assert max(emit_ts) - min(emit_ts) <= 1.0 / 9.0 + 1e-6


def test_owner_rate_ticking_can_miss_short_burst():
    """Control: FSM evaluation rate = owner publish rate can miss a short peak.

    Pre-fix, pick_trigger only ran on the owner camera's frames. When that camera was at
    ~9–17 fps the whole system's trigger was sampled that slow — a brief dart-2/3 peak that
    lands between samples never fires. Fixed 20 Hz ticking with 30 fps publishes catches it.
    """
    def short_burst(t, **_):
        return 120 if 1.0 <= t < 1.06 else 0  # 60 ms — shorter than 1/9 s

    # Independent 20 Hz FSM, all cams at 30: catches it.
    indep = run_fsm({0: 30.0, 1: 30.0, 2: 30.0}, truth_fn=short_burst)
    assert any(a["type"] == "emit" for a in indep), indep

    # Owner-coupled sampling: every camera (and the FSM) only updates at 9 Hz, phase-offset
    # so no sample lands inside the burst window. That is "detection rate == owner rate".
    period = 1.0 / 9.0
    # phase chosen so no sample lands in [1.0, 1.06): … 0.968, 1.079 …
    phase = 0.08
    sample_times = [phase + k * period for k in range(40) if phase + k * period <= 3.0]
    assert not any(1.0 <= tt < 1.06 for tt in sample_times), sample_times

    state = FsmState()
    config = FsmConfig()
    owner_actions = []
    seq = {0: 0, 1: 0, 2: 0}
    for t in sample_times:
        v = short_burst(t)
        pub = {}
        for c in (0, 1, 2):
            seq[c] += 1
            pub[c] = (v, t, seq[c])
        state, actions = tick(pub, state, t, config, post_land_ok=True)
        owner_actions.extend(a for a in actions if a["type"] in ("emit", "motion_start"))
    assert not any(a["type"] == "emit" for a in owner_actions), (
        "control failed: owner-rate sampling was expected to miss the short burst, but got %s"
        % owner_actions
    )


def test_cadence_independence_emits_exactly_one_throw_for_one_burst():
    acts = run_fsm({0: 30.0, 1: 30.0, 2: 30.0})
    emits = [a for a in acts if a["type"] == "emit"]
    starts = [a for a in acts if a["type"] == "motion_start"]
    assert len(starts) == 1
    assert len(emits) == 1
    assert emits[0]["apeak"] >= 40  # above motion_thresh


def test_motion_start_carries_its_time_before_the_landing():
    """Landing -> visible timing: the motion start is stamped with the tick's
    clock, and the dart comes to rest after it."""
    acts = run_fsm({0: 30.0, 1: 30.0, 2: 30.0})
    start = next(a for a in acts if a["type"] == "motion_start")
    emit = next(a for a in acts if a["type"] == "emit")
    assert isinstance(start["ts"], float)
    assert start["ts"] <= emit["landed_at"]


# ---------------------------------------------------------------------------
# test 2 — no privileged camera
# ---------------------------------------------------------------------------

def test_no_privileged_camera_slow_cam_does_not_change_outcome():
    """Which camera is slow must not matter — an owner design fails this."""
    base = {0: 30.0, 1: 30.0, 2: 30.0}
    sigs = []
    for slow in (0, 1, 2):
        fps = dict(base)
        fps[slow] = 9.0
        sigs.append(decision_signature(run_fsm(fps)))
    assert sigs[0] == sigs[1] == sigs[2]


# ---------------------------------------------------------------------------
# test 3 — split-constant guard
# ---------------------------------------------------------------------------

def test_settle_low_s_is_seconds_and_min_post_land_is_frames():
    cfg = FsmConfig()
    assert isinstance(cfg.settle_low_s, float)
    assert cfg.settle_low_s == DEFAULT_SETTLE_LOW_S
    assert isinstance(cfg.min_post_land_frames, int)
    assert cfg.min_post_land_frames == DEFAULT_MIN_POST_LAND_FRAMES
    # Changing a time constant must not alter the frame-typed constant.
    cfg2 = FsmConfig(settle_low_s=0.30)
    assert cfg2.min_post_land_frames == DEFAULT_MIN_POST_LAND_FRAMES
    assert cfg2.settle_low_s != cfg.settle_low_s


def test_settled_for_is_time_based():
    assert settled_for(None, 1.0, 0.10) is False
    assert settled_for(1.0, 1.05, 0.10) is False
    assert settled_for(1.0, 1.10, 0.10) is True
    assert settled_for(1.0, 1.20, 0.10) is True


def test_default_settle_low_s_is_healthy_parity_not_off_by_one():
    """(min_settled - 1) * motion_period at 20 Hz — not min_settled * period."""
    assert DEFAULT_SETTLE_LOW_S == pytest.approx(0.10)
    assert DEFAULT_SETTLE_LOW_S == pytest.approx((DEFAULT_MIN_POST_LAND_FRAMES - 1) * 0.05)


# ---------------------------------------------------------------------------
# test 4 — freeze guard
# ---------------------------------------------------------------------------

def test_freeze_guard_stops_all_publishing_mid_burst():
    """If every camera goes stale mid-burst, no emit fires from frozen motion."""
    config = FsmConfig(stale_after_s=0.5)
    # Custom run: publish a burst, then stop updating slots (hold old ts so they go stale).
    state = FsmState()
    cams = [0, 1, 2]
    actions_log = []
    # 0–1.2s: healthy high motion; 1.2s+: freeze publish timestamps at 1.15
    t = 0.0
    last_pub = {c: (0, 0.0, 0) for c in cams}
    seq = {c: 0 for c in cams}
    while t <= 3.0 + 1e-9:
        if t < 1.2:
            for c in cams:
                seq[c] += 1
                last_pub[c] = (120 if 1.0 <= t < 1.35 else 0, t, seq[c])
        # else: leave last_pub timestamps frozen in the past
        state, actions = tick(dict(last_pub), state, t, config, post_land_ok=True)
        for a in actions:
            if a["type"] in ("emit", "motion_start", "freeze_skip"):
                actions_log.append({"t": round(t, 4), **a})
        t += 0.05

    # Motion start may have fired while live; emit must not complete from stale freeze.
    freezes = [a for a in actions_log if a["type"] == "freeze_skip"]
    assert freezes, "expected freeze_skip once slots age out"
    # After freeze begins, no NEW emit should appear from stale data.
    emits_after = [a for a in actions_log if a["type"] == "emit" and a["t"] >= 1.7]
    assert emits_after == [], "frozen max() must not fire an emit: %s" % emits_after


# ---------------------------------------------------------------------------
# test 5 — stale one camera
# ---------------------------------------------------------------------------

def test_stale_one_camera_excluded_from_max_still_triggers_on_others():
    config = FsmConfig(stale_after_s=0.5)
    state = FsmState()
    # cam0 frozen at an old high value with ts far in the past — always stale.
    # cam1/cam2 carry the real burst.
    pub = {
        0: (999, -10.0, 1),
        1: (0, 0.0, 0),
        2: (0, 0.0, 0),
    }
    seq1 = seq2 = 0
    emits = []
    t = 0.0
    while t <= 3.0 + 1e-9:
        v = 120 if 1.0 <= t < 1.35 else 0
        seq1 += 1
        seq2 += 1
        pub[1] = (v, t, seq1)
        pub[2] = (v, t, seq2)
        # cam0 stays at ts=-10 → always stale
        state, actions = tick(pub, state, t, config, post_land_ok=True)
        for a in actions:
            if a["type"] == "emit":
                emits.append(a)
            if a["type"] == "motion_start":
                assert a["a_now"] != 999, "stale cam0 must be excluded from max()"
                assert a["a_now"] == 120
        t += 0.05
    assert len(emits) == 1
    assert emits[0]["apeak"] == 120


# ---------------------------------------------------------------------------
# Ignore, then a dart 0.24 s later.
# motion_fsm.tick is unchanged; these pin the rewind algebra the hook applies.
# ---------------------------------------------------------------------------

def _tonight_two_bursts(*, rewind_keep_s=None):
    """Burst A (peak 207) then burst B (peak 683) in tonight's reconstructed window.

    B is high from first-emit+0.05 s to +0.14 s (the 683 had already fallen by
    +0.237 s). rewind_keep_s is applied to last_trigger at the first emit;
    None leaves the FSM's 1.0 s cooldown (today's miss).
    """
    config = FsmConfig()
    state = FsmState()
    cams = (0, 1, 2)
    seq = {c: 0 for c in cams}
    emits = []
    emit_t = None
    t = 0.0
    while t <= 3.0 + 1e-9:
        if emit_t is None:
            v = 207 if 1.00 <= t < 1.15 else 0
        else:
            v = 683 if emit_t + 0.05 <= t < emit_t + 0.14 else 0
        pub = {}
        for c in cams:
            seq[c] += 1
            pub[c] = (v, t, seq[c])
        state, actions = tick(pub, state, t, config, post_land_ok=True)
        for a in actions:
            if a["type"] == "emit":
                emits.append(a["apeak"])
                if emit_t is None:
                    emit_t = t
                    if rewind_keep_s is not None:
                        state.last_trigger = t - config.cooldown_s + rewind_keep_s
        t += 0.05
    return emits


def test_tonight_second_burst_swallowed_without_rewind():
    """Today's bug: 0.24 s after an IGNORE emit, peak 683 cannot start an episode."""
    assert _tonight_two_bursts(rewind_keep_s=None) == [207]


def test_tonight_second_burst_emits_after_keep_zero_rewind():
    """keep_s=0 (the shipped default) lets the 683 landing start a new episode."""
    assert _tonight_two_bursts(rewind_keep_s=0.0) == [207, 683]


def test_keep_s_quarter_second_still_swallows_tonight():
    """A 'safer' default of 0.25 s is tonight's miss, shipped. Must not pass."""
    assert _tonight_two_bursts(rewind_keep_s=0.25) == [207]
