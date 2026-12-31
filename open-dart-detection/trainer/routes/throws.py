"""Throw commit/correct/undo routes - mounted by trainer.server.create_app."""
import copy
import dataclasses
import json
import shutil
import time
from pathlib import Path

from fastapi import HTTPException

from calibration.board_geometry import score_parts
from trainer.games.base import Throw
from trainer.online_match_port import live_match_port, notify_match_port
from trainer.pipeline.dart import Dart
from trainer.pipeline.score import correction_facts as _correction_facts
from trainer.pipeline.score import is_corrected as _is_corrected
from trainer.pipeline.score import release_record as _release_record
from trainer.pipeline.score import withdraw_result
from trainer.pipeline.join import keep_table
from trainer.pipeline.skip import persist_skip_log as _persist_skip_log
from trainer.schemas import ThrowReq, CorrectReq
from trainer.session import context_outcome

_EXPECT_TOL_MM = 0.5   # /correct's expect_mm identity-guard slack


def mount(app, ctx, pipe):
    st = ctx.st
    capture_fn, stats = ctx.capture_fn, ctx.stats
    _elog, _stats_safe = ctx.elog, ctx.stats_safe
    _submitter = ctx.submitter
    _commit, _game_view = pipe.commit, pipe.game_view
    _record_highscore = pipe.record_highscore

    @app.post("/throw")
    def throw(req: ThrowReq):
        """Commit a dart at the confirmed board-mm contact (manual tap or accepted model guess)."""
        if st.game is None:
            raise HTTPException(status_code=409, detail="start a game first")
        if st.game.is_over:
            raise HTTPException(status_code=409, detail="game over — start a new game")
        if st.round_dir is None:
            raise HTTPException(status_code=409, detail="start a visit first")
        if st.held:
            # Darts on the card are this visit's earlier darts: a typed one committed ahead of
            # them broke throw order and made a 4-dart visit, past the game's end (revert property
            # test, seeds 20113 / 20221). Batch review commits the card with ✓ Confirm.
            raise HTTPException(status_code=409,
                                detail="darts are on the card — ✓ Confirm them first")
        from trainer.review_ops import refuse_if_not_on_turn
        refuse_if_not_on_turn(ctx)                 # online: never score into their visit
        frames = st.pending if st.pending is not None else capture_fn()
        st.pending = None
        # A typed-in dart after ✓ Confirm: the staged visit no longer describes the darts a revert
        # would bring back (its count is short by this one) — drop it, as /undo and /correct do
        # (a revert then voided dart 1 twice and lost the typed-in dart).
        st.confirm_snapshot = None
        confirmed = req.confirmed_mm.model_dump()
        proposed = req.proposed_mm.model_dump() if req.proposed_mm else None
        from trainer.pipeline import pause
        return _commit(frames, Dart(confirmed=confirmed, proposed=proposed, source=req.source,
                                    confidence=req.confidence,
                                    after_pause=pause.take_after_pause(st)))

    @app.post("/correct")
    def correct(req: CorrectReq):
        """Revise the LAST committed throw to a tapped contact (the easy correction): revert
        the game to before it, rescore + rewrite its label, re-apply. Frames are unchanged.

        A takeout can never flush/upload the visit this throw belongs to WHILE a pending
        crosshair edit for it is still unsaved — /poll defers an about-to-execute takeout behind
        a dirty edit instead (routes/detect.py's `pending_takeout`), so this endpoint never has to
        chase a throw whose visit already left via a takeout. The one place a visit can still
        flush before this lands is the ordinary game-over-on-this-throw case (`_commit()` flushes
        `visit_buf` inline, without touching `history`) — handled below via `st.last_flushed`.

        `expect_mm`, when given, must match the target throw's CURRENT (pre-correction) position
        within `_EXPECT_TOL_MM`, or this 409s without touching anything. The position check
        keeps a stale edit from landing: crosshair.ts always sends it, sourced from the edit's
        own anchor (`bd.XH.original`), to
        catch the residual races where something else already advanced past this throw before the
        commit lands — the normal idle-commit firing in the gap between a new dart settling and
        its envelope reaching the client, or a zombie second tab's /poll still running."""
        tr = getattr(ctx, "tournaments", None)
        if tr is not None and tr.on_board() is not None:
            try:
                tr.guard_rewind()
            except ValueError as e:
                raise HTTPException(status_code=409, detail=str(e))
        if st.game is None or not st.history:
            raise HTTPException(status_code=409, detail="nothing to correct")
        last = st.history[-1]
        # A visit staged by ✓ Confirm no longer describes its darts once one of them is
        # changed: drop it (a later revert then restores nothing, as it used to)
        # rather than bring back the score the player just fixed.
        st.confirm_snapshot = None
        c = req.contact_mm.model_dump()
        expect = req.expect_mm.model_dump() if req.expect_mm else None
        score, sector, ring = score_parts(c["x"], c["y"])
        from trainer.pipeline.score import is_label_only, label_only_extent
        label_only = is_label_only(c, label_only_extent(st))     # beyond the model's extent: segment only

        def _with_label_only(cx: dict) -> dict:
            cx = dict(cx or {})
            cx.pop("label_only", None)
            if label_only:
                cx["label_only"] = True
            return cx

        # `open_meta` is this throw's entry in the still-open visit_buf (the common case); once
        # the visit flushes (game-over on exactly this throw), `open_meta` is None and the only
        # remaining copy of that meta is the one _flush_visit() stashed before handing it to the
        # submitter (visit_buf itself is now empty).
        open_meta = st.visit_buf[-1]["meta"] if st.visit_buf else None
        flushed = st.last_flushed.get(last["td"])
        old = None
        if open_meta is not None and open_meta.get("confirmed_mm"):
            old = dict(open_meta["confirmed_mm"])
        elif flushed and flushed.get("confirmed_mm"):
            old = dict(flushed["confirmed_mm"])

        if expect is not None:
            stale = old is None or (((old["x"] - expect["x"]) ** 2
                                     + (old["y"] - expect["y"]) ** 2) ** 0.5 > _EXPECT_TOL_MM)
            if stale:
                _elog("correct_rejected", reason="stale_target", expect=expect, old=old)
                raise HTTPException(status_code=409, detail="stale correction target")

        undone = st.game
        st.game = copy.deepcopy(last["snap"])     # undo the last apply
        if keep_table(undone, st.game):
            _stats_safe(lambda: _persist_skip_log(stats, st))
        was_finished, st.finished = st.finished, False
        labp = Path(last["td"]) / "label.json"
        if labp.exists():
            lab = json.loads(labp.read_text())
            if lab.get("model_contact_mm") is None and open_meta is not None:
                # legacy label (pre-0.4.3) being corrected: preserve the model's point from the
                # authoritative central meta — NEVER from a human tap (a manual throw has no
                # proposal, and meta.proposed_mm is None there, so nothing is fabricated).
                prop = open_meta.get("proposed_mm")
                if prop:
                    lab["model_contact_mm"] = dict(prop)
            # same predicate as _throw_meta; no model point (legacy) -> keep True (deliberate tap)
            new_flag = (_is_corrected(c, lab.get("model_contact_mm"),
                                      bool(lab.get("shown_miss") or lab.get("no_position")))
                        if lab.get("model_contact_mm") else True)
            lab.update({"contact_mm": c, "score": score, "sector": sector, "ring": ring,
                        "corrected": new_flag})
            lab.pop("bounce", None)              # a real position means this is no longer a bounce
            lab.pop("no_position", None)         # a tap IS a position
            lab.pop("label_only", None)
            if label_only:
                lab["label_only"] = True
            labp.write_text(json.dumps(lab, indent=2))
        else:
            new_flag = True
        flushed_update = None       # built below when the visit already flushed; sent after apply
        if open_meta is not None:
            meta_flag = (_is_corrected(c, open_meta.get("proposed_mm"), bool(open_meta.get("shown_miss")))
                         if open_meta.get("proposed_mm") else True)
            open_meta.update({"confirmed_mm": c, "score": score,
                              "sector": sector, "ring": ring, "corrected": meta_flag,
                              "label_ts": time.time()})
            open_meta.pop("bounce", None)        # same: correcting a bounce un-bounces it
            if "bounce" in open_meta.get("tags", []):
                open_meta["tags"] = [t for t in open_meta["tags"] if t != "bounce"]
            st.visit_buf[-1]["corrected"] = meta_flag
            new_flag = meta_flag
        elif flushed is not None:
            # The visit this throw belongs to already flushed (game-over on THIS throw, flushed
            # inline inside _commit() without clearing `history` — see the docstring above for why
            # that's the only way `open_meta` can be None while `history` is still non-empty).
            # Its upload job is already enqueued/sent with the OLD position, so without this the
            # correction never leaves this rig — the local label + game state above are the only
            # things that moved. Re-submit the SAME throw-upload shape (stashed at flush time —
            # visit_buf is gone now) with an explicit `update` marker.
            # Central (0.5.20+, POST /v1/throws)
            # ALREADY applies a changed-label repost of a known capture_id from this rig as an
            # UPDATE (score/ring/sector/confirmed_mm/corrected/context), not a fresh row. The
            # `update` marker below is NOT a central-compatibility flag — central doesn't read it
            # (GameThrowMeta ignores unknown keys). It exists purely for THIS rig's own outbox:
            # Submitter.flush() (central_client.py) uses it to skip the "saved yet" readiness gate
            # and the rmtree cleanup, since this throw's original directory is normally already
            # gone by the time an update sends (the ORIGINAL job uploaded + freed it already).
            meta_flag = (_is_corrected(c, flushed.get("proposed_mm"), bool(flushed.get("shown_miss")))
                         if flushed.get("proposed_mm") else True)
            flushed_update = dict(flushed)
            flushed_update.update({"confirmed_mm": c, "score": score, "sector": sector,
                                   "ring": ring, "corrected": meta_flag, "update": True,
                                   "label_ts": time.time()})
            flushed_update.pop("bounce", None)
            if "bounce" in flushed_update.get("tags", []):
                flushed_update["tags"] = [t for t in flushed_update["tags"] if t != "bounce"]
            new_flag = meta_flag
        events = st.game.apply_throw(Throw(score, sector, ring, c["x"], c["y"]))
        out = context_outcome(events)
        # A tap is a position: re-derive who-made-it (an auto bounce placed here is now overturned,
        # a player's bounce is undone). Same function as commit; rides the context everywhere.
        _src_meta = open_meta if open_meta is not None else flushed_update
        if _src_meta is not None and _src_meta.get("source"):
            from trainer.pipeline.origin import origin_facts
            out.update(origin_facts(_src_meta["source"], False, True))
        if open_meta is not None:                # keep the central copy's outcome in step too
            open_meta["context"] = _with_label_only({**(open_meta.get("context") or {}), **out})
            if out.get("dart_origin"):
                open_meta["dart_origin"] = out["dart_origin"]
        elif flushed_update is not None:
            flushed_update["context"] = _with_label_only({**(flushed_update.get("context") or {}), **out})
            if out.get("dart_origin"):
                flushed_update["dart_origin"] = out["dart_origin"]
            # Chain: a SECOND correction of the same already-flushed throw must compare/build
            # against THIS corrected copy, not the original stale one.
            from trainer.send_consent import mark_dart, seat_never_sent
            flushed_update = mark_dart(ctx, st, flushed_update)
            st.last_flushed[last["td"]] = flushed_update
            # A seat that is never sent did not reach central on flush — an update would be the
            # FIRST upload (leak). Skip when stamped central_skipped or the seat is one of those.
            if (flushed_update.get("central_skipped")
                    or seat_never_sent(ctx, st, flushed_update.get("player_id"))):
                flushed_update["central_skipped"] = True
            else:
                from trainer.photo_pref import pictures_may_leave, write_label
                dest = Path(last["td"])
                if not pictures_may_leave(ctx, dest) and not (dest / "label.json").is_file():
                    write_label(dest, {"contact_mm": c, "score": score,
                                       "sector": sector, "ring": ring})
                if flushed_update.get("central_queued") or pictures_may_leave(ctx, dest):
                    _submitter.submit_throw(flushed_update, str(dest))
        _stats_safe(lambda: stats.correct_last_throw(last.get("run") or st.run_id, x_mm=c["x"], y_mm=c["y"],
                                                     score=score, sector=sector, ring=ring,
                                                     outcome=out, corrected=new_flag))
        if tr is not None and tr.on_board() is not None:
            try:
                tr.on_correct({"score": score, "sector": sector, "ring": ring}, c, events=events)
            except OSError as e:
                raise HTTPException(status_code=500, detail=str(e)) from e
        notify_match_port(ctx, "match_port_correct", "on_correct",
                          {"score": score, "sector": sector, "ring": ring}, c, elog=_elog)
        from trainer import sign_run
        if st.game.is_over and not st.finished:
            st.finished = True
            _record_highscore()
            sign_run.sign_finished(ctx, st)
        elif not st.finished:
            withdraw_result(ctx, st, undone, was_finished)
            from trainer.photo_pref import round_reopened
            round_reopened(st, ctx)
        if old is not None:
            _elog("correct", moved_mm=((old["x"] - c["x"]) ** 2 + (old["y"] - c["y"]) ** 2) ** 0.5,
                  **_correction_facts(old, c))
        sign_run.sign_run(ctx, st, trigger="correction")
        return {"events": [dataclasses.asdict(e) for e in events], "score": score,
                "corrected": new_flag, **_game_view()}

    @app.post("/undo")
    def undo():
        """Undo the last committed throw: revert the game and discard its saved frames."""
        tr = getattr(ctx, "tournaments", None)
        if tr is not None and tr.on_board() is not None:
            try:
                tr.guard_rewind()
            except ValueError as e:
                raise HTTPException(status_code=409, detail=str(e))
        if live_match_port(ctx) is not None:
            raise HTTPException(
                status_code=409,
                detail="online match: cannot undo — void the match instead")
        if st.game is None or not st.history:
            raise HTTPException(status_code=409, detail="nothing to undo")
        last = st.history.pop()
        st.confirm_snapshot = None          # its dart count is wrong now
        # nothing-lost: the throw HAPPENED — mark it voided in the local record (never delete)
        # and say so in the event log (undo used to be invisible even there). If the visit had
        # already flushed (after game over, or a dart a revert put back), central has the throw:
        # it gets a void below (0.11.43), and the folder stays for the upload job that owns it.
        _stats_safe(lambda: stats.void_last_throw(last.get("run") or st.run_id))
        if tr is not None and tr.on_board() is not None:
            try:
                tr.on_undo()
            except OSError as e:
                raise HTTPException(status_code=500, detail=str(e)) from e
        # Pending = the undone throw is still the tail of the pending set. That alone is not "never
        # left the rig": ↩ Revert pull puts flushed darts back into visit_buf (and marks them).
        pending = bool(st.visit_buf) and st.visit_buf[-1].get("td") == last["td"]
        # `restored`: a dart ↩ Revert pull brought back and ✓ Confirm re-committed under the id the
        # pull flushed it under — central has it
        unflushed = (pending and not last.get("flushed") and not last.get("restored")
                     and last["td"] not in (st.last_flushed or {}))
        _elog("undo", tiv=last["tiv"], run_id=st.run_id, flushed=not unflushed)
        sent_meta = (st.last_flushed or {}).get(last["td"])
        if pending:
            buf_meta = st.visit_buf.pop().get("meta")   # drop the undone throw from the pending set
            sent_meta = sent_meta or buf_meta
        if not unflushed:
            # Central has this throw (or its queued job will deliver it): void it there, the way a
            # removed phantom voids a reverted dart. Its id stays spent (below), and the flush record
            # forgets it, so a later revert pairs the card without it (0.11.43).
            from trainer.pipeline.removed import record_undone
            record_undone(ctx, sent_meta, last["td"])
            (st.last_flushed or {}).pop(last["td"], None)
        if last.get("rec"):
            # Its record id goes back only when central never saw it, so the rethrow is dart N
            # again with prev = the dart before; an undo after a flush leaves the id spent and
            # the rethrow takes a fresh one — uploaded frames are never relabelled.
            _release_record(st, last["rec"], last.get("prev_rec", 0),
                            give_back=unflushed and not last.get("restored"))
        if st.visit_frames:
            st.visit_frames.pop()             # revert the incremental-diff baseline
        undone = st.game
        keep_table(undone, last["snap"])
        st.game = last["snap"]
        _stats_safe(lambda: _persist_skip_log(stats, st))
        td = Path(last["td"])
        if unflushed:
            if td.exists():
                shutil.rmtree(td)             # never left the rig: nothing needs these frames
        else:
            # Its upload job owns the folder (and frees it after the send): never delete it under
            # the job. The local label says it was undone.
            labp = td / "label.json"
            try:
                if labp.exists():
                    lab = json.loads(labp.read_text())
                    lab["undone"] = True
                    labp.write_text(json.dumps(lab, indent=2))
            except (OSError, ValueError) as e:
                _elog("error", where="undo_flag_label", err=str(e), td=str(td))
        st.throw_in_visit = last["tiv"] - 1
        st.throws_in_session = max(0, st.throws_in_session - 1)
        was_finished, st.finished = st.finished, st.game.is_over
        withdraw_result(ctx, st, undone, was_finished)
        from trainer.photo_pref import round_reopened
        round_reopened(st, ctx)
        from trainer import sign_run
        sign_run.sign_run(ctx, st, trigger="correction")
        # Visit-shrinking: the dispute (if any) described the pre-undo board. Keep it live and
        # the 0.7.50 poll re-assert paints the amber bar forever while the visit is smaller
        # than what was disputed — and a later probe can re-create the dart just deleted
        # (test_poll_gate probe-guard still covers that path when disputed is forced).
        st.disputed = False
        return _game_view()
