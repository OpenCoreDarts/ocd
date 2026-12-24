"""Finishing 50 and Checkout: live remaining after every dart, held until the pull.
Green on a checkout, red on a bust / unfinishable remainder.
X01 is unchanged — an unfinishable mid-game remainder is normal there."""
from trainer.game_resume import replay_game
from trainer.games.base import Throw
from trainer.games.checkout import Checkout
from trainer.games.finishing50 import Finishing50
from trainer.games.x01 import X01


def _t(score, sector, ring):
    return Throw(score, sector, ring)


MISS = _t("MISS", 0, "miss")


def _jump_f50(g, n):
    g.current = g.remaining = n
    g.dart_in_visit = 0


def test_finishing50_mid_visit_finishable_stays_normal_ink():
    g = Finishing50.init({})
    g.apply_throw(_t("S18", 18, "single"))              # 50 -> 32, D16 still on
    sb = g.scoreboard()
    assert sb["value"] == 32 and "tone" not in sb
    assert "empty_note" not in sb


def test_finishing50_checkout_reads_zero_in_ok_until_the_pull():
    g = Finishing50.init({})
    g.apply_throw(_t("D25", 25, "double"))              # 50 out on the bull
    sb = g.scoreboard()
    assert sb["value"] == 0 and sb["tone"] == "ok" and sb["info"] == "next 60"
    g.new_visit()
    sb = g.scoreboard()
    assert sb["value"] == 60 and "tone" not in sb


def test_finishing50_overshoot_shows_the_negative_remainder():
    g = Finishing50.init({})
    g.apply_throw(_t("T20", 20, "triple"))              # 50 - 60 = -10
    sb = g.scoreboard()
    assert sb["value"] == -10 and sb["tone"] == "danger"
    g.new_visit()
    assert g.scoreboard()["value"] == 49 and "tone" not in g.scoreboard()


def test_finishing50_bust_to_one_is_red():
    g = Finishing50.init({})
    g.apply_throw(_t("S20", 20, "single"))
    g.apply_throw(_t("S20", 20, "single"))              # 10 left
    g.apply_throw(_t("S9", 9, "single"))                # 1 left: double-out bust
    sb = g.scoreboard()
    assert sb["value"] == 1 and sb["tone"] == "danger"


def test_finishing50_non_double_zero_is_red_not_green():
    g = Finishing50.init({})
    _jump_f50(g, 40)
    g.apply_throw(_t("S20", 20, "single"))
    g.apply_throw(_t("S20", 20, "single"))              # 0 on a single: bust
    sb = g.scoreboard()
    assert sb["value"] == 0 and sb["tone"] == "danger"


def test_finishing50_unfinishable_with_a_dart_left_is_red():
    g = Finishing50.init({})
    _jump_f50(g, 61)
    g.apply_throw(_t("S7", 7, "single"))
    g.apply_throw(_t("S11", 11, "single"))              # 43 with one dart: no out
    sb = g.scoreboard()
    assert sb["value"] == 43 and sb["tone"] == "danger"
    assert sb["empty_note"] == "no out"


def test_finishing50_thirteen_left_with_one_dart_is_red():
    g = Finishing50.init({})
    g.apply_throw(_t("S20", 20, "single"))
    g.apply_throw(_t("S17", 17, "single"))              # 13 left, one dart: no double-out
    sb = g.scoreboard()
    assert sb["value"] == 13 and sb["tone"] == "danger"
    assert sb["empty_note"] == "no out"


def test_checkout_same_live_remainder_rules():
    g = Checkout(start=50, rounds=5)
    g.apply_throw(_t("S18", 18, "single"))
    assert g.scoreboard()["value"] == 32 and "tone" not in g.scoreboard()
    g.apply_throw(_t("D16", 16, "double"))
    sb = g.scoreboard()
    assert sb["value"] == 0 and sb["tone"] == "ok"
    g.new_visit()
    assert g.scoreboard()["value"] == 51 and "tone" not in g.scoreboard()

    g = Checkout(start=50, rounds=5)
    g.apply_throw(_t("T20", 20, "triple"))
    sb = g.scoreboard()
    assert sb["value"] == -10 and sb["tone"] == "danger"

    g = Checkout(start=40, rounds=5)
    g.apply_throw(_t("S20", 20, "single"))
    g.apply_throw(_t("S20", 20, "single"))
    sb = g.scoreboard()
    assert sb["value"] == 0 and sb["tone"] == "danger"

    g = Checkout(start=50, rounds=5)
    g.apply_throw(MISS)
    g.apply_throw(MISS)
    g.apply_throw(MISS)
    sb = g.scoreboard()
    assert sb["value"] == 50 and sb["tone"] == "danger"
    g.new_visit()
    assert g.scoreboard()["value"] == 50 and "tone" not in g.scoreboard()


def test_undo_rebuild_restores_the_mid_visit_remainder():
    throws = [
        {"score": "S20", "sector": 20, "ring": "single", "round_idx": 1, "voided": 0},
        {"score": "T20", "sector": 20, "ring": "triple", "round_idx": 1, "voided": 0},
    ]
    busted = replay_game("finishing50", {}, throws)
    assert busted.scoreboard()["value"] == -30          # 50-20-60, visit held until pull
    assert busted.scoreboard()["tone"] == "danger"
    mid = replay_game("finishing50", {}, throws[:1])    # undo the bust dart
    sb = mid.scoreboard()
    assert sb["value"] == 30 and "tone" not in sb
    assert mid.dart_in_visit == 1


def test_x01_scoreboard_never_sets_a_remainder_tone():
    g = X01(start=50)
    g.apply_throw(_t("S20", 20, "single"))
    g.apply_throw(_t("S17", 17, "single"))              # 13 left, one dart: unfinishable this visit
    sb = g.scoreboard()
    assert sb["value"] == 13 and "tone" not in sb
    g.apply_throw(MISS)
    assert "tone" not in g.scoreboard()
