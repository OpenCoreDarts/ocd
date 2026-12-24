"""Treble 20: a focused accuracy benchmark — N darts at T20, score = trebles hit (higher better).
A repeatable baseline you can re-run weekly to track scoring accuracy (the report's DDV-style test).
"""
from __future__ import annotations

from typing import ClassVar

from trainer.games.base import (DARTS_PER_VISIT, GameEvent, MetricKind, scoreboard,
                                started_round, target_label, Throw)


class TrebleTest:
    """Accuracy benchmark: N darts at T20; score = trebles hit (higher better)."""

    name = "treble20"
    metric_kind: ClassVar[MetricKind] = "higher_better"
    target_ring = "triple"           # highlight the treble of the target

    def __init__(self, darts: int = 30, target: int = 20):
        self.total = max(1, int(darts))
        t = int(target)
        if not 1 <= t <= 20:
            raise ValueError("target: 1-20, got %d" % t)
        self.target = t
        # Standard board (T20, 30 darts) keeps "treble20"; another target or dart count gets its
        # own board key so non-T20 practice runs never post to the Treble 20 leaderboard.
        if self.target == 20 and self.total == 30:
            self.board_key = "treble20"
        elif self.total == 30:
            self.board_key = "treble20_t%d" % self.target
        elif self.target == 20:
            self.board_key = "treble20_%dd" % self.total
        else:
            self.board_key = "treble20_t%d_%dd" % (self.target, self.total)
        self.darts = 0
        self.hits = 0
        self._visit_round = 1                     # visit round holds until the pull

    @classmethod
    def init(cls, config: dict) -> "TrebleTest":
        return cls(darts=int(config.get("darts", 30)), target=int(config.get("target", 20)))

    def throw_context(self) -> dict:
        """PRE-apply stats context. The target never changes; darts_thrown
        orders the miss-distribution over the session."""
        return {"target": self.target, "target_ring": "triple", "darts_thrown": self.darts}

    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if self.is_over:
            return []
        if self.darts > 0 and self.darts % DARTS_PER_VISIT == 0:
            self.catch_up_display()
        self.darts += 1
        hit = t.sector == self.target and t.ring == "triple"
        if hit:
            self.hits += 1
        evs = [GameEvent("score_update", {"dart": t.score, "hit": hit, "score": self.hits,
                                          "target": self.current_target})]
        if self.is_over:
            evs.append(GameEvent("game_over", {"score": self.hits, "metric": self.metric,
                                               "darts": self.darts}))
        return evs

    def new_visit(self) -> None:
        self.catch_up_display()

    def catch_up_display(self) -> None:
        self._visit_round = self.live_round

    @property
    def live_round(self) -> int:
        n = self.darts
        total_rounds = max(1, (self.total + DARTS_PER_VISIT - 1) // DARTS_PER_VISIT) if self.total else 1
        if self.is_over:
            return total_rounds
        if n > 0 and n % DARTS_PER_VISIT == 0:
            return min(total_rounds, n // DARTS_PER_VISIT + 1)
        return min(total_rounds, started_round(n))

    @property
    def round(self) -> int:
        if self.is_over:
            return self.live_round
        return self._visit_round

    @property
    def current_target(self):
        return self.target if not self.is_over else None

    @property
    def is_over(self) -> bool:
        return self.darts >= self.total

    @property
    def metric(self) -> float:
        return float(self.hits)

    def scoreboard(self) -> dict:
        st = self.state()
        return scoreboard(st.get("score"), "score",
                          "at %s" % target_label(self.current_target, "triple"),
                          st.get("hit_pct") is not None and "%s%% hit" % st.get("hit_pct") or None)

    def state(self) -> dict:
        return {
            "game": self.name,
            "score": self.hits,
            "target": self.current_target,
            "round": self.round,
            "rounds": max(1, (self.total + 2) // 3),
            "darts": self.darts,
            "hit_pct": round(100 * self.hits / self.darts, 1) if self.darts else 0,
            "is_over": self.is_over,
        }


class TrebleUntil(TrebleTest):
    """Treble 20 until you've hit it N times (repeat one treble until it has been hit N times). Score = darts needed — LOWER better, which is why
    it is its own mode and its own board: a darts row under `treble20` (hits, higher better)
    would corrupt that leaderboard on every rig and on central."""

    name = "treble20_until"
    metric_kind: ClassVar[MetricKind] = "lower_better"
    board_key = "treble20_until"

    def __init__(self, hits: int = 3, target: int = 20):
        t = int(target)
        if not 1 <= t <= 20:
            raise ValueError("target: 1-20, got %d" % t)
        self.total = 0
        self.target = t
        self.darts = 0
        self.hits = 0
        self._visit_round = 1
        self.goal = max(1, int(hits))
        self.board_key = "treble20_until" if self.target == 20 else "treble20_until_t%d" % self.target

    @classmethod
    def init(cls, config: dict) -> "TrebleUntil":
        return cls(hits=int(config.get("hits", 3)), target=int(config.get("target", 20)))

    def throw_context(self) -> dict:
        ctx = super().throw_context()
        ctx["goal_hits"] = self.goal
        return ctx

    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if self.is_over:
            return []
        if self.darts > 0 and self.darts % DARTS_PER_VISIT == 0:
            self.catch_up_display()
        self.darts += 1
        hit = t.sector == self.target and t.ring == "triple"
        if hit:
            self.hits += 1
        evs = [GameEvent("score_update", {"dart": t.score, "hit": hit, "score": self.hits,
                                          "target": self.current_target})]
        if self.is_over:
            evs.append(GameEvent("game_over", {"score": self.darts, "metric": self.metric,
                                               "darts": self.darts, "hits": self.hits}))
        return evs

    @property
    def is_over(self) -> bool:
        return self.hits >= self.goal

    @property
    def live_round(self) -> int:
        n = self.darts
        if n > 0 and n % DARTS_PER_VISIT == 0 and not self.is_over:
            return n // DARTS_PER_VISIT + 1
        return started_round(n)

    @property
    def round(self) -> int:
        if self.is_over:
            return started_round(self.darts)
        return self._visit_round

    @property
    def metric(self) -> float:
        return float(self.darts)

    def scoreboard(self) -> dict:
        return scoreboard(self.hits, "of %d" % self.goal,
                          "at %s" % target_label(self.current_target or self.target, "triple"),
                          info="%d dart%s" % (self.darts, "" if self.darts == 1 else "s"))

    def state(self) -> dict:
        return {
            "game": self.name,
            "score": self.hits,
            "goal": self.goal,
            "target": self.current_target,
            "round": self.round,
            "rounds": None,
            "darts": self.darts,
            "hit_pct": round(100 * self.hits / self.darts, 1) if self.darts else 0,
            "is_over": self.is_over,
        }
