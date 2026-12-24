"""new_visit() resets visit-scoped state on a takeout/pull — even an EARLY pull (before 3 darts,
e.g. after a bust the user just pulls). Regression for the reported bug:
'501: bust gave no feedback, and the next throw after pulling didn't score'.
The server calls game.new_visit() on every takeout/visit-new; it must be idempotent so a normal
pull-after-3 (where the game already closed the visit internally) doesn't double-fire.
"""
from trainer.games.base import Throw
from trainer.games.x01 import X01
from trainer.games.checkout import Checkout
from trainer.games.high_score_3 import HighScore3
from trainer.games.multiplayer import MultiPlayer
from trainer.games.registry import make_game


def _mp(config):
    g = make_game("match501", config)
    assert isinstance(g, MultiPlayer)
    return g


def _t(score, sector, ring):
    return Throw(score, sector, ring)


def test_x01_bust_then_early_pull_scores_next_throw():
    g = X01(start=40, double_out=True)
    g.apply_throw(_t("S20", 20, "single"))            # 40 -> 20
    assert g.score == 20
    evs = g.apply_throw(_t("T20", 20, "treble"))      # 20 - 60 < 0 -> BUST, revert to 40
    assert any(e.type == "bust" for e in evs)
    assert g.score == 40
    g.new_visit()                                     # user pulls BEFORE dart 3 (server hook)
    # the bug: without new_visit the next throw hit 'turn already dead' and was ignored
    evs = g.apply_throw(_t("S20", 20, "single"))
    assert not any(e.type == "bust" for e in evs)
    assert g.score == 20                              # 40 - 20, scored normally


def test_x01_new_visit_idempotent_after_full_visit():
    g = X01(start=100)
    for _ in range(3):
        g.apply_throw(_t("S20", 20, "single"))        # 3 darts -> the game closes the visit itself
    after = g.score
    g.new_visit()                                     # pull after a normal visit -> must be a no-op
    assert g.score == after
    g.apply_throw(_t("S20", 20, "single"))            # next visit's dart still scores
    assert g.score == after - 20


def test_match501_early_pull_switches_player():
    g = _mp({"players": ["A", "B"], "legs_to_win": 2})
    assert g.current_player == "A"
    g.apply_throw(_t("S20", 20, "single"))            # A throws 1 dart, then pulls
    g.new_visit()
    assert g.current_player == "B"                    # turn passed to B


def test_match501_new_visit_idempotent_after_full_visit():
    g = _mp({"players": ["A", "B"], "legs_to_win": 2})
    for _ in range(3):
        g.apply_throw(_t("S20", 20, "single"))        # A's 3 darts -> auto-switch to B
    assert g.current_player == "B"
    g.new_visit()                                     # the pull after must NOT double-switch
    assert g.current_player == "B"


def test_checkout_early_pull_advances_round():
    g = Checkout(start=41, rounds=5)
    r0 = g.round_idx
    g.apply_throw(_t("S20", 20, "single"))            # 41 -> 21, mid-attempt
    g.new_visit()
    assert g.round_idx == r0 + 1
    assert g.remaining == g.current


def test_hs3_early_pull_finalizes_visit():
    g = HighScore3(visits=5)
    g.apply_throw(_t("T20", 20, "treble"))            # visit_score 60, mid-visit
    g.new_visit()
    assert g.best == 60
    assert g.visit_idx == 1
    assert g.visit_score == 0
