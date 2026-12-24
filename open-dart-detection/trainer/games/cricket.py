"""Cricket (American) — close 20·19·18·17·16·15·Bull (or Random / Hidden numbers).

One mode string (`cricket`); three variants selected at setup and stamped on highscores as
`variant:<name>` tags (0.5.0 tag grammar — boards stay one family, scopes don't mix variants):

  * **score** — extra marks after you close score points for YOU while an opponent is open.
    Win: all closed AND points ≥ every opponent. Metric higher_better (points).
  * **noscore** — marks only; first to close all seven wins. Metric lower_better (darts).
  * **cutthroat** — extra marks after you close dump points onto EVERY opponent still open on
    that number. Win: all closed AND points ≤ every opponent. Metric lower_better (points).

Numbers: `targets_mode` standard | random | hidden. Random/Hidden pick 6 unique
sectors from 1–20 + Bull; Hidden keeps column headers as `?` until a hit reveals them.
Resolved `targets` are written back onto the caller's config at init so resume replays the
same board. Random/Hidden never post to competitive highscores (pipeline.score).

Marks: single = 1, double = 2, triple = 3. Bull: outer (25) = 1, inner (50) = 2.
Shared board state (not MultiPlayer-over-solo). Turn rotates on the pull / 3rd dart.
"""
from __future__ import annotations

import random
from typing import Any

from trainer.games.base import DARTS_PER_VISIT, GameEvent, MetricKind, scoreboard, Throw
from trainer.games.marks import MARKS_TO_CLOSE, marks_from_throw

TARGETS: list = [20, 19, 18, 17, 16, 15, "Bull"]
VARIANTS = ("score", "noscore", "cutthroat")
TARGETS_MODES = ("standard", "random", "hidden")
VARIANT_TAG = "variant:%s"  # highscore tag grammar: boards stay one family


def _tgt_label(t) -> str:
    return "BULL" if t == "Bull" else str(t)


def normalize_variant(v) -> str:
    """Map legacy scoring bool / mode aliases onto score|noscore|cutthroat."""
    if v in VARIANTS:
        return v
    if v is False or v == "false" or v == 0:
        return "noscore"
    if v is True or v == "true" or v == 1:
        return "score"
    s = str(v or "score").strip().lower().replace("-", "").replace("_", "")
    if s in ("noscore", "noscale", "marks"):
        return "noscore"
    if s in ("cutthroat", "cut"):
        return "cutthroat"
    return "score"


def normalize_targets_mode(m) -> str:
    s = str(m or "standard").strip().lower().replace("-", "").replace("_", "")
    return s if s in TARGETS_MODES else "standard"


def generate_targets(seed: int | None = None) -> list:
    """Six unique sectors from 1–20 (sorted descending) + Bull."""
    rng = random.Random(seed)
    nums = rng.sample(range(1, 21), 6)
    nums.sort(reverse=True)
    return nums + ["Bull"]


def normalize_targets(targets) -> list:
    """Validate an explicit 7-target list (6 unique ints 1–20 + Bull); preserve order."""
    if not isinstance(targets, (list, tuple)) or len(targets) != 7:
        raise ValueError("cricket targets must be 6 numbers + Bull")
    out: list = []
    seen: set = set()
    bull = False
    for raw in targets:
        if raw in ("Bull", "BULL", "bull", 25, "25"):
            if bull:
                raise ValueError("cricket targets: Bull appears twice")
            bull = True
            out.append("Bull")
            continue
        try:
            n = int(raw)
        except (TypeError, ValueError) as e:
            raise ValueError("cricket targets: expected 1–20 or Bull, got %r" % (raw,)) from e
        if n < 1 or n > 20:
            raise ValueError("cricket targets: sector %d out of range" % n)
        if n in seen:
            raise ValueError("cricket targets: duplicate sector %d" % n)
        seen.add(n)
        out.append(n)
    if not bull or len(seen) != 6:
        raise ValueError("cricket targets must be 6 unique sectors 1–20 + Bull")
    return out


class Cricket:
    """American Cricket — score / noscore / cutthroat via `variant`.

    Optional ``teams=[[A1,A2],[B1,B2]]``: two shared mark/point tables,
    throw order A1→B1→A2→B2, cut-throat coerced to score.
    """

    name = "cricket"
    metric_kind: MetricKind = "higher_better"     # per instance: the variant decides (below)

    def __init__(self, players: list[str] | None = None, variant: str = "score",
                 teams=None, targets_mode: str = "standard", targets=None,
                 seed: int | None = None, leg_starter: int = 0):
        self.teams = None
        if teams is not None:
            from trainer.games.teams import throw_order, validate_teams
            wire = list(players) if players else throw_order(teams)
            self.teams = validate_teams(teams, wire)
            self.players = throw_order(self.teams)
            variant = normalize_variant(variant)
            if variant == "cutthroat":
                variant = "score"                   # 2 sides: cut-throat ≡ score
        else:
            self.players = list(players) if players else ["Player 1"]
            if not self.players:
                self.players = ["Player 1"]
            if len(self.players) > 4:
                raise ValueError("cricket supports at most 4 players")
        self.variant = normalize_variant(variant)
        self.scoring = self.variant in ("score", "cutthroat")   # any points-on-the-board form
        self.cutthroat = self.variant == "cutthroat"
        self.metric_kind = "higher_better" if self.variant == "score" else "lower_better"
        self.targets_mode = normalize_targets_mode(targets_mode)
        if self.targets_mode == "standard":
            self.targets = list(TARGETS)
        elif targets is not None:
            self.targets = normalize_targets(targets)   # resume: keep the exact board
        else:
            self.targets = generate_targets(seed)
        # Hidden: all seven start secret; standard/random show every header.
        self.revealed = ([False] * len(self.targets) if self.targets_mode == "hidden"
                         else [True] * len(self.targets))
        # Sides: one row per team (2) or per player (FFA).
        self._n_sides = 2 if self.teams else len(self.players)
        m = len(self.targets)
        self.marks = [[0] * m for _ in range(self._n_sides)]
        self.points = [0] * self._n_sides
        # Who throws first: a seat in throw order; 0 unless a coin flip or a
        # bull-off chose another.
        self.cur = int(leg_starter or 0) % len(self.players)
        self._last_thrower: int | None = None      # see display_current
        self.dart_in_visit = 0
        # Darts stay per thrower so individual attribution / personal averages work.
        self.darts = [0] * len(self.players)
        self._side_darts = [0] * self._n_sides
        self._winner: int | None = None
        self._over = False

    @classmethod
    def init(cls, config: dict) -> "Cricket":
        players = config.get("players") or None
        if players is None and config.get("player"):
            players = [config["player"]]
        # Prefer explicit variant; fall back to legacy scoring= bool / mode aliases.
        if "variant" in config:
            variant = config["variant"]
        elif config.get("scoring") is False or config.get("_noscore"):
            variant = "noscore"
        elif config.get("cutthroat") or config.get("scoring") == "cutthroat":
            variant = "cutthroat"
        else:
            variant = "score" if config.get("scoring", True) else "noscore"
        seed = config.get("seed")
        if seed is not None:
            try:
                seed = int(seed)
            except (TypeError, ValueError):
                seed = None
        g = cls(players=players, variant=variant, teams=config.get("teams"),
                targets_mode=config.get("targets_mode", "standard"),
                targets=config.get("targets"), seed=seed,
                leg_starter=int(config.get("leg_starter") or 0))
        # Persist the resolved board onto the caller's config so game_resume / stats.db
        # replay the exact same seven targets after a restart.
        if g.targets_mode in ("random", "hidden"):
            config["targets_mode"] = g.targets_mode
            config["targets"] = list(g.targets)
        return g

    @property
    def variant_tag(self) -> str:
        """Tag stamped on every highscore for this run — separates boards without new mode keys."""
        return VARIANT_TAG % self.variant

    # --- board helpers -------------------------------------------------------------------------
    def _side(self, seat: int) -> int:
        """Mark/point row for this thrower seat (team index when teams are set)."""
        if self.teams is None:
            return seat
        return seat % 2

    def _side_label(self, si: int) -> str:
        if self.teams is not None:
            return " + ".join(self.teams[si])
        return self.players[si]

    def _idx(self, target) -> int:
        return self.targets.index(target)

    def _closed(self, si: int, ti: int) -> bool:
        return self.marks[si][ti] >= MARKS_TO_CLOSE

    def all_closed(self, si: int) -> bool:
        return all(self._closed(si, ti) for ti in range(len(self.targets)))

    def _anyone_open(self, ti: int, except_si: int) -> bool:
        return any(not self._closed(j, ti) for j in range(self._n_sides) if j != except_si)

    def _open_opponents(self, ti: int, except_si: int) -> list[int]:
        return [j for j in range(self._n_sides)
                if j != except_si and not self._closed(j, ti)]

    def _apply_marks(self, si: int, target, n_marks: int, pts_if_extra: int) -> dict:
        """Apply n_marks for side si on target. Returns a summary dict for events."""
        ti = self._idx(target)
        before = self.marks[si][ti]
        scored = 0          # points this throw added to SOMEONE (self or dumped)
        dumped_to: list[str] = []
        remaining = n_marks
        need = max(0, MARKS_TO_CLOSE - before)
        used_to_close = min(need, remaining)
        remaining -= used_to_close
        self.marks[si][ti] = before + used_to_close

        if remaining > 0 and self.variant != "noscore" and self._closed(si, ti):
            unit = pts_if_extra // n_marks if n_marks else 0
            extra_pts = unit * remaining
            if extra_pts and self._anyone_open(ti, si):
                if self.cutthroat:
                    # Each open opponent eats the full extra (classic cut-throat dump).
                    for j in self._open_opponents(ti, si):
                        self.points[j] += extra_pts
                        dumped_to.append(self._side_label(j))
                    scored = extra_pts  # per-opponent amount (UI: "dumped N")
                else:
                    self.points[si] += extra_pts
                    scored = extra_pts
            self.marks[si][ti] += remaining
            remaining = 0
        elif remaining > 0:
            self.marks[si][ti] += remaining
            remaining = 0
        return {"target": target, "marks_added": n_marks, "closed": self._closed(si, ti),
                "points_scored": scored, "dumped_to": dumped_to,
                "marks": min(self.marks[si][ti], MARKS_TO_CLOSE)}

    def _check_win(self) -> bool:
        if self._over:
            return True
        for i in range(self._n_sides):
            if not self.all_closed(i):
                continue
            if self.variant == "score":
                ok = all(self.points[i] >= self.points[j]
                         for j in range(self._n_sides) if j != i)
            elif self.variant == "cutthroat":
                ok = all(self.points[i] <= self.points[j]
                         for j in range(self._n_sides) if j != i)
            else:  # noscore
                ok = True
            if ok:
                self._winner = i
                self._over = True
                return True
        return False

    # --- throw / visit -------------------------------------------------------------------------
    def apply_throw(self, t: Throw) -> list[GameEvent]:
        if self._over:
            return []
        pi = self.cur
        si = self._side(pi)
        self._last_thrower = pi        # display holds on the thrower until the PULL
        self.darts[pi] += 1
        self._side_darts[si] += 1
        self.dart_in_visit += 1
        target, n_marks, pts = marks_from_throw(t, self.targets)
        detail: dict[str, Any] = {"target": None, "marks_added": 0, "closed": False,
                  "points_scored": 0, "dumped_to": []}
        if target is not None and n_marks > 0:
            detail = self._apply_marks(si, target, n_marks, pts)
            if self.targets_mode == "hidden":
                self.revealed[self._idx(target)] = True
        evs = [GameEvent("score_update", {
            "dart": t.score, "player": self.players[pi],
            "team": si if self.teams is not None else None,
            "hit": detail["marks_added"] > 0,
            "marks_added": detail["marks_added"],
            "points_scored": detail["points_scored"],
            "dumped_to": detail.get("dumped_to") or [],
            "target": detail.get("target"),
            "closed": detail.get("closed", False),
            "score": self.points[si] if self.scoring else self._closed_count(si),
            "variant": self.variant,
        })]
        if self._check_win() and (w := self._winner) is not None:
            win_name = (self.teams[w][0] if self.teams is not None else self.players[w])
            win_metric = (self.points[w] if self.scoring
                          else (self._side_darts[w] if self.teams is not None else self.darts[w]))
            evs.append(GameEvent("game_over", {
                "winner": win_name,
                "winner_team": w if self.teams is not None else None,
                "score": win_metric,
                "metric": self.metric,
                "variant": self.variant,
                "scoring": self.scoring,
                "points": list(self.points),
                "thrower": self.players[pi],
            }))
            return evs
        if self.dart_in_visit >= DARTS_PER_VISIT:
            self.dart_in_visit = 0
            if len(self.players) > 1:
                self.cur = (self.cur + 1) % len(self.players)
            evs.append(GameEvent("round_complete", {
                "next_player": self.players[self.cur],
            }))
        return evs

    def _end_visit(self) -> None:
        """Rotation half of a visit ending: reset the counter and pass the turn if the visit
        was SHORT (a full 3-dart visit already rotated inside apply_throw)."""
        if self._over:
            return
        if self.dart_in_visit > 0:
            self.dart_in_visit = 0
            if len(self.players) > 1:
                self.cur = (self.cur + 1) % len(self.players)

    def new_visit(self) -> None:
        """The PULL: the board is empty, so the next thrower may be shown.

        THE only place _last_thrower is cleared. commit_visit_end must NOT clear it — that
        fires at the ✓ Confirm button, with the darts still standing in the board, which is
        precisely the moment both complained about."""
        if self._over:
            return
        self._last_thrower = None
        self._end_visit()

    def commit_visit_end(self) -> None:
        self._end_visit()

    def _closed_count(self, pi: int) -> int:
        return sum(1 for ti in range(len(self.targets)) if self._closed(pi, ti))

    # --- views ---------------------------------------------------------------------------------
    @property
    def current_target(self):
        return None

    @property
    def target_ring(self):
        return None

    @property
    def current_player(self):
        return self.players[self.cur] if not self._over else None

    @property
    def current_team(self):
        if self.teams is None or self._over:
            return None
        return self._side(self.cur)

    @property
    def display_current(self):
        """Index of the player to SHOW at the oche — display only; turn logic stays on `cur`.

        `cur` rotates on the THIRD dart (apply_throw), while that player's darts are still
        standing in the board, so a bare `cur` flips the highlight to the next player before
        anybody has pulled anything. MultiPlayer already holds the highlight until the pull; cricket is
        not wrapped in MultiPlayer (it owns shared marks across players), so it never
        inherited the fix and the same complaint came back: "the player-indicator
        switches before pulling the darts, right after scoring dart 3"."""
        if self._last_thrower is not None and not self._over:
            return self._last_thrower
        return self.cur

    @property
    def display_current_player(self):
        return None if self._over else self.players[self.display_current]

    @property
    def is_over(self) -> bool:
        return self._over

    @property
    def metric(self) -> float:
        i = self._winner if self._winner is not None else self._side(self.cur)
        if self.variant == "noscore":
            return float(self._side_darts[i] if self.teams is not None else self.darts[i])
        return float(self.points[i])

    def player_metric(self, i: int) -> float:
        """Per-thrower highscore metric; teams map seat → side (mirror ``player_view``)."""
        si = self._side(i)
        if self.variant == "noscore":
            if self.teams is not None:
                return float(self._side_darts[si])
            return float(self.darts[i])
        return float(self.points[si])

    @property
    def result(self):
        if self._winner is None:
            return None
        if self.teams is not None:
            w = self._winner
            return self.teams[w], self.teams[1 - w]
        if len(self.players) != 2:
            return None
        return self.players[self._winner], self.players[1 - self._winner]

    def throw_context(self) -> dict:
        if self._over:
            return {}
        si = self._side(self.cur)
        ctx = {"thrower": self.players[self.cur], "variant": self.variant,
               "scoring": self.scoring, "dart_in_visit": self.dart_in_visit,
               "points": self.points[si],
               "closed": self._closed_count(si)}
        if self.teams is not None:
            ctx["team"] = si
            ctx["teams"] = [list(t) for t in self.teams]
        return ctx

    def plan(self, darts_left: int) -> list[str]:
        return []

    def _round_of(self, i: int) -> int:
        """Visits this player has STARTED: darts 1-3 are round 1, 4-6 round 2 … (0 darts: 1).
        Not darts//3+1 — that flips to the next round while the third dart still stands."""
        return max(1, (self.darts[i] + DARTS_PER_VISIT - 1) // DARTS_PER_VISIT)

    def scoreboard(self) -> dict:
        label = {"score": "score", "noscore": "no-score",
                 "cutthroat": "cut-throat"}[self.variant]
        si = self._side(self.display_current) if not self._over else (self._winner or 0)
        if self._over:
            w = (self._side_label(self._winner) if self._winner is not None else "?")
            if self.variant == "noscore":
                darts = (self._side_darts[self._winner or 0] if self.teams is not None
                         else self.darts[self._winner or 0])
                return scoreboard(darts, "darts", "%s wins" % w, label)
            return scoreboard(self.points[self._winner or 0], "final", "%s wins" % w, label)
        if self.variant == "noscore":
            # fewest rounds IS the goal — keep the round on screen.
            return scoreboard(self._closed_count(si), "closed",
                              self.players[self.cur], "Rd %d" % self._round_of(self.cur), label)
        return scoreboard(self.points[si], self.players[self.cur],
                          "%d/7 closed" % self._closed_count(si), label)

    def standings(self):
        rows = []
        for i in range(self._n_sides):
            rows.append({"player": self._side_label(i), "metric": self.player_metric(i),
                         "label": "%d/7" % self._closed_count(i),
                         **({"team": i, "players": list(self.teams[i])} if self.teams else {})})
        rev = self.metric_kind == "higher_better"
        if self.variant == "noscore":
            # CLOSED COUNT FIRST, darts only as the tiebreak — at game over as well as during
            # the game. noscore's metric is darts-to-close-all-seven and it is `lower_better`,
            # so a plain metric sort hands rank 1 to whoever has thrown FEWEST darts: the game
            # ends mid-visit, so that is the LOSER (0/7 outranked 7/7).
            # Same principle as MultiPlayer.standings' finishers-first: a metric only compares
            # like with like.
            rows.sort(key=lambda r: (
                -self._closed_count(next(i for i in range(self._n_sides)
                                         if self._side_label(i) == r["player"])),
                r["metric"]))
        else:
            rows.sort(key=lambda r: r["metric"], reverse=rev)
        for rank, r in enumerate(rows, 1):
            r["rank"] = rank
        return rows

    def player_view(self, i: int) -> dict:
        """FFA per-player view, or thrower view (marks from their side) when teams are set."""
        si = self._side(i)
        marks_disp = [min(self.marks[si][ti], MARKS_TO_CLOSE) for ti in range(len(self.targets))]
        closed = [self._closed(si, ti) for ti in range(len(self.targets))]
        if self.variant == "noscore":
            sb = scoreboard("%d/7" % self._closed_count(si), "closed")
            score = self._closed_count(si)
        else:
            sb = scoreboard(self.points[si], "%d/7" % self._closed_count(si))
            score = self.points[si]
        return {
            "player": self.players[i],
            "team": si if self.teams is not None else None,
            "marks": marks_disp,
            "closed": closed,
            "closed_count": self._closed_count(si),
            "points": self.points[si],
            "darts": self.darts[i],
            "score": score,
            "scoreboard": sb,
        }

    def team_view(self, si: int) -> dict:
        marks_disp = [min(self.marks[si][ti], MARKS_TO_CLOSE) for ti in range(len(self.targets))]
        closed = [self._closed(si, ti) for ti in range(len(self.targets))]
        if self.variant == "noscore":
            sb = scoreboard("%d/7" % self._closed_count(si), "closed")
            score = self._closed_count(si)
        else:
            sb = scoreboard(self.points[si], "%d/7" % self._closed_count(si))
            score = self.points[si]
        return {
            "team": si,
            "players": list(self.teams[si]) if self.teams else [self.players[si]],
            "marks": marks_disp,
            "closed": closed,
            "closed_count": self._closed_count(si),
            "points": self.points[si],
            "darts": self._side_darts[si],
            "score": score,
            "scoreboard": sb,
        }

    def state(self) -> dict:
        si = self._side(self.cur) if not self._over else (self._winner or 0)
        out = {
            "game": self.name,
            "multiplayer": len(self.players) > 1,
            "variant": self.variant,
            "scoring": self.scoring,
            "cutthroat": self.cutthroat,
            "targets_mode": self.targets_mode,
            "revealed": list(self.revealed),
            "players": self.players,
            "current": self.cur,
            "current_player": self.current_player,
            "current_team": self.current_team,
            "display_current": self.display_current,
            "display_current_player": self.display_current_player,
            "targets": [_tgt_label(t) for t in self.targets],
            "per_player": [self.player_view(i) for i in range(len(self.players))],
            "standings": self.standings(),
            "dart_in_visit": self.dart_in_visit,
            # the generic "Rd N · M darts" status line reads these — for the player
            # whose darts are on the board (display_current), like every other per-player field.
            "darts": self.darts[self.display_current],
            "round": self._round_of(self.display_current),
            "winner": (self._side_label(self._winner) if self._winner is not None else None),
            "winner_team": self._winner if (self.teams is not None and self._winner is not None)
            else None,
            "score": self.points[si] if self.scoring else self._closed_count(si),
            "is_over": self._over,
        }
        if self.teams is not None:
            out["teams"] = [list(t) for t in self.teams]
            out["per_team"] = [self.team_view(0), self.team_view(1)]
        return out
