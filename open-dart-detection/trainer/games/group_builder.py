"""Group Builder: aim at the 20 bed, 3 darts a round, build the tightest group you can. Spread =
the max distance (mm) between any two darts in a round; your score is your BEST (lowest) round
spread (lower better). A CV-only drill — impossible to measure in a manual app.
"""
from __future__ import annotations

from typing import ClassVar

import math

from trainer.games.base import DARTS_PER_VISIT, GameEvent, MetricKind, scoreboard, target_label, Throw


class GroupBuilder:
    """CV-only grouping drill: 3 darts/round at one segment; score = best (tightest) round spread
    in mm (lower better)."""

    name = "group_builder"
    metric_kind: ClassVar[MetricKind] = "lower_better"
    target_ring = "segment"          # aim at the whole 20 segment

    def __init__(self, rounds: int = 5, target: int = 20):
        self.rounds = max(1, int(rounds))
        t = int(target)
        if not 1 <= t <= 20:
            raise ValueError("target: 1-20, got %d" % t)
        self.target = t
        # Standard board (target=20, rounds=5) keeps "group_builder"; another target or round
        # count gets its own leaderboard key so runs never pool across configs.
        if self.target == 20 and self.rounds == 5:
            self.board_key = "group_builder"
        elif self.rounds == 5:
            self.board_key = "group_builder_%d" % self.target
        elif self.target == 20:
            self.board_key = "group_builder_%dr" % self.rounds
        else:
            self.board_key = "group_builder_%d_%dr" % (self.target, self.rounds)
        self.round_idx = 0
        self.dart_in_round = 0
        self.pts: list = []          # this round's (x, y) contacts
        self.best: float | None = None
        self.darts = 0
        self._visit_round = 1                     # round label holds until the pull

    @classmethod
    def init(cls, config: dict) -> "GroupBuilder":
        return cls(rounds=int(config.get("rounds", 5)), target=int(config.get("target", 20)))

    @staticmethod
    def _spread(pts) -> float:
        return max((math.hypot(a[0] - b[0], a[1] - b[1])
                    for i, a in enumerate(pts) for b in pts[i + 1:]), default=0.0)

    def throw_context(self) -> dict:
        """PRE-apply stats context: the group this dart must join."""
        spread = round(self._spread(self.pts), 1) if len(self.pts) >= 2 else None
        return {"target": self.current_target, "target_ring": "segment",
                "spread_so_far_mm": spread, "dart_in_round": self.dart_in_round}

    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if self.is_over:
            return []
        if self.dart_in_round == 0 and self._visit_round != self.live_round:
            self.catch_up_display()
        self.darts += 1
        self.dart_in_round += 1
        if t.x is not None and t.y is not None:
            self.pts.append((t.x, t.y))
        # Per-dart verdict — the feedback framework's contract for target games
        # (conformance suite): kept the dart in the target segment, any ring.
        hit = (t.sector == self.current_target
               and t.ring in ("single", "double", "triple"))
        evs = [GameEvent("score_update", {"dart": t.score, "darts": self.darts,
                                          "hit": hit,
                                          "target": self.current_target})]
        if self.dart_in_round >= DARTS_PER_VISIT:
            # Only a full three-dart round is a group of three: a bounce-out leaves two points
            # whose spread would look tighter than any real three-dart group.
            spread = round(self._spread(self.pts), 1) if len(self.pts) == DARTS_PER_VISIT else None
            if spread is not None and (self.best is None or spread < self.best):
                self.best = spread
            evs.append(GameEvent("round_complete", {"spread": spread, "best": self.best}))
            self.round_idx += 1
            self.dart_in_round = 0
            self.pts = []
            if self.is_over:
                evs.append(GameEvent("game_over", {"score": self.metric, "metric": self.metric}))
            else:
                evs.append(GameEvent("target_change", {"target": self.current_target}))
        return evs

    def new_visit(self) -> None:
        """The pull. A full round already closed on the 3rd dart; this catches the display up."""
        self.catch_up_display()

    def catch_up_display(self) -> None:
        self._visit_round = self.live_round

    @property
    def live_round(self) -> int:
        return min(self.round_idx + 1, self.rounds)

    @property
    def round(self) -> int:
        return min(self._visit_round, self.rounds)

    @property
    def current_target(self):
        return self.target if not self.is_over else None

    @property
    def is_over(self) -> bool:
        return self.round_idx >= self.rounds

    @property
    def metric(self) -> float | None:
        return float(self.best) if self.best is not None else None

    def scoreboard(self) -> dict:
        """Scored in millimetres (tightest grouping) — lower is better, so label the unit."""
        st = self.state()
        return scoreboard(st.get("score"), "mm spread", "at %s" % target_label(self.current_target))

    def state(self) -> dict:
        return {
            "game": self.name,
            "score": self.best if self.best is not None else "—",
            "target": self.current_target,
            "round": self.round,
            "rounds": self.rounds,
            "darts": self.darts,
            "is_over": self.is_over,
        }
