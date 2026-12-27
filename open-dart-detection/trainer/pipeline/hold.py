"""Batch review: hold a detected dart for review, preview the held visit against a copy of
the live game, and commit the held visit as a set (plus the reconcile shadow). Pipeline
binds these to its session; `visit_cap` here is always the FROZEN cap of the visit."""
from __future__ import annotations

import copy
import time
from typing import TYPE_CHECKING, Any, Protocol

from trainer.games.base import DARTS_PER_VISIT, Throw
from trainer.pipeline.dart import Dart
from trainer.pipeline.errors import GAME_REFUSED, PipelineConflict
from trainer.pipeline.events import (bus_throw_facts, landing_target, last_bus_throw_facts,
                                     throw_run_id)
from trainer.visit_band import attach_visit_band, held_scores
from trainer.pipeline.game_shapes import has_commit_visit_end
from trainer.session import SessionState

if TYPE_CHECKING:
    from trainer.pipeline.decide import PollResult
    from trainer.context import TrainerContext


class PreviewHost(Protocol):
    """What preview reads — trainer.pipeline.core.Pipeline in production."""
    st: SessionState
    # One pre-apply fact dict per held dart, written by preview(). Not part of /status.
    _bus_throw_facts: list[dict]

    def game_view(self) -> dict: ...
    def visit_plan(self, g, darts_left: int) -> list: ...
    def visit_plan_kind(self, g, darts_left: int) -> str | None: ...
    def frozen_visit_cap(self) -> int: ...


class ShadowHost(Protocol):
    """What shadow_reconcile reads — trainer.pipeline.core.Pipeline in production."""
    st: SessionState
    ctx: "TrainerContext"


class HoldHost(Protocol):
    """What hold / commit_held need — trainer.pipeline.Pipeline in production."""
    st: SessionState
    ctx: "TrainerContext"
    # {"depth", "handover"}: a batch flush in progress defers the bull-off handover.
    commit_batch: dict

    def preview(self) -> dict: ...
    def pub(self, ev_type: str, **data) -> None: ...
    def pub_turn(self, player=None, force: bool = False, announce: bool = True) -> None: ...
    def frozen_visit_cap(self) -> int: ...
    def commit(self, frames, dart: Dart, *, flight=None, landed_published: bool = False) -> dict[str, Any]: ...
    def shadow_reconcile(self) -> None: ...
    def handover_from_bulloff(self) -> None: ...


def _attempt_ends_visit(g) -> bool:
    """The checkout family (Checkout 121, Finishing 50 — a Checkout subclass): each visit IS one
    attempt, so the attempt settling settles the visit. Read here, by type, so the game rules in
    trainer/games (central replays a byte copy of them) stay untouched. Pass-the-board wraps the
    games in MultiPlayer: its sub-games are all one mode."""
    from trainer.games.checkout import Checkout
    if isinstance(g, Checkout):
        return True
    subs = getattr(g, "games", None)
    return bool(subs) and isinstance(subs[0], Checkout)


def closes_visit(g, e) -> bool:
    """Does game event `e` end the thrower's visit for good? A won leg, a finished game, or a game's
    half (Scram: the last close swaps the roles — the darts after it would count nothing). A bust
    does NOT in x01: players practising x01 throw their remaining darts after one, and those are
    recorded. In the checkout family a finish or a bust ends the attempt — and so the visit
    ("a new visit with pull in between"): the darts after it would otherwise
    be scored on the NEXT attempt's number before any pull. A third-dart miss ends the visit by
    count, not here."""
    if e.type in ("leg_complete", "game_over", "half_complete"):
        return True
    if _attempt_ends_visit(g):
        return e.type == "bust" or (e.type == "round_complete" and bool(e.payload.get("made")))
    return False


def is_success(e) -> bool:
    """The game's own verdict that a dart did something good — the one place the success moment
    is derived. A checkout made in the checkout
    family, a won leg, a game won (`won` / `winner`, a Shanghai). Never a bust, never a game that
    ended by running out of rounds or numbers."""
    if e.type == "leg_complete":
        return True
    if e.type == "round_complete":
        return bool(e.payload.get("made"))
    if e.type == "game_over":
        return bool(e.payload.get("won") or e.payload.get("winner") or e.payload.get("shanghai"))
    return False


def preview(p: PreviewHost, score_parts_fn):
    """Batch-review view: held darts scored against a deepcopy of the live game.
    `score_parts_fn` is passed in so trainer.pipeline.core's `score_parts` stays the seam."""
    st, game_view, visit_plan, visit_cap = p.st, p.game_view, p.visit_plan, p.frozen_visit_cap
    # Pre-apply facts for each held dart. Stashed on the host, not returned:
    # this dict is the /status envelope in batch review, and these facts belong
    # on the event bus only. Cleared before the copy, so a raise leaves an empty
    # list instead of the previous dart's facts.
    bus_facts: list[dict] = []
    p._bus_throw_facts = bus_facts
    g = copy.deepcopy(st.game) if st.game is not None else None
    hits, bust_idx, closed_idx, success, unopened = [], None, None, False, 0
    for i, h in enumerate(st.held):
        # Pre-apply: what this dart faced (facts, the target). The verdict keys are filled
        # in below, once this dart has been applied to the copy.
        landing = bus_throw_facts(g)
        landing.update(landing_target(g))
        bus_facts.append(landing)
        succeeded_here = False
        c = h["confirmed"]
        if c is None:
            sc, sec, rg = "MISS", None, "miss"
        else:
            sc, sec, rg = score_parts_fn(c["x"], c["y"])
        hit = None
        on_track = None
        if g is not None and not g.is_over:
            for e in g.apply_throw(Throw(sc, sec, rg,
                                         c["x"] if c else None, c["y"] if c else None)):
                if e.type == "score_update" and "hit" in e.payload:
                    hit = bool(e.payload["hit"])
                if "on_track" in e.payload:
                    on_track = bool(e.payload["on_track"])
                if e.payload.get("opened") is False:
                    unopened += 1
                if e.type == "bust" and bust_idx is None:
                    bust_idx = i
                if closed_idx is None and closes_visit(g, e):
                    closed_idx = i
                if is_success(e) and bust_idx is None:
                    success = True
                    succeeded_here = True
        if g is not None:
            # The visit as it stands after this dart. A correction can still change it;
            # the commit's own events are final.
            landing.update({"closes_visit": closed_idx == i, "preview_success": succeeded_here,
                            "preview_over": bool(g.is_over)})
            if on_track is not None:
                landing["on_track"] = on_track
        hits.append(hit)
    _pt = None
    if g is not None:
        _pt = getattr(g, "display_target", g.current_target)
    darts_left = visit_cap() - len(st.held)
    return {"preview_state": (g.state() if g is not None else None),
            "preview_target": _pt,
            "preview_over": (g.is_over if g is not None else False),
            "preview_busted": bust_idx is not None,
            "preview_bust_idx": bust_idx,
            # a held dart ended the visit (leg won, game over): nothing after it is a
            # dart of this visit, the next change at the board is the pull
            "preview_visit_closed": closed_idx is not None,
            "preview_closed_idx": closed_idx,
            # how many of the held darts, always the first ones, came before the double that
            # opens the player (Double-In): thrown, worth nothing
            "preview_unopened": unopened,
            # a held dart checked out / won the leg or game: the UI's success moment
            "preview_success": success,
            "preview_scoreboard": g.scoreboard() if g else None,
            "held_hits": hits,
            **game_view(),
            # a closed visit has no darts left to plan: the next leg's / attempt's route would
            # paint the empty slots before the pull (match501 after a leg won on dart 1 or 2)
            "plan": visit_plan(g, darts_left) if closed_idx is None else [],
            "plan_kind": ((p.visit_plan_kind(g, darts_left)
                           if hasattr(p, "visit_plan_kind") else None)
                          if closed_idx is None else None)}


def hold(p: HoldHost, frames, proposed, source, *, score_parts_fn, confidence=1.0, flight=None,
         uncertain=False, miss_mass=None, no_position=False, arb=None, proposal_frames=None) -> PollResult:
    """Detect a dart but DON'T commit — buffer it for review. `score_parts_fn` is passed in so
    trainer.pipeline.core's module-level `score_parts` stays the seam (test_telemetry patches it)."""
    st = p.st
    preview_fn, touch, elog = p.preview, p.ctx.touch, p.ctx.elog
    pub, pub_turn, visit_cap = p.pub, p.pub_turn, p.frozen_visit_cap
    if len(st.held) >= visit_cap():
        elog("hold_refused", reason="visit_full", n_held=len(st.held))
        return {"event": False, "visit_full": True, "contact_mm": None, **preview_fn()}
    if st.held:
        pv0 = preview_fn()
        if pv0.get("preview_visit_closed"):
            # a hand reaching for the darts after the checkout was held as a
            # third dart, offered to the hub ("not your turn") and committed into the next leg
            elog("hold_refused", reason="visit_closed", n_held=len(st.held),
                 closed_idx=pv0.get("preview_closed_idx"))
            return {"event": False, "visit_full": True, "contact_mm": None, **pv0}
    st.takeout_snapshot = None
    st.pull_owed = False                # the visit goes on: no pull is owed for it yet
    from trainer.pipeline import pause
    after_pause = pause.take_after_pause(st)    # read across a pause: out of training (pause.py)
    st.held.append({"after_pause": after_pause,"frames": frames, "proposed": proposed,
                    "confirmed": None if no_position else proposed, "source": source,
                    "confidence": confidence, "uncertain": bool(uncertain), "flight": flight,
                    "miss_mass": miss_mass, "no_position": bool(no_position),
                    "shown_miss": bool(no_position),     # stays true after a tap clears no_position
                    "model_version": st.model_version, "arb": arb,
                    "proposal_frames": proposal_frames, "held_ts": time.time()})
    touch()
    elog("hold", n_held=len(st.held), confidence=round(float(confidence), 4), source=source,
         uncertain=bool(uncertain), capture_source="live",
         miss_mass=(round(float(miss_mass), 4) if miss_mass is not None else None))
    if no_position:
        _sc, _sec, _rg = "MISS", None, "miss"
    else:
        _sc, _sec, _rg = score_parts_fn(proposed["x"], proposed["y"])
    pv = preview_fn()
    caller = getattr(p.ctx, "caller", None)
    if caller is not None:
        try:
            caller.on_visit(pv, [h.get("score") for h in (pv.get("held") or [])])
        except Exception:
            pass
    _hit = (pv.get("held_hits") or [None])[-1]
    _facts = last_bus_throw_facts(p)
    _on_track = _facts.get("on_track") if isinstance(_facts, dict) else None
    if _rg == "miss":
        _oc = "miss"
    elif pv.get("preview_busted") and pv.get("preview_bust_idx") == len(st.held) - 1:
        _oc = "bust"
    elif _hit is True:
        _oc = "hit_target"
    else:
        _oc = "scored"
    _band: dict = {}
    attach_visit_band(
        _band, held_scores(pv), cap=visit_cap(),
        busted=bool(pv.get("preview_busted")), checkout=bool(pv.get("preview_success")),
        mode=getattr(st, "mode", None))
    _landed = dict(score=_sc, sector=_sec, ring=_rg,
                   confidence=float(confidence), held_idx=len(st.held) - 1,
                   throw_in_visit=len(st.held), hit=_hit, outcome=_oc,
                   run_id=throw_run_id(st), **_facts, **_band)
    if _on_track is not None:
        _landed["on_track"] = _on_track
    pub("dart_landed", **_landed)
    _pv_state = pv.get("preview_state") or {}
    if not _pv_state.get("is_over"):
        pub_turn(_pv_state.get("display_current_player")
                 or _pv_state.get("current_player"))
    if len(st.held) == visit_cap():
        pub("visit_full", n=len(st.held))
    return {"event": True, "contact_mm": proposed, "held_idx": len(st.held) - 1,
            "visit_full": len(st.held) >= visit_cap(), "confidence": confidence,
            "uncertain": bool(uncertain), **pv}


def shadow_reconcile(p: ShadowHost):
    """SHADOW: would the settled-state chain have recovered / over-counted? Changes nothing."""
    st, monitor, elog = p.st, p.ctx.monitor, p.ctx.elog
    from trainer import params
    if monitor is None or not params.SHADOW_RECONCILE:
        return                        # DT_SHADOW_RECONCILE off (default since 0.11.15): no event
    try:
        from trainer.reconcile import shadow_outcome
        states = monitor.states()
        n_live = sum(1 for h in st.held if h.get("source") != "manual-add")
        n_confirmed = len(st.held)
        out = shadow_outcome(states, st.ref_frames or {}, n_live, n_confirmed)
        elog("shadow_reconcile", **out)
    except Exception as e:
        elog("error", where="shadow_reconcile", err=str(e))


def commit_held(p: HoldHost, frames_at_pull=None):
    """Commit the held darts as a set in throw order. Clears `held`.

    `frames_at_pull`: the pull's own photograph (both pull doors already hold one: the verdict
    frames / the manual Pull's snapshot). A dart held without frames (➕ add, 💥 bounce) is filed
    under it instead of a fresh capture_fn() — ~0.5 s each on the Pi, and the new visit's
    post-pull suppress only starts after this flush, so every hand-added dart stretched the next
    visit's blind window.
    Same picture either way: the board after the pull. None (✓ Confirm, darts still in the board)
    photographs as before."""
    st, batch, trainer_ctx = p.st, p.commit_batch, p.ctx
    commit_fn, shadow_fn, handover = p.commit, p.shadow_reconcile, p.handover_from_bulloff
    touch, pub_turn, capture_fn = trainer_ctx.touch, p.pub_turn, trainer_ctx.capture_fn
    shadow_fn()
    held, st.held = st.held, []
    touch()
    # Trim at the PHYSICAL turn (3 darts), not st.visit_cap: a bull-off surplus past
    # the round's cap of 2 is recorded-not-scored — the game layer refuses to score
    # it, but its record must survive to flush as bull-off training data
    # (test_the_surplus_dart_is_still_kept_as_bulloff_training_data).
    if len(held) > DARTS_PER_VISIT:
        print("[trainer] commit_held: dropping %d extra dart(s) past %d"
              % (len(held) - DARTS_PER_VISIT, DARTS_PER_VISIT), flush=True)
        held = held[:DARTS_PER_VISIT]
    events = []
    visit_uncertain = any(h.get("late_add") for h in held)
    batch["depth"] += 1
    batch["refused"] = 0
    pending_handover = False
    try:
        for h in held:
            fr = (h["frames"] if h["frames"] is not None
                  else frames_at_pull if frames_at_pull else capture_fn())
            dart = Dart(confirmed=h["confirmed"], proposed=h["proposed"], source=h["source"],
                        late_add=h.get("late_add", False), confidence=h.get("confidence"),
                        bounce=h.get("bounce", False), miss_mass=h.get("miss_mass"),
                        no_position=h.get("no_position", False),
                        shown_miss=bool(h.get("shown_miss", False)),
                        label_only=bool(h.get("label_only", False)),
                        model_version=h.get("model_version"),
                        visit_uncertain=visit_uncertain, arb=h["arb"] if h.get("arb") else None,
                        proposal_frames=h.get("proposal_frames"),
                        record_index=h.get("record_index"),
                        multi_dart=h.get("multi_dart_suspect") or None,
                        after_pause=bool(h.get("after_pause")))
            try:
                r = commit_fn(fr, dart, flight=h.get("flight"), landed_published=True)
            except PipelineConflict as exc:
                if exc.detail != GAME_REFUSED:
                    raise
                # The game refused this dart: commit kept it as a removed record, not a
                # counted dart. Once the game or the seat is over, every later dart of
                # the same card is refused with it and kept the same way.
                if not batch["refused"]:
                    batch["refused"] = len(held) - held.index(h)
                continue
            events.extend(r.get("events", []))
    finally:
        batch["depth"] -= 1
        if not batch["depth"]:
            pending_handover, batch["handover"] = batch["handover"], False
    if (pending_handover and st.pending_match
            and (getattr(st.game, "is_opening_phase", False)
                 or getattr(st.game, "name", None) == "bulloff")):
        handover()
    if st.game is not None and not st.game.is_over:
        pub_turn()
    if has_commit_visit_end(st.game):
        st.game.commit_visit_end()
        tr = getattr(trainer_ctx, "tournaments", None)
        if tr is not None:
            tr.on_visit_end()
    return events
