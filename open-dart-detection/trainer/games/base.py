"""Common types + scoring helper for the training games.

Games are pure: they consume scored throws (the (score, sector, ring) output of
calibration.board_model.score_at / board_geometry.score_parts) and emit events +
serializable state. No I/O, no cv2, no FastAPI -> fully unit-testable.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Mapping, Optional, Protocol, runtime_checkable

# A target a game can ask the UI to highlight; numbers 1..20 or the literal "Bull".
Target = Optional[object]  # int | "Bull" | None
# The two closed vocabularies every game compares against. A typo in `t.ring == "doubel"` is then a
# type error, not a branch that silently never runs.
Ring = Literal["triple", "double", "single", "bull", "25", "miss"]
MetricKind = Literal["higher_better", "lower_better"]   # how the leaderboard sorts


@dataclass(frozen=True)
class Throw:
    """A confirmed, scored dart handed to a game.

    score: "T20" | "D19" | "S5" | "BULL" | "25" | "MISS"
    sector: dartboard number 1..20 (the angular wedge; defined even for bull/miss) -- except a
        BOUNCE, which has no resting position: sector is None there too.
    ring: one of Ring
    """
    score: str
    sector: Optional[int]
    ring: Ring
    x: Optional[float] = None     # board-mm contact (for CV-only drills like Group Builder)
    y: Optional[float] = None


@dataclass
class GameEvent:
    """One UI-facing event. type in:
    score_update | target_change | round_complete | bust | game_over
    """
    type: str
    payload: dict = field(default_factory=dict)


def points(score: str) -> int:
    """Numeric value of a score string (T20->60, D19->38, S5->5, BULL->50, 25->25, MISS->0)."""
    if score == "BULL":
        return 50
    if score == "25":
        return 25
    if score == "MISS":
        return 0
    mult = {"S": 1, "D": 2, "T": 3}[score[0]]
    return mult * int(score[1:])


DARTS_PER_VISIT = 3   # a visit = 3 darts, then pull — the physical turn shared by every game


# Rules an x01 may set per player: one value for everybody, or a list with one per seat.
PER_SEAT = {"start": 501, "double_out": True, "double_in": False}


def player_config(config, i: int) -> dict:
    """The game's config as seat `i` plays it: a list of starts, double outs or double ins gives
    that seat's own value; single values pass through untouched."""
    cfg = dict(config or {})
    for key, default in PER_SEAT.items():
        v = cfg.get(key)
        if isinstance(v, (list, tuple)):
            own = v[i] if i < len(v) else default
            cfg[key] = int(own) if key == "start" else bool(own)
    return cfg


def started_round(darts: int) -> int:
    """Visits this player has STARTED: darts 1–3 are round 1, 4–6 round 2 (0 darts: 1).

    Not ``darts // 3 + 1`` — that flips to the next round while the third dart still stands
    (cricket `_round_of`)."""
    n = int(darts or 0)
    return max(1, (n + DARTS_PER_VISIT - 1) // DARTS_PER_VISIT)


def dart_round(darts: int, held: bool = False) -> int:
    """Round the UI paints from a dart count. After a full visit, `held` keeps the completed
    round on screen until the pull; once pulled, a completed visit reads as the next round."""
    n = int(darts or 0)
    if held and n > 0 and n % DARTS_PER_VISIT == 0:
        return n // DARTS_PER_VISIT
    return max(1, n // DARTS_PER_VISIT + 1) if n else 1


def display_held(game) -> bool:
    """True when the display is still pinned to a completed visit until the pull.

    Resume / replay call this after the last committed visit: a completed visit leaves
    `display_target` (or the held round) behind the live game, and catching the display up
    must not rotate a MultiPlayer seat."""
    if game is None:
        return False
    cur_t = getattr(game, "current_target", None)
    if getattr(game, "display_target", cur_t) != cur_t:
        return True
    live = getattr(game, "live_round", None)
    shown = getattr(game, "round", None)
    if shown is None:
        st = game.state() if hasattr(game, "state") else None
        shown = st.get("round") if isinstance(st, dict) else None
    if live is not None and shown is not None and live != shown:
        return True
    subs = getattr(game, "games", None)
    if isinstance(subs, (list, tuple)):
        return any(display_held(g) for g in subs)
    return False


def catch_up_display(game) -> None:
    """Release a held display after replay. Prefers `catch_up_display` so MultiPlayer can
    move the highlight without rotating; otherwise `new_visit` (solo games: display-only
    once the visit is already closed)."""
    if game is None:
        return
    fn = getattr(game, "catch_up_display", None)
    if callable(fn):
        fn()
        return
    if display_held(game):
        pull = getattr(game, "new_visit", None)
        if callable(pull):
            pull()


def before_open(score: str, facts: Mapping[str, Any] | None) -> bool:
    """Double-In: thrown while the player still needed a double (`facts` is the dart's
    throw_context) and not one itself. It counts as thrown and scores nothing."""
    return bool((facts or {}).get("needs_double_in")) and not (score == "BULL" or str(score).startswith("D"))


def dart_points(score: str, facts: Mapping[str, Any] | None = None) -> int:
    """What the dart was worth to its player: points(), and nothing before the opening double."""
    return 0 if before_open(score, facts) else points(score)


def is_double_out(t: Throw) -> bool:
    """A valid checkout dart: a double, or the double-bull (50). Shared by x01 / match501 / checkout."""
    return t.ring in ("double", "bull")


def target_label(target: Target, ring: str | None = None) -> str:
    """"D20" | "T20" | "7" | "BULL" | "" — a target as a human writes it."""
    if target is None:
        return ""
    if target == "Bull":
        return "BULL"
    return ("D" if ring == "double" else "T" if ring == "triple" else "") + str(target)


def scoreboard(value, *parts, info: str | None = None, tone: str | None = None) -> dict:
    """The score field, as THIS game wants it shown: one big `value` + a small context `label`,
    plus an optional short `info` line the UI paints under the big number when nothing else
    (the 3-dart average) claims that row — Checkout's "out 42", Treble-until's
    dart count. Numbers-first, two or three words at most: the row is narrow and truncates.

    Optional `tone` is `"ok"` or `"danger"`: the UI paints the big number in that ink
    (Checkout / Finishing 50 live remainder). Other games omit it.

    Every game defines its own — because "the score" is not one thing. Bob's 27 counts down from 27
    in ±2N steps; Around the Clock has no score at all and only a next target; 501 counts down;
    Group Builder scores in millimetres. The UI just renders what the game hands it, so adding a game
    never means touching the frontend (and a game can never quietly lose its score off the screen,
    which is exactly what happened to Bob's 27).
    """
    sb = {"value": "—" if value is None else value,
          "label": " · ".join(str(p) for p in parts if p not in (None, "", False))}
    if info:
        sb["info"] = info
    if tone in ("ok", "danger"):
        sb["tone"] = tone
    return sb


@runtime_checkable
class GameMode(Protocol):
    """A registry entry (registry.GAMES[mode]): builds the mode's Game from its config. Usually
    the game class itself, through a classmethod `init`."""

    name: str

    def init(self, config: dict) -> "Game": ...


@runtime_checkable
class Game(Protocol):
    """Structural interface every running game implements (consumed by the server engine) —
    including composites built around other games (MultiPlayer). How one is BUILT is GameMode's
    job: the registry holds modes, a session holds a Game."""

    name: str

    @property
    def metric_kind(self) -> MetricKind: ...   # a class attribute on most games, an instance one
                                                # on MultiPlayer — read-only either way

    def apply_throw(self, t: Throw) -> list[GameEvent]: ...

    @property
    def current_target(self) -> Target: ...

    def state(self) -> dict: ...

    @property
    def is_over(self) -> bool: ...

    @property
    def metric(self) -> float | None: ...

    def scoreboard(self) -> dict: ...
    #   How THIS game's score field reads: {"value": <the big number>, "label": <small context>}.
    #   The game owns it, because "the score" is NOT one thing: Bob's 27 moves ±2N from 27, 501 counts
    #   down to zero, Group Builder scores millimetres of spread, and Around the Clock has no points
    #   at all — it races on DART COUNT (fewer is better). The UI renders this blindly and knows
    #   nothing about any mode, so adding a game never touches the frontend — and a game cannot
    #   quietly end up with no score on screen, which is exactly what happened to Bob's 27 while the
    #   UI was deciding the rule on everyone's behalf.
    #   Build it with base.scoreboard(value, *parts) + base.target_label(target, ring).

    # Optional extensions — the server accesses these defensively (getattr/hasattr); a game
    # implements only what it needs:
    #   target_ring: str | None       class attr: ring to highlight ("double"/"treble"); None = whole board
    #   def new_visit(self) -> None   reset visit-scoped state on a takeout/pull; MUST be idempotent
    #   def plan(self, darts_left)    what to throw next — shaded into the UI's empty dart slots
    #   board_key: str                highscore board this run posts to (default: `name`). Declare
    #                                 it when a CONFIG changes the achievable metric or its direction
    #                                 (custom checkout routes, "until N hits"): the board key is the
    #                                 only thing that separates leaderboards, and one foreign row
    #                                 wrecks the sort (shanghai_hit precedent).
    #   @property board_metric        what the highscore row sorts on (default: `metric`). Declare it
    #                                 when the board ranks on more than the game's score (Bob's 27:
    #                                 reach first, points as tie-breaker) — together with a board_key,
    #                                 and keep `metric` the plain score that stats and recaps read.
    #   @property current_player      head-to-head modes: the active player's name
    #   @property result              head-to-head modes: (winner, loser) once decided, for Elo
    #   @property won: bool           finished by WINNING (x01 checkout, a Shanghai), not just over —
    #                                 gates the achievement boards (x01_finish, shanghai_hit)
    #   def player_metric(i) / player_view(i) / all_closed(i)   per-player games scored on ONE
    #                                 board (cricket): player i's board metric, stats summary, and —
    #                                 for no-score cricket — whether they closed every number
    #   def throw_context(self) -> dict   PRE-apply stats context for the dart about to be thrown:
    #       what the player was facing. The server calls it BEFORE
    #       apply_throw and merges post-apply outcome facts (bust/counted/won/...) into it. Must
    #       be JSON-serializable and pure.
    #   Visit shape and display (any game):
    #   players: list[str]            multi-player games: names in seat order (head-to-head, cricket)
    #   @property display_target      the target to HIGHLIGHT — held until the pull so it does not
    #                                 jump on the 3rd dart (default: current_target)
    #   @property round / live_round  the round the UI paints (`state()["round"]`) holds until
    #                                 the pull; `live_round` is the scoring truth
    #   def catch_up_display()        resume/replay: release a held display without rotating
    #   @property display_current     the player to highlight, same hold rule (default: current_player)
    #   darts_per_visit: int          darts this visit holds (default 3; a bull-off round is 2)
    #   dart_in_visit: int            darts already thrown this visit (resume / slot display)
    #   def commit_visit_end()        a visit-end deferred to the pull (rotation, round close)
    #   bounce_rethrows: bool         a bounce-out is re-thrown, not counted as a dart (bull-off)
    #   variant: str / variant_tag    the config variant, posted as the board tag `variant:<v>`
    #   start: int                    x01: the start score (reported with a ranked Elo result)
    #   The MultiPlayer composite (several sub-games on one board; `per_player_stats = True`):
    #   games: list[Game]             one sub-game per player; `base` is their mode name
    #   cur: int                      seat index of the player to throw
    #   legs: list[int], legs_to_win, legged: bool, leg_starter: int   legged (match) play
    #   ranked: bool                  posts an Elo result at match end (needs `result`)
    #   def standings() -> list       per-player ranking for the end screen and the boards
    #   winner_idx: int | None        bull-off: the seat that won the starter phase
