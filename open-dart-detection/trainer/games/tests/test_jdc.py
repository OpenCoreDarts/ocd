from trainer.games.base import Throw
from trainer.games.jdc import JDC


def _t(score, sector, ring):
    return Throw(score, sector, ring)


def _miss():
    return Throw("MISS", 0, "miss")


def test_jdc_phases_scoring_and_targets():
    g = JDC()
    assert g.current_target == 10 and g.target_ring == "segment"
    g.apply_throw(_t("T10", 10, "triple"))     # 30
    g.apply_throw(_t("D10", 10, "double"))     # 20
    g.apply_throw(_t("S10", 10, "single"))     # 10 -> true Shanghai +100
    assert g.score == 160 and g.current_target == 11
    for _ in range(15):                         # miss 11..15 (5 numbers x 3) -> part 2
        g.apply_throw(_miss())
    assert g.target_ring == "double" and g.current_target == 1
    g.apply_throw(_t("D1", 1, "double"))        # +50
    assert g.score == 210
    for _ in range(19):                         # D2..D20 missed
        g.apply_throw(_miss())
    assert g.current_target == "Bull"
    g.apply_throw(_t("BULL", 25, "bull"))       # +100
    assert g.score == 310
    assert g.current_target == 15 and g.target_ring == "segment"   # part 3


def test_jdc_tier_and_finish():
    g = JDC()
    g.score = 600
    assert g.tier == "Blue"
    g.score = 720
    assert g.tier == "Red"
    g2 = JDC()
    while not g2.is_over:                        # all misses -> finishes, score 0, White
        g2.apply_throw(_miss())
    assert g2.is_over and g2.metric == 0 and g2.tier == "White"


def test_score_update_carries_hit_verdict():
    """Batch review renders ✓/✗ from the per-dart hit — a scoring dart in the current segment hits."""
    from trainer.games.base import Throw
    from trainer.games.jdc import JDC
    g = JDC.init({})
    miss = g.apply_throw(Throw("S20", 20, "single"))[0].payload   # non-scoring for the first segment
    assert miss["hit"] is False and "hit" in miss


# ── the plan shown in the empty dart slots  ──────────────────────────────
# The doubles part throws ONE dart at each double, hit or miss, so the three slots of a visit are
# three DIFFERENT doubles (D1 D2 D3). The board's default plan repeats the current target, which
# is right for the two Shanghai parts only: it showed D8 D8 for a visit that was D8 D9.

def _jdc_at_doubles():
    g = JDC()
    for _ in range(18):                                 # part 1: six numbers, three darts each
        g.apply_throw(_miss())
        if g.darts % 3 == 0:
            g.new_visit()
    assert g.phase_idx == 1 and g.current_target == 1
    return g


def test_the_shanghai_parts_plan_one_number_for_the_whole_visit():
    g = JDC()
    assert g.plan(3) == ["10", "10", "10"]
    g.apply_throw(_miss())
    assert g.plan(2) == ["10", "10"]


def test_the_doubles_part_plans_a_new_double_for_every_dart():
    g = _jdc_at_doubles()
    assert g.plan(3) == ["D1", "D2", "D3"]
    g.apply_throw(_miss())             # a miss moves on just the same
    assert g.plan(2) == ["D2", "D3"]
    g.apply_throw(_t("T2", 2, "triple"))             # and so does a hit on the wrong ring
    assert g.plan(1) == ["D3"]


def test_the_last_doubles_visit_ends_on_the_bull_and_the_plan_never_changes_the_game():
    g = _jdc_at_doubles()
    for _ in range(18):                                 # D1..D18
        g.apply_throw(_miss())
    before = (g.phase_idx, g.target_idx, g.dart_in_target, g.score, g.darts)
    assert g.plan(3) == ["D19", "D20", "BULL"]
    assert (g.phase_idx, g.target_idx, g.dart_in_target, g.score, g.darts) == before
    for _ in range(3):
        g.apply_throw(_miss())
    assert g.plan(3) == ["15", "15", "15"]              # part 3 is Shanghai again


def test_the_plan_stops_where_the_game_ends():
    g = JDC()
    for _ in range(18 + 21 + 17):
        g.apply_throw(_miss())
    assert g.plan(3) == ["20"]                          # one dart left in the whole game
    g.apply_throw(_miss())
    assert g.is_over and g.plan(3) == []
