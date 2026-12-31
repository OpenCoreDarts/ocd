"""Visit lifecycle: open a new visit after a pull (begin_visit), reset one in place
(review clear), and count the darts standing in it."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING, Protocol

from trainer import stage_retention
from trainer import throw_store
from trainer import params
from trainer.online_match_port import live_match_port, notify_match_port
import trainer.pipeline.anchor as pipeline_anchor
from trainer.pipeline import round_ref
from trainer.pipeline.game_shapes import decided_places, has_new_visit, winner_facts
from trainer.session import SessionState

if TYPE_CHECKING:
    from trainer.context import TrainerContext


class VisitHost(Protocol):
    """What begin_visit / reset_visit_in_place need — trainer.pipeline.Pipeline in production."""
    st: SessionState
    ctx: "TrainerContext"

    def flush_visit(self) -> None: ...
    def handover_from_bulloff(self) -> None: ...
    def record_highscore(self) -> None: ...
    def pub(self, ev_type: str, **data) -> None: ...
    def compute_visit_cap(self) -> int: ...
    def pub_turn(self, player=None, force: bool = False, announce: bool = True) -> None: ...
    def capture_clean_board(self, frames=None, *, tries=None, wait_s=None, who="clean_board"): ...
    def write_anchor(self, frames, who: str, captured_at=None): ...


def held_slots(st) -> int:
    held = st.held or []
    if getattr(st.game, "bounce_rethrows", False):
        return sum(1 for h in held if not h.get("bounce"))
    return len(held)


def darts_down_now(st) -> int:
    return int(st.throw_in_visit or 0) + held_slots(st)


def reset_visit_in_place(p: VisitHost, frames=None, suppress_s=3.0):
    st, ctx = p.st, p.ctx
    touch, capture_clean, write_anchor = ctx.touch, p.capture_clean_board, p.write_anchor
    clear_should_heal = pipeline_anchor.clear_should_heal_offset
    monitor, elog = ctx.monitor, ctx.elog
    n = len(st.held)
    # Every dart thrown away here is KEPT as a record (reason "cleared", 0.11.43) — before anything
    # below moves the round, the slot count or the visit it was seen in. A dart a revert brought
    # back voids its throw, as 👻 does; what the revert still owes is voided as a duplicate.
    from trainer.pipeline.removed import discard_card
    discard_card(ctx, "review_clear")
    st.held = []
    st.pending_out_of_turn = []
    st.disputed = False
    st.dispute_reads = 0
    st.occlusion_at = None              # an obstruction's leaving belongs to the visit thrown away
    st.light_jump = None                # so does an empty-board light change still being watched
    st.pause_ref = None                 # so does a pause's re-read around its darts (pipeline/pause.py)
    st.pending = None
    st.visit_frames = []
    st.history = []
    st.throw_in_visit = 0
    st.awaiting_pull = False
    st.resumed_takeout = False
    st.confirm_snapshot = None          # the visit starts over: nothing confirmed is staged
    st.pull_owed = False
    clean_frames, clean, residual, resid_hist = capture_clean(
        frames, who="review_clear_clean")
    ref = clean_frames if clean_frames else frames
    healed = False
    if (clean is False and ref
            and clear_should_heal(resid_hist,
                                  st.dirty_takeout_residuals or [])):
        if write_anchor(ref, "review_clear"):
            healed = True
            clean = True
            print("[trainer] review_clear: empty-anchor offset "
                  "(residual was %s) — re-synced" % residual, flush=True)
    st.round_dir = throw_store.open_round(st.session_dir, st.round_idx + 1, ref or {},
                                          relieve=lambda: stage_retention.relieve(ctx))
    st.round_idx += 1
    from trainer.photo_pref import mark_if_off
    mark_if_off(st, ctx)
    st.ref_frames = ref
    round_ref.on_open(st, ref, "review_clear", verified=clean is True, judge=st.empty_anchor, elog=elog)
    if monitor is not None:
        monitor.reset_states()
        monitor.reset_peak()
        monitor.suppress(suppress_s)
    elog("review_clear", discarded=n, clean=clean, residual=residual,
         healed=healed, residuals=list(resid_hist),
         round_idx=st.round_idx)
    touch()
    return {"clean": clean, "residual": residual, "discarded": n,
            "healed": healed}


class PlaceHost(Protocol):
    """What announce_places needs: the pipeline itself, or commit()'s narrower view of it."""
    st: SessionState
    ctx: "TrainerContext"

    def pub(self, ev_type: str, **data) -> None: ...


def announce_places(p: PlaceHost, before: list[dict], by_dart: bool = False) -> None:
    """The places decided since `before`, while the game may well go on. A dart that decides the
    win is called with that dart; after a pull or a skipped turn the caller hears it from here."""
    for place in decided_places(p.st.game):
        if place in before:
            continue
        p.pub("place_decided", **place)
        if place["place"] == 1 and not by_dart and p.ctx.caller is not None:
            p.ctx.caller.win_without_a_dart()


def end_without_a_dart(p: VisitHost) -> None:
    """A pull or a skipped turn was the last thing the game waited for (the end of a catch-up
    round): write and sign the result, and announce it. No dart did, so no game event has."""
    st, ctx = p.st, p.ctx
    assert st.game is not None
    st.finished = True
    p.record_highscore()
    from trainer.sign_run import sign_finished
    sign_finished(ctx, st)
    p.pub("game_over", **winner_facts(st.game))
    if ctx.caller is not None:
        ctx.caller.win_without_a_dart()


def begin_visit(p: VisitHost, frames, suppress_s, ref_check: dict | None = None, *,
                pull_emit=None):
    """`compute_visit_cap` freezes st.visit_cap for the visit this opens.

    `ref_check` = {"opener", "verified"}: did the opener read these frames as empty? One that did
    not leaves the round's stored reference pending (trainer/pipeline/round_ref.py).

    `pull_emit` = the landed_at of the pull's own settle (do_takeout). Its throw cooldown is handed
    back once the suppress is armed, so the suppress alone sets the first-dart edge
    (DT_PULL_RELEASES_COOLDOWN)."""
    st, trainer_ctx = p.st, p.ctx
    touch, capture_fn, monitor, elog = (trainer_ctx.touch, trainer_ctx.capture_fn,
                                        trainer_ctx.monitor, trainer_ctx.elog)
    flush_visit, handover = p.flush_visit, p.handover_from_bulloff
    compute_visit_cap, pub_turn = p.compute_visit_cap, p.pub_turn
    dirty_streak = pipeline_anchor.dirty_streak_suspect
    # Dart-count first, rev last. touch() used to run on line 1 while
    # throw_in_visit was still 3; a concurrent /status stored that rev, painted
    # PULL, and never refetched — glow stayed yellow until dart 1.
    st.throw_in_visit = 0
    st.awaiting_pull = False
    st.pull_owed = False                # this IS the pull
    st.pause_ref = None                 # a pause's re-read belongs to the visit before (pipeline/pause.py)
    st.occlusion_at = None              # an obstruction's leaving belongs to the visit before
    st.light_jump = None                # so does an empty-board light change still being watched
    st.pending = None
    st.visit_frames = []
    st.history = []
    st.resumed_takeout = False
    flush_visit()
    if getattr(st, "revert_open", None):
        # the card a revert brought back has been committed by now: an original nothing re-used
        # is a duplicate of a dart committed under a fresh id (an unpaired revert)
        from trainer.pipeline.removed import void_revert_leftovers
        void_revert_leftovers(trainer_ctx, "superseded")
    mp = live_match_port(trainer_ctx)
    holds = False
    if mp is not None:
        try:
            holds = bool(getattr(mp, "holds_darts", lambda: False)())
        except Exception:
            holds = False
    # live() is asked again here (as it always was): the hub poll can flip it between the looks.
    if (st.game is not None and (mp := live_match_port(trainer_ctx)) is not None
            and not mp.allows_scoring() and not st.game.is_over and not holds):
        # A pull on the board that is NOT on turn. The local
        # game is a replica of the hub's journal, and new_visit() is the PULL of whoever's
        # darts stand — the opponent's, on the other board. Running it here cleared the
        # replica's display hold, so this board believed it was on turn while the opponent
        # had not pulled: its darts then went to the hub and were refused, and the hub pull
        # it sent came back "nothing to pull" — the misleading banner. Re-reference the
        # board (the code below) and leave the match alone; the hub poll moves the turn.
        # `holds`: the hub still has darts of THIS board standing. Then the
        # pull is ours whatever the local replica believes — a replica that went wrong
        # (a dart applied past a full visit) swallowed exactly that pull and wedged the
        # match on "waiting for Bob to pull" with Bob's board saying it was their turn.
        # Darts parked early are NOT dropped (a whole visit thrown
        # while told to wait vanished as "pulled"). They were thrown and they count; they
        # are marked pulled so no later proposal diffs against frames of a board that no
        # longer holds them, and they are played in when the turn comes back.
        if st.pending_out_of_turn:
            for e in st.pending_out_of_turn:
                e["pulled"] = True
            elog("out_of_turn_pulled_kept", n=len(st.pending_out_of_turn))
        elog("online_pull_not_on_turn")
    elif st.game is not None and has_new_visit(st.game):
        decided = decided_places(st.game)
        st.game.new_visit()
        store = getattr(trainer_ctx, "stats", None)
        if store is not None and st.run_id:
            trainer_ctx.stats_safe(lambda: store.add_pull(st.run_id))
        announce_places(p, decided)
        tr = getattr(trainer_ctx, "tournaments", None)
        if tr is not None:
            tr.on_visit_pull()
        notify_match_port(trainer_ctx, "match_port_pull", "on_visit_pull", elog=elog)
    if st.game is not None and st.game.is_over and not st.finished:
        if ((getattr(st.game, "is_opening_phase", False)
                or getattr(st.game, "name", None) == "bulloff")
                and st.pending_match):
            handover()
        else:
            end_without_a_dart(p)
    _streaking = dirty_streak(st.dirty_takeout_residuals or [])
    if (frames and st.empty_anchor is not None and capture_fn is not None
            and not _streaking):
        from trainer.monitor import board_change as _bc
        _resid0 = int(_bc(frames, st.empty_anchor))
        if _resid0 >= params._EMPTY_THRESH:
            _snap = capture_fn()
            if _snap:
                _resid1 = int(_bc(_snap, st.empty_anchor))
                if _resid1 < _resid0:
                    frames = _snap
                    elog("begin_visit_resnap", residual_was=_resid0,
                         residual_now=_resid1)
                    if _resid1 >= params._EMPTY_THRESH:
                        print("[trainer] ⚠ begin_visit baseline still dirty "
                              "residual=%s — next dart may phantom"
                              % _resid1, flush=True)
    st.round_dir = throw_store.open_round(st.session_dir, st.round_idx + 1, frames,
                                          relieve=lambda: stage_retention.relieve(trainer_ctx))
    st.round_idx += 1
    from trainer.photo_pref import mark_if_off
    mark_if_off(st, trainer_ctx)
    # The judge is the empty anchor as it stands NOW: a manual Pull writes its own frames as the
    # anchor only after this returns.
    rc = ref_check or {}
    round_ref.on_open(st, frames, rc.get("opener", "pull"), verified=bool(rc.get("verified")),
                      judge=st.empty_anchor, elog=elog)
    st.visit_cap = compute_visit_cap()
    st.ref_frames = frames
    if monitor is not None:
        monitor.reset_states()
        monitor.suppress(suppress_s)
        if pull_emit is not None and params.PULL_RELEASES_COOLDOWN:
            _release_pull_cooldown(st, monitor, elog, pull_emit, suppress_s)
    pub_turn()
    touch()
    # you-require names the player about to throw. Casual x01 rotates in new_visit,
    # above; at confirm time current_player is still whoever just threw. A deferred
    # pub_turn has not called on_turn — open_visit still speaks. If pub_turn already
    # did, Caller._opened_for makes this a no-op. A finished game must not open
    # another visit: that would forget the gameshot.
    if st.game is not None and not st.game.is_over:
        caller = getattr(trainer_ctx, "caller", None)
        if caller is not None:
            try:
                nxt = getattr(st.game, "current_player", None) or st.player
                remote = False
                try:
                    # Already imported at module level. A second import would make the
                    # name local for the whole function and break the earlier call.
                    mp = live_match_port(trainer_ctx)
                    if mp is not None:
                        remote = not bool(mp.allows_scoring())
                except Exception:
                    pass
                caller.open_visit(nxt, remote)
            except Exception:
                pass


def _release_pull_cooldown(st, monitor, elog, pull_emit, suppress_s) -> None:
    """After the suppress (so release_cooldown's re-arm is inert): hand the pull's own cooldown back.
    Where it would have ended is kept, so a light change in the window it used to cover is still
    kept out (decide._release_light_change via=pull_release)."""
    release = getattr(monitor, "release_pull_cooldown", None)
    edge = release(pull_emit) if release is not None else None
    if not edge:
        return
    st.pull_light_until = float(edge)
    elog("pull_cooldown_released", landed_at=pull_emit, suppress_s=suppress_s,
         edge_in_s=round(float(edge) - time.time(), 3))
