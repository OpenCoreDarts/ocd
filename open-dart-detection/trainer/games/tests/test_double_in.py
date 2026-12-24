"""Double-In: scoring stays closed until a double or the inner bull (50)."""
import copy

from trainer.games.base import Throw
from trainer.games.multiplayer import MultiPlayer
from trainer.games.registry import make_game
from trainer.games.x01 import X01
from trainer.tournament.replay import replay_match


def _match(g):
    assert isinstance(g, MultiPlayer)
    return g


def _leg(g) -> X01:
    assert isinstance(g, X01)
    return g


def _t(score):
    if score == "BULL":
        return Throw("BULL", 25, "bull")
    if score == "25":
        return Throw("25", 25, "25")
    if score == "MISS":
        return Throw("MISS", 0, "miss")
    ring = {"S": "single", "D": "double", "T": "triple"}[score[0]]
    return Throw(score, int(score[1:]), ring)


def test_default_x01_stays_straight_in():
    g = X01(start=501)
    assert g.double_in is False and g.opened is True
    g.apply_throw(_t("T20"))
    assert g.score == 441
    st = g.state()
    assert st["double_in"] is False and st["opened"] is True
    assert st["needs_double_in"] is False


def test_init_reads_double_in_from_config():
    g = X01.init({"start": 501, "double_in": True})
    assert g.double_in is True and g.opened is False
    assert g.state()["needs_double_in"] is True


def test_non_doubles_do_not_score_until_opened():
    g = X01(start=501, double_in=True)
    g.apply_throw(_t("T20"))
    g.apply_throw(_t("S20"))
    g.apply_throw(_t("25"))          # outer bull is not a double
    assert g.score == 501 and g.opened is False and g.darts == 3
    g.new_visit()
    g.apply_throw(_t("MISS"))
    assert g.score == 501 and g.darts == 4


def test_opening_double_scores_and_later_darts_count():
    g = X01(start=501, double_in=True)
    g.apply_throw(_t("S20"))         # still closed
    assert g.score == 501
    g.apply_throw(_t("D20"))         # opens and scores 40
    assert g.opened is True and g.score == 461
    g.apply_throw(_t("T20"))         # same visit, now scoring
    assert g.score == 401
    assert g.state()["needs_double_in"] is False


def test_inner_bull_opens_outer_bull_does_not():
    g = X01(start=501, double_in=True)
    g.apply_throw(_t("25"))
    assert g.score == 501 and g.opened is False
    g.apply_throw(_t("BULL"))
    assert g.opened is True and g.score == 451


def test_no_bust_before_opening():
    g = X01(start=40, double_in=True)
    g.apply_throw(_t("T20"))         # would bust a straight-in 40, but still closed
    assert g.score == 40 and not g._visit_busted and g.opened is False
    g.apply_throw(_t("T20"))
    g.apply_throw(_t("T20"))
    assert g.score == 40 and g.darts == 3


def test_opening_dart_can_checkout_dido():
    g = X01(start=40, double_out=True, double_in=True)
    g.apply_throw(_t("D20"))
    assert g.is_over and g.won and g.score == 0 and g.opened is True
    bull = X01(start=50, double_out=True, double_in=True)
    bull.apply_throw(_t("BULL"))
    assert bull.is_over and bull.won and bull.score == 0 and bull.opened is True


def test_opening_then_bust_keeps_opened():
    g = X01(start=41, double_out=True, double_in=True)
    g.apply_throw(_t("D20"))         # 41 -> 1, bust after opening
    assert g.opened is True and g.score == 41 and g._visit_busted


def test_new_visit_keeps_opened():
    g = X01(start=501, double_in=True)
    g.apply_throw(_t("D16"))
    g.apply_throw(_t("MISS"))
    g.apply_throw(_t("MISS"))
    assert g.score == 469
    g.new_visit()
    g.apply_throw(_t("S20"))
    assert g.score == 449 and g.opened is True


def test_undo_snapshot_restores_closed_after_opening_dart():
    g = X01(start=501, double_in=True)
    g.apply_throw(_t("S1"))
    snap = copy.deepcopy(g)
    g.apply_throw(_t("D20"))
    assert g.opened is True and g.score == 461
    g = snap
    assert g.opened is False and g.score == 501 and g.darts == 1


def test_throw_context_asks_for_a_double_while_closed():
    g = X01(start=501, double_in=True)
    ctx = g.throw_context()
    assert ctx["needs_double_in"] is True and ctx["at_double"] is True
    g.apply_throw(_t("D8"))
    ctx = g.throw_context()
    assert ctx["needs_double_in"] is False


def test_match501_double_in_is_per_player_and_in_state():
    g = _match(make_game("match501", {"players": ["A", "B"], "legs_to_win": 1,
                                      "double_in": True, "start": 501}))
    st = g.state()
    assert st["double_in"] is True
    assert st["opened"] == [False, False]
    assert st["needs_double_in"] == [True, True]
    g.apply_throw(_t("T20"))
    g.apply_throw(_t("T20"))
    g.apply_throw(_t("T20"))
    a0 = _leg(g.games[0])
    assert a0.score == 501 and a0.opened is False
    g.new_visit()
    g.apply_throw(_t("D20"))
    a1 = _leg(g.games[1])
    assert a1.opened is True and a1.score == 461
    st = g.state()
    assert st["opened"] == [False, True]
    assert st["needs_double_in"] == [True, False]


def test_ranked_refuses_double_in():
    try:
        make_game("match501", {"players": ["A", "B"], "legs_to_win": 2,
                               "ranked": True, "double_in": True})
    except ValueError as e:
        assert "straight-in" in str(e)
    else:
        raise AssertionError("ranked Double-In must refuse")


def test_ranked_refuses_warmup():
    try:
        make_game("match501", {"players": ["A", "B"], "legs_to_win": 2,
                               "ranked": True, "warmup": True})
    except ValueError as e:
        assert "warm-up" in str(e)
    else:
        raise AssertionError("ranked warm-up must refuse")


def test_double_in_stays_off_the_straight_in_boards():
    from trainer.boards import board_key
    from trainer.stats.window import variant_of
    assert board_key(501, "double") == "x01"
    assert board_key(501, "double", True) == "x01_di"
    assert board_key(301, "double", True) == "x01_301_di"
    assert variant_of("x01", {"start": 501, "double_out": True}) == "501_do"
    assert variant_of("x01", {"start": 501, "double_out": True, "double_in": True}) == "501_do_di"


def test_replay_match_honours_double_in():
    cfg = {"legs_to_win": 1, "start": 501, "double_out": True,
           "double_in": True, "leg_starter": 0}
    ev = [{"seq": 0, "type": "match_started"}]
    ev.append({"seq": 1, "type": "throw_committed", "entrant": 0,
               "score": "T20", "sector": 20, "ring": "triple"})
    ev.append({"seq": 2, "type": "throw_committed", "entrant": 0,
               "score": "D20", "sector": 20, "ring": "double"})
    g = _match(replay_match(cfg, ["Ann", "Ben"], ev))
    a0 = _leg(g.games[0])
    a1 = _leg(g.games[1])
    assert a0.opened is True
    assert a0.score == 461
    assert a1.opened is False
