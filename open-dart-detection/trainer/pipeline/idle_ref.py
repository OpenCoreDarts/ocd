"""Quiet 0-dart idle reference refresh.

When a game sits open at 0 darts for minutes (especially after a cold `camera_wake` from standby,
or during slow daylight changes), USB camera lenses/sensors warm up and radially expand by ~0.6-0.8 px
at 1280x720 while `board_change()` at 320x180 still reads 0 px. Diffing dart 1 against the stale
cold reference lights up the whole board's wires/numbers and drowns out the dart (after a 16m45s
cold-wake wait, dart 1 in S20 was served as a MISS).

On quiet decide ticks with 0 darts down and continuous stillness, roll `st.ref_frames`,
`st.empty_anchor`, and (when no throw exists in the round yet) the stored `round-NNNN/reference`
forward every `DT_IDLE_REF_EVERY_S`. Never absorbs a dart: requires `eff_drift < _EMPTY_THRESH`, or
`eff_drift < IDLE_REF_MAX_DRIFT` with `peak_since_ref < RECONCILE_MIN_PEAK` (zero motion)."""
from __future__ import annotations

import time
from typing import Any
from pathlib import Path

from trainer import params


def _bc(a, b) -> int | None:
    """board_change, or None when frames cannot be compared (fail closed)."""
    from trainer.monitor import board_change
    try:
        return int(board_change(a, b))
    except Exception:  # noqa: BLE001 — unreadable frame must never overwrite a reference
        return None


def _eligible(pipe, *, allow_occlusion: bool = False) -> bool:
    """True when the board is in a clean, trusted 0-dart idle state safe to refresh."""
    st = pipe.st
    if not st.ref_frames or st.empty_anchor is None:
        return False
    if pipe.darts_down_now() != 0:
        return False
    if (st.held or st.visit_frames or st.pending_out_of_turn or st.revert_open
            or st.awaiting_pull or st.pull_owed or st.disputed or st.dirty_new_streak
            or st.seat_anchor_pending is not None or st.takeout_recheck is not None
            or st.takeout_confirm is not None or st.pending_takeout is not None
            or st.recheck_dart is not None or st.offset_heal_pending
            # an obstruction was discarded and has not been seen leaving (decide._on_occlusion):
            # whatever stands in front of the board is never the board's empty picture
            or (st.occlusion_at is not None and not allow_occlusion)):
        return False
    rec_rr = getattr(st, "round_ref", None)
    if rec_rr is not None and rec_rr.get("state") == "pending":
        return False
    return True


def quiet_now(pipe) -> bool:
    """Motion- and LED-quiet, and no settle in progress."""
    monitor = pipe.ctx.monitor
    if monitor is None:
        return False
    motion = int(monitor.motion or 0)
    return (
        motion < int(params.RECONCILE_QUIET_PX)
        and not pipe.flash_lit()
        and not pipe.celebrate_lit()
        and monitor.spec_frames() is None
    )


def commit_empty(pipe, nb, who: str, now: float, *, retake_where: str) -> tuple[bool, bool]:
    """Take `nb` as the empty picture: anchor, visit reference, stored round reference, peak reset.

    Returns (anchor_written, stored_ok). The stored round reference is retaken only when the
    round has no throw yet, so a later dart still diffs against the picture it landed on.
    """
    st, ctx = pipe.st, pipe.ctx
    if not pipe.write_anchor(nb, who, captured_at=now):
        return False, False
    st.ref_frames = nb
    stored_ok = False
    if st.round_dir is not None and st.throw_in_visit == 0 and not st.record_used:
        from trainer import throw_store
        try:
            throw_store.retake_reference(Path(st.round_dir), nb)
            stored_ok = True
        except throw_store.StageWriteError as e:
            ctx.elog("error", where=retake_where, err=str(e)[:200])
    monitor = ctx.monitor
    if monitor is not None:
        monitor.reset_peak()
    return True, stored_ok


def _clear_quiet(st) -> None:
    rec = getattr(st, "idle_ref", None)
    if rec is not None:
        rec["quiet_since"] = None


def on_activity(st) -> None:
    """Reset the continuous-quiet clock whenever a non-quiet tick or event occurs."""
    _clear_quiet(st)


def tick(pipe) -> bool:
    """One quiet-tick check. Returns True when the idle reference was refreshed."""
    every_s = float(params.IDLE_REF_EVERY_S or 0.0)
    if every_s <= 0.0:
        return False
    st, ctx = pipe.st, pipe.ctx
    monitor = ctx.monitor
    if monitor is None:
        return False
    if not _eligible(pipe):
        # Release any held frame dict reference when leaving 0-dart idle.
        if getattr(st, "idle_ref", None) is not None:
            st.idle_ref = None
        return False

    now = time.time()
    rec: dict[str, Any] | None = getattr(st, "idle_ref", None)
    if rec is None or rec.get("ref") is not st.ref_frames:
        # New reference (game start, resume, takeout, ref_recapture, ref_adopt, or prior refresh):
        # start the freshness clock from now.
        rec = {"ref": st.ref_frames, "ref_at": now, "quiet_since": None}
        st.idle_ref = rec

    # Continuous motion- and LED-quiet check (also refuses while a settle is in progress).
    if not quiet_now(pipe):
        rec["quiet_since"] = None
        return False
    if rec["quiet_since"] is None:
        rec["quiet_since"] = now

    age_s = now - float(rec["ref_at"])
    quiet_s = now - float(rec["quiet_since"])
    if age_s < every_s or quiet_s < float(params.IDLE_REF_QUIET_S):
        return False

    nb = monitor.recent_board()
    if not nb:
        return False

    drift = _bc(nb, st.ref_frames)
    anchor_drift = _bc(nb, st.empty_anchor)
    if drift is None or anchor_drift is None:
        rec["ref_at"] = now
        return False
    eff_drift = max(drift, anchor_drift)

    peak = monitor.peak_since_ref
    zero_motion = peak is not None and int(peak) < int(params.RECONCILE_MIN_PEAK)
    empty_ok = eff_drift < int(params._EMPTY_THRESH)
    light_ok = zero_motion and eff_drift < int(params.IDLE_REF_MAX_DRIFT)
    if not (empty_ok or light_ok):
        # Refuse: something non-empty changed (possibly a dart missed by motion).
        # Advance ref_at so we do not re-check on every 400 ms tick.
        rec["ref_at"] = now
        ctx.elog("idle_ref_skipped", drift=int(drift), anchor_drift=int(anchor_drift),
                 age_s=round(age_s, 1), peak=peak, round_idx=st.round_idx)
        return False

    # Commit the refreshed baseline (in-memory ref + empty anchor + stored round reference).
    wrote, stored_ok = commit_empty(pipe, nb, "idle_refresh", now, retake_where="idle_ref_retake")
    if not wrote:
        rec["quiet_since"] = None
        return False
    st.idle_ref = {"ref": nb, "ref_at": now, "quiet_since": now}
    ctx.elog("idle_ref_refresh", drift=int(drift), anchor_drift=int(anchor_drift),
             age_s=round(age_s, 1), peak=peak, stored=stored_ok, round_idx=st.round_idx)
    return True
