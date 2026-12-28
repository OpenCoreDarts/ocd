"""Trainer-side tournament orchestration. The runner TRANSCRIBES what the game
code decides — it never computes a dart's meaning. Journal = the durable record (policy A)."""
from __future__ import annotations

import functools
import random
import threading
import uuid
from dataclasses import dataclass
from typing import Any, TypedDict
from pathlib import Path

from trainer.identity import normalize_player
from trainer.tournament.formats import (OFFLINE_FORMATS, DoubleElim, Engine, Result, SingleElim,
                                       make_format)
from trainer.tournament.journal import Journal, JournalBroken, JournalCorrupt
from trainer.tournament.replay import ReplayDivergence, replay_match


PINNED = {"start": 501, "double_out": True}

# Bracket formats whose draw is seated by a layout (formats._seat_draw). A `draw` event names the
# layout it was made under; one without it was drawn before 0.11.37 and folds as "append".
SEEDED_FORMATS = ("single_elim", "double_elim")
SEEDING = "standard"


def _make_engine(fmt, order, cfg, seeding=None):
    params = {"seeding": seeding or "append"} if fmt in SEEDED_FORMATS else {}
    return make_format(fmt, order, cfg["legs_to_win"], cfg.get("final_legs_to_win"), **params)


def _locked(fn):
    """Fold → compute → append as one step. The routes run in FastAPI's thread pool and the
    scoring hooks on the decision loop; two writers that folded the same state could journal the
    same walkover twice. The lock is the board's scoring lock (an RLock), so
    there is one lock order: the runner calls the pipeline, never the other way round under it."""
    @functools.wraps(fn)
    def run(self, *a, **k):
        with self._lock:
            return fn(self, *a, **k)
    return run


class AlreadyRetired(ValueError):
    """The entrant is already retired; a second entrant_retired would add nothing (422)."""


class DuplicateEntrant(ValueError):
    """The name is already entered (trimmed, case-folded — identity.normalize_player). A match501
    refuses two identical names, so a second "Dave" could be entered but never play."""  # not editable, ever


class LiveMatch(TypedDict):
    """A journaled match_started with no match_won yet: who plays, and the facts since."""
    match_id: str
    slot_id: str
    run_id: str | None
    entrants: list[str]
    players: list[str] | None
    ranked: bool
    legs_to_win: int
    starter: int | None
    starter_mode: str | None
    events: list[dict]


@dataclass
class Tournament:
    tid: str
    name: str
    cfg: dict                 # {start, double_out, legs_to_win, final_legs_to_win, ranked}
    format_name: str
    entrants: dict            # entrant_id -> {"name": str, "npub": str|None, "retired"?: bool}
    order: list | None        # draw order (entrant_ids) or None pre-draw
    engine: "Engine | None"   # Format instance, None pre-draw
    live_match: LiveMatch | None   # unterminated match_started + trailing throw/leg events
    completed: bool
    cancelled: bool = False   # player deleted/aborted — not a natural finish


class TournamentRunner:
    def __init__(self, ctx, pipe):
        self.ctx, self.pipe = ctx, pipe
        self.dir = Path(ctx.out_dir) / "tournaments"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._journals: dict[str, Journal] = {}
        self._live: dict | None = None # set by start_next_match / resume
        self._journal_broken = False  # set on any append OSError; cleared only by process restart
        self._starting: str | None = None  # tid whose match the board is starting (outside the lock)
        self._dup_logged: set = set()      # (tid, seq) of skipped duplicate walkovers, logged once
        st = getattr(ctx, "st", None)
        self._lock = getattr(st, "scoring_lock", None) or threading.RLock()

    # -- storage ---------------------------------------------------------------------------------
    def _journal(self, tid: str) -> Journal:
        if tid not in self._journals:
            p = self.dir / ("%s.jsonl" % tid)
            if not p.exists():
                raise KeyError("unknown tournament %s" % tid)
            self._journals[tid] = Journal(p)
        return self._journals[tid]

    def _events(self, tid: str) -> list[dict]:
        return self._journal(tid).events

    # -- lifecycle -------------------------------------------------------------------------------
    @_locked
    def create(self, name, format_name, legs_to_win, final_legs_to_win=None, ranked=True,
               starter_mode="off"):
        if format_name not in OFFLINE_FORMATS:
            raise ValueError("format %s is not offered offline" % format_name)
        make_format(format_name, ["_a", "_b"], int(legs_to_win), final_legs_to_win)  # validates
        tid = uuid.uuid4().hex
        j = Journal(self.dir / ("%s.jsonl" % tid))
        j.append({"type": "created", "tournament_id": tid, "name": str(name),
                  "format": format_name, "ranked": bool(ranked),
                  "cfg": {**PINNED, "legs_to_win": int(legs_to_win),
                          "final_legs_to_win": (int(final_legs_to_win)
                                                if final_legs_to_win else None),
                          "starter_mode": str(starter_mode or "off")}})
        self._journals[tid] = j
        return {"tournament_id": tid}

    @_locked
    def add_entrant(self, tid, name):
        t = self.tournament(tid)
        if t.completed:
            raise ValueError("tournament already finished")
        if t.order is not None:
            raise ValueError("draw already made — entrants are closed")
        # Refused at the command, never in _fold: a journal written before this check still loads.
        key = normalize_player(str(name))
        if any(normalize_player(str(e.get("name") or "")) == key for e in t.entrants.values()):
            raise DuplicateEntrant("already entered")
        npub = self.ctx.player_npub(name) # a key file's, or a live guest's
        eid = uuid.uuid4().hex
        self._journal(tid).append({"type": "entrant_added", "entrant_id": eid,
                                   "name": str(name).strip(), "npub": npub})
        return {"entrant_id": eid}

    @_locked
    def draw(self, tid, order=None):
        t = self.tournament(tid)
        if t.completed:
            raise ValueError("tournament already finished")
        if t.order is not None:
            raise ValueError("draw already made")
        ids = list(t.entrants.keys())
        if len(ids) < 2:
            raise ValueError("need at least 2 entrants")
        if order is None:
            order = list(ids)
            random.shuffle(order)
        if sorted(order) != sorted(ids):
            raise ValueError("order must be a permutation of the entrants")
        engine = _make_engine(t.format_name, order, t.cfg, SEEDING)
        evs = [{"type": "draw", "order": list(order)}]
        if t.format_name in SEEDED_FORMATS:
            evs[0]["seeding"] = SEEDING
        for slot_id, ent in engine.byes():
            evs.append({"type": "bye_awarded", "slot_id": slot_id, "entrant_id": ent})
        self._journal(tid).append_all(evs)
        return {"order": order, "byes": engine.byes()}

    # -- fold ------------------------------------------------------------------------------------
    @_locked
    def tournament(self, tid) -> Tournament:
        return self._fold(tid, self._events(tid))

    def _fold(self, tid, events) -> Tournament:
        name, cfg, fmt, ranked = "", dict(PINNED), None, True
        entrants, order, engine = {}, None, None
        # Voiding is ORDER-AWARE, never a blanket id set: a voided
        # slot gets REPLAYED under the same match_id ("tid/slot" is deterministic per slot), and
        # a pre-scanned voided set swallowed the replayed attempt's match_won — the player won
        # Ann vs a player and every fold recomputation took the win back. match_voided applies to
        # what exists WHEN IT IS FOLDED: the in-flight attempt, or an already-recorded result.
        cur_match: LiveMatch | None = None
        cancelled = False
        for e in events:
            t = e["type"]
            if t == "created":
                name, fmt, ranked, cfg = e["name"], e["format"], e["ranked"], dict(e["cfg"])
                cfg["ranked"] = ranked
            elif t == "entrant_added":
                entrants[e["entrant_id"]] = {"name": e["name"], "npub": e.get("npub")}
            elif t == "draw":
                order = list(e["order"])
                engine = _make_engine(fmt, order, cfg, e.get("seeding"))
            elif t == "bye_awarded":
                # construction-time byes already applied when make_format runs after draw
                pass
            elif t == "match_started":
                cur_match = {"match_id": e["match_id"], "slot_id": e["slot_id"],
                             "run_id": e.get("run_id"), "entrants": list(e["entrants"]),
                             "players": list(e["players"]) if e.get("players") else None,
                             "ranked": e.get("ranked", False),
                             "legs_to_win": e["legs_to_win"],
                             "starter": e.get("starter"),
                             "starter_mode": e.get("starter_mode"),
                             "events": []}
            elif cur_match is not None and t in ("throw_committed", "throw_corrected",
                                                 "throw_voided", "visit_ended", "visit_pull",
                                                 "visit_rewound", "leg_won",
                                                 "starter_resolved"):
                # visit_rewound MUST be collected too — replay.apply_rewinds consumes it; a
                # dropped fact re-creates the divergence it exists to prevent.
                # starter_resolved: decider re-roll / bulloff handover — resume must apply it.
                cur_match["events"].append(e)
                if t == "starter_resolved" and e.get("starter") is not None:
                    cur_match["starter"] = int(e["starter"])
            elif t == "match_won" and cur_match is not None:
                # walkovers arrive as journaled match_started+match_won pairs
                if engine is not None:
                    if e.get("walkover") and cur_match["slot_id"] in engine.results:
                        # the same walkover journaled twice (two writers raced before the lock):
                        # the first one stands; a raise here would brick every route of the cup
                        key = (tid, e.get("seq"))
                        if key not in self._dup_logged:     # every fold sees it; log it once
                            self._dup_logged.add(key)
                            elog = getattr(self.ctx, "elog", None)
                            if elog is not None:
                                elog("tournament_duplicate_walkover", tournament_id=tid,
                                     slot_id=cur_match["slot_id"], seq=e.get("seq"))
                    else:
                        engine.record_result(Result(cur_match["slot_id"], e["winner_entrant"],
                                                    tuple(e["legs"])))
                cur_match = None
            elif t == "entrant_retired":
                # NEVER engine.retire here — walkovers are journaled as match_won facts
                eid = e["entrant_id"]
                if eid in entrants:
                    entrants[eid]["retired"] = True
            elif t == "match_voided":
                if cur_match is not None and cur_match["match_id"] == e["match_id"]:
                    cur_match = None          # void of the in-flight attempt: drop its events
                elif engine is not None:
                    # void of a COMPLETED match: undo its recorded result. Deterministic on
                    # refold — the route validated this void against the same folded state.
                    engine.void_result(e["match_id"].split("/", 1)[1])
            elif t == "cancelled":
                # Delete: ends the tournament without a natural champion. Any in-flight
                # attempt is voided in the same batch *before* this event (cancel()).
                cancelled = True
                cur_match = None
            elif t == "completed":
                pass
        if fmt is None:          # every journal starts with `created`; one without it is no tournament
            raise JournalCorrupt(0, "(no created event)")
        return Tournament(tid=tid, name=name, cfg=cfg, format_name=fmt, entrants=entrants,
                          order=order, engine=engine, live_match=cur_match,
                          completed=cancelled or bool(engine and engine.is_complete()),
                          cancelled=cancelled)

    @_locked
    def list_tournaments(self) -> list[dict]:
        rows: list[dict[str, Any]] = []          # one JSON row per journal
        for p in sorted(self.dir.glob("*.jsonl")):
            tid = p.stem
            mtime = p.stat().st_mtime
            try:
                t = self.tournament(tid)
                rows.append({
                    "tournament_id": tid,
                    "name": t.name,
                    "format": t.format_name,
                    "completed": t.completed,
                    "cancelled": t.cancelled,
                    "n_entrants": len(t.entrants),
                    "in_flight": t.live_match is not None,
                    "mtime": mtime,
                })
            except (JournalCorrupt, ValueError):     # unreadable, or facts that fit no match
                rows.append({
                    "tournament_id": tid,
                    "name": "(corrupt journal)",
                    "corrupt": True,
                    "completed": True,  # unplayable — sort with finished
                    "cancelled": False,
                    "in_flight": False,
                    "mtime": mtime,
                })
        # open first, then mtime descending
        rows.sort(key=lambda r: (bool(r.get("completed")), -r["mtime"]))
        return rows

    @staticmethod
    def _slot_dict(slot) -> dict | None:
        if slot is None:
            return None
        return {
            "slot_id": slot.slot_id,
            "a": slot.a,
            "b": slot.b,
            "legs_to_win": slot.legs_to_win,
            "ranked_allowed": slot.ranked_allowed,
        }

    @_locked
    def state(self, tid: str) -> dict:
        t = self.tournament(tid)
        nxt = t.engine.next_match() if t.engine is not None else None
        return {
            "tournament_id": tid,
            "name": t.name,
            "format": t.format_name,
            "cfg": t.cfg,
            "entrants": t.entrants,  # entrant_id → {name, npub?, retired?}
            "order": t.order,
            "engine": t.engine.state() if t.engine is not None else None,
            "next_match": self._slot_dict(nxt),
            "live_match": t.live_match,
            "in_flight": t.live_match is not None,
            "completed": t.completed,
            "cancelled": t.cancelled,
            "standings": (t.engine.standings() if t.engine is not None else None),
            "retirable": self._retirable(t),
        }

    @staticmethod
    def _retirable(t: Tournament) -> list[str]:
        """Who a Retire can still apply to, in entry order: drawn, not finished, still in the
        cup (not knocked out), not retired, not in the match in flight. The ⋯ menu offers
        Retire only when this is not empty."""
        if t.engine is None or t.completed:
            return []
        eng = t.engine
        losses: dict[str, int] = {}
        for res in eng.results.values():
            if isinstance(eng, DoubleElim):
                loser = eng.loser_of(res)
            elif isinstance(eng, SingleElim):
                a, b = eng._pair(*eng._parse(res.slot_id))
                loser = b if res.winner == a else a
            else:
                loser = None                       # round robin: nobody is knocked out
            if loser is not None:
                losses[loser] = losses.get(loser, 0) + 1
        lives = 2 if t.format_name == "double_elim" else 1
        busy = set((t.live_match or {}).get("entrants") or [])
        return [eid for eid, e in t.entrants.items()
                if not e.get("retired") and eid not in busy
                and (t.format_name == "round_robin" or losses.get(eid, 0) < lives)]

    def live(self):
        return self._live

    def starting(self) -> bool:
        """The board is starting a tournament match right now (start_game runs outside the lock)."""
        return self._starting is not None

    @_locked
    def pause_live(self) -> dict | None:
        """The board let go of the live match without a verdict (New game → Abandon & continue).

        The journal keeps it in flight, exactly as after a restart, so Tournaments → Resume match
        replays it (the runner kept it live and the board was wedged)."""
        live, self._live = self._live, None
        return live

    # -- journal write (policy A) ----------------------------------------------------------------
    def _safe_append(self, tid: str, events: list[dict]) -> None:
        try:
            self._journal(tid).append_all(events)
        except OSError:
            self._journal_broken = True
            raise

    @staticmethod
    def _after_snapshot(g) -> dict:
        return {"cur": g.cur, "legs": list(g.legs), "remaining": [s.score for s in g.games]}

    @staticmethod
    def _ev_type(e):
        return e.type if hasattr(e, "type") else e.get("type")

    @staticmethod
    def _ev_payload(e) -> dict:
        return e.payload if hasattr(e, "payload") else (e.get("payload") or {})

    def _name_to_entrant(self) -> dict:
        live = self._live or {}
        return dict(zip(live.get("players") or [], live.get("entrants") or []))

    def _thrower_name(self, events) -> str:
        """Display name of the player who just threw (pre-switch), from post-apply state + events."""
        g = self.ctx.st.game
        for e in events:
            t = self._ev_type(e)
            if t == "leg_complete" or (t == "game_over" and "winner" in self._ev_payload(e)):
                return self._ev_payload(e)["winner"]
        if any(self._ev_type(e) == "round_complete" for e in events):
            return g.players[1 - g.cur]
        return g.players[g.cur]

    def _leg_index(self, events) -> int:
        """Leg number the throw belonged to (1-based). Post-apply: use event leg if this throw ended a leg."""
        for e in events:
            t = self._ev_type(e)
            if t in ("leg_complete", "game_over"):
                leg = self._ev_payload(e).get("leg")
                if leg is not None:
                    return int(leg)
        g = self.ctx.st.game
        return sum(g.legs) + 1

    # -- match flow ------------------------------------------------------------------------------
    @_locked
    def _plan_start(self, tid, slot_id, can_ask=False):
        """Everything a start checks, under the lock. Returns what start_game and the
        match_started fact need."""
        if self._journal_broken:
            raise JournalBroken()
        if self._live is not None:
            raise ValueError("a tournament match is already in flight")
        swept = (self.tournament(tid).engine is not None
                 and self._sweep_walkovers(tid))   # never seat a retired entrant
        t = self.tournament(tid)
        if swept and slot_id is not None:
            nxt = t.engine.next_match() if t.engine is not None else None
            if t.completed or nxt is None or nxt.slot_id != slot_id:
                # the page offered the bracket it last saw; walkovers moved it on
                raise ValueError("the bracket was updated — walkovers were recorded; "
                                 "check the next match")
        if t.completed:
            raise ValueError("tournament already finished")
        if t.engine is None:
            raise ValueError("draw first")
        if t.live_match is not None:
            # paused by New game or a restart: a second start would bury it in the journal
            raise ValueError("a match is in flight — resume or void it first")
        slot = t.engine.next_match()
        if slot is None:
            raise ValueError("no match ready")
        if slot_id is not None and slot.slot_id != slot_id:
            raise ValueError("slot %s is not next (next is %s)" % (slot_id, slot.slot_id))
        if slot.a is None or slot.b is None:
            raise ValueError("slot %s is not ready" % slot.slot_id)
        players = [t.entrants[slot.a]["name"], t.entrants[slot.b]["name"]]
        entrants = [slot.a, slot.b]
        for p in players:          # a guest whose pass ended: the match waits, the bracket pauses
            if self.ctx.player_guest_locked(p):
                raise ValueError("%s's guest pass has ended — open a new one to play this match" % p)
            if self.ctx.player_closed(p):   # the one closed state: a bound name, no live proof
                raise ValueError("%s's name belongs to a Player ID — scan a guest pass with it to play" % p)
        from trainer import send_consent
        if can_ask:
            send_consent.ask_first(self.ctx, players)
        identity = self.ctx.identity
        import random as _random
        from trainer.games.match_rules import resolve as resolve_match_rules
        from trainer import board_ids
        rules = resolve_match_rules(
            players, slot.legs_to_win, bool(t.cfg.get("ranked")),
            t.cfg.get("starter_mode", "off"),
            identity_present=identity is not None,
            # an entrant's ID is made by the start itself: it counts as signed in here
            signed_in=board_ids.signed_in_at_start(self.ctx),
            rng=_random.Random())
        # RUNNER policy: degrade to friendly rather than refuse
        ranked = rules.ranked and all(send_consent.may_send(self.ctx, p)
                                      and send_consent.may_rank(self.ctx, p) for p in players)
        match_id = "%s/%s" % (tid, slot.slot_id)
        return {"slot": slot, "players": players, "entrants": entrants, "rules": rules,
                "ranked": ranked, "match_id": match_id}

    def start_next_match(self, tid, slot_id=None, can_ask=False):
        """Check under the lock, start the board's game OUTSIDE it, journal under it again.

        pipe.start_game can wait seconds (the pinned model gate, a clean-board capture with
        retries); under the scoring lock that froze /status and /poll and the page said "not
        talking to the board". `_starting` keeps a second start out."""
        with self._lock:
            if self._starting is not None:
                raise ValueError("a tournament match is being started — wait a moment")
            plan = self._plan_start(tid, slot_id, can_ask)
            self._starting = tid
        try:
            slot, players, rules = plan["slot"], plan["players"], plan["rules"]
            ranked, match_id = plan["ranked"], plan["match_id"]
            view = self.pipe.start_game(
                "match501", players[0],
                {"players": players, "legs": slot.legs_to_win, "start": 501,
                 "double_out": True, "ranked": ranked,
                 "starter_mode": rules.starter_mode, "leg_starter": rules.leg_starter},
                elog_extra={"tournament_id": tid, "match_id": match_id})
            run_id = self.ctx.st.run_id             # the board's game is THIS run
            with self._lock:
                st = self.ctx.st
                ours = st.game is not None and st.run_id == run_id
                t = self.tournament(tid)
                nxt = t.engine.next_match() if t.engine is not None else None
                if (not ours or self._live is not None or t.completed or t.live_match is not None
                        or nxt is None
                        or (nxt.slot_id, nxt.a, nxt.b) != (slot.slot_id, slot.a, slot.b)):
                    # voided, deleted or retired around while the board was starting, or the
                    # board's game is no longer the one this start made: not this cup's match
                    if ours:                       # never abandon someone else's game
                        self.pipe.abandon_game(reason="tournament_start_superseded")
                    raise ValueError("the tournament changed while the match was starting — "
                                     "check the next match")
                return self._journal_start(tid, plan, view, run_id)
        finally:
            with self._lock:
                self._starting = None

    def _journal_start(self, tid, plan, view, run_id):
        st = self.ctx.st
        pending = getattr(st, "pending_match", None)
        started = pending.get("config") if isinstance(pending, dict) else getattr(st, "config", None)
        slot, players, rules = plan["slot"], plan["players"], plan["rules"]
        ranked, match_id, entrants = plan["ranked"], plan["match_id"], plan["entrants"]
        if isinstance(started, dict):
            # the start may have played it friendly (an entrant's ID was not made after all):
            # the journal says what the board plays, never what was planned
            ranked = bool(ranked and started.get("ranked"))
        # bulloff_* leaves leg_starter None until handover journals starter_resolved
        starter = (rules.leg_starter if rules.leg_starter is not None
                   else getattr(self.ctx.st.game, "winner_idx", None))
        self._safe_append(tid, [{
            "type": "match_started",
            "match_id": match_id,
            "slot_id": slot.slot_id,
            "run_id": run_id,
            "entrants": list(entrants),
            "players": list(players),
            "ranked": ranked,
            "legs_to_win": slot.legs_to_win,
            "set": 1,
            "starter_mode": rules.starter_mode,
            "starter": starter,
        }])
        self._live = {
            "tid": tid,
            "match_id": match_id,
            "slot_id": slot.slot_id,
            "run_id": run_id,
            "players": list(players),
            "entrants": list(entrants),
            "ranked": ranked,
            "legs_to_win": slot.legs_to_win,
            "starter": starter,
            "starter_mode": rules.starter_mode,
        }
        # start_game snapshotted its view BEFORE _live existed, so that snapshot lacks the
        # `tournament` key and the UI's match strip missed the one moment it is wanted — match
        # start. Re-fetch now that the match is live.
        view = {**view, **self.pipe.game_view()}
        return view

    @_locked
    def on_starter_resolved(self, starter: int, *, reason: str, mode: str) -> None:
        """Journal who throws first after a bull-off or decider re-roll (policy A).

        match_started may have starter=None when the match opened under bulloff_*; resume
        must still rebuild the correct leg_starter. Also updates _live so a later resume_scan
        fold sees the resolved starter without re-reading every event.
        """
        if self._live is None:
            return
        if self._journal_broken:
            raise JournalBroken()
        live = self._live
        pick = int(starter)
        live["starter"] = pick
        self._safe_append(live["tid"], [{
            "type": "starter_resolved",
            "match_id": live["match_id"],
            "starter": pick,
            "reason": str(reason),
            "mode": str(mode),
            "set": 1,
        }])

    @_locked
    def on_throw(self, label: dict, confirmed: dict | None, events: list) -> None:
        if self._live is None:
            return
        if self._journal_broken:
            raise JournalBroken()
        g = self.ctx.st.game
        # Bull-off darts are starter-phase only — not match scoring. BullOff has no .legs/.games;
        # journaling would AttributeError in _after_snapshot and poison the match record.
        if getattr(g, "name", None) == "bulloff":
            return
        live = self._live
        thrower = self._thrower_name(events)
        name_to_eid = self._name_to_entrant()
        entrant = name_to_eid.get(thrower)
        batch = [{
            "type": "throw_committed",
            "match_id": live["match_id"],
            "set": 1,
            "leg": self._leg_index(events),
            "entrant": entrant,
            "score": label.get("score"),
            "sector": label.get("sector"),
            "ring": label.get("ring"),
            "x": (confirmed["x"] if confirmed else None),
            "y": (confirmed["y"] if confirmed else None),
            "after": self._after_snapshot(g),
        }]
        for e in events:
            t = self._ev_type(e)
            p = self._ev_payload(e)
            if t == "leg_complete":
                winner_name = p["winner"]
                batch.append({
                    "type": "leg_won",
                    "match_id": live["match_id"],
                    "set": 1,
                    "leg": p.get("leg"),
                    "winner_entrant": name_to_eid.get(winner_name),
                    "winner_name": winner_name,
                    "legs": list(p.get("legs") or g.legs),
                })
            elif t == "game_over" and "winner" in p and getattr(g, "legged", False):
                winner_name = p["winner"]
                loser_name = p.get("loser")
                wi = g.players.index(winner_name) if winner_name in g.players else 0
                li = g.players.index(loser_name) if loser_name in g.players else (1 - wi)
                winner_legs, loser_legs = g.legs[wi], g.legs[li]
                batch.append({
                    "type": "match_won",
                    "match_id": live["match_id"],
                    "set": 1,
                    "winner_entrant": name_to_eid.get(winner_name),
                    "loser_entrant": name_to_eid.get(loser_name) if loser_name else None,
                    "winner_name": winner_name,
                    "legs": [winner_legs, loser_legs],
                })
        self._safe_append(live["tid"], batch)
        if any(b.get("type") == "match_won" for b in batch):
            # fold already applied match_won via the journal append above — don't record_result again
            t = self.tournament(live["tid"])
            wo = self._walkovers(live["tid"], t)       # the winner may now meet a retired entrant
            if wo:
                self._safe_append(live["tid"], wo)
            if t.engine is not None and t.engine.is_complete():
                self._safe_append(live["tid"], [{
                    "type": "completed",
                    "standings": t.engine.standings(),
                }])
            self._live = None

    @_locked
    def on_visit_end(self) -> None:
        if self._live is None:
            return
        if self._journal_broken:
            raise JournalBroken()
        self._safe_append(self._live["tid"], [{
            "type": "visit_ended",
            "match_id": self._live["match_id"],
            "set": 1,
        }])

    @_locked
    def on_visit_pull(self) -> None:
        if self._live is None:
            return
        if self._journal_broken:
            raise JournalBroken()
        self._safe_append(self._live["tid"], [{
            "type": "visit_pull",
            "match_id": self._live["match_id"],
            "set": 1,
        }])

    @_locked
    def guard_rewind(self) -> None:
        if self._live is None:
            return
        t = self.tournament(self._live["tid"])
        lm = t.live_match
        if lm and lm.get("events"):
            last = lm["events"][-1]
            if last.get("type") in ("leg_won", "match_won"):
                raise ValueError(
                    "tournament: cannot correct across a completed leg — void the match instead")

    @_locked
    def check_rewind(self, n_voided: int) -> None:
        """PURE pre-check for a takeout-undo (/visit/resume) — call BEFORE the route mutates
        anything. Mirrors replay.apply_rewinds' backward walk: the erase may only cross
        throw_committed / visit_ended / visit_pull. Anything else (leg_won, match_won, a
        correction of a flushed throw) makes the rewind unrepresentable — refuse, the void
        escape hatch is the recovery. Field bug."""
        if self._live is None:
            return
        t = self.tournament(self._live["tid"])
        evs = (t.live_match or {}).get("events") or []
        n = int(n_voided)
        i = len(evs) - 1
        while i >= 0:
            tt = evs[i].get("type")
            if tt in ("visit_ended", "visit_pull"):
                i -= 1
                continue
            if tt == "throw_committed" and n > 0:
                n -= 1
                i -= 1
                if n == 0:
                    return
                continue
            if n > 0:
                raise ValueError(
                    "tournament: cannot rewind across %s — void the match instead" % tt)
            return
        if n > 0:
            raise ValueError(
                "tournament: rewind reaches before the match start — void the match instead")

    @_locked
    def on_visit_rewound(self, n_voided: int) -> None:
        """Journal the takeout-undo AFTER the route restored live state. The fact replay
        needs to erase the takeout's flush-commits + turn machinery (replay.apply_rewinds).
        Without it the journal records voided throws twice and resume diverges."""
        if self._live is None:
            return
        if self._journal_broken:
            raise JournalBroken()
        self._safe_append(self._live["tid"], [{
            "type": "visit_rewound",
            "match_id": self._live["match_id"],
            "set": 1,
            "n_voided": int(n_voided),
        }])

    def on_hold_dart(self, label: dict, confirmed: dict | None,
                     idx: int | None = None) -> None:
        """Held darts are journaled at commit (on_throw); nothing to record yet."""

    def on_remove(self, idx: int) -> None:
        """A phantom before commit never reached the journal; nothing to void."""

    @_locked
    def on_correct(self, label: dict, confirmed: dict | None,
                   idx: int | None = None) -> None:
        if self._live is None:
            return
        if self._journal_broken:
            raise JournalBroken()
        g = self.ctx.st.game
        if getattr(g, "name", None) == "bulloff":
            return  # same MultiPlayer-shape assumption as on_throw
        self._safe_append(self._live["tid"], [{
            "type": "throw_corrected",
            "match_id": self._live["match_id"],
            "set": 1,
            "score": label.get("score"),
            "sector": label.get("sector"),
            "ring": label.get("ring"),
            "x": (confirmed["x"] if confirmed else None),
            "y": (confirmed["y"] if confirmed else None),
            "after": self._after_snapshot(g) if g is not None else None,
        }])

    @_locked
    def on_undo(self) -> None:
        if self._live is None:
            return
        if self._journal_broken:
            raise JournalBroken()
        self._safe_append(self._live["tid"], [{
            "type": "throw_voided",
            "match_id": self._live["match_id"],
            "set": 1,
        }])

    @_locked
    def void_match(self, tid, match_id):
        if self._journal_broken:
            raise JournalBroken()
        t = self.tournament(tid)
        slot_id = match_id.split("/", 1)[1] if "/" in match_id else match_id
        if t.engine is not None and slot_id in t.engine.results:
            t.engine.void_result(slot_id)
        self._safe_append(tid, [{"type": "match_voided", "match_id": match_id}])
        if self._live is not None and self._live.get("match_id") == match_id:
            self.pipe.abandon_game(reason="tournament_void")
            self._live = None
        elif t.live_match is not None and t.live_match.get("match_id") == match_id:
            self._close_paused_row(t.live_match)
        self._sweep_walkovers(tid)           # a retire that waited on the voided match

    @_locked
    def cancel(self, tid: str) -> dict:
        """Delete: end an open tournament (voids a live match on it first).

        Append-only: journals a `cancelled` fact. The tournament stays on disk for audit
        but lists as completed so it is no longer "open". Idempotent reject if already done.
        """
        if self._journal_broken:
            raise JournalBroken()
        t = self.tournament(tid)
        if t.completed:
            raise ValueError("tournament already finished")
        batch: list[dict] = []
        if t.live_match is not None:
            batch.append({"type": "match_voided", "match_id": t.live_match["match_id"]})
        if self._live is not None and self._live.get("tid") == tid:
            self.pipe.abandon_game(reason="tournament_cancel")
            self._live = None
        elif t.live_match is not None:
            self._close_paused_row(t.live_match)
        batch.append({"type": "cancelled"})
        self._safe_append(tid, batch)
        return {"ok": True, "cancelled": True}

    def _close_paused_row(self, live_match: dict) -> None:
        """A match paused off the board (New game, a restart) that is now voided or deleted:
        nothing on the board will close its stats row, so close it here, or it stays active
        for ever."""
        stats, rid = getattr(self.ctx, "stats", None), live_match.get("run_id")
        if stats is None or not rid:
            return
        import time as _time
        safe = getattr(self.ctx, "stats_safe", None)
        if safe is not None:
            safe(lambda: stats.abandon_runs([rid], _time.time()))
        else:
            stats.abandon_runs([rid], _time.time())

    @_locked
    def retire(self, tid, entrant_id):
        if self._journal_broken:
            raise JournalBroken()
        if self._live is not None and self._live.get("tid") == tid:
            if entrant_id in (self._live.get("entrants") or []):
                raise ValueError("cannot retire an entrant in the live match — void it first")
        t = self.tournament(tid)
        if t.completed:
            raise ValueError("tournament already finished")
        if t.engine is None:
            raise ValueError("draw first")
        if entrant_id not in t.entrants:
            raise ValueError("unknown entrant %s" % entrant_id)
        if t.entrants[entrant_id].get("retired"):
            raise AlreadyRetired("already retired")
        if t.live_match is not None and entrant_id in (t.live_match.get("entrants") or []):
            # a match paused by New game or a restart: in flight in the journal, not on the board
            raise ValueError("cannot retire an entrant in the live match — void it first")
        batch = [{"type": "entrant_retired", "entrant_id": entrant_id}]
        batch += self._walkovers(tid, t, extra_retired=entrant_id)
        if t.engine.is_complete():
            batch.append({"type": "completed", "standings": t.engine.standings()})
        self._safe_append(tid, batch)
        return {"walkovers": sum(1 for e in batch if e.get("type") == "match_won")}

    def _walkovers(self, tid: str, t: Tournament, extra_retired: str | None = None) -> list[dict]:
        """Every match a retired entrant is seated in becomes a walkover — now, and whenever the
        bracket seats them later (only the slots seated at the
        retire were walked over, so a retired winner was offered their next match and a double
        elim where all but one retired never finished).

        Records into `t.engine` and returns the journal facts (match_started + match_won pairs,
        `walkover: True`). Two retired entrants in one slot: the first-listed retiree's opponent
        goes through, and is walked over at their next seat. The fold never retires — these
        facts are the record."""
        engine = t.engine
        if engine is None or t.live_match is not None:
            # Never while a match is in flight (on the board or paused): a walkover is journaled
            # as a match_started + match_won pair, and the fold would take it for the in-flight
            # match. The sweep after that match's result (or its void) pays them.
            return []
        retired = [eid for eid, e in t.entrants.items() if e.get("retired") or eid == extra_retired]
        if not retired:
            return []
        batch: list[dict] = []
        while True:
            wave: list[Result] = []
            eid = retired[0]
            for eid in retired:
                wave = engine.retire(eid)
                if wave:
                    break
            if not wave:
                return batch
            for r in wave:
                pair = self._slot_pair(engine, r, eid)   # before record_result moves seats on
                legs_to_win = (engine._slot_legs(r.slot_id)
                               if isinstance(engine, (SingleElim, DoubleElim)) else t.cfg["legs_to_win"])
                engine.record_result(r)
                mid = "%s/%s" % (tid, r.slot_id)
                batch.append({"type": "match_started", "match_id": mid, "slot_id": r.slot_id,
                              "run_id": None, "entrants": pair, "ranked": False,
                              "legs_to_win": legs_to_win, "set": 1, "walkover": True})
                batch.append({"type": "match_won", "match_id": mid, "set": 1,
                              "winner_entrant": r.winner,
                              "loser_entrant": eid if eid != r.winner else None,
                              "legs": list(r.legs), "walkover": True})

    @staticmethod
    def _slot_pair(engine, r: Result, retiree: str) -> list:
        if hasattr(engine, "seats") and r.slot_id in engine.seats:
            return list(engine.seats[r.slot_id])
        if hasattr(engine, "_parse") and hasattr(engine, "_pair"):
            rr, m = engine._parse(r.slot_id)
            return list(engine._pair(rr, m))
        if hasattr(engine, "schedule") and r.slot_id.startswith("rr-m"):
            return list(engine.schedule[int(r.slot_id.split("m")[1])])
        return [r.winner, retiree]

    @_locked
    def _sweep_walkovers(self, tid: str) -> bool:
        """Journal the walkovers a moved-on bracket owes its retired entrants (and the finish
        they may bring). Also heals a cup that got stuck on one before 0.11.37."""
        t = self.tournament(tid)
        if t.completed:
            return False
        batch = self._walkovers(tid, t)
        if not batch:
            return False
        if t.engine.is_complete():
            batch.append({"type": "completed", "standings": t.engine.standings()})
        self._safe_append(tid, batch)
        return True

    def _player_names(self, t: Tournament, live: dict) -> list[str]:
        if live.get("players"):
            return list(live["players"])
        return [t.entrants[eid]["name"] for eid in live["entrants"]]

    @_locked
    def resume_scan(self) -> list[dict]:
        """Fold every journal; no camera touch. Rows for list/resume UI."""
        rows = []
        for p in sorted(self.dir.glob("*.jsonl")):
            tid = p.stem
            try:
                t = self.tournament(tid)
                rows.append({
                    "tournament_id": tid,
                    "name": t.name,
                    "completed": t.completed,
                    "in_flight": t.live_match is not None,
                })
            except (JournalCorrupt, ValueError):     # unreadable, or facts that fit no match
                rows.append({
                    "tournament_id": tid,
                    "name": "(corrupt journal)",
                    "completed": True,
                    "in_flight": False,
                })
        return rows

    @_locked
    def journaled_run_ids(self) -> set[str]:
        """Every run id a tournament match was ever played under (and the resume fallback id).

        A tournament match is a match501 row in stats.db like any free game; this set is what
        keeps the home's free-play Resume off it (resumed as a free game,
        its result never reached the bracket). A journal that will not load is skipped."""
        out: set[str] = set()
        for p in sorted(self.dir.glob("*.jsonl")):
            tid = p.stem
            out.add("%s-resume" % tid)
            try:
                evs = self._events(tid)
            except (JournalCorrupt, OSError):
                continue
            for e in evs:
                if e.get("type") == "match_started" and e.get("run_id"):
                    out.add(str(e["run_id"]))
        return out

    @_locked
    def in_flight(self) -> dict | None:
        """The newest tournament with a match in flight in its journal but not on the board —
        what the home offers to resume after a restart (or a New game that paused it)."""
        if self._live is not None:
            return None
        best = None
        for p in sorted(self.dir.glob("*.jsonl"), key=lambda q: q.stat().st_mtime):
            try:
                t = self.tournament(p.stem)
            except (JournalCorrupt, OSError, ValueError, KeyError):
                continue
            if t.live_match is None or t.completed:
                continue
            best = {"tournament_id": t.tid, "name": t.name,
                    "players": self._player_names(t, t.live_match)}
        return best

    @_locked
    def resume_match(self, tid: str) -> dict:
        """Rebuild an in-flight match after process restart via journal replay."""
        if self._live is not None or self.ctx.st.game is not None:
            raise ValueError("game already live")
        if self._starting is not None:
            raise ValueError("a tournament match is being started — wait a moment")
        t = self.tournament(tid)
        live = t.live_match
        if live is None:
            raise ValueError("no in-flight match")
        players = self._player_names(t, live)
        starter = live.get("starter")
        if starter is None:
            starter = 0
        starter_mode = live.get("starter_mode") or t.cfg.get("starter_mode", "off")
        cfg = {**t.cfg, "legs_to_win": live["legs_to_win"], "leg_starter": int(starter)}
        try:
            game = replay_match(cfg, players, live["events"])
        except ReplayDivergence as e:
            raise ValueError(
                "replay diverged at seq %s: journal says %s, game code says %s — the match "
                "record cannot be trusted; VOID this match (⋯ menu) and start it fresh, the "
                "rest of the bracket is unaffected" % (e.seq, e.expected, e.got)) from e
        run_id = live.get("run_id") or ("%s-resume" % tid)
        self.pipe.resume_board(
            game, run_id, mode="match501",
            player=players[0],
            config={"players": players, "legs": live["legs_to_win"],
                    "start": int(t.cfg.get("start", 501)),
                    "double_out": t.cfg.get("double_out", True),
                    "ranked": bool(live.get("ranked")),
                    "leg_starter": int(starter),
                    "starter_mode": starter_mode})
        self._live = {
            "tid": tid,
            "match_id": live["match_id"],
            "slot_id": live["slot_id"],
            "run_id": run_id,
            "players": list(players),
            "entrants": list(live["entrants"]),
            "ranked": bool(live.get("ranked")),
            "legs_to_win": live["legs_to_win"],
            "starter": int(starter),
            "starter_mode": starter_mode,
        }
        return {"resumed": True, "needs_anchor": True, **self.pipe.game_view()}


class FreePlayStats:
    """stats.db as the free-play Resume sees it: without the tournaments' runs.

    game_resume.find_resumable is vendored byte-for-byte to central, so the filter lives here
    and wraps the store instead of changing it."""

    def __init__(self, stats, skip: set[str]):
        self._stats, self._skip = stats, set(skip)

    def active_games(self) -> list[dict]:
        from trainer.game_resume import base_run_id
        return [g for g in self._stats.active_games()
                if str(g.get("run_id") or "") not in self._skip
                and base_run_id(str(g.get("run_id") or "")) not in self._skip]

    def __getattr__(self, name):
        return getattr(self._stats, name)


def free_play_stats(ctx):
    """ctx.stats minus every tournament run (see FreePlayStats); the store itself when no runner."""
    stats, tr = ctx.stats, getattr(ctx, "tournaments", None)
    if stats is None or tr is None:
        return stats
    return FreePlayStats(stats, tr.journaled_run_ids())
