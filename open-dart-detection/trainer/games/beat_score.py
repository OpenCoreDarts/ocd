"""Beat the Score — beat the last visit or lose a life; last player standing wins.

2–4 players, free for all. Everyone starts with ``lives`` lives (3 or 5). A visit's total is the
sum of its darts. The first visit sets the bar. Every later visit must beat the bar strictly:
beat it and your total is the new bar; match it or stay under and you lose a life, and the bar
resets to 0, so the next player sets a fresh one (a visit against a 0 bar can never lose a life).
At 0 lives a player is out and their seat is skipped. The last player with lives wins.

A visit always runs its three darts (beating the bar early does not stop it: a higher total
is a harder bar for the next player) and is judged when it ends: on the third dart, or at the
pull after one or two.
"""
from __future__ import annotations

from typing import ClassVar

from trainer.games.base import DARTS_PER_VISIT, GameEvent, MetricKind, points, scoreboard, Throw
from trainer.games.turns import SeatRotation

ALLOWED_LIVES = (3, 5)


class BeatTheScore(SeatRotation):
    """Beat the previous visit's total, or lose a life."""

    name = "beat_score"
    metric_kind: ClassVar[MetricKind] = "higher_better"   # lives left
    target_ring = None

    def __init__(self, players: list[str], lives: int = 3):
        if not (2 <= len(players) <= 4):
            raise ValueError("beat_score needs 2–4 players")
        if int(lives) not in ALLOWED_LIVES:
            raise ValueError("beat_score lives must be 3 or 5")
        self.players = list(players)
        self.max_lives = int(lives)
        self.lives = [self.max_lives] * len(self.players)
        self.alive = [True] * len(self.players)
        self.darts = [0] * len(self.players)
        self.best_visit = [0] * len(self.players)
        self.bar = 0
        self.bar_holder: int | None = None
        self.visit_total = 0
        self.last_visit_total: int | None = None   # the judged visit's total, shown until the next dart
        self.last_result: str | None = None
        self.out_order: list[int] = []          # seats in the order they were eliminated
        self.cur = 0
        self._last_thrower: int | None = None
        self.dart_in_visit = 0
        self._winner: int | None = None
        self._over = False

    @classmethod
    def init(cls, config: dict) -> "BeatTheScore":
        # Missing/empty → pad to minimum (registry conformance); an explicit short list still
        # raises in __init__ (a solo game is a 400 at /game/new).
        players = list(config.get("players") or [])
        if not players and config.get("player"):
            players = [config["player"]]
        if not players:
            players = ["Player 1", "Player 2"]
        return cls(players=players, lives=int(config.get("lives", 3)))

    # ---- turns ----------------------------------------------------------------------------

    def _next_seat(self, i: int) -> int:
        n = len(self.players)
        for k in range(1, n + 1):
            j = (i + k) % n
            if self.alive[j]:
                return j
        return i

    def _on_visit_end(self) -> None:
        self.visit_total = 0

    def _resolve(self) -> list[GameEvent]:
        """Judge the visit that just ended (seat `cur`). Ends the game when one player is left."""
        pi, total = self.cur, self.visit_total
        self.last_visit_total = total
        self.best_visit[pi] = max(self.best_visit[pi], total)
        evs: list[GameEvent] = []
        if self.bar == 0:
            self.bar, self.bar_holder = total, (pi if total > 0 else None)
            self.last_result = "set the bar: %d" % total if total > 0 else "no bar yet"
            evs.append(GameEvent("bar_set", {"player": self.players[pi], "bar": self.bar}))
        elif total > self.bar:
            self.bar, self.bar_holder = total, pi
            self.last_result = "new bar: %d" % total
            evs.append(GameEvent("bar_set", {"player": self.players[pi], "bar": self.bar, "beat": True}))
        else:
            missed = self.bar
            self.lives[pi] -= 1
            self.bar, self.bar_holder = 0, None
            out = self.lives[pi] <= 0
            if out:
                self.alive[pi] = False
                self.out_order.append(pi)
            self.last_result = ("out" if out else "lost a life") + " — bar reset"
            evs.append(GameEvent("life_lost", {
                "player": self.players[pi], "total": total, "bar": missed,
                "lives": self.lives[pi], "eliminated": out,
            }))
        living = [i for i, a in enumerate(self.alive) if a]
        if len(living) == 1:
            self._winner = living[0]
            self._over = True
            evs.append(GameEvent("game_over", {
                "winner": self.players[self._winner], "won": True,
                "lives": self.lives[self._winner], "metric": self.metric,
            }))
        return evs

    def _end_visit(self) -> None:
        """A pull after one or two darts: the visit is judged on what it scored."""
        if self._over or self.dart_in_visit == 0:
            return
        self._resolve()
        self.dart_in_visit = 0
        self._on_visit_end()
        if not self._over:
            self.cur = self._next_seat(self.cur)

    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if self._over:
            return []
        pi = self.cur
        self._last_thrower = pi
        self.darts[pi] += 1
        self.dart_in_visit += 1
        if self.dart_in_visit == 1:
            self.last_visit_total = None
        gained = points(t.score)
        self.visit_total += gained
        evs = [GameEvent("score_update", {
            "dart": t.score, "player": self.players[pi], "dart_points": gained,
            "visit_total": self.visit_total, "bar": self.bar, "hit": gained > 0,
        })]
        if self.dart_in_visit >= DARTS_PER_VISIT:
            evs.extend(self._resolve())
            if self._over:
                self.dart_in_visit = 0
                return evs
        return self._maybe_rotate(evs)

    # ---- what the UI and the stats read ----------------------------------------------------

    @property
    def current_target(self):
        return None

    @property
    def is_over(self) -> bool:
        return self._over

    @property
    def metric(self) -> float:
        i = self._winner if self._winner is not None else self.cur
        return float(self.lives[i])

    def player_metric(self, i: int) -> float:
        return float(self.lives[i])

    def throw_context(self) -> dict:
        if self._over:
            return {}
        return {
            "thrower": self.players[self.cur],
            "bar": self.bar,
            "visit_total": self.visit_total,
            "lives": self.lives[self.cur],
            "dart_in_visit": self.dart_in_visit,
        }

    def scoreboard(self) -> dict:
        if self._over:
            w = self._winner or 0
            return scoreboard(self.lives[w], "lives", "%s wins" % self.players[w])
        i = self.display_current
        shown = self.last_visit_total if (self.dart_in_visit == 0 and self.last_visit_total is not None) \
            else self.visit_total
        target = ("beat %d" % self.bar) if self.bar > 0 else "set the bar"
        return scoreboard(shown, target, self.players[i])

    def standings(self):
        """The survivor (or the living, most lives first), then the eliminated, last out first."""
        living = sorted((i for i, a in enumerate(self.alive) if a),
                        key=lambda i: (-self.lives[i], -self.best_visit[i], i))
        order = living + list(reversed(self.out_order))
        rows = []
        for rank, i in enumerate(order, 1):
            rows.append({"player": self.players[i], "metric": float(self.lives[i]),
                         "label": "%d %s" % (self.lives[i], "life" if self.lives[i] == 1 else "lives")
                         if self.alive[i] else "out",
                         "alive": self.alive[i], "rank": rank})
        return rows

    def player_view(self, i: int) -> dict:
        return {
            "player": self.players[i],
            "lives": self.lives[i],
            "alive": self.alive[i],
            "darts": self.darts[i],
            "round": self.player_round(i),
            "best_visit": self.best_visit[i],
            "score": self.lives[i],
            "scoreboard": scoreboard(self.lives[i], "lives"),
        }

    def state(self) -> dict:
        return {
            "game": self.name,
            "multiplayer": True,
            "players": list(self.players),
            "lives": list(self.lives),
            "max_lives": self.max_lives,
            "alive": list(self.alive),
            "bar": self.bar,
            "bar_holder": self.bar_holder,
            "visit_total": self.visit_total,
            "last_visit_total": self.last_visit_total,
            "last_result": self.last_result,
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
            "score": self.lives[self.display_current if not self._over else (self._winner or 0)],
            "is_over": self._over,
        }
