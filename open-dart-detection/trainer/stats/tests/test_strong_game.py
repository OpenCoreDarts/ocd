"""A strong game: a 180, a checkout of 100 or more, or a personal best — the fact
the result screen's "Keep this one: save your Player ID" card rests on. The recap block carries it
as `strong`; the board's own darts decide it, never the internet."""
from trainer.stats import recap
from trainer.stats.store import StatsStore

_X01 = {"start": 501, "double_out": True}


def _game(s, run, throws, *, mode="x01", player="ann", config=None, metric=0.0,
          kind="lower_better", summary=None, ts=1000.0, finish=True):
    s.new_game(run, mode, dict(config or _X01), player, "rig", ts)
    for i, (score, ring, ctx) in enumerate(throws, 1):
        s.add_throw(run_id=run, round_idx=1 + (i - 1) // 3, dart_in_visit=1 + (i - 1) % 3,
                    captured_ts=ts + i, score=score, sector=20, ring=ring, x_mm=0.0, y_mm=103.0,
                    proposed_mm=None, source="model", corrected=False, late_add=False,
                    context=ctx or {})
    if finish:
        s.finish_game(run, ts + 500, metric, kind, summary or {"game": mode})


def _strong(s, run, player="ann"):
    return recap.build_recap(s, run)["by_player"][player]["strong"]


def test_a_180_in_an_x01_game_is_a_strong_game(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s, "r1", [("T20", "triple", None)] * 3)
    st = _strong(s, "r1")
    assert st == {"kinds": ["180"], "text": "180"}


def test_a_checkout_of_100_or_more_is_strong_and_99_is_not(tmp_path):
    s = StatsStore(str(tmp_path))
    won = {"at_double": True, "won": True}
    _game(s, "r170", [("T20", "triple", None), ("T20", "triple", None), ("BULL", "bull", won)],
          config={"start": 170, "double_out": True})
    assert _strong(s, "r170") == {"kinds": ["checkout"], "text": "170 checkout"}
    _game(s, "r99", [("T19", "triple", None), ("S10", "single", None), ("D16", "double", won)],
          config={"start": 99, "double_out": True}, ts=3000.0)
    assert _strong(s, "r99") is None


def test_a_busted_180_is_no_180(tmp_path):
    s = StatsStore(str(tmp_path))
    bust = {"bust": True}
    _game(s, "r1", [("T20", "triple", bust)] * 3)
    assert _strong(s, "r1") is None


def test_a_180_outside_x01_is_not_said(tmp_path):
    """Count-Up has visits too, but the board's own 180 rule is an x01 rule."""
    s = StatsStore(str(tmp_path))
    _game(s, "r1", [("T20", "triple", None)] * 3, mode="count_up", metric=180.0,
          kind="higher_better", config={"rounds": 1})
    assert _strong(s, "r1") is None


def _count_ups(s, metrics):
    for i, m in enumerate(metrics):
        _game(s, "cu%d" % i, [("S20", "single", None)], mode="count_up", metric=m,
              kind="higher_better", config={"rounds": 1}, ts=1000.0 + 1000 * i)


def test_a_personal_best_beats_every_earlier_game_of_that_mode(tmp_path):
    s = StatsStore(str(tmp_path))
    _count_ups(s, [60.0, 80.0, 70.0, 95.0])
    st = _strong(s, "cu3")
    assert st["kinds"] == ["best"]
    assert st["text"] == "Personal best (score 95, before 80)"


def test_equal_to_the_best_is_no_best_and_neither_is_a_worse_game(tmp_path):
    s = StatsStore(str(tmp_path))
    _count_ups(s, [60.0, 80.0, 70.0, 80.0, 40.0])
    assert _strong(s, "cu3") is None
    assert _strong(s, "cu4") is None


def test_a_best_needs_three_earlier_games_to_beat(tmp_path):
    s = StatsStore(str(tmp_path))
    _count_ups(s, [60.0, 80.0, 95.0])
    assert _strong(s, "cu2") is None


def test_lower_is_better_where_the_game_says_so(tmp_path):
    s = StatsStore(str(tmp_path))
    for i, m in enumerate([70.0, 60.0, 65.0, 55.0]):
        _game(s, "atc%d" % i, [("S1", "single", None)], mode="around_the_clock", metric=m,
              kind="lower_better", config={"variant": "any"}, ts=1000.0 + 1000 * i)
    st = _strong(s, "atc3")
    assert st["kinds"] == ["best"] and "before 60" in st["text"]


def test_another_variant_is_not_the_game_to_beat(tmp_path):
    """Like with like, the same rule as the result's "Your usual": a doubles Clock is another game."""
    s = StatsStore(str(tmp_path))
    for i, (m, v) in enumerate([(40.0, "doubles"), (41.0, "doubles"), (42.0, "doubles"), (60.0, "any")]):
        _game(s, "atc%d" % i, [("S1", "single", None)], mode="around_the_clock", metric=m,
              kind="lower_better", config={"variant": v}, ts=1000.0 + 1000 * i)
    assert _strong(s, "atc3") is None


def test_the_unnamed_player_and_a_player_with_stats_off_get_nothing(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s, "r1", [("T20", "triple", None)] * 3, player="player")
    assert _strong(s, "r1", "player") is None
    _game(s, "r2", [("T20", "triple", None)] * 3, ts=5000.0,
          config={**_X01, "players": ["ann"], "stats_off": [True]})
    blk = recap.build_recap(s, "r2")["by_player"].get("ann")
    assert blk is None or blk["strong"] is None


def _x01_avg(s, run, avg, start=501, double_out=True, ts=1000.0):
    _game(s, run, [("S20", "single", None)], config={"start": start, "double_out": double_out},
          summary={"game": "x01", "three_dart_avg": avg}, ts=ts)


def test_an_x01_best_is_the_3_dart_average_against_the_same_start_and_out(tmp_path):
    s = StatsStore(str(tmp_path))
    for i, a in enumerate([40.0, 45.0, 42.0]):
        _x01_avg(s, "a%d" % i, a, ts=1000.0 + 1000 * i)
    _x01_avg(s, "hi170", 90.0, start=170, double_out=False, ts=9000.0)   # another game: not beaten
    _x01_avg(s, "new", 50.0, ts=20000.0)
    st = _strong(s, "new")
    assert st["kinds"] == ["best"] and st["text"] == "Personal best (3-dart avg 50, before 45)"


def test_a_run_several_players_share_is_no_ones_personal_best(tmp_path):
    """One row for every player (Cricket, the 501 match): its number is the winner's, so neither
    player is told it is their best. Decided by the run, not by a list of mode names."""
    s = StatsStore(str(tmp_path))
    _count_ups(s, [10.0, 12.0, 11.0])                      # ann's own earlier games
    s.new_game("shared", "count_up", {"rounds": 1, "players": ["ann", "bob"]}, "ann", "rig", 9000.0)
    for i, who in enumerate(("ann", "bob"), 1):
        s.add_throw(run_id="shared", round_idx=1, dart_in_visit=1, captured_ts=9000.0 + i, score="T20",
                    sector=20, ring="triple", x_mm=0.0, y_mm=103.0, proposed_mm=None, source="model",
                    corrected=False, late_add=False, context={"thrower": who})
    s.finish_game("shared", 9500.0, 99.0, "higher_better", {"game": "count_up"})
    by = recap.build_recap(s, "shared")["by_player"]
    assert set(by) == {"ann", "bob"}
    assert by["ann"]["strong"] is None and by["bob"]["strong"] is None
