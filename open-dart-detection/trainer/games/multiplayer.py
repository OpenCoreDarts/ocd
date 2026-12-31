"""Generic pass-and-play multiplayer over the pure single-player games.

Holds one untouched sub-game instance per player + a turn index. The 15 game classes never change.
Turn rotation is on the PULL (`new_visit`) for casual/accumulate modes — `apply_throw` never
rotates; only the legged match501-compat mode switches mid-visit.
"""
from __future__ import annotations

from trainer.games.base import player_config

# modes whose game ends when the FIRST player finishes (then equalize visits); everything else is
# "accumulate" — every player plays their full fixed rounds. checkout_routes is fixed-length -> accumulate.
# around_the_world is a fixed-length scoring walk (always advances) — accumulate, not race.
_RACE = {"x01", "checkout", "around_the_clock"}


def _make(mode, config):
    # lazy: avoids circular import (registry -> multiplayer -> registry.make_game)
    from trainer.games.registry import make_game
    return make_game(mode, config)


class MultiPlayer:
    def __init__(self, base, players, config, legs_to_win=1, elo=False, name=None,
                 ranked=False, leg_starter=0):
        self.base = base
        self.players = list(players)
        self.config = config or {}
        self.games = [_make(base, self._player_config(i)) for i in range(len(players))]
        self.name = name or base
        self.metric_kind = self.games[0].metric_kind
        self.target_ring = getattr(self.games[0], "target_ring", None)
        self.cur = 0
        self.legs_to_win = legs_to_win
        self.elo = elo
        self.ranked = bool(ranked)          # gates the Elo post; elo alone = legged only
        if self.ranked:
            if legs_to_win < 2:
                raise ValueError("ranked needs legs_to_win >= 2 (first-to-2 minimum)")
            if len(self.players) != 2:
                raise ValueError("ranked is exactly 2 players")
            do = (config or {}).get("double_out", True)
            uniform_do = do is True or (isinstance(do, (list, tuple)) and all(bool(x) for x in do))
            if not uniform_do:
                raise ValueError("ranked is double-out for both players")
            if bool((config or {}).get("double_in", False)):
                raise ValueError("ranked is straight-in for both players")
            if bool((config or {}).get("warmup", False)):
                raise ValueError("ranked matches are never a warm-up game")
        self.per_player_stats = not elo          # legged/Elo keeps ONE run; generic = per-player
        self._is_race = base in _RACE and legs_to_win == 1 and not elo
        self._sudden = None                      # index of a sudden winner (Shanghai) — ends now
        self._sudden_capable = bool(getattr(self.games[0], "sudden_win", False))
        self._finish_round = None                # race: the visit index at first finish
        # The race's catch-up round is a SETTING: on — today's game — everyone else throws
        # the rest of the finisher's round; off, the game ends on the first finish, like a
        # leg online. Absent = on, so no stored game changes.
        self.catch_up = bool(self.config.get("catch_up", True))
        self._visits = [0] * len(players)        # completed visits per player (race equalization)
        self._visit_darts = 0                    # darts in the CURRENT casual visit (until the pull)
        # match501-compat: legs and/or Elo. legs_to_win==1 still legged when elo (first-to-1).
        self.legged = legs_to_win > 1 or elo
        self.legs = [0] * len(players)
        # WHO THROWS FIRST is a parameter, not a constant. Hardcoding 0
        # gave the rig owner (and in a bracket, the seed) leg 1 and every decider: PDC
        # measures the first thrower winning ~62% of legs, worth +13-33 Elo of systematic
        # cross-rig bias. Resolved by games/match_rules.resolve(), never here.
        self.leg_starter = int(leg_starter) % max(len(players), 1)
        self._winner = None
        # Display-only: who to SHOW at the oche. `cur` rotates on the 3rd dart / checkout
        # (match501-compat turn logic), but the darts are still in the board until the pull —
        # pointing the UI at the opponent while the thrower's darts stand was wrong.
        # Same convention as display_target: held until the pull.
        self._last_thrower = None
        # One game honours it too (who throws first in an unranked race).
        # Default 0 = seat 0, as it always was.
        self.cur = self.leg_starter

    def _player_config(self, i):
        """Per-player sub-game config: lists are aligned with players."""
        return player_config(self.config, i)

    @classmethod
    def init_from(cls, mode, players, config, legs_to_win=1, elo=False, name=None,
                  ranked=False, leg_starter=0):
        return cls(mode, players, config or {}, legs_to_win=legs_to_win, elo=elo,
                   name=name, ranked=ranked, leg_starter=leg_starter)

    # --- turn / throw --------------------------------------------------------------------------
    @property
    def current_player(self):
        return self.players[self.cur] if not self.is_over else None

    def apply_throw(self, t):
        """Route to the active sub-game. Casual/accumulate NEVER rotates here (rotation is on the
        pull). Legged mode switches on the 3rd dart / checkout (Match501-compat)."""
        if not self.legged:
            i = self.cur
            self._visit_darts += 1
            evs = self.games[i].apply_throw(t)
            # SUDDEN WIN. Only for a sub-game that declares `sudden_win` — Shanghai's S+D+T, the
            # standard "it doesn't matter if they're behind on points" rule. Without it the mode's
            # own instant win was self-defeating: the winner's run stopped at 6 points while the
            # opponent played out 7 rounds for 252 and took the standings.
            #  The `won` marker ALONE is not enough to test: x01 stamps it on every checkout, and
            # a race checkout must still EQUALIZE visits (everyone gets the same number of visits)
            # rather than end the match on the spot. Ending instantly is the exception; the flag
            # is what makes a mode opt into it.
            if self._sudden is None and self._sudden_capable and any(
                    e.type == "game_over" and e.payload.get("won") for e in evs):
                self._sudden = i
            return evs
        return self._apply_legged(t)

    def _next_seat(self, i: int) -> int:
        return (i + 1) % len(self.players)

    def _apply_legged(self, t):
        if self.is_over:
            return []
        i = self.cur
        self._last_thrower = i          # display holds on the thrower until the pull
        sub = self.games[i]
        events = sub.apply_throw(t)               # X01 handles points/bust/checkout internally
        # a checkout: X01 emits game_over won=True -> this player won the LEG
        won = any(e.type == "game_over" and e.payload.get("won") for e in events)
        if won:
            return self._win_leg(i, events)
        # third dart of the visit (X01 emits round_complete) -> switch players
        if any(e.type == "round_complete" for e in events):
            self.cur = self._next_seat(i)
        return events

    def _win_leg(self, i, events):
        from trainer.games.base import GameEvent
        solo_over = next(e for e in events if e.type == "game_over")
        leg_info = {"leg": sum(self.legs) + 1, "darts": self.games[i].darts,
                    "finish": solo_over.payload.get("finish"),
                    "out": solo_over.payload.get("out", "double")}
        # strip the solo game_over — the match owns match/leg end events
        events = [e for e in events if not (e.type == "game_over")]
        self.legs[i] += 1
        if self.legs[i] >= self.legs_to_win:
            self._winner = i
            payload = {"winner": self.players[i],
                       "legs": list(self.legs), "metric": 0,
                       "leg": leg_info["leg"],
                       "leg_darts": leg_info["darts"],
                       "finish": leg_info["finish"],
                       "out": leg_info["out"]}
            if len(self.players) == 2:
                payload["loser"] = self.players[1 - i]
            else:
                payload["losers"] = [p for j, p in enumerate(self.players) if j != i]
            events.append(GameEvent("game_over", payload))
            return events
        events.append(GameEvent("leg_complete", {"winner": self.players[i],
                                                 "legs": list(self.legs), **leg_info}))
        self._bank_leg()
        self.games = [_make(self.base, self._player_config(j))
                      for j in range(len(self.players))]        # reset for next leg
        self.leg_starter = self._next_seat(self.leg_starter)
        self.cur = self.leg_starter
        # A level match point (2-2 in a first-to-3) means the NEXT leg decides it — and
        # plain alternation hands that leg to whoever started leg 1. PDC re-bulls a
        # deciding set for exactly this reason. Advisory: the game
        # only announces it; the pipeline owns re-deciding and may override leg_starter.
        if (not self.is_over and self.legged
                and all(x == self.legs_to_win - 1 for x in self.legs)):
            events.append(GameEvent("decider", {"legs": list(self.legs)}))
        return events

    def _bank_leg(self) -> None:
        """Add the finished leg to each player's whole-match totals (this leg
        AND the whole match on the cards)."""
        done = getattr(self, "_done", None) or [[0, 0, 0, 0] for _ in self.games]
        for j, g in enumerate(self.games):
            t = g.leg_totals() if hasattr(g, "leg_totals") else (0, 0, 0, 0)
            done[j] = [a + b for a, b in zip(done[j], t)]
        self._done = done

    def _match_numbers(self) -> tuple[list | None, list | None]:
        """Whole-match Ø and first 9 per player: every finished leg plus this one. None until a leg
        has been won (in leg 1 they equal this leg's numbers)."""
        done = getattr(self, "_done", None)
        if not done or not sum(self.legs):
            return None, None
        avg, f9 = [], []
        for j, g in enumerate(self.games):
            cur = g.leg_totals() if hasattr(g, "leg_totals") else (0, 0, 0, 0)
            pts, darts, p9, d9 = (a + b for a, b in zip(done[j], cur))
            avg.append(round(pts / darts * 3, 1) if darts else None)
            f9.append(round(p9 / d9 * 3, 1) if d9 else None)
        return avg, f9

    def _rounds(self) -> list[int]:
        out = []
        for j, g in enumerate(self.games):
            n = int(getattr(g, "visits", 0) or 0)
            if (j == self.cur and not self.is_over
                    and int(getattr(g, "dart_in_visit", 0) or 0) == 0):
                n += 1                       # their next visit is the one they are about to throw
            out.append(max(1, n))
        return out

    def _next_unfinished(self, frm):
        n = len(self.players)
        for step in range(1, n + 1):
            j = (frm + step) % n
            if self._takes_turns(j):
                return j
        return frm                                # everyone finished — leave cur

    def _takes_turns(self, i: int) -> bool:
        return not self.games[i].is_over

    def new_visit(self):
        """The pull: (1) run the active sub-game's own visit hook, (2) rotate.

        Legged (match501-compat): early pull switches player; no-op after a full 3-dart visit
        (switch already happened inside apply_throw). Casual: sub-hook then next unfinished.
        """
        if self.legged:
            last = self._last_thrower
            self._last_thrower = None   # the PULL: the board is empty, show the next thrower.
            # Deliberately NOT cleared in commit_visit_end — that fires at the Confirm-button
            # commit, while the darts are still in the board (the indicator would
            # otherwise flip too early).
            sub = self.games[self.cur]
            if getattr(sub, "dart_in_visit", 0) > 0:   # early pull -> switch (no-op after 3 darts)
                sub.new_visit()
                self.cur = self._next_seat(self.cur)
            elif last is not None:
                # Full visit already switched; release the thrower's held round / highlight.
                self._catch_up_seat(last)
            return
        g = self.games[self.cur]
        if hasattr(g, "new_visit"):
            g.new_visit()                         # sub-game visit semantics (idempotent)
        self.catch_up_display()
        self._visit_darts = 0
        self._visits[self.cur] += 1
        if self._is_race and g.is_over and self._finish_round is None:
            self._finish_round = self._visits[self.cur]
        self.cur = self._next_unfinished(self.cur)

    def commit_visit_end(self):
        """The server calls this after a visit is COMMITTED (Confirm / forced takeout). A full 3-dart
        visit already switched (legged: `round_complete` inside apply_throw); a SHORT or BUSTED visit
        did NOT, because x01 only emits `round_complete` on the 3rd dart — so a bust or an early stop
        left the turn stuck on the same player until a clean pull was detected (and a misdetected
        takeout could hang it there forever). Pass the turn here instead. Idempotent: a no-op once the
        current player's visit is already reset (`dart_in_visit == 0`). Casual/accumulate keeps its
        PULL-based rotation (handled in new_visit); this only closes the legged-match gap."""
        if not self.legged or self.is_over:
            return
        sub = self.games[self.cur]
        if getattr(sub, "dart_in_visit", 0) > 0:      # visit still in progress -> it was short/busted
            if hasattr(sub, "new_visit"):
                sub.new_visit()                       # end the sub-game's visit cleanly (resets bust)
            self.cur = self._next_seat(self.cur)      # pass the turn

    def _catch_up_seat(self, i: int) -> None:
        g = self.games[i]
        fn = getattr(g, "catch_up_display", None)
        if callable(fn):
            fn()
            return
        pull = getattr(g, "new_visit", None)
        if callable(pull):
            pull()

    def catch_up_display(self) -> None:
        """Resume/replay: release a held display without rotating the seat."""
        if self.legged:
            i = self._last_thrower if self._last_thrower is not None else self.cur
        else:
            i = self.cur
        self._catch_up_seat(i)

    @property
    def display_current(self):
        """Index of the player to SHOW as at the oche (display only — turn logic stays on
        `cur`). Holds on the thrower through their full-but-not-yet-pulled visit; follows
        `cur` again after new_visit() (the pull). Mirrors the display_target convention."""
        if self.legged and self._last_thrower is not None and not self.is_over:
            return self._last_thrower
        return self.cur

    # --- delegation to the active sub-game -----------------------------------------------------
    @property
    def current_target(self):
        return self.games[self.cur].current_target

    @property
    def display_target(self):
        """The number to HIGHLIGHT for the current player — held through their full-but-not-pulled
        visit (see AroundTheWorld.display_target). Falls back to current_target for sub-games that
        don't distinguish (they advance the display and the turn together)."""
        g = self.games[self.cur]
        return getattr(g, "display_target", g.current_target)

    def plan(self, darts_left):
        p = getattr(self.games[self.cur], "plan", None)
        return p(darts_left) if p else []

    def plan_kind(self, darts_left):
        pk = getattr(self.games[self.cur], "plan_kind", None)
        return pk(darts_left) if pk else None

    def throw_context(self):
        if not self.legged:
            f = getattr(self.games[self.cur], "throw_context", None)
            return (f() or {}) if f else {}
        from trainer.games.intent import at_double
        i = self.cur
        sub = self.games[i]
        ctx = dict(sub.throw_context() or {})
        n = len(self.players)
        if n == 2:
            ctx.update({"leg": sum(self.legs) + 1, "thrower": self.players[i],
                        "opponent_remaining": self.games[1 - i].score,
                        "pressure": at_double(self.games[1 - i].score)})
        else:
            ctx.update({"leg": sum(self.legs) + 1, "thrower": self.players[i],
                        "opponent_remaining": None,
                        "pressure": None,
                        "opponents_remaining": [self.games[(i + k) % n].score
                                                for k in range(1, n)]})
        return ctx

    # --- end / result --------------------------------------------------------------------------
    @property
    def is_over(self):
        if self.legged:
            return self._winner is not None
        if self._sudden is not None:            # instant win — nobody throws again
            return True
        if self._is_race:
            # With catch-up OFF, the first checkout ends the game immediately on the dart (not
            # only after the pull), matching legged matches.
            if not self.catch_up and any(g.is_over for g in self.games):
                return True
            # over once every player has thrown as many visits as the first finisher's round
            if self._finish_round is None:
                return all(g.is_over for g in self.games)
            if not self.catch_up:
                return True
            left = self._still_to_throw(self._finish_round)
            # Nobody still to throw can TIE the finish any more (200 left with one visit, a bust,
            # 169): the equalizing visit is a formality — end it, because it cannot change a win that is already decided. Only sub-games that can
            # answer (X01) opt in; the others play their visit out as before.
            # A thrower who has used all 3 darts is not asked: the sub-game has already reset to a
            # fresh visit they do not get. Their visit ends on the pull, exactly as before.
            if left and all(hasattr(self.games[i], "can_finish")
                            and not (i == self.cur and self._visit_darts >= 3)
                            and not self.games[i].can_finish() for i in left):
                return True
            return not left
        return all(g.is_over for g in self.games)

    def _still_to_throw(self, finish_round: int) -> list[int]:
        """The seats that have not had their turn of that round and are still in."""
        return [i for i in range(len(self.players))
                if self._visits[i] < finish_round and self._takes_turns(i)]

    @property
    def metric(self):
        if self.legged:
            return 0.0
        return self.games[self.cur].metric        # per-player metric lives in standings/highscores

    @property
    def result(self):
        if self.legged and self._winner is not None:
            if len(self.players) == 2:
                return self.players[self._winner], self.players[1 - self._winner]
            return (self.players[self._winner],
                    [p for j, p in enumerate(self.players) if j != self._winner])
        return None

    def _standing(self, i: int) -> dict:
        """One player's row of the ranking. `left`: the points a 301/501 player has not scored yet."""
        g = self.games[i]
        row = {"player": self.players[i], "metric": g.metric, "finished": bool(g.is_over),
               "label": g.scoreboard().get("label", "")}
        if self.base == "x01" and not g.is_over:
            row["left"] = g.score
        return row

    def standings(self):
        rows = [self._standing(i) for i in range(len(self.players))]
        rev = self.metric_kind == "higher_better"
        if hasattr(self.games[0], "board_metric"):
            # The game ranks on more than its score (Bob's 27: how far you got, then points) — the
            # same order as its leaderboard. A bust is "over" but no finisher, so the race rule
            # below must not lift it above a player who is still in.
            order = sorted(range(len(rows)), key=lambda i: self.games[i].board_metric, reverse=rev)
            rows = [rows[i] for i in order]
            for rank, r in enumerate(rows, 1):
                r["rank"] = rank
            return rows
        # A player with no score yet (Group Builder before a full 3-dart round: metric None) ranks
        # after everyone with one, whichever way the game sorts — None never meets a number in <.
        scored = sorted((r for r in rows if r["metric"] is not None), key=lambda r: r["metric"], reverse=rev)
        rows = scored + [r for r in rows if r["metric"] is None]
        # FINISHERS FIRST, then the metric within each group. A finisher
        # left on 78 once ranked below an unfinished run still on 283. In a RACE the metric is
        # darts-thrown, so an unfinished run that has simply spent fewer darts beat a real
        # checkout. A metric only compares like with like: it answers "how well did you finish"
        # for a finisher and "how far in are you" for everyone else. Two stable sorts, so the
        # metric order inside each group is exactly what it was. In 301/501 the darts say nothing
        # about a player who has not finished: there the points left do.
        rows.sort(key=lambda r: (not r["finished"], r.get("left", 0)))
        for rank, r in enumerate(rows, 1):
            r["rank"] = rank
        return rows

    # --- views ---------------------------------------------------------------------------------
    def scoreboard(self):
        if self.legged:
            from trainer.games.base import scoreboard
            if self.is_over:
                return scoreboard(0, "match over")
            dc = self.display_current       # the thrower's remaining while their darts stand
            return scoreboard(self.games[dc].score, self.players[dc],
                              "legs " + "-".join(str(x) for x in self.legs))
        return self.games[self.cur].scoreboard()

    def state(self):
        if self.legged:
            return {
                "game": self.name, "players": self.players,
                "remaining": [g.score for g in self.games],
                "legs": self.legs, "current": self.cur, "current_player": self.current_player,
                "display_current": self.display_current,
                "display_current_player": (self.players[self.display_current]
                                           if not self.is_over else None),
                "legs_to_win": self.legs_to_win, "ranked": self.ranked,
                # Recap / game-over label: start + out live on the sub-games (Match501
                # historically omitted them, so the recap could only say "Game over").
                "start": getattr(self.games[0], "start", None) if self.games else None,
                "out": getattr(self.games[0], "out", None) if self.games else None,
                "double_in": bool(getattr(self.games[0], "double_in", False)) if self.games else False,
                "opened": [bool(getattr(g, "opened", True)) for g in self.games],
                "needs_double_in": [bool(getattr(g, "double_in", False)
                                         and not getattr(g, "opened", True))
                                    for g in self.games],
                "darts": [g.darts for g in self.games],
                # The round under each player, their OWN ("first player to 6
                # should immediately get 6"): visits they started, and the one about to start
                # counts for whoever is to throw. The UI fell back to min(darts) / 3 for both.
                "seat_rounds": self._rounds(),
                "leg_starter": self.leg_starter,      # who threw first in this leg
                "three_dart_avg": [getattr(g, "three_dart_avg", None) for g in self.games],
                "first9": [getattr(g, "first9", None) for g in self.games],
                "match_avg": self._match_numbers()[0],
                "match_first9": self._match_numbers()[1],
                "winner": self.players[self._winner] if self._winner is not None else None,
                "score": self.games[self.cur].score if not self.is_over else 0,
                "is_over": self.is_over,
            }
        rows = self.standings()
        catch_up_by = None
        if self._is_race and self.catch_up and not self.is_over:
            fin = [r for r in rows if r["finished"]]
            if fin:
                catch_up_by = {"player": fin[0]["player"], "darts": int(fin[0]["metric"])}
        return {
            "game": self.name,
            "multiplayer": True,
            "players": self.players,
            "current": self.cur,
            "current_player": self.current_player,
            # each entry carries the sub-game's own state PLUS its scoreboard, so the rail
            # can show every player's score without re-deriving it.
            "per_player": [{**g.state(), "scoreboard": g.scoreboard()} for g in self.games],
            # The status line's "Rd N · M darts": darts per player like the legged
            # branch (the UI picks `current`'s entry), round from the thrower's own sub-game when it
            # counts rounds (Finishing 50: 25 of them) — the UI derives it from darts otherwise.
            "darts": [getattr(g, "darts", None) for g in self.games],
            **{k: self.games[self.cur].state().get(k) for k in ("round", "rounds")
               if self.games[self.cur].state().get(k) is not None},
            "standings": rows,
            **({"catch_up_by": catch_up_by} if catch_up_by else {}),
            # Rank 1 IS the winner — standings already puts finishers (and a sudden winner) first,
            # which a raw metric cannot do. Named explicitly because a Shanghai ends the game
            # mid-visit and "who just won?" must not be left to the reader of a sorted list.
            "winner": (rows[0]["player"] if self.is_over and rows else None),
            "is_over": self.is_over,
        }
