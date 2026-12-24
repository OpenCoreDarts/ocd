"""A bounced dart is ON the card (0 points) but has NO resting position — stats must store the fact
without a fabricated point. The column arrives by ADDITIVE migration so an existing rig db upgrades
in place."""
import sqlite3

from trainer.stats.store import StatsStore


def _game(s):
    s.new_game(run_id="r-1", mode="count_up", config={}, player="ann", rig_id="rig",
               started_ts=1.0)


def test_bounce_row_roundtrips_with_null_position(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s)
    s.add_throw(run_id="r-1", round_idx=1, dart_in_visit=1, captured_ts=2.0,
                score="MISS", sector=None, ring="miss", x_mm=None, y_mm=None,
                proposed_mm={"x": 10.0, "y": 20.0}, source="model", corrected=False,
                late_add=False, context={}, bounce=True)
    t = s.throws("r-1")[0]
    assert t["bounce"] == 1 and t["x_mm"] is None and t["y_mm"] is None
    assert t["proposed_x_mm"] == 10.0            # the proposal survives even with no confirmed point


def test_existing_db_without_the_column_is_migrated(tmp_path):
    # simulate a pre-0.4.3 db: same schema minus `bounce`
    db = sqlite3.connect(tmp_path / "stats.db")
    db.executescript("""
      CREATE TABLE games (run_id TEXT PRIMARY KEY, mode TEXT NOT NULL, config TEXT,
        player TEXT NOT NULL, rig_id TEXT, started_ts REAL NOT NULL, ended_ts REAL,
        status TEXT NOT NULL DEFAULT 'active', metric REAL, metric_kind TEXT, summary TEXT);
      CREATE TABLE throws (id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, round_idx INTEGER NOT NULL,
        dart_in_visit INTEGER NOT NULL, captured_ts REAL NOT NULL, score TEXT NOT NULL,
        sector INTEGER, ring TEXT NOT NULL, x_mm REAL, y_mm REAL, proposed_x_mm REAL,
        proposed_y_mm REAL, source TEXT, corrected INTEGER DEFAULT 0, late_add INTEGER DEFAULT 0,
        voided INTEGER DEFAULT 0, backfilled INTEGER DEFAULT 0, context TEXT);
    """)
    db.execute("INSERT INTO games VALUES ('r-0','count_up','{}','ann','rig',1.0,NULL,'active',NULL,NULL,NULL)")
    db.commit()
    db.close()
    s = StatsStore(str(tmp_path))                 # must ALTER, not crash
    cols = {r[1] for r in s._db.execute("PRAGMA table_info(throws)")}
    assert "bounce" in cols
