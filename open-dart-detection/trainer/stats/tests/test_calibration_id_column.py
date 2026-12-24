"""calibration_id on throws: the calibration a dart was read under, the
same id its central record carries. Unknown stays NULL; old rows are never backfilled."""
import sqlite3

from trainer.stats.store import StatsStore


def _game(s, rid="r-1"):
    s.new_game(run_id=rid, mode="x01", config={"start": 501}, player="ann",
               rig_id="rig", started_ts=1.0)


def _throw(s, **kw):
    s.add_throw(run_id="r-1", round_idx=1, dart_in_visit=1, captured_ts=2.0,
                score="T20", sector=20, ring="triple", x_mm=0.0, y_mm=103.0,
                proposed_mm={"x": 0.0, "y": 103.0}, source="model", corrected=False,
                late_add=False, context={}, **kw)


def test_add_throw_stores_calibration_id(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s)
    _throw(s, calibration_id="cal-7f3a")
    assert s.throws("r-1")[0]["calibration_id"] == "cal-7f3a"


def test_unknown_calibration_is_null_never_a_guess(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s)
    _throw(s)
    _throw(s, calibration_id="")
    assert [t["calibration_id"] for t in s.throws("r-1")] == [None, None]


def test_an_old_file_gains_the_column_and_keeps_its_rows_unstamped(tmp_path):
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
    db.execute("INSERT INTO games VALUES ('r-1','x01','{}','ann','rig',1.0,NULL,'active',NULL,NULL,NULL)")
    db.execute("INSERT INTO throws (run_id, round_idx, dart_in_visit, captured_ts, score, ring)"
               " VALUES ('r-1', 1, 1, 1.5, 'S20', 'single')")
    db.commit()
    db.close()
    s = StatsStore(str(tmp_path))
    _throw(s, calibration_id="cal-new")
    assert [t["calibration_id"] for t in s.throws("r-1")] == [None, "cal-new"]
