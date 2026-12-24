"""The scoring treble is read from where the scoring darts landed (scoring-aim).

Every fixture is synthetic: a seeded Gaussian group around a point on the board."""
import math
import random

import pytest

from calibration.board_model import score_at, sector_at
from trainer.stats import scoring_aim as A

_DEFAULT = {"label": "T20", "sector": 20, "ring": "triple", "source": "default"}
_RING = {"T": "triple", "D": "double", "S": "single"}


def _dart(x, y, intent=_DEFAULT):
    label = score_at(x, y)
    if label == "MISS":
        ring, sector = "miss", None
    elif label in ("BULL", "25"):
        ring, sector = ("bull" if label == "BULL" else "25"), None
    else:
        ring, sector = _RING[label[0]], int(label[1:])
    return {"score": label, "ring": ring, "sector": sector, "x_mm": round(x, 1),
            "y_mm": round(y, 1), "context": {"intent_rule": intent}, "voided": False}


def _group(n, centre, sigma, seed):
    rnd = random.Random(seed)
    return [_dart(centre[0] + rnd.gauss(0, sigma), centre[1] + rnd.gauss(0, sigma))
            for _ in range(n)]


def _at(angle_deg, r=103.0):
    a = math.radians(angle_deg)
    return (r * math.cos(a), r * math.sin(a))


def _scatter(n, seed):
    """A beginner: uniform over the board face."""
    rnd = random.Random(seed)
    out = []
    while len(out) < n:
        x, y = rnd.uniform(-170, 170), rnd.uniform(-170, 170)
        if math.hypot(x, y) <= 170:
            out.append(_dart(x, y))
    return out


def test_the_treble_centre_comes_from_the_board_model():
    assert A.treble_centre(20) == (0.0, 103.0)
    for n in (20, 19, 14, 11, 3):
        x, y = A.treble_centre(n)
        assert sector_at(x, y) == n and score_at(x, y) == "T%d" % n


def test_only_scoring_phase_darts_are_read():
    route = {"label": "D16", "sector": 16, "ring": "double", "source": "route"}
    leave = {"label": "S8", "sector": 8, "ring": "single", "source": "leave"}
    darts = [_dart(0, 103), _dart(0, 103, intent=route), _dart(0, 103, intent=leave),
             {**_dart(0, 103), "context": {}}]
    assert len(A.scoring_darts(darts)) == 1


def test_a_tight_t20_group_reads_treble_20():
    aim = A.read_aim(_group(60, A.treble_centre(20), 18, seed=1))
    assert aim["status"] == "clear" and aim["label"] == "T20"
    home = aim["homes"][0]
    assert len(aim["homes"]) == 1
    assert (home["x"], home["y"]) == (0.0, 103.0) and aim["of"] == 60 and aim["inferred"] is True


def test_a_left_hander_at_t14_reads_treble_14():
    aim = A.read_aim(_group(80, A.treble_centre(14), 22, seed=2))
    assert aim["status"] == "clear" and [h["label"] for h in aim["homes"]] == ["T14"]


def test_a_group_between_t14_and_t11_is_read_as_the_higher_number():
    """The near-tie PRIOR: landing data cannot tell a low T14 from a T11, so the bigger number
    wins while it holds TIE_RATIO of the busiest sector's darts AND the group's centre leans
    towards it (LEAN_DEG). The group sits 7° from the 11's middle towards the 14."""
    darts = _group(80, _at(173, 95), 22, seed=1)          # nearer 11 (180°) than 14 (162°)
    n11 = sum(1 for t in darts if sector_at(t["x_mm"], t["y_mm"]) == 11)
    n14 = sum(1 for t in darts if sector_at(t["x_mm"], t["y_mm"]) == 14)
    assert n11 > n14 >= A.TIE_RATIO * n11                  # the fixture really is a near-tie
    assert A.read_aim(darts)["label"] == "T14"
    # Over many such groups the prior holds most of the time, and the rest is T11 or "not clear",
    # never a third treble.
    reads = [A.read_aim(_group(80, _at(173, 95), 22, seed=s)).get("label") for s in range(50)]
    assert reads.count("T14") >= 35 and set(reads) <= {"T14", "T11", None}


def test_a_tight_t11_group_stays_treble_11():
    """The prior settles near-ties only: a clear T11 group is not promoted to T14."""
    assert A.read_aim(_group(60, A.treble_centre(11), 12, seed=4))["label"] == "T11"


def test_a_t20_group_drifting_towards_t1_stays_treble_20():
    darts = _group(60, _at(82), 22, seed=5)               # 8° towards the 1
    n20 = sum(1 for t in darts if t["sector"] == 20)
    n1 = sum(1 for t in darts if t["sector"] == 1)
    assert n1 > n20                                         # more darts landed in the 1 than the 20
    assert A.read_aim(darts)["label"] == "T20"
    reads = [A.read_aim(_group(60, _at(82), 22, seed=s)).get("label") for s in range(50)]
    assert reads.count("T20") >= 46


@pytest.mark.parametrize("n", [3, 6, 7, 1])
@pytest.mark.parametrize("sigma", [15, 25, 35])
def test_a_low_number_aimer_is_never_promoted_to_a_neighbour(n, sigma):
    """A group CENTRED on T3 / T6 / T7 / T1 read as T17 / T10 / T19 / T18 at a
    normal width, with a ~30 mm offset and a near-zero rate stated confidently. The prior only
    acts on a group whose centre leans towards the higher neighbour; a centred group is its own
    treble, and a reading that is not safe says "aim not clear" (design note)."""
    reads = [A.read_aim(_group(60, A.treble_centre(n), sigma, seed=s)).get("label")
             for s in range(30)]
    wrong = sum(1 for r in reads if r not in ("T%d" % n, None))
    unclear = reads.count(None)
    if sigma == 15:
        assert wrong == 0 and unclear == 0, reads
    elif sigma == 25:
        assert wrong == 0 and unclear <= 3, reads
    else:                     # σ 35 mm over 60 darts: the centre itself is uncertain by a few °
        assert wrong <= 4 and reads.count("T%d" % n) >= 22, reads


def test_two_homes_and_bigger_windows_stay_fast():
    """A career window on a Pi holds tens of thousands of darts: the angle and sector are computed
    once per dart and the attribution is shared, so ten times the darts take about
    ten times as long (quadratic work would take a hundred)."""
    import time

    def best_of_3(n):
        darts = (_group(3 * n // 4, A.treble_centre(20), 25, seed=30)
                 + _group(n // 4, A.treble_centre(19), 25, seed=31))
        took = []
        for _ in range(3):
            t0 = time.perf_counter()
            aim = A.read_aim(darts)
            att = A.attribute(darts, aim)
            A.home_rates(darts, aim, att)
            A.group_stats(darts, aim, att)
            took.append(time.perf_counter() - t0)
        assert [h["label"] for h in aim["homes"]] == ["T20", "T19"]
        return min(took)

    # A ratio, not a wall-clock limit: a busy machine (the release gate at load ~30) slows both
    # sizes alike, and the best of three drops a run that was descheduled.
    small, big = best_of_3(4000), best_of_3(40000)
    assert big < 25 * small, (small, big, big / small)


def _mixed_visits(n_visits, seed, homes=(20, 20, 19), sigma=15):
    """A T20 thrower who switches to T19 within the visit (the 20 bed blocked): every visit is
    two darts at T20, then one at T19."""
    rnd = random.Random(seed)
    out = []
    for _ in range(n_visits):
        for h in homes:
            cx, cy = A.treble_centre(h)
            out.append(_dart(cx + rnd.gauss(0, sigma), cy + rnd.gauss(0, sigma)))
    return out


def test_two_homes_mixed_within_visits_are_both_read():
    darts = _mixed_visits(20, seed=6)
    aim = A.read_aim(darts)
    assert aim["status"] == "clear"
    assert [h["label"] for h in aim["homes"]] == ["T20", "T19"]          # biggest first
    assert aim["label"] == "T20"


def test_each_dart_is_attributed_to_its_own_home():
    darts = _mixed_visits(20, seed=7)
    aim = A.read_aim(darts)
    att = A.attribute(darts, aim)
    assert len(att["by_home"][20]) == 40 and len(att["by_home"][19]) == 20
    assert att["wild"] == [] and att["unplaced"] == []


def test_offset_and_grouping_are_against_each_darts_own_treble():
    """Two tight groups, one at T20 and one at T19: the spread around the AIM is small; the
    spread around one fixed centre would be ~100 mm."""
    darts = _mixed_visits(20, seed=8, sigma=8)
    g = A.group_stats(darts, A.read_aim(darts))
    assert g["grouping"] < 15
    assert [h["label"] for h in g["homes"]] == ["T20", "T19"]
    assert all(h["distance_mm"] < 5 for h in g["homes"])


def test_a_wild_dart_is_not_forced_onto_a_target():
    darts = _group(40, A.treble_centre(20), 12, seed=9) + [_dart(0, -150)]   # far below the bull
    aim = A.read_aim(darts)
    att = A.attribute(darts, aim)
    assert len(att["wild"]) == 1 and len(att["by_home"][20]) == 40


def test_more_than_two_homes_are_not_guessed():
    darts = (_group(30, A.treble_centre(20), 12, seed=10) + _group(30, A.treble_centre(19), 12, seed=11)
             + _group(30, A.treble_centre(11), 12, seed=12))
    aim = A.read_aim(darts)
    assert aim["status"] == "unclear" and aim["reason"] == "many"
    assert "more than two" in aim["needs"]


def test_a_little_spill_towards_another_treble_is_not_a_second_home():
    darts = _group(55, A.treble_centre(20), 15, seed=13) + _group(5, A.treble_centre(19), 15, seed=14)
    aim = A.read_aim(darts)
    assert [h["label"] for h in aim["homes"]] == ["T20"]


def test_a_drifting_player_reads_each_windows_own_answer():
    """No setting: a player who moves from T20 to T19 shows each window's own home."""
    autumn = _group(60, A.treble_centre(20), 15, seed=15)
    winter = _group(60, A.treble_centre(19), 15, seed=16)
    assert [h["label"] for h in A.read_aim(autumn)["homes"]] == ["T20"]
    assert [h["label"] for h in A.read_aim(winter)["homes"]] == ["T19"]
    both = [h["label"] for h in A.read_aim(autumn + winter)["homes"]]
    assert sorted(both) == ["T19", "T20"]


def test_a_beginner_whose_darts_are_everywhere_is_not_guessed():
    aim = A.read_aim(_scatter(120, seed=10))
    # "between" is not a guess either. Over 100 scatter windows about one in five ends there
    # (19 before the re-centre, 18 after) — a known wording weakness.
    # This test is about never naming a treble.
    assert aim["status"] == "unclear" and aim["reason"] in ("spread", "many", "between")
    assert aim["needs"].startswith("Aim not clear yet")


def test_a_group_around_the_bull_is_not_read_as_a_treble():
    aim = A.read_aim(_group(80, (-25, -20), 30, seed=11))
    assert aim["status"] == "unclear"


def test_too_few_darts_say_how_many_it_needs():
    aim = A.read_aim(_group(A.MIN_DARTS - 1, A.treble_centre(20), 10, seed=12))
    assert aim["status"] == "unclear" and aim["reason"] == "few"
    assert str(A.MIN_DARTS) in aim["needs"] and str(A.MIN_DARTS - 1) in aim["needs"]


def test_bounces_never_vote_and_are_kept_apart():
    darts = _group(29, A.treble_centre(20), 10, seed=13) + [
        {**_dart(0, 103), "x_mm": None, "y_mm": None} for _ in range(10)]
    assert A.read_aim(darts)["reason"] == "few"
    more = _group(40, A.treble_centre(20), 10, seed=17) + [{**_dart(0, 103), "x_mm": None, "y_mm": None}]
    att = A.attribute(more, A.read_aim(more))
    assert len(att["unplaced"]) == 1


def test_the_rate_of_each_home_is_its_trebles_over_its_darts():
    darts = _mixed_visits(20, seed=18)
    aim = A.read_aim(darts)
    att = A.attribute(darts, aim)
    rates = A.home_rates(darts, aim)
    for h in (20, 19):
        ds = att["by_home"][h]
        hits = sum(1 for t in ds if t["ring"] == "triple" and t["sector"] == h)
        assert rates[h] == pytest.approx(round(100.0 * hits / len(ds), 1))


def test_known_limit_a_cover_treble_under_four_sectors_away_is_not_a_second_home():
    """T19 covered with T17 (2 sectors apart, centres ~64 mm apart, inside one home's reach)
    reads as T19 alone: the T17 darts land on the T19 home and widen its grouping. Pinned so a
    change to this limit is a decision, not an accident (design note, "Known limits")."""
    darts = _group(45, A.treble_centre(19), 15, seed=20) + _group(15, A.treble_centre(17), 15, seed=21)
    aim = A.read_aim(darts)
    assert [h["label"] for h in aim["homes"]] == ["T19"]
    assert A.attribute(darts, aim)["wild"] == []


def _t14_beside_t20(seed, sigma=28.0):
    """A left-hander: half the scoring darts at T20, half at a T14 group that
    sits 16 mm low and 8 mm in (towards the bull)."""
    cx, cy = A.treble_centre(14)
    r = math.hypot(cx, cy)
    ux, uy = cx / r, cy / r
    centre = (cx - 8 * ux, cy - 8 * uy - 16)
    return (_group(120, A.treble_centre(20), 20, seed=seed)
            + _group(120, centre, sigma, seed=seed + 1000))


def test_a_t14_group_beside_a_t20_group_is_still_treble_14():
    """The second home used to be read from the darts further than ATTRIB_MM (110 mm) from the
    first home's centre. T14 is 121 mm from T20, so that circle cut off the upper half of the T14
    group, the remainder leaned into the 11 and the board said T11 (36 of 50 runs). The second
    home is now re-centred on the darts nearer it than the first home."""
    alone = [A.read_aim(_t14_beside_t20(s)[120:]).get("label") for s in range(20)]
    assert alone.count("T14") >= 18                       # the T14 group on its own reads T14
    reads = []
    for s in range(50):
        aim = A.read_aim(_t14_beside_t20(s))
        reads.append(tuple(h["label"] for h in aim.get("homes", [])) or aim["reason"])
    # 45 of 50 now (2 of 50 before); the rest read T11 — the near-tie prior's own limit.
    assert reads.count(("T20", "T14")) + reads.count(("T14", "T20")) >= 40, reads
