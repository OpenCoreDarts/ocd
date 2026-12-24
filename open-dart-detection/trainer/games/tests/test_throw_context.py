"""throw_context() — each game's PRE-apply stats context.

Pure and per-mode: the server calls it BEFORE apply_throw and stamps it on the throw (locally
and on the central meta), then merges post-apply outcome facts in. These tests pin the x01 /
match501 halves; the other 13 modes join in a follow-up."""
from trainer.games.base import Throw
from trainer.games.multiplayer import MultiPlayer
from trainer.games.registry import make_game
from trainer.games.x01 import X01


def _mp(config):
    g = make_game("match501", config)
    assert isinstance(g, MultiPlayer)
    return g


def _throw_context(g) -> dict:
    fn = getattr(g, "throw_context", None)
    assert callable(fn)
    ctx = fn()
    assert isinstance(ctx, dict)
    return ctx


def _t(score, sector, ring):
    return Throw(score, sector, ring)


def test_x01_scoring_phase():
    ctx = X01(start=501).throw_context()
    assert ctx["remaining_before"] == 501 and ctx["darts_left"] == 3
    assert ctx["visit_busted"] is False
    assert ctx["at_double"] is False and ctx["double_target"] is None
    assert ctx["route"] == []
    assert ctx["intent_rule"] == {"label": "T20", "sector": 20, "ring": "triple",
                                  "source": "default"}


def test_x01_finish_phase():
    ctx = X01(start=32).throw_context()
    assert ctx["at_double"] is True and ctx["double_target"] == "D16"
    assert ctx["route"] == ["D16"]
    assert ctx["intent_rule"]["label"] == "D16" and ctx["intent_rule"]["source"] == "route"


def test_x01_darts_left_counts_down_within_the_visit():
    g = X01(start=501)
    g.apply_throw(_t("S20", 20, "single"))
    assert g.throw_context()["darts_left"] == 2
    g.apply_throw(_t("S20", 20, "single"))
    assert g.throw_context()["darts_left"] == 1


def test_x01_dead_visit_has_no_intent():
    """A busted visit's remaining darts change nothing and are aimed at nothing — intent_rule is
    None and stats will not count them (spec: counted=false via the outcome merge)."""
    g = X01(start=32)
    g.apply_throw(_t("T20", 20, "triple"))          # 60 > 32 -> bust, visit dead
    ctx = g.throw_context()
    assert ctx["visit_busted"] is True
    assert ctx["intent_rule"] is None and ctx["route"] == []
    assert ctx["at_double"] is False and ctx["double_target"] is None
    assert ctx["remaining_before"] == 32            # the bust reverted the score


def test_x01_170_routes_through_t20():
    ctx = X01(start=170).throw_context()
    assert ctx["route"] == ["T20", "T20", "BULL"]
    assert ctx["intent_rule"]["label"] == "T20" and ctx["intent_rule"]["source"] == "route"


def test_match501_tracks_thrower_leg_and_pressure():
    g = _mp({"players": ["ann", "bob"], "start": 40})
    ctx = g.throw_context()
    assert ctx["thrower"] == "ann" and ctx["leg"] == 1
    assert ctx["remaining_before"] == 40 and ctx["at_double"] is True
    assert ctx["double_target"] == "D20" and ctx["route"] == ["D20"]
    assert ctx["opponent_remaining"] == 40 and ctx["pressure"] is True   # bob sits on a finish


def test_match501_context_switches_with_the_turn():
    g = _mp({"players": ["ann", "bob"], "start": 501})
    for _ in range(3):                               # ann's full visit -> bob's turn
        g.apply_throw(_t("S20", 20, "single"))
    ctx = g.throw_context()
    assert ctx["thrower"] == "bob" and ctx["remaining_before"] == 501
    assert ctx["opponent_remaining"] == 441 and ctx["pressure"] is False


# --- the other 13 modes -------------------------------------------------------------------------
from trainer.games.around_the_clock import AroundTheClock, AroundTheWorld
from trainer.games.bermuda import Bermuda
from trainer.games.bobs_27 import Bobs27
from trainer.games.checkout import Checkout
from trainer.games.checkout_routes import CheckoutRoutes
from trainer.games.count_up import CountUp
from trainer.games.group_builder import GroupBuilder
from trainer.games.high_score_3 import HighScore3
from trainer.games.jdc import JDC
from trainer.games.registry import GAMES
from trainer.games.shanghai import Shanghai
from trainer.games.treble_test import TrebleTest


def test_every_registered_mode_has_a_json_serializable_context():
    import json
    for mode in GAMES:
        g = make_game(mode, {})
        ctx = _throw_context(g)
        assert isinstance(ctx, dict), mode
        json.dumps(ctx)                              # context rides on the central meta as JSON


def test_atc_counts_darts_at_target_and_resets_on_advance():
    g = AroundTheClock()
    assert g.throw_context() == {"target": 1, "target_ring": "segment",
                                 "darts_at_target": 0, "variant": "any"}
    g.apply_throw(_t("MISS", 20, "miss"))
    assert g.throw_context()["darts_at_target"] == 1
    g.apply_throw(_t("S1", 1, "single"))             # hit -> target advances
    ctx = g.throw_context()
    assert ctx["target"] == 2 and ctx["darts_at_target"] == 0


def test_atw_is_scoring_walk_on_segment():
    ctx = AroundTheWorld().throw_context()
    assert ctx["target"] == 1 and ctx["target_ring"] == "segment"
    assert ctx["dart_in_target"] == 0 and ctx["score"] == 0


def test_bobs_context():
    ctx = Bobs27().throw_context()
    assert ctx == {"target": 1, "target_ring": "double", "running_score": 27,
                   "dart_in_target": 0}


def test_shanghai_needed_shrinks_as_rings_land():
    g = Shanghai()
    assert g.throw_context()["needed"] == ["double", "single", "triple"]
    g.apply_throw(_t("S1", 1, "single"))
    ctx = g.throw_context()
    assert ctx["needed"] == ["double", "triple"] and ctx["target"] == 1


def test_treble_context():
    assert TrebleTest().throw_context() == {"target": 20, "target_ring": "triple",
                                            "darts_thrown": 0}


def test_hs3_and_count_up_track_the_visit_score():
    h = HighScore3()
    h.apply_throw(_t("T20", 20, "triple"))
    assert h.throw_context() == {"visit_score_so_far": 60, "dart_in_visit": 1}

    c = CountUp(rounds=2)
    c.apply_throw(_t("T20", 20, "triple"))
    assert c.throw_context()["visit_score_so_far"] == 60
    c.apply_throw(_t("S5", 5, "single"))
    c.apply_throw(_t("S5", 5, "single"))             # visit ends -> counter resets
    assert c.throw_context()["visit_score_so_far"] == 0


def test_group_builder_reports_spread_so_far():
    g = GroupBuilder()
    assert g.throw_context()["spread_so_far_mm"] is None
    g.apply_throw(Throw("S20", 20, "single", 0.0, 120.0))
    g.apply_throw(Throw("S20", 20, "single", 0.0, 130.0))
    assert g.throw_context()["spread_so_far_mm"] == 10.0


def test_jdc_names_its_part():
    ctx = JDC().throw_context()
    assert ctx["part"] == "shanghai_low" and ctx["target"] == 10
    assert ctx["target_ring"] == "segment" and ctx["tier"] == "White"


def test_checkout_context_has_route_and_at_double():
    ctx = Checkout().throw_context()                 # starts at 41
    assert ctx["checkout_number"] == 41 and ctx["remaining_before"] == 41
    assert ctx["at_double"] is False and ctx["double_target"] is None
    assert ctx["route"][-1].startswith("D")          # a legal double-out route
    assert ctx["intent_rule"]["source"] == "route"


def test_checkout_routes_context():
    ctx = CheckoutRoutes().throw_context()
    assert ctx == {"route_idx": 0, "route": ["D20", "D10", "D5"], "target": 20,
                   "target_ring": "double", "step": 0, "custom": False}


def test_bermuda_keeps_the_raw_round_target():
    g = Bermuda()
    ctx = g.throw_context()
    assert ctx["round_target"] == 12 and ctx["target_ring"] == "segment"
    assert ctx["hit_so_far"] is False and ctx["round_score_so_far"] == 0
    # advance to round 4 = "any double" (12 → 13 → 14 → D)
    for _ in range(9):
        g.apply_throw(_t("MISS", 20, "miss"))
    ctx = g.throw_context()
    assert ctx["round_target"] == "D" and ctx["target_ring"] == "double"
