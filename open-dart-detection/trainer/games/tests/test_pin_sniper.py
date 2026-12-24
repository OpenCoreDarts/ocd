"""Closest to the Pin — batched 1-dart rounds, mm scoring."""
from __future__ import annotations

import math

from trainer.games.base import Throw
from trainer.games.board_coords import bed_center_mm
from trainer.games.pin_sniper import PinSniper
from trainer.games.registry import (
    NO_BOARD_MODES,
    PARTY_MODES,
    SHARED_STATE_PARTY_MODES,
    modes,
    pickable_modes,
)
from trainer.game_resume import replay_game


def T(score="S20", sector=20, ring="single", x=0.0, y=0.0):
    return Throw(score, sector, ring, x, y)


BOUNCE = Throw("MISS", None, "miss", None, None)


def g(**cfg) -> PinSniper:
    return PinSniper.init(cfg)


def at_pin(label: str, dx=0.0, dy=0.0):
    """Throw resting `dx`/`dy` mm from the bed centre of `label`."""
    tx, ty = bed_center_mm(label)
    return T(x=tx + dx, y=ty + dy)


def _play(game, darts):
    ev = []
    for d in darts:
        ev += game.apply_throw(d)
    return ev


# ── registry / wiring ─────────────────────────────────────────────────────────

def test_registered_shared_state_and_no_board_not_opening():
    assert "pin_sniper" in modes()
    assert "pin_sniper" in pickable_modes()
    assert "pin_sniper" in SHARED_STATE_PARTY_MODES
    assert "pin_sniper" in NO_BOARD_MODES
    assert "pin_sniper" in PARTY_MODES
    ps = g(players=["a", "b"], rounds=1, targets=["BULL"])
    assert ps.name == "pin_sniper"
    assert getattr(ps, "is_opening_phase", True) is False
    assert ps.bounce_rethrows is True
    assert ps.state().get("opening_phase") is not True




def test_needs_2_to_4_players():
    import pytest
    with pytest.raises(ValueError):
        g(players=["solo"], rounds=1, targets=["BULL"])
    with pytest.raises(ValueError):
        g(players=["a", "b", "c", "d", "e"], rounds=1, targets=["BULL"])


# ── targets ───────────────────────────────────────────────────────────────────

def test_targets_generated_and_persisted_on_config():
    cfg = {"players": ["a", "b"], "rounds": 5, "seed": 7}
    game = PinSniper.init(cfg)
    assert len(game.targets) == 5
    assert cfg["targets"] == list(game.targets)
    assert all(isinstance(t, str) for t in game.targets)
    # Same seed → same pins
    again = PinSniper.init({"players": ["a", "b"], "rounds": 5, "seed": 7})
    assert again.targets == game.targets


def test_explicit_targets_resume_shape():
    pins = ["BULL", "T20", "D16"]
    game = g(players=["a", "b"], rounds=3, targets=pins)
    assert game.targets == pins
    assert game.state()["target_label"] == "BULL"
    tx, ty = bed_center_mm("BULL")
    assert game.state()["target_mm"] == {"x": tx, "y": ty}


# ── batching (OpeningPhase pattern, is_opening_phase False) ───────────────────

def test_two_player_one_pull_scores_round():
    game = g(players=["Ann", "Bob"], rounds=1, targets=["BULL"])
    assert game.darts_per_visit == 2
    assert game.batch_seats == [0, 1]
    _play(game, [at_pin("BULL", dy=5), at_pin("BULL", dy=20)])
    assert game.is_over
    assert game.points == [1, 0]
    assert game.winner == "Ann"
    assert game.state()["is_over"] is True


def test_three_player_one_pull():
    game = g(players=["a", "b", "c"], rounds=1, targets=["BULL"])
    assert game.darts_per_visit == 3
    _play(game, [
        at_pin("BULL", dy=30),
        at_pin("BULL", dy=4),
        at_pin("BULL", dy=50),
    ])
    assert game.points == [0, 1, 0]
    assert game.winner == "b"


def test_four_player_batch_then_pull_then_fourth():
    game = g(players=["a", "b", "c", "d"], rounds=1, targets=["BULL"])
    assert game.darts_per_visit == 3
    assert game.batch_seats == [0, 1, 2]
    assert game.state()["remaining_in_round"] == 4

    _play(game, [
        at_pin("BULL", dy=40),
        at_pin("BULL", dy=8),
        at_pin("BULL", dy=60),
    ])
    assert not game.is_over
    assert game.rounds == 1  # game round still open
    assert game.cur == 3
    assert game.darts_per_visit == 1
    assert game.batch_seats == [3]
    assert game.state()["remaining_in_round"] == 1

    game.new_visit()  # mid-round pull must keep the first three
    assert len(game._round_darts) == 3
    assert game.cur == 3

    _play(game, [at_pin("BULL", dy=100)])
    assert game.is_over
    assert game.points == [0, 1, 0, 0]
    assert game.winner == "b"


def test_bounce_rethrows_same_seat():
    game = g(players=["a", "b"], rounds=1, targets=["BULL"])
    _play(game, [BOUNCE])
    assert game.cur == 0
    assert game.darts_per_visit == 2
    _play(game, [at_pin("BULL", dy=3), at_pin("BULL", dy=40)])
    assert game.winner == "a"


# ── mm scoring / ties / tiebreak ──────────────────────────────────────────────

def test_closest_wins_round_point():
    game = g(players=["a", "b"], rounds=2, targets=["BULL", "T20"])
    _play(game, [at_pin("BULL", dy=10), at_pin("BULL", dy=2)])
    assert game.points == [0, 1]
    assert not game.is_over
    assert game.state()["round"] == 1            # label holds until the pull
    assert game.state()["target_label"] == "BULL"
    game.new_visit()
    assert game.state()["round"] == 2
    assert game.state()["target_label"] == "T20"
    last = game.state()["last_round"]
    assert last[1]["won"] is True
    assert last[0]["won"] is False
    assert abs(last[1]["dist_mm"] - 2.0) < 1e-6


def test_tie_within_half_mm_both_score():
    game = g(players=["a", "b"], rounds=1, targets=["BULL"])
    # 10.0 vs 10.4 → delta 0.4 < 0.5 → both +1
    _play(game, [at_pin("BULL", dy=10.0), at_pin("BULL", dy=10.4)])
    assert game.points == [1, 1]
    # Equal points → lowest mean mm wins
    assert game.winner == "a"


def test_tiebreak_lowest_mean_mm():
    # Round 1: a wins (closer). Round 2: b wins. Equal points; a has better mean.
    game = g(players=["a", "b"], rounds=2, targets=["BULL", "BULL"])
    _play(game, [at_pin("BULL", dy=1), at_pin("BULL", dy=20)])   # a +1
    _play(game, [at_pin("BULL", dy=15), at_pin("BULL", dy=2)])   # b +1
    assert game.points == [1, 1]
    assert game.is_over
    # a mean ≈ (1+15)/2 = 8; b mean ≈ (20+2)/2 = 11
    assert game.avg_dist_mm[0] < game.avg_dist_mm[1]
    assert game.winner == "a"


def test_missing_coords_are_inf_distance():
    game = g(players=["a", "b"], rounds=1, targets=["BULL"])
    miss = Throw("MISS", 0, "miss", None, None)  # landed miss, no mm
    _play(game, [miss, at_pin("BULL", dy=50)])
    assert game.points == [0, 1]
    assert game.state()["last_round"][0]["dist_mm"] == float("inf")


def test_no_coord_inf_mean_stays_poisoned_for_tiebreak():
    """A later finite dart must not drop a prior no-coord inf from the mean.

    Round 1: a miss (no mm) vs b 10 mm → b +1; a mean = inf.
    Round 2: a 5 mm vs b 20 mm → a +1. Equal points; a mean must stay inf
    (not recompute to 2.5), so b's finite mean wins the tiebreak.
    """
    game = g(players=["a", "b"], rounds=2, targets=["BULL", "BULL"])
    miss = Throw("MISS", 0, "miss", None, None)
    _play(game, [miss, at_pin("BULL", dy=10)])          # b +1; a avg = inf
    assert game.points == [0, 1]
    assert math.isinf(game.avg_dist_mm[0])
    _play(game, [at_pin("BULL", dy=5), at_pin("BULL", dy=20)])  # a +1
    assert game.points == [1, 1]
    assert game.is_over
    assert math.isinf(game.avg_dist_mm[0])
    assert abs(game.avg_dist_mm[1] - 15.0) < 1e-6
    assert game.winner == "b"


def test_dist_rounded_to_one_decimal_in_last_round():
    game = g(players=["a", "b"], rounds=1, targets=["BULL"])
    _play(game, [at_pin("BULL", dx=3, dy=4), at_pin("BULL", dy=100)])  # hypot=5
    assert game.state()["last_round"][0]["dist_mm"] == 5.0


# ── resume ────────────────────────────────────────────────────────────────────

def test_resume_replays_with_persisted_targets():
    pins = ["D16", "T19"]
    cfg = {"players": ["Ann", "Bob"], "rounds": 2, "targets": pins}
    throws = [
        {"score": "S16", "sector": 16, "ring": "single",
         "x_mm": bed_center_mm("D16")[0] + 5, "y_mm": bed_center_mm("D16")[1],
         "round_idx": 1},
        {"score": "S16", "sector": 16, "ring": "single",
         "x_mm": bed_center_mm("D16")[0] + 1, "y_mm": bed_center_mm("D16")[1],
         "round_idx": 1},
    ]
    game = replay_game("pin_sniper", cfg, throws)
    assert not game.is_over
    assert game.points == [0, 1]
    assert game.state()["round"] == 2
    assert game.state()["target_label"] == "T19"
    assert game.targets == pins


def test_resume_four_player_mid_round_batch():
    """3 darts in visit 1, pull (round_idx change → new_visit no-op), 4th in visit 2."""
    pins = ["BULL"]
    cfg = {"players": ["a", "b", "c", "d"], "rounds": 1, "targets": pins}
    tx, ty = bed_center_mm("BULL")
    throws = [
        {"score": "S20", "sector": 20, "ring": "single", "x_mm": tx, "y_mm": ty + 40, "round_idx": 1},
        {"score": "S20", "sector": 20, "ring": "single", "x_mm": tx, "y_mm": ty + 8, "round_idx": 1},
        {"score": "S20", "sector": 20, "ring": "single", "x_mm": tx, "y_mm": ty + 60, "round_idx": 1},
        {"score": "S20", "sector": 20, "ring": "single", "x_mm": tx, "y_mm": ty + 100, "round_idx": 2},
    ]
    game = replay_game("pin_sniper", cfg, throws)
    assert game.is_over
    assert game.points == [0, 1, 0, 0]
    assert game.winner == "b"


def test_init_and_core_persist_targets_for_resume():
    """init writes targets onto cfg; core._open_match copies them onto st.config."""
    cfg = {"players": ["a", "b"], "rounds": 5, "seed": 3}
    game = PinSniper.init(cfg)
    assert cfg["targets"] == list(game.targets)
    assert cfg["rounds"] == 5
    # Simulate the core.py pin_sniper branch
    st_cfg = dict(cfg)
    st_cfg["targets"] = list(game.targets)
    st_cfg["rounds"] = game.n_rounds
    resumed = PinSniper.init({
        "players": ["a", "b"], "rounds": st_cfg["rounds"], "targets": st_cfg["targets"],
    })
    assert resumed.targets == game.targets
    assert math.isfinite(bed_center_mm(resumed.targets[0])[0])

