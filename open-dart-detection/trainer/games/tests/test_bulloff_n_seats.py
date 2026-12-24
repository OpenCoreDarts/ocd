"""A bull-off for any number of players.

Best zone wins; within it the seats tied for first throw again and everyone else is out. The
2-player bull-off is byte-identical to before (fixtures/bulloff_two_baseline.json, recorded from the
code before this change)."""
import json
from pathlib import Path

from trainer.games.base import Throw
from trainer.games.bulloff import BullOff, rank_round


def T(ring, x=None, y=None, sector=25):
    return Throw("X", sector, ring, x, y)


BOUNCE = Throw("X", None, "miss", None, None)
CASES = {
    "official_inner_vs_outer": ("bulloff_official", 0, [T("bull", 0, 3), T("25", 0, 10)]),
    "official_tie_reverses": ("bulloff_official", 0, [T("25", 0, 10), T("25", 0, 12), T("bull", 0, 2), T("miss", 0, 90, None)]),
    "nearest_exact": ("bulloff_nearest", 1, [T("25", 0, 10), T("25", 0, 11)]),
    "nearest_tie": ("bulloff_nearest", 0, [T("25", 0, 10), T("25", 10, 0), T("bull", 0, 1), T("25", 0, 9)]),
    "closest_band": ("bulloff_closest", 0, [T("25", 0, 10), T("25", 0, 14), T("25", 0, 10), T("25", 0, 30)]),
    "bounce_then": ("bulloff_official", 0, [BOUNCE, T("bull", 0, 1), T("25", 0, 9)]),
}


def test_two_players_unchanged():
    base = json.loads((Path(__file__).parent / "fixtures" / "bulloff_two_baseline.json").read_text())
    for name, (mode, first, darts) in CASES.items():
        b = BullOff(["ann", "bob"], mode=mode, first=first)
        steps = []
        for d in darts:
            ev = b.apply_throw(d)
            steps.append({"events": [[e.type, e.payload] for e in ev], "state": b.state(), "dpv": b.darts_per_visit})
        assert json.loads(json.dumps(steps, ensure_ascii=False)) == base[name], name


def _play(b, darts):
    ev = []
    for d in darts:
        ev += b.apply_throw(d)
    return ev


def test_three_official_one_inner_bull_wins():
    b = BullOff(["a", "b", "c"], mode="bulloff_official")
    assert b.darts_per_visit == 3
    _play(b, [T("bull", 0, 3), T("25", 0, 10), T("miss", 0, 90, None)])
    assert b.winner_idx == 0 and b.rounds == 1


def test_three_official_two_in_the_best_zone_rethrow_and_the_third_is_out():
    b = BullOff(["a", "b", "c"], mode="bulloff_official")
    _play(b, [T("25", 0, 10), T("25", 0, 12), T("miss", 0, 90, None)])
    assert b.winner_idx is None and b.rounds == 2
    assert b.in_play == [0, 1] and b.darts_per_visit == 2 and b.cur == 0
    assert b.rethrow_reason is not None
    assert "outer bull" in b.rethrow_reason and "a and b throw again" in b.rethrow_reason
    assert b.state()["in_play"] == [0, 1]
    _play(b, [T("25", 0, 10), T("bull", 0, 2)])
    assert b.winner_idx == 1


def test_three_closest_is_not_transitive():
    seats, why = rank_round({0: T("25", 0, 10), 1: T("25", 0, 15), 2: T("25", 0, 20)}, "bulloff_closest", 6.0)
    assert seats == [0, 1] and why


def test_three_nearest_exact_tie_rethrows_only_the_tied():
    seats, _ = rank_round({0: T("25", 0, 12), 1: T("25", 12, 0), 2: T("25", 0, 30)}, "bulloff_nearest", 6.0)
    assert seats == [0, 1]


def test_a_single_seat_left_is_the_winner():
    seats, why = rank_round({0: T("bull", 0, 1), 1: T("25", 0, 9), 2: T("25", 0, 8)}, "bulloff_official", 6.0)
    assert seats == [0] and why is None


def test_a_bounce_in_a_three_seat_round():
    b = BullOff(["a", "b", "c"], mode="bulloff_official")
    _play(b, [T("25", 0, 10), BOUNCE])
    assert b.cur == 1 and b.darts_per_visit == 2               # b throws again, same round
    _play(b, [T("bull", 0, 1)])
    assert b.winner_idx is None                                # c has not thrown
    _play(b, [T("25", 0, 9)])
    assert b.winner_idx == 1 and b.rounds == 1


def test_first_rotates_the_order_of_three():
    b = BullOff(["a", "b", "c"], mode="bulloff_official", first=2)
    assert b.cur == 2 and b.in_play == [2, 0, 1]


# --- 4-player multi-batch rounds (OpeningPhase: ≤3 darts per pull) --------------------------

def test_four_batch_caps_at_three_then_one_after_pull():
    """4 seats → visit of 3, pull (round continues), then 1; round resolves only after the 4th."""
    b = BullOff(["a", "b", "c", "d"], mode="bulloff_official")
    assert b.darts_per_visit == 3
    assert b.batch_seats == [0, 1, 2]
    assert b.state()["opening_phase"] is True
    assert b.state()["batch_seats"] == [0, 1, 2]
    assert b.state()["remaining_in_round"] == 4

    _play(b, [T("bull", 0, 3), T("25", 0, 10), T("miss", 0, 90, None)])
    assert b.winner_idx is None and b.rounds == 1
    assert b.cur == 3 and b.darts_per_visit == 1
    assert b.batch_seats == [3]
    assert b.state()["remaining_in_round"] == 1
    assert b.state()["batch_seats"] == [3]

    b.new_visit()  # mid-round pull — must NOT reset the round's first three darts
    assert b.cur == 3 and b.darts_per_visit == 1 and b.rounds == 1
    assert len(b._round_darts) == 3

    _play(b, [T("25", 0, 12)])
    assert b.winner_idx == 0 and b.rounds == 1


def test_four_mid_round_pull_then_fourth_ties_for_rethrow():
    """After 3+1, two best-zone seats re-throw; darts_per_visit shrinks to 2."""
    b = BullOff(["a", "b", "c", "d"], mode="bulloff_official")
    _play(b, [T("25", 0, 10), T("25", 0, 12), T("miss", 0, 90, None)])
    b.new_visit()
    _play(b, [T("miss", 0, 80, None)])
    assert b.winner_idx is None and b.rounds == 2
    assert b.in_play == [0, 1] and b.darts_per_visit == 2 and b.cur == 0
    assert "outer bull" in (b.rethrow_reason or "")
    assert b.state()["batch_seats"] == [0, 1]
    assert b.state()["remaining_in_round"] == 2
    _play(b, [T("25", 0, 10), T("bull", 0, 2)])
    assert b.winner_idx == 1


def test_four_first_rotates_batch_seats():
    b = BullOff(["a", "b", "c", "d"], mode="bulloff_official", first=2)
    assert b.in_play == [2, 3, 0, 1]
    assert b.batch_seats == [2, 3, 0]
    assert b.darts_per_visit == 3 and b.cur == 2
    _play(b, [T("bull", 0, 1), T("25", 0, 10), T("25", 0, 11)])
    assert b.batch_seats == [1] and b.cur == 1 and b.darts_per_visit == 1
    b.new_visit()
    _play(b, [T("miss", 0, 90, None)])
    assert b.winner_idx == 2


def test_four_is_opening_phase_and_handover_patch():
    b = BullOff(["a", "b", "c", "d"], mode="bulloff_nearest")
    assert getattr(b, "is_opening_phase", False) is True
    assert b.bounce_rethrows is True
    _play(b, [T("25", 0, 10), T("25", 0, 20), T("25", 0, 30)])
    b.new_visit()
    _play(b, [T("25", 0, 40)])
    assert b.winner_idx == 0
    assert b.handover_patch() == {"leg_starter": 0}
