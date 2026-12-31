"""Party 501 — free-for-all 501 on one board with no player limit (Play-only).

One game. Everybody plays 501 double-out unless the setup says otherwise: ``start`` (170, 301,
501 or 701), ``double_in`` and ``double_out`` are each one value for all players or a list with
one per player. Built on the same per-player X01 sub-games as MultiPlayer, so every player keeps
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
takes goes by the points left, and one that only one player is left for is theirs.

Skip (``config.skip``, default on): before any dart of the current visit is thrown, pass
the turn to the next player. That was the player's turn of this round; they stay in the game
and come up again in the next one. A skip can be taken back until the next dart.

Sit out: a player leaves the turn order and comes back later. Every turn that passes them counts
like a skipped one, and no round or place waits for them. One player always stays in play.
Whoever still sits out at the end has left the game: they rank behind everybody who played on.

Join: until somebody has finished, a player can still come in. They throw last in the round, start
on the highest score anybody in play still has, and every round they missed counts like a skipped
turn. ``config.joined`` says how many of the players, the last ones, came in that way, and the
lists of rules then hold the score they started on.

All three are written to one log, which is persisted in the stats config so a service
restart/resume replays the same turn order.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar, NamedTuple

from trainer.games.base import DARTS_PER_VISIT, PER_SEAT, MetricKind, player_config
from trainer.games.multiplayer import MultiPlayer
from trainer.games.x01 import X01

if TYPE_CHECKING:
    from trainer.games.party501_pairs import Party501Pairs


STARTS = (170, 301, 501, 701)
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


class Joiner(NamedTuple):
    """A player who came in later: the score they start on and their own rules."""
    player: str
    start: int
    double_out: bool
    double_in: bool


def _joiners(names: list[str], cfg: dict) -> list[Joiner]:
    """The last `config.joined` players, who are not in the game before its log says so."""
    late = cfg.get("joined") or 0
    if type(late) is not int or not 0 <= late <= len(names) - 2:
        raise ValueError("joined: %r does not fit the players" % (late,))
    out = []
    for i in range(len(names) - late, len(names)):
        own = player_config(cfg, i)
        out.append(Joiner(names[i], int(own.get("start", 501)), bool(own.get("double_out", True)),
                          bool(own.get("double_in", False))))
    return out


class Party501(MultiPlayer):
    name = "party501"
    metric_kind: ClassVar[MetricKind] = "lower_better"
    target_ring = None

    def __init__(self, players: list[str], config: dict | None = None):
        names = [str(p) for p in (players or [])]
        if len(names) < 2:
            raise ValueError("party501 needs at least 2 players")
        src = dict(config or {})
        self.waiting = _joiners(names, src)     # their entry in the log seats them
        self.joined: list[Joiner] = []
        if self.waiting:
            whole, names = len(names), names[:-len(self.waiting)]
            for key in PER_SEAT:
                if isinstance(src.get(key), (list, tuple)) and len(src[key]) == whole:
                    src[key] = list(src[key][:len(names)])
        self.allow_skip = bool(src.get("skip", True))
        # One game: the legs of a normal 501 have no say.
        cfg = {k: v for k, v in src.items() if k not in ("players", "skips", "teams", "joined")}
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
        self.sitting_out: set[int] = set()
        self._finishes: list[Finish] = []
        self._stopped = False

    def _committed_throws(self) -> int:
        """Darts the sub-games have accepted. Undo restores a pre-throw snapshot, so this
        rolls back with the visit; resume/replay rebuilds it by applying the same throws."""
        return sum(int(getattr(g, "darts", 0) or 0) for g in self.games)

    @classmethod
    def init(cls, config: dict) -> "Party501 | Party501Pairs":
        cfg = dict(config or {})
        if cfg.get("teams"):
            from trainer.games.party501_pairs import Party501Pairs
            return Party501Pairs(cfg["teams"], cfg)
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
        playing_on = [i for i in range(len(self.games)) if self._takes_turns(i)]
        if not self.places or s.given >= LAST_PLACE or len(playing_on) < 2:
            return True
        return all(self._visits[i] + self._turn_done(i) >= s.base[i] + PLACE_ROUNDS
                   for i in playing_on)

    def settle(self) -> bool:
        """The players stop after somebody has won: the win stands and the open places go by the
        points left. False, and nothing changes, while nobody has won."""
        if not self.is_over and self._settled().given:
            self._stopped = True
        return self._stopped

    def standings(self) -> list[dict]:
        """The finishers, then the others by the points they have left, last whoever sits out.
        Equal is an equal rank."""
        done = sorted(self._finishes, key=lambda f: f.darts) if self.catch_up else self._finishes
        rows = [{**self._standing(f.seat), "metric": float(f.darts)} for f in done]
        rows += sorted(({**self._standing(i), "sits_out": i in self.sitting_out}
                        for i, g in enumerate(self.games) if not g.is_over),
                       key=lambda r: (r["sits_out"], r["left"]))
        for n, r in enumerate(rows):
            above = rows[n - 1] if n else None
            same = above is not None and above["finished"] == r["finished"] and (
                above.get("sits_out") == r.get("sits_out")) and (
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

    # --- the turn order: skip and sit out ----------------------------------------------------------
    def _takes_turns(self, i: int) -> bool:
        return i not in self.sitting_out and super()._takes_turns(i)

    def new_visit(self):
        frm = self.cur
        super().new_visit()
        self._count_missed(frm, 1)

    def _between_visits(self) -> bool:
        """The current player has not started a visit, and a previous player's darts are not
        still waiting for the pull."""
        return (not self.is_over and self._last_thrower is None and self._visit_darts == 0
                and not int(getattr(self.games[self.cur], "dart_in_visit", 0) or 0))

    def can_skip(self) -> bool:
        return self.allow_skip and self._between_visits()

    def can_undo_skip(self) -> bool:
        """The last thing that happened was a skip."""
        return self._between_visits() and self._last_entry() is not None and "action" not in self.skip_log[-1]

    def _last_entry(self) -> dict | None:
        """The newest entry of the log, if no dart has been thrown since."""
        last = self.skip_log[-1] if self.skip_log else None
        return last if last is not None and last["after"] == self._committed_throws() else None

    def undo_skip(self) -> dict:
        if not self.can_undo_skip():
            raise ValueError("no skipped turn to take back")
        entry = self.skip_log.pop()
        self._take_back(entry["from"])
        return entry

    def can_sit_out(self, darts_down: bool = False) -> list[int]:
        """The seats that can leave now, or come back. During a visit (`darts_down`: its darts are
        still on the board's card) the player who throws cannot, and nobody whose change would
        decide something in the middle of it."""
        if self.is_over:
            return []
        in_visit = darts_down or not self._between_visits()
        in_play = sum(map(self._takes_turns, range(len(self.players))))
        return [i for i, g in enumerate(self.games)
                if not g.is_over and (i in self.sitting_out or in_play > 1)
                and not (in_visit and self._matters_to_the_visit(i))]

    def _matters_to_the_visit(self, i: int) -> bool:
        if i == self.cur:
            return True
        given = self._settled().given
        self.sitting_out ^= {i}
        try:
            return self.is_over or self._settled().given != given
        finally:
            self.sitting_out ^= {i}

    def set_sitting_out(self, seat: int, sitting: bool, darts_down: bool = False) -> None:
        """This player leaves the turn order, or comes back. Back with no dart thrown since they
        left is as if they had never left: their turn is theirs again.

        A change during a visit is logged as made before it: the visit is the same either way."""
        if type(seat) is not int or seat not in self.can_sit_out(darts_down):
            raise ValueError("this player cannot sit out or come back now")
        if (seat in self.sitting_out) == sitting:
            return
        last = self._last_entry()
        if not sitting and last is not None and last.get("seat") == seat and not (
                darts_down and last["from"] != last["to"]):
            self.skip_log.pop()
            if last["from"] != last["to"]:
                self._take_back(last["from"])
            self.sitting_out.discard(seat)
            return
        entry = {"after": self._committed_throws() - self._visit_darts, "action": "sit_out",
                 "seat": seat, "sitting": sitting, "from": int(self.cur)}
        self._sit(seat, sitting)
        self.skip_log.append({**entry, "to": int(self.cur)})

    def _sit(self, seat: int, sitting: bool) -> None:
        if sitting:
            self.sitting_out.add(seat)
            if seat == self.cur:
                self._pass_to(self._next_unfinished(seat))
            return
        given = self._settled().given
        self.sitting_out.discard(seat)
        if self._settled().given < given:
            self._visits[seat] += 1         # the round was decided without them: it is over for them too

    # --- a player who comes later -------------------------------------------------------------------
    def _joined_on(self):
        """The game of whoever in play has the most points left: a new player starts on those. None
        once somebody has finished, when nobody new can come in."""
        if self.is_over or self._finishes:
            return None
        in_play = [g for i, g in enumerate(self.games) if self._takes_turns(i)]
        # an unfinished visit does not count yet: it may bust. Of several on that score an opened one:
        # the new player waits for a double only where everybody on it still does
        return max(in_play, key=lambda g: (g.visit_start, g.opened))

    def join(self, player: str, double_out: bool | None = None, double_in: bool | None = None) -> Joiner:
        """This player comes in, on the highest score anybody in play still has. `double_out` and
        `double_in`: their own rules, None for the game's. Double in is the game's only where everybody
        has it, and whoever joins an opened score need not double in any more."""
        last = self._joined_on()
        if last is None:
            raise ValueError("somebody has finished already, join the next game")
        outs = {bool(g.double_out) for g in self.games}
        own = double_out if double_out is not None else outs == {True} or len(outs) > 1
        own_in = double_in if double_in is not None else all(g.double_in for g in self.games)
        joiner = Joiner(player, int(last.visit_start), bool(own), bool(own_in) and not last.opened)
        self._join(joiner)
        return joiner

    def keep_table(self, was: "Party501") -> bool:
        """This is the game from before a dart that was taken back, `was` the one with it. Whoever
        joined after that dart stays in, on the score they were given; whoever left the turn order or
        came back stays out or in, but for the player whose visit it is. True when something had to
        be done again."""
        missing = was.joined[len(self.joined):]
        for joiner in missing:
            self._join(joiner)
        before = len(self.skip_log)
        for seat in sorted(self.sitting_out ^ was.sitting_out):
            if seat in self.can_sit_out(darts_down=True):
                self.set_sitting_out(seat, seat in was.sitting_out, darts_down=True)
        return bool(missing) or len(self.skip_log) != before

    def _join(self, joiner: Joiner) -> None:
        # a visit is on the board: logged as made before it, the visit is the same either way
        entry = {"after": self._committed_throws() - self._visit_darts, "action": "join",
                 "seat": len(self.players), "from": int(self.cur), "to": int(self.cur)}
        self._seat_joiner(joiner)
        self.skip_log.append(entry)

    def _seat_joiner(self, joiner: Joiner) -> None:
        self.joined.append(joiner)
        self.players.append(joiner.player)
        self.games.append(X01(joiner.start, joiner.double_out, joiner.double_in))
        self.legs.append(0)
        # everybody before them in the round has had this turn or is having it now
        self._visits.append(self._visits[self.cur])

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
        if entry.get("action") == "join":
            if not self.waiting or seat != self.cur or frm != seat or entry.get("seat") != len(self.players):
                raise ValueError("bad join entry")
            self._seat_joiner(self.waiting.pop(0))
            return
        if "action" in entry:
            who, sitting = entry.get("seat"), entry.get("sitting")
            if (entry["action"] != "sit_out" or type(who) is not int or not (0 <= who < len(self.players))
                    or type(sitting) is not bool or frm != self.cur):
                raise ValueError("bad sit-out entry")
            self._sit(who, sitting)
            if seat != self.cur:
                raise ValueError("skip log is out of order")
            return
        if type(seat) is not int or not (0 <= seat < len(self.players)):
            raise ValueError("bad skip seat")
        if type(frm) is int and frm != self.cur:
            raise ValueError("skip log is out of order")
        self._pass_to(seat)

    def _pass_to(self, seat: int) -> None:
        """The turn moves on without a dart. It was this player's turn of the round, so a catch-up
        round does not give it to them again."""
        frm = self.cur
        self._visits[frm] += 1
        self.cur = seat
        self._count_missed(frm, 1)
        self._last_thrower = None
        self._visit_darts = 0

    def _take_back(self, seat: int) -> None:
        """The turn that was passed on without a dart is this player's again."""
        self._count_missed(seat, -1)
        self._visits[seat] -= 1
        self.cur = seat

    def _count_missed(self, frm: int, n: int) -> None:
        """The turn went from `frm` to the current player: whoever sits out in between had theirs."""
        for step in range(1, len(self.players)):
            i = (frm + step) % len(self.players)
            if i == self.cur:
                break
            if i in self.sitting_out:
                self._visits[i] += n

    # --- views ---------------------------------------------------------------------------------------
    def state(self) -> dict:
        """On top of the shared state: `counted`, the darts as the ranking counts them;
        `catch_up_by`, whose finish the round can still catch up with, and whether the player at
        the oche has a chance to; `playing_for`, the place in play; the winner from the moment
        the win is decided, although the others may play on; and by seat who sits out, who can
        leave or come back now, `join_on`, the score somebody new would start on while they can still
        join, and `up_next`, who throws after the current player."""
        out = super().state()
        out["can_skip"] = self.can_skip()
        out["can_undo_skip"] = self.can_undo_skip()
        out["sitting_out"] = sorted(self.sitting_out)
        out["can_sit_out"] = self.can_sit_out()
        last = self._joined_on()
        if last is not None:
            out["join_on"] = int(last.visit_start)
        out["counted"] = [self._counted(i) for i in range(len(self.players))]
        out.pop("catch_up_by", None)
        s, over = self._settled(), self.is_over
        after = self._next_unfinished(self.cur)
        if not over and after != self.cur:
            out["up_next"] = after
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
