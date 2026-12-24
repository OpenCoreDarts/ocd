"""Killer weak-hand claim — one dart each (weak hand) to own a unique sector 1–20.

Opening phase before Killer: S/D/T of an unclaimed 1–20 claims that number; MISS,
Bull/25, or a collision leaves the seat in for a re-throw. First-to-hit wins.
Pure Python (no I/O), so the games tree can ship it.
"""
from __future__ import annotations

from typing import ClassVar

from trainer.games.base import GameEvent, MetricKind, Throw, scoreboard
from trainer.games.opening import OpeningPhase


class KillerClaim(OpeningPhase):
    """Weak-hand throw to claim numbers before Killer starts."""

    name = "killer_claim"
    metric_kind: ClassVar[MetricKind] = "lower_better"  # unused; never posts to boards
    target_ring = None

    def __init__(self, players: list[str]):
        n = len(players)
        if not (3 <= n <= 4):
            raise ValueError("killer_claim needs 3–4 players")
        super().__init__(players)
        self.claimed: list[int | None] = [None] * n
        self._over = False

    @classmethod
    def init(cls, config: dict) -> "KillerClaim":
        # Missing/empty → pad to minimum (registry conformance); an explicit short
        # list still raises in __init__ so unit tests can assert the bound.
        players = list(config.get("players") or [])
        if not players:
            players = ["Player 1", "Player 2", "Player 3"]
        return cls(players=players)

    @property
    def is_over(self) -> bool:
        return self._over

    @property
    def current_target(self):
        return None

    @property
    def metric(self) -> float:
        return 0.0

    def throw_context(self) -> dict:
        return {
            "killer_claim": True,
            "round": self.round,
            "thrower": self.current_player,
            "claimed": list(self.claimed),
        }

    def scoreboard(self) -> dict:
        return scoreboard("1–20", "weak-hand claim")

    def handover_patch(self) -> dict:
        # Only called after is_over — every seat has claimed an int.
        assert self.is_over
        numbers: list[int] = []
        for x in self.claimed:
            assert x is not None
            numbers.append(int(x))
        return {"numbers": numbers}

    def on_dart(self, seat: int, t: Throw) -> list[GameEvent]:
        if t.ring in ("single", "double", "triple") and t.sector is not None:
            sec = int(t.sector)
            if 1 <= sec <= 20 and sec not in self.claimed:
                self.claimed[seat] = sec
        return []

    def resolve_round(self, round_darts: dict[int, Throw]) -> tuple[list[int], str | None]:
        next_in_play = [i for i in self.in_play if self.claimed[i] is None]
        if not next_in_play:
            self._over = True
            return [], None
        reasons = [self._rethrow_why(i, round_darts[i]) for i in next_in_play]
        return next_in_play, "; ".join(reasons)

    def _rethrow_why(self, seat: int, t: Throw) -> str:
        name = self.players[seat]
        if t.ring in ("bull", "25"):
            return "%s hit Bull (only 1–20 counts) — re-throw" % name
        if (
            t.ring in ("single", "double", "triple")
            and t.sector is not None
            and 1 <= int(t.sector) <= 20
        ):
            sec = int(t.sector)
            try:
                owner = self.players[self.claimed.index(sec)]
            except ValueError:
                owner = "?"
            return "%s hit %d (already %s’s) — re-throw" % (name, sec, owner)
        return "%s missed the board — re-throw" % name

    def state(self) -> dict:
        s = self.state_envelope()
        s["claimed"] = list(self.claimed)
        return s
