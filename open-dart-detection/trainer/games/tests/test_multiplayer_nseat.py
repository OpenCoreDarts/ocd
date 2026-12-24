"""N-seat legged MultiPlayer tests."""
import pytest

from trainer.games.base import Throw
from trainer.games.multiplayer import MultiPlayer


def T(score, sector, ring):
    return Throw(score, sector, ring)


def mk(n, legs=2, starter=0, start=501, ranked=False):
    return MultiPlayer(
        "x01",
        ["A", "B", "C", "D"][:n],
        {"start": start, "double_out": True},
        legs_to_win=legs,
        elo=True,
        name="match501",
        ranked=ranked,
        leg_starter=starter,
    )


def _checkout_101(g):
    evs = []
    for d in (T("T20", 20, "triple"), T("S1", 1, "single"), T("D20", 20, "double")):
        evs.extend(g.apply_throw(d))
    return evs


def test_three_darts_pass_the_turn_round_the_table():
    g = mk(3, legs=2, starter=0)
    assert g.cur == 0
    for expected_next in (1, 2, 0):
        for _ in range(3):
            g.apply_throw(T("S20", 20, "single"))
        assert g.cur == expected_next
        g.new_visit()
        assert g.cur == expected_next


def test_early_pull_passes_to_the_next_seat():
    g = mk(3, legs=2, starter=1)
    assert g.cur == 1
    g.apply_throw(T("S20", 20, "single"))
    assert g.cur == 1
    g.new_visit()
    assert g.cur == 2
    g.apply_throw(T("S20", 20, "single"))
    g.new_visit()
    assert g.cur == 0


def test_committed_bust_passes_once():
    # Bust on dart 2 (101 - T20 = 41, then T20 busts)
    g = mk(3, legs=2, starter=0, start=101)
    g.apply_throw(T("T20", 20, "triple"))
    evs = g.apply_throw(T("T20", 20, "triple"))
    assert any(e.type == "bust" for e in evs)
    assert g.cur == 0
    g.commit_visit_end()
    assert g.cur == 1
    g.new_visit()
    assert g.cur == 1

    # Bust on dart 1 (40 -> T20 busts immediately)
    g1 = mk(3, legs=2, starter=2, start=40)
    evs1 = g1.apply_throw(T("T20", 20, "triple"))
    assert any(e.type == "bust" for e in evs1)
    g1.commit_visit_end()
    assert g1.cur == 0
    g1.new_visit()
    assert g1.cur == 0


def test_leg_starter_rotates_through_all_seats():
    g = mk(3, legs=4, starter=0, start=101)
    seen_starters = [g.leg_starter]
    assert g.cur == 0
    for _ in range(2):
        _checkout_101(g)
        g.new_visit()
        seen_starters.append(g.leg_starter)
        assert g.cur == g.leg_starter
    assert seen_starters == [0, 1, 2]
    # Fourth leg wraps back to seat 0
    _checkout_101(g)
    g.new_visit()
    assert g.leg_starter == 0 and g.cur == 0


def test_game_over_names_all_losers_for_three():
    g = mk(3, legs=1, starter=1, start=101)
    evs = _checkout_101(g)
    over = next(e for e in evs if e.type == "game_over")
    assert over.payload["winner"] == "B"
    assert over.payload["losers"] == ["A", "C"]
    assert "loser" not in over.payload


def test_game_over_keeps_loser_for_two():
    g = mk(2, legs=1, starter=0, start=101)
    evs = _checkout_101(g)
    over = next(e for e in evs if e.type == "game_over")
    assert over.payload["winner"] == "A"
    assert over.payload["loser"] == "B"
    assert "losers" not in over.payload


def test_result_shape_two_and_three():
    g2 = mk(2, legs=1, starter=1, start=101)
    _checkout_101(g2)
    assert g2.result == ("B", "A")

    g3 = mk(3, legs=1, starter=2, start=101)
    _checkout_101(g3)
    assert g3.result == ("C", ["A", "B"])


def test_throw_context_three_has_no_single_opponent():
    g = mk(3, legs=2, starter=0, start=501)
    # Seat 0 scores 60 -> remaining 441
    for _ in range(3):
        g.apply_throw(T("S20", 20, "single"))
    g.new_visit()
    # Seat 1 scores 30 -> remaining 471
    for _ in range(3):
        g.apply_throw(T("S10", 10, "single"))
    g.new_visit()
    # Now Seat 2 is to throw; throwing order after Seat 2 is Seat 0 (441), then Seat 1 (471).
    assert g.cur == 2
    ctx = g.throw_context()
    assert ctx["thrower"] == "C"
    assert ctx["opponent_remaining"] is None
    assert ctx["pressure"] is None
    assert ctx["opponents_remaining"] == [441, 471]


def test_throw_context_two_is_unchanged():
    g = mk(2, legs=2, starter=0, start=501)
    ctx = g.throw_context()
    assert ctx["thrower"] == "A"
    assert ctx["opponent_remaining"] == 501
    assert ctx["pressure"] is False
    assert "opponents_remaining" not in ctx


def test_scoreboard_legs_line_two_and_three():
    g2 = mk(2, legs=2, starter=0, start=101)
    _checkout_101(g2)
    g2.new_visit()
    assert "legs 1-0" in g2.scoreboard()["label"]

    g3 = mk(3, legs=2, starter=0, start=101)
    _checkout_101(g3)
    g3.new_visit()
    assert "legs 1-0-0" in g3.scoreboard()["label"]


def test_decider_only_when_every_seat_is_one_leg_short():
    g = mk(3, legs=2, starter=0, start=101)
    # Leg 1: A wins -> [1, 0, 0]
    evs1 = _checkout_101(g)
    g.new_visit()
    assert not any(e.type == "decider" for e in evs1)
    assert g.legs == [1, 0, 0]

    # Leg 2: B starts and wins -> [1, 1, 0] — still NOT all at legs_to_win - 1
    evs2 = _checkout_101(g)
    g.new_visit()
    assert not any(e.type == "decider" for e in evs2)
    assert g.legs == [1, 1, 0]

    # Leg 3: C starts and wins -> [1, 1, 1] — NOW decider fires!
    evs3 = _checkout_101(g)
    dec = [e for e in evs3 if e.type == "decider"]
    assert len(dec) == 1
    assert dec[0].payload == {"legs": [1, 1, 1]}


def test_ranked_with_three_players_still_raises():
    with pytest.raises(ValueError, match="ranked is exactly 2 players"):
        mk(3, legs=2, ranked=True)


def test_out_of_range_leg_starter_wraps():
    assert mk(2, starter=2).leg_starter == 0
    assert mk(3, starter=4).leg_starter == 1
