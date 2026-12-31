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
from trainer.online_match_port import live_match_port
from trainer.tournament.formats import (OFFLINE_FORMATS, AnyPool, DoubleElim, DoublesPool, Engine, GroupsFinals, OpenPool,
                                       Pool, Result, SingleElim, Slot, make_format)
from trainer.tournament.awards import Match, find_awards
from trainer.tournament.journal import Journal, JournalBroken, JournalCorrupt
from trainer.tournament.plan import plan
from trainer.tournament.replay import ReplayDivergence, replay_match


PINNED = {"start": 501, "double_out": True}      # what a journal without its own rules was played by
STARTS = (501, 301, 170)
OUTS = ("double", "straight")
MAX_POOL = 16                     # every open pair is in one answer: more would not fit a small reply
GROUPS_FULL = "Groups and finals takes up to %d players" % GroupsFinals.MAX
TARGET_GAMES = (2, 3, 4)          # games per player an open pool aims for: an estimate, never a limit

# Bracket formats whose draw is seated by a layout (formats._seat_draw). A `draw` event names the
# layout it was made under; one without it was drawn before 0.11.37 and folds as "append".
SEEDED_FORMATS = ("single_elim", "double_elim")
SEEDING = "standard"


# The pools: no draw, people come and go, and the first match can be played once enough are here.
POOLS: dict[str, type[Pool]] = {f.name: f for f in (OpenPool, DoublesPool)}


def _pool_full(fmt) -> str:
    return "%s up to %d players" % ("open doubles take" if fmt == DoublesPool.name else "an open pool takes", MAX_POOL)


def _add_first(fmt) -> str:
    """Why nothing can be played yet."""
    if fmt == DoublesPool.name:
        return "doubles take four players — add more first"
    return "add a second player first" if fmt == OpenPool.name else "draw first"


def _pairs_of(players: list) -> list[list]:
    """The two pairs of a doubles match, whose players are kept in the order they throw."""
    return [[players[0], players[2]], [players[1], players[3]]]


def _seat_rules(start, out) -> dict:
    """A tournament's or one player's own start and out, checked. None = not given."""
    if start is not None and (type(start) is not int or start not in STARTS):
        raise ValueError("start must be one of %s" % "/".join(map(str, STARTS)))
    if out is not None and out not in OUTS:
        raise ValueError("out must be double or straight")
    return {k: v for k, v in (("start", start), ("out", out)) if v is not None}


def _make_engine(fmt, order, cfg, seeding=None, entrants=None):
    params: dict[str, Any] = {"seeding": seeding or "append"} if fmt in SEEDED_FORMATS else {}
    if fmt == GroupsFinals.name:
        params["semis"] = cfg.get("semis", True)
        if cfg.get("average_by_start") and entrants:
            usual = cfg.get("start", PINNED["start"])
            params["starts"] = {eid: entrants[eid].get("start", usual) for eid in order}
    if fmt == OpenPool.name:
        params["handicap"] = cfg.get("handicap", False)
        params["by_start"] = cfg.get("average_by_start", False)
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
    start: int | list[int]            # a list: each player's own, in seat order
    double_out: bool | list[bool]
    starter: int | None
    starter_mode: str | None
    events: list[dict]


MATCH_FACTS = ("throw_committed", "throw_corrected", "throw_voided", "visit_ended", "visit_pull",
               "visit_rewound", "leg_won", "starter_resolved")


def _opened(e: dict, cfg: dict) -> LiveMatch:
    """The match a `match_started` opens."""
    return {"match_id": e["match_id"], "slot_id": e["slot_id"],
            "run_id": e.get("run_id"), "entrants": list(e["entrants"]),
            "players": list(e["players"]) if e.get("players") else None,
            "ranked": e.get("ranked", False),
            "legs_to_win": e["legs_to_win"],
            # a journal from before the match said so: the tournament's rules
            "start": e.get("start", cfg.get("start", PINNED["start"])),
            "double_out": e.get("double_out", cfg.get("double_out", PINNED["double_out"])),
            "starter": e.get("starter"),
            "starter_mode": e.get("starter_mode"),
            "events": []}


@dataclass
class Tournament:
    tid: str
    name: str
    cfg: dict                 # {start, out, double_out, handicap, legs_to_win, final_legs_to_win,
    #                             starter_mode, target_games, ranked}
    format_name: str
    entrants: dict            # entrant_id -> {"name", "npub", "retired"?, own "start"? and "out"?}
    order: list | None        # draw order (entrant_ids) or None pre-draw; open pool: as they joined
    engine: "Engine | None"   # Format instance, None pre-draw
    live_match: LiveMatch | None   # unterminated match_started + trailing throw/leg events
    completed: bool
    cancelled: bool = False   # player deleted/aborted — not a natural finish
    last_won: LiveMatch | None = None      # the newest match that was played to its end


class TournamentRunner:
    def __init__(self, ctx, pipe):
        self.ctx, self.pipe = ctx, pipe
        self.dir = Path(ctx.out_dir) / "tournaments"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._journals: dict[str, Journal] = {}
        self._live: dict | None = None # set by start_next_match / resume
        self._won: dict | None = None  # the match just won, while the board still holds its game
        self._awards: dict[str, tuple[int, list[dict]]] = {}     # tid -> (facts read, awards)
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
    def create(self, name, format_name, legs_to_win, draw=False, **rules):
        """`draw`: the players are given in the order of the draw, so the tournament starts with
        them. The other rules: see _plan_new. All or nothing."""
        cfg, added = self._plan_new(format_name, legs_to_win, **rules)
        evs: list[dict] = [{"type": "created", "name": str(name), "format": format_name,
                            "ranked": cfg.pop("ranked"), "cfg": cfg}] + added
        if draw and format_name not in POOLS:       # a pool has none to make
            evs += self._draw_events(format_name, [e["entrant_id"] for e in added], cfg)[0]
        tid = uuid.uuid4().hex
        evs[0]["tournament_id"] = tid
        j = Journal(self.dir / ("%s.jsonl" % tid))
        j.append_all(evs)
        self._journals[tid] = j
        return {"tournament_id": tid}

    def _plan_new(self, format_name, legs_to_win, final_legs_to_win=None, ranked=True,
                  starter_mode=None, start=501, out="double", handicap=False, target_games=None,
                  semis=None, entrants=None) -> tuple[dict, list[dict]]:
        """The rules of a new tournament and its players' entrant_added facts, or a refusal.
        `entrants`: [{"name", "start"?, "out"?}] entered in the same step."""
        if format_name not in OFFLINE_FORMATS:
            raise ValueError("format %s is not offered offline" % format_name)
        if int(legs_to_win) < 1:
            raise ValueError("legs_to_win must be at least 1")
        _seat_rules(start, out)
        if target_games is not None and target_games not in TARGET_GAMES:
            raise ValueError("target_games must be 2, 3, 4 or nothing")
        if starter_mode is None:
            # one leg decides the match, and whoever stands first in the pair would always throw first
            starter_mode = ("bulloff_nearest" if int(legs_to_win) == 1
                            and (format_name in POOLS or format_name == GroupsFinals.name) else "off")
        if format_name == DoublesPool.name:
            if handicap:
                raise ValueError("open doubles have no handicap: two players share one score")
            ranked = False                              # a rating is one player's
        cfg = {**PINNED, "start": start, "out": out, "double_out": out == "double",
               "handicap": bool(handicap), "legs_to_win": int(legs_to_win),
               "final_legs_to_win": int(final_legs_to_win) if final_legs_to_win else None,
               "starter_mode": str(starter_mode), "target_games": target_games, "ranked": bool(ranked)}
        if handicap and format_name in (GroupsFinals.name, OpenPool.name):
            # in the journal: a tournament made before this rule keeps the order it has
            cfg["average_by_start"] = True
        if format_name == GroupsFinals.name:
            cfg["semis"] = semis is not False
        fewest = GroupsFinals.MIN if format_name == GroupsFinals.name else self._fewest(format_name)
        _make_engine(format_name, ["_%d" % i for i in range(fewest)], cfg)      # validates the legs
        added: list[dict] = []
        for e in entrants or []:
            added.append(self._entrant_event(cfg, [x["name"] for x in added], e["name"],
                                             e.get("start"), e.get("out")))
        if format_name in POOLS and len(added) > MAX_POOL:
            raise ValueError(_pool_full(format_name))
        if format_name == GroupsFinals.name and len(added) > GroupsFinals.MAX:
            raise ValueError(GROUPS_FULL)
        return cfg, added

    @staticmethod
    def _fewest(format_name) -> int:
        """How many it takes before anything can be played."""
        return POOLS[format_name].FEWEST if format_name in POOLS else 2

    @_locked
    def preview(self, format_name, legs_to_win, **rules) -> dict:
        """Who would play whom, with the players in the order given. Writes nothing. A player is
        their place in that order, as text: "0", "1", ..."""
        cfg, added = self._plan_new(format_name, legs_to_win, **rules)
        order = [str(i) for i in range(len(added))]
        if len(order) < self._fewest(format_name) and format_name != GroupsFinals.name:
            raise ValueError("need at least %d entrants" % self._fewest(format_name))
        return {"plan": plan(_make_engine(format_name, order, cfg, SEEDING), cfg["target_games"])}

    def _entrant_event(self, cfg, taken, name, start=None, out=None) -> dict:
        """The entrant_added fact, or a refusal. Refused at the command, never in _fold: a journal
        written before a check still loads."""
        key = normalize_player(str(name))
        if any(normalize_player(str(n or "")) == key for n in taken):
            raise DuplicateEntrant("already entered")
        own = _seat_rules(start, out)
        if own and not cfg.get("handicap"):
            raise ValueError("own rules per player need the tournament's handicap switch")
        # unique inside one tournament, and short: a pool's answer names it in every open pair
        return {"type": "entrant_added", "entrant_id": uuid.uuid4().hex[:10], "name": str(name).strip(),
                "npub": self.ctx.player_npub(name),      # a key file's, or a live guest's
                **own}

    @_locked
    def add_entrant(self, tid, name, start=None, out=None):
        t = self.tournament(tid)
        if t.completed:
            raise ValueError("tournament already finished")
        if isinstance(t.engine, AnyPool):
            if t.engine.phase != "pool":
                raise ValueError("the playoffs have started — nobody can join any more")
            if sum(not e.get("retired") for e in t.entrants.values()) >= MAX_POOL:
                raise ValueError(_pool_full(t.format_name))
        elif t.order is not None:
            raise ValueError("draw already made — entrants are closed")
        elif t.format_name == GroupsFinals.name and len(t.entrants) >= GroupsFinals.MAX:
            raise ValueError(GROUPS_FULL)
        ev = self._entrant_event(t.cfg, [e.get("name") for e in t.entrants.values()
                                         if not e.get("retired")], name, start, out)
        # whoever left a pool comes back as the player they were: their results count and nobody
        # is met twice
        key = normalize_player(str(name))
        back = next((eid for eid, e in t.entrants.items()
                     if normalize_player(str(e.get("name") or "")) == key), None)
        if back is not None:
            ev = {**ev, "type": "entrant_returned", "entrant_id": back}
        self._journal(tid).append(ev)
        return {"entrant_id": ev["entrant_id"]}

    @_locked
    def draw(self, tid, order=None):
        t = self.tournament(tid)
        if t.completed:
            raise ValueError("tournament already finished")
        if t.format_name in POOLS:
            raise ValueError("an open pool needs no draw")
        if t.order is not None:
            raise ValueError("draw already made")
        ids = list(t.entrants.keys())
        if order is None:
            order = list(ids)
            random.shuffle(order)
        if sorted(order) != sorted(ids):
            raise ValueError("order must be a permutation of the entrants")
        evs, byes = self._draw_events(t.format_name, order, t.cfg)
        self._journal(tid).append_all(evs)
        return {"order": order, "byes": byes}

    @staticmethod
    def _draw_events(format_name, order, cfg) -> tuple[list[dict], list[tuple]]:
        """The draw's facts and its byes, or a refusal."""
        if len(order) < 2 and format_name != GroupsFinals.name:      # which says how many it takes
            raise ValueError("need at least 2 entrants")
        engine = _make_engine(format_name, order, cfg, SEEDING)
        first: dict[str, Any] = {"type": "draw", "order": list(order)}
        if format_name in SEEDED_FORMATS:
            first["seeding"] = SEEDING
        return ([first] + [{"type": "bye_awarded", "slot_id": slot_id, "entrant_id": ent}
                           for slot_id, ent in engine.byes()], engine.byes())

    def _with_playoffs(self, tid, size, legs_to_win, final_legs_to_win, bronze, seeds) -> tuple[Tournament, AnyPool]:
        """The tournament with its playoffs on; journals nothing."""
        t = self.tournament(tid)
        if t.completed:
            raise ValueError("tournament already finished")
        if not isinstance(t.engine, AnyPool):
            raise ValueError("only an open pool with players has playoffs")
        if t.live_match is not None or (self._live is not None and self._live.get("tid") == tid):
            raise ValueError("a match is in flight — finish, resume or void it first")
        if seeds is not None and (len(seeds) != (size or 1) or not set(seeds) <= set(t.engine.seeds())):
            raise ValueError("the playoffs need %d players who are still here" % (size or 1))
        t.engine.start_playoffs(size, legs_to_win, final_legs_to_win, bronze, seeds)
        return t, t.engine

    @_locked
    def start_playoffs(self, tid, size, legs_to_win, final_legs_to_win=None, bronze=False, seeds=None):
        """Close an open pool: a bracket of its best 2 to 8, or 0 = the leader wins now. `seeds`
        names them, best first, when the table leaves players level."""
        if self._journal_broken:
            raise JournalBroken()
        _t, eng = self._with_playoffs(tid, size, legs_to_win, final_legs_to_win, bronze, seeds)
        batch: list[dict] = [{
            "type": "playoffs_started", "size": size, "legs_to_win": int(legs_to_win),
            "final_legs_to_win": int(final_legs_to_win) if final_legs_to_win else None,
            "bronze": bool(bronze), "seeds": list(eng.playoff_seeds)}]
        if eng.is_complete():
            batch.append({"type": "completed", "standings": eng.standings()})
        self._safe_append(tid, batch)
        return {"ok": True, "seeds": list(eng.playoff_seeds)}

    @_locked
    def preview_playoffs(self, tid, size, legs_to_win, final_legs_to_win=None, bronze=False, seeds=None) -> dict:
        """What start_playoffs would lead to: who plays whom, and how many matches. Writes nothing."""
        _t, eng = self._with_playoffs(tid, size, legs_to_win, final_legs_to_win, bronze, seeds)
        p = plan(eng)
        return {"plan": p, "left": p["matches"] if p else 0}

    def _with_finals(self, tid, semis, legs_to_win, final_legs_to_win) -> tuple[Tournament, list[dict]]:
        """The tournament with its finals set, and the walkovers that brings; journals nothing."""
        t = self.tournament(tid)
        if t.completed:
            raise ValueError("tournament already finished")
        if not isinstance(t.engine, GroupsFinals):
            raise ValueError("only Groups and finals has finals to set up")
        if t.live_match is not None or (self._live is not None and self._live.get("tid") == tid):
            raise ValueError("a match is in flight — finish, resume or void it first")
        t.engine.start_finals(semis, legs_to_win, final_legs_to_win)
        return t, self._walkovers(tid, t)

    @_locked
    def start_finals(self, tid, semis, legs_to_win, final_legs_to_win=None):
        """How the matches after the groups are played, said once the groups are done. It can be
        said again until one of them was played."""
        if self._journal_broken:
            raise JournalBroken()
        t, walkovers = self._with_finals(tid, semis, legs_to_win, final_legs_to_win)
        batch: list[dict] = [{
            "type": "finals_started", "semis": bool(semis), "legs_to_win": int(legs_to_win),
            "final_legs_to_win": int(final_legs_to_win) if final_legs_to_win else None}] + walkovers
        if t.engine is not None and t.engine.is_complete():
            batch.append({"type": "completed", "standings": t.engine.standings()})
        self._safe_append(tid, batch)
        return {"ok": True}

    @_locked
    def preview_finals(self, tid, semis, legs_to_win, final_legs_to_win=None) -> dict:
        """What start_finals would lead to: who plays whom, the walkovers of whoever left, and how
        many matches are left to play. Writes nothing."""
        t, _walkovers = self._with_finals(tid, semis, legs_to_win, final_legs_to_win)
        eng = t.engine
        assert isinstance(eng, GroupsFinals)
        out = {"plan": plan(eng), "results": {sid: r for sid, r in eng.state()["results"].items()
                                              if sid not in eng._match}}
        left = 0
        while (s := eng.next_match()) is not None:      # whoever wins, the number is the same
            eng.record_result(Result(s.slot_id, str(s.a), (s.legs_to_win, 0)))
            self._walkovers(tid, t)
            left += 1
        return {**out, "left": left}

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
        last_won: LiveMatch | None = None
        cancelled = False
        for e in events:
            t = e["type"]
            if t == "created":
                name, fmt, ranked, cfg = e["name"], e["format"], e["ranked"], dict(e["cfg"])
                cfg["ranked"] = ranked
            elif t == "entrant_added":
                entrants[e["entrant_id"]] = {"name": e["name"], "npub": e.get("npub"),
                                             **{k: e[k] for k in ("start", "out") if k in e}}
                if isinstance(engine, AnyPool):
                    engine.add_entrant(e["entrant_id"])
                elif fmt in POOLS and len(entrants) == POOLS[fmt].FEWEST:
                    engine = _make_engine(fmt, list(entrants), cfg)    # no draw: enough can play
                if isinstance(engine, AnyPool):
                    order = list(engine.entrants)
            elif t == "draw":
                order = list(e["order"])
                engine = _make_engine(fmt, order, cfg, e.get("seeding"), entrants)
            elif t == "bye_awarded":
                # construction-time byes already applied when make_format runs after draw
                pass
            elif t == "match_started":
                cur_match = _opened(e, cfg)
                if not e.get("walkover"):
                    last_won = None
            elif cur_match is not None and t in MATCH_FACTS:
                # visit_rewound MUST be collected too — replay.apply_rewinds consumes it; a
                # dropped fact re-creates the divergence it exists to prevent.
                # starter_resolved: decider re-roll / bulloff handover — the replay applies it where it
                # happened. `starter` stays who opened the match: with the decider's in its place the
                # first leg would be replayed from the wrong seat.
                cur_match["events"].append(e)
                if t == "starter_resolved" and cur_match["starter"] is None and e.get("starter") is not None:
                    cur_match["starter"] = int(e["starter"])        # the bull-off said who opens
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
                        if isinstance(engine, AnyPool) and e.get("totals"):
                            who, start = cur_match["entrants"], cur_match["start"]
                            engine.add_totals(cur_match["slot_id"], e["totals"],
                                              dict(zip(who, start if isinstance(start, list) else [start] * len(who))))
                        elif isinstance(engine, GroupsFinals) and e.get("totals"):
                            engine.add_totals(cur_match["slot_id"], e["totals"])
                if not e.get("walkover"):
                    last_won = cur_match
                cur_match = None
            elif t == "match_reopened":
                # the winning dart was taken back: the match goes on where it was
                if last_won is not None and engine is not None and last_won["slot_id"] in engine.results:
                    engine.void_result(last_won["slot_id"])
                    cur_match, last_won = last_won, None
            elif t == "entrant_removed":
                if engine is None:
                    entrants.pop(e["entrant_id"], None)
            elif t == "entrant_retired":
                # NEVER engine.retire here — walkovers are journaled as match_won facts
                eid = e["entrant_id"]
                if eid in entrants:
                    entrants[eid]["retired"] = True
                if isinstance(engine, AnyPool):
                    engine.retire_entrant(eid)       # out of the suggestions; records nothing
            elif t == "entrant_returned":
                # rules that were not said again stay as they were
                entrants[e["entrant_id"]].pop("retired", None)
                entrants[e["entrant_id"]].update({k: e[k] for k in ("npub", "start", "out") if k in e})
                if isinstance(engine, AnyPool):
                    engine.return_entrant(e["entrant_id"])
            elif t == "entrant_away":
                if isinstance(engine, AnyPool):
                    engine.set_away(e["entrant_id"], bool(e["away"]))
            elif t == "playoffs_started":
                if isinstance(engine, AnyPool):
                    engine.start_playoffs(e["size"], e["legs_to_win"], e.get("final_legs_to_win"),
                                          bool(e.get("bronze")), seeds=e["seeds"])
            elif t == "finals_started":
                if isinstance(engine, GroupsFinals):
                    engine.start_finals(e["semis"], e["legs_to_win"], e.get("final_legs_to_win"))
            elif t == "match_voided":
                if cur_match is not None and cur_match["match_id"] == e["match_id"]:
                    cur_match = None          # void of the in-flight attempt: drop its events
                elif engine is not None and (slot := e["match_id"].split("/", 1)[-1]) in engine.results:
                    # void of a COMPLETED match: undo its recorded result. A void that hits nothing
                    # (the same match voided twice) changes nothing: raising here would close the
                    # whole tournament for good.
                    engine.void_result(slot)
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
                          cancelled=cancelled, last_won=last_won)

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
    def _slot_rules(t: Tournament, slot: Slot) -> tuple:
        """(start, double_out) of this match: one value when both players have the same, a list in
        seat order when they differ."""
        seats = [t.entrants.get(eid) or {} for eid in (slot.a, slot.b)]
        outs = "double" if t.cfg.get("double_out", PINNED["double_out"]) else "straight"
        starts = [e.get("start", t.cfg.get("start", PINNED["start"])) for e in seats]
        doubles = [e.get("out", outs) == "double" for e in seats]
        return (starts[0] if starts[0] == starts[1] else starts,
                doubles[0] if doubles[0] == doubles[1] else doubles)

    @classmethod
    def _friendly(cls, t: Tournament, slot: Slot) -> str | None:
        """In a ranked tournament: why this match can not be ranked whoever plays it, or None.
        Ranked is one game: 501, double out, for both, at least first to 2."""
        start, double_out = cls._slot_rules(t, slot)
        if not t.cfg.get("ranked"):
            return None
        if isinstance(start, list) or isinstance(double_out, list):
            return "handicap"
        if start != 501:
            return "start"
        if not double_out:
            return "out"
        return None if slot.ranked_allowed else "legs"

    @classmethod
    def _slot_dict(cls, t: Tournament, slot: Slot | None) -> dict | None:
        if slot is None:
            return None
        why = cls._friendly(t, slot)
        return {
            "slot_id": slot.slot_id,
            "a": slot.a,
            "b": slot.b,
            **({"a2": slot.a2, "b2": slot.b2} if slot.a2 else {}),     # doubles: their partners
            "legs_to_win": slot.legs_to_win,
            **({"friendly": why} if why else {}),      # start | out | handicap | legs
        }

    @_locked
    def matches(self, tid: str, who: list[str]) -> dict:
        """The best open doubles with these people in them, the suggested one first."""
        t = self.tournament(tid)
        if not isinstance(t.engine, DoublesPool) and t.format_name != DoublesPool.name:
            raise ValueError("only open doubles pick their pairs")
        found = t.engine.matches(who) if isinstance(t.engine, DoublesPool) and not t.completed else []
        return {"matches": [self._slot_dict(t, s) for s in found]}

    @_locked
    def state(self, tid: str) -> dict:
        t = self.tournament(tid)
        # every match that can be played now, the suggested one first
        slots = [self._slot_dict(t, s) for s in t.engine.playable_slots()] if t.engine is not None else []
        return {
            "tournament_id": tid,
            "name": t.name,
            "format": t.format_name,
            "cfg": t.cfg,
            "entrants": t.entrants,  # entrant_id → {name, npub?, retired?, start?, out?}
            "order": t.order,
            "engine": t.engine.state() if t.engine is not None else None,
            "next_match": slots[0] if slots else None,
            "playable_slots": slots,
            "live_match": t.live_match,
            "last_match": self._last_match(t),
            "in_flight": t.live_match is not None,
            "completed": t.completed,
            "cancelled": t.cancelled,
            "standings": (t.engine.standings() if t.engine is not None else None),
            "retirable": self._retirable(t),
            # who plays whom, filled in as the results come. A running pool has none: its next
            # pairs depend on who joins
            "plan": (plan(t.engine) if t.engine is not None
                     and getattr(t.engine, "phase", None) != "pool" else None),
        }

    @staticmethod
    def _last_match(t: Tournament) -> dict | None:
        """The match that was just played, until the next one starts: {slot_id, winners, losers, legs}."""
        m = t.last_won
        res = t.engine.results.get(m["slot_id"]) if m is not None and t.engine is not None else None
        if m is None or res is None:
            return None
        sides = (m["entrants"][0::2], m["entrants"][1::2])          # in doubles the partners come after a and b
        won = 0 if res.winner in sides[0] else 1
        return {"slot_id": m["slot_id"], "winners": sides[won], "losers": sides[1 - won], "legs": list(res.legs)}

    @staticmethod
    def _retirable(t: Tournament) -> list[str]:
        """Who a Retire can still apply to, in entry order: drawn, not finished, still in the
        cup (not knocked out), not retired, not in the match in flight. The ⋯ menu offers
        Retire only when this is not empty."""
        if t.engine is None or t.completed:
            return []
        eng = t.engine
        busy = set((t.live_match or {}).get("entrants") or [])
        if isinstance(eng, AnyPool | GroupsFinals):
            return [eid for eid, e in t.entrants.items()
                    if not e.get("retired") and eid not in busy and eng.still_in(eid)]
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
        return [eid for eid, e in t.entrants.items()
                if not e.get("retired") and eid not in busy
                and (t.format_name == "round_robin" or losses.get(eid, 0) < lives)]

    def live(self):
        return self._live

    def on_board(self) -> dict | None:
        """The match whose darts the board holds: the live one, or the one just won until the board
        plays something else. Its last darts can still be taken back."""
        if self._live is None and self._won is not None and self.ctx.st.run_id == self._won["run_id"]:
            return self._won
        return self._live

    def _board_match(self) -> LiveMatch | None:
        """`on_board` as the journal has it. ValueError when it was won and the tournament has gone
        on since: its result then stands."""
        m = self.on_board()
        if m is None:
            return None
        t = self.tournament(m["tid"])
        if m is self._live:
            return t.live_match
        won, gone = t.last_won, "the tournament has gone on since this match, its result stands"
        if won is None or won["match_id"] != m["match_id"] or t.cancelled or t.live_match is not None \
                or self._starting is not None or t.engine is None:
            raise ValueError(gone)
        try:
            t.engine.void_result(won["slot_id"])          # on this copy: would it hold?
        except ValueError:
            raise ValueError(gone) from None
        return won

    def _taken_back(self) -> list[dict]:
        """The facts that come before a change to the darts on the board: a match that was won with
        them is open again."""
        won = self.on_board()
        if self._live is not None or won is None:
            return []
        self._live, self._won = won, None
        return [{"type": "match_reopened", "match_id": won["match_id"], "set": 1}]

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
                return self._ev_payload(e).get("thrower") or self._ev_payload(e)["winner"]
        if any(self._ev_type(e) == "round_complete" for e in events):
            return g.players[g.cur - 1]                  # the seat before this one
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
        if live_match_port(self.ctx) is not None:
            raise ValueError("an online match is in progress — leave or void it first")
        swept = (self.tournament(tid).engine is not None
                 and self._sweep_walkovers(tid))   # never seat a retired entrant
        t = self.tournament(tid)
        slots = t.engine.playable_slots() if t.engine is not None else []
        if swept and slot_id is not None and (t.completed or self._open_slot(t, slot_id) is None):
            # the page offered the bracket it last saw; walkovers moved it on
            raise ValueError("the bracket was updated — walkovers were recorded; "
                             "check the next match")
        if t.completed:
            raise ValueError("tournament already finished")
        if t.engine is None:
            raise ValueError(_add_first(t.format_name))
        if t.live_match is not None:
            # paused by New game or a restart: a second start would bury it in the journal
            raise ValueError("a match is in flight — resume or void it first")
        if not slots:
            if isinstance(t.engine, GroupsFinals) and t.engine.groups_done() and not t.engine.finals_open:
                raise ValueError("the groups are done — set up the finals first")
            raise ValueError("no match ready")
        slot = slots[0] if slot_id is None else self._open_slot(t, slot_id)
        if slot is None:
            raise ValueError("that match is not open right now — check the list")
        entrants = list(slot.entrants)
        players = [t.entrants[eid]["name"] for eid in entrants]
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
        ranked = (rules.ranked and self._friendly(t, slot) is None
                  and all(send_consent.may_send(self.ctx, p)
                          and send_consent.may_rank(self.ctx, p) for p in players))
        match_id = "%s/%s" % (tid, slot.slot_id)
        start, double_out = self._slot_rules(t, slot)
        return {"slot": slot, "players": players, "entrants": entrants, "rules": rules,
                "ranked": ranked, "match_id": match_id, "start": start, "double_out": double_out}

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
                {"players": players, **self._teams(players),
                 "legs": slot.legs_to_win, "start": plan["start"],
                 "double_out": plan["double_out"], "ranked": ranked,
                 "starter_mode": rules.starter_mode, "leg_starter": rules.leg_starter},
                elog_extra={"tournament_id": tid, "match_id": match_id})
            run_id = self.ctx.st.run_id             # the board's game is THIS run
            with self._lock:
                st = self.ctx.st
                ours = st.game is not None and st.run_id == run_id
                t = self.tournament(tid)
                still_open = self._open_slot(t, slot.slot_id) == slot
                if (not ours or self._live is not None or t.completed or t.live_match is not None
                        or not still_open):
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

    @staticmethod
    def _open_slot(t: Tournament, slot_id: str) -> Slot | None:
        """The match with this id, if it can be started now."""
        if isinstance(t.engine, AnyPool):
            return t.engine.open_slot(slot_id)           # in doubles any four can play
        return next((s for s in t.engine.playable_slots() if s.slot_id == slot_id), None) if t.engine else None

    @staticmethod
    def _teams(players: list) -> dict:
        """The game's `teams` for a match of four; nothing for one of two."""
        return {"teams": _pairs_of(players)} if len(players) == 4 else {}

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
            "start": plan["start"],
            "double_out": plan["double_out"],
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
        self._append_decided(batch, g, events)

    def _append_decided(self, batch: list[dict], g, events: list) -> None:
        """Journal `batch`, a dart or its correction, with the leg or the match it decided."""
        live = self._live
        assert live is not None
        name_to_eid = self._name_to_entrant()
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
                    **({"totals": totals} if (totals := self._match_totals(g, name_to_eid)) else {}),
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
            self._live, self._won = None, live

    @staticmethod
    def _match_totals(g, name_to_eid) -> dict[str, list[int]]:
        """Each player's points and darts of the whole match, as the game counted them: the legs it
        has banked plus the last one. An average decides between level players of a group. In
        doubles the two of a pair share one score, so there are none."""
        if len(g.games) != len(g.players):
            return {}
        banked = getattr(g, "_done", None) or [(0, 0)] * len(g.players)
        out = {}
        for name, done, leg in zip(g.players, banked, g.games):
            if name in name_to_eid and hasattr(leg, "leg_totals"):
                pts, darts = leg.leg_totals()[:2]
                out[name_to_eid[name]] = [done[0] + pts, done[1] + darts]
        return out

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
        lm = self._board_match()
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
        evs = (self._board_match() or {}).get("events")
        if evs is None:
            return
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
        if self.on_board() is None:
            return
        if self._journal_broken:
            raise JournalBroken()
        opened = self._taken_back()
        assert self._live is not None
        self._safe_append(self._live["tid"], [*opened, {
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
                   idx: int | None = None, events: list | tuple = ()) -> None:
        """`events`: what the game made of the corrected dart. It may win the leg or the match now."""
        if self.on_board() is None:
            return
        if self._journal_broken:
            raise JournalBroken()
        g = self.ctx.st.game
        if getattr(g, "name", None) == "bulloff":
            return  # same MultiPlayer-shape assumption as on_throw
        opened = self._taken_back()
        assert self._live is not None
        self._append_decided([*opened, {
            "type": "throw_corrected",
            "match_id": self._live["match_id"],
            "set": 1,
            "score": label.get("score"),
            "sector": label.get("sector"),
            "ring": label.get("ring"),
            "x": (confirmed["x"] if confirmed else None),
            "y": (confirmed["y"] if confirmed else None),
            "after": self._after_snapshot(g) if g is not None else None,
        }], g, list(events))

    @_locked
    def on_undo(self) -> None:
        if self.on_board() is None:
            return
        if self._journal_broken:
            raise JournalBroken()
        opened = self._taken_back()
        assert self._live is not None
        self._safe_append(self._live["tid"], [*opened, {
            "type": "throw_voided",
            "match_id": self._live["match_id"],
            "set": 1,
        }])

    @_locked
    def void_match(self, tid, match_id, live_only: bool = False):
        """Void a match: the one in flight, or a result. `live_only`: whoever asks sees it running,
        so a result it has got meanwhile stays."""
        if self._journal_broken:
            raise JournalBroken()
        t = self.tournament(tid)
        slot_id = match_id.split("/", 1)[1] if "/" in match_id else match_id
        if t.live_match is None or t.live_match["match_id"] != match_id:
            if live_only or t.engine is None or slot_id not in t.engine.results:
                raise ValueError("that match is not running any more, check the list")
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
        if entrant_id not in t.entrants:
            raise ValueError("unknown entrant %s" % entrant_id)
        if t.engine is None:                 # nothing is drawn or played: as if they had never entered
            self._safe_append(tid, [{"type": "entrant_removed", "entrant_id": entrant_id}])
            return {"walkovers": 0, "removed": True}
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

    @_locked
    def set_away(self, tid, entrant_id, away: bool):
        """Somebody of a pool is away for a while, or back. Their row and their place stay; only the
        next matches pass them by. It can be said during their own match: it counts from the next."""
        if self._journal_broken:
            raise JournalBroken()
        t = self.tournament(tid)
        if t.completed:
            raise ValueError("tournament already finished")
        if not isinstance(t.engine, AnyPool) or t.engine.phase != "pool":
            raise ValueError("only in a running pool somebody can be away for a bit")
        e = t.entrants.get(entrant_id)
        if e is None or e.get("retired"):
            raise ValueError("unknown entrant %s" % entrant_id if e is None
                             else "%s has left — add them again" % e["name"])
        if (entrant_id in t.engine.away) != bool(away):
            self._safe_append(tid, [{"type": "entrant_away", "entrant_id": entrant_id, "away": bool(away)}])
        return {"ok": True}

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
                # who sits there and how long it would have been: read before the seats move on
                slot = next(s for s in engine.playable_slots() if s.slot_id == r.slot_id)
                engine.record_result(r)
                mid = "%s/%s" % (tid, r.slot_id)
                batch.append({"type": "match_started", "match_id": mid, "slot_id": r.slot_id,
                              "run_id": None, "entrants": list(slot.entrants), "ranked": False,
                              "legs_to_win": slot.legs_to_win, "set": 1, "walkover": True})
                batch.append({"type": "match_won", "match_id": mid, "set": 1,
                              "winner_entrant": r.winner,
                              "loser_entrant": eid if eid != r.winner else None,
                              "legs": list(r.legs), "walkover": True})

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

    def _game_cfg(self, t: Tournament, live: LiveMatch, players: list[str]) -> dict:
        """What a match of the journal is replayed with."""
        return {**t.cfg, "start": live["start"], "double_out": live["double_out"], **self._teams(players),
                "legs_to_win": live["legs_to_win"], "leg_starter": int(live.get("starter") or 0)}

    def awards(self, tid: str) -> list[dict]:
        """awards.find_awards() of a finished tournament, [] for any other. Every match is replayed, so it
        is worked out once, and not under the lock the scoring needs."""
        with self._lock:
            t, events = self.tournament(tid), list(self._events(tid))
            if not t.completed or t.cancelled:
                return []
            known = self._awards.get(tid)
            if known and known[0] == len(events):
                return known[1]
            played: dict[str, Match] = {}            # match_id -> its last attempt that was finished
            live: LiveMatch | None = None
            won: LiveMatch | None = None
            for e in events:
                kind = e["type"]
                if kind == "match_started":
                    live = _opened(e, t.cfg)
                elif kind == "match_voided":
                    if live is not None and live["match_id"] == e["match_id"]:
                        live = None
                    else:
                        played.pop(e["match_id"], None)
                elif kind == "match_reopened":
                    played.pop(e["match_id"], None)
                    live = won
                elif live is not None and kind in MATCH_FACTS:
                    live["events"].append(e)
                elif live is not None and kind == "match_won":
                    if not e.get("walkover"):
                        names = self._player_names(t, live)
                        played[live["match_id"]] = {
                            "cfg": self._game_cfg(t, live, names), "players": names, "events": live["events"],
                            "winner": e["winner_entrant"], "loser": e.get("loser_entrant")}
                        won = live
                    live = None
            # in doubles a place is one person's and a win the pair's
            ranks = {} if isinstance(t.engine, DoublesPool) else {
                r["entrant"]: r["rank"] for r in t.engine.standings()
                if not t.entrants[r["entrant"]].get("retired")} if t.engine is not None else {}
        out = find_awards(played.values(), ranks)
        self._awards[tid] = (len(events), out)
        return out

    def _player_names(self, t: Tournament, live: LiveMatch) -> list[str]:
        if players := live["players"]:
            return list(players)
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

    def resume_match(self, tid: str) -> dict:
        """Rebuild an in-flight match after process restart via journal replay. One that stopped in
        its bull-off starts again with it: nothing says yet who throws first."""
        with self._lock:
            view = self._resume(tid)
        return view if isinstance(view, dict) else self.start_next_match(tid, slot_id=view)

    def _resume(self, tid: str) -> dict | str:
        """The board's view of the match put back, or the id of the match to start anew."""
        if self._live is not None or self.ctx.st.game is not None:
            raise ValueError("game already live")
        if self._starting is not None:
            raise ValueError("a tournament match is being started — wait a moment")
        t = self.tournament(tid)
        live = t.live_match
        if live is None:
            raise ValueError("no in-flight match")
        players = self._player_names(t, live)
        starter_mode = live.get("starter_mode") or t.cfg.get("starter_mode", "off")
        if live["starter"] is None and str(starter_mode).startswith("bulloff") and not live["events"]:
            self._safe_append(tid, [{"type": "match_voided", "match_id": live["match_id"]}])
            self._close_paused_row(live)
            return live["slot_id"]
        rules = {"start": live["start"], "double_out": live["double_out"]}
        starter = int(live.get("starter") or 0)
        try:
            game = replay_match(self._game_cfg(t, live, players), players, live["events"])
        except ReplayDivergence as e:
            raise ValueError(
                "replay diverged at seq %s: journal says %s, game code says %s — the match "
                "record cannot be trusted; VOID this match (⋯ menu) and start it fresh, the "
                "rest of the bracket is unaffected" % (e.seq, e.expected, e.got)) from e
        run_id = live.get("run_id") or ("%s-resume" % tid)
        self.pipe.resume_board(
            game, run_id, mode="match501",
            player=players[0],
            config={"players": players, **self._teams(players), "legs": live["legs_to_win"], **rules,
                    "ranked": bool(live.get("ranked")),
                    "leg_starter": starter,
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
            "starter": starter,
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
