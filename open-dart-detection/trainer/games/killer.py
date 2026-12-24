"""Killer — claim a double, become Killer, knock down opponents' lives; last standing wins.

3–4 players. Each seat owns a number 1–20 (``config.numbers`` or randomly assigned).
Hit your own double to become a Killer. As a Killer: hit an opponent's double to remove
one of their lives; hit your own double and you lose a life. Lives default to 3 (or 5).
An eliminated player is skipped. Last alive player wins.
"""
from __future__ import annotations

import random
from typing import ClassVar

from trainer.games.base import DARTS_PER_VISIT, GameEvent, MetricKind, dart_round, scoreboard, started_round, Throw


class Killer:
    """Killer party mode — lives + claimed doubles."""

    name = "killer"
    metric_kind: ClassVar[MetricKind] = "higher_better"   # lives remaining
    target_ring = "double"

    def __init__(self, players: list[str], numbers: list[int], lives: int = 3):
        n = len(players)
        if not (3 <= n <= 4):
            raise ValueError("killer needs 3–4 players")
        if len(numbers) != n:
            raise ValueError("killer needs one number per player")
        if len(set(numbers)) != n:
            raise ValueError("killer numbers must be unique")
        if any(not (1 <= int(x) <= 20) for x in numbers):
            raise ValueError("killer numbers must be 1–20")
        # Production offers 3 or 5; any positive int is allowed for short unit tests.
        if int(lives) < 1:
            raise ValueError("killer lives must be at least 1")
        self.players = list(players)
        self.numbers = [int(x) for x in numbers]
        self.start_lives = int(lives)
        self.lives = [self.start_lives] * n
        self.is_killer = [False] * n
        self.alive = [True] * n
        self.darts = [0] * n
        self.cur = 0
        self._last_thrower: int | None = None
        self.dart_in_visit = 0
        self._winner: int | None = None
        self._over = False

    @classmethod
    def init(cls, config: dict) -> "Killer":
        # Missing/empty → pad to minimum (registry conformance); an explicit short
        # list still raises in __init__ so unit tests can assert the bound.
        players = list(config.get("players") or [])
        if not players:
            players = ["Player 1", "Player 2", "Player 3"]
        lives = int(config.get("lives", 3))
        numbers = config.get("numbers")
        if numbers is None:
            # Random unique 1–20 assignment (deterministic when seed given).
            rng = random.Random(config.get("seed"))
            pool = list(range(1, 21))
            rng.shuffle(pool)
            numbers = pool[: len(players)]
        return cls(players=players, numbers=list(numbers), lives=lives)

    def _owner_of(self, sector: int | None) -> int | None:
        if sector is None:
            return None
        try:
            return self.numbers.index(int(sector))
        except ValueError:
            return None

    def _next_alive(self, from_i: int) -> int:
        n = len(self.players)
        j = (from_i + 1) % n
        for _ in range(n):
            if self.alive[j]:
                return j
            j = (j + 1) % n
        return from_i

    def _check_win(self) -> bool:
        living = [i for i, a in enumerate(self.alive) if a]
        if len(living) == 1:
            self._winner = living[0]
            self._over = True
            return True
        return False

    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if self._over:
            return []
        pi = self.cur
        if not self.alive[pi]:
            self.cur = self._next_alive(pi)
            return []
        self._last_thrower = pi
        self.darts[pi] += 1
        self.dart_in_visit += 1
        detail: dict = {"hit": False, "became_killer": False, "life_lost": None,
                        "target_player": None}

        if t.ring == "double" and t.sector is not None:
            owner = self._owner_of(t.sector)
            if owner is not None and self.alive[owner]:
                if owner == pi:
                    if not self.is_killer[pi]:
                        self.is_killer[pi] = True
                        detail["became_killer"] = True
                        detail["hit"] = True
                    else:
                        # Killer hits own double → lose a life.
                        self.lives[pi] = max(0, self.lives[pi] - 1)
                        detail["life_lost"] = self.players[pi]
                        detail["hit"] = True
                        if self.lives[pi] == 0:
                            self.alive[pi] = False
                            self.is_killer[pi] = False
                elif self.is_killer[pi]:
                    # Attack opponent.
                    self.lives[owner] = max(0, self.lives[owner] - 1)
                    detail["life_lost"] = self.players[owner]
                    detail["target_player"] = self.players[owner]
                    detail["hit"] = True
                    if self.lives[owner] == 0:
                        self.alive[owner] = False
                        self.is_killer[owner] = False

        evs = [GameEvent("score_update", {
            "dart": t.score, "player": self.players[pi],
            "lives": list(self.lives), "is_killer": list(self.is_killer),
            **detail,
        })]
        if self._check_win():
            evs.append(GameEvent("game_over", {
                "winner": self.players[self._winner or 0], "won": True,
                "metric": self.metric, "lives": list(self.lives),
            }))
            return evs
        # If current thrower just eliminated themselves, rotate immediately.
        if not self.alive[pi]:
            self.dart_in_visit = 0
            self.cur = self._next_alive(pi)
            evs.append(GameEvent("round_complete", {
                "next_player": self.players[self.cur], "eliminated": self.players[pi],
            }))
            return evs
        return self._maybe_rotate(evs)

    def _maybe_rotate(self, evs: list[GameEvent]) -> list[GameEvent]:
        if self._over:
            return evs
        if self.dart_in_visit >= DARTS_PER_VISIT:
            self.dart_in_visit = 0
            self.cur = self._next_alive(self.cur)
            evs.append(GameEvent("round_complete", {
                "next_player": self.players[self.cur],
            }))
        return evs

    def _end_visit(self) -> None:
        if self._over:
            return
        if self.dart_in_visit > 0:
            self.dart_in_visit = 0
            self.cur = self._next_alive(self.cur)

    def new_visit(self) -> None:
        if self._over:
            return
        self._last_thrower = None
        self._end_visit()

    def commit_visit_end(self) -> None:
        self._end_visit()

    @property
    def current_target(self):
        if self._over or not self.alive[self.cur]:
            return None
        return self.numbers[self.cur]

    @property
    def current_player(self):
        return self.players[self.cur] if not self._over else None

    @property
    def display_current(self):
        if self._last_thrower is not None and not self._over:
            return self._last_thrower
        return self.cur

    @property
    def display_current_player(self):
        return None if self._over else self.players[self.display_current]

    def player_round(self, i: int) -> int:
        n = self.darts[i]
        if self._over:
            return started_round(n)
        held = (self._last_thrower is not None and i == self._last_thrower
                and self.dart_in_visit == 0)
        if held and n > 0 and n % DARTS_PER_VISIT == 0:
            return n // DARTS_PER_VISIT
        if (not held and self._last_thrower is None and n > 0
                and n % DARTS_PER_VISIT == 0):
            return n // DARTS_PER_VISIT + 1
        return dart_round(n, held=False)

    @property
    def round(self) -> int:
        i = self.display_current if not self._over else 0
        return self.player_round(i)

    @property
    def live_round(self) -> int:
        i = self.display_current if not self._over else 0
        n = self.darts[i]
        if self._over:
            return started_round(n)
        if self.dart_in_visit == 0 and n > 0 and n % DARTS_PER_VISIT == 0:
            return n // DARTS_PER_VISIT + 1
        return dart_round(n, held=False)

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
            "number": self.numbers[self.cur],
            "is_killer": self.is_killer[self.cur],
            "lives": self.lives[self.cur],
            "dart_in_visit": self.dart_in_visit,
        }

    def plan(self, darts_left: int) -> list[str]:
        if self._over or not self.alive[self.cur]:
            return []
        return ["D%d" % self.numbers[self.cur]] * darts_left

    def scoreboard(self) -> dict:
        i = self.display_current if not self._over else (self._winner or 0)
        if self._over:
            return scoreboard(self.lives[self._winner or 0], "lives",
                              "%s wins" % self.players[self._winner or 0])
        tag = "KILLER" if self.is_killer[i] else "claim D%d" % self.numbers[i]
        return scoreboard(self.lives[i], "lives", self.players[self.cur], tag)

    def standings(self):
        rows = []
        for i, p in enumerate(self.players):
            rows.append({
                "player": p, "metric": float(self.lives[i]),
                "label": ("K · " if self.is_killer[i] else "") + "D%d · %d♥" % (
                    self.numbers[i], self.lives[i]),
                "alive": self.alive[i],
            })
        rows.sort(key=lambda r: (r["alive"], r["metric"]), reverse=True)
        for rank, r in enumerate(rows, 1):
            r["rank"] = rank
        return rows

    def player_view(self, i: int) -> dict:
        return {
            "player": self.players[i],
            "number": self.numbers[i],
            "lives": self.lives[i],
            "is_killer": self.is_killer[i],
            "alive": self.alive[i],
            "darts": self.darts[i],
            "round": self.player_round(i),
            "score": self.lives[i],
            "scoreboard": scoreboard(
                self.lives[i], "lives",
                ("KILLER · " if self.is_killer[i] else "") + "D%d" % self.numbers[i]),
        }

    def state(self) -> dict:
        return {
            "game": self.name,
            "multiplayer": True,
            "players": list(self.players),
            "numbers": list(self.numbers),
            "lives": list(self.lives),
            "start_lives": self.start_lives,
            "is_killer": list(self.is_killer),
            "alive": list(self.alive),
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
            "target": self.current_target,
        }
