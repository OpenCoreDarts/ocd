"""Takeouts: execute one (flush the held visit, re-reference, arm the recheck), the
pull-confirmation wait, and the dispute-timeout probe."""
from __future__ import annotations

import copy
import time
from typing import TYPE_CHECKING, Protocol

from trainer import params
from trainer.games.base import DARTS_PER_VISIT
import trainer.pipeline.anchor as pipeline_anchor
from trainer.session import SessionState

if TYPE_CHECKING:
    from trainer.pipeline.decide import PollResult
    from trainer.context import TrainerContext


class TakeoutHost(Protocol):
    """What do_takeout needs — trainer.pipeline.Pipeline in production."""
    st: SessionState
    ctx: "TrainerContext"
    takeout_stats: dict              # forensics counters, surfaced on /status

    def commit_held(self, frames_at_pull=None) -> list: ...
    def pub(self, ev_type: str, **data) -> None: ...
    def begin_visit(self, frames, suppress_s, ref_check=None, pull_emit=None) -> None: ...
    def request_transition_anchor(self, frames, who: str, captured_at=None): ...
    def game_view(self) -> dict: ...
    def do_takeout(self, ev, reason, numbers, suppress_s: float | None = None,
                   pull_emit=None) -> PollResult: ...


def visit_snapshot(st) -> dict:
    """The visit/game world a revert restores — always taken BEFORE held darts are committed."""
    return {
        "game": copy.deepcopy(st.game), "history": list(st.history),
        "ref_frames": st.ref_frames, "empty_anchor": st.empty_anchor,
        "held": [dict(h) for h in st.held], "round_dir": st.round_dir,
        "round_idx": st.round_idx, "visit_buf": list(st.visit_buf),
        "visit_frames": list(st.visit_frames), "throw_in_visit": st.throw_in_visit,
        "finished": st.finished,
        "throws_in_session": st.throws_in_session,
        # what the commit will FLUSH: commit_held keeps DARTS_PER_VISIT, so a 4-dart card must not
        # make a revert void a valid row of the previous visit
        "n_flushed": min(len(st.held), DARTS_PER_VISIT),
        "run_id": st.run_id,
        "round_ref": getattr(st, "round_ref", None),          # the restored round's stored-reference state, not the next one's
    }


def drop_refused_tail(snap, refused: int):
    """A revert snapshot is taken before the card is committed. A dart the game then refused
    was not flushed as a counted throw, so the snapshot must not claim it: a revert would
    otherwise fail to pair the card and void a throw the refused dart never wrote."""
    if snap is None or refused <= 0:
        return snap
    held = list(snap.get("held") or [])
    snap["held"] = held[:-refused] if refused < len(held) else []
    snap["n_flushed"] = max(0, int(snap.get("n_flushed") or 0) - refused)
    return snap


def refused_on_commit(p) -> int:
    """How many tail darts the last commit_held left uncounted because the game refused them."""
    batch = getattr(p, "commit_batch", None) or {}
    return int(batch.get("refused") or 0)


def darts_after_pull(st) -> list:
    """The darts that landed after the pull and would join the restored card — a bull-off bounce
    is re-thrown, not a dart of the visit (visit.held_slots)."""
    return [h for h in (st.held or [])
            if not (getattr(st.game, "bounce_rethrows", False) and h.get("bounce"))]


def resume_overfills_card(st, snap) -> bool:
    """↩ Revert pull would put darts that landed after the pull (an auto-bounce keeps the window
    open on purpose) on top of a card that is already full: the pull would then drop one. The
    revert refuses that (routes/game.py) and the view never offers it (events._resumable)."""
    after = darts_after_pull(st)
    return bool(after) and (int(snap.get("throw_in_visit") or 0) + len(snap["held"]) + len(after)
                            > DARTS_PER_VISIT)


def stage_confirm(st) -> None:
    """✓ Confirm is about to commit `st.held`: keep what a revert needs.

    The first Confirm of a visit takes the snapshot; a later one (dart 3 confirmed on its
    own) adds its darts to it — the world to go back to is the one before the FIRST."""
    if not st.held:
        return
    if st.confirm_snapshot is None:
        st.confirm_snapshot = visit_snapshot(st)
        return
    st.confirm_snapshot["held"] += [dict(h) for h in st.held]
    st.confirm_snapshot["n_flushed"] = min(st.confirm_snapshot["n_flushed"] + len(st.held),
                                           DARTS_PER_VISIT)


def promote_confirm(st, snap: dict | None = None) -> dict | None:
    """At the pull: the snapshot a revert uses. `snap` is the pull's own (the darts still
    held at it); a staged Confirm comes first and takes those darts on top. Without a staged
    Confirm this is `snap` unchanged."""
    staged = getattr(st, "confirm_snapshot", None)   # getattr: unit tests pass stand-in states
    if staged is None:
        return snap
    st.confirm_snapshot = None
    if snap is not None:
        staged["held"] += snap["held"]
        staged["n_flushed"] += snap["n_flushed"]
    return staged


def do_takeout(p: TakeoutHost, ev, reason, numbers, suppress_s: float | None = None,
               pull_emit=None) -> PollResult:
    """Execute a pull. `suppress_s` overrides the blind window the residual would choose (a pull
    completed by a dart thrown into its confirm wait: the hand is long gone). `pull_emit` is the
    landed_at of the pull's own settle, whose throw cooldown begin_visit hands back
    (DT_PULL_RELEASES_COOLDOWN); None hands nothing back (a pull completed by a dart's settle)."""
    st = p.st
    commit_held, pub, takeout_stats = p.commit_held, p.pub, p.takeout_stats
    dirty_streak = pipeline_anchor.dirty_streak_suspect
    begin_visit, request_transition_anchor = p.begin_visit, p.request_transition_anchor
    game_view, elog = p.game_view, p.ctx.elog
    _ev_at = time.time()
    snap = promote_confirm(st, visit_snapshot(st))
    print("[trainer] %s (vs-anchor %s) -> new visit" % (reason, numbers.get("empty_change")),
          flush=True)
    elog("takeout", reason=reason, **numbers)
    # v14 turn-flip gate ONLY: commit_held()'s
    # batch flush is what publishes `turn`, so the gate needs a clock that is already running
    # by then. Deliberately NOT last_takeout_ts: that one starts v11's 2.5s bounce lockout,
    # stamped after the flush where v11 measured it (fakes at 2.05-2.13s, ~0.4s of margin).
    # The flush at a pull no longer photographs per frames=None dart (it files
    # them under `ev`), so after a visit with a hand-added dart both stamps now land ~0.5 s
    # earlier than before — where they already were for every pull without one. Two clocks,
    # two jobs: a flush that does take time (commit work, a slow store) must still not move
    # the lockout.
    st.pull_started_ts = time.time()
    # The pull's own photograph files any dart held without frames: no capture per dart, so the
    # suppress begin_visit arms below starts ~now, not 0.5 s per hand-added dart later.
    had_held = bool(st.held)
    committed = commit_held(frames_at_pull=ev) if had_held else ()
    if had_held:
        drop_refused_tail(snap, refused_on_commit(p))
    takeout_stats["n"] += 1
    _resid = int(numbers.get("empty_change", -1) or 0)
    if _resid >= params._EMPTY_THRESH:
        takeout_stats["dirty_at_verdict"] += 1
    st.takeout_recheck = {"t": time.time(), "residual": _resid}
    st.recheck_dart = None              # a new visit: nothing remembered from the last check
    from trainer.pipeline import pull_window_shadow
    pull_window_shadow.pair_close(p, reason="no_later_detection")
    # v11 bounce lockout: no bounce record/hint within _BOUNCE_TAKEOUT_LOCKOUT_S of a takeout
    # (pull-tail masquerades as an impact). Stamped POST-flush, exactly where v11 measured it.
    st.last_takeout_ts = time.time()
    _fast = bool(params._OFFSET_FAST_MAX) and params._EMPTY_THRESH <= _resid < params._OFFSET_FAST_MAX
    if _fast:
        # a small offset: the quiet recheck re-learns the empty board after THIS pull (no warning;
        # _maybe_offset_heal checks the board still reads the same small offset before it writes)
        st.offset_heal_pending = True
    if _resid >= params._EMPTY_THRESH:
        st.dirty_takeout_residuals = list(st.dirty_takeout_residuals or []) + [_resid]
        st.dirty_takeout_residuals = st.dirty_takeout_residuals[-8:]
        # The heads-up comes BEFORE the heal can be armed. Up to 0.10.4 both hung off the same
        # streak, so the notice led "it has re-learned" by one quiet recheck (seconds) while the
        # board had already burned the full confirm wait on every pull before it. One
        # dirty pull is ordinary — 38 of 49 dirty runs in the archived decision logs are a single
        # pull — so it waits for _OFFSET_WARN_K in a row. `==`, not `>=`: once per run, and the
        # tablet shows a notice once per id.
        _n_dirty = len(st.dirty_takeout_residuals)
        _streak = dirty_streak(st.dirty_takeout_residuals)
        if not _fast and (_n_dirty == params._OFFSET_WARN_K
                          or (_streak and not st.anchor_suspect and _n_dirty < params._OFFSET_WARN_K)):
            st.board_notice = {
                "id": int(time.time() * 1000), "kind": "anchor_suspect",
                "residual": _resid,
                # No promise of a re-learn: a steady residual under _OFFSET_SMALL_FLOOR never
                # arms the heal (runs of 6 and 17 pulls at ~38 px in the archived logs). The
                # heal announces itself when it does happen.
                "text": "The board has not looked empty after the last %d pulls. A pull and "
                        "the first dart after it may take longer to show; Detect now works."
                        % _n_dirty}
            elog("offset_anchor_warn", residuals=list(st.dirty_takeout_residuals))
        if _streak:
            if not st.anchor_suspect:
                st.anchor_suspect = True
                print("[trainer] ⚠ accepted-dirty takeout streak "
                      "(residuals %s) — empty anchor likely offset; "
                      "will auto-heal on next quiet recheck"
                      % st.dirty_takeout_residuals[-int(getattr(params, "_OFFSET_STREAK_K", 3)):],
                      flush=True)
            elog("offset_anchor_suspect",
                 residuals=list(st.dirty_takeout_residuals),
                 who="accepted_dirty_streak")
            st.offset_heal_pending = True
            takeout_stats["offset_suspects"] = (
                int(takeout_stats.get("offset_suspects") or 0) + 1)
    else:
        st.dirty_takeout_residuals = []
        st.offset_heal_pending = False
    st.takeout_snapshot = snap
    _suppress = (params._POST_PULL_SUPPRESS_DIRTY_S
                 if _resid >= params._EMPTY_THRESH
                 else params._POST_PULL_SUPPRESS_S) if suppress_s is None else float(suppress_s)
    # A pull the board did not confirm empty (executed at the confirm ceiling): the round's stored
    # reference waits for an empty reading (trainer/pipeline/round_ref.py).
    begin_visit(ev, _suppress, {"opener": "ceiling_pull", "verified": _resid < params._EMPTY_THRESH},
                **({"pull_emit": pull_emit} if pull_emit is not None else {}))
    from trainer.monitor import board_change
    if st.empty_anchor is not None and board_change(ev, st.empty_anchor) < params._EMPTY_THRESH:
        # Celebration-guarded: a leg-ending takeout fires DURING the
        # rainbow — commit_held above published leg_complete/game_over, so
        # celebrate_until is already stamped when we get here. The refresh is
        # then deferred (anchor_write_deferred who=confirmed_refresh) and lands
        # from decide_once after quiet instead of anchoring on lit frames.
        request_transition_anchor(ev, "confirmed_refresh", captured_at=_ev_at)
    st.disputed = False
    if not st.offset_heal_pending:
        st.dispute_reads, st.anchor_suspect = 0, False
    else:
        st.dispute_reads = 0
    # AFTER begin_visit: throw_in_visit is 0. Publishing earlier made the tablet's
    # SSE doorbell fetch /status while the old visit was still live (throw_in_visit
    # still 3) and paint PULL/yellow — the glow then stuck until dart 1.
    # The LED still goes green on this event.
    pub("takeout", reason=reason)
    return {"event": True, "takeout": True, "events": list(committed),
            "anchor_suspect": st.anchor_suspect, **game_view()}


def manual_pull(p, frames) -> list:
    """The manual pull door (POST /visit/new, "Darts pulled"; and Resume after a pause that asked
    for the pull, pipeline/pause.py): commit the card, open the next visit on `frames` — re-reference
    the empty board AND re-anchor from the SAME snapshot (two capture_fn() calls would desync
    baseline vs anchor under auto-exposure). Returns the committed events. The caller holds
    st.scoring_lock: _commit_held below empties `held`, bumps `rev` and commits dart by dart; /status
    must not read in between (routes/review.py, visit_commit)."""
    st, elog = p.st, p.ctx.elog
    # v14: this is the OTHER pull door, and it has the same shape as an auto takeout —
    # these frames are photographed under the OLD player's lighting, and commit_held()
    # below publishes `turn`, which flips the player zone. Without the stamp the flip
    # fires immediately and the visit then runs against a stale-lit reference all turn.
    # last_takeout_ts (v11's bounce lockout) is
    # stamped after the flush below, as the auto pull does.
    st.pull_started_ts = time.time()
    # A visit confirmed before this pull stays revertable: the staged
    # Confirm, plus any dart still held, becomes the pull's snapshot below.
    staged = None
    if st.confirm_snapshot is not None:
        staged = promote_confirm(st, visit_snapshot(st) if st.held else None)
    # commit a reviewed batch if the user pulls via this button; a dart held without frames
    # is filed under THIS snapshot (no extra capture before the suppress is armed)
    had_held = bool(st.held)
    events = p.commit_held(frames_at_pull=frames) if had_held else []
    if had_held:
        drop_refused_tail(staged, refused_on_commit(p))
    # A manual Pull means the takeout it follows was right — the resume window dies with it.
    # commit_held()'s own commit() calls already clear this when `held` is
    # non-empty; this covers the empty-held case those calls never run for. The one
    # exception is the visit confirmed before this pull, see above.
    st.takeout_snapshot = staged
    # A manual Pull supersedes any AUTO takeout still waiting on save_first (the UI commits
    # its own pending edit before POSTing here — see actions.ts onVisitBtn — so there is
    # nothing left to defer for). Without this a stale pending_takeout could fire on some
    # LATER poll against a visit that has already moved on, double-running begin_visit().
    st.pending_takeout = None
    st.save_first_defers = 0
    # judged against the anchor from BEFORE this pull: the write below makes these frames
    # the anchor, so a later look against it would read empty whatever the board holds
    # The automatic pull's blind window, per-rig DT_POST_PULL_SUPPRESS_S (it was
    # 3.0 s, and dart 1 was lost at about +3.0 s). The 3.0 s also covered
    # v11's 2.5 s bounce lockout, which this door now stamps itself: a pull-hand's tail
    # after the shorter window is still never a bounce-out.
    st.last_takeout_ts = time.time()
    p.begin_visit(frames, params._POST_PULL_SUPPRESS_S,
                  {"opener": "manual_pull", "verified": False})   # baseline from THIS snapshot
    p.write_anchor(frames, "manual_pull")       # anchor from the SAME snapshot —
                                                # human authority: unconditional.
                                                # Arm the same post-pull look an auto takeout gets, so the board can re-photograph
                                                # the reference once the deferred flip has landed and AE has settled. Without this
                                                # the manual door keeps the old-lit baseline for the whole turn — the v14 mechanism
                                                # walking through the one door the fix did not cover.
    st.takeout_recheck = {"t": time.time(), "residual": 0}
    st.recheck_dart = None
    from trainer.pipeline import pull_window_shadow
    pull_window_shadow.pair_close(p, reason="no_later_detection")
    elog("visit_new")
    # The same doorbell as the automatic pull (do_takeout), after begin_visit for the same
    # reason: a listener that refetches /status must find the new visit, not the old one.
    p.pub("takeout", reason="manual")
    return list(events)


def takeout_confirm_tick(p: TakeoutHost) -> PollResult | None:
    st, monitor, capture_fn = p.st, p.ctx.monitor, p.ctx.capture_fn
    tc = st.takeout_confirm
    if tc is None:              # the caller (decide_once) only ticks a held verdict
        return None
    now = time.time()
    timed_out = now - tc["t"] >= params._TAKEOUT_CONFIRM_MAX_S
    quiet = (monitor.motion if monitor is not None else 0) < params._THROW_THRESH
    if quiet:
        if tc.get("quiet_since") is None:
            tc["quiet_since"] = now
    else:
        tc["quiet_since"] = None
    quiet_since = tc.get("quiet_since")
    min_quiet = float(getattr(params, "_TAKEOUT_CONFIRM_MIN_QUIET_S", 0.35))
    quiet_long_enough = (
        quiet_since is not None
        and (now - quiet_since) >= min_quiet
    )
    if not timed_out and (not quiet_long_enough or now - tc["last_try"] < 0.3):
        return None
    tc["last_try"] = now
    frames = capture_fn()
    from trainer.monitor import board_change
    resid = (int(board_change(frames, pipeline_anchor.empty_reference(st))) if frames
             else tc["numbers"]["empty_change"])
    # Board judge level 2: the pull side asks the judge — nearest empty reference, playing area only.
    _bj = st.board_judge
    judge_empty = None
    if frames and _bj is not None and _bj.level >= 2:
        try:
            _je = _bj.empty_change(frames)
            if _je is not None:
                resid = int(_je)
        except Exception as e:  # noqa: BLE001 — fall back to the board_change residual; never cost the pull
            p.ctx.elog("error", where="board_judge_empty_change",
                       err="%s: %s" % (type(e).__name__, str(e)[:200]))
    elif frames and not timed_out and resid >= params._EMPTY_THRESH:
        # Level 1 (shadow): the judge does not set the residual, but a quiet re-read it reads empty
        # ends the wait as the verdict-time fast path does.
        judge_empty = judge_reads_empty(st, p.ctx.elog, frames=frames, resid=resid)
    if resid >= params._EMPTY_THRESH and not timed_out and judge_empty is None:
        if frames:
            # The board after the pull, before any dart thrown into the wait. A re-read that already
            # holds such a dart (it landed, its settle is not in yet) must not replace it, or the dart
            # becomes part of the reference; keep waiting for its settle or the ceiling.
            stored = tc.get("quiet_frames")
            seen = landed_over(st, stored, frames) if stored else None
            if seen is None:
                tc["quiet_frames"] = frames
            elif not tc.get("dart_seen"):
                tc["dart_seen"] = True
                p.ctx.elog("takeout_confirm_dart_seen", **seen)
        return None
    st.takeout_confirm = None
    ev2 = frames if frames else tc["ev"]
    numbers = {}
    quiet = tc.get("quiet_frames")
    if timed_out and frames and quiet:
        landed = landed_over(st, quiet, frames)
        if landed is not None:
            # A dart thrown into the wait is in this capture (residual
            # 177 -> 659 by the ceiling). It must not become part of the new visit's reference: the
            # pull runs on the last quiet re-read, and the dart shows in the next detection's change.
            p.ctx.elog("takeout_confirm_dart_at_ceiling", **landed,
                       residual_at=tc["numbers"].get("empty_change"))
            ev2 = quiet
            resid = int(board_change(quiet, pipeline_anchor.empty_reference(st)))
            numbers["dart_at_ceiling"] = True
    confirmed = bool(frames) and resid < params._EMPTY_THRESH
    numbers = dict(tc["numbers"], **numbers, empty_change=resid,
                   residual_at_verdict=tc["numbers"]["empty_change"],
                   confirm_ms=round((now - tc["t"]) * 1000.0, 1),
                   confirmed=confirmed,
                   quiet_ms=round((now - quiet_since) * 1000.0, 1)
                   if quiet_since else 0)
    if judge_empty is not None:
        numbers.update(judge_empty=True, bj_empty_change=judge_empty)
        p.ctx.elog("takeout_judge_empty", via="reread", **numbers)
    reason = "takeout" if resid < params._EMPTY_THRESH else tc["reason"]
    return p.do_takeout(ev2, reason, numbers, pull_emit=tc.get("landed_at"))


def judge_reads_empty(st, elog, *, frames=None, resid, reading=None) -> int | None:
    """The board judge's reading when it says the PLAYING AREA is empty and the pull may skip the
    confirm wait (DT_PULL_JUDGE_EMPTY); None = wait as before.

    `reading` is a verdict's own bj_empty_change; otherwise the judge reads `frames`. Never when
    the judge cannot answer (off, no bank, no calibration masks), and never for a whole-image
    residual of _PULL_JUDGE_EMPTY_MAX or more: an arm outside the playing area is invisible to the
    judge, and the arm-in-frame case read 710."""
    judge = st.board_judge
    if not params.PULL_JUDGE_EMPTY or judge is None or not judge.enabled:
        return None
    if int(resid) >= int(params._PULL_JUDGE_EMPTY_MAX):
        return None
    je = reading
    if je is None and frames:
        try:
            je = judge.empty_change(frames)
        except Exception as e:  # noqa: BLE001 — advisory: a judge error keeps the wait
            elog("error", where="board_judge_empty_change",
                 err="%s: %s" % (type(e).__name__, str(e)[:200]))
            return None
    if je is None or int(je) >= int(judge.empty_thresh):
        return None
    return int(je)


def landed_over(st, ref, frames) -> dict | None:
    """Did a dart land between `ref` (a quiet photograph inside a confirm wait) and `frames`? The
    numbers when it did, else None.

    A dart ADDS: a change of at least the rig's light floor (multi_dart.drift_floor) on its strongest
    camera and _THROW_THRESH on a second, content up by at least _THROW_THRESH against the empty
    reference (never toward it: that is the rest of the pull), and under the obstruction floor (a
    hand back at the board for a dart left in is far bigger). A light change stays a supersede."""
    from trainer import multi_dart
    from trainer.gate import toward_anchor
    from trainer.monitor import board_change_per_cam
    from trainer.pipeline.decide import occlusion_floor
    anchor = pipeline_anchor.empty_reference(st)
    if not (ref and frames and anchor):
        return None
    inc_cams = board_change_per_cam(frames, ref)
    seen = sorted((int(v) for v in inc_cams.values()), reverse=True)
    median = (st.dart_sizes or multi_dart.SizeTrack()).median()
    if len(seen) < 2 or seen[1] < params._THROW_THRESH or seen[0] < multi_dart.drift_floor(median):
        return None
    before = sum(int(v) for v in board_change_per_cam(ref, anchor).values())
    after = sum(int(v) for v in board_change_per_cam(frames, anchor).values())
    if after - before < params._THROW_THRESH or toward_anchor(before, after, params._PULL_RATIO):
        return None
    floor = occlusion_floor(median)
    if seen[0] >= floor:
        return None
    return {"inc": seen[0], "inc_cams": {int(c): int(v) for c, v in inc_cams.items()},
            "content_before": before, "content_after": after}


def dispute_timeout_frames(p: TakeoutHost, dispute_max_s=None):
    st, capture_fn, elog = p.st, p.ctx.capture_fn, p.ctx.elog
    if dispute_max_s is None:
        dispute_max_s = params._DISPUTE_MAX_S
    if not st.disputed or st.disputed_at <= 0.0:
        return None
    if time.monotonic() - st.disputed_at < dispute_max_s:
        return None
    st.disputed_at = time.monotonic()
    frames = capture_fn()
    if not frames:
        elog("dispute_timeout", after_s=dispute_max_s, reason="no frames")
        return None
    st.dispute_unanswered = True
    elog("dispute_timeout", after_s=dispute_max_s,
         reason="no settle answered the dispute — re-reading the board")
    print("[trainer] dispute unanswered for %ds -> re-evaluating the board" % dispute_max_s,
          flush=True)
    return frames
