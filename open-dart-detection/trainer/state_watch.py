"""State-based dart acceptance — the pure state watcher.

No cameras, no threads, no clock: the host passes numbers in, gets decisions out, and tests drive it
on a fake clock (same shape as `trainer.motion_fsm`). Nothing here imports `model` — the shape test
(is the new content a dart-like line?) is computed by the host and arrives as a per-camera bool.

Three pure steps, in the order the host calls them:

1. `tick(published, state, now, config, lights_quiet=...)` — WHEN to look. Emits `{"type": "still"}`
   once the board has been still (every fresh camera's frame-to-frame change below `still_px`) AND
   the lights quiet for a full `still_s`, then again every `recheck_s` while it stays still (those
   carry `recheck: True`). A dart that landed without any burst is therefore still found on the next
   recheck. Transients decide only when we look, never whether a dart counts.
   **A lights cut:** when the lights light up (a verdict flash, a celebration) on a board that has
   already been still for `cut_min_s` but not yet looked at, the episode ends with one last
   `{"type": "still", "cut": True}` — the host keeps the frames from BEFORE the lights changed.
   the live path's verdict flash lights ~0.45 s after a dart lands, the same moment
   the first look was due, and blocks the lights for ~2.6 s — longer than the gap to the next dart —
   so without the cut the watcher saw 2 of 56 darts on their own.
2. `assess(diff_vs_state, diff_vs_looked, shape_cams, config)` — WHAT to do with a still board,
   given the host's diff of the settled picture against the last ACCEPTED state and against the
   last LOOKED state (None = nothing looked at since the state last advanced):
     "none" — nothing new (≤ look_px vs the state), or this state was already looked at
               (≤ look_px vs the last look). Content hashes cannot do this: a median of noisy frames
               never hashes the same twice (one look per STATE, not per tick).
     "adopt" — small diffuse change (≤ adopt_max) with no dart shape on any camera: lighting drift,
               becomes the new state and is never judged (guard 3).
     "look" — everything else goes to the gate, takeouts included: a pull must reach the gate even
               though it is not a new dart.
3. `throw_allowed(verdict, shape_cams, config)` — after `gate.classify`: a THROW from a look needs
   the dart shape on ≥ `min_shape_cams` cameras, or it is downgraded to IGNORE and the model is never
   asked (guard 1; the reconcile net invented darts from shapeless drift, DETECTION.md §2).
   Every other verdict passes unchanged.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from trainer.gate import IGNORE, THROW

# published[c] = (frame_to_frame_change, ts, seq) — the same latest-value slots motion_fsm reads.
Published = dict[int, tuple[int, float, int]]

NONE, ADOPT, LOOK = "none", "adopt", "look"
NO_SHAPE = "no_shape"


@dataclass(frozen=True)
class WatchConfig:
    still_px: int = 12          # per-camera frame-to-frame change below this = still (0.3 × motion 40)
    still_s: float = 0.25       # how long still + lights quiet before the first look
    recheck_s: float = 1.0      # while it stays still, look again this often (a quiet dart is found)
    look_px: int = 35           # settled change vs a state above this = something new (= _THROW_THRESH)
    adopt_max: int = 150        # shapeless change up to this is lighting, adopted (= _REF_ADOPT_MAX)
    min_shape_cams: int = 2     # cameras that must see a dart-shaped blob for a THROW to stand
    min_fresh_cams: int = 1     # fewer fresh cameras than this = no stillness judged (frozen feed)
    stale_after_s: float = 0.5  # a camera slot older than this is stale (motion_fsm's value)
    cut_min_s: float = 0.12     # still this long when the lights light up = look at the pre-light frames


@dataclass
class WatchState:
    still_since: float | None = None   # when the current still-and-quiet episode began
    last_still_emit: float | None = None


def _fresh(published: Published, now: float, stale_after_s: float) -> dict[int, int]:
    out: dict[int, int] = {}
    for c, slot in published.items():
        if slot is None:
            continue
        value, ts, seq = slot
        if seq <= 0 and ts <= 0.0:
            continue
        if (now - ts) >= stale_after_s - 1e-9:
            continue
        out[c] = int(value)
    return out


def tick(published: Published, state: WatchState, now: float, config: WatchConfig, *,
         lights_quiet: bool = True, allow_cut: bool = True) -> tuple[WatchState, list[dict[str, Any]]]:
    """One watcher step. Returns (new_state, actions); the only action is {"type": "still", ...}.
    `allow_cut=False` (the host's suppress window after a pull) ends an episode without a cut."""
    s = replace(state)
    fresh = _fresh(published, now, config.stale_after_s)
    still = (len(fresh) >= max(1, config.min_fresh_cams)
             and all(v < config.still_px for v in fresh.values()))
    if still and not lights_quiet and allow_cut and s.still_since is not None \
            and s.last_still_emit is None and (now - s.still_since) + 1e-9 >= config.cut_min_s:
        waited = now - s.still_since
        act = {"type": "still", "since": s.still_since, "waited": round(waited, 3),
               "cams": sorted(fresh), "cut": True, "recheck": False}
        s.still_since, s.last_still_emit = None, None
        return s, [act]
    if not (still and lights_quiet):
        # Movement, a lit flash/celebration or a frozen feed ends the episode: the next look
        # waits for a FULL still_s of quiet again.
        s.still_since, s.last_still_emit = None, None
        return s, []
    if s.still_since is None:
        s.still_since = now
    waited = now - s.still_since
    if waited + 1e-9 < config.still_s:
        return s, []
    if s.last_still_emit is None or (now - s.last_still_emit) + 1e-9 >= config.recheck_s:
        recheck = s.last_still_emit is not None
        s.last_still_emit = now
        return s, [{"type": "still", "since": s.still_since, "waited": round(waited, 3),
                    "cams": sorted(fresh), "cut": False, "recheck": recheck}]
    return s, []


def assess(diff_vs_state: int, diff_vs_looked: int | None, shape_cams: int,
           config: WatchConfig) -> str:
    """What a still board is: NONE, ADOPT or LOOK (module docstring, step 2). Diffs are the host's
    max-over-cameras pixel counts of the settled picture against the reference in question."""
    if diff_vs_state <= config.look_px:
        return NONE
    if diff_vs_looked is not None and diff_vs_looked <= config.look_px:
        return NONE
    if shape_cams <= 0 and diff_vs_state <= config.adopt_max:
        return ADOPT
    return LOOK


def throw_allowed(verdict: str, shape_cams: int, config: WatchConfig) -> tuple[str, str | None]:
    """(final_verdict, reason). A THROW without the dart shape on enough cameras becomes IGNORE
    with reason NO_SHAPE; every other verdict passes through with reason None."""
    if verdict == THROW and shape_cams < config.min_shape_cams:
        return IGNORE, NO_SHAPE
    return verdict, None


def pad_count(darts: int, cap: int, closed_early: bool) -> int:
    """Bounce-outs counted at the pull: a visit that closes with fewer darts
    than its cap was short by bounce-outs — unless the game ended it early (a bust or a checkout
    in the x01 family, the checkout ladders' settled attempt, game over), when the missing darts
    were never thrown. Pure: the host says how many darts the board held, the visit's cap and
    whether it closed early."""
    if closed_early:
        return 0
    return max(0, int(cap) - max(0, int(darts)))
