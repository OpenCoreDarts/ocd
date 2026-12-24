"""KillerClaim — weak-hand throw to claim a unique 1–20 before Killer starts."""
from trainer.games.base import Throw
from trainer.games.killer_claim import KillerClaim
from trainer.games.registry import GAMES, make_game, modes, pickable_modes


def S(n):
    return Throw("S%d" % n, n, "single")


def D(n):
    return Throw("D%d" % n, n, "double")


def T(n):
    return Throw("T%d" % n, n, "triple")


MISS = Throw("MISS", 0, "miss")
BULL = Throw("BULL", 25, "bull")
OUTER = Throw("25", 25, "25")
BOUNCE = Throw("MISS", None, "miss", None, None)


def _play(g, darts):
    for d in darts:
        g.apply_throw(d)


def test_registered_but_not_pickable():
    assert KillerClaim.name == "killer_claim"
    assert "killer_claim" in GAMES
    assert "killer_claim" not in modes()
    assert "killer_claim" not in pickable_modes()
    assert "bulloff" not in modes()
    assert getattr(GAMES["killer_claim"], "is_opening_phase", False) is True
    assert getattr(GAMES["bulloff"], "is_opening_phase", False) is True


def test_empty_pads_to_three_and_bounds():
    g = KillerClaim.init({})
    assert len(g.players) == 3
    assert g.claimed == [None, None, None]
    try:
        KillerClaim.init({"players": ["A", "B"]})
        assert False, "expected ValueError for 2 players"
    except ValueError as e:
        assert "3" in str(e)
    try:
        KillerClaim.init({"players": ["A", "B", "C", "D", "E"]})
        assert False, "expected ValueError for 5"
    except ValueError as e:
        assert "4" in str(e)


def test_bounce_rethrows_true():
    g = KillerClaim.init({"players": ["Ann", "Bob", "Cat"]})
    assert KillerClaim.bounce_rethrows is True
    assert g.bounce_rethrows is True
    g.apply_throw(BOUNCE)
    assert g.cur == 0 and g.claimed == [None, None, None]
    g.apply_throw(S(14))
    assert g.claimed[0] == 14 and g.cur == 1


def test_three_happy_path_handover_numbers():
    g = KillerClaim.init({"players": ["Ann", "Bob", "Cat"]})
    assert make_game("killer_claim", {"players": ["Ann", "Bob", "Cat"]}).name == g.name
    assert g.darts_per_visit == 3
    assert g.scoreboard() == {"value": "1–20", "label": "weak-hand claim"}
    assert g.current_target is None
    assert g.state()["opening_phase"] is True
    assert g.state()["claimed"] == [None, None, None]

    _play(g, [S(14), D(7), T(20)])
    assert g.is_over
    assert g.claimed == [14, 7, 20]
    assert g.state()["claimed"] == [14, 7, 20]
    assert g.handover_patch() == {"numbers": [14, 7, 20]}
    assert g.rethrow_reason is None


def test_four_batch_three_plus_one():
    g = KillerClaim(["Ann", "Bob", "Cat", "Dan"])
    assert g.darts_per_visit == 3
    assert g.batch_seats == [0, 1, 2]
    assert g.state()["remaining_in_round"] == 4

    _play(g, [S(1), S(2), S(3)])
    assert not g.is_over and g.rounds == 1
    assert g.cur == 3 and g.darts_per_visit == 1
    assert g.batch_seats == [3]
    assert g.claimed == [1, 2, 3, None]

    g.new_visit()  # mid-round pull — must keep the first three claims
    assert g.rounds == 1 and len(g._round_darts) == 3
    g.apply_throw(S(4))
    assert g.is_over
    assert g.claimed == [1, 2, 3, 4]
    assert g.handover_patch() == {"numbers": [1, 2, 3, 4]}


def test_miss_25_bull_rethrow():
    g = KillerClaim(["Ann", "Bob", "Cat"])
    _play(g, [MISS, OUTER, BULL])
    assert not g.is_over
    assert g.rounds == 2
    assert g.in_play == [0, 1, 2]
    assert g.claimed == [None, None, None]
    why = g.rethrow_reason or ""
    assert "Ann missed the board — re-throw" in why
    assert "Bob hit Bull (only 1–20 counts) — re-throw" in why
    assert "Cat hit Bull (only 1–20 counts) — re-throw" in why

    _play(g, [S(5), S(6), S(7)])
    assert g.is_over and g.claimed == [5, 6, 7]


def test_collision_first_wins_later_seat_rethrows():
    g = KillerClaim(["Ann", "Bob", "Cat"])
    _play(g, [S(14), S(14), S(9)])
    assert not g.is_over
    assert g.rounds == 2
    assert g.claimed == [14, None, 9]
    assert g.in_play == [1]
    assert g.cur == 1
    assert g.darts_per_visit == 1
    assert g.rethrow_reason == "Bob hit 14 (already Ann’s) — re-throw"

    g.apply_throw(S(3))
    assert g.is_over
    assert g.claimed == [14, 3, 9]
    assert g.handover_patch() == {"numbers": [14, 3, 9]}


def test_live_correction_frees_sector_via_replay():
    """preview_state deep-copies committed state and replays held darts in order —
    correcting Alice S14→S9 frees 14 so Bob’s S14 claims."""
    # First attempt (held): Alice S14, Bob S14 → Bob collides
    held_wrong = [S(14), S(14)]
    g = KillerClaim(["Alice", "Bob", "Cat"])
    _play(g, held_wrong)
    assert g.claimed == [14, None, None]

    # Corrected held replay from the same committed start
    g2 = KillerClaim(["Alice", "Bob", "Cat"])
    _play(g2, [S(9), S(14)])
    assert g2.claimed == [9, 14, None]
    g2.apply_throw(S(2))
    assert g2.is_over and g2.claimed == [9, 14, 2]
