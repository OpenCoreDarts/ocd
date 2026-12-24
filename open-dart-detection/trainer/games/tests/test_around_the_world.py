"""Around the World — scoring walk: 3 darts per number, always advance, S=1 D=2 T=3."""
from trainer.games.around_the_clock import AroundTheWorld
from trainer.games.base import Throw


def S(n): return Throw("S%d" % n, n, "single")
def D(n): return Throw("D%d" % n, n, "double")
def T(n): return Throw("T%d" % n, n, "triple")
MISS = Throw("MISS", 0, "miss")
BULL = Throw("BULL", 25, "bull")
OUTER = Throw("25", 25, "25")


def test_name_and_metric_higher_better():
    g = AroundTheWorld.init({"bull_finish": False})
    assert g.name == "around_the_world"
    assert g.metric_kind == "higher_better"
    assert g.target_ring == "segment"
    assert g.current_target == 1


def test_scores_single_double_triple():
    g = AroundTheWorld.init({"bull_finish": False})
    g.apply_throw(S(1))                       # +1
    g.apply_throw(D(1))                       # +2
    g.apply_throw(T(1))                       # +3 → advance to 2
    assert g.score == 6
    assert g.current_target == 2


def test_always_advances_after_three_darts_even_on_miss():
    g = AroundTheWorld.init({"bull_finish": False})
    g.apply_throw(MISS)
    g.apply_throw(MISS)
    g.apply_throw(MISS)
    assert g.score == 0 and g.current_target == 2


def test_off_number_scores_nothing_but_burns_dart():
    g = AroundTheWorld.init({"bull_finish": False})
    g.apply_throw(T(20))                      # wrong number
    g.apply_throw(S(1))                       # +1
    g.apply_throw(MISS)
    assert g.score == 1 and g.current_target == 2


def test_plan_repeats_current_number():
    g = AroundTheWorld.init({"bull_finish": False})
    assert g.plan(3) == ["1", "1", "1"]
    g.apply_throw(S(1))
    g.apply_throw(S(1))
    g.apply_throw(S(1))
    assert g.plan(3) == ["1", "1", "1"]          # slots hold until the pull
    g.new_visit()
    assert g.plan(3) == ["2", "2", "2"]


def test_early_pull_advances():
    g = AroundTheWorld.init({"bull_finish": False})
    g.apply_throw(D(1))                       # +2, one dart
    g.new_visit()                             # pull → next number
    assert g.current_target == 2 and g.score == 2 and g.dart_in_target == 0


def test_full_board_without_bull():
    g = AroundTheWorld.init({"bull_finish": False})
    for n in range(1, 21):
        g.apply_throw(S(n))
        g.apply_throw(MISS)
        g.apply_throw(MISS)
    assert g.is_over and g.score == 20 and g.metric == 20.0


def test_bull_outer_and_inner():
    g = AroundTheWorld.init({"bull_finish": True})
    for n in range(1, 21):
        for _ in range(3):
            g.apply_throw(MISS)
    assert g.current_target == "Bull"
    g.apply_throw(OUTER)                      # +1
    g.apply_throw(BULL)                       # +2
    g.apply_throw(MISS)
    assert g.is_over and g.score == 3
