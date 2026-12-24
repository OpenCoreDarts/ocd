"""Gotcha — count up to an exact finish; land on an opponent's score and they reset to 0.

2–4 players. Target 301 or 501 (config ``target``). Straight count-up: every dart adds
its face value. Going over the target busts the visit (revert to visit start). Hitting
exactly the target wins. After a scoring dart, if your total equals another player's
(non-zero) total, that player is reset to 0 — Gotcha!
"""
from __future__ import annotations

from typing import ClassVar

from trainer.games.base import GameEvent, MetricKind, points, scoreboard, Throw
from trainer.games.turns import SeatRotation

ALLOWED_TARGETS = (301, 501)


class Gotcha(SeatRotation):
    """Count-up Gotcha with exact finish and opponent-reset on matching scores."""

    name = "gotcha"
    metric_kind: ClassVar[MetricKind] = "lower_better"   # darts to finish
    target_ring = None

    def __init__(self, players: list[str], target: int = 301):
        if not (2 <= len(players) <= 4):
            raise ValueError("gotcha needs 2–4 players")
        # Production targets are 301/501; any positive int is allowed so unit tests can
        # finish a game in a few darts without simulating a full climb.
        if int(target) < 1:
            raise ValueError("gotcha target must be a positive score")
        self.players = list(players)
        self.target = int(target)
        self.scores = [0] * len(self.players)
        self.visit_start = [0] * len(self.players)
        self.darts = [0] * len(self.players)
        self.cur = 0
        self._last_thrower: int | None = None
        self.dart_in_visit = 0
        self._visit_busted = False
        self._winner: int | None = None
        self._over = False
        self._gotcha_victim: str | None = None

    @classmethod
    def init(cls, config: dict) -> "Gotcha":
        # Missing/empty → pad to minimum (registry conformance); an explicit short
        # list still raises in __init__ so unit tests can assert the bound.
        players = list(config.get("players") or [])
        if not players and config.get("player"):
            players = [config["player"]]
        if not players:
            players = ["Player 1", "Player 2"]
        return cls(players=players, target=int(config.get("target", 301)))

    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if self._over:
            return []
        pi = self.cur
        self._last_thrower = pi
        self.darts[pi] += 1
        self.dart_in_visit += 1
        self._gotcha_victim = None
        if self.dart_in_visit == 1:
            self.visit_start[pi] = self.scores[pi]
            self._visit_busted = False

        if self._visit_busted:
            evs = [GameEvent("score_update", {
                "dart": t.score, "player": self.players[pi],
                "score": self.scores[pi], "busted": True, "hit": False,
            })]
            return self._maybe_rotate(evs)

        gained = points(t.score)
        new = self.scores[pi] + gained
        if new > self.target:
            # Bust the visit back to visit_start.
            self.scores[pi] = self.visit_start[pi]
            self._visit_busted = True
            evs = [GameEvent("bust", {
                "player": self.players[pi], "score": self.scores[pi],
                "from": new, "dart": t.score,
            }), GameEvent("score_update", {
                "dart": t.score, "player": self.players[pi],
                "score": self.scores[pi], "busted": True, "hit": False,
            })]
            return self._maybe_rotate(evs)

        self.scores[pi] = new
        victim = None
        if new > 0:
            for j, sc in enumerate(self.scores):
                if j != pi and sc == new:
                    self.scores[j] = 0
                    self.visit_start[j] = 0
                    victim = self.players[j]
                    self._gotcha_victim = victim
                    break

        evs = [GameEvent("score_update", {
            "dart": t.score, "player": self.players[pi],
            "score": self.scores[pi], "dart_points": gained, "hit": gained > 0,
            "gotcha": victim,
        })]
        if victim:
            evs.append(GameEvent("gotcha", {
                "by": self.players[pi], "victim": victim, "score": new,
            }))

        if new == self.target:
            self._winner = pi
            self._over = True
            evs.append(GameEvent("game_over", {
                "winner": self.players[pi], "won": True,
                "score": self.darts[pi], "metric": self.metric,
                "target": self.target,
            }))
            return evs
        return self._maybe_rotate(evs)

    def _on_visit_end(self) -> None:
        self._visit_busted = False          # a bust kills the rest of ITS visit only

    @property
    def current_target(self):
        return None

    @property
    def is_over(self) -> bool:
        return self._over

    @property
    def metric(self) -> float:
        i = self._winner if self._winner is not None else self.cur
        return float(self.darts[i])

    def player_metric(self, i: int) -> float:
        return float(self.darts[i])

    def throw_context(self) -> dict:
        if self._over:
            return {}
        return {
            "thrower": self.players[self.cur],
            "score": self.scores[self.cur],
            "target": self.target,
            "dart_in_visit": self.dart_in_visit,
        }

    def scoreboard(self) -> dict:
        i = self.display_current if not self._over else (self._winner or 0)
        if self._over:
            return scoreboard(self.scores[self._winner or 0], "final",
                              "%s wins" % self.players[self._winner or 0])
        parts = [self.players[self.cur], "to %d" % self.target]
        if self._gotcha_victim:
            parts.append("GOTCHA %s" % self._gotcha_victim)
        return scoreboard(self.scores[i], *parts)

    def standings(self):
        rows = []
        for i, p in enumerate(self.players):
            rows.append({"player": p, "metric": float(self.scores[i]),
                         "label": str(self.scores[i])})
        rows.sort(key=lambda r: r["metric"], reverse=True)
        for rank, r in enumerate(rows, 1):
            r["rank"] = rank
        return rows

    def player_view(self, i: int) -> dict:
        return {
            "player": self.players[i],
            "score": self.scores[i],
            "darts": self.darts[i],
            "round": self.player_round(i),
            "scoreboard": scoreboard(self.scores[i], "to %d" % self.target),
        }

    def state(self) -> dict:
        return {
            "game": self.name,
            "multiplayer": True,
            "players": list(self.players),
            "target": self.target,
            "scores": list(self.scores),
            "current": self.cur,
            "current_player": self.current_player,
            "display_current": self.display_current,
            "display_current_player": self.display_current_player,
            "per_player": [self.player_view(i) for i in range(len(self.players))],
            "standings": self.standings(),
            "dart_in_visit": self.dart_in_visit,
            "darts": self.darts[self.display_current],
            "round": self.round,
            "winner": (self.players[self._winner] if self._winner is not None else None),
            "score": self.scores[self.display_current if not self._over else (self._winner or 0)],
            "is_over": self._over,
            "gotcha": self._gotcha_victim,
        }
