"""Locks the `outcome` enum so it can't drift: the game's own `hit` bit
beats geometry; X01-style modes never produce hit_target (structural: current_target
is None); derive_outcome previews (game_events=None) have no bust branch — but batch
dart_landed events are judged by the PREVIEW CHAIN and can say bust (0.9.7)."""
from typing import Any

from trainer.events import derive_outcome, geometric_hit
from trainer.games.base import GameEvent, Throw
from trainer.games.registry import make_game


def test_bounce_wins_over_everything():
    assert derive_outcome(ring="miss", sector=None, bounce=True,
                          game_events=[GameEvent("bust", {})]) == "bounce"


def test_miss_ring():
    assert derive_outcome(ring="miss", sector=20, bounce=False) == "miss"


def test_bust_from_game_events():
    g = make_game("x01", {})                     # 501, double-out
    t = g.current_target                          # None — X01 has no discrete target
    assert t is None
    g.apply_throw(Throw("T20", 20, "triple"))
    g.apply_throw(Throw("T20", 20, "triple"))
    # 501 - 120 = 381; now bust the visit by "finishing" past zero is hard from here,
    # so construct the bust event directly — the branch under test is the enum, not x01:
    assert derive_outcome(ring="single", sector=20, bounce=False,
                          game_events=[GameEvent("bust", {})]) == "bust"


def test_x01_scores_are_never_hit_target():
    g = make_game("x01", {})
    evs = g.apply_throw(Throw("T20", 20, "triple"))
    out = derive_outcome(ring="triple", sector=20, bounce=False, game_events=evs,
                         pre_target=None, target_ring=None)
    assert out == "scored"


def test_atc_hit_and_wrong_sector_via_the_games_own_hit_bit():
    g: Any = make_game("around_the_clock", {})
    t, tr = g.current_target, g.target_ring
    evs = g.apply_throw(Throw("S%d" % t, t, "single"))
    assert derive_outcome(ring="single", sector=t, bounce=False, game_events=evs,
                          pre_target=t, target_ring=tr) == "hit_target"
    t2, tr2 = g.current_target, g.target_ring
    wrong = 20 if t2 != 20 else 19
    evs2 = g.apply_throw(Throw("S%d" % wrong, wrong, "single"))
    assert derive_outcome(ring="single", sector=wrong, bounce=False, game_events=evs2,
                          pre_target=t2, target_ring=tr2) == "scored"


def test_hit_bit_beats_geometry():
    """A game whose hit rule is stricter than geometry (e.g. Bob's Bull =
    double-bull only) must win over the geometric fallback."""
    evs = [GameEvent("score_update", {"hit": False})]
    out = derive_outcome(ring="single", sector=1, bounce=False, game_events=evs,
                         pre_target=1, target_ring=None)     # geometry alone would say hit
    assert out == "scored"


def test_preview_has_no_bust_and_no_hit_bit():
    """dart_landed: game not applied yet -> game_events=None -> geometric only."""
    out = derive_outcome(ring="single", sector=7, bounce=False, game_events=None,
                         pre_target=7, target_ring=None)
    assert out == "hit_target"


def test_geometric_hit_table():
    """The pinned geometric-hit table."""
    assert geometric_hit(20, "double", 20, "double") is True
    assert geometric_hit(20, "double", 20, "single") is False
    assert geometric_hit("Bull", "double", None, "bull") is True     # inner bull only
    assert geometric_hit("Bull", "double", None, "25") is False
    assert geometric_hit(19, "triple", 19, "triple") is True
    assert geometric_hit(19, "treble", 19, "triple") is True         # codebase spells both
    assert geometric_hit(7, "segment", 7, "single") is True
    assert geometric_hit(7, None, 7, "double") is True
    assert geometric_hit(7, None, 8, "single") is False
    assert geometric_hit("Bull", None, None, "25") is True           # outer bull counts
    assert geometric_hit("Bull", None, None, "bull") is True
