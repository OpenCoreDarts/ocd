"""stats.db keeps what the board's own detection meter needs (offline stats):
the capture id of every committed dart, and one row per removed-dart record."""
import sqlite3
from types import SimpleNamespace

from trainer.stats.store import StatsStore

_OLD_SCHEMA = """
CREATE TABLE games (run_id TEXT PRIMARY KEY, mode TEXT NOT NULL, config TEXT, player TEXT NOT NULL,
  rig_id TEXT, started_ts REAL NOT NULL, ended_ts REAL, status TEXT NOT NULL DEFAULT 'active',
  metric REAL, metric_kind TEXT, summary TEXT);
CREATE TABLE throws (id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES games(run_id),
  round_idx INTEGER NOT NULL, dart_in_visit INTEGER NOT NULL, captured_ts REAL NOT NULL,
  score TEXT NOT NULL, sector INTEGER, ring TEXT NOT NULL, x_mm REAL, y_mm REAL,
  proposed_x_mm REAL, proposed_y_mm REAL, source TEXT, corrected INTEGER DEFAULT 0,
  late_add INTEGER DEFAULT 0, voided INTEGER DEFAULT 0, backfilled INTEGER DEFAULT 0, context TEXT);
CREATE INDEX ix_throws_run ON throws (run_id);
"""


def _facts(**kw):
    base = dict(tiv=1, label={"score": "T20", "sector": 20, "ring": "triple"},
                confirmed={"x": 0.0, "y": 100.0}, proposed={"x": 0.0, "y": 100.0}, source="model",
                late_add=False, context={"dart_origin": "detected"}, captured_ts=10.0, run_id="r1",
                bounce=False, model_version="m1", confidence=0.9, miss_mass=0.01,
                thrower_npub=None, no_position=False)
    base.update(kw)
    return SimpleNamespace(**base)


def _meta(cid="s-r0001-rm0000000000001", **kw):
    m = {"record": "removed_dart", "capture_id": cid, "session_id": "s", "rig_id": "seat-n1",
         "player_id": "ann", "mode": "x01", "round": 1, "held_idx": 0, "committed_before": 0,
         "prev_capture_id": "s-r0001-ref", "was_flushed": False, "voided_capture_id": None,
         "reason": "phantom", "trigger": "model", "dart_origin": "detected",
         "proposed_mm": {"x": 1.5, "y": -2.5}, "shown_mm": None, "bounce": False,
         "no_position": False, "confidence": 0.7, "miss_mass": 0.2, "model_version": "m1",
         "calibration_id": "cal1", "run_id": "r1", "held_ts": 100.0, "removed_ts": 101.5,
         "trainer_version": "x", "session_origin": "restart", "has_frames": True,
         "context": {"uncertain": True}, "tags": ["trainer", "removed"]}
    m.update(kw)
    return m


def test_an_old_file_gains_the_column_and_the_table_and_keeps_its_rows(tmp_path):
    con = sqlite3.connect(tmp_path / "stats.db")
    con.executescript(_OLD_SCHEMA)
    con.execute("INSERT INTO games (run_id, mode, player, rig_id, started_ts) VALUES ('old','x01','ann','seat-n1',1)")
    con.execute("INSERT INTO throws (run_id, round_idx, dart_in_visit, captured_ts, score, ring, context)"
                " VALUES ('old',1,1,5.0,'T20','triple','{\"dart_origin\": \"detected\"}')")
    con.commit()
    con.close()

    store = StatsStore(str(tmp_path))
    assert store.write_error is None
    (row,) = store.throws_with_rig()
    assert row["capture_id"] is None, "an old row is never given an id it did not have"
    assert row["rig_id"] == "seat-n1" and row["context"] == {"dart_origin": "detected"}
    assert store.removed_darts() == []
    store.add_removed(_meta())
    store.close()
    again = StatsStore(str(tmp_path))                      # the migration is safe to run twice
    assert len(again.throws_with_rig()) == 1 and len(again.removed_darts()) == 1
    again.close()


def test_a_committed_dart_keeps_its_capture_id_across_a_reopen(tmp_path):
    store = StatsStore(str(tmp_path))
    store.new_game("r1", "x01", {}, "ann", "seat-n1", 1.0)
    store.add_dart(_facts(), round_idx=1, corrected=False, capture_id="s-r0001-t01")
    store.add_dart(_facts(tiv=2), round_idx=1, corrected=True)     # a caller without an id
    store.close()
    a, b = StatsStore(str(tmp_path)).throws_with_rig()
    assert a["capture_id"] == "s-r0001-t01" and a["rig_id"] == "seat-n1"
    assert b["capture_id"] is None


def test_a_removed_dart_is_one_row_that_survives_a_reopen(tmp_path):
    store = StatsStore(str(tmp_path))
    writes = store.writes
    assert store.add_removed(_meta()) is not None
    assert store.add_removed(_meta()) is None, "the same record twice is one row"
    store.add_removed(_meta("s-r0002-rm0000000000002", reason="undone", held_idx=None, trigger=None,
                            voided_capture_id="s-r0002-t01", proposed_mm=None, confidence=None,
                            miss_mass=None, held_ts=None))
    assert store.writes == writes + 2
    store.close()
    a, b = StatsStore(str(tmp_path)).removed_darts()
    assert (a["capture_id"], a["rig_id"], a["run_id"], a["player"]) == ("s-r0001-rm0000000000001", "seat-n1", "r1", "ann")
    assert (a["reason"], a["dart_origin"], a["trigger"]) == ("phantom", "detected", "model")
    assert (a["round_idx"], a["held_idx"], a["held_ts"], a["removed_ts"]) == (1, 0, 100.0, 101.5)
    assert (a["proposed_x_mm"], a["proposed_y_mm"], a["confidence"], a["miss_mass"]) == (1.5, -2.5, 0.7, 0.2)
    assert a["model_version"] == "m1" and a["voided_capture_id"] is None
    assert a["context"]["uncertain"] is True and a["context"]["calibration_id"] == "cal1"
    assert (b["reason"], b["voided_capture_id"], b["held_idx"], b["proposed_x_mm"]) == ("undone", "s-r0002-t01", None, None)


def test_a_removed_dart_is_never_a_throw_of_a_game(tmp_path):
    store = StatsStore(str(tmp_path))
    store.new_game("r1", "x01", {}, "ann", "seat-n1", 1.0)
    store.add_removed(_meta())
    assert store.throws("r1") == [] and store.throws_with_rig() == []


def test_a_bull_offs_throws_take_their_matchs_rig(tmp_path):
    store = StatsStore(str(tmp_path))
    store.new_game("m1", "match501", {}, "ann", "seat-n1", 1.0)
    store.add_dart(_facts(run_id="m1-bull"), round_idx=1, corrected=False, capture_id="s-r0001-t01")
    store.add_dart(_facts(run_id="nobody-knows"), round_idx=1, corrected=False, capture_id="s-r0001-t02")
    a, b = store.throws_with_rig()
    assert a["rig_id"] == "seat-n1" and b["rig_id"] is None
