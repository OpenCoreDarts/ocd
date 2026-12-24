"""Group Builder: three darts a round at one number, scored by the tightest round.

The game's own score is its best round spread (`games/group_builder.py`), taken from the dart
points as the game saw them — a tapped dart included, and a round with a bounce-out spread over
two darts. It stays the game's score: "Avg best spread" and "Best spread" are those, a game that
finished without a full round (stored as 999.0, the dash in its summary) left out.

The page's own figure, "Median round spread", is stricter: only rounds whose three darts are all
camera readings the player let stand (`target_miss.measured`) — a tap is a finger's width, not a
measurement, and a two-dart round is no group of three. Rounds are told apart by the board's
visit number (`round_idx`), which restored rows keep too.
"""
from __future__ import annotations

import math
import statistics
from collections import defaultdict

from trainer.stats.packs.blocks import (
    all_throws, board, histogram, mean_or_none, note, section, tile, tiles, windowed,
)
from trainer.stats.target_metrics import ctx_of, target_key
from trainer.stats.target_miss import _monday, measured, weeks

# The game stores this when no round had two placed darts (games/group_builder.py `metric`).
NO_SCORE = 999.0
DARTS_PER_ROUND = 3
# Measured rounds in a calendar week before it has a figure, and before its bar is solid.
WEEK_MIN_ROUNDS = 5           # one game
WEEK_SOLID_ROUNDS = 15        # three games
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _spread(pts) -> float:
    return max((math.hypot(a[0] - b[0], a[1] - b[1])
                for i, a in enumerate(pts) for b in pts[i + 1:]), default=0.0)


def rounds(units) -> tuple[list[tuple[float, float]], int]:
    """([(ts of the round's last dart, spread mm)] of every measured three-dart round, oldest
    first; the number of rounds left out)."""
    out, left = [], 0
    for u in units:
        by: dict = defaultdict(list)
        for t in u.throws:
            by[t.get("round_idx")].append(t)
        for _r, darts in sorted(by.items(), key=lambda kv: (kv[0] is None, kv[0] or 0)):
            if len(darts) != DARTS_PER_ROUND or not all(measured(t) for t in darts):
                left += 1
                continue
            pts = [(float(t["x_mm"]), float(t["y_mm"])) for t in darts]
            ts = max(float(t.get("captured_ts") or 0.0) for t in darts)
            out.append((ts, round(_spread(pts), 1)))
    out.sort()
    return out, left


def in_target(t) -> bool | None:
    """The game's per-dart rule: the dart stayed in the target number, any ring (the bull is no
    number). None for a dart without a stamped target."""
    k = target_key(ctx_of(t).get("target"))
    if not isinstance(k, int):
        return None
    return t.get("sector") == k and t.get("ring") in ("single", "double", "triple")


def _scores(units) -> list[float]:
    return [u.metric for u in units if u.metric is not None and u.metric < NO_SCORE]


def _median_round(units):
    rs, _left = rounds(units)
    return round(statistics.median(s for _ts, s in rs), 1) if rs else None


def _in_pct(units):
    v = [x for x in (in_target(t) for t in all_throws(units) if not t.get("bounce")) if x is not None]
    return round(100.0 * sum(v) / len(v), 1) if v else None


def _label(d) -> str:
    return "%d %s" % (d.day, _MONTHS[d.month - 1])


def _weeks_chart(career) -> dict | None:
    rs, _left = rounds(career)
    if not rs:
        return None
    by: dict = defaultdict(list)
    for ts, s in rs:
        by[_monday(ts)].append(s)
    bins = []
    for w in weeks([(ts, True) for ts, _s in rs]):
        ss = by.get(w["start"], [])
        n = len(ss)
        mm = round(statistics.median(ss), 1) if n >= WEEK_MIN_ROUNDS else None
        bins.append({"label": _label(w["start"]), "count": n, "hot": n >= WEEK_SOLID_ROUNDS,
                     "hollow": 0 < n < WEEK_SOLID_ROUNDS, "pct": mm,
                     "top": None if mm is None else "%.1f" % mm})
    return dict(histogram(bins, "Median round spread per week in mm, with the measured rounds "
                                "under each week. A shorter bar is a tighter week. A hollow bar has "
                                "fewer than %d rounds; under %d there is no figure."
                          % (WEEK_SOLID_ROUNDS, WEEK_MIN_ROUNDS)), chart="miss")


def group_builder_pack(sl, ctx) -> list[dict]:
    avg_v, avg_t, avg_c = windowed(sl, lambda us: mean_or_none(_scores(us)), "lower")
    best = min(_scores(sl.current), default=None)
    med_v, med_t, med_c = windowed(sl, _median_round, "lower")
    in_v, in_t, in_c = windowed(sl, _in_pct, "higher")
    rs, left = rounds(sl.current)
    no_score = sum(1 for u in sl.current if u.metric is None or u.metric >= NO_SCORE)
    said = ("Avg best spread and Best spread are the game's own score: the tightest round of each "
            "game. Median round spread is over the rounds whose three darts the board read and you "
            "let stand (%d in this window)." % len(rs))
    if left:
        said += (" %d round%s left out: a bounce-out, a corrected, hand-added or restored dart."
                 % (left, "" if left == 1 else "s"))
    if no_score:
        said += (" %d game%s without a full round left out of the score."
                 % (no_score, "" if no_score == 1 else "s"))
    summary = section(
        "summary", "Summary",
        tiles(
            tile("Avg best spread", avg_v, "mm1", avg_t, avg_c),
            tile("Best spread", best, "mm1"),
            tile("Median round spread", med_v, "mm1", med_t, med_c),
            tile("In target", in_v, "pct1", in_t, in_c),
            tile("Played", len(sl.current), "int"),
            tile("Darts", len(all_throws(sl.current)), "int"),
        ),
        note("%d %s in this window · %d all time" % (len(sl.current), sl.unit, len(sl.career))),
        note(said))
    pts = [{"x": round(float(t["x_mm"]), 1), "y": round(float(t["y_mm"]), 1),
            "ring": t.get("ring") or "miss"} for t in all_throws(sl.current) if measured(t)]
    accuracy = section("accuracy", "Grouping",
                       board(pts),
                       _weeks_chart(sl.career),
                       note("Only darts the board read and you let stand are drawn."))
    return [summary, accuracy]
