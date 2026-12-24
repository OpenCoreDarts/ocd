"""Batch-review routes (/review/*) + /visit/commit - mounted by trainer.server.create_app."""
import copy as _copy
import time

from fastapi import HTTPException

from trainer import params
from trainer import review_ops
from trainer.online_match_port import live_match_port
from trainer.schemas import ReviewCorrectReq, ReviewIdxReq, ReviewBounceReq, ReviewAddReq


def mount(app, ctx, pipe):
    st = ctx.st
    batch_review, capture_fn = ctx.batch_review, ctx.capture_fn
    _elog, _touch, _signals = ctx.elog, ctx.touch, ctx.signals
    _preview, _game_view = pipe.preview, pipe.game_view
    _commit_held, _shadow_reconcile = pipe.commit_held, pipe.shadow_reconcile
    _begin_visit = pipe.begin_visit
    _reset_visit_in_place = pipe.reset_visit_in_place
    _request_transition_anchor = pipe.request_transition_anchor

    @app.post("/review/correct")
    def review_correct(req: ReviewCorrectReq):
        """Move a held dart's contact (review-time correction) before the batch is committed."""
        return review_ops.correct(ctx, pipe, req.idx, req.contact_mm.model_dump())

    @app.post("/review/remove")
    def review_remove(req: ReviewIdxReq):
        """Drop a held dart before commit — and record WHY, because the two reasons are opposites.

        bounce-out: a real dart that hit the board and fell out. The detection was CORRECT.
        phantom: no dart was ever thrown. The detector invented one — and if the player instead
                     *accepts* it, that invention becomes score-truth in the segment loss and teaches
                     the model that an empty board scores S20. Phantoms then breed phantoms.

        This throws away the dart but KEEPS the evidence: what the model proposed, how confident it
        was, and what triggered it (motion, or the reconcile net that invented most of them). Those
        numbers are the only honest way to set a confidence gate — guessing one would start rejecting
        REAL darts, which is worse than a phantom the player can delete.

        reason="bounce" is DEPRECATED: it removed the dart from the card, but a bounce belongs ON
        the card at 0 points — use POST /review/bounce. The string stays accepted for compat.
        """
        return review_ops.remove(ctx, pipe, req.idx, req.reason)

    @app.post("/review/bounce")
    def review_bounce(req: ReviewBounceReq):
        """A bounce-out: the dart belongs ON the card (0 points) but has NO resting position — the
        detection was RIGHT and the dart then left. The third verb: correct = "it is AT this
        position"; remove = "it does not belong on the card"; bounce = "on the card, no position".

        Replaces the UI fabricating contact {x:200,y:0}: that fake point entered training as an
        up-weighted 'corrected' truth (data.py excludes only late_add), teaching the model that a
        real dart-diff lands at the canvas edge. The proposal/frames/flight are all KEPT — a bounce
        is a labeled MOTION event, the evidence bounce-detection needs (DETECTION.md, Open)."""
        return review_ops.bounce(ctx, pipe, req.idx)

    @app.post("/review/missed")
    def review_missed(req: ReviewBounceReq):
        """A dart that MISSED THE BOARD (never touched it): on the card at 0 points,
        no position, no frames, M not BO. The fourth verb beside correct / remove / bounce: bounce
        = "it hit the board and fell out" (a detection matter); missed = "no board could have seen
        it" (dart_origin missed_board_by_player, outside detection's denominator). `idx` = the
        slot it was thrown in; None appends."""
        return review_ops.missed(ctx, pipe, req.idx)

    @app.post("/review/add")
    def review_add(req: ReviewAddReq):
        """Add a dart the monitor missed. Its position is the tap; frames captured at
        commit conflate all held darts, so it's flagged late_add and excluded from training.

        `idx` places it in the RIGHT SLOT. Appending unconditionally meant a dart 2 recovered after
        dart 3 had been detected landed last, and the visit recorded the two in swapped positions —
        reported from the board. Slots are the visit's order of throw; getting them wrong
        corrupts per-dart stats even when the total is right.

        NOTE: prefer POST /detect while the missed dart is still the most recent thing on the board —
        the frame difference isolates it and yields a REAL training sample. This path is the fallback
        for when later darts have already landed and attribution is no longer possible.
        """
        return review_ops.add(ctx, pipe, req.contact_mm.model_dump(), req.idx)

    @app.post("/review/clear")
    def review_clear():
        """DISCARD the held darts (nothing committed, nothing recorded) and restart THIS
        player's visit at dart 1: re-references the board (with clean-board wait/retry) so
        detection begins fresh. Does NOT rotate multiplayer turn — `_begin_visit` would call
        `game.new_visit()` and advance the oche (red button jumped to the
        first/next player). Escape hatch for 'detections are garbage / board stuck'.

        Batch-only: in non-batch mode darts are already apply_throw'd, and zeroing
        throw_in_visit without game.new_visit() desyncs the game counter."""
        if st.game is None:
            raise HTTPException(status_code=409, detail="start a game first")
        from trainer.pipeline import pause
        if pause.is_paused(st):
            # it photographs the board as the visit's new reference; a hand is at it (pipeline/pause.py)
            raise HTTPException(status_code=409, detail="detection is paused — tap Resume first")
        if not batch_review:
            raise HTTPException(status_code=409,
                                detail="clear visit is only for batch review")
        mp = live_match_port(ctx)
        if mp is not None and st.held:
            for i in range(len(st.held) - 1, -1, -1):
                try:
                    mp.on_remove(i)
                except Exception as e:
                    # never `break`: a half-voided hub visit is worse than a logged one
                    _elog("error", where="match_port_remove", err=str(e))
        # 3.0s suppress matches post-pull / post-setup — ignore the hand leaving after re-ref.
        info = _reset_visit_in_place(capture_fn() if capture_fn else None, 3.0)
        # The card is empty now: a listener replaces its visit with nothing (same event as the
        # other review edits, so one handler covers all of them).
        try:
            from trainer.visit_band import visit_band
            pipe.pub("visit_edited", action="clear", idx=None, held=[],
                     preview_busted=False, preview_visit_closed=False,
                     preview_success=False, preview_over=False,
                     visit_band=visit_band(0, 0))
        except Exception as e:  # noqa: BLE001 — a listener's event never costs the clear
            _elog("error", where="visit_edited", err=str(e)[:200])
        out = _game_view()
        # clean is False only when empty_anchor exists and residual stayed dirty.
        # None (no judge) is not a dirty warning.
        if info.get("clean") is False:
            out = {**out, "warning": "board not empty — pull the remaining darts, then throw again"}
        return out

    def _end_resumed_visit(frames=None, captured_at=None, flash_lit=False):
        """Finish the board half of the takeout `/visit/resume` rolled back — if the board says
        that takeout really happened.

        Returns True iff the visit boundary was crossed for real (_begin_visit → game.new_visit).
        visit_commit's preview must NOT call new_visit again in that case: MultiPlayer.new_visit
        always rotates, so a second call previews the player-after-next.

        An executed takeout does two things: it commits the visit's darts, and it re-points the
        visit baseline to the now-empty board (routes/detect.py `_do_takeout` -> `_begin_visit`,
        plus the confirmed-empty anchor refresh). `/visit/resume` undoes BOTH, and the commit
        that re-affirms the visit re-does only the darts half. So after the field's
        pull -> "↩ Revert pull" -> fix a dart -> "✓ Confirm visit", the session stood
        on a FULL visit (`throw_in_visit=3`) whose `content_before` was measured off the previous
        visit's dart-laden frames while the board was empty — and nothing would ever re-point them,
        because the "board went empty" transition that normally does had already been spent.
        `gate.classify` can only return TAKEOUT or DISPUTED from there, never THROW: the next dart
        was swallowed as a phantom "pull (content toward anchor)", and a settle whose content did
        not fall by the pull ratio produced the incident's `takeout_suppressed DISPUTED
        content_before=2298 content_after=3231` — content RISING across an event on a board that
        had already been pulled.

        Which of the two worlds we are in is a MEASUREMENT, not an assumption: the player reverts
        a takeout both to fix a misread score (the pull was real — board empty) and to rescue a
        FALSE takeout (the darts still stand, and then the restored state is
        exactly right and must be left alone). Emptiness is judged against the anchor by the same
        test `_do_takeout` applies, so the anchor is only ever refreshed off a board just proven
        empty.

        `frames`/`captured_at` are the photograph taken BEFORE `_commit_held` stamped the
        verdict-flash clock. `flash_lit` is whether a flash was already burning at that
        instant — `_write_anchor`'s guard only sees the *latest* stamp, which commit_held
        overwrites, so a pre-existing flash would otherwise be hidden."""
        if not st.resumed_takeout:
            return False
        st.resumed_takeout = False
        if st.empty_anchor is None:                 # no emptiness judge -> nothing can be proven
            _elog("resumed_visit_end", pulled=False, reason="no anchor")
            st.pull_owed = True                     # ...so the pull is still owed, and said
            _touch()
            return False
        from trainer.monitor import board_change
        if frames is None:
            captured_at = time.time() if captured_at is None else captured_at
            frames = capture_fn()
        if not frames:
            # An empty snapshot is not proof of an empty board: board_change({}, anchor) is 0,
            # which would read as "emptiness proven" and then overwrite the anchor with {} — after
            # which board_change has no shared cameras and EVERY settle reads cleared, forever.
            _elog("resumed_visit_end", pulled=False, reason="no frames")
            st.pull_owed = True
            _touch()
            return False
        bc = board_change(frames, st.empty_anchor)
        # The board judge reads emptiness inside the playing area against the nearest of many
        # empty pictures — the same reading the takeout trusts at level 2 (pipeline/takeout.py).
        # The single anchor alone called a board with a lit LED "not empty".
        judge = None
        _bj = st.board_judge
        if _bj is not None and getattr(_bj, "level", 0) >= 2:
            try:
                judge = _bj.empty_change(frames)
            except Exception as e:  # noqa: BLE001 — the anchor reading stands
                _elog("error", where="board_judge_resumed_end", err=str(e))
        resid = bc if judge is None else int(judge)
        _elog("resumed_visit_end", empty_change=bc, judge_empty_change=judge,
              thresh=params._EMPTY_THRESH, pulled=resid < params._EMPTY_THRESH)
        if resid >= params._EMPTY_THRESH:
            # Darts still standing (a false takeout, reverted) — or an empty board that does
            # not read empty. Either way the pull has not happened as far as the game and the
            # hub know: say so instead of ending here in silence. A pull the cameras see
            # clears it; so does 🖐 Pulled.
            st.pull_owed = True
            _touch()
            return False
        # Same two writes, from the SAME snapshot, that the takeout would have made (two capture_fn()
        # calls would desync baseline vs anchor under auto-exposure — /visit/new's rule).
        _begin_visit(frames, 1.0, {"opener": "resumed_visit_end", "verified": True})   # baseline re-point — NOT the anchor
        if flash_lit:
            _elog("anchor_write_skipped", who="confirmed_refresh", reason="verdict_flash")
        else:
            # Celebration-guarded like the takeout path: the commit that
            # just re-affirmed this visit may have ended the leg, so the rainbow
            # can be burning here too — defer rather than anchor on lit frames.
            _request_transition_anchor(frames, "confirmed_refresh", captured_at=captured_at)
        return True

    @app.post("/visit/commit")
    def visit_commit():
        """Commit the reviewed batch: apply each held dart to the game + save + submit. Then pull.

        Auto-takeout renders its envelope AFTER calling `game.new_visit()`, so a target game's
        highlight is already on the next number. This route does NOT cross that boundary itself
        (the pull does — a game-rule change, deferred) but the UI's batch view still needs to show
        what the boundary WILL do, or the highlight snaps back to the just-finished number until
        the next pull. So: preview it on a throwaway deepcopy.

        ONE exception to "does not cross the boundary": a commit that re-affirms a visit brought
        back by /visit/resume, on a board that is provably empty. There the pull has ALREADY
        happened — this commit is the takeout finishing — so _end_resumed_visit() crosses it for
        real via _begin_visit → new_visit. Preview then reads the LIVE post-boundary target;
        calling new_visit again on a deepcopy would double-rotate MultiPlayer (player-after-next).
        """
        if st.game is None:
            raise HTTPException(status_code=409, detail="start a game first")
        from trainer.pipeline import pause
        if st.resumed_takeout and pause.is_paused(st):
            # this commit would photograph the board to end the resumed visit (pipeline/pause.py)
            raise HTTPException(status_code=409, detail="detection is paused — tap Resume first")
        # Under the scoring lock, like the pull (decide_once): _commit_held empties `held`, bumps
        # `rev` (every tablet then reads /status) and commits dart by dart. Without the lock /status
        # read a visit with some darts counted and the rest gone, and a second screen kept that
        # view until the next change (no later `rev`). The lock also keeps /poll's decide_once from
        # running against a half-committed visit.
        # A two-dart visit must stamp throw_in_visit 1.
        with st.scoring_lock:
            # Photograph BEFORE _commit_held stamps verdict_flash_at (which arms the LED flash
            # and the flash guard). The confirm-refresh must be judged on that pre-flash instant.
            pre_frames, pre_at, pre_lit = None, None, False
            if st.resumed_takeout:
                pre_at = time.time()
                pre_frames = capture_fn()
                since = pre_at - float(st.verdict_flash_at or 0.0)
                pre_lit = 0.0 <= since < float(params._ANCHOR_FLASH_GUARD_S)
            # Shadow: held path measures inside _commit_held; empty visit still logs the chain outcome.
            if st.held:
                from trainer.pipeline import takeout as _takeout
                _takeout.stage_confirm(st)           # a revert after the pull brings these back
                events = _commit_held()
                _takeout.drop_refused_tail(st.confirm_snapshot, _takeout.refused_on_commit(pipe))
            else:
                _shadow_reconcile()
                events = []
            _elog("visit_commit")
            crossed = _end_resumed_visit(pre_frames, pre_at, pre_lit)
            if crossed:
                # This Confirm WAS the pull finishing (a reverted visit on an empty board): what
                # it staged is the pull's snapshot now, so the visit can be taken back again.
                from trainer.pipeline import takeout as _takeout
                st.takeout_snapshot = _takeout.promote_confirm(st)
            nxt = None
            if st.game is not None and not st.game.is_over:
                if crossed:
                    nxt = getattr(st.game, "current_target", None)
                else:
                    g = _copy.deepcopy(st.game)
                    if hasattr(g, "new_visit"):
                        g.new_visit()                # the boundary the PULL will cross — previewed, not applied
                    nxt = getattr(g, "current_target", None)
            return {"events": events, "preview_target": nxt, **_game_view()}
