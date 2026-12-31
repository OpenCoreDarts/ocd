"""2v2 Teams wrapper for X01 / match501.

Wire: ``config.teams = [[A1, A2], [B1, B2]]``. Shared remaining score per side;
throw order A1→B1→A2→B2; every dart still names the individual thrower.
Cricket owns its own teams path (shared marks) — see ``cricket.py``.
"""
from __future__ import annotations


def throw_order(teams) -> list[str]:
    """A1 → B1 → A2 → B2 from [[A1, A2], [B1, B2]], and the same for more pairs."""
    return [side[k] for k in range(2) for side in teams]


def validate_teams(teams, players, most: int = 2) -> list[list[str]]:
    """Two teams, or up to `most`, of 2 unique names; set(names) == set(players). Raises ValueError."""
    if not isinstance(teams, (list, tuple)) or not 2 <= len(teams) <= most:
        raise ValueError("teams must be [[A1, A2], [B1, B2]]" if most == 2
                         else "teams must be 2 to %d pairs" % most)
    out: list[list[str]] = []
    names: list[str] = []
    for side in teams:
        if not isinstance(side, (list, tuple)) or len(side) != 2:
            raise ValueError("teams must be [[A1, A2], [B1, B2]]")
        pair = [str(p).strip() for p in side]
        if not all(pair) or pair[0] == pair[1]:
            raise ValueError("each team needs two distinct player names")
        out.append(pair)
        names.extend(pair)
    size = 2 * len(out)
    if len(set(names)) != size:
        raise ValueError("every player needs a unique name")
    plist = [str(p).strip() for p in (players or [])]
    if len(plist) != size or len(set(plist)) != size:
        raise ValueError("teams of two need exactly %d players" % size)
    if set(names) != set(plist):
        raise ValueError("every teams name must appear in players")
    return out


def align_stats_off(players_wire, players_canon, stats_off) -> list[bool] | None:
    """Permute ``stats_off`` from wire player order onto canonical throw order.

    Returns None when there is nothing to keep (absent / all False after remap).
    """
    if not isinstance(stats_off, (list, tuple)):
        return None
    wire = [str(p) for p in (players_wire or [])]
    canon = [str(p) for p in (players_canon or [])]
    if len(stats_off) != len(wire) or not canon:
        return [bool(x) for x in stats_off] if stats_off else None
    by_name = {p: bool(stats_off[i]) for i, p in enumerate(wire)}
    remapped = [by_name[p] for p in canon]
    return remapped if any(remapped) else None


def _make(mode, config):
    from trainer.games.registry import make_game
    return make_game(mode, config)


class TeamGame:
    """Two shared X01 sides; four interleaved throwers (A1→B1→A2→B2)."""

    def __init__(self, base, teams, config, legs_to_win=1, elo=False, name=None,
                 ranked=False, leg_starter=0):
        wire_players = list((config or {}).get("players") or throw_order(teams))
        self.teams = validate_teams(teams, wire_players)
        self.players = throw_order(self.teams)          # canonical turn order
        self.config = dict(config or {})
        self.config["teams"] = [list(t) for t in self.teams]
        self.config["players"] = list(self.players)
        remapped = align_stats_off(wire_players, self.players, self.config.get("stats_off"))
        self.config.pop("stats_off", None)
        if remapped is not None:
            self.config["stats_off"] = remapped
        if ranked:
            raise ValueError("ranked matches cannot use teams")
        self.base = base
        self.name = name or base
        # One sub-game per TEAM (shared remaining).
        self.games = [_make(base, self._side_config()) for _ in range(2)]
        self.metric_kind = self.games[0].metric_kind
        self.target_ring = getattr(self.games[0], "target_ring", None)
        self.legs_to_win = int(legs_to_win)
        self.elo = bool(elo)
        self.ranked = False
        self.per_player_stats = not elo
        self.legged = self.legs_to_win > 1 or elo
        self.legs = [0, 0]
        self._winner = None
        self._last_thrower = None
        self._visit_darts = 0
        self._done = None
        # Seat index into self.players (0..3). Leg openers cycle from leg_starter, then +1 each leg
        # (A1→B1→A2→B2… so every player opens once across four legs). Honour config/bull-off
        # leg_starter the same way MultiPlayer does.
        self._set_leg_opener(int(leg_starter or 0) % 4)

    def _side_config(self):
        cfg = dict(self.config)
        # Team scores are uniform — ignore per-player handicap lists for sides.
        start = cfg.get("start", 501)
        if isinstance(start, (list, tuple)):
            cfg["start"] = int(start[0]) if start else 501
        do = cfg.get("double_out", True)
        if isinstance(do, (list, tuple)):
            cfg["double_out"] = bool(do[0]) if do else True
        return cfg

    @classmethod
    def init_from(cls, mode, config, legs_to_win=1, elo=False, name=None,
                  ranked=False, leg_starter=0):
        cfg = dict(config or {})
        teams = cfg.get("teams")
        return cls(mode, teams, cfg, legs_to_win=legs_to_win, elo=elo, name=name,
                   ranked=ranked, leg_starter=leg_starter)

    def _team_of_seat(self, seat: int) -> int:
        # seats 0,2 → team 0; seats 1,3 → team 1
        return seat % 2

    def _set_leg_opener(self, leg_index: int) -> None:
        """Leg n opens with seat (n % 4): A1, B1, A2, B2 — every player opens once."""
        self._leg_index = int(leg_index)
        self.leg_starter = self._leg_index % 4
        self.cur = self.leg_starter

    @property
    def current_player(self):
        return self.players[self.cur] if not self.is_over else None

    @property
    def current_team(self):
        return self._team_of_seat(self.cur) if not self.is_over else None

    def team_scores(self) -> list[int]:
        return [g.score for g in self.games]

    def _active_game(self):
        return self.games[self._team_of_seat(self.cur)]

    @property
    def dart_in_visit(self) -> int:
        """Active side's visit dart count — resume/install paths read this like Cricket."""
        return int(getattr(self._active_game(), "dart_in_visit", 0) or 0)

    def _next_seat(self, i: int) -> int:
        return (i + 1) % 4

    def apply_throw(self, t):
        if not self.legged:
            return self._apply_casual(t)
        return self._apply_legged(t)

    def _stamp_player(self, events):
        who = self.players[self.cur]
        for e in events:
            if e.type == "score_update" and "player" not in e.payload:
                e.payload["player"] = who
            if e.type == "bust" and "player" not in e.payload:
                e.payload["player"] = who
        return events

    def _apply_casual(self, t):
        i = self.cur
        self._visit_darts += 1
        self._last_thrower = i
        return self._stamp_player(self._active_game().apply_throw(t))

    def _apply_legged(self, t):
        if self.is_over:
            return []
        i = self.cur
        self._last_thrower = i
        sub = self._active_game()
        events = self._stamp_player(sub.apply_throw(t))
        won = any(e.type == "game_over" and e.payload.get("won") for e in events)
        if won:
            return self._win_leg(self._team_of_seat(i), events)
        if any(e.type == "round_complete" for e in events):
            self.cur = self._next_seat(i)
        return events

    def _win_leg(self, team_i, events):
        from trainer.games.base import GameEvent
        solo_over = next(e for e in events if e.type == "game_over")
        leg_info = {"leg": sum(self.legs) + 1, "darts": self.games[team_i].darts,
                    "finish": solo_over.payload.get("finish"),
                    "out": solo_over.payload.get("out", "double"),
                    "winner_team": team_i,
                    "winner": self.players[self.cur]}  # individual who checked out
        events = [e for e in events if e.type != "game_over"]
        self.legs[team_i] += 1
        if self.legs[team_i] >= self.legs_to_win:
            self._winner = team_i
            events.append(GameEvent("game_over", {
                "winner": self.teams[team_i][0],   # team label via first member
                "winner_team": team_i,
                "teams": [list(t) for t in self.teams],
                "legs": list(self.legs), "metric": 0,
                "leg": leg_info["leg"], "leg_darts": leg_info["darts"],
                "finish": leg_info["finish"], "out": leg_info["out"],
                "thrower": leg_info["winner"],
            }))
            return events
        events.append(GameEvent("leg_complete", {
            "winner": leg_info["winner"], "winner_team": team_i,
            "legs": list(self.legs), **{k: leg_info[k] for k in ("leg", "darts", "finish", "out")},
        }))
        self._bank_leg()
        self.games = [_make(self.base, self._side_config()) for _ in range(2)]
        self._set_leg_opener(self._leg_index + 1)
        self._last_thrower = None
        return events

    def _bank_leg(self) -> None:
        done = getattr(self, "_done", None) or [[0, 0, 0, 0] for _ in self.games]
        for j, g in enumerate(self.games):
            t = g.leg_totals() if hasattr(g, "leg_totals") else (0, 0, 0, 0)
            done[j] = [a + b for a, b in zip(done[j], t)]
        self._done = done

    def new_visit(self):
        if self.legged:
            last = self._last_thrower
            self._last_thrower = None
            sub = self._active_game()
            if getattr(sub, "dart_in_visit", 0) > 0:
                sub.new_visit()
                self.cur = self._next_seat(self.cur)
            elif last is not None:
                g = self.games[self._team_of_seat(last)]
                fn = getattr(g, "catch_up_display", None)
                if callable(fn):
                    fn()
            return
        g = self._active_game()
        if hasattr(g, "new_visit"):
            g.new_visit()
        self.catch_up_display()
        self._visit_darts = 0
        # Casual race: if a team finished, the match is over (no FFA catch-up).
        self.cur = self._next_seat(self.cur)
        self._last_thrower = None

    def commit_visit_end(self):
        if not self.legged or self.is_over:
            return
        sub = self._active_game()
        if getattr(sub, "dart_in_visit", 0) > 0:
            if hasattr(sub, "new_visit"):
                sub.new_visit()
            self.cur = self._next_seat(self.cur)

    def catch_up_display(self) -> None:
        """Resume/replay: release a held display without rotating the seat."""
        g = self._active_game()
        fn = getattr(g, "catch_up_display", None)
        if callable(fn):
            fn()
            return
        pull = getattr(g, "new_visit", None)
        if callable(pull):
            pull()

    @property
    def display_current(self):
        if self.legged and self._last_thrower is not None and not self.is_over:
            return self._last_thrower
        return self.cur

    @property
    def current_target(self):
        return self._active_game().current_target

    @property
    def display_target(self):
        g = self._active_game()
        return getattr(g, "display_target", g.current_target)

    def plan(self, darts_left):
        p = getattr(self._active_game(), "plan", None)
        return p(darts_left) if p else []

    def plan_kind(self, darts_left):
        pk = getattr(self._active_game(), "plan_kind", None)
        return pk(darts_left) if pk else None

    def throw_context(self):
        i = self.cur
        ti = self._team_of_seat(i)
        sub = self.games[ti]
        ctx = dict(sub.throw_context() or {})
        opp = self.games[1 - ti]
        ctx.update({
            "thrower": self.players[i],
            "team": ti,
            "teams": [list(t) for t in self.teams],
            "opponent_remaining": getattr(opp, "score", None),
        })
        if self.legged:
            ctx["leg"] = sum(self.legs) + 1
        return ctx

    @property
    def is_over(self):
        if self.legged:
            return self._winner is not None
        return any(g.is_over for g in self.games)

    @property
    def metric(self):
        return 0.0 if self.legged else float(self._active_game().metric)

    @property
    def result(self):
        if self.legged and self._winner is not None:
            w = self._winner
            return self.teams[w], self.teams[1 - w]
        if not self.legged:
            for i, g in enumerate(self.games):
                if g.is_over and getattr(g, "_won", False):
                    return self.teams[i], self.teams[1 - i]
        return None

    def scoreboard(self):
        from trainer.games.base import scoreboard
        if self.is_over:
            return scoreboard(0, "match over" if self.legged else "game over")
        dc = self.display_current
        ti = self._team_of_seat(dc)
        return scoreboard(self.games[ti].score, self.players[dc],
                          "legs " + "-".join(str(x) for x in self.legs) if self.legged else
                          " + ".join(self.teams[ti]))

    def _team_view(self, ti: int) -> dict:
        g = self.games[ti]
        return {
            "team": ti,
            "players": list(self.teams[ti]),
            "score": g.score,
            "scoreboard": g.scoreboard(),
            "darts": g.darts,
            "three_dart_avg": getattr(g, "three_dart_avg", None),
            "first9": getattr(g, "first9", None),
        }

    def state(self):
        dc = self.display_current
        dti = self._team_of_seat(dc) if not self.is_over else None
        out = {
            "game": self.name,
            "teams": [list(t) for t in self.teams],
            "players": list(self.players),
            "current": self.cur,
            "current_player": self.current_player,
            "current_team": self.current_team,
            "display_current": dc,
            "display_current_player": (self.players[dc] if not self.is_over else None),
            "display_current_team": dti,
            "remaining": self.team_scores(),
            "per_team": [self._team_view(0), self._team_view(1)],
            "legs": list(self.legs) if self.legged else None,
            "legs_to_win": self.legs_to_win if self.legged else None,
            "leg_starter": self.leg_starter if self.legged else None,
            "ranked": False,
            "start": getattr(self.games[0], "start", None),
            "out": getattr(self.games[0], "out", None),
            "winner": (self.teams[self._winner][0] if self._winner is not None else
                       (self.teams[next(i for i, g in enumerate(self.games) if g.is_over)][0]
                        if self.is_over and any(g.is_over for g in self.games) else None)),
            "winner_team": self._winner if self.legged else (
                next((i for i, g in enumerate(self.games) if g.is_over), None) if self.is_over else None),
            "score": self._active_game().score if not self.is_over else 0,
            "is_over": self.is_over,
            "multiplayer": True,
        }
        return out
