"""Count-Up / High-Score: N rounds x 3 darts, sum the points. Highest total wins.

The simplest, most leaderboard-friendly game. No targets, no bust.
"""
from __future__ import annotations

from typing import ClassVar

from trainer.games.base import DARTS_PER_VISIT, GameEvent, MetricKind, points, scoreboard, Throw


class CountUp:
    """Count-Up: N rounds of 3 darts, sum all points; no targets, no bust (higher better)."""

    name = "count_up"
    metric_kind: ClassVar[MetricKind] = "higher_better"

    def __init__(self, rounds: int):
        self.rounds = rounds
        self.total_darts = rounds * DARTS_PER_VISIT
        self.score = 0
        self.darts_thrown = 0
        self.visit_score = 0
        self._visit_round = 1                     # round label holds until the pull

    @classmethod
    def init(cls, config: dict) -> "CountUp":
        return cls(rounds=int(config.get("rounds", 8)))

    def throw_context(self) -> dict:
        """PRE-apply stats context."""
        return {"visit_score_so_far": self.visit_score, "round": self.live_round}

    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if self.is_over:
            return []
        if self.darts_thrown > 0 and self.darts_thrown % DARTS_PER_VISIT == 0:
            self.catch_up_display()
        gained = points(t.score)
        self.score += gained
        self.visit_score += gained
        self.darts_thrown += 1
        evs = [GameEvent("score_update", {"dart": t.score, "dart_points": gained,
                                          "score": self.score})]
        if self.darts_thrown % DARTS_PER_VISIT == 0 and not self.is_over:
            evs.append(GameEvent("round_complete", {"round": self.live_round, "score": self.score}))
        if self.is_over:
            evs.append(GameEvent("game_over", {"score": self.score, "metric": self.metric}))
        if self.darts_thrown % DARTS_PER_VISIT == 0:
            self.visit_score = 0
        return evs

    def new_visit(self) -> None:
        """The pull. Count-Up closes the visit on the 3rd dart, so this only catches the
        display up — the round label must not jump while the darts are still in."""
        self.catch_up_display()

    def catch_up_display(self) -> None:
        self._visit_round = self.live_round

    @property
    def live_round(self) -> int:
        if self.is_over:
            return self.rounds
        n = self.darts_thrown
        if n > 0 and n % DARTS_PER_VISIT == 0:
            return min(self.rounds, n // DARTS_PER_VISIT + 1)
        return min(self.rounds, max(1, n // DARTS_PER_VISIT + 1) if n else 1)

    @property
    def round(self) -> int:
        return min(self._visit_round, self.rounds)

    @property
    def current_target(self):
        return None

    @property
    def is_over(self) -> bool:
        return self.darts_thrown >= self.total_darts

    @property
    def metric(self) -> float:
        return float(self.score)

    @property
    def three_dart_avg(self) -> float:
        return round(self.score / self.darts_thrown * 3, 1) if self.darts_thrown else 0.0

    def scoreboard(self) -> dict:
        """Points piled up — the number is the game. Round lives in the status bar."""
        return scoreboard(self.score)

    def state(self) -> dict:
        return {
            "game": self.name,
            "score": self.score,
            "round": self.round,
            "rounds": self.rounds,
            "darts_thrown": self.darts_thrown,
            "three_dart_avg": self.three_dart_avg,
            "target": None,
            "is_over": self.is_over,
        }
