"""Round labels and round suggestions wait for the pull.

Scoring still advances on the 3rd dart. The number the UI paints (`state()["round"]`,
scoreboard "round X/Y" / "Rd X/Y") and the held highlight / slots stay on the visit
that just finished until `new_visit()`. Game over clamps to the final round.
"""
from trainer.game_resume import replay_game
from trainer.games.around_the_clock import AroundTheClock, AroundTheWorld
from trainer.games.base import Throw, display_held
from trainer.games.beat_score import BeatTheScore
from trainer.games.bermuda import Bermuda
from trainer.games.bobs_27 import Bobs27
from trainer.games.board_coords import bed_center_mm
from trainer.games.bulloff import BullOff
from trainer.games.checkout import Checkout
from trainer.games.checkout_routes import CheckoutRoutes
from trainer.games.count_up import CountUp
from trainer.games.cricket import Cricket
from trainer.games.finishing50 import Finishing50
from trainer.games.golf import Golf
from trainer.games.gotcha import Gotcha
from trainer.games.group_builder import GroupBuilder
from trainer.games.high_score_3 import HighScore3
from trainer.games.jdc import JDC
from trainer.games.killer import Killer
from trainer.games.match501 import Match501Mode
from trainer.games.multiplayer import MultiPlayer
from trainer.games.pin_sniper import PinSniper
from trainer.games.scram import Scram
from trainer.games.shanghai import Shanghai
from trainer.games.tictactoe import TicTacToe
from trainer.games.treble_test import TrebleTest, TrebleUntil
from trainer.games.x01 import X01


def _t(score, sector, ring, x=0.0, y=0.0):
    return Throw(score, sector, ring, x, y)


MISS = _t("MISS", 0, "miss")


def _three_misses(g):
    for _ in range(3):
        g.apply_throw(MISS)


def test_finishing50_ledger_100_round_holds_until_the_pull():
    """Finishing 50 0.12.6: R24/25 after the 3rd dart, R25/25 only after the pull.

    Visit: 71 attempted, S6 T11 D7 = 53, 18 left, ladder → 70. The player was on round 24.
    """
    g = Finishing50.init({})
    g.round_idx = 23
    g._visit_round = 24
    g.current = g.remaining = 71
    g.dart_in_visit = 0
    g.apply_throw(_t("S6", 6, "single"))
    g.apply_throw(_t("T11", 11, "triple"))
    g.apply_throw(_t("D7", 7, "double"))          # 18 left, not a double-out finish of 71
    assert g.current == 70 and g.round_idx == 24
    assert g.round == 24 and g.state()["round"] == 24
    assert "round 24/25" in g.scoreboard()["label"]
    assert g.scoreboard()["info"] == "next 70"    # ladder line already waited
    assert g.plan(3) == []
    g.new_visit()
    assert g.round == 25 and g.state()["round"] == 25
    assert "round 25/25" in g.scoreboard()["label"]
    assert g.current == 70


def test_finishing50_game_over_stays_on_the_final_round():
    g = Finishing50.init({})
    for _ in range(25):
        _three_misses(g)
        if not g.is_over:
            g.new_visit()
    assert g.is_over and g.round == 25 and g.state()["round"] == 25


def test_checkout_round_and_route_hold_until_the_pull():
    g = Checkout(start=40, rounds=5)
    g.apply_throw(_t("D20", 20, "double"))
    assert g.current == 41 and g.live_round == 2
    assert g.round == 1 and "round 1/5" in g.scoreboard()["label"]
    assert g.display_target == 40
    assert g.plan(3) == []
    g.new_visit()
    assert g.round == 2 and g.display_target == 41
    assert g.plan(3)                              # next number's route after the pull


def test_shanghai_round_holds_until_the_pull():
    g = Shanghai.init({"rounds": 7})
    _three_misses(g)
    assert g.current_target == 2 and g.live_round == 2
    assert g.round == 1 and g.state()["round"] == 1
    assert g.display_target == 1
    assert g.plan(3) == ["1", "1", "1"]
    g.new_visit()
    assert g.round == 2 and g.display_target == 2
    assert g.plan(3) == ["2", "2", "2"]


def test_bermuda_round_label_holds_with_the_highlight():
    g = Bermuda()
    _three_misses(g)
    assert g.live_round == 2 and g.round == 1
    assert "round 1/13" in g.scoreboard()["label"]
    g.new_visit()
    assert g.round == 2 and "round 2/13" in g.scoreboard()["label"]


def test_around_the_world_round_holds_until_the_pull():
    g = AroundTheWorld(bull_finish=False)
    _three_misses(g)
    assert g.current_target == 2 and g.round == 1 and g.state()["round"] == 1
    g.new_visit()
    assert g.round == 2


def test_count_up_round_holds_until_the_pull():
    g = CountUp.init({"rounds": 3})
    _three_misses(g)
    assert g.round == 1 and g.live_round == 2
    g.new_visit()
    assert g.round == 2


def test_count_up_game_over_clamps_to_the_final_round():
    g = CountUp.init({"rounds": 1})
    _three_misses(g)
    assert g.is_over and g.round == 1


def test_hs3_and_group_builder_round_hold():
    h = HighScore3.init({"visits": 3})
    _three_misses(h)
    assert h.round == 1 and h.live_round == 2
    h.new_visit()
    assert h.round == 2
    gb = GroupBuilder(rounds=2, target=20)
    for _ in range(3):
        gb.apply_throw(_t("S20", 20, "single", 0.0, 80.0))
    assert gb.round == 1 and gb.live_round == 2
    gb.new_visit()
    assert gb.round == 2


def test_bobs_27_and_jdc_expose_a_held_round():
    b = Bobs27()
    _three_misses(b)
    assert b.round == 1 and b.live_round == 2 and b.display_target == 1
    b.new_visit()
    assert b.round == 2 and b.display_target == 2
    j = JDC()
    _three_misses(j)
    assert j.round == 1 and j.live_round == 2
    assert j.plan(3) == ["10", "10", "10"]
    j.new_visit()
    assert j.round == 2 and j.plan(3) == ["11", "11", "11"]


def test_golf_hole_holds_until_the_pull():
    g = Golf(holes=2)
    for _ in range(3):
        g.apply_throw(_t("S1", 1, "single"))
    assert g.hole == 2 and g.round == 1
    assert g.display_target == 1
    assert "hole 1/2" in g.scoreboard()["label"]
    g.new_visit()
    assert g.round == 2 and g.display_target == 2


def test_checkout_routes_round_holds_after_the_last_route_of_the_round():
    g = CheckoutRoutes.init({"rounds": 2})
    for _ in range(9):
        g.apply_throw(MISS)
        if g.darts_thrown % 3 == 0 and g.darts_thrown < 9:
            g.new_visit()
    assert g.live_round == 2 and g.round == 1
    g.new_visit()
    assert g.round == 2


def test_x01_round_holds_until_the_pull():
    g = X01()
    _three_misses(g)
    assert g.round == 1 and g.live_round == 2 and g.state()["round"] == 1
    g.new_visit()
    assert g.round == 2


def test_around_the_clock_visit_round_holds_until_the_pull():
    g = AroundTheClock(bull_finish=False)
    _three_misses(g)
    assert g.round == 1 and g.live_round == 2
    g.new_visit()
    assert g.round == 2


def test_casual_multiplayer_catch_up_does_not_rotate():
    m = MultiPlayer.init_from("shanghai", ["Ann", "Bob"], {"rounds": 3})
    _three_misses(m)
    assert m.cur == 0 and m.games[0].round == 1
    assert display_held(m)
    m.catch_up_display()
    assert m.cur == 0                             # catch-up is display-only
    assert m.games[0].round == 2
    m.new_visit()
    assert m.cur == 1


def test_resume_releases_a_held_round_without_advancing_play():
    throws = [{"score": "MISS", "sector": 0, "ring": "miss", "x_mm": 0.0, "y_mm": 0.0,
               "round_idx": 1, "voided": 0} for _ in range(3)]
    g = replay_game("finishing50", {}, throws)
    assert g.current == 49                        # one missed visit: 50 → 49
    assert g.round == 2                           # trailing catch-up after a completed visit
    mid = replay_game("finishing50", {}, throws[:2])
    assert mid.round == 1 and mid.dart_in_visit == 2


def test_undo_rebuild_keeps_the_round_on_the_visit_still_in_progress():
    """Undo is a replay of the remaining throws. Two darts of visit 1: still round 1."""
    throws = [{"score": "S20", "sector": 20, "ring": "single",
               "round_idx": 1, "voided": 0} for _ in range(2)]
    g = replay_game("count_up", {"rounds": 4}, throws)
    assert g.round == 1 and g.darts_thrown == 2


def test_finishing50_undo_of_the_third_dart_stays_on_the_same_round():
    throws = [{"score": "MISS", "sector": 0, "ring": "miss", "x_mm": 0.0, "y_mm": 0.0,
               "round_idx": 1, "voided": 0} for _ in range(2)]
    g = replay_game("finishing50", {}, throws)
    assert g.round == 1 and g.dart_in_visit == 2 and g.current == 50


def test_shanghai_game_over_stays_on_the_final_round():
    g = Shanghai.init({"rounds": 1})
    _three_misses(g)
    assert g.is_over and g.round == 1 and g.state()["round"] == 1


def test_treble20_and_until_visit_round_hold():
    t = TrebleTest.init({"darts": 6})
    _three_misses(t)
    assert t.round == 1 and t.live_round == 2 and t.state()["round"] == 1
    t.new_visit()
    assert t.round == 2
    u = TrebleUntil.init({"hits": 3})
    _three_misses(u)
    assert u.round == 1 and u.live_round == 2
    u.new_visit()
    assert u.round == 2


def test_around_the_clock_game_over_does_not_invent_a_next_visit():
    g = AroundTheClock(bull_finish=False)
    for n in range(1, 21):
        g.apply_throw(_t("S%d" % n, n, "single"))
        if g.darts_thrown % 3 == 0 and not g.is_over:
            g.new_visit()
    assert g.is_over
    assert g.round == g.live_round
    g.new_visit()
    assert g.round == g.live_round


def test_jdc_game_over_clamps_to_the_last_visit():
    j = JDC()
    while not j.is_over:
        j.apply_throw(MISS)
        if j.darts % 3 == 0 and not j.is_over:
            j.new_visit()
    last = (j.darts + 2) // 3
    assert j.round == last
    j.new_visit()
    assert j.round == last


def test_party_round_holds_until_the_pull():
    for game in (
        Gotcha.init({"players": ["Ann", "Bob"], "target": 301}),
        TicTacToe.init({"players": ["Ann", "Bob"]}),
        BeatTheScore.init({"players": ["Ann", "Bob"]}),
        Scram.init({"players": ["Ann", "Bob"]}),
        Killer.init({"players": ["Ann", "Bob", "Cam"], "numbers": [1, 2, 3]}),
    ):
        _three_misses(game)
        assert game.display_current == 0
        assert game.round == 1 and game.state()["round"] == 1
        assert game.live_round == 2
        game.new_visit()
        assert game.display_current == 1
        assert game.round == 1


def test_gotcha_game_over_on_the_third_dart_stays_on_that_visit():
    g = Gotcha.init({"players": ["Ann", "Bob"], "target": 3})
    g.apply_throw(_t("S1", 1, "single"))
    g.apply_throw(_t("S1", 1, "single"))
    g.apply_throw(_t("S1", 1, "single"))
    assert g.is_over and g.round == 1 and g.state()["round"] == 1


def test_cricket_started_round_already_waits_through_the_third_dart():
    g = Cricket.init({"players": ["Ann", "Bob"]})
    _three_misses(g)
    assert g.state()["round"] == 1
    g.new_visit()
    g.apply_throw(MISS)
    assert g.state()["round"] == 1


def test_match501_seat_rounds_still_advance_when_the_turn_passes():
    """The player to throw gets their next round immediately."""
    g = Match501Mode.init({"players": ["A", "B"], "legs_to_win": 1})
    _three_misses(g)
    assert g.games[0].round == 1                  # solo x01 label still holds until the pull
    assert g.state()["seat_rounds"] == [1, 1]
    g.new_visit()
    assert g.state()["seat_rounds"] == [1, 1]


def test_bull_off_round_holds_until_the_pull():
    b = BullOff.init({"players": ["ann", "bob"], "mode": "bulloff_official"})
    b.apply_throw(MISS)
    b.apply_throw(MISS)
    assert b.live_round == 2 and b.round == 1 and b.state()["round"] == 1
    b.new_visit()
    assert b.round == 2


def test_pin_sniper_round_and_pin_hold_until_the_pull():
    g = PinSniper.init({"players": ["Ann", "Bob"], "rounds": 2, "targets": ["BULL", "T20"]})
    tx, ty = bed_center_mm("BULL")
    g.apply_throw(_t("BULL", 25, "bull", tx, ty + 5))
    g.apply_throw(_t("BULL", 25, "bull", tx, ty + 20))
    assert g.live_round == 2 and g.round == 1 and g.state()["round"] == 1
    assert g.state()["target_label"] == "BULL"
    assert g.plan(1) == ["BULL"]
    g.new_visit()
    assert g.round == 2 and g.state()["target_label"] == "T20"


def test_checkout_early_finish_holds_the_round_until_the_pull():
    g = Checkout(start=40, rounds=5)
    g.apply_throw(_t("D20", 20, "double"))
    assert g.round == 1 and g.live_round == 2
    g.new_visit()
    assert g.round == 2


def test_x01_bust_on_the_third_dart_holds_the_round():
    g = X01(start=50)
    g.apply_throw(_t("S20", 20, "single"))
    g.apply_throw(_t("S20", 20, "single"))
    g.apply_throw(_t("S20", 20, "single"))          # 10-20 bust, visit over
    assert g.round == 1 and g.live_round == 2
    g.new_visit()
    assert g.round == 2


def test_legged_multiplayer_catch_up_does_not_pass_the_turn():
    m = MultiPlayer.init_from("x01", ["Ann", "Bob"], {"start": 501}, legs_to_win=2)
    _three_misses(m)
    assert m.cur == 1
    assert display_held(m)
    m.catch_up_display()
    assert m.cur == 1
    assert m.games[0].round == 2


def test_shanghai_instant_win_stays_on_the_round_it_finished():
    """Round-1 S1 D1 T1 in a 7-round game: shanghai_hit details['round'] is 1, not 7."""
    g = Shanghai.init({"rounds": 7})
    g.apply_throw(_t("S1", 1, "single"))
    g.apply_throw(_t("D1", 1, "double"))
    g.apply_throw(_t("T1", 1, "triple"))
    assert g.is_over and g.won and g.round_idx == 0
    assert g.round == 1 and g.state()["round"] == 1
    g.new_visit()
    assert g.round == 1 and g.state()["round"] == 1


def test_finishing50_bogey_stays_on_the_round_it_finished():
    g = Finishing50.init({})
    g.current = g.remaining = 149
    g.apply_throw(_t("T20", 20, "triple"))
    g.apply_throw(_t("T19", 19, "triple"))
    g.apply_throw(_t("D16", 16, "double"))          # 149 out → 159 bogey
    assert g.is_over and g.reason == "bogey"
    assert g.round == 1 and g.state()["round"] == 1
    g.new_visit()
    assert g.round == 1


def test_bobs_27_bust_stays_on_the_round_it_finished():
    b = Bobs27()
    for _ in range(5):
        _three_misses(b)                             # D1..D5 misses: 27-2-4-6-8-10 < 0
        if not b.is_over:
            b.new_visit()
    assert b.is_over and b._busted
    assert b.round == 5 and b.state()["round"] == 5
    b.new_visit()
    assert b.round == 5


def test_x01_checkout_stays_on_the_visit_it_finished():
    g = X01(start=40)
    g.apply_throw(_t("D20", 20, "double"))
    assert g.is_over and g.round == 1 and g.state()["round"] == 1
    g.new_visit()
    assert g.round == 1


def test_treble_until_early_finish_stays_on_the_visit_it_finished():
    u = TrebleUntil.init({"hits": 1})
    u.apply_throw(_t("T20", 20, "triple"))
    assert u.is_over and u.round == 1
    u.new_visit()
    assert u.round == 1


def test_played_out_shanghai_clamps_to_the_last_round():
    g = Shanghai.init({"rounds": 2})
    for _ in range(2):
        _three_misses(g)
        if not g.is_over:
            g.new_visit()
    assert g.is_over and g.round == 2
    g.new_visit()
    assert g.round == 2
