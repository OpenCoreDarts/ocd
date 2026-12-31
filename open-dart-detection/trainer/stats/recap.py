"""Post-game recap from local stats.db.

Corrected-flag caveat: local `corrected` has pre- and post-0.4.18 regimes. Aggregates for a
*current* model_version only see rows written after the model_version column + modern
predicate — do not treat mixed historical rows as a clean acceptance series if versions are
ever backfilled.
"""
from __future__ import annotations

import re
import statistics
from collections import defaultdict
from collections.abc import Callable
from functools import partial

from trainer.stats import target_metrics as tm

# The 501 maths lives in x01_metrics (shared with trainer/stats/packs/). Imported under the
# local names this module's bodies were written against; these are recap-internal — import
# from x01_metrics, never from here.
from trainer.stats.x01_metrics import (
    checked_out as _checked_out,
    checkout_pct as x01_checkout_pct,
    cricket_hit as _cricket_hit,
    dist_mm as _dist_mm,
    first9 as x01_first9,
    high_finish as _high_finish,
    is_x01 as _is_x01,
    legs_of as _legs_of,
    live as _live,
    match_avg as x01_match_avg,
    seat_config,
    stats_mode,
    visit_points as _visit_points,
    visit_totals as _visit_totals,
)

EARLY_N = 20

# Seat rows are `<base>-p<digits>` at the end. A rig id can itself contain "-p"
# (a rig id with "-p" in it): stripping on the substring "-p" turns "pub-pi-label-1" into "pub" and then
# excludes an unrelated game "ab-p0". Digits and the end of the string, only.
_SEAT_SUFFIX = re.compile(r"-p[0-9]+\Z")

# Modes whose companion tiles come from the throw's stamped target. A row
# written with mode "unknown" — a legacy / restored run — falls back to summary["game"].
_TARGET_MODES = frozenset(tm.HIT_RULES) | {"checkout", "finishing50", "count_up", "hs3"}


def _score_hero(game: dict, summary: dict, lower: bool) -> dict:
    """The plain "score" hero every non-x01 mode shares. `metric` is the game's own number;
    summary["score"] is the fallback for a run that never reached finish_game."""
    metric = game.get("metric")
    if metric is None and (summary or {}).get("score") not in (None, "—"):
        try:
            metric = float(summary["score"])
        except (TypeError, ValueError):
            metric = summary.get("score")
    return {"label": "score", "value": metric, "unit": None, "lower_better": lower}


def norm_player(name: str | None) -> str:
    return (name or "").strip().lower() or "player"


def display_name(name: str) -> str:
    n = (name or "").strip()
    return n if n else "Player"


def stats_off_for(config) -> list[bool]:
    """Per-seat Stats OFF flags from a game config (empty → everyone ON)."""
    off = (config or {}).get("stats_off") if isinstance(config, dict) else None
    return [bool(x) for x in off] if isinstance(off, list) else []


def player_stats_off(config, player: str | None) -> bool:
    """True when `player` sits at a config.players index marked stats_off."""
    off = stats_off_for(config)
    if not off or player is None:
        return False
    cfg = config if isinstance(config, dict) else {}
    players = cfg.get("players")
    if not isinstance(players, list):
        return False
    me = norm_player(player)
    for i, p in enumerate(players):
        if norm_player(p) == me:
            return i < len(off) and off[i]
    return False


def acceptance_summary(rows: list[dict]) -> dict:
    """How often the model's proposal stood for these throws, and how far a correction moved it.

    The one definition behind the recap's model slice and the board-stats ranking. It is about a
    MODEL's proposals, so it stays on darts that carry one: a dart the board missed has no
    proposal to judge and is counted by the after-game card's "right first time"
    (board_summary) and by the detection meter (trainer.stats.detection), never
    blamed on whichever model happened to be loaded. Nor does it count a dart the player turned
    into a bounce-out (_bounced_by_player): the model placed it where a dart was, the motion
    detection missed that it fell out — neither accepted nor
    corrected; the card calls it "a bounce it did not see" and the detection meter counts it."""
    rows = [t for t in rows if not _bounced_by_player(t)]
    n = len(rows)
    n_corr = sum(1 for t in rows if t.get("corrected"))
    dists = []
    for t in rows:
        if not t.get("corrected"):
            continue
        d = _dist_mm(t.get("proposed_x_mm"), t.get("proposed_y_mm"),
                     t.get("x_mm"), t.get("y_mm"))
        if d is not None:
            dists.append(d)
    return {
        "throws": n, "accepted": n - n_corr, "corrected": n_corr,
        "acceptance": (n - n_corr) / n if n else None,
        "median_fix_mm": round(statistics.median(dists), 2) if dists else None,
        "mean_fix_mm": round(sum(dists) / len(dists), 1) if dists else None,
        "early": n < EARLY_N,
    }


USUAL_N: int = 300     # the board card's "accepted · your last N darts": newest darts with a proposal


def _bounced_by_player(t: dict) -> bool:
    """A dart the board PLACED that the player turned into a bounce-out (💥 on it): it ends with
    no position. Committed with corrected=false (trainer.pipeline.origin: bounced_by_player), so
    the corrected flag alone read it as kept — the card counted one that way."""
    if t.get("proposed_x_mm") is None and t.get("proposed_y_mm") is None:
        return False
    ctx = t.get("context") or {}
    ctx = ctx if isinstance(ctx, dict) else {}
    if ctx.get("bounced_by_player"):
        return True
    if ctx.get("dart_origin"):
        # a STAMPED dart is decided by its stamp alone: one with no position that is not marked
        # bounced is the model's own no-position MISS the player left (central decides it the same
        # way: central's basis.bounced_by_player)
        return False
    if t.get("x_mm") is not None or t.get("y_mm") is not None:
        return False
    # unstamped: no position counts as bounced (fail closed: out of the model
    # figures) unless it is marked as the model's own no-position MISS
    arb = ctx.get("arb")
    return not (ctx.get("shown_miss") or (isinstance(arb, dict) and "nopos_rescue" in arb))


def field_kept(t: dict) -> bool:
    """The player kept the FIELD the board proposed: an accept, or a tap that stayed in the same
    bed (both singles count apart, every miss is one bed). A dart moved to another bed, a bounce
    or a dart taken off the board is a change."""
    if _bounced_by_player(t):
        return False
    if not t.get("corrected"):
        return True
    px, py, x, y = t.get("proposed_x_mm"), t.get("proposed_y_mm"), t.get("x_mm"), t.get("y_mm")
    if px is None or py is None or x is None or y is None:
        return False
    from calibration.board_model import bed_identity

    def bed(a, b):
        got = bed_identity(float(a), float(b))
        return ("miss", None) if got[0] == "miss" else got
    return bed(px, py) == bed(x, y)


def _refiner(t: dict) -> dict:
    ctx = t.get("context") or {}
    return ((ctx.get("arb") or {}).get("refiner") or {}) if isinstance(ctx, dict) else {}


# --- right first time: the card's one definition -------------------------
# The card counts every dart of its window that is the board's to get right:
#   placed  the board put it on the card: a proposal, or its own bounce-out call (auto bounce).
#           Right first time when the player kept its field (field_kept) and, for an auto
#           bounce, did not give it a position afterwards (overturned).
#   missed  a person had to add it to the visit (`late_add`): a dart typed in with ➕, or a 💥
#           on an empty card. The board never saw it, so it is never right first time.
# Outside the card: a dart that missed the board (no board could see it), an
# unknown origin, a dart typed in outside review, a voided throw, and every dart of a game in
# which the board placed nothing (no model, scored by hand): there was nothing to miss.
# Who made a dart is trainer.pipeline.origin's one derivation: the stamped `dart_origin`, or for
# a dart from before the stamp is read by the same function over the row's own columns.

_MISSED_ORIGINS = ("added_by_player", "bounce_by_player")


def card_kind(source, late_add, bounce, has_position, has_proposal, dart_origin=None) -> str | None:
    """"placed", "missed" or None (not on the card) for one live dart, from plain values."""
    if has_proposal:
        return "placed"
    from trainer.pipeline.origin import origin_facts
    origin = dart_origin or origin_facts(source, bounce, has_position)["dart_origin"]
    if origin == "auto_bounce":
        return "placed"
    if late_add and origin in _MISSED_ORIGINS:
        return "missed"
    return None


def _row_kind(t: dict) -> str | None:
    if t.get("voided"):
        return None
    ctx = t.get("context") or {}
    return card_kind(t.get("source"), bool(t.get("late_add")), bool(t.get("bounce")),
                     t.get("x_mm") is not None and t.get("y_mm") is not None,
                     not (t.get("proposed_x_mm") is None and t.get("proposed_y_mm") is None),
                     ctx.get("dart_origin") if isinstance(ctx, dict) else None)


def _right_first_time(t: dict) -> bool:
    """A placed dart the player did not have to change."""
    if not (t.get("proposed_x_mm") is None and t.get("proposed_y_mm") is None):
        return field_kept(t)
    # the board's own bounce-out call: right while it stands without a position
    return not t.get("corrected") and t.get("x_mm") is None and t.get("y_mm") is None


def _card_rows(throws: list[dict]) -> list[dict]:
    """The darts of `throws` that are on the card: placed ones, and missed ones of a game in
    which the board placed at least one dart."""
    kinds = [(t, _row_kind(t)) for t in throws]
    watched = {t.get("run_id") for t, k in kinds if k == "placed"}
    return [t for t, k in kinds if k == "placed" or (k == "missed" and t.get("run_id") in watched)]


def board_summary(rows: list[dict]) -> dict:
    """The after-game card over `rows` (from _card_rows): the share of darts the board got right
    first time — placed in the field the player kept, nobody had to add it — and what the second
    look (the wire refiner, where this board serves it) changed. About the board as a whole,
    whichever of its parts placed the dart, so it does not jump with a model version.

    The older figures (`throws`, `accepted`, `acceptance`, `moved`, `moved_field`) stay as they
    were — over the darts the board placed — for a page that still reads them.

    What failed (a "a missing bounce is not per se a correction for
    the model but for the motion detection"): a placed dart the player turned into a bounce-out is
    still not right first time (every correction counts), but it is `bounce_missed` — the board did
    not see the bounce — never "moved" or "to another field", and the model-shaped figures
    (`throws`, `accepted`, `acceptance`) leave it out, as acceptance_summary does."""
    placed = [t for t in rows if _row_kind(t) == "placed"]
    missed = len(rows) - len(placed)
    proposed = [t for t in placed if not (t.get("proposed_x_mm") is None and t.get("proposed_y_mm") is None)]
    judged = [t for t in proposed if not _bounced_by_player(t)]
    n = len(judged)
    kept = sum(1 for t in judged if field_kept(t))
    right = sum(1 for t in placed if _right_first_time(t))
    darts = len(rows)
    serving = [t for t in proposed if _refiner(t).get("mode") == "serve"]
    return {
        **acceptance_summary(proposed),      # the tap-level numbers an older page still reads
        "throws": n, "accepted": kept, "corrected": n - kept,
        "acceptance": kept / n if n else None,
        # right first time: every dart of the window, the missed ones included
        "darts": darts, "right": right, "missed": missed,
        "right_first_time": right / darts if darts else None,
        "early": darts < EARLY_N,
        # the darts the player moved by hand, and how many of those went to another field
        "moved": sum(1 for t in judged if t.get("corrected")),
        "moved_field": n - kept,
        # placed darts the player turned into a bounce-out: the bounce the board did not see
        "bounce_missed": len(proposed) - n,
        # None where the second look is not serving: the card then shows no line for it
        "second_look": ({"darts": len(serving), "changed": sum(1 for t in serving if _refiner(t).get("served"))}
                        if serving else None),
    }


def _model_slice(throws: list[dict], version: str | None) -> dict:
    """Throws with a model proposal; optional filter by model_version."""
    rows = []
    for t in throws:
        if t.get("voided"):
            continue
        if t.get("proposed_x_mm") is None and t.get("proposed_y_mm") is None:
            continue
        if version is not None and (t.get("model_version") or None) != version:
            continue
        rows.append(t)
    return acceptance_summary(rows)


def coords_for(throws: list[dict]) -> list[dict]:
    out = []
    for t in _live(throws):
        if t.get("x_mm") is None or t.get("y_mm") is None:
            continue  # bounce: no resting point
        ctx = t.get("context") or {}
        missed = bool(ctx.get("at_double")) and not _checked_out(ctx)
        out.append({
            "x": round(float(t["x_mm"]), 1),
            "y": round(float(t["y_mm"]), 1),
            "ring": t.get("ring") or "miss",
            "missed_double": missed,
            # Match play: which leg this dart belongs to, so the recap board can be shown
            # per leg as well as whole-match. None outside matches.
            "leg": ctx.get("leg"),
        })
    return out


def _majority_model_version(throws: list[dict]) -> str | None:
    counts: dict[str, int] = defaultdict(int)
    last = None
    for t in _live(throws):
        v = t.get("model_version")
        if not v:
            continue
        counts[v] += 1
        last = v
    if not counts:
        return None
    # prefer most common; tie-break last seen
    best = max(counts.items(), key=lambda kv: (kv[1], kv[0] == last))
    return best[0]


def _summary_avg(summary: dict, player: str | None):
    """`summary["three_dart_avg"]` when it is an answer about the whole run, else None.

    x01 writes a scalar and that scalar IS the run's average — prefer it, it is
    bust-correct by construction. match501 has written a PER-PLAYER LIST since 0.9.63
    (MultiPlayer.state -> `[<slot0>, <slot1>]`); every reader assumed the scalar and raised
    `float() argument must be ... not 'list'`, which 500'd /stats/run for EVERY finished
    match — the recap then fell back to "stats unavailable".

    The list is NOT this match's average: MultiPlayer._win_leg rebuilds the sub-games each
    leg (games/multiplayer.py), so those numbers describe the FINAL LEG only. One
    measured run is the proof — summary [51.8, 38.7] against leg_avgs [45.5, 51.8] / [44.0, 38.7] and
    match averages of 48.5 / 41.5. Reading it as the hero would print a last-leg figure one
    card above the match report's own, disagreeing with it on the same screen. So: None, and
    the caller's throw-derived match average (the same basis match_report uses) answers.

    `player` is accepted for symmetry with the rest of this module; a run whose summary
    carries a scalar has exactly one player.
    """
    avg = summary.get("three_dart_avg")
    return None if isinstance(avg, (list, tuple)) else avg


def _thrower_throws(throws: list[dict], player: str, game: dict) -> list[dict]:
    """A run's stream narrowed to ONE player — the same rule build_recap splits on.

    match501 and cricket share a single row between both players, so a throw-derived mean
    over `store.throws(run_id)` pools the opponent's darts into this player's average.
    Darts without `context.thrower` belong to the run owner (every solo mode).
    """
    owner = norm_player(game.get("player"))
    out = []
    for t in throws:
        thr = (t.get("context") or {}).get("thrower")
        if (norm_player(thr) if thr else owner) == player:
            out.append(t)
    return out


class _History:
    """One recap's read of the board's history.

    The result screen used to read the game list eight times and every earlier game's darts one
    query per game, several times over: 2.3-2.5 s per x01 result on a Pi with 495 games. This
    reads the game list ONCE and each run's darts at most once, in a few batched statements, and
    hands every part of the recap the same rows. It lives for one `build_recap` call and is then
    dropped, so it can never go stale between two games. Anything it does not cover goes to the
    store underneath (`throws_between`, ...). Callers must not change the rows they get: they
    are shared between the parts of one recap."""

    def __init__(self, store, aliases: dict | None = None, previous: dict | None = None):
        self._store = store
        self._games: list[dict] | None = None
        self._throws: dict[str, list[dict]] = {}
        self._all = False
        self._index: list[tuple] | None = None
        # An old name -> its player's current name (trainer.bindings: renaming is an alias, not a
        # migration). stats.db keeps its rows as written; this view files an
        # old name's games and darts under the current one. Empty: rows are handed out untouched.
        self._aliases = {k: v for k, v in (aliases or {}).items() if k and v and k != v}
        # A freed name -> its previous IDs, oldest first (trainer.bindings.previous_ids): a row
        # under that name is the previous holder's when its play-time npub is theirs, or — with no npub
        # — when it was played before the name was freed from them. It reads as "<name> (previous ID)",
        # so the new holder of the name starts fresh. Never a rewrite of stats.db.
        self._previous = {k: list(v) for k, v in (previous or {}).items() if k and v}
        self._moves = bool(self._aliases or self._previous)

    @classmethod
    def of(cls, store, aliases: dict | None = None, previous: dict | None = None) -> "_History":
        return store if isinstance(store, cls) else cls(store, aliases, previous)

    # ── the one name resolver, applied where rows enter this view ──────────────────────────────
    def _name(self, name, npub=None, ts=None):
        """Who played as `name`: a previous ID's label (a freed name's old row), its current name (an
        old name of a renamed player), or the name as written."""
        n = norm_player(name) if isinstance(name, str) else None
        if n is None:
            return name
        recs = self._previous.get(n)
        if recs:
            if isinstance(npub, str) and npub.startswith("npub1"):
                for r in recs:
                    if r["npub"] == npub:
                        return r["label"]
            # no npub, or one that is no previous ID's (the same person's board-made key before their
            # own ID): the time decides — before a free the name was that previous holder's, and the
            # new holder's npub is only made at the free
            if isinstance(ts, (int, float)):
                for r in recs:
                    if ts < r["until"]:
                        return r["label"]
        return self._aliases.get(n, name)

    def _moved(self, name) -> bool:
        n = norm_player(name) if isinstance(name, str) else None
        return n is not None and (n in self._aliases or n in self._previous)

    def _game(self, g: dict) -> dict:
        cfg = g.get("config") or {}
        players = cfg.get("players") if isinstance(cfg, dict) else None
        moved_p = self._moved(g.get("player"))
        moved_c = isinstance(players, list) and any(self._moved(p) for p in players)
        if not (moved_p or moved_c):
            return g
        npubs = cfg.get("player_npubs") if isinstance(cfg, dict) else None
        npubs = npubs if isinstance(npubs, dict) else {}
        ts = g.get("started_ts")

        def who(p):
            return self._name(p, npubs.get(norm_player(p)) if isinstance(p, str) else None, ts)
        g = dict(g)
        if moved_p:
            g["player"] = who(g.get("player"))
        if moved_c:
            g["config"] = {**cfg, "players": [who(p) for p in players]}
        return g

    def _throw(self, t: dict) -> dict:
        ctx = t.get("context") or {}
        thr = ctx.get("thrower")
        if not self._moved(thr):
            return t
        return {**t, "context": {**t["context"], "thrower": self._name(thr, ctx.get("thrower_npub"),
                                                                       t.get("captured_ts"))}}

    def _index_row(self, row: tuple) -> tuple:
        thr = row[3] if len(row) > 3 else None
        if not self._moved(thr):
            return row
        # the index carries no npub: the time decides (a freed name is never played by its old ID again)
        return (*row[:3], self._name(thr, None, row[2]), *row[4:])

    def _rows(self, rows: list[dict]) -> list[dict]:
        return [self._throw(t) for t in rows] if self._moves else rows

    def __getattr__(self, name):
        return getattr(self._store, name)

    def games(self, include_untracked: bool = False) -> list[dict]:
        if self._games is None:
            rows = self._store.games(include_untracked=True)
            self._games = [self._game(g) for g in rows] if self._moves else rows
        if include_untracked:
            return list(self._games)
        return [g for g in self._games if g.get("tracked", 1) == 1]   # store.games: tracked = 1

    def proposal_index(self) -> list[tuple]:
        """`store.proposal_index()`, read once: every player of a match reads the same index."""
        if self._index is None:
            idx = self._store.proposal_index()
            # row[3] is the dart's thrower (StatsStore.proposal_index): an old name reads as its current one
            self._index = [self._index_row(row) for row in idx] if self._moves else idx
        return self._index

    def prefetch(self, run_ids) -> None:
        """Read these runs' darts now, in one batch, if not read yet."""
        if self._all:
            return
        need = [r for r in dict.fromkeys(run_ids) if r and r not in self._throws]
        if not need:
            return
        bulk = getattr(self._store, "throws_by_run", None)
        got = bulk(need) if bulk is not None else {r: self._store.throws(r) for r in need}
        for r in need:
            self._throws[r] = self._rows(got.get(r, []))

    def _load_all(self) -> None:
        bulk = getattr(self._store, "throws_by_run", None)
        if bulk is None:
            self.prefetch(g["run_id"] for g in self.games(include_untracked=True))
        else:
            for r, rows in bulk(None).items():
                self._throws.setdefault(r, self._rows(rows))
            for g in self.games(include_untracked=True):
                self._throws.setdefault(g["run_id"], [])
        self._all = True

    def throws(self, run_id: str) -> list[dict]:
        """`store.throws(run_id)`. A run nobody fetched ahead reads the whole history once: a
        part that walks every game (Targets, the forfeit) then costs one statement, not one per
        game."""
        if run_id not in self._throws and not self._all:
            self._load_all()
        if run_id not in self._throws:              # no games row (a bull-off's darts)
            self._throws[run_id] = self._rows(self._store.throws(run_id))
        return list(self._throws[run_id])

    def throws_for_runs(self, run_ids, **kw) -> list[dict]:
        """`store.throws_for_runs`, each dart filed by the one resolver (the board's 180s list)."""
        return self._rows(self._store.throws_for_runs(run_ids, **kw))

    def throws_by_id(self, wanted: list[tuple]) -> list[dict]:
        """The rows of `wanted` ((id, run_id, ...) index tuples), in that order."""
        rows: dict[int, dict] = {}
        missing = []
        for row in wanted:
            rid, run = row[0], row[1]
            if run in self._throws:
                for t in self._throws[run]:
                    if t["id"] == rid:
                        rows[rid] = t
                        break
            if rid not in rows:
                missing.append(rid)
        if missing:
            rows.update({k: self._throw(t) if self._moves else t
                         for k, t in self._store.throws_by_id(missing).items()})
        return [rows[row[0]] for row in wanted]


class _ModeHistory:
    """One mode's games of a `_History`, for the Targets block: it reads the drill's own games
    only (window.collect walks every game it is given, and `select` then keeps this mode's), so
    no other game's darts are read for it. Their darts come in one batch on first use."""

    def __init__(self, history: _History, mode: str):
        self._history, self._mode = history, mode

    def games(self, include_untracked: bool = False) -> list[dict]:
        games = [g for g in self._history.games(include_untracked) if g.get("mode") == self._mode]
        self._history.prefetch(g["run_id"] for g in games)
        return games

    def throws(self, run_id: str) -> list[dict]:
        return self._history.throws(run_id)


def _metric_of(g: dict) -> float | None:
    m = g.get("metric")
    return float(m) if m is not None else None


def _career_rows(store, player: str, mode: str, exclude_runs: set[str]) -> list[tuple[dict, Callable]]:
    """(game, value) for the player's finished games of `mode` — the one pass over the history the
    career and the personal-best basis both filter (the basis used to read
    the whole x01 history a second time). `value()` is the game's number: x01 the run's
    three-dart average (from the summary, else from the player's own darts — match501 always),
    every other mode the game's metric. Computed once per game, on first use."""
    games = [g for g in store.games()
             if g.get("status") == "finished"
             and norm_player(g.get("player")) == player
             and stats_mode(g.get("mode")) == mode
             and g.get("run_id") not in exclude_runs
             and not player_stats_off(g.get("config") or {}, player)]
    if mode not in ("x01", "match501"):
        return [(g, partial(_metric_of, g)) for g in games]
    need = [g["run_id"] for g in games if _summary_avg(g.get("summary") or {}, player) is None]
    prefetch = getattr(store, "prefetch", None)
    if need and prefetch is not None:
        prefetch(need)
    memo: dict[str, float | None] = {}

    def avg(g: dict) -> float | None:
        rid = g["run_id"]
        if rid not in memo:
            sm_avg = _summary_avg(g.get("summary") or {}, player)
            memo[rid] = (float(sm_avg) if sm_avg is not None
                         # recompute from throws if the summary has no run-wide avg (match501 always)
                         else x01_match_avg(_thrower_throws(store.throws(rid), player, g)))
        return memo[rid]
    return [(g, partial(avg, g)) for g in games]


def _career_from(rows: list[tuple[dict, Callable]], variant: str | None = None, keep=None) -> dict:
    """Mean of the values of `rows` that pass the filter (`_career_metrics`)."""
    games = [(g, value) for g, value in rows
             if (variant is None or (g.get("config") or {}).get("variant") == variant)
             and (keep is None or keep(g))]
    if not games:
        return {"value": None, "n_games": 0, "values": []}
    vals = [v for v in (value() for _g, value in games) if v is not None]
    if not vals:
        return {"value": None, "n_games": len(games), "values": []}
    return {"value": round(sum(vals) / len(vals), 1), "n_games": len(vals), "values": vals}


def _career_metrics(store, player: str, mode: str, exclude_runs: set[str],
                    variant: str | None = None, keep=None) -> dict:
    """Mean of finished-game metrics for player+mode; x01 also averages three_dart_avg from summary.
    `variant`: compare like with like — a 314-dart Clock DOUBLES run against an any-variant career
    mean of ~50 reads as "+263.6 worse" when it is a different discipline.
    Same rule as the variant:* leaderboard split."""
    return _career_from(_career_rows(store, player, mode, exclude_runs), variant, keep)


# --- companion builders ----------------------------------------------------------------------
# One builder per mode family. Every one takes (game, summary, throws, player, lower) and
# returns (hero, companions); `_COMPANIONS` maps the canonical mode key onto them and
# `_companion_key` resolves a raw mode + summary to that key. Same shape as the two other
# registries in this tree — trainer/stats/packs/__init__.py::PACKS and
# trainer/games/registry.py::GAMES — so a new mode is one builder plus one row.
# `live = _live(throws)` is per-builder on purpose: it is the voids-excluded slice and several
# families need it, but nothing may share one across families.


def _companions_cricket(game: dict, summary: dict, throws: list[dict],
                        player: str | None, lower: bool) -> tuple[dict, list]:
    pp = summary.get("per_player") or []
    blk = next((b for b in pp if norm_player(b.get("player")) == player), None)
    if blk is None and len(pp) == 1:
        blk = pp[0]                      # solo: no ambiguity to resolve
    blk = blk or {}
    variant = (summary.get("variant")
               or (game.get("config") or {}).get("variant") or "score")
    marks = blk.get("marks") or []
    if variant == "noscore":
        # marks only — the metric IS the darts it took, so fewer wins.
        hero = {"label": "darts to close", "value": blk.get("darts"),
                "unit": None, "lower_better": True}
    else:
        hero = {"label": "points", "value": blk.get("points"),
                "unit": None, "lower_better": variant == "cutthroat"}
    # HIT % — cricket is the one mode where "hit" is unambiguous:
    # exactly seven numbers score and everything else is dead wood, so the ratio is a
    # real accuracy figure rather than a derived one. In x01 every bed scores something,
    # which is why no equivalent tile exists there.
    live = _live(throws)
    hits = sum(1 for t in live if _cricket_hit(t))
    n = len(live)
    return (
        hero,
        [
            {"label": "Hit rate", "value": ("%d%%" % round(100.0 * hits / n)) if n else "—",
             "sub": "%d/%d on a number" % (hits, n)},
            {"label": "Closed", "value": "%d/7" % (blk.get("closed_count") or 0),
             "sub": "%d marks" % sum(min(int(m or 0), 3) for m in marks)},
            {"label": "Variant",
             "value": {"score": "Score", "noscore": "No-score",
                       "cutthroat": "Cut-throat"}.get(variant,
                                                      str(variant).capitalize()),
             "sub": ("most points wins" if variant == "score"
                     else "fewest points wins" if variant == "cutthroat"
                     else "fewest darts wins")},
        ],
    )


# How many darts a finished leg took, said under the 3-dart average. The two anchors
# are the: on 501, 9 is perfect and 18 is very good for an amateur. The other starts
# scale the same way (a perfect leg is three darts per hundred, rounded to the real minimum).
# A start this table does not know, or a leg that was not finished, is the count alone.
_PERFECT_DARTS = {301: 6, 501: 9, 701: 12, 901: 15}


def _start_score(game: dict | None, summary: dict | None) -> int | None:
    """config.start, else summary.start, else 501. None when the stored start is not a number."""
    raw = None
    if game:
        raw = (seat_config(game) or {}).get("start")
    if raw is None and summary:
        raw = summary.get("start")
    if raw is None:
        raw = 501
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def darts_sentence(n: int, start: int | None, finished: bool) -> str:
    """One leg's reading. `start` None is 501. Unfinished, or shorter than perfect: the count."""
    if start is None:
        start = 501
    perfect = _PERFECT_DARTS.get(start)
    if perfect is None or not finished or n < perfect:
        return "%d darts" % n
    if n == perfect:
        return "%d darts · perfect" % n
    if n <= perfect * 2 and n > perfect + perfect // 2:
        return "%d darts · very good for an amateur" % n
    if n <= perfect * 2:
        return "%d darts · very good" % n
    return "%d darts" % n


def _leg_left(lts: list[dict], start: int | None) -> int:
    """What this player had left when the leg ended: the game's own stamp on the last dart,
    else the start less the leg's bust-aware points."""
    for t in reversed(lts):
        after = (t.get("context") or {}).get("remaining_after")
        if isinstance(after, (int, float)) and not isinstance(after, bool):
            return int(after)
    return max(0, (501 if start is None else start) - _visit_points(lts))


def _teammates(summary: dict, player: str | None) -> set[str]:
    """The other players on this player's team (a 2v2 match), normalised; empty otherwise."""
    if player is None:
        return set()
    me = norm_player(player)
    for team in summary.get("teams") or []:
        names = {norm_player(str(n)) for n in (team or [])}
        if me in names:
            return names - {me}
    return set()


def _won_legs_by_player(player_names: list[str],
                        streams: dict[str, list[dict]]) -> dict[str, set[int]]:
    """Which legs each player checked out. Shared by the match table and the hero."""
    won_legs: dict[str, set[int]] = {}
    for name in player_names:
        th = _live(streams.get(norm_player(name)) or [])
        won_legs[norm_player(name)] = {no for no, lts in _legs_of(th).items()
                                       if any(_checked_out(t.get("context") or {}) for t in lts)}
    return won_legs


def _won_by_others_and_team(player: str | None, won_legs: dict[str, set[int]],
                            summary: dict) -> tuple[set[int], set[int]]:
    """Legs another seat checked out, and legs this player's partner checked out (2v2)."""
    mates = _teammates(summary, player)
    me = norm_player(player) if player is not None else None
    others = set().union(*(w for k, w in won_legs.items() if k != me and k not in mates))
    team_won = set().union(*(w for k, w in won_legs.items() if k in mates))
    return others, team_won


def leg_rows(throws: list[dict], start: int | None, summary: dict | None = None,
             player: str | None = None, won_by_others: set[int] | None = None,
             per_leg: bool = False, won_by_team: set[int] | None = None) -> list[dict]:
    """One row per leg of a match. Only a leg this player WON has a darts-to-
    finish figure ("for the 'darts to finish' only won legs count"): a leg
    they lost holds the darts they threw before someone else finished, and 23 thrown beside a
    24-dart finish read as the better leg. A leg a team won has none for anybody: its darts are
    the team's. A lost leg says `lost` and
    what was left; a leg nobody finished (an abandoned match) says `open` and what was left.

    Row: {"leg", "result": "won"|"lost"|"open", "darts" (won only), "left" (not won),
    "avg", "hit", "at", "read"} — `read` is the leg's words without the numbers after it.
    `won_by_others` (legs another player checked out) decides lost vs open when the match
    report has every player; without it an earlier leg is lost (a leg only ends on a checkout)
    and the last one is lost when the summary names another winner."""
    live = _live(throws)
    if not live:
        return []
    if not (per_leg or any((t.get("context") or {}).get("leg") is not None for t in live)):
        return []
    summary = summary or {}
    legs = _legs_of(live)
    last = max(legs) if legs else 0
    winner = summary.get("winner")
    mates = _teammates(summary, player)
    known = {norm_player(str(n)) for n in summary.get("players") or []}
    w = norm_player(str(winner)) if winner is not None else None
    # a teammate's win is not a lost leg (2v2); a winner this player list does not name (a team
    # label) decides nothing
    other_won = (w is not None and player is not None and w != norm_player(player)
                 and w not in mates and (not known or w in known))
    rows = []
    for no, lts in sorted(legs.items()):
        won = any(_checked_out(t.get("context") or {}) for t in lts)
        if (won and mates) or (won_by_team and no in won_by_team):
            # the team won it: the darts it took are the team's, so this player has no number for it
            _pct, hit, at = x01_checkout_pct(lts)
            rows.append({"leg": no, "result": "won", "avg": round(_visit_points(lts) / len(lts) * 3, 1),
                         "hit": hit, "at": at,
                         "read": "Leg %d · %s" % (no, "finished for the team" if won
                                                  else "won by the team")})
            continue
        if won:
            result = "won"
        elif won_by_others is not None:
            result = "lost" if no in won_by_others else "open"
        else:
            result = "lost" if (no < last or other_won) else "open"
        _pct, hit, at = x01_checkout_pct(lts)
        row = {"leg": no, "result": result,
               "avg": round(_visit_points(lts) / len(lts) * 3, 1) if lts else None,
               "hit": hit, "at": at}
        if won:
            row["darts"] = len(lts)
            row["read"] = "Leg %d · won in %s" % (no, darts_sentence(len(lts), start, True))
        else:
            row["left"] = _leg_left(lts, start)
            row["read"] = "Leg %d · %s · %d left" % (
                no, "lost" if result == "lost" else "not finished", row["left"])
        rows.append(row)
    return rows


def leg_line(row: dict) -> str:
    """A leg row as one line: its words, the leg's 3-dart average, and its darts at a double
    ("checkout 1 of 3"; none when the leg had no dart at a double, so never "0 of 0")."""
    bits = [row["read"]]
    if row.get("avg") is not None:
        bits.append("Ø %s" % row["avg"])
    if row.get("at"):
        bits.append("checkout %d of %d" % (row.get("hit") or 0, row["at"]))
    return " · ".join(bits)


def finish_lines(throws: list[dict], start: int | None, summary: dict | None = None,
                 per_leg: bool = False, player: str | None = None,
                 won_by_others: set[int] | None = None,
                 won_by_team: set[int] | None = None) -> list[str]:
    """The sentence under the average. A solo game is one line. A match (any dart stamped with
    a leg, or `per_leg` for the match report's pre-stamp fallback) is one line per leg
    (`leg_rows`): a won leg the darts its finish took, a lost leg "lost · N left" and no dart
    count — nine darts they lost is not perfect, and 23 thrown is not a 23-dart finish."""
    live = _live(throws)
    summary = summary or {}
    if not live:
        return []
    rows = leg_rows(live, start, summary, player, won_by_others, per_leg, won_by_team)
    if rows:
        return [leg_line(r) for r in rows]
    done = summary.get("finish") is not None or any(
        _checked_out(t.get("context") or {}) for t in live)
    # a pair's leg took more darts than this player threw: the count alone
    return [darts_sentence(len(live), start, done and not _teammates(summary, player))]


def _companions_x01(game: dict, summary: dict, throws: list[dict],
                    player: str | None, lower: bool,
                    streams: dict[str, list[dict]] | None = None) -> tuple[dict, list]:
    # Hero prefers the game's own average: (start - remaining) / darts * 3, computed by X01
    # itself, so busts are right by construction AND it is the same basis as the career
    # column (which averages summary.three_dart_avg). Throw-derived only when absent.
    avg = _summary_avg(summary, player)
    avg = round(float(avg), 1) if avg is not None else x01_match_avg(throws)
    f9 = x01_first9(throws)
    co_pct, co_n, at_n = x01_checkout_pct(throws)
    finish = summary.get("finish")
    out = summary.get("out") or "double"
    fin_label = None
    if finish is not None and out == "double":
        try:
            fin = int(finish)
            fin_label = "Bull" if fin == 50 else ("D%d" % (fin // 2) if fin % 2 == 0 and 2 <= fin <= 40 else str(fin))
        except (TypeError, ValueError):
            fin_label = str(finish)
    companions = [
        {"label": "First 9", "value": f9, "sub": None},
        {"label": "Checkout",
         "value": None if co_pct is None else ("%s%%" % co_pct),
         "sub": None if at_n == 0 else ("%d/%d" % (co_n, at_n))},
        {"label": "Finish" if fin_label else "Darts",
         "value": fin_label if fin_label else len(_live(throws)),
         "sub": ("%s left" % finish) if fin_label and finish is not None else None},
    ]
    # Same lost-vs-open decision as the match table: a last leg another seat closed is
    # "lost · N left" even when the summary has no winner string. A solo stream (or a
    # recap with only this player) keeps the winner-string fallback inside leg_rows.
    won_by_others = won_by_team = None
    if streams and player is not None and len(streams) >= 2:
        names = list(summary.get("players") or streams.keys())
        others, team_won = _won_by_others_and_team(
            player, _won_legs_by_player(names, streams), summary)
        won_by_others, won_by_team = others, team_won
    start = _start_score(game, summary)
    return (
        {"label": "3-dart avg", "value": avg, "unit": None, "lower_better": False,
         **({"finish_read": lines} if (lines := finish_lines(
             throws, start, summary, player=player, won_by_others=won_by_others,
             won_by_team=won_by_team)) else {}),
         **({"leg_rows": rows} if (rows := leg_rows(
             throws, start, summary, player, won_by_others,
             won_by_team=won_by_team)) else {})},
        companions,
    )


def _companions_group_builder(game: dict, summary: dict, throws: list[dict],
                              player: str | None, lower: bool) -> tuple[dict, list]:
    best = summary.get("score")
    if best == "—" or best is None:
        best = game.get("metric")
    try:
        best_f = float(best) if best is not None else None
    except (TypeError, ValueError):
        best_f = None
    if best_f is not None and best_f >= 999.0:
        best_f = None
    live = _live(throws)
    target = _int_opt(game.get("config") or {}, "target", 20)
    if summary.get("target") is not None:
        target = summary.get("target")
    return (
        {"label": "best spread", "value": best_f, "unit": "mm", "lower_better": True},
        [
            tm.darts_tile(live),
            {"label": "Rounds", "value": summary.get("rounds"), "sub": None},
            {"label": "Target", "value": target, "sub": None},
        ],
    )


def _companions_treble20(game: dict, summary: dict, throws: list[dict],
                         player: str | None, lower: bool) -> tuple[dict, list]:
    live = _live(throws)
    target = _int_opt(game.get("config") or {}, "target", 20)
    if summary.get("target") is not None:
        try:
            target = int(summary["target"])
        except (TypeError, ValueError):
            pass
    hits = sum(1 for t in live if t.get("ring") == "triple" and t.get("sector") == target)
    n = len(live)
    pct = round(100.0 * hits / n, 1) if n else None
    # top miss bed among non-target trebles
    from collections import Counter
    misses = Counter(
        t.get("score") for t in live
        if not (t.get("ring") == "triple" and t.get("sector") == target))
    top_miss = misses.most_common(1)[0] if misses else (None, 0)
    if pct is None:
        pct = summary.get("hit_pct")
    rate = {"label": "T%d hit %%" % target, "value": ("%s %%" % pct) if pct is not None else "—", "sub": None}
    miss = {"label": "Top miss", "value": top_miss[0] or "—",
            "sub": ("%d×" % top_miss[1]) if top_miss[0] else None}
    # The headline is the game's OWN score, the number "your usual" is the mean of. It used to be
    # the hit rate for both games: "7.3 %" beside a usual of 53 DARTS, "▼ -45.7".
    if (game.get("mode") or summary.get("game")) == "treble20_until":
        goal = _until_goal(game)
        return (
            {"label": "darts for %d treble%s" % (goal, "" if goal == 1 else "s"),
             "value": n if n else summary.get("darts"), "lower_better": True, "is_darts": True},
            [rate, {"label": "Hits", "value": "%d/%d" % (hits, n) if n else "0/0", "sub": None}, miss],
        )
    return (
        {"label": "trebles hit", "value": hits if n else summary.get("score"), "lower_better": False},
        [rate, miss, tm.darts_tile(live)],
    )


_CHECKOUT_ROUTES = [[20, 10, 5], [16, 8, 4], [16, 12, 6]]     # games/checkout_routes.ROUTES


def _routes_of(spec) -> "list[list[int]] | None":
    """A Checkout Routes `config.routes` as lists of numbers, or None when it cannot be read (the
    list or the typed "D16,D8,D4; D20,D10,D5" form; games/checkout_routes.parse_routes is the
    strict reader, not importable on the hub image)."""
    if isinstance(spec, str):
        spec = [[p for p in r.replace(" ", "").split(",") if p] for r in spec.split(";") if r.strip()]
    if not isinstance(spec, (list, tuple)):
        return None
    try:
        return [[int(str(n).strip().upper().lstrip("D")) for n in r] for r in spec]
    except (TypeError, ValueError):
        return None


def _int_opt(cfg: dict, key: str, default: int, lo: int = 1) -> int:
    try:
        return max(lo, int(cfg.get(key, default)))
    except (TypeError, ValueError):
        return default


def comparable_variant(mode: str, config: dict) -> "str | None":
    """The variant a game is compared within, for every mode but X01 (window.variant_of owns X01).

    `config.variant` where the game has one. Several modes have no such key but are different
    disciplines all the same, and pooling them made the Stats page and "Your usual" lie:
    Checkout Routes with own routes or another number of rounds is `custom`; Treble 20 splits by
    target and dart count (default T20, 30 darts); Treble 20 until N splits by target and goal
    (default T20, 3 hits); Group Builder splits by target and rounds (default 20, 5 rounds)."""
    cfg = config or {}
    if mode == "checkout_routes":
        routes = cfg.get("routes")
        same = routes is None or _routes_of(routes) == _CHECKOUT_ROUTES
        try:
            rounds = int(cfg.get("rounds", 3))
        except (TypeError, ValueError):
            rounds = None
        return None if same and rounds == 3 else "custom"
    if mode == "treble20":
        target = _int_opt(cfg, "target", 20)
        darts = _int_opt(cfg, "darts", 30)
        if target == 20 and darts == 30:
            return None
        if darts == 30:
            return "t%d" % target
        if target == 20:
            return "%dd" % darts
        return "t%d_%dd" % (target, darts)
    if mode == "treble20_until":
        target = _int_opt(cfg, "target", 20)
        goal = _until_goal({"config": cfg})
        if target == 20 and goal == 3:
            return None
        if target == 20:
            return str(goal)
        if goal == 3:
            return "t%d" % target
        return "t%d_%d" % (target, goal)
    if mode == "group_builder":
        target = _int_opt(cfg, "target", 20)
        rounds = _int_opt(cfg, "rounds", 5)
        if target == 20 and rounds == 5:
            return None
        if rounds == 5:
            return str(target)
        if target == 20:
            return "%dr" % rounds
        return "%d_%dr" % (target, rounds)
    return cfg.get("variant")


def _until_goal(game: dict) -> int:
    """How many trebles a "Treble 20 until N" game asks for (the game's own default is 3)."""
    try:
        return max(1, int((game.get("config") or {}).get("hits", 3)))
    except (TypeError, ValueError):
        return 3


def _companions_around_the_world(game: dict, summary: dict, throws: list[dict],
                                 player: str | None, lower: bool) -> tuple[dict, list]:
    # A fixed-format scoring walk: ALWAYS 63 darts (21 numbers x 3), points = S1/D2/T3 on the
    # current number. So "Darts" (always 63) and "Goal" (a label) told a player nothing — the
    # generic tiles this replaces. Here the score decomposes into how OFTEN you hit the number
    # and how FAT the hits were, plus the numbers that actually paid.
    # dart_points is not stored; the per-dart maths is tm.world_points (AroundTheWorld's own
    # rule re-applied over context.target — never round_idx, see target_metrics).
    live = _live(throws)
    n = len(live)
    by_num, on_target, total = tm.points_per_target(live)
    numbers = len(by_num) or 1                     # robust to bull_finish=False / an early pull
    return (
        {"label": "score", "value": game.get("metric"), "unit": None, "lower_better": False},
        [
            {"label": "On target",
             "value": ("%d%%" % round(100 * on_target / n)) if n else "—",
             "sub": "%d/%d" % (on_target, n)},
            {"label": "Pts/number", "value": round(total / numbers, 1), "sub": "of 9"},
            # Best 3, not one "Best number": one name told you nothing about the rest of the
            # walk, and the top of the list is where a player looks for what to keep doing.
            tm.lines_tile("Best", tm.top_lines(by_num)),
        ],
    )


def _companions_around_the_clock(game: dict, summary: dict, throws: list[dict],
                                 player: str | None, lower: bool) -> tuple[dict, list]:
    # The race is DART COUNT, so the two questions a player has are "how often did I hit the
    # number I was on" and "which numbers ate the darts". Variant used to sit here as a tile;
    # it is not a statistic and it is already in the recap title (playedLabel).
    live = _live(throws)
    variant = tm.clock_variant((game.get("config") or {}).get("variant")
                               or summary.get("variant"))
    hits = sum(1 for t in live if tm.clock_hit(t, variant))
    return (
        _score_hero(game, summary, lower),
        [
            tm.darts_tile(live),
            # On a finished game this equals numbers cleared / darts: every hit advances
            # exactly once, so hits and clears are the same count.
            tm.pct_tile("Hit %", hits, len(live)),
            tm.lines_tile("Hardest", tm.top_lines(tm.darts_per_target(live))),
        ],
    )


def _companions_hit_rule(game: dict, summary: dict, throws: list[dict],
                         player: str | None, lower: bool, *, key: str) -> tuple[dict, list]:
    # Every mode that NAMES A BED gets the same second tile: how many of your darts were on
    # the thing the game was asking for. "Goal: high score wins" was a caption, not a stat.
    # One body, bound to its own predicate by the partial in `_COMPANIONS`.
    live = _live(throws)
    hit = tm.HIT_RULES[key]
    hits = sum(1 for t in live if hit(t))
    return (
        _score_hero(game, summary, lower),
        [
            tm.darts_tile(live),
            tm.pct_tile("Hit %", hits, len(live)),
        ],
    )


def _companions_checkout(game: dict, summary: dict, throws: list[dict],
                         player: str | None, lower: bool) -> tuple[dict, list]:
    # A checkout ladder is not dart-on-bed practice: the setup treble that leaves D16 is not a
    # miss. The honest ratio is finishes over ATTEMPTS.
    live = _live(throws)
    made, attempts = tm.checkout_made_attempts(live, summary)
    return (
        _score_hero(game, summary, lower),
        [
            tm.darts_tile(live),
            tm.pct_tile("Checkout %", made, attempts),
        ],
    )


def _companions_count_up(game: dict, summary: dict, throws: list[dict],
                         player: str | None, lower: bool) -> tuple[dict, list]:
    # No named target at all — the only thing to say about the darts is their rate.
    live = _live(throws)
    return (
        _score_hero(game, summary, lower),
        [
            tm.darts_tile(live),
            {"label": "3-dart avg", "value": tm.three_dart_avg(live, summary), "sub": None},
        ],
    )


def _companions_hs3(game: dict, summary: dict, throws: list[dict],
                    player: str | None, lower: bool) -> tuple[dict, list]:
    # The hero is the BEST visit; the companion is the MEAN of them, which is the part the
    # best visit hides.
    live = _live(throws)
    avg, n_visits = tm.visit_avg(live)
    return (
        _score_hero(game, summary, lower),
        [
            tm.darts_tile(live),
            {"label": "Visit avg", "value": avg if avg is not None else "—",
             "sub": ("of %d" % n_visits) if n_visits else None},
        ],
    )


def _companions_generic(game: dict, summary: dict, throws: list[dict],
                        player: str | None, lower: bool) -> tuple[dict, list]:
    # generic — an unknown / future mode. Darts only: no raw enums on a player-facing card
    # ("around_the_clock" / "lower_better" read as placeholders), and neither
    # Variant nor Goal is a statistic. Variant belongs in the title; the direction of the score is
    # already carried by hero.lower_better, which draws the career arrow the right way round.
    return (
        _score_hero(game, summary, lower),
        [tm.darts_tile(_live(throws))],
    )


# canonical mode key -> builder. `_companion_key` below is what maps a raw mode onto a row here.
_COMPANIONS: dict[str, Callable[..., tuple[dict, list]]] = {
    "cricket": _companions_cricket,
    "x01": _companions_x01,
    "group_builder": _companions_group_builder,
    "treble20": _companions_treble20,
    "around_the_world": _companions_around_the_world,
    "around_the_clock": _companions_around_the_clock,
    "checkout": _companions_checkout,
    "finishing50": _companions_checkout,
    "count_up": _companions_count_up,
    "hs3": _companions_hs3,
}
# The bed-naming modes share one body; each row binds its own predicate key.
_COMPANIONS.update({k: partial(_companions_hit_rule, key=k) for k in tm.HIT_RULES})


def _companion_key(mode: str, summary: dict) -> str:
    """Canonical `_COMPANIONS` key for a raw mode + summary, or "" for the generic card.

    Precedence is load-bearing and reproduces the if-chain this table replaced, in order:
    the six families that own their own mode names first (cricket and x01 also answer to
    summary["game"], because a shared/legacy row can carry mode "unknown"), and only then
    the stamped-target rule — `mode` wins when it is a target mode, otherwise the run's
    summary["game"] names the discipline.
    """
    if mode in ("cricket", "cricket_noscore") or summary.get("game") == "cricket":
        return "cricket"
    if mode in ("x01", "match501") or summary.get("game") == "x01":
        return "x01"
    if mode == "group_builder":
        return "group_builder"
    if mode in ("treble20", "treble20_until"):
        return "treble20"
    if mode == "around_the_world" or summary.get("game") == "around_the_world":
        return "around_the_world"
    if mode == "around_the_clock" or summary.get("game") == "around_the_clock":
        return "around_the_clock"
    mkey = mode if mode in _TARGET_MODES else (summary.get("game") or mode)
    # Deliberately re-tested against _TARGET_MODES and not against _COMPANIONS: the table also
    # holds the six families above, and a legacy row with mode "unknown" + summary["game"]
    # "group_builder" must still land on the generic card, exactly as the if-chain left it.
    return mkey if mkey in _TARGET_MODES else ""


def _hero_companions(mode: str, game: dict, throws: list[dict],
                     player: str | None = None,
                     streams: dict[str, list[dict]] | None = None) -> tuple[dict, list]:
    """`player` is the NORMALIZED name this block is for. It matters whenever several
    players share ONE stats row: cricket does (it owns shared marks, so start_game opens a
    single game and the recap splits the throws by context.thrower), and reading
    game["metric"] there gives every player the WINNER's number — a player asked
    "both players 138. what does that even mean", where the truth was 138/122.
    `streams` is every player's throws of this run, so the x01 hero can tell a lost last
    leg from an unfinished one the same way the match table does."""
    summary = game.get("summary") or {}
    lower = (game.get("metric_kind") or summary.get("metric_kind") or "") == "lower_better"
    key = _companion_key(mode, summary)
    if key == "x01":
        return _companions_x01(game, summary, throws, player, lower, streams=streams)
    build = _COMPANIONS.get(key, _companions_generic)
    return build(game, summary, throws, player, lower)


def _player_throws_all(store, player: str) -> list[dict]:
    """All throws for a normalized player across games on this rig."""
    out = []
    for g in store.games():
        if player_stats_off(g.get("config") or {}, player):
            continue
        if norm_player(g.get("player")) != player:
            continue
        out.extend(store.throws(g["run_id"]))
    # also throws on shared runs attributed via context.thrower
    for g in store.games():
        if player_stats_off(g.get("config") or {}, player):
            continue
        if norm_player(g.get("player")) == player:
            continue
        for t in store.throws(g["run_id"]):
            thr = (t.get("context") or {}).get("thrower")
            if thr and norm_player(thr) == player:
                out.append(t)
    return out


def _player_card_newest(store, player: str, n: int) -> list[dict]:
    """The player's newest `n` darts on the card (placed or missed, _card_rows), oldest first:
    exactly `sorted(_card_rows(_player_throws_all(store, player)), key=captured_ts)[-n:]`, ties
    included, but picked from `store.proposal_index()` so that only these `n` darts are decoded
    rather than every dart on the board."""
    base = store._store if isinstance(store, _History) else store
    if not hasattr(base, "proposal_index"):
        return sorted(_card_rows(_player_throws_all(store, player)),
                      key=lambda t: t.get("captured_ts") or 0.0)[-n:]
    kinds: list[tuple[tuple, str | None]] = [
        (row, card_kind(**row[4]) if len(row) > 4 and isinstance(row[4], dict) else "placed")
        for row in store.proposal_index()]
    watched = {row[1] for row, k in kinds if k == "placed"}
    by_run: dict[str, list[tuple]] = defaultdict(list)
    for row, k in kinds:
        if k == "placed" or (k == "missed" and row[1] in watched):
            by_run[row[1]].append(row)
    games = [g for g in store.games() if not player_stats_off(g.get("config") or {}, player)]
    order: list[tuple] = []
    for g in games:                       # the player's own runs: every dart in them
        if norm_player(g.get("player")) == player:
            order.extend(by_run.get(g["run_id"], ()))
    for g in games:                       # other runs: the darts thrown by this player
        if norm_player(g.get("player")) == player:
            continue
        order.extend(row for row in by_run.get(g["run_id"], ())
                     if row[3] and norm_player(row[3]) == player)
    order.sort(key=lambda row: row[2] or 0.0)
    wanted = order[-n:] if n else []
    if isinstance(store, _History):
        return store.throws_by_id(wanted)
    rows = store.throws_by_id([row[0] for row in wanted])
    return [rows[row[0]] for row in wanted]


# The diagnosis line reads at most this many of the player's newest finished x01 games.
DIAGNOSIS_GAMES = 200


def _diagnosis_due(game: dict) -> bool:
    """Whether a diagnosis line can exist for this game at all: a finished X01 game."""
    return _is_x01(game.get("mode")) and game.get("status") == "finished"


def _block_diagnosis(store, player: str, game: dict, throws: list[dict],
                     model_throws: "list[dict] | None", exclude_runs: set[str],
                     remote: bool) -> dict | None:
    """One player block's diagnosis: the inline recap and `build_diagnosis` both read it here,
    on the same rows (this board's own darts where the journal replaced them)."""
    if remote:
        return None
    return _diagnosis_for(store, player, game, model_throws if model_throws else throws,
                          exclude_runs)


def _diagnosis_for(store, player: str, game: dict, throws: list[dict],
                   exclude_runs: set[str]) -> dict | None:
    """The one diagnosis line for this player's x01 result, or None.

    Evidence: this game's darts plus the same player's newest FINISHED x01 games on this board
    (a game that was abandoned, forfeited or restarted is not `finished` and is not read). Each
    game is narrowed to the player's own darts, so a shared match run never lends the
    opponent's. The unnamed player is whoever stood at the board: no history for that name.
    Local stats.db only."""
    # Imported here, not at module level: ocdarts.com's image carries only recap, x01_metrics and
    # target_metrics (hub/Dockerfile), so a module-level import of anything else stops the site from
    # starting. The hub has no local history and never reaches this function.
    from trainer.guest import RESERVED
    from trainer.stats import diagnosis as dg

    if not _diagnosis_due(game):
        return None
    history = []
    if player not in RESERVED:
        store = _History.of(store)
        cands = []
        for g in reversed(store.games()):
            if (g.get("status") != "finished" or not _is_x01(g.get("mode"))
                    or g.get("run_id") in exclude_runs
                    or player_stats_off(g.get("config") or {}, player)):
                continue
            names = {norm_player(n) for n in ((g.get("config") or {}).get("players") or [])}
            if norm_player(g.get("player")) != player and player not in names:
                continue
            cands.append(g)
        # read in pages of DIAGNOSIS_GAMES runs: one statement for the usual history, a second
        # only when some of those games hold no dart of this player
        for i, g in enumerate(cands):
            if len(history) >= DIAGNOSIS_GAMES:
                break
            if i % DIAGNOSIS_GAMES == 0:
                store.prefetch(c["run_id"] for c in cands[i:i + DIAGNOSIS_GAMES])
            mine = _thrower_throws(store.throws(g["run_id"]), player, g)
            if mine:
                history.append(mine)
    return dg.diagnose(history, throws)


def _targets_for(store, player: str, game: dict) -> dict | None:
    """The Targets block of a target drill's result, or None. Board side only:
    imported here for the same reason as the diagnosis (the hub image does not carry it)."""
    from trainer.stats.result_targets import result_targets

    return result_targets(_ModeHistory(_History.of(store), game.get("mode") or ""), player, game)


def _pressure_for(store, player: str, game: dict) -> dict | None:
    """A Pressure game's stake and, when missed, its forfeit. Board side
    only, imported here as the diagnosis is."""
    from trainer.stats.pressure import pressure_for

    return pressure_for(store, player, game)


def _x01_kind(game: dict) -> tuple | None:
    """The start, out and in rule this row's player had: a 170 straight-out average is another
    game than 501's. None when the row does not say whose rules are whose."""
    config = seat_config(game)
    if config is None:
        return None
    return (config.get("start", 501), bool(config.get("double_out", True)),
            config.get("double_in") is True)


def _best_basis(rows: list[tuple[dict, Callable]], mode: str, game: dict,
                career: dict) -> list[float]:
    """The earlier games a personal best must beat: the result's own career (same mode and
    variant), narrowed for x01 to the same start and out rule. `rows` are the career's own
    (`_career_rows` for this mode), so x01 reuses its averages rather than reading the history
    again."""
    if mode == "x01" or mode.startswith("x01_"):
        want = _x01_kind(game)
        return _career_from(rows, keep=lambda g: want is not None and _x01_kind(g) == want
                            ).get("values") or []
    return career.get("values") or []


def _strong_for(player: str, game: dict, throws: list[dict], hero: dict,
                earlier: list[float]) -> dict | None:
    """A 180, a checkout of 100 or more, or a personal best in this game, or
    None. Not for the unnamed player and not for a player whose Stats are off in this game: there
    is nothing of theirs to keep. Board side only, imported here as the diagnosis is."""
    from trainer.guest import RESERVED
    from trainer.stats.strong_game import strong_game

    if player in RESERVED or player_stats_off(game.get("config") or {}, player):
        return None
    return strong_game(player, game, throws, hero, earlier)


def _session_for(store, player: str, throws: list[dict]) -> dict | None:
    """The session line. Board side only, imported here as the diagnosis is."""
    from trainer.stats.session import session_for

    return session_for(store, player, throws)


def _block_for(store, player: str, display: str, run_id: str, game: dict,
               throws: list[dict], exclude_runs: set[str],
               model_throws: "list[dict] | None" = None, remote: bool = False,
               shared_row: bool = False, diagnosis: bool = True,
               streams: dict[str, list[dict]] | None = None) -> dict:
    """`model_throws`: the rows the model card is judged on when they are not `throws`.
    `diagnosis=False`: leave the diagnosis out (`None`) and say with `diagnosis_pending` whether
    `build_diagnosis` can bring a line for this block.
    `remote`: an online opponent whose darts never met this board (the seat has no rows in this
    board's stats.db). The block shows the match from the journal and nothing from this board's
    history: no career, no diagnosis, no targets, no usual -- a local player who shares the
    pseudonym must never lend theirs.
    An online match recaps from the hub JOURNAL (both seats, no model fields), so the
    card read "accepted · 0" for everyone — a player asked "Different model?".
    This board's own darts in stats.db carry the proposal and the correction; they are
    the model's record for THIS player on THIS board. The opponent's stay empty."""
    mode = stats_mode(game.get("mode")) or (game.get("summary") or {}).get("game") or "unknown"
    hero, companions = _hero_companions(mode, game, throws, player, streams=streams)
    # Total darts thrown, on the hero for EVERY mode. The x01 companion tile shows it only when the
    # leg did not finish on a double (otherwise that tile is the checkout) — so on a won leg the
    # count vanished. It is a number every player wants regardless of mode; live = voids excluded.
    if hero.pop("is_darts", False):
        pass                                 # the headline IS the dart count: not said twice
    else:
        hero["darts"] = len(_live(throws))
    # like with like: "until 5" is a different discipline from "until 3" (same rule as variant)
    # Like with like where the config holds no `variant`: own Checkout Routes, Treble 20 / until, Group Builder.
    _split = mode in ("checkout_routes", "treble20", "treble20_until", "group_builder")
    _want = comparable_variant(mode, game.get("config") or {}) if _split else None
    career_rows = [] if remote else _career_rows(
        store, player, mode if mode != "match501" else "x01", exclude_runs)
    career = {"value": None, "n_games": 0} if remote else _career_from(
        career_rows, variant=(game.get("config") or {}).get("variant"),
        keep=(lambda g: comparable_variant(mode, g.get("config") or {}) == _want) if _split else None)
    # match501 career: also try mode match501
    if mode == "match501" and career.get("n_games") == 0 and not remote:
        career = _career_metrics(store, player, "match501", exclude_runs)
    cval = career.get("value")
    hval = hero.get("value")
    delta = None
    if cval is not None and hval is not None:
        try:
            delta = round(float(hval) - float(cval), 1)
        except (TypeError, ValueError):
            delta = None
    # fill career sub on first companion when x01
    if companions and cval is not None and mode in ("x01", "match501"):
        if companions[0]["label"] == "First 9" and companions[0].get("sub") is None:
            pass  # keep first9 sub free; career is on hero
    judged = model_throws if model_throws else throws
    version = _majority_model_version(judged)
    # The card is about the BOARD: every dart of this game the board placed,
    # whichever part placed it, judged on the field, and every dart it missed. The version is small
    # print only.
    this_game = board_summary(_card_rows(judged))
    # right first time over this player's newest darts on this board, across model versions
    your = board_summary([] if remote else _player_card_newest(store, player, USUAL_N))
    your["label"] = "right first time · your last darts"
    block = {
        "player": player,
        "display": display,
        "run_id": run_id,
        "hero": hero,
        "career": {"value": cval, "delta": delta, "n_games": career.get("n_games") or 0},
        "companions": companions,
        "diagnosis": (_block_diagnosis(store, player, game, throws, model_throws, exclude_runs,
                                       remote) if diagnosis else None),
        "targets": None if remote else _targets_for(store, player, game),
        "session": None if remote else _session_for(store, player, throws),
        "pressure": None if remote else _pressure_for(store, player, game),
        "strong": None if remote else _strong_for(
            player, game, throws, hero,
            [] if shared_row else _best_basis(career_rows, mode, game, career)),
        "coords": coords_for(throws),
        "model": {
            "version": version,
            "this_game": this_game,
            "usual": your,
            "your_acceptance": your,          # the name an older page reads (hosted bundle)
        },
    }
    if remote:
        block["remote"] = True            # no dart of this player met this board
    if not diagnosis:
        block["diagnosis_pending"] = not remote and _diagnosis_due(game)
    return block


# --- the recap in parts (hosted) ------------------------------------------------------------

COORD_FIELDS = ("x", "y", "ring", "missed_double", "leg")


def compact_coords(coords: list[dict]) -> list[list]:
    """[x, y, ring, missed_double, leg] per dart — a third of the dict form's bytes."""
    return [[c.get(k) for k in COORD_FIELDS] for c in coords]


def recap_part(body: dict, part: str | None, player: str | None) -> dict:
    """What ocdarts.com's board page asks for instead of the whole recap.

    board.http carries at most 15 KiB per reply (the live lane's data-message limit), and a
    finished online match's recap is bigger — 18 KB for a first-to-2, half of it the two
    players' board dots. The hosted result screen therefore showed legs only
    ("no stats for me") while the tablet at the board showed everything.
      part=stats          the recap without any `coords` (about 2 KB) and without `targets`,
                          which the hosted page never shows
      part=coords&player= one player's dots, compact
    No part = the whole payload, as the LAN tablet has always read it."""
    if not part:
        return body
    if part == "stats":
        out = dict(body)
        out["by_player"] = {k: {kk: vv for kk, vv in blk.items() if kk not in ("coords", "targets")}
                            for k, blk in (body.get("by_player") or {}).items()}
        return out
    if part == "coords":
        key = norm_player(player or "")
        blk = (body.get("by_player") or {}).get(key)
        if blk is None:
            raise KeyError(key)
        return {"run_id": body.get("run_id"), "player": key,
                "fields": list(COORD_FIELDS), "coords": compact_coords(blk.get("coords") or [])}
    raise ValueError(part)


# --- end-of-match report ---------------------------------------------------

def match_report(player_names: list[str], streams: dict[str, list[dict]],
                 summary: dict) -> dict:
    """The end-of-match block. Pure: streams are the shared match
    run's throws split by context.thrower (build_recap's split); slot order is
    summary['players']. Throw-derived match average is the PRIMARY path — the match
    summary has no run-wide three_dart_avg. Since 0.9.63 it does carry
    a per-player LIST, but that is the FINAL LEG's average, not the match's.
    `_summary_avg`, which is why the per-player hero uses this same throw-derived basis."""
    all_ts = [ts for s in streams.values() for t in _live(s) if (ts := t.get("captured_ts"))]
    players_out = []
    # Who checked out which leg, over every player: a leg someone else won is LOST for the
    # rest, a leg nobody won is open.
    won_legs = _won_legs_by_player(player_names, streams)
    for name in player_names:
        th = _live(streams.get(norm_player(name)) or [])
        legs = _legs_of(th)
        start = _start_score(None, summary)
        others, team_won = _won_by_others_and_team(name, won_legs, summary)
        won = {no for no, lts in legs.items()
               if any(_checked_out(t.get("context") or {}) for t in lts)}
        pct, hit, at = x01_checkout_pct(th)
        vt = _visit_totals(th)
        leg_avgs = []
        for no in sorted(legs):
            lts = legs[no]
            leg_avgs.append(round(_visit_points(lts) / len(lts) * 3, 1) if lts else None)
        players_out.append({
            "name": norm_player(name), "display": display_name(name),
            "avg": x01_match_avg(th), "first9": x01_first9(th), "leg_avgs": leg_avgs,
            "checkout_pct": pct, "checkouts": "%d/%d" % (hit, at),
            "high_finish": _high_finish(th),
            "fastest_leg": None if _teammates(summary, name) else min(
                (len(legs[no]) for no in won), default=None),
            # "N+" is N or more ("140+ ... of course includes 180").
            "n180": sum(1 for v in vt if v == 180),
            "n140": sum(1 for v in vt if v >= 140),
            "n100": sum(1 for v in vt if v >= 100),
            "high_visit": max(vt, default=None),
            # The same sentences as the hero, under the match head (the first thing a match shows).
            **({"legs_read": lines} if (lines := finish_lines(
                th, start, summary, per_leg=True, player=name, won_by_others=others,
                won_by_team=team_won)) else {}),
            # The same legs as data, so a lost leg can be set apart. The hosted page can
            # meet an older board without it and then shows `legs_read`.
            **({"leg_rows": rows} if (rows := leg_rows(
                th, start, summary, name, others, per_leg=True, won_by_team=team_won)) else {}),
        })
    out = {"legs": summary.get("legs"), "ranked": bool(summary.get("ranked")),
           "duration_s": (round(max(all_ts) - min(all_ts)) if all_ts else None),
           "players": players_out}
    if out["ranked"]:
        out["elo"] = summary.get("elo") or None    # null = ranked, still syncing
        # "local" = ranked on this board only; adds the rest
        out["elo_status"] = summary.get("elo_status")
        out["elo_reason"] = summary.get("elo_reason")
    return out


def _journal_groups(groups):
    """An ONLINE match's recap is the hub JOURNAL's, not this rig's.

    Each board used to recap from its own stats.db — its darts in full, the opponent's not
    at all (or as far as it had seen them) — so the two players read different averages,
    durations and cards for the same match. The run's summary carries `journal_streams`
    (both seats, built by trainer.tournament.replay.journal_streams from the hub journal,
    Pipeline.close_external_run); when present they REPLACE the local streams for every
    player, so the same journal gives the same numbers on both boards. stats.db still holds
    only this board's own darts (training, career) — nothing here writes to it."""
    if not groups:
        return groups
    g0 = groups[0][1]
    smry = g0.get("summary") or {}
    streams = smry.get("journal_streams")
    if not isinstance(streams, dict) or not streams:
        return groups
    names = list(smry.get("players") or streams.keys())
    out = []
    for name in names:
        rows = streams.get(name)
        if isinstance(rows, list):
            out.append((norm_player(name), g0, list(rows)))
    return out or groups


def _resolve_run_groups(store, run_id: str) -> list[tuple[str, dict, list[dict]]]:
    """Return list of (player_key, game_row, throws) for a recap request.

    Handles: exact run, multipass run_id-pN siblings, shared run with context.thrower.
    Includes Stats OFF (`tracked=0`) rows — the post-game recap must not 404 them.
    """
    games = {g["run_id"]: g for g in store.games(include_untracked=True)}
    # multipass siblings
    siblings = []
    i = 0
    while True:
        rid = "%s-p%d" % (run_id, i)
        if rid not in games:
            break
        siblings.append(rid)
        i += 1
    prefetch = getattr(store, "prefetch", None)
    if prefetch is not None:
        prefetch(siblings or [run_id])
    if siblings:
        out = []
        for rid in siblings:
            g = games[rid]
            out.append((norm_player(g.get("player")), g, store.throws(rid)))
        return out

    if run_id in games:
        g = games[run_id]
        throws = store.throws(run_id)
        # split by thrower if multiple
        by_thr: dict[str, list] = defaultdict(list)
        for t in throws:
            thr = (t.get("context") or {}).get("thrower")
            key = norm_player(thr) if thr else norm_player(g.get("player"))
            by_thr[key].append(t)
        if len(by_thr) > 1:
            out = []
            for key, ts in by_thr.items():
                out.append((key, g, ts))
            return out
        return [(norm_player(g.get("player")), g, throws)]

    # request was a -pN id directly
    if run_id in games:  # already handled
        pass
    # nothing
    return []


def _recap_inputs(store, run_id: str):
    """What every player block of a run is built from: the (player, game, throws) groups, this
    board's own rows per player and the runs their history leaves out. None if the run is
    unknown. `build_recap` and `build_diagnosis` both start here, so the deferred diagnosis reads
    exactly what the inline one did."""
    groups = _resolve_run_groups(store, run_id)
    if not groups:
        return None
    # This board's own rows per player, before the journal streams replace them (online):
    # the model card is judged on these — the journal knows nothing about the model.
    local_rows = {key: list(throws) for key, _g, throws in groups}
    groups = _journal_groups(groups)

    exclude = set()
    for _p, g, _t in groups:
        exclude.add(g["run_id"])
    # also exclude sibling pN of base
    base = _SEAT_SUFFIX.sub("", run_id)
    # include untracked siblings so mixed OFF/ON sets exclude wholly
    known = {g["run_id"] for g in store.games(include_untracked=True)}
    i = 0
    while True:
        rid = "%s-p%d" % (base, i)
        if rid not in known:
            break
        exclude.add(rid)
        i += 1
    return groups, local_rows, exclude


def _seat_rows(key: str, throws: list[dict], local_rows: dict) -> tuple:
    """(model_throws, remote) of one group: the board's own rows where the journal's replaced
    them, and whether this seat's darts never met this board."""
    return (local_rows.get(key) if throws is not local_rows.get(key) else None,
            key not in local_rows)


def build_diagnosis(store, run_id: str, aliases: dict | None = None, previous: dict | None = None) -> dict:
    """The diagnosis line of each player of a run, apart from the result
{"run_id", "by_player": {player: line or None}, "runs": {player: their run_id}}.
    The same function, inputs and output as `build_recap`'s inline `diagnosis`; empty by_player
    if the run is unknown. `aliases`, `previous` as in build_recap."""
    store = _History.of(store, aliases, previous)
    inputs = _recap_inputs(store, run_id)
    if inputs is None:
        return {"run_id": run_id, "by_player": {}, "runs": {}}
    groups, local_rows, exclude = inputs
    by_player, runs = {}, {}
    for key, game, throws in groups:
        model_throws, remote = _seat_rows(key, throws, local_rows)
        by_player[key] = _block_diagnosis(store, key, game, throws, model_throws, exclude, remote)
        runs[key] = game["run_id"]
    return {"run_id": run_id, "by_player": by_player, "runs": runs}


def file_under(name, npub=None, ts=None, aliases: dict | None = None, previous: dict | None = None):
    """The one resolver for a single row outside a store view (a local leaderboard entry): the name a
    row played as `name` (with its play-time `npub` and time `ts`) is filed under — a previous ID's
    label, a renamed player's current name, or `name` itself."""
    return _History(None, aliases, previous)._name(name, npub, ts)


def aliased(store, aliases: dict | None, previous: dict | None = None):
    """`store` as the board's readers see it after a rename: an old name's games and darts under the
    player's current name (`_History`, trainer.bindings); after "Free this name" a freed
    name's old games under its previous ID's label. Neither: the store itself, untouched."""
    return _History(store, aliases, previous) if (aliases or previous) else store


def build_recap(store, run_id: str, diagnosis: bool = True, aliases: dict | None = None,
                previous: dict | None = None) -> dict:
    """One payload: players[] + by_player{}. Empty by_player if run unknown.

    Every part reads the board's history through one `_History`: the game list once, each run's
    darts at most once.
    `diagnosis=False` leaves out the one part that reads 200 games: each block
    carries `diagnosis: None` and `diagnosis_pending`, and `build_diagnosis` brings the line.
    `aliases` (old name -> current name, trainer.bindings) file a renamed player's history under
    their current name; stats.db keeps its rows as written. `previous` (trainer.bindings.previous_ids)
    files a freed name's old games under its previous ID, so the new holder starts fresh."""
    store = _History.of(store, aliases, previous)
    inputs = _recap_inputs(store, run_id)
    if inputs is None:
        return {"run_id": run_id, "mode": None, "players": [], "by_player": {}}
    groups, local_rows, exclude = inputs

    mode = groups[0][1].get("mode")
    players = []
    by_player = {}
    # A run several players share (Cricket, the 501 match, ...) keeps ONE number for all of them:
    # it is no player's own to beat a personal best with.
    runs_seen: dict = defaultdict(int)
    for _k, g, _t in groups:
        runs_seen[g["run_id"]] += 1
    streams_all = {key: throws for key, _g, throws in groups}
    for key, game, throws in groups:
        # display name
        disp = None
        for t in throws:
            thr = (t.get("context") or {}).get("thrower")
            if thr and norm_player(thr) == key:
                disp = thr
                break
        if not disp:
            disp = game.get("player") or key
        model_throws, remote = _seat_rows(key, throws, local_rows)
        block = _block_for(store, key, display_name(disp), game["run_id"], game, throws, exclude,
                           model_throws=model_throws, remote=remote,
                           shared_row=runs_seen[game["run_id"]] > 1, diagnosis=diagnosis,
                           streams=streams_all)
        by_player[key] = block
        players.append({"name": key, "display": block["display"], "run_id": game["run_id"]})

    # tracked: false only when every resolved row is untracked (all-OFF); mixed → true.
    # stats_off from the shared config so the recap UI can pill "not saved to stats".
    tracked = any(bool(g.get("tracked", 1)) for _p, g, _t in groups)
    out = {
        "run_id": run_id,
        "mode": mode,
        "players": players,
        "by_player": by_player,
        "tracked": tracked,
    }
    # when this game ran: the 3-block session counts a block only when its game started within the
    # session's idle gap (lib/practice_session.ts)
    out["started_ts"] = groups[0][1].get("started_ts")
    out["ended_ts"] = groups[0][1].get("ended_ts")
    cfg0 = groups[0][1].get("config") or {}
    if isinstance(cfg0.get("stats_off"), list):
        out["stats_off"] = list(cfg0["stats_off"])
    # End-of-match block: finished match501 only; the shared run's
    # thrower-split groups ARE the streams; slot order from the run summary.
    g0 = groups[0][1]
    if (mode == "match501" and g0.get("status") == "finished" and len(groups) >= 2):
        smry = g0.get("summary") or {}
        streams = {key: throws for key, _g, throws in groups}
        names = smry.get("players") or [key for key, _g, _t in groups]
        hub = smry.get("hub_recap")
        # online: ocdarts.com's own report of the same journal — identical everywhere
        out["match"] = (dict(hub) if isinstance(hub, dict) and hub.get("players")
                        else match_report(names, streams, smry))
    return out
