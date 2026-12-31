"""501 (X01): start at 501, subtract each dart, finish EXACTLY on 0 with a double (or bull).
Bust (score < 0, or left on 1, or 0 without a double) reverts the whole visit. Solo training:
the metric is darts-to-finish (lower better); 3-dart average is tracked too.

Bust is visit-scoped so it survives the hands-free 3-darts-per-visit flow: once a visit busts,
the remaining darts in that visit still count as darts thrown but change nothing.
"""
from __future__ import annotations

from typing import Any, ClassVar

from trainer.games.base import DARTS_PER_VISIT, GameEvent, is_double_out, MetricKind, points, scoreboard, Throw
from trainer.games.finish import checkout_route, visit_plan_kind, visit_suggestion
from trainer.games.intent import at_double, double_target, intent_rule


class X01:
    """Solo 501/X01: count down from the start to exactly 0 on a double; bust reverts the visit.
    Metric = darts to finish (lower better)."""

    name = "x01"
    metric_kind: ClassVar[MetricKind] = "lower_better"      # darts to finish — fewer is better
    target_ring = None                # whole board, no single target to highlight

    def __init__(self, start: int = 501, double_out: bool = True, double_in: bool = False):
        self.start = start
        self.double_out = double_out
        self.double_in = bool(double_in)
        self.out = "double" if double_out else "straight"   # enum-ready: "master" reserved
        self.finish: int | None = None
        self.score = start
        self.visit_start = start      # score at visit start (bust reverts to this)
        self.darts = 0
        self.dart_in_visit = 0
        # Visits STARTED (one per visit's first dart). Not darts / 3: a bust on dart 1 or 2 ends
        # the visit short, and the round count under a player read a third of a visit for it.
        self.visits = 0
        self._visit_round = 1                     # round label holds until the pull
        self._visit_busted = False
        self._bust_banner: int | None = None      # score a bust reverted to; shown into the NEXT visit
        self._over = False
        self._won = False
        # Straight-in starts opened. Double-In stays closed until a double or inner bull.
        self.opened = not self.double_in
        # Roster stamps the thrower's style; plan()/intent default to d20 until then.
        self.checkout_style = "d20"

    @classmethod
    def init(cls, config: dict) -> "X01":
        return cls(start=int(config.get("start", 501)),
                   double_out=bool(config.get("double_out", True)),
                   double_in=bool(config.get("double_in", False)))

    def _end_visit(self, evs: list):
        self.dart_in_visit = 0
        self._visit_busted = False
        self.visit_start = self.score
        evs.append(GameEvent("round_complete", {"score": self.score, "darts": self.darts}))

    def new_visit(self) -> None:
        """The server calls this on a takeout/pull, which can come BEFORE 3 darts (e.g. after a
        bust the user just pulls). End the visit cleanly so the next throw scores normally.
        Idempotent: a no-op if the 3-dart end already reset the visit."""
        if self.dart_in_visit > 0:
            self.dart_in_visit = 0
            self._visit_busted = False
            self.visit_start = self.score
        self.catch_up_display()

    def catch_up_display(self) -> None:
        self._visit_round = self.live_round

    @property
    def live_round(self) -> int:
        if self.dart_in_visit == 0 and self.visits > 0 and not self._over:
            return self.visits + 1
        return max(1, self.visits)

    @property
    def round(self) -> int:
        if self._over:
            return max(1, self.visits)
        return self._visit_round

    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if not self.is_over and self.dart_in_visit == 0 and self._visit_round != self.live_round:
            self.catch_up_display()
        evs = self._apply_throw(t)
        # First 9: what stood after dart 9. Dart 9 always ends visit 3, so a
        # bust in it has already put the score back — it counts as nothing, like everywhere else.
        if self.darts == 9 and getattr(self, "_score9", None) is None:
            self._score9 = self.score
        return evs

    def _apply_throw(self, t: Throw) -> list[GameEvent]:
        if self.is_over:
            return []
        self.darts += 1
        self.dart_in_visit += 1
        if self.dart_in_visit == 1:
            self.visits += 1
        end_visit = self.dart_in_visit >= DARTS_PER_VISIT
        if self._visit_busted:                  # turn already dead — count the dart, ignore score
            evs = [GameEvent("score_update", {"dart": t.score, "score": self.score,
                                              "darts": self.darts, "busted": True})]
            if end_visit:
                self._end_visit(evs)
            return evs
        if self.dart_in_visit == 1:
            self._bust_banner = None        # a new visit is underway — the banner did its job
        # Double-In: until a double (D1–D20 or inner bull 50; outer 25 is not a double)
        # opens the player, darts count as thrown and change nothing. No bust before open.
        if self.double_in and not self.opened:
            if not is_double_out(t):
                evs = [GameEvent("score_update", {"dart": t.score, "score": self.score,
                                                  "darts": self.darts, "opened": False})]
                if end_visit:
                    self._end_visit(evs)
                return evs
            self.opened = True
        new = self.score - points(t.score)
        if new == 0 and (not self.double_out or is_double_out(t)):     # checkout!
            finish = self.visit_start                       # points erased in the finishing visit
            self.finish = finish
            self.score = 0
            self._won = True
            self._over = True
            return [GameEvent("score_update", {"dart": t.score, "score": 0, "darts": self.darts}),
                    GameEvent("game_over", {"score": self.darts, "metric": self.metric,
                                            "won": True, "three_dart_avg": self.three_dart_avg,
                                            "finish": finish, "out": self.out})]
        if self.double_out:
            busted = new < 0 or new == 1 or (new == 0 and not is_double_out(t))
        else:
            busted = new < 0        # straight-out: leaving 1 is legal, any exact 0 finished above
        if busted:
            self._visit_busted = True
            # bust banner: survives into the NEXT visit's header so a bust stays visible on the next visit (a mid-checkout bust once reverted with no banner)
            self._bust_banner = self.visit_start
            self.score = self.visit_start
            evs = [GameEvent("bust", {"score": self.score, "darts": self.darts})]
            if end_visit:
                self._end_visit(evs)
            return evs
        self.score = new
        evs = [GameEvent("score_update", {"dart": t.score, "score": self.score, "darts": self.darts})]
        if end_visit:
            self._end_visit(evs)
        return evs

    @property
    def current_target(self):
        return None

    def plan(self, darts_left: int, style: str | None = None) -> list[str]:
        """The way out, for the UI's shaded dart slots. Empty once the visit is dead (a busted visit
        has no way out — suggesting one would be telling you to throw at a dart that cannot score).
        `style`: someone else's checkout style for this player's score (online, the viewer's way
        at the opponent's score); None = this player's own (`checkout_style`)."""
        if self._over or self._visit_busted or not self.double_out:
            return []
        if self.double_in and not self.opened:
            return []
        return visit_suggestion(self.score, darts_left,
                                style=style or getattr(self, "checkout_style", "d20"))

    def plan_kind(self, darts_left: int, style: str | None = None) -> str | None:
        """'checkout' when plan() finishes this visit, 'setup' when it leaves for the next visit
        (bogey >3 darts, or after a missed dart), else None. `style` as in plan()."""
        if self._over or self._visit_busted or not self.double_out:
            return None
        if self.double_in and not self.opened:
            return None
        return visit_plan_kind(self.score, darts_left,
                               style=style or getattr(self, "checkout_style", "d20"))

    def throw_context(self) -> dict:
        """PRE-apply stats context: what this dart was facing when it left the hand. The server calls this BEFORE apply_throw and merges the outcome in after —
        reading current state after apply would describe the NEXT dart, not this one."""
        darts_left = DARTS_PER_VISIT - self.dart_in_visit
        ctx: dict[str, Any] = {"remaining_before": self.score, "visit_start": self.visit_start,
               "visit_busted": self._visit_busted, "darts_left": darts_left,
               "opened": self.opened, "needs_double_in": self.double_in and not self.opened}
        if self._visit_busted or self._over:
            # a dead visit's darts are aimed at nothing — no intent, no at-double attempt
            ctx.update({"route": [], "intent_rule": None,
                        "at_double": False, "double_target": None})
            return ctx
        if self.double_in and not self.opened:
            ctx.update({"route": [], "intent_rule": None,
                        "at_double": True, "double_target": None})
            return ctx
        dbl = self.double_out and at_double(self.score)
        ctx.update({"route": self.plan(darts_left),
                    "intent_rule": intent_rule(self.score, darts_left, self.double_out,
                                               style=getattr(self, "checkout_style", "d20")),
                    "at_double": dbl,
                    "double_target": double_target(self.score) if dbl else None})
        return ctx

    def can_finish(self) -> bool:
        """Can this player still check out with the darts left in THIS visit? A race's last
        round asks it of everyone still to throw, so a race can end when nobody left can still tie. A busted visit is
        dead; double-out needs a real route (no 169, no 180 in 3); straight-out any reachable sum."""
        darts_left = DARTS_PER_VISIT - self.dart_in_visit
        if self._over or self._visit_busted or darts_left <= 0:
            return False
        if self.double_in and not self.opened:
            # One dart opens on a double, which can be the finish itself (40 = D20, 50 = BULL); the
            # rest goes with the darts after it.
            return any(self.score == d or self._goes_out(self.score - d, darts_left - 1)
                       for d in (*range(2, 41, 2), 50))
        return self._goes_out(self.score, darts_left)

    def _goes_out(self, left: int, darts: int) -> bool:
        if left <= 0 or darts <= 0:
            return False
        return checkout_route(left, darts) is not None if self.double_out else left in _straight_sums(darts)

    @property
    def is_over(self) -> bool:
        return self._over

    @property
    def won(self) -> bool:
        """Checked out (not just over): what posts the darts-to-finish and checkout boards."""
        return self._won

    @property
    def metric(self) -> float:
        return float(self.darts)

    @property
    def three_dart_avg(self) -> float:
        return round((self.start - self.score) / self.darts * 3, 1) if self.darts else 0.0

    def leg_totals(self) -> tuple[int, int, int, int]:
        """(points, darts, points in the first nine, darts among the first nine) of this leg, for a
        match's whole-match averages. A leg won in fewer than nine darts gives all of its darts."""
        pts = self.start - self.score
        s9 = getattr(self, "_score9", None)
        return (pts, self.darts, (self.start - s9) if s9 is not None else pts, min(self.darts, 9))

    @property
    def first9(self) -> float | None:
        """The 3-dart average of the first nine darts; None until nine are thrown (before that it
        would only repeat three_dart_avg)."""
        s9 = getattr(self, "_score9", None)
        return None if s9 is None else round((self.start - s9) / 9 * 3, 1)

    def scoreboard(self) -> dict:
        """Remaining. The tablet paints visit/avg as extra number rows — no words."""
        return scoreboard(self.score)

    def state(self) -> dict:
        return {
            "game": self.name,
            "score": self.score,                # remaining (counts down)
            "start": self.start,
            "out": self.out,
            "finish": self.finish,
            "darts": self.darts,
            "round": self.round,
            "target": None,
            "three_dart_avg": self.three_dart_avg,
            "first9": self.first9,
            "checkout": self.score if self.score <= 170 else None,
            "is_over": self.is_over,
            "won": self._won,
            "bust_banner": self._bust_banner,   # score reverted to, else None
            "double_in": self.double_in,
            "opened": self.opened,
            "needs_double_in": self.double_in and not self.opened,
        }


_DART_VALUES = sorted({0, 25, 50} | {m * n for n in range(1, 21) for m in (1, 2, 3)})


def _straight_sums(darts: int) -> frozenset:
    """Every total reachable with up to `darts` darts (straight-out: any last dart finishes)."""
    sums = {0}
    for _ in range(darts):
        sums = {a + v for a in sums for v in _DART_VALUES}
    return frozenset(sums - {0})
