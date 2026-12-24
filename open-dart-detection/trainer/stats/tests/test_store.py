"""The rig's own record of every dart. Nothing-lost semantics live HERE: undo voids instead of
deleting, an abandoned game keeps its throws, and rows survive a process restart (it's a file,
not memory). Store methods RAISE on failure — the server is what guards them — so these tests
see real errors."""

from trainer.stats.store import StatsStore


def _throw(store, run_id, n=1, ctx=None, **kw):
    args = dict(run_id=run_id, round_idx=1, dart_in_visit=n, captured_ts=1000.0 + n,
                score="T20", sector=20, ring="triple", x_mm=0.0, y_mm=103.0,
                proposed_mm=None, source="manual", corrected=False, late_add=False,
                context=ctx or {"remaining_before": 501})
    args.update(kw)
    return store.add_throw(**args)


def test_game_lifecycle_and_throw_roundtrip(tmp_path):
    s = StatsStore(str(tmp_path))
    s.new_game("run-1", "x01", {"start": 501}, "ann", "seat-n1", 1000.0)
    _throw(s, "run-1", 1, ctx={"remaining_before": 501, "at_double": False})
    s.finish_game("run-1", 1060.0, 15.0, "lower_better", {"darts": 15})

    g = s.games()[0]
    assert g["run_id"] == "run-1" and g["status"] == "finished"
    assert g["config"] == {"start": 501} and g["summary"] == {"darts": 15}
    assert g["metric"] == 15.0 and g["metric_kind"] == "lower_better"

    t = s.throws("run-1")[0]
    assert t["score"] == "T20" and t["x_mm"] == 0.0 and t["y_mm"] == 103.0
    assert t["context"] == {"remaining_before": 501, "at_double": False}
    assert t["voided"] == 0 and t["captured_ts"] == 1001.0


def test_new_game_abandons_previous_active_but_keeps_its_throws(tmp_path):
    s = StatsStore(str(tmp_path))
    s.new_game("run-1", "count_up", {}, "ann", "seat-n1", 1000.0)
    _throw(s, "run-1")
    s.new_game("run-2", "count_up", {}, "ann", "seat-n1", 2000.0)

    g1, g2 = s.games()
    assert g1["status"] == "abandoned" and g1["ended_ts"] == 2000.0
    assert g2["status"] == "active"
    assert len(s.throws("run-1")) == 1          # the abandoned game's dart is NOT lost


def test_void_last_throw_marks_never_deletes(tmp_path):
    s = StatsStore(str(tmp_path))
    s.new_game("run-1", "count_up", {}, "ann", "seat-n1", 1000.0)
    _throw(s, "run-1", 1)
    _throw(s, "run-1", 2)

    voided_id = s.void_last_throw("run-1")
    rows = s.throws("run-1")
    assert len(rows) == 2                        # both rows still there
    assert rows[1]["id"] == voided_id and rows[1]["voided"] == 1
    assert rows[0]["voided"] == 0

    # a second void hits the PREVIOUS live throw, not the already-voided one
    assert s.void_last_throw("run-1") == rows[0]["id"]
    assert s.void_last_throw("run-1") is None    # nothing live left


def test_correct_last_throw_updates_row_and_merges_outcome(tmp_path):
    s = StatsStore(str(tmp_path))
    s.new_game("run-1", "x01", {"start": 40}, "ann", "seat-n1", 1000.0)
    _throw(s, "run-1", 1, ctx={"remaining_before": 40, "at_double": True, "bust": True})

    s.correct_last_throw("run-1", x_mm=0.0, y_mm=166.0, score="D20", sector=20,
                         ring="double", outcome={"bust": False, "won": True})
    t = s.throws("run-1")[0]
    assert t["score"] == "D20" and t["corrected"] == 1
    # outcome keys overwrite; PRE-apply keys survive (the game state before the dart didn't change)
    assert t["context"]["bust"] is False and t["context"]["won"] is True
    assert t["context"]["remaining_before"] == 40 and t["context"]["at_double"] is True


def test_correct_skips_voided_rows(tmp_path):
    s = StatsStore(str(tmp_path))
    s.new_game("run-1", "count_up", {}, "ann", "seat-n1", 1000.0)
    keep = _throw(s, "run-1", 1)
    _throw(s, "run-1", 2)
    s.void_last_throw("run-1")
    assert s.correct_last_throw("run-1", 1.0, 2.0, "S1", 1, "single", {}) == keep


def test_persists_across_reopen(tmp_path):
    s = StatsStore(str(tmp_path))
    s.new_game("run-1", "x01", {}, "ann", "seat-n1", 1000.0)
    _throw(s, "run-1")
    s.close()
    s2 = StatsStore(str(tmp_path))
    assert len(s2.throws("run-1")) == 1
    # WAL mode is what makes concurrent reader connections safe
    assert s2._db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_finish_game_is_idempotent_upsert(tmp_path):
    """/correct after game-over re-finishes the run (central upserts on run_id for the same
    reason) — the second finish must UPDATE, not fail or duplicate."""
    s = StatsStore(str(tmp_path))
    s.new_game("run-1", "x01", {}, "ann", "seat-n1", 1000.0)
    s.finish_game("run-1", 1060.0, 15.0, "lower_better", {"darts": 15})
    s.finish_game("run-1", 1070.0, 18.0, "lower_better", {"darts": 18})
    assert len(s.games()) == 1
    assert s.games()[0]["metric"] == 18.0


def test_start_multi_opens_n_active_runs_without_cross_abandoning(tmp_path):
    s = StatsStore(str(tmp_path))
    s.new_game("old", "count_up", {}, "z", "rig", 1.0)          # a prior game
    s.start_multi([("run-p0", "ann"), ("run-p1", "bob")], "count_up", {}, "rig", 2.0)
    g = {row["run_id"]: row for row in s.games()}
    assert g["old"]["status"] == "abandoned"                    # prior game abandoned
    assert g["run-p0"]["status"] == "active" and g["run-p1"]["status"] == "active"
    assert g["run-p0"]["player"] == "ann" and g["run-p1"]["player"] == "bob"
