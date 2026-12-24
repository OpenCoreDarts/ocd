"""model_version on throws — required for 'your acceptance with this model' (post-game recap).

Attribution is stamped at HOLD/propose time (not only at commit) so a post-game-over OTA
hot-swap cannot re-attribute the final visit's flush to a model that never proposed those darts.
"""
import sqlite3

from trainer.stats.store import StatsStore
from trainer.stats.model_version import resolve_throw_model_version


def _game(s, rid="r-1"):
    s.new_game(run_id=rid, mode="x01", config={"start": 501}, player="ann",
               rig_id="rig", started_ts=1.0)


def test_add_throw_stores_model_version(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s)
    s.add_throw(run_id="r-1", round_idx=1, dart_in_visit=1, captured_ts=2.0,
                score="T20", sector=20, ring="triple", x_mm=0.0, y_mm=103.0,
                proposed_mm={"x": 0.0, "y": 103.0}, source="model", corrected=False,
                late_add=False, context={}, model_version="20260714.1828")
    t = s.throws("r-1")[0]
    assert t["model_version"] == "20260714.1828"


def test_model_version_null_when_omitted(tmp_path):
    s = StatsStore(str(tmp_path))
    _game(s)
    s.add_throw(run_id="r-1", round_idx=1, dart_in_visit=1, captured_ts=2.0,
                score="T20", sector=20, ring="triple", x_mm=0.0, y_mm=103.0,
                proposed_mm=None, source="manual", corrected=False,
                late_add=False, context={})
    assert s.throws("r-1")[0]["model_version"] is None


def test_existing_db_migrates_model_version_column(tmp_path):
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
    db.execute("INSERT INTO games VALUES ('r-0','x01','{}','ann','rig',1.0,NULL,'active',NULL,NULL,NULL)")
    db.commit()
    db.close()
    s = StatsStore(str(tmp_path))
    cols = {r[1] for r in s._db.execute("PRAGMA table_info(throws)")}
    assert "model_version" in cols


def test_held_model_version_survives_swap_before_flush():
    """Propose under model A; live st.model_version becomes B before commit → row keeps A."""
    assert resolve_throw_model_version("A", "B") == "A"
    assert resolve_throw_model_version(None, "B") == "B"
    assert resolve_throw_model_version("", "B") == "B"  # empty held → fall back
