"""The model's own prediction is a PRIMITIVE — destroying it on correction (or never writing it on
acceptance) throws away the error vector, the bias map and the confidence gate's training data.
Every label carries model_contact_mm + confidence; contact_mm stays the single source of truth."""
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
        return Proposal(contact_mm={"x": 0.0, "y": 50.0}, source="model", confidence=0.83)


def _labels(tmp_path):
    return [json.load(open(p)) for p in
            sorted(glob.glob(str(tmp_path) + "/**/throw-*/label.json", recursive=True))]


def test_batch_accepted_and_corrected_labels_both_keep_the_proposal(tmp_path, mk_app):
    app = mk_app(_frames,
                     throw_source=Model(), batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    cl.post("/detect")                                   # dart 1: accepted as proposed
    cl.post("/detect")                                   # dart 2: will be corrected
    cl.post("/review/correct", json={"idx": 1, "contact_mm": {"x": 0.0, "y": 103.0}})
    cl.post("/visit/commit")
    labs = _labels(tmp_path)
    assert len(labs) == 2
    for lab in labs:                                     # BOTH keep the proposal + confidence
        assert lab["model_contact_mm"] == {"x": 0.0, "y": 50.0}
        assert abs(lab["confidence"] - 0.83) < 1e-6
    assert labs[0]["contact_mm"] == {"x": 0.0, "y": 50.0}    # accepted: truth == proposal
    assert labs[1]["contact_mm"] == {"x": 0.0, "y": 103.0}   # corrected: truth is the tap


def test_manual_throw_label_has_no_fabricated_proposal(tmp_path, mk_app):
    app = mk_app(_frames, batch_review=False)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    cl.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 50.0}})
    lab = _labels(tmp_path)[0]
    assert "model_contact_mm" not in lab and "confidence" not in lab


def test_throw_with_proposal_and_confidence_persists_both(tmp_path, mk_app):
    """POST /throw with proposed_mm + confidence + source='model' persists model_contact_mm + confidence."""
    app = mk_app(_frames, batch_review=False)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    cl.post("/throw", json={
        "confirmed_mm": {"x": 10.0, "y": 20.0},
        "proposed_mm": {"x": 10.5, "y": 20.5},
        "source": "model",
        "confidence": 0.77
    })
    lab = _labels(tmp_path)[0]
    assert lab["model_contact_mm"] == {"x": 10.5, "y": 20.5}
    assert abs(lab["confidence"] - 0.77) < 1e-6
    assert lab["contact_mm"] == {"x": 10.0, "y": 20.0}


def test_correct_twice_never_clobbers_the_original_proposal(tmp_path, mk_app):
    """Second correction updates contact_mm only. model_contact_mm stays the MODEL's point."""
    app = mk_app(_frames,
                     throw_source=Model(), batch_review=False)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    cl.post("/detect")                                          # commits at the model's {0,50}
    cl.post("/correct", json={"contact_mm": {"x": 0.0, "y": 103.0}})
    cl.post("/correct", json={"contact_mm": {"x": 0.0, "y": 130.0}})
    lab = _labels(tmp_path)[0]
    assert lab["model_contact_mm"] == {"x": 0.0, "y": 50.0}     # still the MODEL's point
    assert lab["contact_mm"] == {"x": 0.0, "y": 130.0}          # truth follows the last tap


def test_correct_backfills_proposal_on_a_legacy_label(tmp_path, mk_app):
    """A label written before model_contact_mm existed: /correct fills it from the visit_buf meta
    (the authoritative proposal) — never from the human tap."""
    app = mk_app(_frames,
                     throw_source=Model(), batch_review=False)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    cl.post("/detect")
    # simulate the legacy label: strip the new fields as if written by an old build
    p = glob.glob(str(tmp_path) + "/**/throw-01/label.json", recursive=True)[0]
    lab = json.load(open(p))
    lab.pop("model_contact_mm", None)
    lab.pop("confidence", None)
    json.dump(lab, open(p, "w"))
    cl.post("/correct", json={"contact_mm": {"x": 0.0, "y": 103.0}})
    lab = json.load(open(p))
    assert lab["model_contact_mm"] == {"x": 0.0, "y": 50.0}     # from visit_buf, not the tap
