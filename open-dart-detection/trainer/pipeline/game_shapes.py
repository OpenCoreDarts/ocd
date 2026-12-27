"""Typed views of the OPTIONAL members a running game may carry.

`trainer.games.base.Game` is the interface every game implements; the members only some games have
(a visit end deferred to the pull, legged match seats, a per-player composite, Cricket's seats) are
listed there as comments, and the pipeline reaches them with `hasattr` / `getattr` checks. Each guard
below IS one of those checks, moved here unchanged and given a return type, so the type checker
knows what the branch it guards may touch. Nothing here changes which game takes which branch.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, TypeGuard

if TYPE_CHECKING:
    from trainer.games.base import Game, MetricKind


class VisitEndGame(Protocol):
    def commit_visit_end(self) -> None: ...   # a visit end deferred to the pull (rotation, round close)


class NewVisitGame(Protocol):
    def new_visit(self) -> None: ...


class SeatedMatch(Protocol):
    """A legged composite's seats (MultiPlayer / TeamGame): who breaks this leg, who throws now."""
    leg_starter: int | None
    cur: int


class PerPlayerComposite(Protocol):
    """Several sub-games on one board, one per player (MultiPlayer with `per_player_stats`)."""
    name: str
    games: list[Game]
    players: list[str]

    def standings(self) -> list: ...


class SeatedCricket(Protocol):
    """Cricket with its players on one game (the `players` + per-seat views branch)."""
    name: str
    players: list[str]
    points: list[int]
    darts: list[int]
    scoring: bool
    variant: str

    @property
    def metric_kind(self) -> MetricKind: ...
    def player_view(self, i: int) -> dict: ...
    def all_closed(self, i: int) -> bool: ...


class PlayerMetric(Protocol):
    def player_metric(self, i: int) -> float: ...


class LeggedResult(Protocol):
    """A match that ends with a (winner, loser) result: legs won per seat, legs needed."""
    legs_to_win: int
    legs: list[int]
    games: list[Game]


class X01Finish(Protocol):
    """A solo X01 game's finish: darts used, the checkout, and the out rule."""
    darts: int
    finish: int | None
    out: str


def has_commit_visit_end(g: object) -> TypeGuard[VisitEndGame]:
    return hasattr(g, "commit_visit_end")


def has_new_visit(g: object) -> TypeGuard[NewVisitGame]:
    return hasattr(g, "new_visit")


def has_seats(g: object) -> TypeGuard[SeatedMatch]:
    return hasattr(g, "leg_starter") and hasattr(g, "cur")


def is_per_player_composite(g: object) -> TypeGuard[PerPlayerComposite]:
    return bool(getattr(g, "per_player_stats", False)) and hasattr(g, "standings")


def is_ranked(g: object) -> TypeGuard[LeggedResult]:
    return bool(getattr(g, "ranked", False))


def is_seated_cricket(g: Game) -> TypeGuard[SeatedCricket]:
    return g.name == "cricket" and bool(getattr(g, "players", None))


def has_player_metric(g: object) -> TypeGuard[PlayerMetric]:
    return hasattr(g, "player_metric")


def is_x01_finish(g: Game) -> TypeGuard[X01Finish]:
    return g.name == "x01"


def winner_facts(g: Game) -> dict:
    """Who won, for the `game_over` event of a game with players. Empty while it runs, and for a
    solo game or a draw. `winners` is there when players share the win."""
    if not g.is_over:
        return {}
    state = g.state()
    return {k: state[k] for k in ("winner", "winners") if state.get(k)}


def decided_places(g: object) -> list[dict]:
    """The places a game that is played for places has given away so far; [] for every other game."""
    places = getattr(g, "decided_places", None)
    return places() if callable(places) else []


def won_x01(sub: object) -> TypeGuard[X01Finish]:
    """An x01 sub-game of a per-player composite that won its leg (the caller checked `base`)."""
    return bool(getattr(sub, "won", False))
