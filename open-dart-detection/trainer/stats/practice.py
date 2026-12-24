"""The Home practice tile: the last 7 days by Home's groups, and one focus line with
one button. Local stats.db only, board side only (the hub image never imports this).

The focus, first that holds:
  1. the X01 coach line of the player's newest finished X01 game, with its practice;
  2. the first core group not played in the last 7 days: doubles & finishing → Bob's 27, scoring
     drills → Count-Up (it assumes no treble), match → 501;
  3. the lowest double over the newest 30 games that throw at doubles, D1..D20 with 20 darts or
     more, said as a count and never as a finding ("Lowest double (last 30 games): D2 · 0 of 47").

Cost on a Pi: the coach line reads up to 200 games and the doubles 30, so both are cached per
player and only recomputed when the board's data changed (a dart written or corrected, a game
finished or restored). The coach line the results screen already built for the newest game is
reused as it is (`remember_diagnosis`).
"""
from __future__ import annotations

import re
import threading
import time

from trainer.guest import RESERVED
from trainer.stats.recap import (
    _diagnosis_for, _is_x01, _thrower_throws, norm_player, player_stats_off,
)

WEEK_S = 7 * 86400
# Home's groups (trainer/ui/src/lib/home_model.ts GROUPS), short names for a one-third tile.
# Specialty is not counted: it is no part of a balanced week.
GROUPS = (
    ("Scoring", ("count_up", "hs3", "treble20", "treble20_until", "shanghai", "jdc")),
    ("Doubles", ("bobs_27", "checkout", "finishing50", "checkout_routes")),
    ("Around", ("around_the_clock", "around_the_world")),
    ("Match", ("x01", "match501", "cricket")),
)
# The untouched-group prompt, in this order, and the game it offers.
UNTOUCHED = (
    ("Doubles", "No doubles drill in the last 7 days.", {"mode": "bobs_27", "label": "Play Bob's 27", "config": {}}),
    ("Scoring", "No scoring drill in the last 7 days.", {"mode": "count_up", "label": "Play Count-Up", "config": {}}),
    ("Match", "No match game in the last 7 days.", {"mode": "x01", "label": "Play 501", "config": {"start": 501}}),
)
LOWEST_GAMES = 30
LOWEST_MIN_DARTS = 20

_lock = threading.Lock()
_cache: dict = {}             # (id(store), player) -> (key, {"diag":…, "lowest":…})
_diag_seen: dict = {}         # (id(store), run_id, player) -> (writes, diagnosis), results screen


def _mine(g: dict, player: str) -> bool:
    if player_stats_off(g.get("config") or {}, player):
        return False
    if norm_player(g.get("player")) == player:
        return True
    return player in {norm_player(n) for n in ((g.get("config") or {}).get("players") or [])}


def remember_diagnosis(store, run_id: str, player: str, diagnosis) -> None:
    """The results screen built this line for this game (routes/social.py): keep it, with the
    store's write count it was built at, so Home does not read 200 games again."""
    with _lock:
        _diag_seen[(id(store), run_id, norm_player(player))] = (getattr(store, "writes", None), diagnosis)
        if len(_diag_seen) > 64:
            _diag_seen.pop(next(iter(_diag_seen)))


def last7(games: list[dict], player: str, now: float) -> list[dict]:
    seen: set[str] = set()
    counts = {name: 0 for name, _m in GROUPS}
    for g in games:
        if g.get("status") != "finished" or not _mine(g, player):
            continue
        if float(g.get("ended_ts") or 0) < now - WEEK_S:
            continue
        run = re.sub(r"-p\d+$", "", str(g.get("run_id") or ""))   # a pass-the-board game is one
        if run in seen:
            continue
        seen.add(run)
        for name, modes in GROUPS:
            if g.get("mode") in modes:
                counts[name] += 1
    return [{"label": name, "n": counts[name]} for name, _m in GROUPS]


def _diagnosis(store, games, player):
    x01 = [g for g in games if _is_x01(g.get("mode")) and g.get("status") == "finished"
           and _mine(g, player)]
    if not x01:
        return None
    g = max(x01, key=lambda r: float(r.get("ended_ts") or 0))
    with _lock:
        seen = _diag_seen.get((id(store), g["run_id"], player))
    if seen is not None and seen[0] == getattr(store, "writes", None):
        return seen[1]
    mine = _thrower_throws(store.throws(g["run_id"]), player, g)
    return _diagnosis_for(store, player, g, mine, set())


def _lowest_double(store, games, player):
    """The lowest D1..D20 by hit rate, `LOWEST_MIN_DARTS` darts or more, over the newest
    `LOWEST_GAMES` finished games that throw at doubles — read from those games only."""
    from trainer.stats import target_miss as tm
    from trainer.stats.packs.targets import read_units
    from trainer.stats.window import DOUBLES_MODES, _units_from_game, by_game, has_doubles

    # The same games All Doubles' window of 30 holds (window.select over by_game), read from
    # the newest games only: any status (a restored match is `legacy` and its legs still count,
    # as on the Stats page), newest first, until 30 complete games — plus a margin, because the
    # window orders by a game's last dart, not by its row.
    picked: list = []
    complete = 0
    # Only modes that throw at doubles are read: a Count-Up's darts are never decoded here.
    cands = sorted((g for g in games if g.get("mode") in DOUBLES_MODES and _mine(g, player)),
                   key=lambda r: float(r.get("ended_ts") or r.get("started_ts") or 0), reverse=True)
    # A store that reads in batches (the recap's history, recap._History) gets the games a page
    # at a time: one statement for the usual case, not one per game.
    prefetch = getattr(store, "prefetch", None)
    page = LOWEST_GAMES + 10
    for i, g in enumerate(cands):
        if complete >= LOWEST_GAMES + 10:
            break
        if prefetch is not None and i % page == 0:
            prefetch(c["run_id"] for c in cands[i:i + page])
        units = [u for u in _units_from_game(g, store.throws(g["run_id"]), player) if has_doubles(u)]
        if units:
            picked.extend(units)
            if all(u.complete for u in units):
                complete += 1
    units = [u for u in by_game(picked) if u.complete][-LOWEST_GAMES:]
    rows = read_units(tm.POOLED_DOUBLES, units, None).rows
    cand = [(n, t) for (n, _r), t in rows.items() if n != "Bull" and t.darts >= LOWEST_MIN_DARTS]
    if not cand:
        return None
    n, t = min(cand, key=lambda nt: (nt[1].hits / nt[1].darts, -nt[1].darts, nt[0]))
    return {"double": "D%d" % n, "hits": t.hits, "darts": t.darts, "games": len(units)}


def _heavy(store, games, player) -> dict:
    finished = [g for g in games if g.get("status") == "finished"]
    newest = max(finished, key=lambda r: float(r.get("ended_ts") or 0)) if finished else {}
    key = (getattr(store, "writes", None), len(finished), newest.get("run_id"), newest.get("ended_ts"))
    with _lock:
        hit = _cache.get((id(store), player))
    if hit and hit[0] == key:
        return hit[1]
    out = {"diag": _diagnosis(store, games, player), "lowest": _lowest_double(store, games, player)}
    with _lock:
        _cache[(id(store), player)] = (key, out)
    return out


# The 3-block session: warm-up, the focus, a match — three
# games that exist, about 40 minutes. No fatigue cue anywhere: the board's
# own darts show no late-session drop.
FINISHING_MODES = ("checkout", "finishing50", "checkout_routes")
FALLBACK_FOCUS = {"mode": "bobs_27", "label": "Bob's 27", "config": {}}
MATCH_501 = {"mode": "x01", "label": "501", "config": {"start": 501, "double_out": True}}
MATCH_FINISHING = {"mode": "finishing50", "label": "Finishing 50", "config": {}}


def _cfg(drill: dict) -> dict:
    c = drill.get("config")
    return dict(c) if isinstance(c, dict) else {}


def _block(key: str, title: str, drill: dict) -> dict:
    return {"key": key, "title": title, "mode": drill["mode"], "label": drill["label"],
            "config": _cfg(drill)}


def session_plan(focus: dict | None) -> list[dict]:
    """Warm-up, focus, match from the focus the tile already chose — no extra read. Three distinct
    games: the warm-up is Group Builder (on the focus's treble when the coach named one) unless the
    focus is that very game, then Count-Up; the match is 501, or Finishing 50 after finishing work
    (and each stands in for the other when the focus already is it)."""
    d = (focus or {}).get("drill") or {}
    fd = d if isinstance(d.get("mode"), str) and d.get("mode") and d.get("label") else FALLBACK_FOCUS
    fmode, fcfg = fd["mode"], _cfg(fd)
    target = fcfg.get("target") if fmode in ("treble20", "treble20_until", "group_builder") else None
    warm = {"mode": "group_builder", "label": "Group Builder", "config": {"target": int(target)} if target else {}}
    if fmode == "group_builder" and warm["config"] == fcfg:
        warm = {"mode": "count_up", "label": "Count-Up", "config": {}}
    match = MATCH_FINISHING if fmode in FINISHING_MODES else MATCH_501
    if match["mode"] == fmode:
        match = MATCH_501 if match is MATCH_FINISHING else MATCH_FINISHING
    return [_block("warmup", "Warm-up", warm), _block("focus", "Focus", fd), _block("match", "Match", match)]


def practice_block(store, player: str, now: float | None = None) -> dict | None:
    """None for the unnamed player and for a player with no finished game on this board."""
    who = norm_player(player)
    if not who or who in RESERVED:
        return None
    games = store.games()
    if not any(g.get("status") == "finished" and _mine(g, who) for g in games):
        return None
    now = time.time() if now is None else now
    week = last7(games, who, now)
    heavy = _heavy(store, games, who)
    focus = None
    d = heavy["diag"]
    if d and d.get("text"):
        focus = {"kind": "coach", "line": d["text"], "drill": d.get("drill")}
    if focus is None:
        played = {w["label"]: w["n"] for w in week}
        for name, line, drill in UNTOUCHED:
            if not played.get(name):
                focus = {"kind": "untouched", "line": line, "drill": drill}
                break
    if focus is None and heavy["lowest"]:
        lo = heavy["lowest"]
        from trainer.stats.diagnosis import double_drill
        focus = {"kind": "lowest", "line": "Lowest double (last %d games): %s · %d of %d"
                 % (lo["games"], lo["double"], lo["hits"], lo["darts"]),
                 "drill": double_drill(lo["double"])}
    return {"last7": week, "focus": focus, "session_plan": session_plan(focus)}


def bobs_27_best(store, player: str | None) -> int | None:
    """The player's best Bob's 27 played to the end on this board (a bust never counts), from the
    games their Stats keep: Pressure's score to beat. The row's own
    player only — a shared game's other seats are not this player's runs. None without one."""
    who = norm_player(player)
    if not who:
        return None
    best: int | None = None
    for g in store.games():
        if g.get("mode") != "bobs_27" or g.get("status") != "finished":
            continue
        if norm_player(g.get("player")) != who or player_stats_off(g.get("config") or {}, who):
            continue
        sm = g.get("summary") or {}
        if sm.get("busted") or sm.get("score") is None:
            continue
        sc = int(sm["score"])
        best = sc if best is None else max(best, sc)
    return best
