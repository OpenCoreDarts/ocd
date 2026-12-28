"""Lists from accepted results: leaderboards, one player's figures, and the average of a match player.

Pure, and whole numbers only: the same input gives the same bytes. Every figure comes from the
verifier's own replay (`replayed_metric`, `Replayed.visits`), so no game rule is written down twice.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import NamedTuple

from trainer.boards import X01_STARTS, board_key
from trainer.indexer.accept import Accepted, AcceptedResult, Everyone
from trainer.ocd_verify import RULES_ID, Replayed, ResultView, canonical_json, replayed_metric

LEADERBOARD, PLAYER, RATING = 30701, 30702, 30703
VERSION = "1"
OPEN, VERIFIED = "open", "verified"

FINISH, COUNT_180, COUNT_140 = "x01_finish", "x01_180", "n140"
# On every other list more is better. An x01 list counts the darts of a won leg.
LOWER_IS_BETTER = frozenset(
    ["cricket_noscore", "cricket_cutthroat"]
    + [board_key(start, out, double_in) for start in X01_STARTS for out in ("double", "straight")
       for double_in in (False, True)])
_DARTS_501 = board_key(501, "double")

RATING_LEGS = 30             # a player's newest legs that count
RATING_FULL = 10             # fewer than this is provisional

_PERIOD = re.compile(r"all|[0-9]{4}(-(0[1-9]|1[0-2])|-W(0[1-9]|[1-4][0-9]|5[0-3]))?")


@dataclass(frozen=True)
class Snapshot:
    """One list, ready to be signed: a kind, its tags and its content."""

    kind: int
    d: str
    tier: str
    period: str
    tags: tuple[tuple[str, str], ...]
    content: str


class _Row(NamedTuple):
    """One player's result on one list."""

    pk: str
    board: str
    value: int
    result: AcceptedResult

    def rank(self) -> tuple[int, int, str, str]:
        value = self.value if self.board in LOWER_IS_BETTER else -self.value
        return value, self.result.view.ended_ts, self.result.view.event_id, self.pk


def periods_of(ts: int) -> tuple[str, str, str, str]:
    """The periods a moment belongs to, in UTC: all time, the year, the month and the ISO week."""
    at = datetime.fromtimestamp(ts, UTC)
    week = at.isocalendar()
    return "all", "%04d" % at.year, "%04d-%02d" % (at.year, at.month), "%04d-W%02d" % (week.year, week.week)


def _seats(view: ResultView) -> Iterator[tuple[int, str]]:
    """The seats with a name on them, as (seat, player key)."""
    for seat in view.seats:
        if seat.pk is not None:
            yield seat.seat, seat.pk


def _replayed(result: AcceptedResult) -> Replayed:
    rep = result.view.replayed
    assert rep is not None                       # accept() keeps out what was not replayed
    return rep


def _posted(view: ResultView, rep: Replayed) -> Iterator[tuple[int, str, str, str]]:
    """What a board would post for this game: (seat, list, the verifier's list, run id)."""
    double_in = rep.double_in is True
    if view.mode == "match501":
        for leg, (seat, _, _, out) in enumerate(rep.leg_rows or (), 1):
            if (rep.starts or [])[seat] in X01_STARTS:
                key = board_key((rep.starts or [])[seat], out, double_in)
                yield seat, key, key, "%s-l%d" % (view.gid, leg)
            yield seat, FINISH, FINISH, "%s-l%d-fin" % (view.gid, leg)
        return
    for seat in range(len(view.seats)):
        run = view.gid if view.mode == "x01" and len(view.seats) == 1 else "%s-p%d" % (view.gid, seat)
        if view.mode == "cricket":
            yield seat, "cricket_%s" % rep.variant, "cricket", run
            continue
        if (rep.starts or [])[seat] in X01_STARTS:
            key = board_key((rep.starts or [])[seat], (rep.outs or [])[seat], double_in)
            yield seat, key, key, run
        yield seat, FINISH, FINISH, run + "-fin"


def _best(rows: Iterable[_Row]) -> dict[tuple[str, str], _Row]:
    """The best row of each player on each list."""
    best: dict[tuple[str, str], _Row] = {}
    for row in rows:
        other = best.get((row.board, row.pk))
        if other is None or row.rank() < other.rank():
            best[row.board, row.pk] = row
    return best


def _game_rows(results: Iterable[AcceptedResult]) -> Iterator[_Row]:
    for result in results:
        named = dict(_seats(result.view))
        for seat, board, posted, run in _posted(result.view, _replayed(result)):
            if seat in named:
                value = replayed_metric(result.view, posted, run)
                if value is not None:
                    yield _Row(named[seat], board, int(value), result)


class _Player:
    """What one player's games add up to. The results come in order of time."""

    def __init__(self) -> None:
        self.games = self.won = self.lost = self.darts = 0
        self.visits = {COUNT_180: 0, COUNT_140: 0}
        self.reached: dict[str, AcceptedResult] = {}     # the game that brought the count to where it is
        self.legs: list[tuple[int, int]] = []            # (points, darts) of the legs the average counts

    def add(self, result: AcceptedResult, seats: list[int]) -> None:
        rep = _replayed(result)
        self.games += 1
        for seat in seats:
            self.darts += rep.thrown[seat]
            mine = [visit for visit in rep.visits or () if visit[1] == seat]
            for name, least in ((COUNT_180, 180), (COUNT_140, 140)):
                n = sum(1 for visit in mine if visit[3] >= least)
                if n:
                    self.visits[name] += n
                    self.reached[name] = result
            winners = [row[0] for row in rep.leg_rows or ()]
            self.won += winners.count(seat)
            self.lost += len(winners) - winners.count(seat)
            if (len(result.view.seats) == 2 and rep.leg_rows is not None and rep.double_in is not True
                    and (rep.starts or [])[seat] == 501 and (rep.outs or [])[seat] == "double"):
                legs = [(0, 0)] * len(winners)
                for leg, _, darts, points in mine:
                    legs[leg] = legs[leg][0] + points, legs[leg][1] + darts
                self.legs += legs

    def average(self) -> dict[str, object] | None:
        """Points per three darts, times 100 and rounded down, over the newest legs."""
        legs = self.legs[-RATING_LEGS:]
        points, darts = sum(leg[0] for leg in legs), sum(leg[1] for leg in legs)
        if not darts:
            return None
        return {"avg_x100": points * 300 // darts,
                "legs": len(legs), "darts": darts, "points": points, "provisional": len(legs) < RATING_FULL}


def _fingerprint(done: Accepted, results: list[AcceptedResult], tier: str, period: str) -> str:
    """SHA-256 over everything this answer depends on. docs/INDEX_FORMAT.md names each part."""
    basis = ["ocd-index", VERSION, RULES_ID, tier, period,
             sorted([result.root_id, result.view.event_id] for result in results),
             sorted(done.lists) if tier == VERIFIED else [],
             "everyone" if isinstance(done.show, Everyone) else sorted(done.show)]
    return hashlib.sha256(canonical_json(basis).encode()).hexdigest()


def _snapshots(done: Accepted, tier: str, period: str) -> Iterator[Snapshot]:
    results = [r for r in done.results
               if period in periods_of(r.view.ended_ts) and (tier == OPEN or r.verified)]
    fingerprint = _fingerprint(done, results, tier, period)
    names: dict[str, str] = {}
    players: dict[str, _Player] = {}
    for result in results:                       # oldest first, so the last name is the newest
        seats: dict[str, list[int]] = {}
        for seat, pk in _seats(result.view):
            seats.setdefault(pk, []).append(seat)
            names[pk] = str(result.view.seats[seat].name)
        for pk, taken in seats.items():
            players.setdefault(pk, _Player()).add(result, taken)

    def snapshot(kind: int, d: str, content: dict[str, object]) -> Snapshot:
        tags = (("d", d), ("v", VERSION), ("rules", RULES_ID), ("tier", tier), ("period", period),
                ("input_fp", fingerprint))
        return Snapshot(kind, d, tier, period, tags, canonical_json(content))

    shown = {pk: one for pk, one in players.items() if done.may_show(pk)}
    rows = [row for row in _game_rows(results) if row.pk in shown]
    rows += [_Row(pk, name, one.visits[name], one.reached[name])
             for pk, one in shown.items() for name in one.reached]
    best = _best(rows)
    for board in {board for board, _ in best}:
        ranked = sorted((row for (name, _), row in best.items() if name == board), key=_Row.rank)
        yield snapshot(LEADERBOARD, "lb/%s/%s/%s" % (board, period, tier), {"rows": [
            {"pk": row.pk, "name": names[row.pk], "value": row.value,
             "ended_ts": row.result.view.ended_ts, "event": row.result.view.event_id} for row in ranked]})

    def value(board: str, pk: str) -> int | None:
        row = best.get((board, pk))
        return None if row is None else row.value

    for pk, one in shown.items():
        yield snapshot(PLAYER, "ps/%s/%s/%s" % (pk, period, tier), {
            "pk": pk, "name": names[pk], "games": one.games, "legs_won": one.won, "legs_lost": one.lost,
            "darts": one.darts, "n180": one.visits[COUNT_180], "n140": one.visits[COUNT_140],
            "best_finish": value(FINISH, pk), "best_leg": value(_DARTS_501, pk)})

    averages = [(pk, one.average()) for pk, one in shown.items()] if period == "all" else []
    table = sorted(({"pk": pk, "name": names[pk], **avg} for pk, avg in averages if avg is not None),
                   key=lambda row: (row["provisional"], -int(str(row["avg_x100"])), row["pk"]))
    if table:
        yield snapshot(RATING, "rating/ppr30/501do/all/%s" % tier, {"rows": table})


def build(done: Accepted, periods: Collection[str] = ("all",)) -> list[Snapshot]:
    """Every list with at least one row, for these periods, in order of its name."""
    for period in periods:
        if type(period) is not str or _PERIOD.fullmatch(period) is None:
            raise ValueError("a period is all, YYYY, YYYY-MM or YYYY-Www")
    return sorted((snap for period in set(periods) for tier in (OPEN, VERIFIED)
                   for snap in _snapshots(done, tier, period)), key=lambda snap: snap.d)
