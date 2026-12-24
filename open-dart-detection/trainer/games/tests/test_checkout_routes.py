"""Checkout Routes: fixed doubles routes, three darts per route, score = double values hit."""
from trainer.games.checkout_routes import CheckoutRoutes


def D(n):
    from trainer.games.base import Throw
    return Throw(score="D%d" % n, sector=n, ring="double")


def miss():
    from trainer.games.base import Throw
    return Throw(score="MISS", sector=0, ring="miss")


def test_target_walks_the_three_routes():
    g = CheckoutRoutes.init({"rounds": 1})
    seq = []
    for _ in range(9):
        seq.append(g.current_target)
        g.apply_throw(miss())
    assert seq == [20, 10, 5, 16, 8, 4, 16, 12, 6]
    assert g.is_over                              # 1 round == 9 darts


def test_scores_double_values_on_hit():
    g = CheckoutRoutes.init({"rounds": 1})
    g.apply_throw(D(20))                          # +40
    g.apply_throw(D(10))                          # +20
    g.apply_throw(miss())                         # D5 missed
    assert g.score == 60 and g.doubles_hit == 2


def test_only_current_target_double_counts():
    g = CheckoutRoutes.init({"rounds": 1})
    g.apply_throw(D(10))                          # target is 20 -> wrong number, no score
    assert g.score == 0 and g.current_target == 10


def test_game_over_after_rounds_and_total_metric():
    g = CheckoutRoutes.init({"rounds": 2})
    for _ in range(18):
        g.apply_throw(D(g.current_target) if g.current_target else miss())
    assert g.is_over
    assert g.metric == 388.0                      # 2 * 2*(20+10+5 + 16+8+4 + 16+12+6)


def test_new_visit_snaps_to_route_boundary():
    g = CheckoutRoutes.init({"rounds": 1})
    g.apply_throw(miss())                         # mid route 0
    g.new_visit()                                 # pull -> snap to next route
    assert g.route == 1 and g.step == 0 and g.current_target == 16


# --- the slots showed D20·D20·D20 -------------------------
def test_plan_is_the_rest_of_the_route_not_the_target_repeated():
    # Without plan() the engine's generic fallback filled every empty slot with the CURRENT double,
    # so the shaded slots read "D20 · D20 · D20" while the game scored D20 then D10 then D5.
    g = CheckoutRoutes.init({"rounds": 1})
    assert g.plan(3) == ["D20", "D10", "D5"]
    g.apply_throw(D(20))
    assert g.plan(2) == ["D10", "D5"]
    g.apply_throw(miss())
    assert g.plan(1) == ["D5"]
    g.apply_throw(miss())                         # route done -> next route starts
    assert g.plan(3) == []                        # next route waits for the pull
    g.new_visit()
    assert g.plan(3) == ["D16", "D8", "D4"]


def test_plan_respects_darts_left_and_is_empty_when_over():
    g = CheckoutRoutes.init({"rounds": 1})
    assert g.plan(2) == ["D20", "D10"]
    for _ in range(9):
        g.apply_throw(miss())
    assert g.is_over and g.plan(3) == []


# --- custom routes, kept OFF the fixed-route leaderboard -------------------------
def test_default_routes_keep_the_legacy_board_key():
    g = CheckoutRoutes.init({})
    assert g.board_key == "checkout_routes" and g.custom is False
    assert g.state()["custom"] is False


def test_custom_routes_walk_and_score_and_post_to_their_own_board():
    g = CheckoutRoutes.init({"rounds": 1, "routes": [[16, 8, 4], [20, 20, 20]]})
    assert g.custom is True
    assert g.board_key == "checkout_routes_custom"     # ceiling differs -> never the bare board
    assert g.plan(3) == ["D16", "D8", "D4"]
    seq = []
    for _ in range(6):
        seq.append(g.current_target)
        g.apply_throw(D(g.current_target))
    assert seq == [16, 8, 4, 20, 20, 20]
    assert g.is_over and g.metric == 2 * (16 + 8 + 4 + 20 + 20 + 20)
    assert g.state()["custom"] is True and g.state()["routes"] == [[16, 8, 4], [20, 20, 20]]


def test_custom_routes_accept_the_typed_form_and_reject_nonsense():
    import pytest
    g = CheckoutRoutes.init({"routes": "D16,D8,D4; d20, 10, 5"})
    assert g.routes == [[16, 8, 4], [20, 10, 5]]
    # identical to the defaults typed out by hand -> still the legacy board
    g2 = CheckoutRoutes.init({"routes": "D20,D10,D5;D16,D8,D4;D16,D12,D6"})
    assert g2.custom is False and g2.board_key == "checkout_routes"
    for bad in ("D21,D1,D1", "D16,D8,D4,D2", "", "[]", [[0]], [[16, "x"]], [[]]):
        with pytest.raises(ValueError):
            CheckoutRoutes.init({"routes": bad})


# --- rounds are free, and a different count never lands on the fixed board --------
def test_rounds_other_than_three_post_to_the_separate_board():
    assert CheckoutRoutes.init({"rounds": 3}).board_key == "checkout_routes"
    for n in (1, 2, 5, 20):
        g = CheckoutRoutes.init({"rounds": n})
        assert g.board_key == "checkout_routes_custom", n   # ceiling moves with the rounds
        assert g.custom is False                            # the routes are still the fixed ones
        assert g.state()["rounds"] == n


def test_five_rounds_run_five_times_through_the_routes():
    g = CheckoutRoutes.init({"rounds": 5})
    darts = 0
    while not g.is_over:
        g.apply_throw(miss())
        darts += 1
    assert darts == 5 * 9


def test_rounds_outside_the_range_are_refused():
    import pytest
    for bad in (0, -1, 21, "abc", None):
        with pytest.raises(ValueError):
            CheckoutRoutes.init({"rounds": bad})
