"""Checkout 121: progressive finishing practice. You get a checkout (starts at 41) and up to 3
darts to take it out on a double; finishing bumps the target +1, a miss holds it. Score =
checkouts completed over the session (higher better). The remaining counts down each visit.
"""
from __future__ import annotations

from typing import ClassVar

from trainer.games.base import DARTS_PER_VISIT, GameEvent, is_double_out, MetricKind, points, scoreboard, Throw
from trainer.games.finish import checkout_route
from trainer.games.intent import at_double, double_target, intent_rule


class Checkout:
    """Progressive double-out finishing: take out a checkout (3 darts), success bumps the target +1;
    score = checkouts completed (higher better).

    Pressure (`pressure=True`, solo only): a failed attempt (a third-dart
    miss, a bust, or a pull mid-attempt) sends the number back to `start`. `restarts` counts the
    failures that lost ground (a miss AT the start loses nothing); `streak` is the climb since the
    last one and `best_streak` the longest. Rules change, so a pressure run never posts to the
    leaderboard (trainer/pipeline/score.py)."""

    name = "checkout"
    metric_kind: ClassVar[MetricKind] = "higher_better"
    target_ring = None

    def __init__(self, start: int = 41, rounds: int = 20, pressure: bool = False):
        self.pressure = bool(pressure)
        self.checkout_style = "d20"
        self.restarts = 0
        self.streak = 0
        self.best_streak = 0
        self.start = start
        self.current = start
        self.rounds = rounds
        self.round_idx = 0
        self.remaining = start
        self.dart_in_visit = 0
        self.checkouts = 0
        self.highest = 0
        self.darts = 0
        # DISPLAY ONLY — the attempt that just ended, until the pull: the number it was on and
        # what it left (0 on a finish, None on a bust: 501 reverts the visit), and 501's
        # countdown for the whole family.
        self.settled_from: int | None = None
        self.settled_left: int | None = None
        self.settled_made = False
        # DISPLAY ONLY — round / highlight / route held until the pull.
        # round_idx still advances on the 3rd dart so scoring and game-over stay live.
        self._visit_round = 1
        self._visit_target = start

    @classmethod
    def init(cls, config: dict) -> "Checkout":
        return cls(start=int(config.get("start", 41)), rounds=int(config.get("rounds", 20)),
                   pressure=bool(config.get("pressure", False)))

    def _settle_pressure(self, made: bool) -> None:
        """Pressure only: a made attempt extends the streak; a failed one resets the number."""
        if not self.pressure:
            return
        if made:
            self.streak += 1
            self.best_streak = max(self.best_streak, self.streak)
            return
        if self.current != self.start:
            self.restarts += 1
            self.current = self.start
        self.streak = 0

    def _advance(self, evs: list, made: bool):
        if made:
            self.checkouts += 1
            self.highest = max(self.highest, self.current)
            self.current += 1                       # progressive: harder next
        self._settle_pressure(made)
        self.round_idx += 1
        self.dart_in_visit = 0
        self.remaining = self.current
        if self.is_over:
            evs.append(GameEvent("game_over", {"score": self.checkouts, "metric": self.metric,
                                               "highest": self.highest}))
        else:
            evs.append(GameEvent("target_change", {"target": self.current}))

    def throw_context(self) -> dict:
        """PRE-apply stats context: the checkout being attempted and the way out of it.
        Same intent machinery as x01 — this mode IS finishing practice."""
        darts_left = DARTS_PER_VISIT - self.dart_in_visit
        dbl = at_double(self.remaining)
        return {"checkout_number": self.current, "remaining_before": self.remaining,
                "darts_left": darts_left,
                "route": checkout_route(self.remaining, darts_left,
                                        style=getattr(self, "checkout_style", "d20")) or [],
                "intent_rule": intent_rule(self.remaining, darts_left, True,
                                           style=getattr(self, "checkout_style", "d20")),
                "at_double": dbl,
                "double_target": double_target(self.remaining) if dbl else None}

    def apply_throw(self, t: Throw) -> list[GameEvent]:
        self.settled_from = None              # a dart of the next attempt: the old one is done
        self.settled_left = None
        self.settled_made = False
        self._release_display()               # a dart without a pull still starts the next attempt
        attempted, before = self.current, self.remaining
        evs = self._throw(t)
        for e in evs:
            if e.type == "bust":
                # Live bust remainder until the pull: -10, 1, or 0 on a non-double.
                self.settled_from = attempted
                self.settled_left = before - points(t.score)
                self.settled_made = False
            elif e.type == "round_complete":
                self.settled_from = attempted
                made = bool(e.payload.get("made"))
                self.settled_left = 0 if made else before - points(t.score)
                self.settled_made = made
        return evs

    def _style(self) -> str:
        return getattr(self, "checkout_style", "d20")

    def _dart_on_track(self, t: Throw, new: int, *, finished: bool, bust: bool) -> bool:
        """LED verdict for a checkout dart. `hit` stays unset: the target is the
        remaining number, not a segment. A finish is on track. A bust, a miss, or
        a dart that leaves no checkout with the darts left is not. A setup dart
        is on track when it is the route's next dart or still leaves a finish."""
        if finished:
            return True
        if bust or t.ring == "miss" or points(t.score) == 0:
            return False
        darts_before = DARTS_PER_VISIT - self.dart_in_visit + 1
        route = checkout_route(self.remaining, darts_before, style=self._style()) or []
        if route and t.score == route[0]:
            return True
        darts_after = DARTS_PER_VISIT - self.dart_in_visit
        return bool(new >= 2 and darts_after > 0
                    and checkout_route(new, darts_after, style=self._style()))

    def _throw(self, t: Throw) -> list[GameEvent]:
        if self.is_over:
            return []
        self.darts += 1
        self.dart_in_visit += 1
        new = self.remaining - points(t.score)
        finished = new == 0 and is_double_out(t)
        bust = (not finished) and (new < 0 or new == 1 or new == 0)
        on_track = self._dart_on_track(t, new, finished=finished, bust=bust)
        if finished:                                        # checked out!
            self.remaining = 0
            evs = [GameEvent("score_update", {"dart": t.score, "remaining": 0,
                                              "score": self.checkouts + 1,
                                              "on_track": True}),
                   GameEvent("round_complete", {"checkout": self.current, "made": True})]
            self._advance(evs, True)
            return evs
        if bust or self.dart_in_visit >= DARTS_PER_VISIT:  # turn over without a finish
            # Keep the original bust / round_complete payloads as the first
            # remaining_after source; on_track rides on that same event.
            evs = [GameEvent("bust" if bust else "round_complete",
                             {"made": False, "checkout": self.current,
                              "on_track": on_track})]
            self._advance(evs, False)
            return evs
        self.remaining = new
        return [GameEvent("score_update", {"dart": t.score, "remaining": self.remaining,
                                           "score": self.checkouts,
                                           "on_track": on_track})]

    def new_visit(self) -> None:
        """Pull mid-attempt -> that checkout attempt is over (not made), move to the next.
        Idempotent: a no-op if the 3-dart end / a finish already advanced the round."""
        self.settled_from = None
        self.settled_left = None
        self.settled_made = False
        if self.dart_in_visit > 0:
            self._settle_pressure(False)
            self.round_idx += 1
            self.dart_in_visit = 0
            self.remaining = self.current
        self._release_display()

    def catch_up_display(self) -> None:
        """Resume/replay: the visit is already closed, so this only releases the hold."""
        self._release_display()

    def _release_display(self) -> None:
        self._visit_round = self.live_round
        self._visit_target = None if self.is_over else self.current

    def plan(self, darts_left: int) -> list:
        """The finishing ROUTE for what's left — feeds the shaded dart slots. Without this the engine's
        generic fallback treats the checkout NUMBER as a target and shows "S41 · S41 · S41" (not even a
        real dart); finishing practice needs the actual way out, recomputed from what's still on."""
        if self.is_over:
            return []
        # Attempt just ended: the next number's route waits for the pull.
        if self.settled_from is not None:
            return []
        # checkout_route, NOT visit_suggestion: this family has no next visit to leave for.
        # A failed attempt RESETS the number (Checkout moves on, Finishing 50 decrements), so a
        # "leave 60 for next time" is advice to abandon the drill for a state that never exists.
        # Blank slots are the honest answer once the attempt is unwinnable.
        return checkout_route(self.remaining, darts_left,
                              style=getattr(self, "checkout_style", "d20")) or []

    def no_out(self) -> bool:
        """Mid-attempt with darts left but no way out of what remains (43 with one dart: no single
        dart finishes an odd number on a double). Not a bust — the darts may still be thrown — so
        the empty slots say "no out" instead of a bare dash."""
        darts_left = DARTS_PER_VISIT - self.dart_in_visit
        return (not self.is_over and 0 < self.dart_in_visit < DARTS_PER_VISIT
                and not checkout_route(self.remaining, darts_left,
                                       style=getattr(self, "checkout_style", "d20")))

    @property
    def current_target(self):
        return self.current if not self.is_over else None

    @property
    def display_target(self):
        """The checkout being attempted — held until the pull so it does not jump on settle."""
        return None if self.is_over else self._visit_target

    @property
    def live_round(self) -> int:
        return min(self.round_idx + 1, self.rounds)

    @property
    def round(self) -> int:
        """Round the UI paints — held until the pull."""
        return min(self._visit_round, self.rounds)

    @property
    def is_over(self) -> bool:
        return self.round_idx >= self.rounds

    @property
    def metric(self) -> float:
        return float(self.checkouts)

    def _big_number(self):
        """Live remaining of this visit: what is left after every dart, held
        until the pull. A finish reads 0; a bust reads the live remainder (-10, 1, or 0 on a
        non-double); a third-dart miss reads what was left."""
        if self.settled_from is not None:
            return self.settled_from if self.settled_left is None else self.settled_left
        return self.remaining

    def _remainder_tone(self) -> str | None:
        """Ink for the big number: green on a checkout, red when this visit cannot finish.

        Uses the same `checkout_route` as the slots / `no_out()`, so a blank "no out" and a
        red remainder never disagree. X01 does not use this — an unfinishable remainder
        mid-game is normal there."""
        if self.settled_from is not None:
            return "ok" if self.settled_made else "danger"
        if self.is_over or self.dart_in_visit <= 0:
            return None
        darts_left = DARTS_PER_VISIT - self.dart_in_visit
        if darts_left <= 0:
            return "danger"
        if not checkout_route(self.remaining, darts_left,
                              style=getattr(self, "checkout_style", "d20")):
            return "danger"
        return None

    def _attempt_line(self):
        """'next N' until the pull, 'out N' while what is left is not the number itself."""
        if self.is_over:
            return None
        if self.settled_from is not None:
            return "next %d" % self.current
        return "out %d" % self.current if self.remaining != self.current else None

    def scoreboard(self) -> dict:
        """Big number = the countdown, as in 501. The game's score (checkouts made) is the line
        under it, in every phase; the checkout being attempted leads that line once the big number
        is no longer it (the 42 must be readable, not only the route)."""
        # Pressure: the climb since the last reset is what is at stake (the label still counts made)
        tail = ("streak %d" % self.streak) if self.pressure else ("%d made" % self.checkouts)
        info = " · ".join(x for x in (self._attempt_line(), tail) if x)
        sb = scoreboard(self._big_number(),
                        "%d checkout%s" % (self.checkouts, "" if self.checkouts == 1 else "s"),
                        "round %s/%s" % (self.round, self.rounds),
                        info=info, tone=self._remainder_tone())
        if self.no_out():
            sb["empty_note"] = "no out"
        return sb

    def state(self) -> dict:
        out = {
            "game": self.name,
            "score": self.remaining,                # the countdown (what you must finish)
            "checkouts": self.checkouts,
            "checkout": self.current,
            "target": self.current if not self.is_over else None,
            "round": self.round,
            "rounds": self.rounds,
            "highest": self.highest,
            "darts": self.darts,
            "is_over": self.is_over,
        }
        if self.pressure:                           # only then: a plain game's state is unchanged
            out.update(pressure=True, start=self.start, restarts=self.restarts, streak=self.streak,
                       best_streak=self.best_streak)
        return out
