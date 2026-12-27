"""Party 501 — free-for-all 501 on one board with no player limit (Play-only).

One game. Everybody plays 501 double-out unless the setup says otherwise: ``start`` (301 or
501), ``double_in`` and ``double_out`` are each one value for all players or a list with one
per player. Built on the same per-player X01 sub-games as MultiPlayer, so every player keeps
their own darts, average and finish, and a checkout counts on the leaderboard of the player's
own rules; the party mode only owns the turn order, the end and the optional skip action.

Who is ahead: of the players who finished, whoever needed the fewest darts, where every earlier
turn counts as three. A turn that was skipped, busted or pulled early is still a turn, so nobody
gets ahead by leaving darts out and only the last turn decides. The statistics keep the darts
really thrown. Players without a finish follow by the points they have left.

Catch-up round (``config.catch_up``): whoever has not thrown in the round of the first
checkout still gets that turn. The fewest darts win, and the same number shares the win. The
game ends on the dart after which nobody left can finish. Off, the first checkout wins at
once. A config without the key is off, because a game stored without it was played that way.

Places (``config.places``, three players or more): the win ends nothing. The others play for
2nd place, three turns each at the most, and if somebody takes it, for 3rd place with three
turns again. With the catch-up round on, its rule holds for these places too. A place nobody
takes goes by the points left.

Skip (``config.skip``, default on): before any dart of the current visit is thrown, pass
the turn to the next player. That was the player's turn of this round; they stay in the game
and come up again in the next one. The skip log is persisted in the stats config so a service
restart/resume replays the same turn order.
"""
from __future__ import annotations

from typing import ClassVar, NamedTuple

from trainer.games.base import DARTS_PER_VISIT, MetricKind
from trainer.games.multiplayer import MultiPlayer


STARTS = (301, 501)
PLACE_ROUNDS = 3        # turns per player for one place
LAST_PLACE = 3          # the last place that is played for


class Finish(NamedTuple):
    seat: int
    round: int              # the player's turn it happened in, counted from 1
    darts: int              # as the ranking counts them: three for every earlier turn
    turns: tuple[int, ...]  # the turns every player had completed by then


class Settled(NamedTuple):
    """How far the places are decided."""
    given: int              # players who have their place
    last: list[Finish]      # the ones the last decision gave a place to
    base: tuple[int, ...]   # each player's completed turns when the next place began
    open: bool              # somebody can still catch up with the newest finish


def _rule(cfg: dict, key: str, default, n: int, ok):
    """A rule as the setup gave it: one value, or one per player. Anything else is refused, so
    nobody plays a rule they did not choose."""
    v = cfg.get(key, default)
    if isinstance(v, (list, tuple)):
        if len(v) != n or not all(ok(x) for x in v):
            raise ValueError("%s needs one valid value per player" % key)
        return list(v)
    if not ok(v):
        raise ValueError("%s: %r is not a choice of this game" % (key, v))
    return v


class Party501(MultiPlayer):
    name = "party501"
    metric_kind: ClassVar[MetricKind] = "lower_better"
    target_ring = None

    def __init__(self, players: list[str], config: dict | None = None):
        names = [str(p) for p in (players or [])]
        if len(names) < 2:
            raise ValueError("party501 needs at least 2 players")
        src = dict(config or {})
        self.allow_skip = bool(src.get("skip", True))
        # One game: the legs of a normal 501 have no say.
        cfg = {k: v for k, v in src.items() if k not in ("players", "skips", "teams")}
        cfg["start"] = _rule(src, "start", 501, len(names), lambda v: type(v) is int and v in STARTS)
        for key, default in (("double_out", True), ("double_in", False)):
            cfg[key] = _rule(src, key, default, len(names), lambda v: type(v) is bool)
        for key in ("catch_up", "places"):
            cfg[key] = src.get(key, False)
            if type(cfg[key]) is not bool:
                raise ValueError("%s: %r is not a choice of this game" % (key, cfg[key]))
        super().__init__("x01", names, cfg, legs_to_win=1, elo=False,
                         name="party501", ranked=False, leg_starter=0)
        # with two players the other one is second as soon as somebody wins
        self.places = cfg["places"] and len(names) > 2
        self.skip_log: list[dict] = []
        self._finishes: list[Finish] = []
        self._stopped = False

    def _committed_throws(self) -> int:
        """Darts the sub-games have accepted. Undo restores a pre-throw snapshot, so this
        rolls back with the visit; resume/replay rebuilds it by applying the same throws."""
        return sum(int(getattr(g, "darts", 0) or 0) for g in self.games)

    @classmethod
    def init(cls, config: dict) -> "Party501":
        cfg = dict(config or {})
        players = [str(p) for p in (cfg.get("players") or []) if str(p).strip()]
        if not players:
            players = ["Player 1", "Player 2"]
        return cls(players, cfg)

    def apply_throw(self, t):
        i = self.cur
        was_over = self.games[i].is_over
        events = super().apply_throw(t)
        if self.games[i].is_over and not was_over:
            self._finishes.append(Finish(i, self._visits[i] + 1, self._counted(i), tuple(self._visits)))
        return events

    # --- who is ahead, and what is still open ----------------------------------------------------
    def _counted(self, i: int) -> int:
        """This player's darts as the ranking counts them."""
        for f in self._finishes:
            if f.seat == i:
                return f.darts
        return DARTS_PER_VISIT * self._visits[i] + (self._visit_darts if i == self.cur else 0)

    def _turn_done(self, i: int) -> bool:
        """All three darts of this turn are thrown; only the pull is missing."""
        return i == self.cur and self._visit_darts >= DARTS_PER_VISIT

    def _can_catch_up(self, finish_round: int) -> bool:
        return any(self.games[i].can_finish() for i in self._still_to_throw(finish_round)
                   if not self._turn_done(i))

    def _settled(self) -> Settled:
        # With the catch-up round everybody who finished in one round is decided together;
        # without it each finish stands for itself.
        steps: list[list[Finish]] = []
        for f in self._finishes:
            if self.catch_up and steps and steps[-1][0].round == f.round:
                steps[-1].append(f)
            else:
                steps.append([f])
        waiting = bool(self.catch_up and steps) and self._can_catch_up(steps[-1][0].round)
        done = steps[:-1] if waiting else steps
        last = done[-1] if done else []
        base: tuple[int, ...] = ()
        if last:
            base = (last[0].round,) * len(self.players) if self.catch_up else last[0].turns
        return Settled(sum(map(len, done)), last, base, waiting)

    @property
    def is_over(self) -> bool:
        """Over when the places that are played for are decided, or nobody has a turn left for them.
        The dart decides it, not only the pull, as soon as nobody left can change anything."""
        if self._stopped:
            return True
        s = self._settled()
        if s.open or not s.given:
            return False
        still_in = [i for i, g in enumerate(self.games) if not g.is_over]
        if not self.places or s.given >= LAST_PLACE or len(still_in) < 2:
            return True
        return all(self._visits[i] + self._turn_done(i) >= s.base[i] + PLACE_ROUNDS for i in still_in)

    def settle(self) -> bool:
        """The players stop after somebody has won: the win stands and the open places go by the
        points left. False, and nothing changes, while nobody has won."""
        if not self.is_over and self._settled().given:
            self._stopped = True
        return self._stopped

    def standings(self) -> list[dict]:
        """The finishers, then the others by the points they have left. Equal is an equal rank."""
        done = sorted(self._finishes, key=lambda f: f.darts) if self.catch_up else self._finishes
        rows = [{**self._standing(f.seat), "metric": float(f.darts)} for f in done]
        rows += sorted((self._standing(i) for i, g in enumerate(self.games) if not g.is_over),
                       key=lambda r: r["left"])
        for n, r in enumerate(rows):
            above = rows[n - 1] if n else None
            same = above is not None and above["finished"] == r["finished"] and (
                self.catch_up and above["metric"] == r["metric"] if r["finished"]
                else above["left"] == r["left"])
            r["rank"] = above["rank"] if above is not None and same else n + 1
        return rows

    def decided_places(self) -> list[dict]:
        """The places somebody has taken with a finish, best first, each with everybody who shares
        it. Empty when the game is not played for places: there the end names the winner."""
        return self._by_place(self._settled().given) if self.places else []

    def _by_place(self, given: int, seats: set[int] | None = None) -> list[dict]:
        """`given` players have a place; `seats` picks some of them."""
        out: list[dict] = []
        order = [f.seat for f in (sorted(self._finishes, key=lambda f: f.darts) if self.catch_up
                                  else self._finishes)]
        for row, seat in list(zip(self.standings(), order))[:given]:
            if seats is not None and seat not in seats:
                continue
            if out and out[-1]["place"] == row["rank"]:
                out[-1]["players"].append(row["player"])
            else:
                out.append({"place": row["rank"], "players": [row["player"]]})
        return out

    # --- the skip key ------------------------------------------------------------------------------
    def can_skip(self) -> bool:
        """True only between visits: the current player has not started a visit, and a
        previous player's darts are not still waiting for the pull."""
        if not self.allow_skip or self.is_over:
            return False
        if self._last_thrower is not None or self._visit_darts != 0:
            return False
        sub = self.games[self.cur]
        if int(getattr(sub, "dart_in_visit", 0) or 0) != 0:
            return False
        return True

    def skip_turn(self, record: bool = True) -> dict:
        """Pass the current player's turn to the next unfinished player without a dart.
        The skipped player remains in the rotation."""
        if not self.can_skip():
            raise ValueError("nothing to skip — this player's visit is already in progress")
        # the last player still in may pass too: the others have finished, so this ends the game
        nxt = self._next_unfinished(self.cur)
        entry = {"after": self._committed_throws(), "from": int(self.cur), "to": int(nxt)}
        self._pass_to(nxt)
        if record:
            self.skip_log.append(entry)
        return entry

    def restore_skip(self, entry: dict) -> None:
        """Replay a logged skip: put the turn exactly where the live game had it.

        Fail closed: a corrupt or out-of-order entry must not silently leave the
        wrong player at the oche."""
        seat = entry.get("to")
        frm = entry.get("from")
        if type(seat) is not int or not (0 <= seat < len(self.players)):
            raise ValueError("bad skip seat")
        if type(frm) is int and frm != self.cur:
            raise ValueError("skip log is out of order")
        self._pass_to(seat)

    def _pass_to(self, seat: int) -> None:
        """The turn moves on without a dart. It was this player's turn of the round, so a catch-up
        round does not give it to them again."""
        self._visits[self.cur] += 1
        self.cur = seat
        self._last_thrower = None
        self._visit_darts = 0

    # --- views ---------------------------------------------------------------------------------------
    def state(self) -> dict:
        """On top of the shared state: `counted`, the darts as the ranking counts them;
        `catch_up_by`, whose finish the round can still catch up with, and whether the player at
        the oche has a chance to; `playing_for`, the place in play; and the winner from the moment
        the win is decided, although the others may play on."""
        out = super().state()
        out["can_skip"] = self.can_skip()
        out["counted"] = [self._counted(i) for i in range(len(self.players))]
        out.pop("catch_up_by", None)
        s, over = self._settled(), self.is_over
        if s.open and not over:
            best = min((f for f in self._finishes if f.round == self._finishes[-1].round),
                       key=lambda f: f.darts)
            out["catch_up_by"] = {"player": self.players[best.seat], "darts": best.darts,
                                  "chance": (self.games[self.cur].can_finish()
                                             and not self._turn_done(self.cur))}
        if s.given:
            first = [r["player"] for r in out["standings"][:s.given] if r["rank"] == 1]
            out["winner"] = first[0]
            if len(first) > 1:
                out["winners"] = first
            if not over:
                i, sub = self.cur, self.games[self.cur]
                # 0: this turn does not count for the place yet. The player has just finished, or
                # it still belongs to the round of the last finish; `pull`: and it is thrown.
                turn = 0 if sub.is_over else max(0, self._visits[i] - s.base[i] + 1)
                out["playing_for"] = {
                    "place": s.given + 1, "round": turn, "rounds": PLACE_ROUNDS,
                    "decided": self._by_place(s.given, {f.seat for f in s.last}),
                    **({"pull": True} if not turn and (sub.is_over or self._turn_done(i)) else {})}
        return out
