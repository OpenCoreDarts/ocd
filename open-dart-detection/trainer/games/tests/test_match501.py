from trainer.games.base import Throw
from trainer.games.multiplayer import MultiPlayer
from trainer.games.registry import make_game
from trainer.games.x01 import X01


def _mp(config):
    g = make_game("match501", config)
    assert isinstance(g, MultiPlayer)
    return g


def _x01(g: MultiPlayer, i: int) -> X01:
    sub = g.games[i]
    assert isinstance(sub, X01)
    return sub


def _t(score, sector, ring):
    return Throw(score, sector, ring)


def _miss():
    return Throw("MISS", 0, "miss")


def _checkout_from(g, n):
    """Take the current player from n down to 0 on a double (assumes n even, <=40 via Dn/2)."""
    # simple path for small n: use T20s then a double
    pass


def test_alternates_every_three_darts():
    g = _mp({"players": ["A", "B"], "legs_to_win": 1})
    assert g.current_player == "A"
    for _ in range(3):
        g.apply_throw(_miss())
    assert g.current_player == "B"          # switched after 3 darts
    for _ in range(3):
        g.apply_throw(_miss())
    assert g.current_player == "A"


def test_leg_and_match_win_and_result():
    g = _mp({"players": ["A", "B"], "legs_to_win": 2, "start": 120})
    # A: 120 -> T20(60)=60 -> T20(60)=0? that's not a double. Need to finish on a double.
    # A visit: T20 (120->60), T20 (60->0 not double => bust, revert to 120), miss
    g.apply_throw(_t("T20", 20, "triple"))   # 60
    g.apply_throw(_t("T20", 20, "triple"))   # bust (0 not double) -> 120
    g.apply_throw(_miss())                    # end visit -> B
    assert g.current_player == "B" and _x01(g, 0).score == 120
    # B: 120 -> 20,20,D40? no. Do: S20(100), S20(80), S20(60) -> still B's 3 -> back to A
    for s in ("S20", "S20", "S20"):
        g.apply_throw(_t(s, 20, "single"))
    assert g.current_player == "A"
    # A finishes: 120 = T20(60)->60, S20(40)->40, D20(0 on double) -> leg A
    g.apply_throw(_t("T20", 20, "triple"))
    g.apply_throw(_t("S20", 20, "single"))
    evs = g.apply_throw(_t("D20", 20, "double"))
    assert g.legs == [1, 0] and not g.is_over
    assert any(e.type == "leg_complete" for e in evs)
    # leg 2 starter alternates to B; let A win again quickly. Walk B's turn (misses), then A finishes.
    assert g.current_player == "B"
    for _ in range(3):
        g.apply_throw(_miss())
    g.apply_throw(_t("T20", 20, "triple"))   # A 120->60
    g.apply_throw(_t("S20", 20, "single"))   # 60->40
    evs = g.apply_throw(_t("D20", 20, "double"))   # 40->0 => A wins match 2-0
    assert g.is_over and g.result == ("A", "B") and g.legs == [2, 0]
    assert any(e.type == "game_over" for e in evs)


def test_state_exposes_per_player_three_dart_avg():
    """2-player cards need each thrower's Ø, not one shared remaining."""
    g = _mp({"players": ["A", "B"], "legs_to_win": 2, "start": 501})
    g.apply_throw(_t("T20", 20, "triple"))
    s = g.state()
    assert s["remaining"] == [441, 501]
    assert s["darts"] == [1, 0]
    assert s["three_dart_avg"] == [180.0, 0.0]
    assert s["start"] == 501 and s["out"] == "double"


# ---- a round per player  ----

def _visit(g, n=3):
    for _ in range(n):
        g.apply_throw(_miss())


def test_rounds_start_at_one_for_both():
    g = _mp({"players": ["A", "B"], "legs_to_win": 1})
    assert g.state()["seat_rounds"] == [1, 1]


def test_the_player_whose_turn_it_is_moves_on_at_once():
    g = _mp({"players": ["A", "B"], "legs_to_win": 1})
    _visit(g)                                    # A's round 1 done, B to throw
    assert g.state()["seat_rounds"] == [1, 1]
    _visit(g)                                    # B's round 1 done, A to throw round 2
    assert g.state()["seat_rounds"] == [2, 1], "A starts round 2 now, not after B has thrown it"
    _visit(g)                                    # A threw round 2, B to throw
    assert g.state()["seat_rounds"] == [2, 2]


def test_a_short_bust_is_one_visit_not_a_third_of_one():
    # darts / 3 got this wrong: a bust on dart 1 ends the visit with ONE dart thrown.
    g = _mp({"players": ["A", "B"], "legs_to_win": 1, "start": 40})
    g.apply_throw(_t("T20", 20, "triple"))      # 40 - 60 < 0: bust on dart 1
    g.commit_visit_end()                        # the pull passes the turn
    assert g.current_player == "B"
    _visit(g)                                    # B's round 1
    assert g.state()["seat_rounds"] == [2, 1], g.state()["seat_rounds"]


def test_rounds_restart_with_the_next_leg():
    g = _mp({"players": ["A", "B"], "legs_to_win": 2, "start": 40})
    g.apply_throw(_t("D20", 20, "double"))      # A checks out 40 in one dart: leg 1 to A
    assert g.legs == [1, 0]
    assert g.state()["seat_rounds"] == [1, 1]


def test_state_exposes_per_player_first9():
    g = _mp({"players": ["A", "B"], "legs_to_win": 2, "start": 501})
    for _ in range(3):
        for _ in range(3):
            g.apply_throw(_t("S20", 20, "single"))   # A: 60 a visit
        for _ in range(3):
            g.apply_throw(_t("S1", 1, "single"))     # B: 3 a visit
    assert g.state()["first9"] == [60.0, 3.0]


# ---- this leg and the whole match, both  ----

def _leg_a_wins_in_nine(g):
    """A: 60, 60, 60, ... until a checkout; B scores 3 a visit. Start 170 keeps it short."""
    seq = []
    for _ in range(2):
        seq += [("A", "S20", 20, "single")] * 3 + [("B", "S1", 1, "single")] * 3
    seq += [("A", "S20", 20, "single"), ("A", "S10", 10, "single"), ("A", "D10", 10, "double")]
    for _who, s, n, ring in seq:
        g.apply_throw(_t(s, n, ring))


def test_match_numbers_are_absent_in_leg_one():
    g = _mp({"players": ["A", "B"], "legs_to_win": 2, "start": 170})
    g.apply_throw(_t("S20", 20, "single"))
    s = g.state()
    assert s["match_avg"] is None and s["match_first9"] is None


def test_after_a_leg_the_match_numbers_pool_every_leg():
    g = _mp({"players": ["A", "B"], "legs_to_win": 2, "start": 170})
    _leg_a_wins_in_nine(g)                         # A: 170 in 9 darts; B: 6 in 6 darts
    assert g.legs == [1, 0]
    # leg 2: B starts; B scores 3, then A scores 60
    for _ in range(3):
        g.apply_throw(_t("S1", 1, "single"))
    for _ in range(3):
        g.apply_throw(_t("S20", 20, "single"))
    s = g.state()
    assert s["three_dart_avg"][0] == 60.0          # this leg
    assert s["match_avg"][0] == round(230 / 12 * 3, 1)           # 170 + 60 in 12 darts
    assert s["match_avg"][1] == round(9 / 9 * 3, 1)              # 6 + 3 in 9 darts
    assert s["match_first9"][0] == round((170 + 60) / 12 * 3, 1)  # leg 1's 9 + leg 2's 3


def test_state_says_who_started_the_leg():
    """The hub replays with this engine and has no trainer status view: the starter rides in the
    state so ocdarts.com's match card can show the dot."""
    g = _mp({"players": ["A", "B"], "legs_to_win": 2, "start": 170, "leg_starter": 1})
    assert g.state()["leg_starter"] == 1
