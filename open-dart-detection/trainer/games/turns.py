"""Seat rotation for games where several players share ONE game state (Gotcha, Tic-Tac-Toe).

A visit is up to DARTS_PER_VISIT darts by the seat `cur`. The third dart passes the turn on at once
(a `round_complete` event naming the next player); a pull after one or two darts passes it on
through `new_visit()` / `commit_visit_end()`. Either way `dart_in_visit` returns to 0, so the pull
that follows a full visit is a no-op and the turn never moves twice.

The display stays on the last thrower until the pull (`display_current`); `new_visit()` releases it,
`commit_visit_end()` (a visit end deferred to the pull) does not.

A game mixes this in and keeps its own state: it sets `players`, `cur`, `dart_in_visit`,
`_last_thrower` and `_over` in `__init__`. Two hooks: `_next_seat` picks who throws next (a game
with eliminated players skips them) and `_on_visit_end` clears whatever the game keeps per visit.
"""
from __future__ import annotations

from trainer.games.base import DARTS_PER_VISIT, GameEvent, dart_round, started_round


class SeatRotation:
    players: list[str]
    cur: int
    dart_in_visit: int
    _last_thrower: int | None
    _over: bool

    def _next_seat(self, i: int) -> int:
        return (i + 1) % len(self.players)

    def _on_visit_end(self) -> None:
        """Per-visit state to clear when a visit ends (full, or pulled early). Nothing by default."""

    def _maybe_rotate(self, evs: list[GameEvent]) -> list[GameEvent]:
        """After a dart that did not end the game: a full visit passes the turn on."""
        if self._over:
            return evs
        if self.dart_in_visit >= DARTS_PER_VISIT:
            self.dart_in_visit = 0
            self._on_visit_end()
            self.cur = self._next_seat(self.cur)
            evs.append(GameEvent("round_complete", {
                "next_player": self.players[self.cur],
            }))
        return evs

    def _end_visit(self) -> None:
        if self._over:
            return
        if self.dart_in_visit > 0:
            self.dart_in_visit = 0
            self._on_visit_end()
            self.cur = self._next_seat(self.cur)

    def new_visit(self) -> None:
        if self._over:
            return
        self._last_thrower = None
        self._end_visit()

    def commit_visit_end(self) -> None:
        self._end_visit()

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
        """Visit round for seat i. Holds the completed visit until the pull.

        Hold on `dart_in_visit == 0` after a full visit, not on `darts % 3 == 0`: a short
        visit leaves a total that is still a multiple of 3 while the next visit is underway.
        """
        darts = getattr(self, "darts", None)
        n = darts[i] if isinstance(darts, list) else 0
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
        darts = getattr(self, "darts", None)
        n = darts[i] if isinstance(darts, list) else 0
        if self._over:
            return started_round(n)
        if (self.dart_in_visit == 0 and n > 0 and n % DARTS_PER_VISIT == 0):
            return n // DARTS_PER_VISIT + 1
        return dart_round(n, held=False)
