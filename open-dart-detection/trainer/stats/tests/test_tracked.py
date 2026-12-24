"""games.tracked: Stats OFF games stay in the db (resume + recap) but drop out of
averages / recent / player lists. Additive migration; readers filter by default."""
import sqlite3

from trainer.stats.store import StatsStore


def _game(s, rid="r-1", player="ann", tracked=True, ts=1.0):
    s.new_game(run_id=rid, mode="x01", config={"start": 501}, player=player,
               rig_id="rig", started_ts=ts, tracked=tracked)


def test_fresh_schema_has_tracked_default_one(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s)
    assert s._conn is not None
    cols = {r[1] for r in s._conn.execute("PRAGMA table_info(games)")}
    assert "tracked" in cols
    assert s.games()[0]["tracked"] == 1


def test_new_game_tracked_false_writes_zero(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s, tracked=False)
    assert s._conn is not None
    row = s._conn.execute("SELECT tracked FROM games WHERE run_id='r-1'").fetchone()
    assert row[0] == 0


def test_tracked_zero_hidden_from_games_and_player_names(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s, rid="on", player="ann", tracked=True, ts=1.0)
    _game(s, rid="off", player="bob", tracked=False, ts=2.0)

    games = s.games()
    assert [g["run_id"] for g in games] == ["on"]
    assert s.player_names() == {"ann"}

    all_games = s.games(include_untracked=True)
    assert [g["run_id"] for g in all_games] == ["on", "off"]
    assert {g["run_id"]: g["tracked"] for g in all_games} == {"on": 1, "off": 0}


def test_active_games_still_returns_untracked(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s, rid="off", player="bob", tracked=False)
    act = s.active_games()
    assert len(act) == 1
    assert act[0]["run_id"] == "off"
    assert act[0]["tracked"] == 0


def test_start_multi_optional_tracked_third(tmp_path):
    s = StatsStore(str(tmp_path))
    s.start_multi(
        [("run-p0", "ann"), ("run-p1", "bob", False), ("run-p2", "cara", True)],
        "x01", {}, "rig", 1.0)
    by = {g["run_id"]: g for g in s.games(include_untracked=True)}
    assert by["run-p0"]["tracked"] == 1          # missing third → True
    assert by["run-p1"]["tracked"] == 0
    assert by["run-p2"]["tracked"] == 1
    assert [g["run_id"] for g in s.games()] == ["run-p0", "run-p2"]
    assert s.player_names() == {"ann", "cara"}


def test_player_names_skips_stats_off_seats_on_tracked_match(tmp_path):
    s = StatsStore(str(tmp_path))
    cfg = {"players": ["Ann", "Bob"], "stats_off": [True, False], "start": 501}
    s.new_game("m1", "match501", cfg, "ann", "rig", 1.0, tracked=True)
    assert s.player_names() == {"Bob"}


def test_existing_db_without_tracked_is_migrated(tmp_path):
    db = sqlite3.connect(tmp_path / "stats.db")
    db.executescript("""
      CREATE TABLE games (run_id TEXT PRIMARY KEY, mode TEXT NOT NULL, config TEXT,
        player TEXT NOT NULL, rig_id TEXT, started_ts REAL NOT NULL, ended_ts REAL,
        status TEXT NOT NULL DEFAULT 'active', metric REAL, metric_kind TEXT, summary TEXT);
      CREATE TABLE throws (id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, round_idx INTEGER NOT NULL,
        dart_in_visit INTEGER NOT NULL, captured_ts REAL NOT NULL, score TEXT NOT NULL,
        sector INTEGER, ring TEXT NOT NULL, x_mm REAL, y_mm REAL, proposed_x_mm REAL,
        proposed_y_mm REAL, source TEXT, corrected INTEGER DEFAULT 0, late_add INTEGER DEFAULT 0,
        voided INTEGER DEFAULT 0, backfilled INTEGER DEFAULT 0, bounce INTEGER DEFAULT 0,
        context TEXT);
    """)
    db.execute(
        "INSERT INTO games VALUES "
        "('r-old','x01','{}','ann','rig',1.0,NULL,'active',NULL,NULL,NULL)")
    db.commit()
    db.close()

    s = StatsStore(str(tmp_path))
    assert s._conn is not None
    cols = {r[1] for r in s._conn.execute("PRAGMA table_info(games)")}
    assert "tracked" in cols
    g = s.games()[0]
    assert g["run_id"] == "r-old" and g["tracked"] == 1
    assert "ann" in s.player_names()
