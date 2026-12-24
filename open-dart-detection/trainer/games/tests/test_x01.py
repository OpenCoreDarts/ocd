from trainer.games.base import Throw
from trainer.games.x01 import X01


def _t(score):
    if score == "BULL":
        return Throw("BULL", 25, "bull")
    if score == "25":
        return Throw("25", 25, "25")
    if score == "MISS":
        return Throw("MISS", 0, "miss")
    ring = {"S": "single", "D": "double", "T": "triple"}[score[0]]
    return Throw(score, int(score[1:]), ring)


def test_checkout_on_double_and_3da():
    g = X01(start=100)
    g.apply_throw(_t("T20"))          # 100 -> 40
    evs = g.apply_throw(_t("D20"))    # 40 -> 0 on a double => win
    assert g.is_over and g.metric == 2.0
    assert g.three_dart_avg == 150.0  # (100-0)/2*3
    assert any(e.type == "game_over" and e.payload["won"] for e in evs)


def test_bust_reverts_whole_visit():
    g = X01(start=60)
    g.apply_throw(_t("T20"))          # 60 -> 0 but NOT a double => bust, revert to 60
    assert g.score == 60 and not g.is_over and g.darts == 1
    g.apply_throw(_t("T20"))          # dead turn: counted, ignored
    g.apply_throw(_t("T20"))          # 3rd dart ends the visit
    assert g.score == 60 and g.darts == 3
    g.apply_throw(_t("S20"))          # new visit: 60 -> 40
    g.apply_throw(_t("D20"))          # 40 -> 0 double => win
    assert g.is_over and g.score == 0


def test_bust_below_zero():
    g = X01(start=40)
    g.apply_throw(_t("T20"))          # 40 - 60 < 0 => bust
    assert g.score == 40 and not g.is_over


def test_plan_follows_checkout_style():
    g = X01(start=62)
    assert g.plan(3) == ["T10", "D16"]          # default d20: no double-as-setup
    g.checkout_style = "aggressive"
    assert g.plan(3) == ["D11", "D20"]
    g.checkout_style = "d16"
    assert g.plan(3) == ["T10", "D16"]


def test_plan_leaves_when_this_visit_cannot_finish():
    g = X01(start=75)
    r = g.plan(1)
    assert r                                          # not empty slots
    from trainer.games.base import points
    left = 75 - sum(points(d) for d in r)
    assert left >= 2


# ---- first 9 (every score display, the best version) ----

def test_first9_is_the_average_of_the_first_nine_darts():
    g = X01(start=501)
    for s in ["T20"] * 6 + ["S20"] * 3:           # 360 + 60 in nine darts
        g.apply_throw(_t(s))
    assert g.first9 == round(420 / 9 * 3, 1)
    for s in ["MISS"] * 3:                         # later darts do not move it
        g.apply_throw(_t(s))
    assert g.first9 == round(420 / 9 * 3, 1)
    assert g.state()["first9"] == g.first9


def test_first9_counts_a_bust_in_the_third_visit_as_nothing():
    g = X01(start=301)
    for s in ["T20", "T20", "T20", "T20", "T19", "MISS"]:  # 180 + 117: 301 -> 4
        g.apply_throw(_t(s))
    for s in ["S20", "S1", "S1"]:                  # visit 3 busts: back to 4
        g.apply_throw(_t(s))
    assert g.score == 4
    assert g.first9 == round(297 / 9 * 3, 1)


def test_before_nine_darts_first9_is_not_given():
    g = X01(start=501)
    g.apply_throw(_t("T20"))
    assert g.first9 is None and g.state()["first9"] is None
