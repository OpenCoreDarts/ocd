"""High Score 3 (HS3): N visits of 3 darts at the scoring zone; your score is your BEST single
visit. A short scoring-power drill under self-made pressure (higher better)."""
from __future__ import annotations

from typing import ClassVar

from trainer.games.base import DARTS_PER_VISIT, GameEvent, MetricKind, points, scoreboard, Throw


class HighScore3:
    """N visits of 3 darts at the scoring zone; score = best single visit (higher better)."""

    name = "hs3"
    metric_kind: ClassVar[MetricKind] = "higher_better"
    target_ring = None               # whole board, go for the big numbers

    def __init__(self, visits: int = 9):
        self.total = visits
        self.visit_idx = 0
        self.dart_in_visit = 0
        self.visit_score = 0
        self.best = 0
        self.darts = 0
        self._visit_round = 1                     # round label holds until the pull

    @classmethod
    def init(cls, config: dict) -> "HighScore3":
        return cls(visits=int(config.get("visits", 9)))

    def throw_context(self) -> dict:
        """PRE-apply stats context."""
        return {"visit_score_so_far": self.visit_score, "dart_in_visit": self.dart_in_visit}

    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if self.is_over:
            return []
        if self.dart_in_visit == 0 and self._visit_round != self.live_round:
            self.catch_up_display()
        self.darts += 1
        self.dart_in_visit += 1
        self.visit_score += points(t.score)
        evs = [GameEvent("score_update", {"dart": t.score, "visit_score": self.visit_score,
                                          "best": self.best})]
        if self.dart_in_visit >= DARTS_PER_VISIT:
            self.best = max(self.best, self.visit_score)
            evs.append(GameEvent("round_complete", {"visit_score": self.visit_score, "best": self.best}))
            self.visit_idx += 1
            self.dart_in_visit = 0
            self.visit_score = 0
            if self.is_over:
                evs.append(GameEvent("game_over", {"score": self.best, "metric": self.metric}))
            else:
                evs.append(GameEvent("target_change", {"target": None}))
        return evs

    def new_visit(self) -> None:
        """Pull mid-visit -> finalize the partial visit (it still counts toward best), then advance.
        Idempotent: a no-op if the 3-dart end already closed the visit."""
        if self.dart_in_visit > 0:
            self.best = max(self.best, self.visit_score)
            self.visit_idx += 1
            self.dart_in_visit = 0
            self.visit_score = 0
        self.catch_up_display()

    def catch_up_display(self) -> None:
        self._visit_round = self.live_round

    @property
    def live_round(self) -> int:
        return min(self.visit_idx + 1, self.total)

    @property
    def round(self) -> int:
        return min(self._visit_round, self.total)

    @property
    def current_target(self):
        return None

    @property
    def is_over(self) -> bool:
        return self.visit_idx >= self.total

    @property
    def metric(self) -> float:
        return float(self.best)

    def scoreboard(self) -> dict:
        """The metric is the BEST 3-dart visit, not the running total — say which is which."""
        st = self.state()
        return scoreboard(st.get("score"), "best visit",
                          "round %s/%s" % (st.get("round"), st.get("rounds")))

    def state(self) -> dict:
        return {
            "game": self.name,
            "score": self.best,
            "visit_score": self.visit_score,
            "target": None,
            "round": self.round,
            "rounds": self.total,
            "darts": self.darts,
            "is_over": self.is_over,
        }
