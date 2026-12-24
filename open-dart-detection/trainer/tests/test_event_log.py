"""Every detection decision writes one JSONL line -> event-reliability is measurable."""
import json

import numpy as np
from fastapi.testclient import TestClient



def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


def _lines(tmp_path):
    p = list(tmp_path.glob("session-*/../events-*.jsonl")) or list(tmp_path.glob("events-*.jsonl"))
    assert p, "no event log written"
    return [json.loads(l) for l in p[0].read_text().splitlines()]


def test_throw_correct_visit_flow_is_logged(tmp_path, mk_app):
    app = mk_app(_frames)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 2}})
    cl.post("/throw", json={"confirmed_mm": {"x": 0, "y": 103}})           # T20
    cl.post("/correct", json={"contact_mm": {"x": 0, "y": 130}})          # -> S20, moved 27mm
    cl.post("/visit/new")
    types = [l["type"] for l in _lines(tmp_path)]
    # clean-board always elogs (attempts≥1), and game_new schedules its relit re-capture
    # (anchor_recapture_scheduled); strip both for the visit-flow sequence.
    # The round-reference records (trainer/pipeline/round_ref.py; a first game has no empty judge,
    # so its round is ref_dirty at once) have their own tests in test_round_ref.py.
    # drift_observe (the drift monitor, on by default since 0.11.82) is written from its own
    # thread, so where it lands in the sequence is timing; it has its own tests.
    types = [t for t in types if t not in ("game_new_clean", "begin_visit_clean",
                                            "review_clear_clean", "anchor_recapture_scheduled",
                                            "drift_observe", "drift_observe_skipped")
             and not t.startswith("round_ref_") and not t.startswith("identity_")]   # the ID a new name gets
    # anchor_write brackets game_new and visit_new (write ACL)
    assert types == ["anchor_write", "game_new", "commit", "correct", "anchor_write", "visit_new"]
    rec = [l for l in _lines(tmp_path)
           if l["type"] not in ("game_new_clean", "begin_visit_clean", "review_clear_clean",
                                "anchor_recapture_scheduled", "drift_observe", "drift_observe_skipped")
           and not l["type"].startswith("round_ref_") and not l["type"].startswith("identity_")]
    assert rec[2]["score"] == "T20" and rec[2]["tiv"] == 1 and rec[2]["source"] == "manual"
    assert abs(rec[3]["moved_mm"] - 27.0) < 0.5
    assert all("ts" in l for l in rec)
