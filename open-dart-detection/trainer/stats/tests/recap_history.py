"""A board's history for the recap's golden and cost tests (recap performance).

The measured board had 495 games, 404 finished and 30,367 throws, and one x01 result
took 2.3-2.5 s on the Pi. `build_history` writes a store of that shape, deterministically: the
games are PLAYED by the real engines (`trainer.games.registry`), each dart's context is the game's
own `throw_context()` plus `context_outcome(events)`, as the pipeline stamps it, so every recap
part reads the fields it reads on a board: x01 solo (three start/out rules), pass-the-board x01
(`-pN` rows), match501 and cricket on one shared row, Bob's 27, Around the Clock, Treble 20 and
Checkout Routes, Pressure games, a Stats OFF seat, untracked and abandoned games, voided, bounced
and corrected darts, darts with no proposal, three model versions and a bull-off run with no
games row. Only `random.Random(seed).random()` draws: the same seed gives the same file on every
Python.
"""
from __future__ import annotations

import math
import random
from itertools import islice

from calibration.board_model import (DOUBLE_INNER_MM, DOUBLE_OUTER_MM, score_at, sector_at)
from trainer.games.base import Ring, Throw
from trainer.games.registry import make_game
from trainer.session import context_outcome
from trainer.stats.scoring_aim import TREBLE_MID_MM, sector_angle
from trainer.stats.store import StatsStore

PLAYERS = ("ann", "bob", "cat")
_SPREAD = {"ann": 16.0, "bob": 22.0, "cat": 30.0}       # mm, one sigma per axis
_DOUBLE_MID = (DOUBLE_INNER_MM + DOUBLE_OUTER_MM) / 2.0
_SINGLE_MID = 130.0


def _at(n: int, r: float) -> tuple[float, float]:
    a = math.radians(sector_angle(n))
    return (r * math.cos(a), r * math.sin(a))


def _aim_of(label) -> tuple[float, float]:
    """The board point a label like "T20", "D16", "S5", "BULL", "25" or 20 / "Bull" names."""
    s = str(label or "T20").upper()
    if s in ("BULL", "DB", "50"):
        return (0.0, 0.0)
    if s in ("25", "SB", "OB"):
        return (0.0, 10.0)
    ring, num = s[:1], s[1:]
    if ring.isdigit():
        ring, num = "S", s
    try:
        n = int(num)
    except ValueError:
        return _at(20, TREBLE_MID_MM)
    if not 1 <= n <= 20:
        return _at(20, TREBLE_MID_MM)
    return _at(n, {"T": TREBLE_MID_MM, "D": _DOUBLE_MID}.get(ring, _SINGLE_MID))


def _aim(g, ctx: dict) -> tuple[float, float]:
    route = ctx.get("route")
    if isinstance(route, list) and route:
        return _aim_of(route[0])
    if ctx.get("double_target"):
        return _aim_of(ctx["double_target"])
    target = getattr(g, "current_target", None)
    ring = getattr(g, "target_ring", None)
    if target is None:
        return _aim_of("T20")
    if str(target).lower() == "bull":
        return (0.0, 0.0)
    pre = {"double": "D", "triple": "T"}.get(str(ring or ""), "S")
    return _aim_of("%s%s" % (pre, target))


_RINGS: dict[str, Ring] = {"T": "triple", "D": "double", "S": "single"}


def _label(x: float, y: float) -> tuple[str, int | None, Ring]:
    s = score_at(x, y)
    sec = sector_at(x, y)
    if s == "BULL":
        return s, sec, "bull"
    if s == "25":
        return s, sec, "25"
    if s == "MISS":
        return s, sec, "miss"
    return s, int(s[1:]), _RINGS[s[0]]


class _Rng:
    """random() only: gauss/choice/shuffle are not promised to give the same sequence on every
    Python, random() is."""

    def __init__(self, seed: int):
        self._r = random.Random(seed)

    def u(self) -> float:
        return self._r.random()

    def gauss(self, sigma: float) -> float:          # Box-Muller over random() alone
        u1 = max(self.u(), 1e-12)
        return sigma * math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * self.u())

    def pick(self, seq):
        return seq[min(int(self.u() * len(seq)), len(seq) - 1)]

    def weighted(self, pairs):
        total = sum(w for _v, w in pairs)
        x = self.u() * total
        for v, w in pairs:
            x -= w
            if x < 0:
                return v
        return pairs[-1][0]


# (mode, players, config) recipes, by weight. Players are drawn per game; "ann" is the regular.
_RECIPES = [
    ("x01", 1, {"start": 501, "double_out": True}, 30),
    ("x01", 1, {"start": 301, "double_out": True}, 6),
    ("x01", 1, {"start": 501, "double_out": False}, 4),
    ("x01", 2, {"start": 301, "double_out": True}, 4),            # pass the board: -pN rows
    ("match501", 2, {"legs_to_win": 2, "start": 301, "double_out": True}, 14),
    ("cricket", 2, {}, 10),
    ("bobs_27", 1, {}, 8),
    ("around_the_clock", 1, {}, 6),
    ("treble20", 1, {"darts": 30}, 6),
    ("checkout_routes", 1, {"rounds": 3}, 6),
]


def _players(rng: _Rng, n: int) -> list[str]:
    first = "ann" if rng.u() < 0.85 else rng.pick(["bob", "cat"])
    if n == 1:
        return [first]
    rest = [p for p in PLAYERS if p != first]
    return [first, rng.pick(rest)]


def _context_blob(rng: _Rng, served: bool) -> dict:
    """What a dart's context carries beside the game's facts on a board (arb, origin): size, not
    meaning — a realistic row costs what a real one costs to decode."""
    return {
        "arb": {"refiner": {"mode": "serve", "served": served, "p": round(rng.u(), 3)},
                "arm": "d", "cams": [round(rng.u(), 3) for _ in range(3)],
                "radial_mm": round(rng.gauss(2.0), 2), "tip": [round(rng.gauss(50.0), 1),
                                                            round(rng.gauss(50.0), 1)]},
        "dart_origin": "model", "proposal_frames": [3, 3, 3],
    }


def _throw_row(rng: _Rng, g, ctx: dict, thrower: str) -> tuple[Throw, dict]:
    ax, ay = _aim(g, ctx)
    sig = _SPREAD.get(thrower, 25.0)
    bounce = rng.u() < 0.01
    ring: Ring
    if bounce:
        x = y = None
        score, sector, ring = "MISS", None, "miss"
    else:
        if thrower == "ann" and str(ctx.get("double_target") or "").upper() == "D16":
            ax, ay = ax * 1.2, ay * 1.2          # ann's weak double: she throws D16 wide
        x, y = ax + rng.gauss(sig), ay + rng.gauss(sig)
        score, sector, ring = _label(x, y)
    return Throw(score, sector, ring, x, y), {"x": x, "y": y, "score": score, "sector": sector,
                                              "ring": ring, "bounce": bounce}


def _add(s: StatsStore, rng: _Rng, run: str, d: dict, ctx: dict, round_idx: int, tiv: int,
         ts: float, version: str) -> None:
    x, y = d["x"], d["y"]
    u = rng.u()
    if d["bounce"] or u < 0.05:
        proposed, source, corrected = None, "manual", bool(d["bounce"])
    elif u < 0.15:                                     # moved by hand, often to another bed
        proposed = {"x": x + rng.gauss(14.0), "y": y + rng.gauss(14.0)}
        source, corrected = "model", True
    else:
        proposed = {"x": x + rng.gauss(1.0), "y": y + rng.gauss(1.0)}
        source, corrected = "model", False
    s.add_throw(run_id=run, round_idx=round_idx, dart_in_visit=tiv, captured_ts=ts,
                score=d["score"], sector=d["sector"], ring=d["ring"],
                x_mm=(round(x, 2) if x is not None else None),
                y_mm=(round(y, 2) if y is not None else None),
                proposed_mm=({"x": round(proposed["x"], 2), "y": round(proposed["y"], 2)}
                             if proposed else None),
                source=source, corrected=corrected, late_add=False,
                context={**ctx, **_context_blob(rng, rng.u() < 0.1)},
                bounce=d["bounce"], model_version=version)


def _visit_end(g) -> None:
    if getattr(g, "is_over", False):
        return
    for name in ("commit_visit_end", "new_visit"):
        f = getattr(g, name, None)
        if f is not None:
            f()
            return


def _play(s: StatsStore, rng: _Rng, run_ids: list[str], g, owners: list[str], ts: float,
          version: str, abandon_after: int | None, shared: bool) -> float:
    """Play `g` to its end (or `abandon_after` darts), writing each dart to its run. Returns the
    last dart's time."""
    round_idx, tiv, n = 1, 0, 0
    while not getattr(g, "is_over", False) and n < 400:
        if abandon_after is not None and n >= abandon_after:
            break
        cur = int(getattr(g, "cur", 0) or 0) if not shared else 0
        run = run_ids[cur] if len(run_ids) > 1 else run_ids[0]
        ctx = dict(getattr(g, "throw_context", lambda: {})() or {})
        thrower = str(ctx.get("thrower") or getattr(g, "current_player", None) or owners[0])
        if thrower not in _SPREAD:
            thrower = owners[min(cur, len(owners) - 1)]
        tiv += 1
        ts += 6.0 + 6.0 * rng.u() if rng.u() > 0.03 else 0.0      # a few darts share a stamp
        throw, d = _throw_row(rng, g, ctx, thrower)
        if rng.u() < 0.02:                                         # thrown, then undone
            _add(s, rng, run, d, ctx, round_idx, tiv, ts, version)
            s.void_last_throw(run)
            throw, d = _throw_row(rng, g, ctx, thrower)
        events = g.apply_throw(throw)
        ctx.update(context_outcome(events))
        _add(s, rng, run, d, ctx, round_idx, tiv, ts, version)
        n += 1
        if tiv >= 3 or any(e.type == "bust" for e in events):
            _visit_end(g)
            round_idx, tiv = round_idx + 1, 0
            ts += 10.0
    return ts


def build_history(out_dir: str, n_games: int = 400, seed: int = 20261209) -> StatsStore:
    s = StatsStore(out_dir)
    assert s._conn is not None
    s._conn.execute("PRAGMA synchronous=OFF")          # a fixture: 30k commits, no durability
    rng = _Rng(seed)
    ts = 1_760_000_000.0
    session_games = 0
    for i in range(n_games):
        # sessions of a handful of games, a day apart; inside one, a few minutes between games
        if session_games >= 4 + int(rng.u() * 6):
            ts += 86_400.0 * (1 + int(rng.u() * 2))
            session_games = 0
        ts += 60.0 + 240.0 * rng.u()
        session_games += 1
        version = "m1" if i < n_games // 3 else ("m2" if i < 2 * n_games // 3 else "m3")
        mode, n_pl, cfg, _w = rng.weighted([((m, n, c, w), w) for m, n, c, w in _RECIPES])
        players = _players(rng, n_pl)
        config = dict(cfg)
        if n_pl > 1:
            config["players"] = list(players)
            if mode == "match501" and rng.u() < 0.1:
                config["stats_off"] = [False, True]
        if mode in ("bobs_27", "around_the_clock") and rng.u() < 0.3:
            config["pressure"] = True
        tracked = rng.u() > 0.02
        abandon_after = int(5 + rng.u() * 20) if rng.u() < 0.06 else None
        run = "g%04d" % i
        if mode == "x01" and n_pl > 1:
            from trainer.games.multiplayer import MultiPlayer
            g = MultiPlayer.init_from(mode, list(players), config)
        else:
            g = make_game(mode, config)
        multipass = bool(getattr(g, "per_player_stats", False)) and hasattr(g, "standings")
        if multipass:
            run_ids = ["%s-p%d" % (run, k) for k in range(len(players))]
            s.start_multi([(r, players[k], tracked) for k, r in enumerate(run_ids)], mode, config,
                          "rig", ts)
            subs = list(getattr(g, "games"))
        else:
            run_ids = [run]
            s.new_game(run, mode, config, players[0], "rig", ts, tracked=tracked)
            subs = [g]
        if mode == "match501" and rng.u() < 0.2:
            # a bull-off decided who starts: its darts run under <run>-bull, no games row
            for k in range(2):
                ts += 5.0
                s.add_throw(run_id=run + "-bull", round_idx=1, dart_in_visit=1, captured_ts=ts,
                            score="25", sector=20, ring="25", x_mm=0.0, y_mm=10.0,
                            proposed_mm={"x": 0.0, "y": 10.0}, source="model", corrected=False,
                            late_add=False, context={"thrower": players[k]}, model_version=version)
        ts = _play(s, rng, run_ids, g, players, ts, version, abandon_after,
                   shared=not multipass)
        if abandon_after is not None:
            continue                       # left active: the next new_game abandons it
        for r, sub in zip(run_ids, subs):
            s.finish_game(r, ts + 5.0, float(getattr(sub, "metric", 0) or 0),
                          getattr(sub, "metric_kind", "higher_better"), sub.state())
    return s


def recap_targets(s: StatsStore) -> list[str]:
    """The runs the golden test recaps: the newest finished game of each recipe, the newest
    x01 of each start/out rule, one from the middle of the history, an untracked and an
    abandoned game, and a pass-the-board base id."""
    games = s.games(include_untracked=True)
    picks: list[str] = []

    def add(rid):
        if rid and rid not in picks:
            picks.append(rid)

    def newest(pred):
        for g in reversed(games):
            if pred(g):
                return g["run_id"]
        return None

    fin = [g for g in games if g["status"] == "finished"]
    for mode in ("x01", "match501", "cricket", "bobs_27", "around_the_clock", "treble20",
                 "checkout_routes"):
        add(newest(lambda g, m=mode: g["status"] == "finished" and g["mode"] == m
                   and "-p" not in g["run_id"]))
    for start, dout in ((301, True), (501, False)):
        add(newest(lambda g, a=start, b=dout: g["status"] == "finished" and g["mode"] == "x01"
                   and "-p" not in g["run_id"]
                   and (g["config"] or {}).get("start") == a
                   and bool((g["config"] or {}).get("double_out", True)) == b))
    add(newest(lambda g: g["status"] == "finished" and bool((g["config"] or {}).get("pressure"))))
    add(newest(lambda g: g["status"] == "finished" and (g["config"] or {}).get("stats_off")))
    mp = newest(lambda g: g["run_id"].endswith("-p0") and g["status"] == "finished")
    if mp:
        add(mp[:-3])
    # her weak double: a diagnosis line. The two newest such x01 games (the route tests need a
    # second one no earlier test has opened) and the newest such match501, so the golden keeps
    # an x01 and a match501 with a line however the synthetic games fall.
    def weak_double(g, mode):
        return (g["status"] == "finished" and g["mode"] == mode and g["player"] == "ann"
                and "-p" not in g["run_id"]
                and any((t["context"] or {}).get("double_target") == "D16"
                        and (t["context"] or {}).get("thrower", "ann") == "ann"
                        for t in s.throws(g["run_id"])))
    for rid in islice((g["run_id"] for g in reversed(games) if weak_double(g, "x01")), 2):
        add(rid)
    add(newest(lambda g: weak_double(g, "match501")))
    add(newest(lambda g: not g["tracked"]))
    add(newest(lambda g: g["status"] == "abandoned"))
    mid = [g for g in fin if g["mode"] == "x01" and "-p" not in g["run_id"]]
    if mid:
        add(mid[len(mid) // 2]["run_id"])
    # Parts the golden must hold, picked by their role, not by luck: a change to the finish rules
    # reshuffles the synthetic games (each dart aims at the board's plan), and after the
    # finish-rule change no luck-picked run had a strong game or a missed Pressure stake any more.
    # A strong game (a 180, a 100+ checkout or a best): the result's "Keep this one" card.
    built: dict[str, dict] = {}
    _add_role(s, picks, fin, built, lambda blk: blk.get("strong"))
    # A Pressure game whose stake was missed: its forfeit drill.
    _add_role(s, picks, [g for g in fin if (g["config"] or {}).get("pressure")], built,
              lambda blk: (blk.get("pressure") or {}).get("forfeit"))
    return picks


def _add_role(s: StatsStore, picks: list[str], fin: list[dict], built: dict, part) -> None:
    """Add the newest finished single-row run whose recap shows `part`, unless a pick has it.
    `built`: recaps already built here, by run id (each is built once)."""
    from trainer.stats import recap

    def has(run_id: str) -> bool:
        if run_id not in built:
            built[run_id] = recap.build_recap(s, run_id)
        return any(part(blk) for blk in (built[run_id].get("by_player") or {}).values())

    if any(has(r) for r in picks):
        return
    for g in reversed(fin):
        if "-p" not in g["run_id"] and g["run_id"] not in picks and has(g["run_id"]):
            picks.append(g["run_id"])
            return
