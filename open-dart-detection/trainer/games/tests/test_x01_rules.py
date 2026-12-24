from trainer.games.base import Throw
from trainer.games.x01 import X01


def _t(score, sector, ring):
    return Throw(score, sector, ring, 0.0, 0.0)


def test_straight_out_finishes_on_any_exact_zero():
    g = X01(start=40, double_out=False)
    g.apply_throw(_t("S20", 20, "single"))
    evs = g.apply_throw(_t("S20", 20, "single"))
    assert g.is_over and any(e.type == "game_over" and e.payload["won"] for e in evs)


def test_straight_out_leaving_one_is_legal():
    g = X01(start=21, double_out=False)
    evs = g.apply_throw(_t("S20", 20, "single"))          # 21 -> 1: NOT a bust
    assert not any(e.type == "bust" for e in evs)
    assert g.score == 1
    evs = g.apply_throw(_t("S1", 1, "single"))            # finish on S1
    assert g.is_over


def test_straight_out_busts_only_below_zero():
    g = X01(start=10, double_out=False)
    evs = g.apply_throw(_t("S20", 20, "single"))          # 10 - 20 < 0
    assert any(e.type == "bust" for e in evs)
    assert g.score == 10


def test_double_out_regressions_unchanged():
    g = X01(start=32, double_out=True)
    evs = g.apply_throw(_t("S16", 16, "single"))          # 32 -> 16
    assert g.score == 16
    evs = g.apply_throw(_t("S15", 15, "single"))          # -> 1: bust for DO
    assert any(e.type == "bust" for e in evs)


def test_game_over_carries_finish_and_out():
    g = X01(start=100, double_out=True)
    g.apply_throw(_t("S20", 20, "single"))                # visit 1: 100 -> 80
    g.apply_throw(_t("S20", 20, "single"))                # -> 60
    g.apply_throw(_t("S20", 20, "single"))                # -> 40, visit ends (visit_start = 40)
    evs = g.apply_throw(_t("D20", 20, "double"))          # checkout
    over = next(e for e in evs if e.type == "game_over")
    assert over.payload["finish"] == 40                   # points erased in the finishing visit
    assert over.payload["out"] == "double"
    assert g.finish == 40


def test_out_field_derivation():
    assert X01(double_out=True).out == "double"
    assert X01(double_out=False).out == "straight"
