from trainer.games.base import Throw
from trainer.games.bobs_27 import FINISHED, REACH_SCALE, Bobs27, split_board_metric

MISS = Throw("MISS", 0, "miss")


def test_starts_at_27_target_double_1():
    g = Bobs27.init({})
    assert g.state()["score"] == 27 and g.current_target == 1


def test_hit_adds_double_value_miss_round_subtracts():
    g = Bobs27.init({})
    # target 1 (value 2): one hit + two misses -> +2 -> 29, advance to target 2
    g.apply_throw(Throw("D1", 1, "double"))
    g.apply_throw(MISS)
    evs = g.apply_throw(MISS)
    assert g.state()["score"] == 29 and g.current_target == 2
    assert any(e.type == "round_complete" and e.payload["delta"] == 2 for e in evs)
    # target 2 (value 4): all three miss -> -4 -> 25
    g.apply_throw(MISS)
    g.apply_throw(MISS)
    g.apply_throw(MISS)
    assert g.state()["score"] == 25 and g.current_target == 3


def test_bust_below_zero_ends_game():
    g = Bobs27.init({})
    # miss every dart: targets 1..5 subtract 2,4,6,8,10 = 30 -> 27-30 = -3 bust at target 5
    evs = []
    for _ in range(5 * 3):
        evs = g.apply_throw(MISS)
    assert g.is_over and g.state()["busted"] and g.state()["score"] == -3
    assert any(e.type == "bust" for e in evs)


def test_bull_target_double_bull():
    g = Bobs27.init({})
    # fast-forward to the Bull target by hitting each double once (so no bust)
    for n in range(1, 21):
        g.apply_throw(Throw(f"D{n}", n, "double"))
        g.apply_throw(MISS)
        g.apply_throw(MISS)
    assert g.current_target == "Bull"
    before = g.state()["score"]
    g.apply_throw(Throw("BULL", 25, "bull"))
    g.apply_throw(MISS)
    evs = g.apply_throw(MISS)
    assert g.state()["score"] == before + 50 and g.is_over
    assert any(e.type == "game_over" and not e.payload["busted"] for e in evs)


# --- leaderboard: rank by how far you got, then points  ---------------

def _play(g, darts):
    for d in darts:
        g.apply_throw(d)


def test_bust_reaches_the_target_it_happened_on():
    g = Bobs27.init({})
    _play(g, [MISS] * 15)                                # bust at D5 (see test_bust_below_zero_ends_game)
    assert g.reached == 5 and g.board_metric == 5 * REACH_SCALE - 3


def test_a_full_run_is_finished_and_outranks_any_bust():
    g = Bobs27.init({})
    for n in range(1, 21):
        _play(g, [Throw(f"D{n}", n, "double"), MISS, MISS])
    _play(g, [MISS, MISS, MISS])                         # miss the bull: still survives, game over
    assert g.is_over and not g.state()["busted"]
    assert g.reached == FINISHED
    assert split_board_metric(g.board_metric) == (FINISHED, g.score)
    bull_bust_best = 21 * REACH_SCALE + 0                 # the best possible bust can never pass it
    assert g.board_metric > bull_bust_best


def test_points_only_break_ties_inside_one_target():
    far_low = 15 * REACH_SCALE - 50                       # busted at D15, deep in the red
    near_high = 14 * REACH_SCALE + 1437                   # busted at D14 — even with the max possible points
    assert far_low > near_high
    assert split_board_metric(far_low) == (15, -50)


def test_board_has_its_own_key_and_the_game_metric_stays_points():
    g = Bobs27.init({})
    assert g.board_key == "bobs_27_reach"                 # never mixes with the points-only rows
    _play(g, [MISS] * 15)
    assert g.metric == -3.0                               # stats/recap keep reading plain points


def test_a_bust_names_the_target_it_happened_on():
    g = Bobs27.init({})
    _play(g, [MISS] * 15)
    assert g.scoreboard()["label"].endswith("BUST at D5")
