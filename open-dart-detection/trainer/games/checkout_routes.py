"""Checkout Routes: practice the finishing doubles on three fixed checkout routes —
D20·D10·D5, D16·D8·D4, D16·D12·D6. Each route is one visit: three darts, one aimed at each double in
order (the highlight walks down the route). Score = the value of every double you hit (D20=40, D10=20,
D5=10, …); fixed routes => a directly comparable leaderboard. N rounds (each round runs all three
routes). Higher better.

Custom routes: `config.routes` — a list of lists of double numbers
([[16, 8, 4], [20, 10, 5]]) or the typed form "D16,D8,D4; D20,D10,D5". A custom set changes the
achievable maximum (D20·D20·D20 is 120 a visit, D20·D10·D5 is 70), so it posts to its OWN board
(`board_key` = checkout_routes_custom) and never onto the fixed-route leaderboard.

Rounds are free too: `config.rounds`, 1-20, default 3. More rounds
is a higher ceiling just like a custom route, so any other count than 3 posts to that same separate
board and the fixed leaderboard keeps comparing like with like.
"""
from __future__ import annotations

from typing import ClassVar

from trainer.games.base import GameEvent, MetricKind, scoreboard, target_label, Throw

ROUTES = [[20, 10, 5], [16, 8, 4], [16, 12, 6]]
MAX_ROUTE_LEN = 3          # one route is one visit
DEFAULT_ROUNDS = 3         # the count the fixed leaderboard is played at
MAX_ROUNDS = 20


def parse_rounds(value) -> int:
    """Rounds from config. Strict like the routes: a count outside 1-20 raises ValueError, it does
    not start a game that is over before the first dart (0) or never ends."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ValueError("rounds: %r is not a number" % (value,))
    if not 1 <= n <= MAX_ROUNDS:
        raise ValueError("rounds: 1-%d, got %d" % (MAX_ROUNDS, n))
    return n


def parse_routes(spec) -> list[list[int]]:
    """Routes from a list-of-lists or the typed "D16,D8,D4; D20,D10,D5" form. Strict: a route is
    1-3 doubles in 1..20; anything else raises ValueError (a typo must not start a silent game)."""
    if isinstance(spec, str):
        spec = [[p for p in r.replace(" ", "").split(",") if p] for r in spec.split(";") if r.strip()]
    if not isinstance(spec, (list, tuple)) or not spec:
        raise ValueError("routes: need at least one route")
    out = []
    for r in spec:
        if not isinstance(r, (list, tuple)) or not 1 <= len(r) <= MAX_ROUTE_LEN:
            raise ValueError("routes: each route is 1-%d doubles, got %r" % (MAX_ROUTE_LEN, r))
        row = []
        for n in r:
            if isinstance(n, str):
                n = n.strip().upper().lstrip("D")
            try:
                n = int(n)
            except (TypeError, ValueError):
                raise ValueError("routes: %r is not a double" % (n,))
            if not 1 <= n <= 20:
                raise ValueError("routes: D%d does not exist" % n)
            row.append(n)
        out.append(row)
    return out


class CheckoutRoutes:
    name = "checkout_routes"
    metric_kind: ClassVar[MetricKind] = "higher_better"
    target_ring = "double"          # always highlight the double of the current target number

    def __init__(self, rounds: int = DEFAULT_ROUNDS, routes: list[list[int]] | None = None):
        self.rounds = rounds
        self.routes = [list(r) for r in (routes or ROUTES)]
        self.custom = self.routes != ROUTES
        # A different route set OR a different number of rounds is a different ceiling => a
        # different leaderboard (base.py). `custom` stays "own routes" only: it is what the label says.
        standard = not self.custom and self.rounds == DEFAULT_ROUNDS
        self.board_key = "checkout_routes" if standard else "checkout_routes_custom"
        self.score = 0
        self.doubles_hit = 0
        self.darts_thrown = 0
        self.round_idx = 0          # completed rounds
        self.route = 0              # route within the current round (0..n-1)
        self.step = 0               # dart within the route (0..len-1)
        # DISPLAY ONLY — after a route's last dart, hold the round / highlight / slots until pull
        self._held = False
        self._visit_round = 1
        self._visit_route = 0
        self._visit_step = 0

    @classmethod
    def init(cls, config: dict) -> "CheckoutRoutes":
        routes = config.get("routes")
        return cls(rounds=parse_rounds(config.get("rounds", DEFAULT_ROUNDS)),
                   routes=parse_routes(routes) if routes is not None else None)

    def _advance_route(self) -> None:
        self.route += 1
        self.step = 0
        if self.route >= len(self.routes):
            self.route = 0
            self.round_idx += 1

    def throw_context(self) -> dict:
        """PRE-apply stats context: which fixed route, and which double within it."""
        if self.is_over:
            return {}
        return {"route_idx": self.route, "route": ["D%d" % n for n in self.routes[self.route]],
                "target": self.current_target, "target_ring": "double", "step": self.step,
                "custom": self.custom}

    def plan(self, darts_left: int) -> list[str]:
        """The REST of the current route — what the empty slots should show. Without this the
        engine's generic fallback repeated the current double into every slot ("D20 · D20 · D20")
        while the game scored D20, then D10, then D5."""
        if self.is_over:
            return []
        if self._held:
            return []                               # next route waits for the pull
        return ["D%d" % n for n in self.routes[self.route][self.step:]][:darts_left]

    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if self.is_over:
            return []
        if self._held:
            self.catch_up_display()
        self.darts_thrown += 1
        target = self.routes[self.route][self.step]
        hit = t.sector == target and t.ring == "double"
        gained = 2 * target if hit else 0
        if hit:
            self.score += gained
            self.doubles_hit += 1
        evs = [GameEvent("score_update", {"dart": t.score, "hit": hit, "target": target,
                                          "gained": gained, "score": self.score})]
        self.step += 1
        if self.step >= len(self.routes[self.route]):    # route thrown -> next route
            self._visit_round = min(self.rounds, self.round_idx + 1)
            self._visit_route = self.route
            self._visit_step = self.step - 1
            self._advance_route()
            self._held = True
        if self.is_over:
            evs.append(GameEvent("game_over", {"score": self.score, "doubles": self.doubles_hit,
                                               "metric": self.metric}))
        else:
            evs.append(GameEvent("target_change", {"target": self.current_target}))
        return evs

    def new_visit(self) -> None:
        # snap to a route boundary on a takeout, so a missed/extra dart can't desync the route
        if not self.is_over and self.step != 0:
            self._advance_route()
        self.catch_up_display()

    def catch_up_display(self) -> None:
        self._held = False
        self._visit_round = self.live_round
        self._visit_route = self.route
        self._visit_step = self.step

    @property
    def current_target(self):
        return None if self.is_over else self.routes[self.route][self.step]

    @property
    def display_target(self):
        if self.is_over:
            return None
        if self._held:
            return self.routes[self._visit_route][self._visit_step]
        return self.current_target

    @property
    def live_round(self) -> int:
        return min(self.rounds, self.round_idx + 1)

    @property
    def round(self) -> int:
        shown = self._visit_round if (self._held or self.is_over) else self.live_round
        return min(shown, self.rounds)

    @property
    def is_over(self) -> bool:
        return self.round_idx >= self.rounds

    @property
    def metric(self) -> float:
        return float(self.score)

    def scoreboard(self) -> dict:
        st = self.state()
        return scoreboard(st.get("score"), "score",
                          "at %s" % target_label(self.display_target, "double"))

    def state(self) -> dict:
        return {
            "game": self.name,
            "score": self.score,
            "doubles_hit": self.doubles_hit,
            "round": self.round,
            "rounds": self.rounds,
            "route": self.routes[self.route] if not self.is_over else None,
            "routes": self.routes,
            "custom": self.custom,
            "target": self.current_target,
            "darts_thrown": self.darts_thrown,
            "is_over": self.is_over,
        }
