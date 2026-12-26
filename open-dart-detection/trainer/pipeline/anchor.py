"""The empty-board judge (st.empty_anchor: who may write it, and when) and the visit
reference the model diffs against (prev_frames, rebaseline, reconcile)."""
from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING, Protocol

from trainer import params
from trainer.session import SessionState

if TYPE_CHECKING:
    from trainer.context import TrainerContext

FLASH_GATED_WHO = ("confirmed_refresh", "offset_heal", "idle_refresh", "light_change")
ANCHOR_WRITERS = (
    "game_new", "manual_pull", "confirmed_refresh", "tournament_resume",
    "offset_heal", "service_resume", "review_clear", "idle_refresh", "pause_resume",
    "light_change",
)
# Seat-shaped writers only — the rest of ANCHOR_WRITERS stay out of DT_ANCHOR_SEAT_POLICY.
# (every write_anchor / who= site):
#   tournament_resume  resume_board          (online join + tournament resume) → policy; a
#                      start that announces itself then replaces the pending write with the
#                      game_start_lighting recapture (online bull-off LED zoning)
#   service_resume     Pipeline.service_resume                                → policy
#   game_new           start_game             TRANSITION_GUARDED (celebration rainbow)
#   confirmed_refresh  takeout / review       FLASH_GATED + TRANSITION_GUARDED
#   offset_heal        decide_once recheck    FLASH_GATED
#   idle_refresh       idle_ref quiet tick    FLASH_GATED (0 darts, continuous stillness, drift-gated)
#   light_change       light_ref quiet tick   FLASH_GATED (empty board, judge reads empty, two agreeing looks)
#   manual_pull        POST /visit/new        human authority, unconditional
#   review_clear       reset_visit_in_place   human authority, unconditional
#   pause_resume       pause._adopt           quiet + LED-quiet resume, no dart standing (pipeline/pause.py)
SEAT_ANCHOR_WRITERS = ("tournament_resume", "service_resume")
SEAT_ANCHOR_POLICIES = ("immediate", "defer_quiet", "revalidate")
# Anchor write-site audit: a leg-ending takeout's
# confirmed_refresh fires DURING the celebration rainbow (leg_complete /
# game_over → whole-strip rainbow for ocd_wled config.celebrate_s; guard window is
# _CELEBRATE_GUARD_S) — the leg-start hypothesis. game_new has the
# same exposure when the next leg / rematch is started while the previous
# game's rainbow is still burning. Both route through the seat defer machinery:
# keep the prior anchor, mark pending, and land the write from decide_once once
# lighting is quiet (maybe_commit_seat_anchor). Outside a transition window the
# behavior is byte-identical to write_anchor.
TRANSITION_GUARDED_WHO = ("game_new", "confirmed_refresh")


def flash_lit(st, at=None) -> bool:
    at = time.time() if at is None else float(at)
    since = at - float(st.verdict_flash_at or 0.0)
    return 0.0 <= since < float(getattr(params, "_ANCHOR_FLASH_GUARD_S", 1.8))


def celebrate_lit(st, at=None) -> bool:
    at = time.time() if at is None else float(at)
    return at < float(st.celebrate_until or 0.0)


def reset_wedge_state(st):
    st.disputed = False
    st.dispute_reads, st.anchor_suspect = 0, False
    st.dirty_takeout_residuals = []
    st.offset_heal_pending = False
    st.seat_anchor_pending = None


def seat_anchor_policy() -> str:
    """DT_ANCHOR_SEAT_POLICY. Default defer_quiet — read at call time for field A/B."""
    raw = (os.environ.get("DT_ANCHOR_SEAT_POLICY") or "defer_quiet").strip().lower()
    return raw if raw in SEAT_ANCHOR_POLICIES else "defer_quiet"


def _mark_seat_pending(st, who: str, *, reason: str, now: float, elog, policy: str,
                       residual=None):
    st.dirty_new_streak = 0
    st.seat_anchor_pending = {
        "who": who, "requested_at": float(now), "reason": reason, "policy": policy,
    }
    extra = {}
    if residual is not None:
        extra["residual"] = int(residual)
    elog("anchor_write_deferred", who=who, reason=reason, policy=policy, **extra)


def request_seat_anchor(st, frames, who: str, *, elog, reset_wedge=None, policy=None,
                        residual_fn=None, now=None):
    """Apply seat policy. Never sleeps — join/resume stay on the HTTP request.

    immediate: write now (control arm).
    defer_quiet (default): keep prior empty_anchor, pending-commit on a later tick.
    revalidate: write now unless prior exists and board_change(new, prior) is huge
    — then keep prior and pending-retry (no poisoned assignment even briefly).
    """
    if who not in SEAT_ANCHOR_WRITERS:
        raise ValueError("not a seat-shaped writer: %r" % (who,))
    reset_wedge = reset_wedge or (lambda: reset_wedge_state(st))
    policy = policy or seat_anchor_policy()
    if policy not in SEAT_ANCHOR_POLICIES:
        policy = "defer_quiet"
    now = time.time() if now is None else float(now)
    if policy == "immediate":
        return write_anchor(st, frames, who, elog=elog, reset_wedge=reset_wedge)
    if policy == "defer_quiet":
        reset_wedge()
        _mark_seat_pending(st, who, reason="await_quiet_lighting", now=now,
                           elog=elog, policy=policy)
        return False
    prior = st.empty_anchor
    if prior is not None:
        if residual_fn is None:
            from trainer.monitor import board_change as residual_fn
        residual = int(residual_fn(frames, prior))
        reject = int(getattr(params, "_SEAT_REVALIDATE_REJECT_PX", 200))
        if residual >= reject:
            reset_wedge()
            _mark_seat_pending(st, who, reason="revalidate_reject", now=now,
                               elog=elog, policy=policy, residual=residual)
            return False
    return write_anchor(st, frames, who, elog=elog, reset_wedge=reset_wedge)


def lighting_transition(st, at=None) -> str | None:
    """The live lighting-transition reason at `at`, or None when steady.

    Only the celebration rainbow counts here: the verdict flash keeps its own
    dedicated gate (FLASH_GATED_WHO in write_anchor), and steady phase colors
    are static by contract (memory led-phase-colors-poison-vision-anchor)."""
    if celebrate_lit(st, at):
        return "celebration_guard"
    return None


def request_transition_anchor(st, frames, who: str, *, elog, reset_wedge=None,
                              captured_at=None, now=None):
    """game_new / confirmed_refresh: write now unless the celebration rainbow
    is live — then keep the prior anchor and defer via the seat pending
    machinery (committed by maybe_commit_seat_anchor after quiet).

    The deferral reuses st.seat_anchor_pending on purpose: one pending write at
    a time, one commit gate, one elog vocabulary (anchor_write_deferred with
    who + reason), so field logs distinguish the arms. reset_wedge runs on the
    defer path exactly as write_anchor would have run it on success — the old
    game/visit's dispute state must not outlive the boundary that requested the
    refresh."""
    if who not in TRANSITION_GUARDED_WHO:
        raise ValueError("not a transition-guarded writer: %r" % (who,))
    reset_wedge = reset_wedge or (lambda: reset_wedge_state(st))
    now = time.time() if now is None else float(now)
    reason = lighting_transition(st, now)
    if reason is None:
        ok = write_anchor(st, frames, who, captured_at,
                          elog=elog, reset_wedge=reset_wedge)
        if (ok or not frames) and who == "game_new":
            # The game_start publish that follows this write repaints the strip (idle colour ->
            # green / player colour) a few ms after these frames were grabbed, and the trainer
            # cannot know when its LED consumer has landed. Keep this anchor so the game has one
            # at once, and re-capture fresh frames once the lights have settled
            # (_GAME_START_ANCHOR_SETTLE_S, maybe_commit_seat_anchor)..
            st.seat_anchor_pending = {
                "who": who, "requested_at": now,
                "reason": "game_start_lighting", "policy": "recapture_quiet",
                "provisional": st.empty_anchor,   # the anchor this recapture belongs to
            }
            elog("anchor_recapture_scheduled", who=who, reason="game_start_lighting",
                 policy="recapture_quiet")
        return ok
    reset_wedge()
    _mark_seat_pending(st, who, reason=reason, now=now, elog=elog,
                       policy="defer_quiet")
    return False


def _visit_has_darts(st) -> bool:
    if int(st.throw_in_visit or 0) > 0:
        return True
    if st.held:
        return True
    if st.visit_buf:
        return True
    return False


def seat_anchor_ready(st, *, monitor=None, now=None) -> bool:
    pending = st.seat_anchor_pending
    if not pending:
        return False
    now = time.time() if now is None else float(now)
    if pending.get("reason") == "game_start_lighting":
        settle = float(getattr(params, "_GAME_START_ANCHOR_SETTLE_S", 1.5))
    else:
        settle = float(getattr(params, "_CELEBRATE_GUARD_S", 6.0))
    if now - float(pending.get("requested_at") or 0.0) < settle:
        return False
    if flash_lit(st, now) or celebrate_lit(st, now):
        return False
    motion = int(monitor.motion or 0) if monitor is not None else 0
    if motion >= params._THROW_THRESH:
        return False
    if _visit_has_darts(st):
        return False
    return True


def maybe_commit_seat_anchor(st, *, capture_fn, monitor, elog, reset_wedge=None, now=None):
    """Commit a deferred seat write once lighting is quiet. Called from decide_once.

    Do not require celebrate_lit (online-match start is a WLED phase flip, not a
    rainbow). Require: settle elapsed AND not flash_lit AND not celebrate_lit AND
    motion quiet AND no darts already down.
    """
    pending = st.seat_anchor_pending
    if not pending:
        return False
    reset_wedge = reset_wedge or (lambda: reset_wedge_state(st))
    recapture = pending.get("policy") == "recapture_quiet"
    if recapture and st.empty_anchor is not pending.get("provisional"):
        # Superseded: offset_heal, confirmed_refresh or a seat write already replaced the
        # anchor this recapture was scheduled for — under current lighting, by construction.
        # Applying it anyway would re-photograph a boundary that no longer exists and (via
        # reset_wedge) wipe a dirty streak the heal is acting on (CI 0.9.109, slow runner).
        st.seat_anchor_pending = None
        elog("anchor_recapture_dropped", who=pending.get("who"), reason="superseded")
        return False
    if not seat_anchor_ready(st, monitor=monitor, now=now):
        return False
    frames = capture_fn() if capture_fn else None
    if not frames:
        # Asked again after the same wait, not at the next tick: without the monitor each try opens the cameras.
        pending["requested_at"] = time.time() if now is None else float(now)
        return False
    who = pending.get("who") or "tournament_resume"
    # A recapture re-photographs the SAME boundary: the wedge/streak reset belongs to the
    # game_new write that already happened, so it is not repeated here.
    ok = write_anchor(st, frames, who, captured_at=now, elog=elog,
                      reset_wedge=(lambda: None) if recapture else reset_wedge)
    if ok:
        st.seat_anchor_pending = None
        if recapture and not _visit_has_darts(st):
            # Before the first dart the visit reference IS the same empty boundary. Left on the pre-start frames it
            # made the first dart's content_before the lighting difference (1091 -> 1056, delta -35,
            # auto-recorded as a bounce-out).
            st.ref_frames = frames
            elog("ref_recapture", who=who)
    return ok


def write_anchor(st, frames, who: str, captured_at=None, *, elog, reset_wedge=None):
    if who not in ANCHOR_WRITERS:
        raise ValueError("unknown anchor writer: %r" % (who,))
    from trainer.pipeline import pause
    if pause.is_paused(st):
        # Detection is paused (trainer/pipeline/pause.py): a hand is at the board. Whatever this
        # writer would photograph is not the empty board; Resume takes its own reference.
        elog("anchor_write_skipped", who=who, reason="detection_paused")
        return False
    reset_wedge = reset_wedge or (lambda: reset_wedge_state(st))
    if captured_at is not None and who in FLASH_GATED_WHO and flash_lit(st, captured_at):
        elog("anchor_write_skipped", who=who, reason="verdict_flash",
             since_flash_ms=round((float(captured_at)
                                   - float(st.verdict_flash_at or 0.0)) * 1000.0, 1))
        return False
    if not frames:
        # No camera answered. Stored, it would make every later look read "not empty"; the
        # moment itself (a pull, a new game) still ends the old dispute.
        elog("anchor_write_skipped", who=who, reason="no_frames")
        reset_wedge()
        st.dirty_new_streak = 0
        return False
    st.empty_anchor = frames
    from trainer.pipeline import round_ref
    round_ref.on_anchor_write(st, frames, who)
    # Board judge: every empty-anchor write is a confirmed-empty reference for its bank.
    _bj = st.board_judge
    if _bj is not None:
        try:
            _bj.add_empty(frames, who)
        except Exception as e:  # noqa: BLE001 — the judge is advisory; an anchor write must never fail on it
            elog("error", where="board_judge_add_empty", who=who,
                 err="%s: %s" % (type(e).__name__, str(e)[:200]))
    reset_wedge()
    st.dirty_new_streak = 0
    elog("anchor_write", who=who)
    return True


def dirty_streak_suspect(residuals) -> bool:
    k = int(getattr(params, "_OFFSET_STREAK_K", 3))
    cv_lim = float(getattr(params, "_OFFSET_STREAK_CV", 0.15))
    floor = max(params._EMPTY_THRESH * 10, 200)
    if len(residuals) < k:
        return False
    window = [int(r) for r in residuals[-k:]]
    mean = sum(window) / float(len(window))
    # SMALL steady offset (a dart knocked the number ring, every later pull read ~94-114 against the
    # anchor). Under the LED-sized floor below, but steady within a few tens of px from 2x _EMPTY_THRESH up: the empty
    # scene itself changed. A dart left in the board reads >= ~500 and does not repeat this flat.
    small_floor = float(getattr(params, "_OFFSET_SMALL_FLOOR", params._EMPTY_THRESH * 2))
    small_tol = float(getattr(params, "_OFFSET_SMALL_TOL", 30))
    if (all(r >= small_floor for r in window) and max(window) < floor
            and (max(window) - min(window)) <= max(small_tol, cv_lim * mean)):
        return True
    if any(r < floor for r in window):
        return False
    if mean <= 0:
        return False
    if (max(window) - min(window)) / mean < cv_lim:
        return True
    climbing = all(window[i] >= window[i - 1] * 0.95 for i in range(1, len(window)))
    return bool(climbing and window[-1] > window[0] * 1.05)


def clear_should_heal_offset(retry_residuals, takeout_residuals) -> bool:
    if not takeout_residuals or not retry_residuals:
        return False
    if not dirty_streak_suspect(retry_residuals):
        return False
    last_t = int(takeout_residuals[-1])
    last_r = int(retry_residuals[-1])
    if last_t <= 0:
        return False
    if last_r > last_t * 1.5 and (last_r - last_t) > 400:
        return False
    return True


def empty_reference(st) -> dict:
    """What the cleared/pull comparisons diff against: the empty anchor, or the visit's reference
    in a session that has none (the pre-0.5.1 fallback). A session with neither has nothing to
    compare to, so this raises (it used to fail inside board_change on the None) rather than
    hand back an empty dict, which board_change would read as "the board is empty"."""
    ref = st.empty_anchor if st.empty_anchor else st.ref_frames
    if ref is None:
        raise RuntimeError("no empty-board reference: empty_anchor and ref_frames are both unset")
    return ref


def prev_frames(st):
    # A resume with darts standing re-read the board (trainer/pipeline/pause.py): until a dart comes
    # or goes, that picture is the board the next dart lands on.
    from trainer.pipeline import pause
    pr = pause.ref_frames(st)
    if pr is not None:
        return pr
    #  first: a dart buffered out of turn is physically IN the board and is strictly
    # newer than anything in st.held (the buffer only fills after our visit closed), so it
    # is the reference the next proposal must diff against. Skipping it would localise the
    # following dart against a board that is missing one.
    # A dart flagged `pulled` (parked, then pulled out before its turn) is
    # not in the board any more: its frames are no reference for anything.
    for h in reversed(st.pending_out_of_turn or ()):
        if h.get("frames") is not None and not h.get("pulled"):
            return h["frames"]
    for h in reversed(st.held):
        if h.get("frames") is not None and not h.get("pulled"):
            return h["frames"]
    return st.visit_frames[-1] if st.visit_frames else st.ref_frames


def capture_clean_board(st, frames=None, *, tries=None, wait_s=None, who="clean_board",
                        capture_fn=None, monitor=None, elog=None):
    from trainer.monitor import board_change as _bc
    elog = elog or (lambda *a, **k: None)
    n_try = int(tries if tries is not None
                else getattr(params, "_CLEAN_BOARD_TRIES", 4))
    pause = float(wait_s if wait_s is not None
                  else getattr(params, "_CLEAN_BOARD_WAIT_S", 1.0))
    n_try = max(1, n_try)
    has_judge = st.empty_anchor is not None
    # Board judge (failsafe "if the game start capture is off ... wait, and capture again"):
    # when it holds known-empty pictures, emptiness is read against the NEAREST of them inside the playing area; the
    # single-anchor reading is still logged beside it.
    _bj = st.board_judge
    _bj = _bj if (_bj is not None and getattr(_bj, "enabled", False) and getattr(_bj, "bank", None)) else None
    has_judge = has_judge or _bj is not None
    best, best_resid = frames, None
    last = frames
    resid_hist: list[int] = []
    last_motion_ok = True
    for attempt in range(n_try):
        cur = frames if (attempt == 0 and frames is not None) else (
            capture_fn() if capture_fn else None)
        if not cur:
            if monitor is None:
                # The capture was tried just now: there are no cameras to wait for, and without a
                # picture nothing says the board is not empty.
                elog(who, ok=False, verified=False, attempts=attempt + 1, reason="no_frames")
                return {}, None, None, resid_hist
            if attempt + 1 < n_try and pause > 0:
                time.sleep(pause)
            continue
        last = cur
        residual = None
        residual_anchor = int(_bc(cur, st.empty_anchor)) if st.empty_anchor is not None else None
        if has_judge:
            residual = residual_anchor
            if _bj is not None:
                try:
                    _je = _bj.empty_change(cur)
                except Exception:
                    _je = None
                if _je is not None:
                    residual = int(_je)
        motion = int(monitor.motion or 0) if monitor is not None else 0
        motion_ok = motion < params._THROW_THRESH
        last_motion_ok = motion_ok
        if residual is not None:
            resid_hist.append(residual)
            if best is None or best_resid is None or residual < best_resid:
                best, best_resid = cur, residual
        else:
            best, best_resid = cur, residual
        if has_judge:
            if residual is not None and residual < params._EMPTY_THRESH and motion_ok:
                elog(who, ok=True, verified=True, attempts=attempt + 1,
                     residual=residual, motion=motion, residual_anchor=residual_anchor,
                     judge=_bj is not None)
                if attempt > 0:
                    print("[trainer] clean board after %d try(s) residual=%s motion=%d"
                          % (attempt + 1, residual, motion), flush=True)
                return cur, True, residual, resid_hist
        else:
            if motion_ok:
                elog(who, ok=True, verified=False, attempts=attempt + 1,
                     residual=None, motion=motion)
                return cur, None, None, resid_hist
        frames = None
        if attempt + 1 < n_try:
            print("[trainer] board not clean (residual=%s motion=%d) — wait %.1fs "
                  "(%d/%d) [%s]" % (residual, motion, pause, attempt + 1, n_try, who),
                  flush=True)
            if pause > 0:
                time.sleep(pause)
    out = best if (has_judge and best is not None) else (last or best or {})
    elog(who, ok=False, verified=has_judge, attempts=n_try, residual=best_resid,
         reason=("gave_up_still_dirty" if has_judge else "no_judge_motion_noisy"),
         residuals=list(resid_hist), motion_ok=last_motion_ok)
    print("[trainer] ⚠ clean-board gave up after %d tries residual=%s [%s]"
          % (n_try, best_resid, who), flush=True)
    return out, (False if has_judge else None), best_resid, resid_hist


class ReconcileHost(Protocol):
    """What reconcile needs — trainer.pipeline.core.Pipeline in production."""
    st: SessionState
    ctx: "TrainerContext"

    def rebaseline(self) -> None: ...


def rebaseline(st, monitor):
    frames = monitor.snapshot()
    if not frames:
        return
    if st.held:
        st.held[-1]["frames"] = frames
    elif st.visit_frames:
        st.visit_frames[-1] = frames
    else:
        st.ref_frames = frames
    monitor.reset_peak()
    print("[trainer] board drifted with no motion -> re-baselined (no dart invented)", flush=True)


def reconcile(p: ReconcileHost):
    st, monitor, elog = p.st, p.ctx.monitor, p.ctx.elog
    if not params.RECONCILE_ON:
        return None
    if monitor is None:
        return None
    now = time.time()
    if now - st.reconciled_at < params.RECONCILE_EVERY_S:
        return None
    if monitor.motion >= params.RECONCILE_QUIET_PX:
        return None
    if not st.ref_frames:
        return None
    st.reconciled_at = now
    cheap = monitor.latest(0)
    if not cheap:
        return None
    from trainer.monitor import board_change
    bc = board_change(cheap, prev_frames(st))
    if bc < params._THROW_THRESH:
        return None
    peak = monitor.peak_since_ref
    if peak is not None and peak < params.RECONCILE_MIN_PEAK:
        p.rebaseline()
        elog("drift", board_change=bc, peak_motion=peak, thresh=params._THROW_THRESH,
             reason="board drifted with NO motion — re-baselined, not a dart")
        return None
    frames = monitor.snapshot()
    elog("reconcile", motion=monitor.motion, held=len(st.held), board_change=bc,
         thresh=params._THROW_THRESH, reason="board changed but motion never fired")
    print("[trainer] reconcile: board changed with no motion event -> handing it to /poll",
          flush=True)
    return frames or None
