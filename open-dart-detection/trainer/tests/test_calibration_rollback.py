"""A rejected calibration must never leave the rig WORSE than it found it.

A calibration attempt left cam0/cam1 missing and cam2 written. Every
subsequent attempt then snapshotted that partial state as the "backup", produced three fresh
results, got rejected, and restored the partial snapshot — discarding the fresh files. Retrying could not
escape it: the rollback kept reinstating the broken state, and the trainer would not start
without a complete calibration.
"""
import json

import trainer.routes.calibrate as calmod


def _seed(d, cams=(0, 1, 2), tag="x"):
    for n in cams:
        (d / ("cam%d" % n)).mkdir(parents=True, exist_ok=True)
        (d / ("cam%d" % n) / "calibration.json").write_text(json.dumps({"tag": tag}))


def _tag(d, n):
    return json.loads((d / ("cam%d" % n) / "calibration.json").read_text())["tag"]


class _Log:
    def __init__(self):
        self.recs = []

    def __call__(self, ev_type, **kw):
        self.recs.append((ev_type, kw))


def test_partial_backup_is_not_complete(tmp_path):
    b = tmp_path / "calibration.prev"
    _seed(b, cams=(2,))
    assert calmod._cal_files_complete(str(b)) is False, \
        "cam2 alone must not qualify as a restorable backup"


def test_full_backup_is_complete(tmp_path):
    b = tmp_path / "calibration.prev"
    _seed(b)
    assert calmod._cal_files_complete(str(b)) is True


def test_complete_backup_is_restored(tmp_path):
    live, prev = tmp_path / "calibration", tmp_path / "calibration.prev"
    _seed(live, tag="new")
    _seed(prev, tag="old")
    log = _Log()
    kept = calmod._roll_back(str(live), str(prev), (0, 1, 2), log)
    assert kept == "kept the previous calibration"
    assert all(_tag(live, n) == "old" for n in (0, 1, 2))
    assert log.recs == []


def test_partial_backup_keeps_the_new_files_and_says_so(tmp_path):
    live, prev = tmp_path / "calibration", tmp_path / "calibration.prev"
    _seed(live, tag="new")
    _seed(prev, cams=(2,), tag="old")
    log = _Log()
    kept = calmod._roll_back(str(live), str(prev), (0, 1, 2), log)
    assert "incomplete" in kept
    assert all(_tag(live, n) == "new" for n in (0, 1, 2))
    assert log.recs == [("calibrate_no_rollback", {"reason": "previous calibration incomplete"})]


def test_no_backup_is_recorded(tmp_path):
    live = tmp_path / "calibration"
    _seed(live, tag="new")
    log = _Log()
    kept = calmod._roll_back(str(live), None, (0, 1, 2), log)
    assert "no previous calibration" in kept
    assert log.recs == [("calibrate_no_rollback", {"reason": "no previous calibration"})]


def test_per_camera_numbers_reach_the_log():
    """They used to exist only in the 422 body — once the pane closed, nothing was diagnosable."""
    log = _Log()
    report = [{"cam": 0, "ok": True, "reproj_mm": 3.0, "wires": 20, "interp": 0}]
    calmod._log_gate(log, False, report, calmod._gate_limits())
    assert log.recs == [("calibrate", {"accept": False, "cams": report,
                                       "limits": calmod._gate_limits()})]
