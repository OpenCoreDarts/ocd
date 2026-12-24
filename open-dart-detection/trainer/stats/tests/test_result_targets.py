"""The Targets block on the result of a target drill: this game's targets the
player has enough darts at, weakest first, from the player's own newest games on this board."""
import math

from calibration import board_model as bm
from trainer.stats import recap
from trainer.stats.player import build_player_stats
from trainer.stats.result_targets import RESULT_GAMES, RESULT_ROWS
from trainer.stats.store import StatsStore


def _xy(number, r):
    a = math.radians(90.0 - 18.0 * bm.SECTOR_ORDER.index(number))
    return r * math.cos(a), r * math.sin(a)


def _game(s, run, doubles, player="ann", ts=1000.0, mode="bobs_27", config=None, finish=True,
          thrower=None, new=True):
    """`doubles`: {number: (hits, misses)}; a miss lies 6 mm outside the double."""
    if new:
        s.new_game(run, mode, config or {}, player, "rig", ts)
    i = 0
    for number, (hits, misses) in doubles.items():
        for k in range(hits + misses):
            hit = k < hits
            x, y = _xy(number, 166.0 if hit else 176.0)
            ctx = {"target": number, "target_ring": "double"}
            if thrower:
                ctx["thrower"] = thrower
            s.add_throw(run_id=run, round_idx=1 + i // 3, dart_in_visit=1 + i % 3, captured_ts=ts + i,
                        score="D%d" % number if hit else "MISS", sector=number if hit else None,
                        ring="double" if hit else "miss", x_mm=x, y_mm=y, proposed_mm={"x": x, "y": y},
                        source="model", corrected=False, late_add=False, context=ctx)
            i += 1
    if finish:
        s.finish_game(run, ts + 500.0, 27.0, "higher_better", {})


def _targets(s, run="r9", player="ann"):
    return recap.build_recap(s, run)["by_player"][player]["targets"]


def test_a_drill_result_names_this_games_weakest_targets_with_their_counts(tmp_path):
    s = StatsStore(str(tmp_path))
    for g in range(4):
        _game(s, "r%d" % g, {16: (1, 2), 8: (0, 3), 20: (2, 1), 5: (1, 2)}, ts=1000.0 * (g + 1))
    _game(s, "r9", {16: (1, 2), 8: (0, 3), 20: (3, 0), 5: (0, 3)}, ts=9000.0)
    got = _targets(s)
    assert got["key"] == "bobs_27" and got["games"] == 5
    assert [r["target"] for r in got["rows"]] == ["D8", "D5", "D16"]          # 0 %, 27 %, 33 %
    assert got["rows"][0] == {
        "target": "D8",
        "hit": {"v": "0%", "sub": "0/15", "tone": None},
        "miss": {"v": "6.0 mm", "sub": "15 measured", "tone": None},
        "go": {"v": "in 0% · out 100% · wrong 0%", "sub": "of 15", "tone": None}}
    assert got["rows"][1]["miss"] == {"v": "6.0 mm", "sub": "11 measured", "tone": None}
    assert len(got["rows"]) == RESULT_ROWS == 3
    assert got["caption"] == "Weakest first, from your last 5 games of this drill, this one included."
    assert "—" not in got["caption"]


def test_the_key_is_one_the_stats_page_knows(tmp_path):
    s = StatsStore(str(tmp_path))
    cfg = {"variant": "doubles"}
    for g in range(5):
        _game(s, "r%d" % g, {16: (1, 2)}, ts=1000.0 * (g + 1), mode="around_the_clock", config=cfg)
    _game(s, "r9", {16: (1, 2)}, ts=9000.0, mode="around_the_clock", config=cfg)
    got = _targets(s)
    assert got["key"] == "around_the_clock:doubles"
    assert got["key"] in [m["key"] for m in build_player_stats(s, "ann", None, 10)["modes"]]


def test_without_ten_darts_at_any_target_of_this_game_there_is_no_block(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s, "r0", {16: (1, 2), 8: (0, 3)}, ts=1000.0)
    _game(s, "r9", {16: (1, 2), 8: (0, 3)}, ts=9000.0)
    assert _targets(s) is None


def test_a_target_not_thrown_at_in_this_game_is_not_brought_up(tmp_path):
    s = StatsStore(str(tmp_path))
    for g in range(5):
        _game(s, "r%d" % g, {8: (0, 3), 16: (1, 2)}, ts=1000.0 * (g + 1))
    _game(s, "r9", {16: (1, 2)}, ts=9000.0)
    assert [r["target"] for r in _targets(s)["rows"]] == ["D16"]


def test_a_thin_mm_figure_is_a_dash_with_its_count(tmp_path):
    s = StatsStore(str(tmp_path))
    for g in range(3):
        _game(s, "r%d" % g, {20: (2, 1)}, ts=1000.0 * (g + 1))
    _game(s, "r9", {20: (2, 1)}, ts=9000.0)
    row = _targets(s)["rows"][0]
    assert row["hit"] == {"v": "67%", "sub": "8/12", "tone": None}
    assert row["miss"] == {"v": None, "sub": "4 measured", "tone": None}
    assert row["go"]["v"] is None


def test_only_the_newest_games_are_read(tmp_path):
    s = StatsStore(str(tmp_path))
    for g in range(RESULT_GAMES + 10):
        _game(s, "r%02d" % g, {16: (0, 3) if g < 10 else (3, 0)}, ts=1000.0 * (g + 1))
    _game(s, "r9", {16: (3, 0)}, ts=900000.0)
    got = _targets(s)
    assert got["games"] == RESULT_GAMES == 20
    assert got["rows"][0]["hit"] == {"v": "100%", "sub": "60/60", "tone": None}


def test_the_unnamed_player_an_unfinished_game_and_another_mode_have_no_block(tmp_path):
    s = StatsStore(str(tmp_path))
    for g in range(5):
        _game(s, "p%d" % g, {16: (1, 2)}, player="player", ts=1000.0 * (g + 1))
    assert _targets(s, "p4", "player") is None
    for g in range(5):
        _game(s, "r%d" % g, {16: (1, 2)}, ts=20000.0 + 1000.0 * g)
    assert _targets(s, "r4") is not None
    _game(s, "open", {16: (1, 2)}, ts=90000.0, finish=False)
    assert _targets(s, "open") is None
    _game(s, "x", {16: (1, 2)}, ts=95000.0, mode="x01", config={"start": 501})
    assert _targets(s, "x") is None


def test_a_shared_game_gives_each_player_only_their_own_darts(tmp_path):
    s = StatsStore(str(tmp_path))
    for g in range(5):
        run = "m%d" % g
        _game(s, run, {16: (0, 3)}, ts=1000.0 * (g + 1), thrower="Ann", finish=False,
              config={"players": ["Ann", "Bob"]})
        _game(s, run, {16: (3, 0)}, ts=1000.0 * (g + 1) + 100, thrower="Bob", new=False)
    body = recap.build_recap(s, "m4")["by_player"]
    assert body["ann"]["targets"]["rows"][0]["hit"] == {"v": "0%", "sub": "0/15", "tone": None}
    assert body["bob"]["targets"]["rows"][0]["hit"] == {"v": "100%", "sub": "15/15", "tone": None}


def test_the_hosted_pages_part_of_the_recap_does_not_carry_the_block(tmp_path):
    """The hosted page never shows it and its replies are capped (recap_part)."""
    s = StatsStore(str(tmp_path))
    for g in range(5):
        _game(s, "r%d" % g, {16: (1, 2)}, ts=1000.0 * (g + 1))
    body = recap.build_recap(s, "r4")
    assert body["by_player"]["ann"]["targets"] is not None
    assert "targets" not in recap.recap_part(body, "stats", None)["by_player"]["ann"]


def test_a_weakest_double_offers_its_practice_and_nothing_else_does(tmp_path):
    """The weakest row, when it is a double, gets the drill — Checkout
    Routes on that double alone. The bull and the numbers of an any-ring game have no such game."""
    from trainer.stats.diagnosis import double_drill
    s = StatsStore(str(tmp_path))
    for g in range(4):
        _game(s, "r%d" % g, {16: (1, 2), 8: (0, 3), 20: (2, 1)}, ts=1000.0 * (g + 1))
    _game(s, "r9", {16: (1, 2), 8: (0, 3), 20: (3, 0)}, ts=9000.0)
    assert _targets(s)["drill"] == {"mode": "checkout_routes", "label": "Practise D8",
                                    "config": {"routes": "D8,D8,D8", "rounds": 10}}
    assert [double_drill(x) for x in ("Bull", "8", "T20", "D21", "D0", "", None)] == [None] * 7
    drill = double_drill("D20")
    assert drill is not None
    assert drill["label"] == "Practise D20"


def test_a_treble20_result_shows_its_treble_and_offers_no_double_drill(tmp_path):
    s = StatsStore(str(tmp_path))
    s.new_game("t1", "treble20", {}, "ann", "rig", 1000.0)
    for i in range(30):
        hit = i < 3
        x, y = _xy(20 if hit else 1, 103.0)
        s.add_throw(run_id="t1", round_idx=1 + i // 3, dart_in_visit=1 + i % 3, captured_ts=1000.0 + i,
                    score="T20" if hit else "T1", sector=20 if hit else 1, ring="triple",
                    x_mm=x, y_mm=y, proposed_mm={"x": x, "y": y}, source="model", corrected=False,
                    late_add=False, context={"target": 20, "target_ring": "triple"})
    s.finish_game("t1", 1500.0, 3.0, "higher_better", {})
    block = _targets(s, run="t1")
    assert [r["target"] for r in block["rows"]] == ["T20"]
    assert block["rows"][0]["hit"]["sub"] == "3/30" and block["drill"] is None
