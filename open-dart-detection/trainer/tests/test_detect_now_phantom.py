"""Detect now must not hold a confidence-0.0 phantom when motion saw nothing.

After an early dart is parked and flushed into the visit, prev_frames already contains
that dart; POST /detect then sees peak_a 0 and live Step 3 returns confidence 0.0 /
no_position. Holding that invented a phantom. Fail closed: refuse the hold. A real dart
Detect now is meant to rescue — motion missed it, the model is sure — still holds.
"""
import json

from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.tests.test_early_dart_scoring import T1, _Geo, _Model, _Refiner, _Step3
from trainer.tests.test_match_port import _Port
from trainer.tests.test_release_cooldown import _SpyMon, _Sub, _dart, _empty
from trainer.throw_source import Proposal


class _PeakMon(_SpyMon):
    """Spy monitor whose /detect signals report a chosen running peak."""

    def __init__(self, peak_a=0):
        super().__init__()
        self.peak_a = int(peak_a)

    def signals(self, emitted):
        return {"motion_a": 0, "motion_b": None, "peak_a": int(self.peak_a), "peak_b": None,
                "thresh_a": 40, "thresh_b": 139, "driver": "maxcam"}


class _SureModel:
    source = "model"

    def propose(self, frames, prev=None):
        return Proposal(contact_mm={"x": 0.0, "y": 103.0}, source="model", confidence=0.91)


def _events(tmp_path):
    rows = []
    for p in tmp_path.rglob("events-*.jsonl"):
        rows += [json.loads(line) for line in p.read_text().splitlines() if line.strip()]
    return rows


def _client(tmp_path, *, mon, step3=None, model=None, capture=None, batch=True, allows=None):
    app = create_app(str(tmp_path), capture_fn=capture or _dart, ts_fn=lambda: "1",
                     submitter=_Sub(), throw_source=model or _Model(), monitor=mon,
                     batch_review=batch)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "player": "ann", "config": {"rounds": 3}})
    pipe = app.state.test_hooks["pipe"]
    st = app.state.test_hooks["st"]
    if step3 is not None:
        pipe.geom_arbiter, pipe.wire_refine, pipe.step3 = _Geo(), _Refiner(), step3
    if allows is not None:
        class Port(_Port):
            def allows_scoring(self):
                return allows[0]
        pipe.ctx.match_port = Port()
    return cl, st, pipe


def _park_and_flush(cl, st, pipe, allows, step3):
    """Early dart parked at conf 0.951, then flushed into the held visit."""
    stamp = {"mode": "live", "state": "ok", "start": "geom", "strong_cams": 2}
    step3.live = (T1, stamp, False, 0.951)
    allows[0] = False
    parked = cl.post("/detect").json()
    assert parked.get("parked") is True, parked
    assert len(st.pending_out_of_turn) == 1
    allows[0] = True
    assert pipe.settle_out_of_turn() == 1
    assert len(st.held) == 1 and st.held[0]["arb"]["out_of_turn"] is True
    assert st.out_of_turn_last["outcome"] == "played"


def test_detect_now_after_flushed_early_dart_does_not_hold_a_zero_conf_phantom(tmp_path):
    """The field visit: early dart already held, peak 0, Step 3 confidence 0.0 / no_position."""
    mon = _PeakMon(peak_a=0)
    allows = [True]
    stamp_ok = {"mode": "live", "state": "ok", "start": "geom", "strong_cams": 2}
    step3 = _Step3(live=(T1, stamp_ok, False, 0.951))
    held_board = _dart()
    cl, st, pipe = _client(tmp_path, mon=mon, step3=step3, capture=lambda: held_board,
                           allows=allows)
    _park_and_flush(cl, st, pipe, allows, step3)
    n_held = len(st.held)
    step3.live = (None, {"mode": "live", "state": "no_start", "start": "none"}, True, 0.0)
    out = cl.post("/detect").json()
    assert out["committed"] is False
    assert out["proposal"]["contact_mm"] is None
    assert out.get("already_held") is True
    assert len(st.held) == n_held, "Detect now must not invent a phantom dart"
    declined = [e for e in _events(tmp_path) if e["type"] == "detect_declined"]
    assert declined and declined[-1]["reason"] == "no_new_dart"
    assert declined[-1]["already_held"] is True and declined[-1]["peak_a"] == 0
    holds = [e for e in _events(tmp_path) if e["type"] == "hold"]
    assert all(float(h.get("confidence") or 0) != 0.0 for h in holds)


def test_detect_now_refuses_zero_motion_zero_confidence_without_an_early_dart(tmp_path):
    """peak 0 + confidence 0.0 is a phantom even on an empty visit."""
    mon = _PeakMon(peak_a=0)
    stamp = {"mode": "live", "state": "no_start", "start": "none"}
    step3 = _Step3(live=(None, stamp, True, 0.0))
    cl, st, _pipe = _client(tmp_path, mon=mon, step3=step3)
    out = cl.post("/detect").json()
    assert out["committed"] is False
    assert out["proposal"]["contact_mm"] is None
    assert "already_held" not in out
    assert st.held == []
    declined = [e for e in _events(tmp_path) if e["type"] == "detect_declined"]
    assert declined and declined[-1]["reason"] == "no_new_dart"
    assert declined[-1]["already_held"] is False


def test_detect_now_still_holds_a_genuine_dart_motion_missed(tmp_path):
    """Detect now's job: a real dart with real confidence, even when peak is 0."""
    mon = _PeakMon(peak_a=0)
    stamp = {"mode": "live", "state": "ok", "start": "geom", "strong_cams": 3}
    step3 = _Step3(live=(T1, stamp, False, 0.92))
    cl, st, _pipe = _client(tmp_path, mon=mon, step3=step3, model=_Model(forbid=True))
    out = cl.post("/detect").json()
    assert out["committed"] is False
    assert len(st.held) == 1
    assert st.held[0]["proposed"] == T1
    assert float(st.held[0]["confidence"]) == 0.92
    assert not [e for e in _events(tmp_path) if e["type"] == "detect_declined"]


def test_detect_now_still_holds_a_genuine_dart_with_motion(tmp_path):
    mon = _PeakMon(peak_a=300)
    cl, st, pipe = _client(tmp_path, mon=mon, model=_SureModel())
    pipe.step3 = None
    out = cl.post("/detect").json()
    assert out["committed"] is False and len(st.held) == 1
    assert st.held[0]["proposed"] == {"x": 0.0, "y": 103.0}


def test_detect_now_still_records_a_real_no_position_dart(tmp_path):
    """A no-position MISS with genuine (non-zero) confidence is a real dart, not a phantom."""
    class NoIdea:
        source = "model"

        def propose(self, frames, prev=None):
            return Proposal(contact_mm={"x": 6.6, "y": 2.3}, source="model", confidence=0.043,
                            no_position=True, raw={"miss_mass": 0.562, "no_position": True})

    mon = _PeakMon(peak_a=0)
    app = create_app(str(tmp_path), capture_fn=_empty, ts_fn=lambda: "1",
                     throw_source=NoIdea(), monitor=mon, batch_review=False)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})
    app.state.test_hooks["pipe"].step3 = None
    d = cl.post("/detect").json()
    assert d["committed"] is True
    assert d["score"] == "MISS" and d["contact_mm"] is None


def test_detect_now_after_flush_still_holds_the_next_real_dart(tmp_path):
    """After the early dart is held, Detect now still scores a later dart the model can see."""
    mon = _PeakMon(peak_a=0)
    allows = [True]
    stamp_ok = {"mode": "live", "state": "ok", "start": "geom", "strong_cams": 2}
    step3 = _Step3(live=(T1, stamp_ok, False, 0.951))
    cl, st, pipe = _client(tmp_path, mon=mon, step3=step3, allows=allows)
    _park_and_flush(cl, st, pipe, allows, step3)
    step3.live = (T1, stamp_ok, False, 0.88)
    out = cl.post("/detect").json()
    assert out["committed"] is False
    assert len(st.held) == 2
    assert float(st.held[1]["confidence"]) == 0.88
