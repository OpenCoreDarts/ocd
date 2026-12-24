from trainer.games.base import Throw
from trainer.games.shanghai import Shanghai
from trainer.games.registry import make_game, modes


def test_only_target_number_scores():
    g = Shanghai.init({"rounds": 7})
    assert g.current_target == 1
    g.apply_throw(Throw("S5", 5, "single"))   # not the target -> 0
    assert g.state()["score"] == 0
    g.apply_throw(Throw("T1", 1, "triple"))   # 3 x 1 = 3
    assert g.state()["score"] == 3


def test_shanghai_instant_win():
    g = Shanghai.init({"rounds": 7})
    g.apply_throw(Throw("S1", 1, "single"))   # 1
    g.apply_throw(Throw("D1", 1, "double"))   # 2
    evs = g.apply_throw(Throw("T1", 1, "triple"))  # 3 -> S+D+T => shanghai win
    assert g.is_over and g.state()["shanghai"] and g.state()["score"] == 6
    over = [e for e in evs if e.type == "game_over"]
    assert over and over[0].payload["shanghai"]
    # `won` is x01's checkout marker, reused so MultiPlayer can end the MATCH on it; `darts` is
    # what the shanghai_hit board ranks by.
    assert over[0].payload["won"] is True and over[0].payload["darts"] == 3


def test_shanghai_ends_the_match_even_from_behind_on_points():
    """Standard rule (darts.org / DartCounter): a Shanghai wins instantly, "it doesn't matter if
    they're behind on points". Without this the opponent played on and out-accumulated the
    truncated total, so hitting the Shanghai LOST you the game (measured: 6 vs 252)."""
    from trainer.games.multiplayer import MultiPlayer
    g = MultiPlayer("shanghai", ["Bob", "Ann"], {"rounds": 7})
    for _ in range(3):                                    # Bob opens with 3 x T1 = 9
        g.apply_throw(Throw("T1", 1, "triple"))
    g.new_visit()
    assert g.current_player == "Ann"
    for ring in ("single", "double", "triple"):           # Ann shanghais round 1 for 6
        g.apply_throw(Throw("%s1" % ring[0].upper(), 1, ring))
    assert g.is_over                                      # the MATCH ends here
    rows = g.standings()
    assert rows[0]["player"] == "Ann" and rows[0]["rank"] == 1
    assert rows[0]["metric"] == 6.0 and rows[1]["metric"] == 9.0   # she won with FEWER points
    assert g.state()["winner"] == "Ann"


def test_a_played_out_multiplayer_shanghai_still_compares_totals():
    from trainer.games.multiplayer import MultiPlayer
    g = MultiPlayer("shanghai", ["Ann", "Bob"], {"rounds": 2})
    for _ in range(12):                                   # nobody shanghais; 2 rounds each
        if g.is_over:
            break
        i = g.cur
        n = g.games[i].current_target
        for _ in range(3):
            if not g.games[i].is_over:
                g.apply_throw(Throw("T%d" % n, n, "triple") if i == 0
                              else Throw("MISS", 0, "miss"))
        g.new_visit()
    assert g.is_over and not g.games[0].state()["shanghai"]
    rows = g.standings()
    assert rows[0]["player"] == "Ann" and rows[0]["metric"] == 27.0   # 9x1 + 9x2


def test_rounds_advance_and_finish():
    g = Shanghai.init({"rounds": 2})
    for _ in range(3):
        g.apply_throw(Throw("MISS", 0, "miss"))   # round 1, no score
    assert g.current_target == 2 and not g.is_over
    g.apply_throw(Throw("D2", 2, "double"))        # 4
    g.apply_throw(Throw("MISS", 0, "miss"))
    evs = g.apply_throw(Throw("MISS", 0, "miss"))
    assert g.is_over and g.state()["score"] == 4 and not g.state()["shanghai"]
    assert any(e.type == "game_over" for e in evs)


def test_registry():
    assert set(modes()) == {"count_up", "around_the_clock", "bobs_27", "shanghai", "x01",
                            "hs3", "treble20", "group_builder", "jdc", "checkout", "match501",
                            "around_the_world", "checkout_routes", "bermuda", "cricket",
                            "treble20_until", "finishing50",
                            "gotcha", "killer", "tictactoe", "golf", "pin_sniper",
                            "beat_score", "scram", "party501"}
    assert make_game("count_up", {"rounds": 3}).name == "count_up"
    import pytest
    with pytest.raises(KeyError):
        make_game("nope")


def test_score_update_carries_hit_verdict():
    """Batch review renders ✓/✗ from the per-dart hit — a dart on the round number (any ring) hits."""
    from trainer.games.base import Throw
    from trainer.games.shanghai import Shanghai
    g = Shanghai.init({})                                     # round 1 -> target number 1
    on = g.apply_throw(Throw("S1", 1, "single"))[0].payload
    off = g.apply_throw(Throw("S20", 20, "single"))[0].payload
    assert on["hit"] is True and off["hit"] is False
