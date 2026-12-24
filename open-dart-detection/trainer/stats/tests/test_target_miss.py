"""The target drills per target: the bed-edge distance, the three-way split, the counts that are
left out, and the arrow that only shows on a real change (part 2)."""
import math
import random
import statistics
from datetime import datetime

import pytest

from calibration import board_model as bm
from trainer.games.around_the_clock import AroundTheClock, AroundTheWorld
from trainer.games.bobs_27 import Bobs27
from trainer.games.checkout_routes import CheckoutRoutes
from trainer.games.jdc import JDC
from trainer.stats import target_miss as M


def _xy(number, r, off_deg=0.0) -> tuple[float, float]:
    """A point at radius `r` on the centre line of `number`, turned `off_deg` clockwise."""
    a = math.radians(90.0 - 18.0 * bm.SECTOR_ORDER.index(number) - off_deg)
    return r * math.cos(a), r * math.sin(a)


def _dart(target, x, y, ring_wanted="double", ts=1.0, **ctx):
    """A dart scored where it lies, stamped as thrown at `target`."""
    s = bm.score_at(x, y)
    ring = {"MISS": "miss", "BULL": "bull", "25": "25"}.get(s) or {"S": "single", "D": "double", "T": "triple"}[s[0]]
    sector = int(s[1:]) if s[0] in "SDT" and s != "25" else None
    return {"score": s, "ring": ring, "sector": sector, "x_mm": x, "y_mm": y, "voided": False,
            "proposed_x_mm": x, "proposed_y_mm": y, "corrected": 0, "late_add": 0,
            "captured_ts": ts, "context": {"target": target, "target_ring": ring_wanted, **ctx}}


# --- the distance ----------------------------------------------------------------------------

def test_three_mm_outside_the_double_at_the_target_number_reads_three_mm_outside():
    mm, side = M.edge_distance(*_xy(16, bm.DOUBLE_OUTER_MM + 3.0), 16, "double")
    assert mm == pytest.approx(3.0) and side == M.OUTSIDE


def test_short_of_the_double_reads_inside():
    mm, side = M.edge_distance(*_xy(16, bm.DOUBLE_INNER_MM - 5.5), 16, "double")
    assert mm == pytest.approx(5.5) and side == M.INSIDE
    mm, side = M.edge_distance(*_xy(20, bm.TRIPLE_OUTER_MM + 2.0), 20, "triple")
    assert mm == pytest.approx(2.0) and side == M.OUTSIDE


def test_a_hit_reads_zero():
    assert M.edge_distance(*_xy(16, 166.0), 16, "double") == (0.0, None)
    assert M.edge_distance(*_xy(16, 166.0, 8.9), 16, "double") == (0.0, None)
    assert M.edge_distance(*_xy(7, 60.0), 7, "segment") == (0.0, None)
    assert M.edge_distance(3.0, 4.0, "Bull", "double") == (0.0, None)


def test_the_neighbouring_number_reads_wrong_number_with_its_distance():
    """In the double ring, 12 degrees off the centre line: 3 degrees past the wire, which at
    166 mm is 166 * sin(3 deg) = 8.7 mm from the wire."""
    x, y = _xy(16, 166.0, 12.0)
    assert bm.score_at(x, y) == "D8"                       # 8 is clockwise of 16
    mm, side = M.edge_distance(x, y, 16, "double")
    assert side == M.WRONG and mm == pytest.approx(166.0 * math.sin(math.radians(3.0)))


def test_past_the_wire_and_outside_the_ring_measures_to_the_corner():
    x, y = _xy(16, 175.0, 12.0)
    cx, cy = _xy(16, bm.DOUBLE_OUTER_MM, 9.0)              # the bed's outer corner on that wire
    mm, side = M.edge_distance(x, y, 16, "double")
    assert side == M.WRONG and mm == pytest.approx(math.hypot(x - cx, y - cy))


def test_the_bull_is_a_disc_and_a_miss_there_has_no_side():
    assert M.edge_distance(0.0, 10.0, "Bull", "double") == (pytest.approx(10.0 - bm.INNER_BULL_MM), None)
    assert M.edge_distance(0.0, 10.0, "Bull", "segment", bull_outer=True) == (0.0, None)
    assert M.edge_distance(0.0, 20.0, "Bull", "segment", bull_outer=True)[0] == pytest.approx(20.0 - bm.OUTER_BULL_MM)


def test_zero_exactly_when_the_board_scores_the_point_in_the_bed():
    rnd = random.Random(7)
    letter = {"double": "D", "triple": "T"}
    for _ in range(4000):
        x, y = rnd.uniform(-200, 200), rnd.uniform(-200, 200)
        n = rnd.randint(1, 20)
        s = bm.score_at(x, y)
        for ring in ("double", "triple"):
            assert (M.edge_distance(x, y, n, ring)[0] == 0.0) == (s == "%s%d" % (letter[ring], n)), (x, y, n)
        in_number = s[0] in "SDT" and s != "25" and int(s[1:]) == n
        assert (M.edge_distance(x, y, n, "segment")[0] == 0.0) == in_number, (x, y, n)


def test_the_distance_is_the_nearest_point_of_the_bed():
    """Against a brute-force search over a fine grid of the bed."""
    rnd = random.Random(11)
    for ring, (r0, r1) in (("double", (bm.DOUBLE_INNER_MM, bm.DOUBLE_OUTER_MM)),
                           ("triple", (bm.TRIPLE_INNER_MM, bm.TRIPLE_OUTER_MM))):
        bed = [_xy(20, r0 + (r1 - r0) * i / 40.0, -9.0 + 18.0 * j / 180.0)
               for i in range(41) for j in range(181)]
        for _ in range(150):
            x, y = rnd.uniform(-200, 200), rnd.uniform(-200, 200)
            brute = min(math.hypot(x - bx, y - by) for bx, by in bed)
            assert M.edge_distance(x, y, 20, ring)[0] == pytest.approx(brute, abs=0.2), (x, y)


# --- each game's own stamp and rule ----------------------------------------------------------

def _stamp(game, x, y):
    ctx = game.throw_context()
    return _dart(ctx.get("target"), x, y, **{k: v for k, v in ctx.items() if k != "target"})


def test_the_bed_comes_from_what_each_game_stamps():
    x, y = _xy(1, 166.0)
    assert M.aim_of("around_the_clock", _stamp(AroundTheClock(variant="doubles"), x, y)) == (1, "double", False, True)
    assert M.aim_of("around_the_clock", _stamp(AroundTheClock(), x, y)) == (1, "segment", True, True)
    assert M.aim_of("around_the_clock", _stamp(AroundTheClock(variant="triples"), x, y)) == (1, "triple", False, False)
    assert M.aim_of("around_the_world", _stamp(AroundTheWorld(), x, y)) == (1, "segment", True, True)
    assert M.aim_of("bobs_27", _stamp(Bobs27(), x, y)) == (1, "double", False, True)
    jdc = _stamp(JDC(), *_xy(10, 60.0))
    assert M.aim_of("jdc", jdc) == (10, "segment", False, True)
    routes = CheckoutRoutes()
    t = _stamp(routes, *_xy(routes.current_target, 150.0))
    assert M.aim_of("checkout_routes", t) == (routes.current_target, "double", False, False)


def test_an_old_clock_row_takes_its_ring_from_the_variant_and_is_not_guessed_without_one():
    t = _dart(5, *_xy(5, 166.0))
    del t["context"]["target_ring"]
    assert M.aim_of("around_the_clock", t) is None
    assert M.aim_of("around_the_clock", t, variant="doubles") == (5, "double", False, True)
    t["context"]["variant"] = "any"
    assert M.aim_of("around_the_clock", t, variant="doubles") == (5, "segment", True, True)


# --- the table's numbers ---------------------------------------------------------------------

def _misses(n, r=175.0, off=0.0, target=16):
    return [_dart(target, *_xy(target, r, off)) for _ in range(n)]


def test_hit_rate_median_and_the_three_shares():
    darts = ([_dart(16, *_xy(16, 166.0))] * 8                       # 8 hits
             + _misses(6, 172.0) + _misses(1, 190.0)                 # outside: 2 mm x6, one wild 20
             + _misses(3, 158.0)                                     # inside: 4 mm
             + _misses(2, 166.0, 12.0))                              # in D8: 8.7 mm
    row = M.read("bobs_27", darts).rows[(16, "double")]
    assert (row.darts, row.hits, row.hit_pct) == (20, 8, 40.0)
    assert len(row.miss_mm) == 12 and row.median_mm == 3.0           # the wild dart does not move it
    assert row.shares == {"inside": 25, "outside": 58, "wrong": 17}
    assert row.wrong == {8: 2}


def test_a_cell_without_enough_darts_has_no_figure():
    row = M.read("bobs_27", [_dart(16, *_xy(16, 166.0))] * 5 + _misses(4)).rows[(16, "double")]
    assert row.darts == 9 and row.hit_pct is None
    assert row.median_mm is None and row.shares is None
    row = M.read("bobs_27", [_dart(16, *_xy(16, 166.0))] * 5 + _misses(5)).rows[(16, "double")]
    assert row.hit_pct == 50.0 and row.median_mm is None             # 10 darts, 5 misses


def test_the_wrong_number_is_named_once_half_of_them_land_there():
    r = M.read("bobs_27", _misses(7, 166.0, 12.0) + _misses(3, 166.0, -12.0)).rows[(16, "double")]
    assert r.wrong_mostly == 8
    r = M.read("bobs_27", _misses(4, 166.0, 12.0) + _misses(3, 166.0, -12.0)).rows[(16, "double")]
    assert r.wrong_mostly is None                                    # 7 darts say too little


def test_bounces_and_darts_without_a_target_are_left_out_and_counted():
    bounce = dict(_dart(16, *_xy(16, 100.0)), bounce=1, x_mm=None, y_mm=None, ring="miss", score="MISS")
    blank = _dart(None, *_xy(16, 100.0))
    voided = dict(_dart(16, *_xy(16, 166.0)), voided=True)
    got = M.read("bobs_27", [bounce, blank, voided, _dart(16, *_xy(16, 166.0))])
    assert (got.bounces, got.no_target, got.not_counted) == (1, 1, 2)
    assert got.total.darts == 1 and got.total.hits == 1


def test_only_a_reading_the_player_let_stand_is_measured():
    """The stored point is the final one: a tap when the dart was corrected or added by hand.
    Those misses count for the rate and not for the mm."""
    miss = _dart(16, *_xy(16, 150.0))
    no_point = dict(miss, x_mm=None, y_mm=None)
    tapped = dict(miss, corrected=1)
    by_hand = dict(miss, late_add=1, proposed_x_mm=None, proposed_y_mm=None)
    restored = dict(miss, backfilled=1)
    # the label says single 16, the point lies in the double
    stale = dict(_dart(16, *_xy(16, 166.0)), ring="single", score="S16")
    row = M.read("bobs_27", [no_point, tapped, by_hand, restored, stale] + _misses(10)).rows[(16, "double")]
    assert (row.darts, row.hits, row.unmeasured, len(row.miss_mm)) == (15, 0, 5, 10)


def test_the_hit_is_the_games_rule_not_the_point():
    """A dart corrected to D16 whose point lies outside the ring is a hit, with no mm."""
    t = dict(_dart(16, *_xy(16, 173.0)), ring="double", sector=16, score="D16")
    row = M.read("bobs_27", [t]).rows[(16, "double")]
    assert (row.hits, row.miss_mm, row.unmeasured) == (1, [], 0)


# --- the arrow -------------------------------------------------------------------------------

def _flags(hits, per_game=3, game0=0, key=(16, "double")):
    """One `Dart` row per hit flag, `per_game` darts a game, games numbered from `game0`."""
    return [M.Dart(float(game0 + i), h, game0 + i // per_game, key, None, None, None)
            for i, h in enumerate(hits)]


def _trend(now, before, tested=1, per_game=3):
    return M.trend(_flags(now, per_game, 10 ** 6), _flags(before, per_game), tested)


def test_no_arrow_under_thirty_darts_a_side():
    assert _trend([True] * 29, [False] * 200) is None
    assert _trend([True] * 200, [False] * 29) is None
    assert _trend([True] * 30, [False] * 30)["dir"] == "up"


def test_no_arrow_under_five_games_a_side():
    """Darts of one game share the evening: 60 darts in four games are four draws, not 60."""
    assert _trend([True] * 60, [False] * 60, per_game=15) is None
    assert _trend([True] * 60, [False] * 60, per_game=12)["dir"] == "up"
    assert M.trend(_flags([True] * 60, 3, 100), _flags([False] * 60, 15), 1) is None


def test_a_dart_whose_game_is_not_known_makes_the_row_untestable():
    now = _flags([True] * 60, 3, 100)
    now[5] = now[5]._replace(game=None)
    assert M.trend(now, _flags([False] * 60), 1) is None
    assert M.sides_for_trend(now, _flags([False] * 60)) is None


def test_the_sides_are_the_same_number_of_darts():
    got = _trend([True] * 40, [True] * 500 + [False] * 40)
    assert (got["now"], got["before"], got["dir"], got["points"]) == (40, 40, "up", 100)


def test_a_real_change_gets_an_arrow_in_its_direction():
    now = [True] * 3 + [False] * 3
    before = [True] + [False] * 5
    now, before = now * 10, before * 8 + ([True] * 2 + [False] * 4) * 2      # 30 of 60, 12 of 60
    assert _trend(now, before, per_game=6) == {"dir": "up", "points": 30, "now": 60, "before": 60}
    assert _trend(before, now, per_game=6)["dir"] == "down"


def test_a_gap_that_chance_explains_gets_none():
    """24 of 60 against 18 of 60: ten points, and one time in six by chance."""
    assert _trend([True] * 24 + [False] * 36, [True] * 18 + [False] * 42) is None


def test_hits_bunched_in_a_few_games_are_no_change():
    """150 darts a side in five games of 30. Now 45 hits all in three good games, before 25
    spread over four: Fisher's test on darts (p 0.004 one way) gives an arrow, the games do not
    carry one."""
    now = [True] * 15 + [False] * 15
    now = now * 3 + [False] * 60
    before = [False] * 30 + ([True] * 10 + [False] * 20) * 2 + [True] * 5 + [False] * 25 + [False] * 30
    before = before[:150]
    assert sum(now) == 45 and sum(before) == 25 and len(before) == 150
    assert _trend(now, before, per_game=30) is None


def test_equal_skill_almost_never_gets_an_arrow():
    """1,500 seeded tables of 21 targets, one true rate before and now: an arrow is a wrong
    claim. The cut is shared between the rows, so it is counted per TABLE."""
    said = tables = 0
    for rate in (0.1, 0.3, 0.6):
        for seed in range(500):
            rnd = random.Random(seed * 13 + int(rate * 100))
            tables += 1
            rows = [([rnd.random() < rate for _ in range(n)], [rnd.random() < rate for _ in range(n)])
                    for n in [rnd.choice((30, 45, 90)) for _ in range(21)]]
            if any(_trend(now, before, len(rows)) for now, before in rows):
                said += 1
    assert said <= tables * 0.01, "%d of %d equal-skill tables got an arrow" % (said, tables)


def test_good_and_bad_games_at_equal_skill_almost_never_get_an_arrow():
    """The same player, every game's hit rate 20 % up or down (scatter of a log-normal), 30 darts
    a game, 10 games a side, one row: with the darts taken as independent (Fisher, trainer
    0.11.49) this gives far more arrows than the cut allows."""
    said = 0
    for seed in range(1000):
        rnd = random.Random(seed)
        sides = []
        for _ in range(2):
            hits = []
            for _g in range(10):
                p = min(0.95, 0.3 * math.exp(rnd.gauss(0, 0.35)))
                hits += [rnd.random() < p for _ in range(30)]
            sides.append(hits)
        said += 1 if _trend(sides[0], sides[1], per_game=30) else 0
    assert said <= 15, "%d of 1000 equal-skill rows got an arrow" % said


def test_a_player_who_got_better_is_told_most_of_the_time():
    said = 0
    for seed in range(200):
        rnd = random.Random(seed)
        now = [rnd.random() < 0.45 for _ in range(150)]
        before = [rnd.random() < 0.20 for _ in range(150)]
        got = _trend(now, before)
        said += 1 if got and got["dir"] == "up" else 0
    assert said >= 180


# --- the distance arrow  --------------------------------------------------

def _player(rnd, sigma, darts, per_game=3, target=16, aim=0.0, shift=(0.0, 0.0), game0=0, ts=1.0):
    """`darts` darts at a double from a player with Gaussian scatter `sigma` mm round the bed's
    middle (`aim` mm further out), `per_game` darts a game. `shift` moves every reading: a board
    whose calibration changed."""
    cx, cy = _xy(target, 166.0 + aim)
    out = []
    for i in range(darts):
        x, y = cx + rnd.gauss(0, sigma) + shift[0], cy + rnd.gauss(0, sigma) + shift[1]
        out.append(dict(_dart(target, x, y, ts=ts), run_id="g%d" % (game0 + i // per_game)))
    return out


def _log(darts, mode="bobs_27"):
    return M.read(mode, darts).total.log


def _dist(now, before, tested=1):
    return M.dist_trend(_log(now), _log(before), tested)


def test_a_group_that_got_tighter_gets_a_closer_arrow_with_the_change_in_mm():
    rnd = random.Random(3)
    before, now = _player(rnd, 19.0, 300), _player(rnd, 11.0, 300, game0=1000)
    got = _dist(now, before)
    assert got is not None
    med_before = M.read("bobs_27", before).total.median_mm
    med_now = M.read("bobs_27", now).total.median_mm
    assert med_before is not None and med_now is not None
    assert got["dir"] == "closer" and got["mm"] == round(med_before - med_now, 1) >= M.DIST_MIN_MM
    assert (got["now"], got["before"]) == (len(_log(now)) - sum(d.hit for d in _log(now)),
                                           len(_log(before)) - sum(d.hit for d in _log(before)))
    further = _dist(before, now)
    assert further is not None
    assert further["dir"] == "further"


def test_under_thirty_measured_misses_a_side_there_is_no_distance_arrow():
    rnd = random.Random(4)
    before, now = _player(rnd, 25.0, 300), _player(rnd, 8.0, 33, game0=1000)
    assert len(M.read("bobs_27", now).total.miss_mm) < M.DIST_MIN
    assert _dist(now, before) is None
    assert not M.dist_testable(_log(now), _log(before))


def test_the_game_is_the_unit_so_two_long_games_are_no_arrow():
    """The same darts: thrown over many games they carry an arrow, as one game a side (one good
    evening against one bad one) they carry none."""
    rnd = random.Random(5)
    before, now = _player(rnd, 19.0, 300), _player(rnd, 11.0, 300, game0=1000)
    assert _dist(now, before) is not None
    one = lambda darts, g: [dict(d, run_id=g) for d in darts]             # noqa: E731
    assert _dist(one(now, "a"), one(before, "b")) is None
    four = lambda darts, g: [dict(d, run_id="%s%d" % (g, i % 4)) for i, d in enumerate(darts)]  # noqa: E731
    assert _dist(four(now, "a"), four(before, "b")) is None
    assert not M.dist_testable(_log(four(now, "a")), _log(four(before, "b")))


def test_darts_without_a_game_are_no_arrow():
    rnd = random.Random(5)
    strip = lambda darts: [{k: v for k, v in d.items() if k != "run_id"} for d in darts]   # noqa: E731
    assert _dist(strip(_player(rnd, 11.0, 300)), strip(_player(rnd, 19.0, 300))) is None


def test_the_same_dart_over_and_over_is_no_arrow():
    """No scatter at all on a side: nothing to rank, so a dash."""
    far = [dict(_dart(16, *_xy(16, 185.0)), run_id="a%d" % (i // 3)) for i in range(90)]
    near = [dict(_dart(16, *_xy(16, 172.0)), run_id="b%d" % (i // 3)) for i in range(90)]
    assert _dist(near, far) is None


def test_a_small_change_is_not_said_however_many_darts():
    """Under 2 mm in the median is not a change a player can use, and it is the size a moved
    calibration can add to an off-centre group."""
    rnd = random.Random(8)
    before, now = _player(rnd, 16.0, 1000), _player(rnd, 14.6, 1000, game0=5000)
    med_before = M.read("bobs_27", before).total.median_mm
    med_now = M.read("bobs_27", now).total.median_mm
    assert med_before is not None and med_now is not None
    got = med_before - med_now
    assert 0 < got < M.DIST_MIN_MM and _dist(now, before) is None


def test_a_moved_calibration_is_not_an_improvement():
    """The same player, 10 mm off the middle of the bed, and every reading 3 mm further out in
    the newer darts (a calibration the board's stats cannot see). The median miss moves by more
    than a millimetre; the group is as wide as it was, and that is what the arrow is tested on."""
    said = 0
    for seed in range(150):
        rnd = random.Random(1000 + seed)
        before = _player(rnd, 18.8, 180, aim=10.0)
        ux, uy = _xy(16, 3.0)
        now = _player(rnd, 18.8, 180, aim=10.0, shift=(ux, uy), game0=1000)
        said += 1 if _dist(now, before) else 0
    assert said <= 3, "%d of 150 moved boards read as a change" % said


def test_equal_skill_almost_never_gets_a_distance_arrow():
    """Seeded tables of 21 targets and the All row at one skill, with good and bad games (each
    game's scatter 20 % up or down): counted per TABLE, as for the hit rate."""
    said = 0
    for seed in range(60):
        rnd = random.Random(7000 + seed)
        sides = []
        for which in (0, 1):
            darts, game = [], 0
            for _ in range(20):
                mood = math.exp(rnd.gauss(0, 0.2))
                for target in range(1, 21):
                    darts += _player(rnd, 18.8 * mood, 3, target=target, game0=which * 10000 + game)
                game += 1
            sides.append(M.read("bobs_27", darts))
        before, now = sides
        rows = [(now.rows[k].log, before.rows[k].log) for k in now.rows] + [(now.total.log, before.total.log)]
        tested = sum(1 for a, b in rows if M.dist_testable(a, b))
        assert tested == 21
        said += 1 if any(M.dist_trend(a, b, tested) for a, b in rows) else 0
    assert said <= 1, "%d of 60 equal-skill tables got a distance arrow" % said


def test_the_distance_arrow_finds_an_improvement_the_hit_rate_arrow_does_not():
    """Median miss 12 mm down to 9 mm (scatter 18.8 to 15.1 mm, hit rate 14 % to 19 %), 175
    darts a side at one target, the cut shared between 22 rows."""
    by_mm = by_hits = 0
    for seed in range(60):
        rnd = random.Random(seed)
        before, now = _player(rnd, 18.8, 175), _player(rnd, 15.1, 175, game0=1000)
        a, b = _log(now), _log(before)
        got = M.dist_trend(a, b, 22)
        by_mm += 1 if got and got["dir"] == "closer" else 0
        by_hits += 1 if M.trend(a, b, 22) else 0
    assert by_mm >= 15 and by_hits <= 2, (by_mm, by_hits)


def test_every_target_is_measured_round_its_own_middle_on_the_all_row():
    """Two targets on opposite sides of the board: the All row ranks each dart's distance from
    the middle of the darts at ITS target, so the row is no wider than its targets."""
    rnd = random.Random(2)
    darts = _player(rnd, 5.0, 200, target=16) + _player(rnd, 5.0, 200, target=20, game0=500)
    spread = [mm for _game, mm in M.spread(M.read("bobs_27", darts).total.log)]
    assert len(spread) == 400 and 5.0 < statistics.median(spread) < 7.0
    # a target with too few darts to have a middle is left out
    assert len(M.spread(M.read("bobs_27", darts + _player(rnd, 5.0, 4, target=3, game0=900)).total.log)) == 400


def test_the_students_tail_is_the_tables():
    assert M._t_tail(2.776, 4) == pytest.approx(0.025, abs=2e-4)
    assert M._t_tail(1.96, 1e6) == pytest.approx(0.025, abs=2e-4)
    assert M._t_tail(-12.0, 9) < 1e-6


# --- weeks -----------------------------------------------------------------------------------

def _ts(y, m, d):
    return datetime(y, m, d, 12, 0).timestamp()


def test_weeks_start_on_monday_and_an_empty_week_is_kept():
    seq = [(_ts(2026, 11, 2), True), (_ts(2026, 11, 8), False),      # Mon and Sun of one week
           (_ts(2026, 11, 18), True)]                                # a Wednesday two weeks on
    got = M.weeks(seq)
    assert [(w["start"].isoformat(), w["darts"], w["hits"]) for w in got] == [
        ("2026-11-02", 2, 1), ("2026-11-09", 0, 0), ("2026-11-16", 1, 1)]


def test_only_the_newest_weeks_are_kept():
    seq = [(_ts(2026, 1, 5), True), (_ts(2026, 11, 18), True)]
    got = M.weeks(seq, n=12)
    assert len(got) == 12 and got[-1]["start"].isoformat() == "2026-11-16" and got[0]["darts"] == 0
    assert M.weeks([]) == []


def test_the_median_miss_of_every_week_with_its_measured_misses():
    old = [dict(_dart(16, *_xy(16, 176.0), ts=_ts(2026, 11, 3)), run_id="a")] * 12       # 6 mm out
    tapped = [dict(_dart(16, *_xy(16, 190.0), ts=_ts(2026, 11, 10)), corrected=1)] * 20  # no reading
    new = [dict(_dart(16, *_xy(16, 173.0), ts=_ts(2026, 11, 18)), run_id="b")] * 4
    got = M.weeks_miss(M.read("bobs_27", old + tapped + new).total.log)
    assert [(w["start"].isoformat(), w["misses"], w["median"]) for w in got] == [
        ("2026-11-02", 12, 6.0), ("2026-11-09", 0, None), ("2026-11-16", 4, None)]
    assert M.weeks_miss([]) == []
