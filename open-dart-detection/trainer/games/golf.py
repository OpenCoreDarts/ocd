"""Golf — classic pub push-your-luck dart golf.

Hole ``h`` targets sector ``h``. Last dart on the hole counts; an early pull banks
the tentative stroke. Doubles are hole-in-one (1); anything off the sector is 5.
1–4 players: solo or ``MultiPlayer`` accumulate (lowest total wins) — never a
shared-state party game.
"""
from __future__ import annotations

from typing import ClassVar

from trainer.games.base import DARTS_PER_VISIT, GameEvent, MetricKind, scoreboard, Throw
from trainer.games.board_coords import is_inner_single


class Golf:
    """9 or 18 holes; metric = total strokes (lower better)."""

    name = "golf"
    metric_kind: ClassVar[MetricKind] = "lower_better"
    target_ring = None  # light the whole sector

    def __init__(self, holes: int = 9):
        n = int(holes)
        if n < 1 or n > 18:
            raise ValueError("holes must be 1..18, got %r" % holes)
        self.holes = n
        self.hole = 1                          # 1..holes; game over when hole > holes
        self.hole_scores: list[int] = []
        self.total = 0
        self._current_hole_score: int | None = None
        self.darts_in_hole = 0
        self.darts_thrown = 0
        self._over = False
        self._visit_hole = 1                      # hole / highlight hold until the pull

    @classmethod
    def init(cls, config: dict) -> "Golf":
        raw = (config or {}).get("holes", 9)
        return cls(holes=int(raw) if raw is not None else 9)

    def _stroke(self, t: Throw) -> int:
        """Strokes for one dart on the current hole (always 1..5)."""
        h = self.hole
        if t.sector == h and t.ring == "double":
            return 1
        if t.sector == h and t.ring == "triple":
            return 2
        if t.sector == h and is_inner_single(t):
            return 3
        if t.sector == h and t.ring == "single":
            return 4
        return 5

    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if self._over:
            return []
        if self.darts_in_hole == 0 and self._visit_hole != self.hole:
            self.catch_up_display()               # a dart without a pull still starts the next hole
        self.darts_thrown += 1
        self.darts_in_hole += 1
        stroke = self._stroke(t)
        self._current_hole_score = stroke
        evs = [GameEvent("score_update", {
            "dart": t.score, "stroke": stroke, "this_hole": stroke,
            "total": self.total, "hole": self.hole, "hit": stroke < 5,
        })]
        if self.darts_in_hole >= DARTS_PER_VISIT:
            evs.extend(self._bank_hole())
        return evs

    def _bank_hole(self) -> list[GameEvent]:
        """Commit the tentative hole score and advance (or finish)."""
        score = self._current_hole_score if self._current_hole_score is not None else 5
        self.hole_scores.append(score)
        self.total += score
        self.darts_in_hole = 0
        self._current_hole_score = None
        self.hole += 1
        evs: list[GameEvent] = [GameEvent("round_complete", {
            "hole": self.hole - 1, "strokes": score, "total": self.total,
        })]
        if self.hole > self.holes:
            self._over = True
            evs.append(GameEvent("game_over", {
                "score": self.total, "metric": self.metric,
                "holes": self.holes, "hole_scores": list(self.hole_scores),
            }))
        else:
            evs.append(GameEvent("target_change", {"target": self.current_target}))
        return evs

    def new_visit(self) -> None:
        """Early pull banks the hole; empty pull does not skip."""
        if self._over:
            return
        if self.darts_in_hole > 0:
            self._bank_hole()
        self.catch_up_display()

    def catch_up_display(self) -> None:
        self._visit_hole = min(self.hole, self.holes)

    def throw_context(self) -> dict:
        if self._over:
            return {}
        return {
            "target": self.current_target,
            "target_ring": self.target_ring,
            "hole": self.hole,
            "this_hole": self._current_hole_score,
            "darts_in_hole": self.darts_in_hole,
        }

    def plan(self, darts_left: int) -> list[str]:
        if self._over or darts_left <= 0:
            return []
        return [str(self.display_target)] * darts_left

    @property
    def current_target(self):
        return None if self._over else self.hole

    @property
    def display_target(self):
        return None if self._over else self._visit_hole

    @property
    def live_round(self) -> int:
        return min(self.hole, self.holes)

    @property
    def round(self) -> int:
        return min(self._visit_hole, self.holes)

    @property
    def is_over(self) -> bool:
        return self._over

    @property
    def metric(self) -> float:
        return float(self.total)

    def scoreboard(self) -> dict:
        if self._over:
            return scoreboard(self.total, "final · %d holes" % self.holes)
        cur = self._current_hole_score
        info = ("Hole-in-one (1)! Pull to bank" if cur == 1
                else ("this hole: %d" % cur if cur is not None else "aim %d" % self.hole))
        return scoreboard(self.total, "hole %d/%d" % (self.round, self.holes), info=info)

    def state(self) -> dict:
        return {
            "game": self.name,
            "hole": min(self.hole, self.holes),
            "round": self.round,
            "holes": self.holes,
            "rounds": self.holes,
            "total": self.total,
            "hole_scores": list(self.hole_scores),
            "this_hole": self._current_hole_score,
            "darts_in_hole": self.darts_in_hole,
            "darts_thrown": self.darts_thrown,
            "target": self.current_target,
            "is_over": self._over,
        }
