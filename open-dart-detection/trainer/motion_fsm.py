"""Pure detection FSM — no cameras, no threads, no wall clock.

The FSM used to live inside ONE camera's reader thread (`if c == 0:` in monitor.py), which made
system detection rate equal that camera's frame rate and collapsed that camera under load.

`tick()` is the whole decision surface. The CameraMonitor FSM thread copies published
motion/masks under the lock, computes optional composite `b_now`, calls `tick`, then applies
the returned actions (emit, near-miss, segmenter snapshot). Tests drive `tick` on a fake clock.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

# Keep in sync with trainer.monitor.NEAR_MISS_FRAC (monitor re-exports the same value).
NEAR_MISS_FRAC = 0.35

# Healthy 20 Hz parity with the old frame-count hysteresis. Old code: settle_low += 1 each
# low sample, fire when settle_low >= min_settled(3). That fires on the *third* consecutive
# low sample — wall time from first low = (3 - 1) * motion_period = 0.10 s, NOT 3 * period.
# (3 * 0.05 = 0.15 was an off-by-one in the first design draft; it would wait one extra tick.)
# Split from min_post_land_frames — that one stays frame-counted for median_burst majority-vote
# safety.
DEFAULT_SETTLE_LOW_S = 0.10
DEFAULT_STALE_AFTER_S = 0.5
DEFAULT_MIN_POST_LAND_FRAMES = 3


def settled_for(since_ts: float | None, now: float, need_s: float) -> bool:
    """Time-based twin of settled_now: True once `need_s` has elapsed since `since_ts`."""
    if since_ts is None:
        return False
    # 1e-9 absorbs binary float noise (e.g. 1.10 - 1.0 vs 0.10).
    return (now - since_ts) + 1e-9 >= max(0.0, need_s)


def pick_trigger(a_now, b_now, driver, thresh_a, thresh_b):
    """Normalized trigger level. A (per-cam MAX, camera px) and B (composite, board px) are on
    DIFFERENT pixel scales, so they are never compared raw — each is divided by its OWN threshold and
    the FSM fires at >= 1.0. `union` is then a scale-correct OR (max of the normalized arms). b_now
    None => B unavailable (no calibration / DT_COMPOSITE=0) => degrade to maxcam."""
    na = (a_now / thresh_a) if thresh_a else 0.0
    if b_now is None:
        return na
    nb = (b_now / thresh_b) if thresh_b else 0.0
    if driver == "composite":
        return nb
    if driver == "union":
        return max(na, nb)
    return na          # maxcam (default)


@dataclass(frozen=True)
class FsmConfig:
    motion_thresh: int = 40
    composite_thresh: int = 139
    driver: str = "maxcam"
    settle_s: float = 0.25
    cooldown_s: float = 1.0
    settle_max_s: float = 1.25
    settle_low_s: float = DEFAULT_SETTLE_LOW_S
    # Frame-typed on purpose — host uses this for _settled_frames; tick does not convert it.
    min_post_land_frames: int = DEFAULT_MIN_POST_LAND_FRAMES
    stale_after_s: float = DEFAULT_STALE_AFTER_S
    near_miss_frac: float = NEAR_MISS_FRAC
    # Re-arm at the cooldown's edge when motion at or over the trigger was refused by it. Off here so the pure FSM stays today's; the trainer passes
    # DT_COOLDOWN_REARM (params.COOLDOWN_REARM, default on).
    cooldown_rearm: bool = False


@dataclass
class FsmState:
    phase: str = "idle"          # "idle" | "moving"
    last_trigger: float = -1e9
    suppress_until: float = 0.0
    low_since: float = 0.0       # wall-clock when trig first dropped below 1.0 while moving
    low_trig_since: float | None = None  # wall-clock when trig first dropped below 1.0 (hysteresis)
    npeak: float = 0.0
    apeak: int = 0
    a_run: int = 0
    b_run: int | None = None
    peak_since_ref: int = 0
    last_motion_ts: float = 0.0
    a_now: int = 0
    b_now: int | None = None
    motion: int = 0
    nm_armed: bool = False
    nm_peak: float = 0.0
    seg_armed: bool = False
    # The cooldown re-arm (cooldown_rearm): the first tick at or over the trigger the cooldown
    # refused (0.0 = none), and that burst's peaks. Never recorded under a suppress, cleared at every
    # emit, every episode start, and by the host's suppress() / release_cooldown().
    blocked_at: float = 0.0
    blocked_peak: int = 0
    blocked_npeak: float = 0.0
    # Set when the running episode was started by the re-arm; carried on its emit, then cleared.
    rearm: dict | None = None
    # per-cam excluded-stale tick counts (observability)
    stale_ticks: dict = field(default_factory=dict)

    def copy(self) -> "FsmState":
        return replace(self, stale_ticks=dict(self.stale_ticks))

    def forget_blocked(self) -> None:
        self.blocked_at = 0.0
        self.blocked_peak = 0
        self.blocked_npeak = 0.0


# published[c] = (motion_value, ts, seq)
Published = dict[int, tuple[int, float, int]]


def select_fresh(published: Published, now: float, stale_after_s: float
                 ) -> tuple[dict[int, int], list[int], list[int]]:
    """Return (fresh_values, never_published_or_stale_cams, all_known_cams).

    A camera that has never published (seq==0 and ts==0 and we treat absent) is excluded.
    Convention: missing key or (value, 0.0, 0) with no real publish → excluded as never.
    """
    fresh: dict[int, int] = {}
    excluded: list[int] = []
    cams = sorted(published)
    for c, slot in published.items():
        if slot is None:
            excluded.append(c)
            continue
        value, ts, seq = slot
        if seq <= 0 and ts <= 0.0:
            excluded.append(c)
            continue
        if (now - ts) >= stale_after_s - 1e-9:
            excluded.append(c)
            continue
        fresh[c] = int(value)
    return fresh, excluded, cams


def tick(published: Published, state: FsmState, now: float, config: FsmConfig,
         *, b_now: int | None = None,
         post_land_ok: bool | None = True) -> tuple[FsmState, list[dict[str, Any]]]:
    """One pure FSM step.

    Parameters
    ----------
    published: per-camera (value, ts, seq) latest-value slots
    state: previous FsmState (not mutated; a new state is returned)
    now: fake or real wall-clock seconds
    config: thresholds and time constants
    b_now: optional composite arm (precomputed by host); None => maxcam-only
    post_land_ok: when the moving phase has waited settle_s:
        True — host has enough post-land frames (or test forces emit)
        False — still waiting; stay in moving
        None — same as False (host has not checked yet)

    Returns (new_state, actions) where each action is a dict with a "type" key:
      near_miss | segment | motion_start | flight_peak | emit | emit_wait | freeze_skip
      | cooldown_rearm (cooldown_rearm only: the FSM re-armed at a cooldown's edge)
    """
    s = state.copy()
    actions: list[dict[str, Any]] = []

    fresh, excluded, _cams = select_fresh(published, now, config.stale_after_s)
    for c in excluded:
        s.stale_ticks[c] = int(s.stale_ticks.get(c, 0)) + 1

    if not fresh:
        # Freeze guard: no trigger evaluation, no emit.
        actions.append({"type": "freeze_skip", "excluded": list(excluded)})
        return s, actions

    a_now = max(fresh.values())
    trig = pick_trigger(a_now, b_now, config.driver,
                        config.motion_thresh, config.composite_thresh)

    s.a_now, s.b_now, s.motion = a_now, b_now, a_now
    if a_now >= config.motion_thresh * 0.3:
        s.last_motion_ts = now
    if a_now > s.a_run:
        s.a_run = a_now
    if b_now is not None and (s.b_run is None or b_now > s.b_run):
        s.b_run = b_now
    if a_now > s.peak_since_ref:
        s.peak_since_ref = a_now

    # --- low-trig hysteresis (time-based) ---
    if trig < 1.0:
        if s.low_trig_since is None:
            s.low_trig_since = now
    else:
        s.low_trig_since = None
    low_settled = settled_for(s.low_trig_since, now, config.settle_low_s)

    # --- near-miss ---
    if config.near_miss_frac <= trig < 1.0:
        s.nm_armed = True
        if trig > s.nm_peak:
            s.nm_peak = trig
    if trig >= 1.0:
        s.nm_armed = False
        s.nm_peak = 0.0
    elif s.nm_armed and low_settled:
        actions.append({
            "type": "near_miss",
            "ts": now,
            "trig_peak": round(s.nm_peak, 3),
            "peak_a": int(s.a_run),
            "peak_b": (int(s.b_run) if s.b_run is not None else None),
            "thresh_a": int(config.motion_thresh),
            "thresh_b": int(config.composite_thresh),
            "driver": config.driver,
        })
        s.nm_armed = False
        s.nm_peak = 0.0

    # --- segmenter (shadow; cooldown-decoupled) ---
    if trig >= 1.0:
        s.seg_armed = True
    elif s.seg_armed and low_settled:
        # low_trig_since is the true start of the low window — not ticks * period.
        landed = s.low_trig_since if s.low_trig_since is not None else now
        actions.append({"type": "segment", "landed_at": landed})
        s.seg_armed = False

    # --- live trigger FSM ---
    if s.phase == "idle":
        suppressed = not now > s.suppress_until
        cooling = not now - s.last_trigger > config.cooldown_s
        if suppressed:
            s.forget_blocked()        # the pull's blind window governs alone: nothing is remembered
        if trig >= 1.0 and not cooling and not suppressed:
            s.forget_blocked()        # a burst still moving at the edge: the ordinary episode, once
            s.rearm = None
            s.phase = "moving"
            s.npeak = trig
            s.apeak = a_now
            s.low_since = 0.0
            actions.append({
                "type": "motion_start",
                "ts": now,              # the dart arriving: the start of landing -> visible
                "a_now": a_now,
                "b_now": b_now,
                "driver": config.driver,
            })
            actions.append({"type": "flight_peak"})
        elif config.cooldown_rearm and not suppressed:
            if trig >= 1.0:
                # Refused by the cooldown. The emit already waited settle_s of quiet, so this is a
                # separate burst: a dart, a hand, or light over the trigger. Remember it.
                if not s.blocked_at:
                    s.blocked_at = now
                s.blocked_peak = max(s.blocked_peak, a_now)
                s.blocked_npeak = max(s.blocked_npeak, trig)
            elif not cooling and s.blocked_at:
                # The edge, and the board is quiet: settle and read it as any episode. Never a
                # dart by itself — the decide path judges the read (rearm-marked emit).
                s.rearm = {"blocked_at": s.blocked_at, "blocked_peak": int(s.blocked_peak),
                           "edge_at": now}
                actions.append({"type": "cooldown_rearm", "ts": s.blocked_at,
                                "peak": int(s.blocked_peak), "at": now})
                s.phase = "moving"
                s.npeak = s.blocked_npeak
                s.apeak = s.blocked_peak
                s.low_since = now
                s.forget_blocked()
    elif s.phase == "moving":
        if trig > s.npeak:
            s.npeak = trig
            actions.append({"type": "flight_peak"})
        if a_now > s.apeak:
            s.apeak = a_now
        if trig < 1.0:
            if s.low_since == 0.0:
                s.low_since = now
            elif now - s.low_since >= config.settle_s:
                waited = now - s.low_since
                # Enough post-land frames? Host supplies the answer; tests force True.
                ready = post_land_ok is True
                if not ready and waited < config.settle_max_s:
                    # stay moving; low_since NOT reset
                    actions.append({
                        "type": "emit_wait",
                        "landed_at": s.low_since,
                        "apeak": s.apeak,
                        "waited": waited,
                    })
                else:
                    actions.append({
                        "type": "emit",
                        "landed_at": s.low_since,
                        "apeak": s.apeak,
                        "waited": waited,
                        "a_run": s.a_run,
                        "b_run": s.b_run,
                        "fallback_min_frames": 1 if not ready else config.min_post_land_frames,
                        "rearm": s.rearm,
                    })
                    # episode-peak snapshot then reset run peaks
                    s.a_run = 0
                    s.b_run = 0 if b_now is not None else None
                    s.last_trigger = now
                    s.phase = "idle"
                    s.low_since = 0.0
                    s.npeak = 0.0
                    s.apeak = 0
                    s.rearm = None
                    s.forget_blocked()
        else:
            s.low_since = 0.0

    return s, actions
