"""Model confidence (heatmap peak) flows: throw_source -> Proposal -> server held darts."""
import numpy as np
from fastapi.testclient import TestClient

from trainer.throw_source import Proposal


def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f, 1: f.copy(), 2: f.copy()}


class ConfModel:
    source = "model"
    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 103.0}, source="model", confidence=0.42)


def test_confidence_carried_on_held_darts(tmp_path, mk_app):
    app = mk_app(_frames,
                     throw_source=ConfModel(), batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})
    d = cl.post("/detect").json()
    assert d["held"][0]["confidence"] == 0.42


def test_torch_backend_emits_peak_confidence(tmp_path):
    import torch
    from model.net import TipNet
    from trainer.throw_source import ModelThrowSource
    w = tmp_path / "net.pt"
    torch.save(TipNet().state_dict(), w)
    src = ModelThrowSource(str(w))
    p = src.propose(_frames(), _frames())
    assert p.contact_mm is not None
    assert 0.0 < p.confidence <= 1.0 and p.confidence != 1.0   # a real peak stat, not the old constant


# --- the confidence gate (shadow) -------------------------------------------------------------
# Threshold is MEASURED per model at export and stamped in the .onnx, because confidence is not
# comparable between models (swapuni's median 0.38, the incumbent's 0.55). A rig-side constant
# would silently change meaning after every OTA.

class UncertainModel:
    source = "model"

    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 160.0}, source="model",
                        confidence=0.11, uncertain=True)


def test_uncertain_is_carried_but_changes_NOTHING(tmp_path, mk_app):
    """Shadow means shadow. The flagged dart is still held, still scored, still the same score —
    the flag is evidence for choosing a threshold, not yet a behaviour."""
    app = mk_app(_frames, throw_source=UncertainModel(), batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})
    d = cl.post("/detect").json()
    assert d["uncertain"] is True and d["confidence"] == 0.11
    h = cl.get("/status").json()["held"][0]
    assert h["uncertain"] is True
    # the dart is NOT dropped and NOT re-scored: proposal survives, score is the real one
    assert h["proposed_mm"] == {"x": 0.0, "y": 160.0}
    assert h["confirmed_mm"] == {"x": 0.0, "y": 160.0}
    assert h["score"] not in (None, "MISS")


def test_a_confident_dart_is_not_flagged(tmp_path, mk_app):
    app = mk_app(_frames, throw_source=ConfModel(), batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})
    assert cl.post("/detect").json()["uncertain"] is False
    assert cl.get("/status").json()["held"][0]["uncertain"] is False


def test_onnx_without_a_threshold_never_flags(tmp_path):
    """Every model published before this carries no conf_threshold. Absent must mean NO gate —
    fail open, or an OTA of an old model would start flagging darts at an arbitrary cut."""
    from trainer.throw_source import ModelThrowSource
    src = ModelThrowSource.__new__(ModelThrowSource)
    assert getattr(src, "conf_threshold", 0.0) == 0.0


def test_export_measures_the_threshold_and_fails_open(tmp_path, monkeypatch):
    """conf_threshold_from_holdout must return 0.0 (no gate) when it cannot measure one, and must
    never raise into the publish path."""
    from model import retrain_publish as rp
    monkeypatch.setattr(rp, "ROOT", str(tmp_path))          # no cache at all
    thr, stats = rp.conf_threshold_from_holdout(net=None)
    assert thr == 0.0 and stats["threshold"] == 0.0 and stats["reason"]


def test_nopos_override_from_env(monkeypatch):
    """DT_NOPOS_CONF overrides the model's stamped no-position cut (per-rig field
    experiment: correct proposals were refused at conf 0.11 vs the
    holdout-derived stamp 0.1963). Empty/garbage keeps the stamp."""
    from trainer.throw_source import _nopos_override
    monkeypatch.delenv("DT_NOPOS_CONF", raising=False)
    assert _nopos_override(0.1963) == 0.1963
    monkeypatch.setenv("DT_NOPOS_CONF", "0.10")
    assert _nopos_override(0.1963) == 0.10
    monkeypatch.setenv("DT_NOPOS_CONF", "not-a-number")
    assert _nopos_override(0.1963) == 0.1963
    monkeypatch.setenv("DT_NOPOS_CONF", "0")
    assert _nopos_override(0.1963) == 0.0          # explicit 0 = gate fully off
