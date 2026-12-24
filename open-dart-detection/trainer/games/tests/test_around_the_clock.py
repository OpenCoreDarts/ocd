from trainer.games.base import Throw
from trainer.games.around_the_clock import AroundTheClock


def test_advances_only_on_correct_sector():
    g = AroundTheClock.init({"bull_finish": False})
    assert g.current_target == 1
    g.apply_throw(Throw("S2", 2, "single"))      # wrong sector -> no advance
    assert g.current_target == 1 and g.state()["darts_thrown"] == 1
    evs = g.apply_throw(Throw("T1", 1, "triple"))  # any ring of sector 1 counts
    assert g.current_target == 2
    assert any(e.type == "target_change" for e in evs)


def test_clear_board_metric_is_darts_used():
    g = AroundTheClock.init({"bull_finish": True})   # 1..20 + Bull = 21 targets
    for n in range(1, 21):
        g.apply_throw(Throw(f"S{n}", n, "single"))
    assert g.current_target == "Bull"
    evs = g.apply_throw(Throw("BULL", 25, "bull"))
    assert g.is_over and g.metric == 21
    assert any(e.type == "game_over" for e in evs)
    assert g.metric_kind == "lower_better"


def test_doubles_variant_requires_double():
    g = AroundTheClock.init({"bull_finish": False, "variant": "doubles"})
    assert g.target_ring == "double"
    g.apply_throw(Throw("S1", 1, "single"))   # not a double -> no advance
    assert g.current_target == 1
    g.apply_throw(Throw("D1", 1, "double"))
    assert g.current_target == 2


def test_any_variant_target_ring_is_segment():
    g = AroundTheClock.init({"variant": "any"})
    assert g.target_ring == "segment"
    assert g.state()["variant"] == "any"


def test_plan_shows_the_progression_not_the_current_target_repeated():
    """the suggestion slots read 'S1, S1, S1'. Wrong twice — any ring counts (no S
    prefix), and each dart optimistically chases the NEXT number: 1, 2, 3."""
    g = AroundTheClock.init({"bull_finish": False})
    assert g.plan(3) == ["1", "2", "3"]
    g.apply_throw(Throw("S1", 1, "single"))          # hit 1 -> now chasing 2
    assert g.plan(2) == ["2", "3"]


def test_plan_truncates_at_the_end_and_labels_bull():
    g = AroundTheClock.init({"bull_finish": True})
    for n in range(1, 20):
        g.apply_throw(Throw(f"S{n}", n, "single"))   # cleared 1..19 -> 20 then Bull remain
    assert g.plan(3) == ["20", "BULL"]


def test_plan_prefixes_follow_the_variant():
    g = AroundTheClock.init({"bull_finish": False, "variant": "triples"})
    assert g.plan(2) == ["T1", "T2"]
    assert g.target_ring == "triple"
