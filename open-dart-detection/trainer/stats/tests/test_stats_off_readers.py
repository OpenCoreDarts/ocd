"""Mixed match501 (tracked=1 + config.stats_off): readers skip OFF seats.

ON seat still feeds player / recent / practice / averages / big scores / career.
OFF seat does not. A full-OFF row (tracked=0) stays hidden by store.games().
"""
from trainer.stats.big_scores import big_scores
from trainer.stats.player import build_player_stats
from trainer.stats.practice import last7, practice_block
from trainer.stats import practice as P
from trainer.stats.recent import recent_games, x01_average
from trainer.stats.recap import build_recap, _career_metrics
from trainer.stats.store import StatsStore
from trainer.stats.window import collect

NOW = 1_800_000_000.0
DAY = 86400.0
T180 = ("T20", "T20", "T20")


def setup_function():
    P._cache.clear()
    P._diag_seen.clear()


def _visit(store, run, rnd, scores, thrower, ts, leg=1):
    for i, sc in enumerate(scores):
        store.add_throw(
            run, rnd, i + 1, ts + i, sc, int(sc[1:]),
            {"T": "triple", "D": "double", "S": "single"}[sc[0]],
            0.0, 103.0, None, "model", False, False,
            {"thrower": thrower, "leg": leg, "at_double": False},
        )


def _mixed_match501(store, run="m-mixed", *, ann_off=False, bob_off=True, ts=NOW - DAY):
    """One tracked match501 row with mixed stats_off; both seats throw a 180."""
    players = ["ann", "bob"]
    stats_off = [ann_off, bob_off]
    cfg = {"players": players, "start": 501, "double_out": True, "stats_off": stats_off}
    store.new_game(run, "match501", cfg, "ann", "rig", ts - 60, tracked=True)
    _visit(store, run, 1, T180, "ann", ts - 50, leg=1)
    _visit(store, run, 1, T180, "bob", ts - 40, leg=1)
    store.finish_game(run, ts, 2.0, "higher_better", {
        "game": "match501", "players": players, "legs": [1, 0],
        "winner": "ann", "match_avg": [60.0, 55.0],
        "three_dart_avg": [60.0, 55.0],
    })
    return cfg


def _full_off_match501(store, run="m-off", ts=NOW - DAY / 2):
    players = ["ann", "bob"]
    cfg = {"players": players, "start": 501, "stats_off": [True, True]}
    store.new_game(run, "match501", cfg, "ann", "rig", ts - 60, tracked=False)
    _visit(store, run, 1, T180, "ann", ts - 50)
    _visit(store, run, 1, T180, "bob", ts - 40)
    store.finish_game(run, ts, 2.0, "higher_better", {
        "game": "match501", "players": players, "legs": [1, 0], "winner": "ann",
        "match_avg": [60.0, 55.0],
    })


def test_player_and_window_skip_stats_off_seat(tmp_path):
    s = StatsStore(str(tmp_path))
    _mixed_match501(s)
    assert len(collect(s, "ann")) >= 1
    assert collect(s, "bob") == []
    page_ann = build_player_stats(s, "ann", "match501:501_do", 10)
    assert page_ann["window"]["career"] >= 1
    page_bob = build_player_stats(s, "bob", None, 10)
    assert page_bob["modes"] == []
    assert page_bob["window"]["career"] == 0


def test_recent_and_x01_average_skip_stats_off_seat(tmp_path):
    s = StatsStore(str(tmp_path))
    _mixed_match501(s)
    games = s.games()
    assert [e["mode"] for e in recent_games(games, "ann")] == ["match501"]
    assert recent_games(games, "bob") == []
    avg_ann, n_ann = x01_average(games, "ann")
    assert n_ann == 1 and avg_ann == 60.0
    assert x01_average(games, "bob") == (None, 0)


def test_practice_skips_stats_off_seat(tmp_path):
    s = StatsStore(str(tmp_path))
    _mixed_match501(s)
    week_ann = {w["label"]: w["n"] for w in last7(s.games(), "ann", NOW)}
    assert week_ann["Match"] == 1
    week_bob = {w["label"]: w["n"] for w in last7(s.games(), "bob", NOW)}
    assert week_bob["Match"] == 0
    assert practice_block(s, "ann", now=NOW) is not None
    assert practice_block(s, "bob", now=NOW) is None


def test_big_scores_skip_stats_off_seat(tmp_path):
    s = StatsStore(str(tmp_path))
    _mixed_match501(s)
    rows = {r["player"]: (r["n180"], r["n140"]) for r in big_scores(s)}
    assert rows.get("ann") == (1, 1)
    assert "bob" not in rows


def test_recap_career_skips_stats_off_seat(tmp_path):
    """OFF seat still gets a this-game recap block; career must not keep the match.

    Covers the row-owner-is-OFF case: without a seat filter, `_career_metrics`
    would credit ann because games.player == ann on the shared row.
    """
    s = StatsStore(str(tmp_path))
    _mixed_match501(s, run="m1", ann_off=True, bob_off=False, ts=NOW - 2 * DAY)
    _mixed_match501(s, run="m2", ann_off=True, bob_off=False, ts=NOW - DAY)
    body = build_recap(s, "m2")
    assert set(body["by_player"]) == {"ann", "bob"}
    assert body["by_player"]["ann"]["career"]["n_games"] == 0
    assert _career_metrics(s, "ann", "match501", set())["n_games"] == 0
    # Bob is ON but not the row owner — pre-existing career path still finds 0 here;
    # window/player/recent cover his ON aggregates.
    assert body["stats_off"] == [True, False]


def test_full_off_tracked_zero_appears_in_neither(tmp_path):
    s = StatsStore(str(tmp_path))
    _full_off_match501(s)
    assert s.games() == []
    assert collect(s, "ann") == [] and collect(s, "bob") == []
    assert recent_games(s.games(), "ann") == []
    assert recent_games(s.games(), "bob") == []
    assert practice_block(s, "ann", now=NOW) is None
    assert practice_block(s, "bob", now=NOW) is None
    assert big_scores(s) == []
