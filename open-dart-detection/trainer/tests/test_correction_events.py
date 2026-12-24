"""'Correction changed segment' is the statistic Decided for — and same-score bed moves
(inner->outer single 20) were previously INVISIBLE (same score, sector AND ring). The event carries
the move as a VECTOR (direction exposes bias magnitude hides) + the bed transition + a category."""
import glob
import json

import numpy as np
from fastapi.testclient import TestClient

from trainer.throw_source import Proposal


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


class Model:
    source = "model"
    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model", confidence=0.9)  # S20 inner


def _events(tmp_path, typ):
    rows = []
    for p in glob.glob(str(tmp_path) + "/**/events-*.jsonl", recursive=True):
        rows += [json.loads(l) for l in open(p) if l.strip()]
    return [e for e in rows if e["type"] == typ]


def test_inner_to_outer_single_is_bed_changed_not_a_nudge(tmp_path, mk_app):
    app = mk_app(_frames,
                     throw_source=Model(), batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    cl.post("/detect")
    cl.post("/review/correct", json={"idx": 0, "contact_mm": {"x": 0.0, "y": 130.0}})  # S20 outer
    e = _events(tmp_path, "review_correct")[0]
    assert e["from_bed"] == "single_inner-20" and e["to_bed"] == "single_outer-20"
    assert e["bed_changed"] is True and e["score_changed"] is False
    assert e["category"] == "bed_changed"
    assert abs(e["dy_mm"] - 80.0) < 1e-6 and abs(e["dx_mm"]) < 1e-6


def test_same_bed_small_move_is_a_nudge_and_score_change_wins(tmp_path, mk_app):
    app = mk_app(_frames,
                     throw_source=Model(), batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    cl.post("/detect")
    cl.post("/review/correct", json={"idx": 0, "contact_mm": {"x": 0.0, "y": 55.0}})   # still S20 inner
    cl.post("/detect")
    cl.post("/review/correct", json={"idx": 1, "contact_mm": {"x": 0.0, "y": 103.0}})  # T20
    evs = _events(tmp_path, "review_correct")
    assert evs[0]["category"] == "nudge"
    assert evs[1]["category"] == "score_changed" and evs[1]["score_changed"] is True
