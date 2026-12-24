"""Renaming is an alias, not a migration: stats.db keeps a renamed player's
rows under their old name, and the result reads them as the player's own through `aliases` (old name
-> current name, trainer.bindings) — at no extra SQL. Without aliases the result is exactly as
before (the golden in test_recap_cost.py holds it)."""
from trainer.stats.recap import aliased, build_recap
from trainer.stats.store import StatsStore


def _store(tmp_path, rows):
    s = StatsStore(str(tmp_path))
    for i, (run, player, metric, ctx) in enumerate(rows):
        s.new_game(run, "count_up", {}, player, "rig", 1000.0 + i * 10)
        for k in range(3):
            s.add_throw(run, 1, k + 1, 1000.0 + i * 10 + k, "S20", 20, "single", 0.0, 100.0, None, "manual",
                        False, False, ctx)
        s.finish_game(run_id=run, ended_ts=1005.0 + i * 10, metric=metric, metric_kind="higher_better",
                      summary={})
    return s


HIST = [("o1", "alex", 40.0, {}), ("o2", "alex", 50.0, {}), ("o3", "alex", 45.0, {}), ("n1", "max", 60.0, {})]


def test_an_old_names_games_are_the_players_history_after_a_rename(tmp_path):
    s = _store(tmp_path, HIST)
    alone = build_recap(s, "n1")["by_player"]["max"]
    assert alone["career"]["n_games"] == 0 and alone["strong"] is None        # the split a rename would make
    mine = build_recap(s, "n1", aliases={"alex": "max"})["by_player"]["max"]
    assert mine["career"]["n_games"] == 3 and mine["career"]["value"] == 45.0
    assert mine["strong"]["text"] == "Personal best (score 60, before 50)"


def test_stats_db_keeps_the_rows_as_written(tmp_path):
    s = _store(tmp_path, HIST)
    build_recap(s, "n1", aliases={"alex": "max"})
    assert [g["player"] for g in s.games()] == ["alex", "alex", "alex", "max"]
    view = aliased(s, {"alex": "max"})
    assert [g["player"] for g in view.games()] == ["max"] * 4
    assert aliased(s, {}) is s                                              # no aliases: the store itself


def test_a_match_darts_thrower_reads_as_the_current_name(tmp_path):
    s = _store(tmp_path, [("m1", "ann", 0.0, {"thrower": "Alex"})])
    view = aliased(s, {"alex": "max"})
    assert {t["context"]["thrower"] for t in view.throws("m1")} == {"max"}
    assert {t["context"]["thrower"] for t in s.throws("m1")} == {"Alex"}


def test_aliases_cost_no_extra_statement(tmp_path):
    s = _store(tmp_path, HIST)
    conn = s._conn_for_tests() if hasattr(s, "_conn_for_tests") else s._db
    seen: list[str] = []
    conn.set_trace_callback(seen.append)
    build_recap(s, "n1")
    plain = len(seen)
    seen.clear()
    build_recap(s, "n1", aliases={"alex": "max"})
    conn.set_trace_callback(None)
    assert len(seen) <= plain
