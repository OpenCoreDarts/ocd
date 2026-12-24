"""An early dart (thrown on the opponent's turn) goes through the same scoring stack as a dart in
turn.

Until 0.11.73 a parked dart got TipNet's point alone: no geometry arbiter, no refiner, no Step 3,
and the flush dropped the arbitration record (TipNet said T20, the arbiter's three lines and the
refiner said T1)."""
import math
from types import SimpleNamespace

import pytest

import trainer.params as params
from trainer.tests.test_match_port import _Port
from trainer.tests.test_release_cooldown import _SpyMon, _dart, _rig
from trainer.throw_source import Proposal

T20 = {"x": 0.0, "y": 103.0}
T1 = {"x": round(103.0 * math.sin(math.radians(18)), 3), "y": round(103.0 * math.cos(math.radians(18)), 3)}


class _Model:
    """TipNet stand-in: proposes T20 at a set confidence; counts its calls."""
    source = "model"

    def __init__(self, conf=0.9, no_position=False, forbid=False):
        self.conf, self.npos, self.forbid, self.calls = conf, no_position, forbid, []

    def propose(self, frames, prev=None):
        if self.forbid:
            raise AssertionError("TipNet must not run when Step 3 is live")
        self.calls.append((frames, prev))
        return Proposal(contact_mm=dict(T20), source="model", confidence=self.conf,
                        no_position=self.npos, raw={"miss_mass": 0.01})


class _Geo:
    """Geometry arbiter stand-in: its three lines say T1."""
    def __init__(self, serve=T1):
        self.serve, self.starts, self.finished = serve, [], 0

    def start(self, frames, prev, cal_key=None):
        self.starts.append((frames, prev))
        return SimpleNamespace(thread=object())

    def finish(self, job, tip, head=None):
        self.finished += 1
        return dict(self.serve), {"estimator": "geom", "answered": True, "rule": "three"}

    def refiner_context(self, job):
        return None, []

    def status(self):
        return {"fake": True}

    def learn_bias(self, *a, **k):
        pass

    def _geometry_fn(self):
        return None


class _Refiner:
    enabled, mode = True, "serve"

    def __init__(self):
        self.calls = 0

    def apply(self, frames, prev, served, p, arb, est=None, tips=None):
        self.calls += 1
        arb["refiner"] = {"state": "ok", "p": 0.977}
        return served

    def status(self):
        return {"fake": True}


class _Step3:
    """Step 3 stand-in. Shadow: records submit(). Live: score_live returns the set answer."""
    def __init__(self, live=None):
        self.live = live
        self.enabled = live is None
        self.is_live = live is not None
        self.submitted, self.live_prev = [], []

    def status(self):
        return {"fake": True}

    def submit(self, frames, prev, arb, served, arbiter, job, no_position=False):
        self.submitted.append(arb)

    def score_live(self, frames, prev, arbiter, cal_key=None, start_geom_fn=None):
        self.live_prev.append(prev)
        assert self.live is not None, "score_live is only called on a live Step 3"
        served, stamp, npos, conf = self.live
        return (dict(served) if served else None), {"estimator": "step3", "step3": dict(stamp)}, npos, conf


def _early_rig(tmp_path, *, model=None, step3=None, geo=True):
    mon = _SpyMon()
    _cl, st, pipe = _rig(tmp_path, mon, model=model or _Model())
    allows = [False]

    class Port(_Port):
        def allows_scoring(self):
            return allows[0]
    pipe.ctx.match_port = Port()
    pipe.geom_arbiter = _Geo() if geo else None
    pipe.wire_refine = _Refiner()
    pipe.step3 = step3 or _Step3()
    return mon, st, pipe, allows


def _two_darts():
    """The board after a second dart beside the first."""
    import cv2
    f = _dart()
    for c in f:
        cv2.rectangle(f[c], (600, 300), (640, 420), (200, 200, 200), -1)
    return f


def _throw_early(mon, pipe, frames=None):
    mon.arm(frames if frames is not None else _dart(), landed_at=7.0, peak=300)
    out = pipe.decide_once()
    assert out.get("waiting_turn") is True, out
    return out


def test_an_early_dart_is_arbitrated_refined_and_shadowed_like_one_in_turn(tmp_path):
    mon, st, pipe, allows = _early_rig(tmp_path)
    _throw_early(mon, pipe)
    assert len(st.pending_out_of_turn) == 1
    e = st.pending_out_of_turn[0]
    assert e["contact_mm"] == T1, "the arbiter's three lines, not TipNet's T20"
    assert pipe.geom_arbiter.finished == 1 and pipe.wire_refine.calls == 1
    assert pipe.step3.submitted and pipe.step3.submitted[0] is e["arb"]
    assert e["arb"]["out_of_turn"] is True and e["arb"]["refiner"]["p"] == 0.977
    assert e["miss_mass"] == 0.01 and e["no_position"] is False

    allows[0] = True
    assert pipe.settle_out_of_turn() == 1
    h = st.held[0]
    assert h["proposed"] == T1 and h["arb"] is e["arb"], "the record reaches the visit uncopied"
    e["arb"]["step3"] = {"state": "ok", "field": 1}       # the shadow's fill, landing after the flush
    assert st.held[0]["arb"]["step3"]["field"] == 1
    assert h["miss_mass"] == 0.01


def test_an_early_dart_with_step3_live_never_calls_tipnet(tmp_path):
    stamp = {"mode": "live", "state": "ok", "start": "coarse", "strong_cams": 3}
    s3 = _Step3(live=(T1, stamp, False, 0.92))
    mon, st, pipe, allows = _early_rig(tmp_path, model=_Model(forbid=True), step3=s3)
    _throw_early(mon, pipe)
    e = st.pending_out_of_turn[0]
    assert e["source"] == "step3" and e["contact_mm"] == T1 and e["arb"]["estimator"] == "step3"
    allows[0] = True
    assert pipe.settle_out_of_turn() == 1
    assert st.held[0]["source"] == "step3" and st.held[0]["arb"]["out_of_turn"] is True


@pytest.mark.parametrize("stamp, served, npos, conf, parked, outcome", [
    ({"state": "no_start", "start": "none"}, None, True, 0.0, False, "no_tip"),
    ({"state": "ok", "start": "tips_any", "strong_cams": 1}, T1, False, 0.9, False, "uncertain"),
    ({"state": "ok", "start": "tips_probe", "strong_cams": 1}, T1, False, 0.9, False, "uncertain"),
    # one camera at its clip passes the coarse vote, and percam_point takes one strong view
    ({"state": "ok", "start": "coarse", "strong_cams": 1}, T1, False, 0.9, False, "uncertain"),
    ({"state": "ok", "start": "coarse", "strong_cams": 2}, T1, False, 0.9, True, "parked"),
    ({"state": "ok", "start": "geom", "strong_cams": 0}, T1, False, 0.9, True, "parked"),
    ({"state": "ok", "start": "tips_agree", "strong_cams": 0}, T1, False, 0.9, True, "parked"),
    ({"state": "ok", "start": "geom", "strong_cams": 3}, None, True, 0.9, False, "uncertain"),
    ({"state": "ok", "start": "coarse", "strong_cams": 3}, T1, False, 0.05, False, "uncertain"),
])
def test_step3_live_parks_an_early_dart_only_on_two_cameras(tmp_path, stamp, served, npos, conf,
                                                            parked, outcome):
    s3 = _Step3(live=(served, {"mode": "live", **stamp}, npos, conf))
    mon, st, pipe, _allows = _early_rig(tmp_path, model=_Model(forbid=True), step3=s3)
    _throw_early(mon, pipe)
    assert (len(st.pending_out_of_turn) == 1) is parked, st.pending_out_of_turn
    assert st.out_of_turn_last["outcome"] == outcome


@pytest.mark.parametrize("conf, npos", [(0.05, False), (0.9, True)])
def test_a_vague_early_dart_is_refused_before_arbitration(tmp_path, conf, npos):
    """Geometry may not turn the opponent's arm into a dart, and nothing downstream runs on it."""
    mon, st, pipe, _allows = _early_rig(tmp_path, model=_Model(conf=conf, no_position=npos))
    _throw_early(mon, pipe)
    assert st.pending_out_of_turn == [] and st.out_of_turn_last["outcome"] == "uncertain"
    assert pipe.geom_arbiter.finished == 0 and pipe.wire_refine.calls == 0
    assert pipe.step3.submitted == []


def test_the_second_early_dart_diffs_against_the_first(tmp_path):
    mon, st, pipe, allows = _early_rig(tmp_path)
    _throw_early(mon, pipe)
    first = st.pending_out_of_turn[0]["frames"]
    _throw_early(mon, pipe, _two_darts())
    assert len(st.pending_out_of_turn) == 2
    assert pipe.geom_arbiter.starts[1][1] is first and pipe.st.throw_source.calls[1][1] is first
    a0, a1 = (e["arb"] for e in st.pending_out_of_turn)
    assert a0 is not a1
    allows[0] = True
    assert pipe.settle_out_of_turn() == 2
    assert [h["arb"] for h in st.held] == [a0, a1]


def test_step3_live_sees_the_parked_dart_as_the_reference_too(tmp_path):
    stamp = {"mode": "live", "state": "ok", "start": "geom", "strong_cams": 2}
    s3 = _Step3(live=(T1, stamp, False, 0.9))
    mon, st, pipe, _allows = _early_rig(tmp_path, model=_Model(forbid=True), step3=s3)
    _throw_early(mon, pipe)
    _throw_early(mon, pipe, _two_darts())
    assert s3.live_prev[1] is st.pending_out_of_turn[0]["frames"]


def _detect_client(tmp_path, allows):
    from fastapi.testclient import TestClient
    from trainer.server import create_app
    from trainer.tests.test_release_cooldown import _Sub, _empty
    seq = iter([_empty()])
    app = create_app(str(tmp_path), capture_fn=lambda: next(seq, _dart()), ts_fn=lambda: "1",
                     submitter=_Sub(), throw_source=_Model(), monitor=None, batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "player": "ann", "config": {"rounds": 3}})

    class Port(_Port):
        def allows_scoring(self):
            return allows[0]
    pipe = app.state.test_hooks["pipe"]
    pipe.ctx.match_port = Port()
    pipe.geom_arbiter, pipe.wire_refine, pipe.step3 = _Geo(), _Refiner(), _Step3()
    return cl, app.state.test_hooks["st"], pipe


def test_detect_now_off_turn_parks_through_the_same_stack(tmp_path):
    allows = [False]
    cl, st, pipe = _detect_client(tmp_path, allows)
    assert cl.post("/detect").json()["parked"] is True
    e = st.pending_out_of_turn[0]
    assert e["contact_mm"] == T1 and e["arb"]["out_of_turn"] is True
    allows[0] = True
    assert pipe.settle_out_of_turn() == 1 and st.held[0]["arb"] is e["arb"]


def test_detect_now_in_turn_is_arbitrated_as_before(tmp_path):
    allows = [True]
    cl, st, pipe = _detect_client(tmp_path, allows)
    out = cl.post("/detect").json()
    assert out["committed"] is False and len(st.held) == 1
    h = st.held[0]
    assert h["proposed"] == T1 and "out_of_turn" not in h["arb"], "an in-turn dart is not stamped early"
    assert pipe.geom_arbiter.finished == 1 and pipe.wire_refine.calls == 1 and pipe.step3.submitted


def test_the_early_dart_guard_floor_is_still_the_param(monkeypatch, tmp_path):
    monkeypatch.setattr(params, "OOT_MIN_CONF", 0.95)
    mon, st, pipe, _allows = _early_rig(tmp_path, model=_Model(conf=0.9))
    _throw_early(mon, pipe)
    assert st.pending_out_of_turn == []
