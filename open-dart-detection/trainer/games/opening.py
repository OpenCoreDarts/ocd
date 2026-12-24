"""Shared opening-phase base: one dart per seat per round, batched into ≤3-dart pulls.

Bull-Off and Killer weak-hand claim both need the same round / mid-round-pull / re-throw
mechanics. Subclasses implement `on_dart`, `resolve_round`, and `handover_patch`.

Pure Python (no I/O), so the games tree can ship it.
"""
from __future__ import annotations

from typing import ClassVar

from trainer.games.base import DARTS_PER_VISIT, GameEvent, MetricKind, Throw


class OpeningPhase:
    """One-dart-per-seat ritual that hands over to a real game when finished."""

    is_opening_phase: ClassVar[bool] = True
    bounce_rethrows: ClassVar[bool] = True
    metric_kind: ClassVar[MetricKind] = "lower_better"  # unused; never posts to boards
    # Plain class attr (not ClassVar): PinSniper assigns an instance ring per pin, and
    # GameMode Protocol wants `name: str` — ClassVar on name made BullOff/KillerClaim
    # fail GAMES: dict[str, GameMode] assignability under ty.
    target_ring: str | None = None
    name = "opening"

    def __init__(self, players: list[str]):
        self.players = list(players)
        n = max(len(self.players), 1)
        self.in_play: list[int] = list(range(n))
        self.rounds = 1
        self._visit_round = 1                     # round label holds until the pull
        self._round_darts: dict[int, Throw] = {}
        self.rethrow_reason: str | None = None

    # --- who is at the oche -------------------------------------------------------------
    @property
    def _order(self) -> list[int]:
        return self.in_play

    @property
    def cur(self) -> int:
        for i in self._order:
            if i not in self._round_darts:
                return i
        return self._order[0]

    @property
    def current_player(self) -> str | None:
        return None if self.is_over else self.players[self.cur]

    @property
    def is_over(self) -> bool:
        raise NotImplementedError

    @property
    def darts_per_visit(self) -> int:
        """Darts standing in this pull batch: up to DARTS_PER_VISIT (3).
        2p → 2; 3p → 3; 4p → 3 then pull, then 1."""
        remaining = sum(1 for i in self._order if i not in self._round_darts)
        return max(1, min(DARTS_PER_VISIT, remaining))

    @property
    def batch_seats(self) -> list[int]:
        """Seat indices expected in the current pull batch (≤3), in throw order."""
        return [i for i in self._order if i not in self._round_darts][:DARTS_PER_VISIT]

    @property
    def remaining_in_round(self) -> int:
        return sum(1 for i in self._order if i not in self._round_darts)

    # --- subclass hooks -----------------------------------------------------------------
    def on_dart(self, seat: int, t: Throw) -> list[GameEvent]:
        """Optional per-dart update (no-op for BullOff; live claim for KillerClaim)."""
        return []

    def resolve_round(self, round_darts: dict[int, Throw]) -> tuple[list[int], str | None]:
        """Return `(next_in_play, rethrow_reason)`. Empty `next_in_play` finishes the phase."""
        raise NotImplementedError

    def handover_patch(self) -> dict:
        """Config keys merged into pending_match when handing over to the real game."""
        return {}

    def handover_meta(self) -> dict:
        """Optional session/log metadata for the handover path."""
        return {}

    def completion_events(self) -> list[GameEvent]:
        """Events emitted when resolve_round returns an empty next_in_play."""
        return []

    # --- engine surface -----------------------------------------------------------------
    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if self.is_over:
            return []
        # A bounce has no resting position: that dart never landed, so the SAME player
        # throws again in the SAME round (not a round re-throw).
        if t.sector is None and (t.x is None or t.y is None):
            return []
        if self._visit_round != self.live_round and not self._round_darts:
            self.catch_up_display()               # a dart without a pull still starts the next round
        seat = self.cur
        self._round_darts[seat] = t
        events = list(self.on_dart(seat, t) or [])
        if any(i not in self._round_darts for i in self._order):
            return events
        return events + self._finish_round()

    def _finish_round(self) -> list[GameEvent]:
        next_in_play, why = self.resolve_round(dict(self._round_darts))
        if not next_in_play:
            self.rethrow_reason = None
            return list(self.completion_events())
        self.rounds += 1
        self._round_darts = {}
        self.in_play = list(next_in_play)
        self.rethrow_reason = why
        return []

    def begin_visit(self) -> None:
        """Open the next pull batch. Does NOT clear mid-round `_round_darts`."""
        return None

    def new_visit(self) -> None:
        self.begin_visit()
        self.catch_up_display()

    def catch_up_display(self) -> None:
        self._visit_round = self.live_round

    @property
    def live_round(self) -> int:
        return self.rounds

    @property
    def round(self) -> int:
        return self._visit_round

    def state_envelope(self) -> dict:
        """Shared opening-phase fields every subclass merges into `state()`."""
        return {
            "game": self.name,
            "opening_phase": True,
            "players": list(self.players),
            "round": self.round,
            "current": self.cur,
            "current_player": self.current_player,
            "in_play": list(self.in_play),
            "batch_seats": list(self.batch_seats),
            "remaining_in_round": self.remaining_in_round,
            "is_over": self.is_over,
            "rethrow_reason": self.rethrow_reason,
        }

    def state(self) -> dict:
        return self.state_envelope()
