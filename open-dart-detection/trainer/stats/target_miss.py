"""The target drills, per target: hit rate, how far the misses land from the bed, where they go,
and whether it got better.

A drill stamps every dart with the bed it was thrown at (`context.target`, `target_ring`), so the
miss can be measured: the distance in mm from the dart's resting point to the nearest edge of that
bed. A missed dart at a number also goes one of three ways: **inside** (towards the bull),
**outside** (for a double: off the board) or the **wrong number** (past the wire sideways).

What is a hit is the GAME's rule, on the dart's confirmed ring and sector (`target_metrics`),
never the coordinates. The coordinates only say how far a miss was. Nothing is guessed:
  * a bounce-out and a dart without a stamped target are left out and counted;
  * only a point the BOARD read and the player let stand is a measurement. A missed dart that
    was corrected or added by hand (its point is a finger's tap: `pipeline/score.is_corrected`,
    and a tap off the board is no position at all, `is_label_only`), restored, or without a
    resting point counts for the hit rate and not for the mm figure, and is counted;
  * a figure with fewer than `MIN_DARTS` darts (`MIN_MISSES` misses) under it is not given;
  * an arrow needs `TREND_MIN` darts and `TREND_MIN_GAMES` games on each side and a gap in the
    hit rate that passes a t test with the GAME as the unit (both directions, the cut shared
    between every row tested; the earlier test was Fisher's test on darts, which takes the
    darts of one evening as independent and gave wrong arrows when games differ);
  * the distance arrow is tested on how wide the darts lie round their own middle at each
    target, with the game as the unit, because that is the one thing a moved calibration cannot
    change. It then says by how much the median miss moved, when that moved the same way by
    `DIST_MIN_MM` or more.

Pure, no I/O. Radii and the sector order are `calibration.board_model`'s.
"""
from __future__ import annotations

import math
import statistics
from collections import Counter
from dataclasses import dataclass, field
from typing import NamedTuple
from datetime import date, datetime, timedelta

from calibration.board_model import (
    DOUBLE_INNER_MM, DOUBLE_OUTER_MM, INNER_BULL_MM, OUTER_BULL_MM, SECTOR_ORDER,
    TRIPLE_INNER_MM, TRIPLE_OUTER_MM, score_at, sector_at,
)
from trainer.stats import target_metrics as tm
from trainer.stats.diagnosis import ALPHA
from trainer.stats.x01_metrics import checked_out, double_number

# Darts at a target before its hit rate is given.
MIN_DARTS = 10
# Measured misses at a target before the mm figure and the three shares are given.
MIN_MISSES = 10
# Darts on EACH side before a row is tested for an arrow.
TREND_MIN = 30
# Games on EACH side before a row is tested: the darts of one game share the evening.
TREND_MIN_GAMES = 5
# The newest darts read on each side at most: beyond it the test only costs time.
TREND_MAX = 1000
# --- the distance arrow ---
# Measured misses on EACH side before a row is tested.
DIST_MIN = 30
# Games on each side: darts of one game share the evening, so the game is the unit.
DIST_MIN_GAMES = 5
# The median miss has to move by this much, the same way as the test says.
DIST_MIN_MM = 2.0
# The card's second kind of arrow gets half the hit arrow's cut, shared between the rows tested.
DIST_ALPHA = ALPHA / 2
# Darts at a target on one side before they have a middle to be measured from.
SPREAD_MIN = 5
CLOSER, FURTHER = "closer", "further"
# A week with fewer darts than this is drawn hollow.
WEEK_SOLID = 30
WEEKS = 12

HALF_WEDGE_DEG = 9.0
INSIDE, OUTSIDE, WRONG = "inside", "outside", "wrong"
# The modes that stamp a target bed on every dart, and so have a Targets table.
MODES = ("around_the_clock", "around_the_world", "jdc", "bobs_27", "checkout_routes",
         "treble20", "treble20_until")

# The checkout ladders: their doubles are read like a drill's targets (packs/checkout.py), but
# they have no Targets card of their own (not in MODES).
LADDERS = ("checkout", "finishing50")
# Modes whose doubles are finishing darts. A dart on 50 there may be a set-up dart as much as a
# bull attempt, so it counts for the hit rate and never for a Bull miss in mm: only the drills that aim a dart at the bull (Bob's 27, Clock, JDC) measure that.
FINISH_MODES = ("x01", "match501") + LADDERS
# The pooled All Doubles key (window.POOLED_DOUBLES; here so this module needs no window import).
POOLED_DOUBLES = "doubles:*"

RING_ORDER = {"segment": 0, "double": 1, "triple": 2}      # the order rows are listed in
_RING_BAND = {
    "segment": (OUTER_BULL_MM, DOUBLE_OUTER_MM),      # any scoring bed of the number
    "double": (DOUBLE_INNER_MM, DOUBLE_OUTER_MM),
    "triple": (TRIPLE_INNER_MM, TRIPLE_OUTER_MM),
}
_VARIANT_RING = {"any": "segment", "doubles": "double", "triples": "triple"}
_RING_VARIANT = {v: k for k, v in _VARIANT_RING.items()}
_SCORE_RING = {"S": "single", "D": "double", "T": "triple"}


# --- geometry --------------------------------------------------------------------------------

def edge_distance(x: float, y: float, target: int | str, ring: str, bull_outer: bool = False):
    """(mm to the nearest edge of the target bed, side). 0.0 and None inside the bed.

    A number's bed is a ring section: two radii and the wedge 9 degrees either side of the
    number's centre line. The bull is a disc: the inner bull, or with `bull_outer` the 25 too;
    a miss there has no side (None)."""
    r = math.hypot(x, y)
    if target == "Bull":
        edge = OUTER_BULL_MM if bull_outer else INNER_BULL_MM
        return max(0.0, r - edge), None
    r0, r1 = _RING_BAND[ring]
    centre = 90.0 - 18.0 * SECTOR_ORDER.index(int(target))
    off = abs((math.degrees(math.atan2(y, x)) - centre + 180.0) % 360.0 - 180.0)
    if sector_at(x, y) == int(target) or r == 0.0:
        # In the wedge: straight in or out along the radius.
        if r <= r0:
            return r0 - r, (INSIDE if r < r0 else None)
        if r > r1:
            return r - r1, OUTSIDE
        return 0.0, None
    # Past a wire sideways: the nearest point of the bed is on that wire, between the two radii.
    a = math.radians(off - HALF_WEDGE_DEG)
    along, across = r * math.cos(a), r * math.sin(a)
    nearest = min(max(along, r0), r1)
    return math.hypot(across, nearest - along), WRONG


def measured(t: dict) -> bool:
    """Is the dart's stored point the board's own reading of where it rests? The stored point is
    the FINAL one: the board's when the player let it stand, the player's tap when they moved it
    (`corrected`) or added the dart by hand (`late_add`, no reading at all). A tap is within a
    finger's width of the truth, not a measurement, so only an accepted reading counts. (A tap
    that stayed in the segment within the accept tolerance is stored as accepted and counts.)
    The point must also lie in the bed the dart was scored in."""
    x, y = t.get("x_mm"), t.get("y_mm")
    if x is None or y is None or t.get("proposed_x_mm") is None or t.get("proposed_y_mm") is None:
        return False
    if t.get("corrected") or t.get("late_add"):
        return False
    # Restored rows carry backfilled=1. Rows stamped with dart_origin == "detected" (from
    # /identity/restore) are verified board readings; pre-stamp rows (NULL) stay out.
    if t.get("backfilled") and (t.get("context") or {}).get("dart_origin") != "detected":
        return False
    s = score_at(float(x), float(y))
    ring, sector = t.get("ring"), t.get("sector")
    if s == "MISS":
        return ring == "miss"
    if s == "BULL":
        return ring == "bull"
    if s == "25":
        return ring == "25"
    return ring == _SCORE_RING[s[0]] and sector == int(s[1:])


# --- which bed, and was it hit: each game's own rule -----------------------------------------

def aim_of(mode: str, t: dict, variant: str | None = None):
    """(target, ring, bull_outer, hit) for one dart of a target drill, or None when the dart
    carries no usable target. `ring` is segment / double / triple."""
    ctx = tm.ctx_of(t)
    if mode in LADDERS:
        return finish_aim(mode, ctx)
    key = tm.target_key(ctx.get("target"))
    if key is None or (key != "Bull" and not 1 <= key <= 20):
        return None
    if mode == "around_the_clock":
        ring = ctx.get("target_ring")
        if ring not in _RING_BAND:
            v = ctx.get("variant") or variant
            if not v:
                return None                    # an old row without its variant: not guessed
            ring = _VARIANT_RING[tm.clock_variant(v)]
        return key, ring, ring == "segment", tm.clock_hit(t, _RING_VARIANT[ring], ctx)
    if mode == "around_the_world":
        return key, "segment", True, tm.world_points(t, ctx)[0] > 0
    if mode == "jdc":
        ring = "double" if ctx.get("part") == "doubles" else "segment"
        return key, ring, False, tm.jdc_hit(t, ctx)
    if mode == "bobs_27":
        return key, "double", False, tm.bobs_hit(t, ctx)
    if mode == "checkout_routes":
        if key == "Bull":
            return None
        return key, "double", False, tm.routes_hit(t, ctx)
    if mode in ("treble20", "treble20_until"):
        if key == "Bull":
            return None
        # the game's rule (games/treble_test.py): its treble, nothing else
        return key, "triple", False, t.get("ring") == "triple" and t.get("sector") == key
    return None


def finish_aim(mode: str, ctx: dict):
    """A finishing dart (X01, Match 501, the checkout ladders): at a double when the game said so
    (`at_double`), the bull on 50 included — 50 is a double out, and the rule is X01's own;
    it hit when it took the checkout out (X01: won / leg_won, the ladders:
    `checkout_made`). Nothing is read back from the score left."""
    if not ctx.get("at_double"):
        return None
    dt = ctx.get("double_target")
    if isinstance(dt, str) and dt.strip().upper() == "BULL":
        key = "Bull"
    else:
        key = double_number(dt)
        if key is None:
            return None
    hit = bool(ctx.get("checkout_made")) if mode in LADDERS else checked_out(ctx)
    return key, "double", False, hit


def double_aim(mode: str, t: dict, variant: str | None = None):
    """All Doubles: the dart's double in any mode that stamps one, else None. Drills by
    their own rule (`aim_of`, double beds only), finishing modes by `finish_aim`."""
    if mode in FINISH_MODES:
        if mode in ("x01", "match501") and str(variant or "").endswith("_so"):
            return None
        return finish_aim(mode, tm.ctx_of(t))
    a = aim_of(mode, t, variant)
    return a if a is not None and a[1] == "double" else None


def label(target, ring: str) -> str:
    if target == "Bull":
        return "Bull"
    return {"double": "D", "triple": "T"}.get(ring, "") + str(target)


# --- per target ------------------------------------------------------------------------------

class Dart(NamedTuple):
    """One counted dart, as the trend reads it. `mm` only on a measured miss; `x`, `y` only when
    the point is the board's own reading (a hit has one too)."""
    ts: float
    hit: bool
    game: object            # the game it was thrown in (run id), None when not known
    key: tuple | None       # (target, ring); None when the caller had none (Tally.add's default)
    mm: float | None
    x: float | None
    y: float | None


@dataclass
class Tally:
    darts: int = 0
    hits: int = 0
    miss_mm: list = field(default_factory=list)     # one per measured miss
    sides: Counter = field(default_factory=Counter)  # inside / outside / wrong, measured misses
    wrong: Counter = field(default_factory=Counter)  # the number a "wrong number" dart landed in
    unmeasured: int = 0                              # misses whose point is no measurement
    seq: list = field(default_factory=list)         # (captured_ts, hit), in the order thrown
    log: list = field(default_factory=list)         # one `Dart` per counted dart, same order

    def add(self, ts: float, hit: bool, mm, side, landed, game=None, key=None, xy=None,
            measurable: bool = True) -> None:
        """`measurable` False: a dart whose miss is never measured by rule (a finishing dart on
        50), so it is not counted as an unmeasured one either."""
        self.darts += 1
        self.hits += 1 if hit else 0
        self.seq.append((ts, hit))
        x, y = xy if xy else (None, None)
        self.log.append(Dart(ts, hit, game, key, None if hit else mm, x, y))
        if hit:
            return
        if mm is None:
            self.unmeasured += 1 if measurable else 0
            return
        self.miss_mm.append(mm)
        if side is not None:
            self.sides[side] += 1
        if side == WRONG:
            self.wrong[landed] += 1

    @property
    def hit_pct(self) -> float | None:
        return round(100.0 * self.hits / self.darts, 1) if self.darts >= MIN_DARTS else None

    @property
    def median_mm(self) -> float | None:
        """The median over the MISSED darts: with the hits in as 0, any target hit half the
        time would read 0 mm."""
        if len(self.miss_mm) < MIN_MISSES:
            return None
        return round(statistics.median(self.miss_mm), 1)

    @property
    def shares(self) -> dict | None:
        """{inside, outside, wrong}: whole percent of the measured misses that have a side."""
        n = sum(self.sides.values())
        if n < MIN_MISSES:
            return None
        return {k: round(100.0 * self.sides[k] / n) for k in (INSIDE, OUTSIDE, WRONG)}

    @property
    def wrong_mostly(self):
        """The number most wrong-number darts landed in, once it holds half of them."""
        n = sum(self.wrong.values())
        if n < MIN_MISSES:
            return None
        number, k = min(self.wrong.items(), key=lambda kv: (-kv[1], kv[0]))
        return number if 2 * k >= n else None


@dataclass
class Reading:
    rows: dict = field(default_factory=dict)        # (target, ring) -> Tally
    total: Tally = field(default_factory=Tally)
    bounces: int = 0
    no_target: int = 0

    @property
    def not_counted(self) -> int:
        return self.bounces + self.no_target


def read(mode: str, throws, variant: str | None = None, games=None, modes=None,
         variants=None) -> Reading:
    """Every live dart of these games, in the order given (oldest first for a trend). `games`:
    the game of each dart, in step with `throws`; without it the dart's own `run_id`. `modes` /
    `variants`: each dart's own mode and variant, for the pooled `POOLED_DOUBLES`."""
    out = Reading()
    pooled = mode == POOLED_DOUBLES
    for i, t in enumerate(throws):
        if t.get("voided"):
            continue
        m = modes[i] if modes is not None else mode
        v = variants[i] if variants is not None else variant
        aim = double_aim(m, t, v) if pooled else aim_of(m, t, v)
        if pooled and aim is None:
            continue                     # not a dart at a double: no part of this card
        if t.get("bounce"):
            out.bounces += 1
            continue
        if aim is None:
            out.no_target += 1
            continue
        target, ring, bull_outer, hit = aim
        mm = side = landed = xy = None
        no_mm = target == "Bull" and m in FINISH_MODES
        if measured(t) and not no_mm:
            xy = (float(t["x_mm"]), float(t["y_mm"]))
        if not hit and xy:
            mm, side = edge_distance(xy[0], xy[1], target, ring, bull_outer)
            landed = sector_at(*xy)
            if mm <= 0.0:
                mm = side = None     # the point lies in the bed, the score says it missed
        ts = float(t.get("captured_ts") or 0.0)
        game = games[i] if games is not None else t.get("run_id")
        for tally in (out.rows.setdefault((target, ring), Tally()), out.total):
            tally.add(ts, hit, mm, side, landed, game, (target, ring), xy, measurable=not no_mm)
    return out


# --- trend -----------------------------------------------------------------------------------

def _hit_games(log) -> int:
    games = {d.game for d in log}
    return 0 if None in games else len(games)


def sides_for_trend(now: list, before: list):
    """(now, before) `Dart` rows cut to the same length: every dart of `now` (the newest
    `TREND_MAX` at most) against as many of the darts thrown just before. None when either side
    has fewer than `TREND_MIN` darts or `TREND_MIN_GAMES` games, or a dart whose game is not
    known: nothing is guessed."""
    now = list(now)[-TREND_MAX:]
    before = list(before)[-len(now):] if now else []
    if len(now) < TREND_MIN or len(before) < TREND_MIN:
        return None
    if _hit_games(now) < TREND_MIN_GAMES or _hit_games(before) < TREND_MIN_GAMES:
        return None
    return now, before


def _rate_by_game(side: list, pooled: float):
    """(hit rate, its variance with the GAME as the unit, games). The variance is the spread of
    the games' hits round the side's rate, and never less than the same darts thrown one by one
    at that rate would give: a side whose games all hit alike is not more certain than that. A
    side with no hits (or only hits) takes the rate of both sides for that floor."""
    by: dict = {}
    for d in side:
        row = by.setdefault(d.game, [0, 0])
        row[0] += 1
        row[1] += 1 if d.hit else 0
    n, games = len(side), len(by)
    p = sum(r[1] for r in by.values()) / n
    var = games / (games - 1.0) * sum((k - m * p) ** 2 for m, k in by.values()) / n ** 2
    floor = p * (1.0 - p) / n or pooled * (1.0 - pooled) / n
    return p, max(var, floor), games


def trend(now: list, before: list, tested: int) -> dict | None:
    """An arrow for one row, or None. `now`, `before`: `Dart` rows (hit, game). `tested`: how
    many rows of the table are tested at once; the cut is `ALPHA` shared between them and
    between the two directions, against Student's t on the smaller side's games less one."""
    cut = sides_for_trend(now, before)
    if cut is None:
        return None
    a, b = cut
    pooled = (sum(d.hit for d in a) + sum(d.hit for d in b)) / (len(a) + len(b))
    if pooled in (0.0, 1.0):
        return None
    (pa, va, ga), (pb, vb, gb) = _rate_by_game(a, pooled), _rate_by_game(b, pooled)
    t = (pa - pb) / math.sqrt(va + vb)
    if t == 0.0 or _t_tail(t, min(ga, gb) - 1.0) > ALPHA / (2 * max(1, tested)):
        return None
    return {"dir": "up" if t > 0 else "down", "points": round(abs(100.0 * pa - 100.0 * pb)),
            "now": len(a), "before": len(b)}


# --- the distance arrow ----------------------------------------------------------------------

def _betacf(a: float, b: float, x: float) -> float:
    tiny = 1e-300
    c, d = 1.0, 1.0 - (a + b) * x / (a + 1.0)
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        for num in (m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m)),
                    -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1))):
            d = 1.0 + num * d
            d = 1.0 / (d if abs(d) > tiny else tiny)
            c = 1.0 + num / c
            c = c if abs(c) > tiny else tiny
            step = d * c
            h *= step
        if abs(step - 1.0) < 1e-12:
            break
    return h


def _t_tail(t: float, df: float) -> float:
    """Student's t, one side: the chance of a value at least as far out as `t`, by the
    incomplete beta function (continued fraction). No dependency: the stats code is pure."""
    x = df / (df + t * t)
    if x >= 1.0:
        return 0.5
    a, b = df / 2.0, 0.5
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
                     + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        two = front * _betacf(a, b, x) / a
    else:
        two = 1.0 - front * _betacf(b, a, 1.0 - x) / b
    return max(0.0, min(0.5, two / 2.0))


def _ranks_by_game(a: list, b: list):
    """Rank every value of both sides together (ties share a rank), then per side: the mean
    rank, its variance with the GAME as the unit (darts of one game are not independent draws),
    and the games. A side with one game, or without any spread between its games, has none."""
    vals = sorted(v for _g, v in a + b)
    rank: dict = {}
    i = 0
    while i < len(vals):
        j = i
        while j < len(vals) and vals[j] == vals[i]:
            j += 1
        rank[vals[i]] = (i + j + 1) / 2.0
        i = j
    out = []
    for side in (a, b):
        by: dict = {}
        for g, v in side:
            row = by.setdefault(g, [0, 0.0])
            row[0] += 1
            row[1] += rank[v]
        n, games = len(side), len(by)
        mean = sum(r[1] for r in by.values()) / n
        var = (games / (games - 1.0) * sum((r[1] - r[0] * mean) ** 2 for r in by.values()) / n ** 2
               if games > 1 else None)
        out.append((mean, var, games))
    return out


def spread(log) -> list:
    """[(game, mm)]: how far each measured dart (hit or miss) lies from the middle of the
    measured darts at ITS target in this list. Moving every reading by the same few mm, which is
    what another calibration does to one bed, leaves these distances as they were. Each is scaled
    by sqrt(k / (k - 1)) for a middle taken from k darts, so a target with few darts does not
    read tighter than the same target with many. Under `SPREAD_MIN` darts a target has no middle
    and is left out."""
    by: dict = {}
    for d in log:
        if d.x is not None:
            by.setdefault(d.key, []).append(d)
    out = []
    for darts in by.values():
        k = len(darts)
        if k < SPREAD_MIN:
            continue
        cx, cy = sum(d.x for d in darts) / k, sum(d.y for d in darts) / k
        scale = math.sqrt(k / (k - 1.0))
        out += [(d.game, d.ts, scale * math.hypot(d.x - cx, d.y - cy)) for d in darts]
    out.sort(key=lambda r: r[1])       # the order thrown; equal times keep the order given
    return [(g, mm) for g, _ts, mm in out]


def dist_sides(now: list, before: list):
    """(now, before): the two sides the hit arrow compares, as `Dart` rows: every dart of `now`
    (the newest `TREND_MAX` at most) and as many thrown just before."""
    now = list(now)[-TREND_MAX:]
    return now, (list(before)[-len(now):] if now else [])


def _misses(log) -> list:
    return [d.mm for d in log if d.mm is not None]


def _games(log) -> int:
    games = {d.game for d in log if d.x is not None}
    return 0 if None in games else len(games)


def dist_testable(now: list, before: list) -> bool:
    """Enough on both sides to test: `DIST_MIN` measured misses and `DIST_MIN_GAMES` games. A
    dart whose game is not known makes its side untestable: nothing is guessed."""
    a, b = dist_sides(now, before)
    return all(len(_misses(s)) >= DIST_MIN and _games(s) >= DIST_MIN_GAMES for s in (a, b))


def dist_trend(now: list, before: list, tested: int) -> dict | None:
    """The distance arrow for one row, or None: {dir: closer / further, mm, now, before}, the
    counts being the measured misses on each side.

    The TEST is on the spread (`spread`), ranked over both sides, the game as the unit, against
    Student's t on the smaller side's games less one; the cut is `DIST_ALPHA` shared between the
    rows tested and the two directions. The FIGURE is the change of the median miss, and it is
    only given when it went the same way by `DIST_MIN_MM` or more."""
    if not dist_testable(now, before):
        return None
    a, b = dist_sides(now, before)
    (mean_a, var_a, games_a), (mean_b, var_b, games_b) = _ranks_by_game(spread(a), spread(b))
    if var_a is None or var_b is None or var_a + var_b <= 0.0:
        return None
    z = (mean_a - mean_b) / math.sqrt(var_a + var_b)
    if z == 0.0 or _t_tail(z, min(games_a, games_b) - 1.0) > DIST_ALPHA / (2 * max(1, tested)):
        return None
    ma, mb = _misses(a), _misses(b)
    change = statistics.median(ma) - statistics.median(mb)
    if (change < 0) != (z < 0) or abs(change) < DIST_MIN_MM:
        return None
    return {"dir": CLOSER if change < 0 else FURTHER, "mm": round(abs(change), 1),
            "now": len(ma), "before": len(mb)}


# --- weeks -----------------------------------------------------------------------------------

def _monday(ts: float) -> date:
    d = datetime.fromtimestamp(ts).date()
    return d - timedelta(days=d.weekday())


def weeks(seq, n: int = WEEKS) -> list[dict]:
    """The last `n` calendar weeks (from Monday, the board's clock) up to the newest dart:
    [{start, darts, hits}], oldest first, a week without darts included as 0."""
    seq = [(ts, hit) for ts, hit in seq if ts]
    if not seq:
        return []
    by: dict = {}
    for ts, hit in seq:
        row = by.setdefault(_monday(ts), [0, 0])
        row[0] += 1
        row[1] += 1 if hit else 0
    last = max(by)
    first = max(min(by), last - timedelta(weeks=n - 1))
    out = []
    d = first
    while d <= last:
        darts, hits = by.get(d, (0, 0))
        out.append({"start": d, "darts": darts, "hits": hits})
        d += timedelta(weeks=1)
    return out


def weeks_miss(log, n: int = WEEKS) -> list[dict]:
    """The same weeks as `weeks`, for the miss distance: [{start, misses, median}], `misses` the
    measured misses of the week and `median` their median in mm, None under `MIN_MISSES`."""
    out = []
    by: dict = {}
    for d in log:
        if d.ts and d.mm is not None:
            by.setdefault(_monday(d.ts), []).append(d.mm)
    for w in weeks([(d.ts, d.hit) for d in log], n):
        mm = by.get(w["start"], [])
        out.append({"start": w["start"], "misses": len(mm),
                    "median": round(statistics.median(mm), 1) if len(mm) >= MIN_MISSES else None})
    return out
