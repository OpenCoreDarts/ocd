"""Slice a player's local history into comparable units.

Selection only — this module knows about legs, games and ordering, and nothing
about averages. Packs turn units into numbers.

Three rules exist here to stop the instrument overclaiming, and all three are
load-bearing:
  * a short `previous` is REPORTED, never silently compared against;
  * below TREND_FLOOR units in either slice there is no trend at all;
  * incomplete units are excluded and COUNTED, because darts-per-leg and
    checkout % are undefined for a leg that never ended — which is also why
    these totals do not tie out to /stats/board.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import TypedDict

from trainer.stats.x01_metrics import checked_out, live, seat_config, stats_mode
from trainer.stats.recap import comparable_variant, norm_player, player_stats_off

X01_MODES = ("x01", "match501")
TREND_FLOOR = 3
POOLED_X01 = "x01:*"
# All Doubles: every dart at a double, from every mode that stamps one.
POOLED_DOUBLES = "doubles:*"
DOUBLES_MODES = ("x01", "match501", "bobs_27", "around_the_clock", "checkout_routes", "jdc",
                 "checkout", "finishing50")


class ModeCount(TypedDict):
    """One mode a player has numbers for (the stats picker's row)."""
    key: str
    units: int
    unit: str


@dataclass(frozen=True)
class Unit:
    key: str
    mode: str
    variant: str | None
    throws: list
    ended_ts: float
    complete: bool
    metric: float | None = None
    # An online match (the game's summary says so): All X01's By setting table and
    # All Doubles' Context table tell it from a match on this board.
    online: bool = False
    # Played as Party 501: its legs are x01 legs, but not solo ones.
    party: bool = False
    # Two players share one score: its darts are this player's own, the leg is not.
    shared: bool = False


@dataclass(frozen=True)
class Slices:
    unit: str
    n: int
    current: list
    previous: list
    career: list
    trend_ok: bool
    excluded_incomplete: int
    # True when the cut is a time range (this month against last month), not the last N units against
    # the N before. A pack must not compare raw COUNTS then: the two sides are different lengths.
    period: bool = False


def variant_of(mode: str, config: dict) -> str | None:
    """X01's variant is not stored — it is the start score plus the out rule. Every other mode:
    recap.comparable_variant (own Checkout Routes and Treble 20 until N are their own variant)."""
    cfg = config or {}
    if mode in X01_MODES:
        start = int(cfg.get("start") or 501)
        tag = "%d_%s" % (start, "do" if cfg.get("double_out", True) else "so")
        # Double-In is a different game: keep it off the straight-in 501_do window.
        if cfg.get("double_in") is True:
            return tag + "_di"
        return tag
    return comparable_variant(mode, cfg)


def unit_kind(mode: str) -> str:
    return "legs" if mode in X01_MODES else "games"


def mode_key(mode: str, variant: str | None) -> str:
    return "%s:%s" % (mode, variant) if variant else mode


def _units_from_game(game: dict, throws: list, player: str) -> list[Unit]:
    played = game.get("mode") or "unknown"
    mode = stats_mode(played)
    party = mode != played
    cfg = seat_config(game)
    if cfg is None:
        return []                      # rules per player, and no telling which were theirs
    # Mixed match501 keeps one tracked row; skip seats marked stats_off so they
    # do not pollute player averages / All X01 / All Doubles.
    if player_stats_off(cfg, player):
        return []
    variant = variant_of(mode, cfg)
    summary = game.get("summary")
    online = isinstance(summary, dict) and bool(summary.get("online"))
    finished = game.get("status") == "finished"
    mine = [t for t in live(throws)
            if norm_player((t.get("context") or {}).get("thrower")
                     or game.get("player")) == player]
    if not mine:
        # In-flight / abandoned games with no darts yet still count as incomplete
        # units for the game's owner — otherwise the reconciliation note can never
        # fire for a game that was opened and left (UI test + the board-totals
        # disclaimer both need this count).
        if (not finished and unit_kind(mode) == "games"
                and norm_player(game.get("player")) == player):
            started = float(game.get("started_ts") or game.get("ended_ts") or 0.0)
            return [Unit(key=game["run_id"], mode=mode, variant=variant, throws=[],
                         ended_ts=started, complete=False, metric=None)]
        return []

    if unit_kind(mode) == "games":
        metric = game.get("metric")
        return [Unit(key=game["run_id"], mode=mode, variant=variant, throws=mine,
                     ended_ts=max(t.get("captured_ts") or 0.0 for t in mine),
                     complete=finished,
                     metric=float(metric) if metric is not None else None, online=online)]

    by_leg: dict[int, list] = defaultdict(list)
    for t in mine:
        by_leg[int((t.get("context") or {}).get("leg") or 1)].append(t)
    last_leg = max(by_leg)
    out = []
    # Solo x01 is one leg: use run_id so select tests and the UI see a clean key.
    multi = len(by_leg) > 1
    for no in sorted(by_leg):
        lts = by_leg[no]
        # A leg is over if someone took it out in this stream, OR a later leg has
        # started (the LOSER's stream has no checkout dart), OR the game finished.
        done = (any(checked_out(t.get("context") or {}) for t in lts)
                or no < last_leg or finished)
        key = ("%s#leg%d" % (game["run_id"], no)) if multi else game["run_id"]
        out.append(Unit(key=key, mode=mode,
                        variant=variant, throws=lts,
                        ended_ts=max(t.get("captured_ts") or 0.0 for t in lts),
                        complete=done, online=online, party=party, shared=bool(cfg.get("teams"))))
    return out


def collect(store, player: str) -> list[Unit]:
    """Every unit this player has on this board, oldest first. Includes incomplete
    ones — `select` filters and counts them."""
    who = norm_player(player)
    units: list[Unit] = []
    for g in store.games():
        units.extend(_units_from_game(g, store.throws(g["run_id"]), who))
    units.sort(key=lambda u: u.ended_ts)
    return units


def has_doubles(u: Unit) -> bool:
    """Does this unit's mode stamp darts at a double? X01 only with a double out; Around the
    Clock only its doubles variant; JDC's doubles part is picked dart by dart."""
    if u.mode not in DOUBLES_MODES:
        return False
    if u.mode in X01_MODES:
        return not str(u.variant or "").endswith("_so")
    if u.mode == "around_the_clock":
        return u.variant == "doubles"
    return True


def _matches(u: Unit, key: str) -> bool:
    if key == POOLED_X01:
        return u.mode in X01_MODES
    if key == POOLED_DOUBLES:
        return has_doubles(u)
    return mode_key(u.mode, u.variant) == key


def by_game(units: list[Unit]) -> list[Unit]:
    """A match's legs ("<run>#leg<N>") as ONE unit, so a window of All Doubles counts games: a
    leg holds a handful of darts at a double, a Bob's 27 game sixty. Complete when every leg is."""
    out: list[Unit] = []
    at: dict[str, int] = {}
    for u in units:
        run = u.key.split("#leg")[0]
        if run not in at:
            at[run] = len(out)
            out.append(Unit(key=run, mode=u.mode, variant=u.variant, throws=list(u.throws),
                            ended_ts=u.ended_ts, complete=u.complete, metric=u.metric,
                            online=u.online, party=u.party, shared=u.shared))
            continue
        i = at[run]
        g = out[i]
        out[i] = Unit(key=run, mode=g.mode, variant=g.variant, throws=g.throws + list(u.throws),
                      ended_ts=max(g.ended_ts, u.ended_ts), complete=g.complete and u.complete,
                      metric=g.metric, online=g.online, party=g.party, shared=g.shared)
    out.sort(key=lambda u: u.ended_ts)
    return out


def available(units: list[Unit]) -> list[ModeCount]:
    """The mode picker's entries — only keys with at least one COMPLETE unit,
    most units first. The pooled X01 entry appears when any X01 unit exists."""
    counts: dict[str, int] = defaultdict(int)
    for u in units:
        if not u.complete:
            continue
        counts[mode_key(u.mode, u.variant)] += 1
        if u.mode in X01_MODES:
            counts[POOLED_X01] += 1
    # All Doubles counts what select() will give it: games, a match complete when every leg is.
    games = sum(1 for g in by_game([u for u in units if has_doubles(u)]) if g.complete)
    if games:
        counts[POOLED_DOUBLES] = games
    out: list[ModeCount] = [{"key": k, "units": n, "unit": unit_kind(k.split(":")[0])}
                            for k, n in counts.items()]
    out.sort(key=lambda r: (-r["units"], r["key"]))
    return out


def select(units: list[Unit], key: str, n: int, *, since: float | None = None,
           prev_since: float | None = None) -> Slices:
    """The cut every pack reads. By count: the last `n` complete units against the `n` before. By time
    range (`since` given): the units ended at or after `since` against those in
    [`prev_since`, `since`) — this month against last month. The trend floor is the same either way."""
    matched = [u for u in units if _matches(u, key)]
    if key == POOLED_DOUBLES:
        matched = by_game(matched)
    excluded = sum(1 for u in matched if not u.complete)
    career = [u for u in matched if u.complete]            # already oldest-first
    n = max(1, int(n))
    period = since is not None
    if period:
        start, before = float(since), float(prev_since if prev_since is not None else since)
        current = [u for u in career if u.ended_ts >= start]
        previous = [u for u in career if before <= u.ended_ts < start]
    else:
        current = career[-n:]
        previous = career[-2 * n:-n]
    return Slices(
        unit=unit_kind(key.split(":")[0]), n=n,
        current=current, previous=previous, career=career,
        trend_ok=len(current) >= TREND_FLOOR and len(previous) >= TREND_FLOOR,
        excluded_incomplete=excluded, period=period)
