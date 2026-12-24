"""The pure classification gate.

One function decides what a settled event WAS — throw, takeout, ignore, disputed, defer —
from numbers alone. No I/O, no side effects (purity test-enforced): that is what lets the
cascade's numbers be table-driven fixtures.

Inputs are judged against TWO references with different contracts:
  - inc vs the BASELINE (incremental; "did anything change")
  - empty_change vs the ANCHOR, max-aggregated (cleared test — any camera still seeing
                     content vetoes "cleared")
  - content_before/ vs the ANCHOR, sum-aggregated (direction — a removed dart changes as
    content_after many pixels as an added one under max, so direction needs sum)

Evaluation order is TOTAL and normative: defer, cleared, pull, disputed-visit-full,
throw, ignore.
"""
from __future__ import annotations

THROW = "throw"
TAKEOUT = "takeout"
IGNORE = "ignore"
DISPUTED = "disputed"
DEFER = "defer"

# Disabled until a measured floor is chosen — the vote mechanism ships dark.
FPS_FLOOR: float | None = None


def aggregate(per_cam: dict, fps: dict, floor: float | None, agg: str):
    """Aggregate per-camera readings over fps-eligible cams.

    A camera below `floor` at settle time lost its vote (stale/smeared settle frames drove
    cascade stage 1). A camera with NO fps reading stays eligible — absence of telemetry is
    not evidence of staleness. Returns None when every camera is disqualified: the caller
    must defer, never guess."""
    eligible = [v for cam, v in per_cam.items()
                if floor is None or (f := fps.get(cam)) is None or f >= floor]
    if not eligible:
        return None
    return max(eligible) if agg == "max" else sum(eligible)


def cleared_vs_anchor(empty_change, empty_thresh) -> bool:
    """Rule 2's cleared test: the board matches the true anchor. Shared with the pipeline's
    awaiting_pull residual-clear branch so the definition cannot drift from the classifier."""
    return empty_change is not None and empty_change < int(empty_thresh)


def toward_anchor(content_before, content_after, pull_ratio) -> bool:
    """Rule 3's direction test: content moved TOWARD the anchor by ratio (a ratio, not "any
    drop" — a hand occluding the board can add pixels while a dart leaves). Shared with the
    pipeline's awaiting_pull residual-clear branch."""
    return (content_before is not None and content_after is not None
            and content_before > 0 and content_after < content_before * float(pull_ratio))


def classify(inc, empty_change, content_before, content_after, fps,
             throw_in_visit: int, visit_full: bool, *,
             floor: float | None = FPS_FLOOR,
             empty_thresh: int, throw_thresh: int, pull_ratio: float,
             dispute_min_inc: int | None = None,
             dispute_min_content_frac: float | None = None) -> str:
    # 1. all cams below floor -> defer (also: any input the builder could not aggregate)
    if floor is not None and fps and all(v is not None and v < floor for v in fps.values()):
        return DEFER
    if inc is None or empty_change is None or content_before is None or content_after is None:
        return DEFER
    darts_down = throw_in_visit > 0
    # 2. cleared: board matches the true anchor (can't take out an empty visit — 0.3.8 guard)
    if cleared_vs_anchor(empty_change, empty_thresh) and darts_down:
        return TAKEOUT
    # 3. pull: content moved TOWARD the anchor by ratio
    toward = toward_anchor(content_before, content_after, pull_ratio)
    if toward and darts_down:
        return TAKEOUT
    # 4. visit-full motion that is neither cleared nor a ratio-pull is DISPUTED — never an
    #    auto re-anchor (the old "forced takeout (visit full, stale ref)" wrote the anchor
    # from a dart-laden board; that path is what this closes)
    if visit_full and inc >= throw_thresh:
        # ...when something really moved. A small change with the darts' content still in
        # place is the player walking up (13 of 13 prompts, one camera,
        # inc 69-85, content -2..-6 %, a real pull 2-10 s later every time). Asking there is
        # noise; the real pull is a takeout by rules 2/3 when it comes. None = no floor.
        moved = (dispute_min_content_frac is None or content_before <= 0
                 or abs(content_after - content_before) >= content_before * float(dispute_min_content_frac))
        big = dispute_min_inc is None or inc >= int(dispute_min_inc)
        if dispute_min_inc is None and dispute_min_content_frac is None:
            return DISPUTED
        if big or (dispute_min_content_frac is not None and moved):
            return DISPUTED
        return IGNORE
    # 5. throw: something landed AND content did not move toward empty
    if inc >= throw_thresh and not toward:
        return THROW
    # 6. nothing meaningful
    return IGNORE


def bounce_advisory(*, peak, content_before, content_after,
                    peak_thresh: int, content_delta_max: int,
                    content_delta_min: int | None = None) -> bool:
    """Motion + no stuck content → this settle is a bounce-out candidate.

    After maxcam (0.3.79), `inc` is almost always high on a real bounce, so the IGNORE-path
    detector (`inc < _THROW_THRESH` + big peak) never fires mid-visit. Content delta vs the
    previous settle still matches the physical definition: something hit, nothing stuck.

    A large *negative* delta is the opposite of that: content left the board (pull still
    settling). auto-bounced leftover post-takeout motion at Δ=-409/-513/-562.
    `content_delta_min` (None = no floor) rejects those.

    Callers (pipeline THROW path) auto-record onto the batch card when AUTO_BOUNCE is on —
    held, not committed, same undo model as IGNORE auto-bounce. Thresholds are per-rig and
    meant to be retuned from field corrections (`review_bounce` vs `auto_bounce` anomalies).
    """
    if peak is None or content_before is None or content_after is None:
        return False
    if int(peak) < int(peak_thresh):
        return False
    delta = int(content_after) - int(content_before)
    if delta > int(content_delta_max):
        return False
    if content_delta_min is not None and delta < int(content_delta_min):
        return False
    return True
