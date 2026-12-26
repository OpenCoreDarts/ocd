"""TipNet v2 step 3 in shadow (trainer/pipeline/step3_shadow.py): the path without the old model is
stamped beside the dart, never served, never touches the refiner's books, and its absence is harmless."""
import sys
import threading
import time
from types import SimpleNamespace

import numpy as np

from trainer.field_mass import MISS_FIELD, field_of
from trainer.pipeline import step3_shadow

H = np.array([[0.5, 0.0, -320.0], [0.0, -0.5, 280.0], [0.0, 0.0, 1.0]], dtype=np.float64)   # px (640,360) = (0,100) mm


def _frames(seed):
    rng = np.random.default_rng(seed)
    return {c: rng.integers(1, 255, (720, 1280, 3), dtype=np.uint8) for c in (0, 1, 2)}


def _dart_frames(pt_mm=(0.0, 103.0)):
    """Uniform background + bright synthetic dart tip at `pt_mm` across all 3 cameras so CoarseVoteFinder fires."""
    prv = {c: np.full((720, 1280, 3), 40, dtype=np.uint8) for c in (0, 1, 2)}
    cur = {c: prv[c].copy() for c in (0, 1, 2)}
    uv = np.linalg.inv(H) @ np.array([float(pt_mm[0]), float(pt_mm[1]), 1.0])
    u0, v0 = int(round(uv[0] / uv[2])), int(round(uv[1] / uv[2]))
    for c in (0, 1, 2):
        cur[c][v0 - 4 : v0 + 5, u0 - 4 : u0 + 5] = 220
    return cur, prv


class _Net:
    """Puts the tip at the same crop pixel in every view."""
    def __init__(self, conf=0.9):
        self.conf, self.calls = conf, 0
        self._uv = np.array([80.0, 80.0])                  # the crop centre: the start point itself

    def predict(self, x):
        self.calls += 1
        v = x.shape[0]
        return np.zeros((v, 2), np.float32) + self._uv, np.tile([0.0, 1.0], (v, 1)).astype(np.float32), \
            np.full(v, self.conf, np.float32)


class _Ref:
    def __init__(self, pick=0, p=0.95):
        self.pick, self.p, self.calls = pick, p, 0

    def predict(self, inputs):
        self.calls += 1
        assert inputs["cand_feat"][:, 10].sum() == 0          # no head masses: the old model's hints are off
        probs = np.full(6, (1 - self.p) / 5, np.float32)
        probs[self.pick] = self.p
        return {"probs": probs}


class _Job:
    def __init__(self, est, ms=80.0, done=True):
        self.est, self.err, self.phi, self.ms, self.cal_key = est, None, 0.0, ms, "c1"
        self.thread = object()
        self.done = threading.Event()
        if done:
            self.done.set()


class _Arbiter:
    def __init__(self, bias_mm=0.0):
        self.bias_mm = float(bias_mm)

    def bias_status(self, cal_key):
        return {"bias_mm": self.bias_mm}


def _est(tip=(0.0, 103.0), answered=True, ends=()):
    cams = [SimpleNamespace(raw_tip_end_mm=np.array(e, float), tip_end_mm=None) for e in ends]
    return SimpleNamespace(answered=answered, tip_mm=np.array(tip, float) if answered else None,
                           rule="three", spread_mm=1.0, cams=cams)


def _mk(net=None, ref=None, geometry=True, wait_geometry_s=2.0):
    logs = []
    s = step3_shadow.Step3Shadow("shadow", "unused.onnx", "unused.onnx",
                                 geometry_fn=(lambda: ({0: H, 1: H, 2: H}, None)) if geometry else (lambda: None),
                                 elog=lambda ev, **k: logs.append((ev, k)),
                                 wait_geometry_s=wait_geometry_s,
                                 session_factory=lambda p: net or _Net(), refiner_factory=lambda p: ref or _Ref())
    return s, logs


def _run(s, est, served={"x": 0.0, "y": 103.0}, npos=False, frames=None, arbiter=None, job=None):
    arb = {"estimator": "geom", "refiner": {"state": "ok", "served": False}}
    if frames is None:
        fr = _frames(1)
        cur, prv = fr, fr                                   # identical frames -> no coarse peak -> classical fallback
    else:
        cur, prv = frames
    s.submit(cur, prv, arb, served, arbiter or _Arbiter(), job or _Job(est), no_position=npos)
    assert s.drain(10.0)
    return arb


def test_start_point_prefers_geometry_then_agreeing_tip_ends():
    p, src = step3_shadow.start_point(_est(), 0.0, 0.0)
    assert src == "geom" and p is not None and abs(p[1] - 103.0) < 1e-6
    p, src = step3_shadow.start_point(_est(answered=False, ends=[(0, 80), (2, 82), (90, -90)]), 0.0, 0.0)
    assert src == "tips_agree" and p is not None and abs(p[0] - 1.0) < 1e-6
    p, src = step3_shadow.start_point(_est(answered=False, ends=[(0, 80), (90, -90), (-120, 10)]), 0.0, 0.0)
    assert src == "tips_any"
    assert step3_shadow.start_point(_est(answered=False), 0.0, 0.0) == (None, "none")
    assert step3_shadow.start_point(None, 0.0, 0.0) == (None, "none")


def test_shadow_stamps_its_field_and_leaves_the_served_dart_and_the_refiner_alone():
    net = _Net()
    net._uv = np.array([80.0, 80.0])                       # the crop centre: the start point itself
    s, logs = _mk(net=net, ref=_Ref(pick=1))
    arb = _run(s, _est())
    st = arb["step3"]
    assert st["state"] == "ok" and st["start"] == "geom" and st["geom_ms"] == 80.0
    assert st["served"] == field_of(0.0, 103.0) and st["step3"] == field_of(0.0, 103.0)
    assert st["field"] != st["served"] and st["p"] == 0.95 and st["cams"] == 3
    assert arb["refiner"] == {"state": "ok", "served": False}  # not the refiner's stamp
    assert s.status()["ok"] == 1 and s.status()["differs"] == 1
    assert [ev for ev, _ in logs] == ["step3"]


def test_a_refiner_flip_below_its_min_p_is_stamped_not_taken():
    """The live refiner's rule (DT_WIRE_REFINER_MIN_P, wire_refine.py): both of Step 3's
    flips under 0.60 were wrong (SI18 -> SI4 at 0.545, SI7 -> T16 at 0.341)."""
    net = _Net()
    net._uv = np.array([80.0, 80.0])
    s, _ = _mk(net=net, ref=_Ref(pick=1, p=0.55))
    st = _run(s, _est())["step3"]
    assert st["gated"] is True and st["field"] == st["step3"] and st["ref_field"] != st["step3"]
    assert st["p"] == 0.55 and s.status()["differs"] == 0
    s, _ = _mk(net=net, ref=_Ref(pick=1, p=0.61))
    st = _run(s, _est())["step3"]
    assert st["gated"] is False and st["field"] == st["ref_field"] != st["step3"]


def _step3_at(tip, pick, p):
    net = _Net()
    net._uv = np.array([80.0, 80.0])
    s, _ = _mk(net=net, ref=_Ref(pick=pick, p=p))
    return _run(s, _est(tip=tip), served={"x": float(tip[0]), "y": float(tip[1])})["step3"]


def test_a_miss_onto_the_board_below_the_onto_board_threshold_is_gated():
    """A dart the first estimate placed outside the scoring area is moved inside only
    when the refiner is sure: a wrong move gives points for a miss."""
    assert field_of(0.0, 175.0) == MISS_FIELD
    st = _step3_at((0.0, 175.0), pick=1, p=0.85)
    assert st["step3"] == MISS_FIELD
    assert st["gated"] is True and st["field"] == MISS_FIELD
    assert st["ref_field"] != MISS_FIELD and st["p"] == 0.85
    assert st["gate"] == "onto_board"


def test_a_miss_onto_the_board_at_or_above_the_onto_board_threshold_is_taken():
    st = _step3_at((0.0, 175.0), pick=1, p=0.95)
    assert st["step3"] == MISS_FIELD
    assert st["gated"] is False and st["field"] == st["ref_field"] != MISS_FIELD
    assert st.get("gate") is None


def test_a_board_to_board_change_at_0_70_is_still_taken():
    st = _step3_at((0.0, 103.0), pick=1, p=0.70)
    assert st["step3"] != MISS_FIELD and st["ref_field"] != MISS_FIELD
    assert st["gated"] is False and st["field"] == st["ref_field"] != st["step3"]


def test_a_board_to_miss_change_at_0_70_is_still_taken():
    assert field_of(0.0, 168.0) != MISS_FIELD
    st = _step3_at((0.0, 168.0), pick=2, p=0.70)
    assert st["step3"] != MISS_FIELD and st["ref_field"] == MISS_FIELD
    assert st["gated"] is False and st["field"] == MISS_FIELD


def test_the_onto_board_threshold_follows_params(monkeypatch):
    from trainer import params
    monkeypatch.setattr(params, "WIRE_REFINER_MIN_P_ONTO_BOARD", 0.80)
    taken = _step3_at((0.0, 175.0), pick=1, p=0.85)
    assert taken["gated"] is False and taken["field"] == taken["ref_field"] != MISS_FIELD
    monkeypatch.setattr(params, "WIRE_REFINER_MIN_P_ONTO_BOARD", 0.90)
    held = _step3_at((0.0, 175.0), pick=1, p=0.85)
    assert held["gated"] is True and held["field"] == MISS_FIELD and held["gate"] == "onto_board"


def test_coarse_fast_path_skips_classical_wait_and_applies_radial_bias():
    # Dart at (0.0, 100.5) is inside T20 after bias_mm=-2.5 shifts radially outward to (0.0, 103.0)
    # whereas unshifted (0.0, 100.5) is also near T20 inner wire; test (0.0, 96.5) -> +2.5 -> (0.0, 99.0) = T20!
    assert field_of(0.0, 96.5) != field_of(0.0, 103.0)
    assert field_of(0.0, 101.5) == field_of(0.0, 103.0)
    cur, prv = _dart_frames((0.0, 96.5))
    net = _Net(conf=0.9)
    ref = _Ref(pick=0)
    s, _ = _mk(net=net, ref=ref, wait_geometry_s=0.5)
    job = _Job(_est(), done=False)                          # classical geometry NEVER finishes
    t0 = time.perf_counter()
    arb = _run(s, _est(), served={"x": 0.0, "y": 103.0}, frames=(cur, prv), arbiter=_Arbiter(bias_mm=-5.0), job=job)
    elapsed = time.perf_counter() - t0
    st = arb["step3"]
    assert elapsed < 0.3                                    # did NOT wait on job.done (wait_geometry_s=0.5)!
    assert st["state"] == "ok" and st["start"] == "coarse"
    assert st["geom_ms"] is None and st["coarse_ms"] is not None
    assert st["step3"] == field_of(0.0, 103.0)              # radial bias shifted (0, 96.5) -> (0, 101.5) = T20
    assert net.calls == 1 and ref.calls == 1


def test_coarse_reject_falls_back_to_geometry_and_applies_radial_bias():
    class RejectCoarse(_Net):
        def predict(self, x):
            self.calls += 1
            v = x.shape[0]
            # Reject first coarse candidate, accept classical fallback on second call
            cf = 0.05 if self.calls == 1 else 0.9
            return np.zeros((v, 2), np.float32) + self._uv, np.tile([0.0, 1.0], (v, 1)).astype(np.float32), \
                np.full(v, cf, np.float32)

    cur, prv = _dart_frames((0.0, 96.5))
    net = RejectCoarse()
    s, _ = _mk(net=net, ref=_Ref(pick=0))
    # Geometry sits at raw (0, 96.5), start_point shifts with bias=-5 -> (0, 101.5), PerCam confirms and shifts again?
    # Note: PerCam predicts raw board-plane tip (0, 96.5) -> radial shift -5 -> (0, 101.5) = T20.
    # Here mock _Net returns crop centre (which is p0 = shifted (0, 101.5)), still T20 after shift.
    arb = _run(s, _est(tip=(0.0, 96.5)), frames=(cur, prv), arbiter=_Arbiter(bias_mm=-5.0))
    st = arb["step3"]
    assert st["state"] == "ok" and st["start"] == "geom" and st["geom_ms"] == 80.0
    assert st["coarse_ms"] is not None and net.calls == 2


def test_scattered_tips_any_with_low_conf_percam_scores_miss_without_refiner():
    net = _Net(conf=0.05)                                   # PerCam rejects all views
    ref = _Ref(pick=0)
    s, logs = _mk(net=net, ref=ref)
    est = _est(answered=False, ends=[(0, 80), (90, -90), (-120, 10)])
    arb = _run(s, est, served={"x": 0.0, "y": 210.0})
    st = arb["step3"]
    assert st["state"] == "ok" and st["start"] == "tips_any"
    assert st["step3"] == MISS_FIELD and st["field"] == MISS_FIELD and st["p"] is None
    assert ref.calls == 0                                   # refiner never runs on empty surround
    assert s.status()["ok"] == 1 and s.status()["differs"] == 0
    assert [ev for ev, _ in logs] == ["step3"]


def test_a_live_no_evidence_miss_is_served_with_no_point_and_no_confidence():
    """An S18 the board scored M: scattered tip ends, every one
    rejected by PerCam, so live Step 3 serves a MISS with no point. That is a guess, not a sighting:
    confidence 0.0 like no_start, never the 1.0 it was held and stored with."""
    s, _ = _mk(net=_Net(conf=0.05))                          # PerCam rejects every view
    fr = _frames(1)                                          # identical frames: no coarse peak
    est = _est(answered=False, ends=[(0, 80), (90, -90), (-120, 10)])
    s.mode = "live"
    out = s.score_live(fr, fr, _Arbiter(), cal_key="c1", start_geom_fn=lambda: _Job(est))
    assert out is not None
    served, arb, npos, conf = out
    assert arb["step3"]["start"] == "tips_any" and arb["step3"]["name"] == "MISS"
    assert served is None and npos is True
    assert conf == 0.0


def test_a_no_evidence_miss_stamps_what_the_board_showed_inside_the_double():
    """A dart in SO5
    was served a MISS with no point. The coarse vote's peaks sat on the number ring (r 206-208 mm)
    and every tip end lay past the probe radius, so nothing was probed at all. The exit now says so:
    how many tip ends it probed, and the coarse vote's best score INSIDE the double ring, which is
    what tells "a dart-shaped change on the board" from "a dart stuck outside the scoring area".
    Nothing served changes: still a MISS, no point, confidence 0.0."""
    cur, prv = _dart_frames((0.0, 103.0))                    # a change inside the double on all 3 cameras
    s, _ = _mk(net=_Net(conf=0.05))                          # PerCam rejects every start
    s.mode = "live"
    far = _est(answered=False, ends=[(215, 0), (0, -230), (-260, 40)])   # every tip end past 210 mm
    served, arb, npos, conf = s.score_live(cur, prv, _Arbiter(), cal_key="c1", start_geom_fn=lambda: _Job(far))
    st = arb["step3"]
    assert st["start"] == "tips_any" and st["name"] == "MISS"
    assert served is None and npos is True and conf == 0.0    # served exactly as before
    assert st["tips_probed"] == 0
    assert st["board_peak"] > 20.0

    fr = _frames(1)                                          # identical frames: nothing changed anywhere
    near = _est(answered=False, ends=[(0, 80), (90, -90), (-120, 10)])
    s2, _ = _mk(net=_Net(conf=0.05))
    s2.mode = "live"
    _, arb2, _, _ = s2.score_live(fr, fr, _Arbiter(), cal_key="c1", start_geom_fn=lambda: _Job(near))
    assert arb2["step3"]["tips_probed"] == 3
    assert arb2["step3"]["board_peak"] == 0.0


def test_no_start_point_is_stamped_and_a_no_position_dart_counts_as_a_miss():
    s, _ = _mk()
    arb = _run(s, _est(answered=False), npos=True)
    assert arb["step3"]["state"] == "no_start" and arb["step3"]["served"] == MISS_FIELD
    assert s.status()["no_start"] == 1


def test_a_failing_model_is_stamped_and_never_raised():
    class Boom(_Net):
        def predict(self, x):
            raise RuntimeError("no")
    s, logs = _mk(net=Boom())
    arb = _run(s, _est())
    assert arb["step3"]["state"] == "error" and "RuntimeError" in arb["step3"]["err"]
    assert ("error" in [ev for ev, _ in logs])


def test_missing_files_or_a_slim_install_turn_it_off(tmp_path, monkeypatch, capsys):
    s = step3_shadow.Step3Shadow("shadow", str(tmp_path / "a.onnx"), str(tmp_path / "b.onnx"),
                                 geometry_fn=lambda: None, elog=lambda *a, **k: None)
    assert not s.enabled and "no model file" in capsys.readouterr().out
    arb = {}
    s.submit(_frames(1), _frames(2), arb, {"x": 0.0, "y": 0.0}, None, None)
    assert "step3" not in arb
    monkeypatch.setitem(sys.modules, "model.wire_crops", None)
    s2, _ = _mk()
    assert not s2.enabled
    assert step3_shadow.parse_mode("bogus") == "live" and step3_shadow.parse_mode("off") == "off"
    assert step3_shadow.parse_mode("shadow") == "shadow" and step3_shadow.parse_mode("") == "live"
    assert step3_shadow.parse_mode("live") == "live"


def test_tips_any_probes_individual_on_board_tip_ends_before_calling_miss():
    """When scattered tips_any median sits in empty
    space, probing individual on-board camera tip-ends rescues the dart before calling MISS."""
    class OnlyAtDart(_Net):
        def predict(self, x):
            self.calls += 1
            v = x.shape[0]
            # Reject scattered median (call 1), accept on-board tip probe (call 2 -> cam 0's end at (0, 103))
            cf = 0.92 if self.calls == 2 else 0.05
            return np.zeros((v, 2), np.float32) + self._uv, np.tile([0.0, 1.0], (v, 1)).astype(np.float32), \
                np.full(v, cf, np.float32)

    net = OnlyAtDart()
    ref = _Ref(pick=0)
    s, _ = _mk(net=net, ref=ref)
    # One on-board tip at (0, 103) = T20, one far on-board tip, one off-board (>210 mm) so median is empty
    est = _est(answered=False, ends=[(0.0, 103.0), (120.0, -50.0), (-260.0, 50.0)])
    arb = _run(s, est, served={"x": 0.0, "y": 103.0})
    st = arb["step3"]
    assert st["state"] == "ok" and st["start"] == "tips_probe"
    assert st["step3"] == field_of(0.0, 103.0) and st["field"] == field_of(0.0, 103.0)
    assert ref.calls == 1 and net.calls == 3                 # median + 2 on-board ends (skips r=265 > 210 mm)


def test_live_mode_scores_synchronously_without_tipnet_and_with_lazy_geometry_fallback():
    """DT_STEP3=live serves CoarseVoteFinder -> PerCamTipNet -> WireRefiner directly without
    calling TipNet v1, and starts classical geometry ONLY if coarse peaks reject."""
    cur, prv = _dart_frames((0.0, 103.0))
    net = _Net(conf=0.9)
    ref = _Ref(pick=0, p=0.97)
    logs = []
    s = step3_shadow.Step3Shadow(
        "live", "unused.onnx", "unused.onnx",
        geometry_fn=lambda: ({0: H, 1: H, 2: H}, None),
        elog=lambda ev, **k: logs.append((ev, k)),
        session_factory=lambda p: net, refiner_factory=lambda p: ref,
    )
    assert s.is_live
    geom_started = []
    out = s.score_live(cur, prv, _Arbiter(), cal_key="c1",
                       start_geom_fn=lambda: (geom_started.append(1) or _Job(_est())))
    assert out is not None
    served, arb, npos, conf = out
    assert not npos and served is not None and field_of(served["x"], served["y"]) == field_of(0.0, 103.0)
    assert arb["estimator"] == "step3" and arb["cal"] == "c1" and "step3_raw_mm" in arb
    assert arb["step3"]["mode"] == "live" and arb["step3"]["start"] == "coarse"
    assert conf == 0.97 and geom_started == []               # zero classical geometry on coarse hit!
    # In live mode, shadow submit() is a no-op
    arb2 = {}
    s.submit(cur, prv, arb2, served, _Arbiter(), None)
    assert "step3" not in arb2

    # When refiner picks another field, served point moves cleanly into that field
    ref_flip = _Ref(pick=1, p=0.92)
    s_flip = step3_shadow.Step3Shadow(
        "live", "unused.onnx", "unused.onnx",
        geometry_fn=lambda: ({0: H, 1: H, 2: H}, None),
        elog=lambda *a, **k: None,
        session_factory=lambda p: _Net(conf=0.9), refiner_factory=lambda p: ref_flip,
    )
    served2, arb_f, npos2, _ = s_flip.score_live(cur, prv, _Arbiter(), cal_key="c1")
    assert not npos2 and field_of(served2["x"], served2["y"]) == arb_f["step3"]["field"]
    assert arb_f["step3"]["field"] != arb_f["step3"]["step3"]

    # When coarse has no peak, classical geometry starts LAZILY
    fr_empty = _frames(7)
    geom_started2 = []
    out_fb = s.score_live(fr_empty, fr_empty, _Arbiter(), cal_key="c1",
                          start_geom_fn=lambda: (geom_started2.append(1) or _Job(_est((0.0, 103.0)))))
    assert out_fb is not None and len(geom_started2) == 1
    assert out_fb[1]["step3"]["start"] == "geom"

    # Error inside score_live returns None so caller falls back cleanly to legacy propose
    class Boom(_Net):
        def predict(self, x):
            raise RuntimeError("boom")
    s_err = step3_shadow.Step3Shadow(
        "live", "unused.onnx", "unused.onnx",
        geometry_fn=lambda: ({0: H, 1: H, 2: H}, None),
        elog=lambda ev, **k: logs.append((ev, k)),
        session_factory=lambda p: Boom(), refiner_factory=lambda p: _Ref(),
    )
    assert s_err.score_live(cur, prv, _Arbiter(), cal_key="c1") is None
    assert s_err.status()["error"] == 1


def test_detect_endpoint_serves_step3_live_without_calling_tipnet(tmp_path):
    """End-to-end: with DT_STEP3=live on the real app, POST /detect serves Stage 3 directly and
    never invokes the legacy TipNet v1 throw_source."""
    from fastapi.testclient import TestClient
    from trainer.server import create_app

    cur, prv = _dart_frames((0.0, 103.0))
    frames_seq = iter([prv, cur])
    propose_calls = []

    class ForbiddenLegacy:
        def propose(self, frames, prev):
            propose_calls.append(1)
            raise AssertionError("TipNet v1 must not run when DT_STEP3=live succeeds")

    app = create_app(
        str(tmp_path),
        capture_fn=lambda: next(frames_seq, cur),
        ts_fn=lambda: "1",
        throw_source=ForbiddenLegacy(),
        batch_review=True,
    )
    app.state.pipe.step3 = step3_shadow.Step3Shadow(
        "live", "unused.onnx", "unused.onnx",
        geometry_fn=lambda: ({0: H, 1: H, 2: H}, None),
        elog=lambda *a, **k: None,
        session_factory=lambda p: _Net(conf=0.9),
        refiner_factory=lambda p: _Ref(pick=0, p=0.96),
    )
    cl = TestClient(app)
    assert cl.post("/game/new", json={"mode": "x01", "config": {"start": 501, "players": ["ann"]}}).status_code == 200
    r = cl.post("/detect")
    assert r.status_code == 200, r.text
    assert propose_calls == []
    held = cl.get("/status").json()["held"]
    assert len(held) == 1 and held[0]["score"] == "T20"


def test_percam_point_rejects_bumped_camera_outlier_torch_free():
    """Torch-free CI coverage of model.wire_crops.percam_point outlier rejection."""
    from model.wire_crops import percam_point

    Hs = {0: H, 1: H, 2: H}
    true_pt = np.array([-16.0, 115.0])
    bumped = np.array([-21.0, 94.0])
    origins = np.zeros((3, 2), dtype=np.int32)
    tip_uv = np.zeros((3, 2), dtype=np.float32)
    for c, pt in ((0, true_pt), (1, bumped), (2, true_pt + np.array([-1.0, 1.5]))):
        uv = np.linalg.inv(Hs[c]) @ np.array([pt[0], pt[1], 1.0])
        uv = uv[:2] / uv[2]
        origins[c] = [int(uv[0]) - 80, int(uv[1]) - 80]
        tip_uv[c] = uv - origins[c]
    # Soft corroboration (cam2=0.38) rescues cam0+cam1 split
    p1 = percam_point(tip_uv, np.array([0.85, 0.83, 0.38]), [0, 1, 2], origins, Hs)
    assert p1 is not None and np.linalg.norm(p1 - true_pt) < 2.0
    # 3-strong outlier drop
    p3 = percam_point(tip_uv, np.array([0.85, 0.83, 0.72]), [0, 1, 2], origins, Hs)
    assert p3 is not None and np.linalg.norm(p3 - true_pt) < 2.0
    # Multi-view p0 tie-break when 3rd cam is occluded
    p_p0 = percam_point(tip_uv, np.array([0.85, 0.83, 0.10]), [0, 1, 2], origins, Hs,
                        p0=true_pt + np.array([1.5, -1.0]), p0_multiview=True)
    assert p_p0 is not None and np.linalg.norm(p_p0 - true_pt) < 2.0
    # Acceptance gate still requires max(conf) >= 0.50
    assert percam_point(tip_uv, np.array([0.45, 0.40, 0.38]), [0, 1, 2], origins, Hs) is None


def test_submit_never_waits_for_the_work():
    class Slow(_Net):
        def predict(self, x):
            time.sleep(0.3)
            return super().predict(x)
    net = Slow()
    net._uv = np.array([80.0, 80.0])
    s, _ = _mk(net=net)
    arb = {}
    fr = _frames(1)
    t = time.perf_counter()
    s.submit(fr, fr, arb, {"x": 0.0, "y": 103.0}, _Arbiter(), _Job(_est()))
    assert (time.perf_counter() - t) < 0.1 and arb["step3"]["state"] == "pending"
    assert s.drain(10.0) and arb["step3"]["state"] == "ok"


def test_a_camera_flagged_moved_is_left_out_of_step_3_and_the_stamp_says_so():
    """0.11.45: while the moved-camera check flags a camera, step 3 reads its point from the other
    two (shadow and live alike); the classical 3-line path is not touched."""
    net = _Net()
    s, _ = _mk(net=net, ref=_Ref(pick=0))
    s.withheld_fn = lambda: [1]
    arb = _run(s, _est())
    st = arb["step3"]
    assert st["state"] == "ok" and st["withheld"] == [1] and st["cams"] == 2
    s2, _ = _mk(net=_Net(), ref=_Ref(pick=0))
    s2.withheld_fn = lambda: []
    st2 = _run(s2, _est())["step3"]
    assert st2["cams"] == 3 and "withheld" not in st2
    s3, _ = _mk(net=_Net(), ref=_Ref(pick=0))
    s3.withheld_fn = lambda: 1 / 0                        # a broken check withholds nothing
    assert _run(s3, _est())["step3"]["cams"] == 3


def test_the_stamp_counts_the_cameras_whose_tip_was_sure():
    """A "coarse" start can rest on ONE camera: the vote scores one camera at
    its clip as 0.1 x 40 = 4 > min_score 2, and percam_point takes a single strong view. The early-
    dart guard needs the count, so every stamp carries `strong_cams`."""
    cur, prv = _dart_frames((0.0, 103.0))
    s, _ = _mk(net=_Net(conf=0.9))
    _served, arb, _npos, _conf = _live(s, cur, prv)
    assert arb["step3"]["start"] == "coarse" and arb["step3"]["strong_cams"] == 3

    one = {c: (cur[c] if c == 0 else prv[c].copy()) for c in (0, 1, 2)}   # only cam0 saw a change

    class OneSure(_Net):
        def predict(self, x):
            tip, side, conf = super().predict(x)
            conf[1:] = 0.05
            return tip, side, conf
    s1, _ = _mk(net=OneSure(conf=0.9))
    out = _live(s1, one, prv)
    assert out is not None
    st = out[1]["step3"]
    assert st["start"] == "coarse", st
    assert st["strong_cams"] == 1, "one sure camera is one camera, whatever the start label says"


def _live(s, cur, prv):
    s.mode = "live"
    return s.score_live(cur, prv, _Arbiter(), cal_key="c1")


def test_only_a_dart_step_3_served_counts_as_scored_without_a_camera():
    """The board says "scoring uses 2 cameras" only when Step 3 really
    served the dart without it. Live tells the moved-camera check what it left out on every dart it
    served (also an empty list: that ends the run); shadow serves nothing, so it tells nothing."""
    cur, prv = _dart_frames((0.0, 103.0))
    s, _ = _mk(net=_Net(conf=0.9))
    seen = []
    s.withheld_fn = lambda: [1]
    s.scored_fn = seen.append
    assert _live(s, cur, prv) is not None
    assert seen == [[1]]
    s.withheld_fn = lambda: []
    _live(s, cur, prv)
    assert seen == [[1], []]
    sh, _ = _mk(net=_Net(), ref=_Ref(pick=0))
    told = []
    sh.withheld_fn = lambda: [1]
    sh.scored_fn = told.append
    _run(sh, _est())
    assert told == []                                       # shadow: nothing served, nothing told
    nog, _ = _mk(net=_Net(), geometry=False)
    nog.withheld_fn = lambda: [1]
    nog.scored_fn = told.append
    assert _live(nog, cur, prv) is None and told == []      # legacy scored it with all three cameras
    broken, _ = _mk(net=_Net(conf=0.9))
    broken.withheld_fn = lambda: [1]
    broken.scored_fn = lambda w: 1 / 0                      # a broken listener never stops a dart
    assert _live(broken, cur, prv) is not None


def _projective_H(roll_deg: float, cx: float = 640.0, cy: float = 360.0, scale: float = 1.6) -> np.ndarray:
    """Realistic projective px->board_mm homography with non-zero perspective gradient and camera roll."""
    import math
    H_b2p_0 = np.array([[scale, 0.0, 0.0], [0.0, -scale, 0.0], [0.0, -0.0012, 1.0]], dtype=np.float64)
    rad = math.radians(roll_deg)
    c, s = math.cos(rad), math.sin(rad)
    R = np.array([[c, s, cx], [-s, c, cy], [0.0, 0.0, 1.0]], dtype=np.float64)
    return np.linalg.inv(R @ H_b2p_0)


def _dart_frames_H(H_boards: dict[int, np.ndarray], pt_mm=(0.0, 103.0)):
    prv = {c: np.full((720, 1280, 3), 40, dtype=np.uint8) for c in (0, 1, 2)}
    cur = {c: prv[c].copy() for c in (0, 1, 2)}
    for c in (0, 1, 2):
        uv = np.linalg.inv(H_boards[c]) @ np.array([float(pt_mm[0]), float(pt_mm[1]), 1.0])
        u0, v0 = int(round(uv[0] / uv[2])), int(round(uv[1] / uv[2]))
        cur[c][v0 - 3 : v0 + 4, u0 - 3 : u0 + 4] = 230
    return cur, prv


def test_live_step3_drives_turned_camera_through_percam_and_refiner_with_stamp_and_log(monkeypatch):
    """End-to-end live Step3Shadow with a 90-deg sideways camera: both PerCamTipNet and WireRefiner
    receive vertical-aligned crops & masks, board_mm roundtrips accurately, the turn angle is stamped
    on the throw and written to the decision log, and DT_CAM_VERT / DT_CAM_VERT_DEADZONE_DEG govern it."""
    from trainer import params

    assert params.CAM_VERT is True
    assert params.CAM_VERT_DEADZONE_DEG == 20.0

    pt_mm = (0.0, 103.0)                                    # center of T20
    H_mix = {0: _projective_H(0.0), 1: _projective_H(90.0), 2: _projective_H(180.0)}
    cur, prv = _dart_frames_H(H_mix, pt_mm)

    class _TipFindingNet:
        def __init__(self):
            self.seen_wards = []

        def predict(self, x):
            v = x.shape[0]
            self.seen_wards.append(x[:, 9:11, 0, 0].copy())
            tips = np.zeros((v, 2), np.float32)
            for k in range(v):
                adiff = x[k, 6:9].mean(axis=0)
                ys, xs = np.nonzero(adiff > 0.3)
                assert len(xs) > 0, "dart marker missing from PerCam crop"
                tips[k] = (float(xs.mean()), float(ys.mean()))
            return tips, np.tile([0.0, 1.0], (v, 1)).astype(np.float32), np.full(v, 0.95, np.float32)

    class _MaskCheckingRef:
        def __init__(self):
            self.seen_cam_meta = []
            self.marker_in_mask = []

        def predict(self, inputs):
            self.seen_cam_meta.append(inputs["cam_meta"].copy())
            for c in range(3):
                if inputs["cam_meta"][c, 0] > 0.5:
                    adiff = inputs["img"][c, 6:9].mean(axis=0)
                    vy, vx = np.unravel_index(int(np.argmax(adiff)), adiff.shape)
                    self.marker_in_mask.append(float(inputs["cand_masks"][c, 0, vy // 4, vx // 4]))
            probs = np.array([0.96, 0.01, 0.01, 0.01, 0.005, 0.005], np.float32)
            return {"probs": probs}

    logs = []
    net = _TipFindingNet()
    ref = _MaskCheckingRef()
    s = step3_shadow.Step3Shadow(
        "live", "unused.onnx", "unused.onnx",
        geometry_fn=lambda: (H_mix, None),
        elog=lambda ev, **k: logs.append((ev, k)),
        session_factory=lambda p: net, refiner_factory=lambda p: ref,
    )
    out = s.score_live(cur, prv, _Arbiter(), cal_key="c_rot")
    assert out is not None
    served, arb, npos, conf = out
    assert not npos and served is not None
    assert field_of(served["x"], served["y"]) == field_of(*pt_mm)
    assert np.hypot(served["x"] - pt_mm[0], served["y"] - pt_mm[1]) < 1.5
    # Both PerCamTipNet and WireRefiner saw vertical ward on every camera (including sideways cam 1)
    assert all(abs(float(w[1])) > 0.90 for batch in net.seen_wards for w in batch)
    assert all(abs(float(ref.seen_cam_meta[0][c, 2])) > 0.90 for c in range(3))
    # WireRefiner's T20 candidate mask aligned directly onto the rotated dart marker in all 3 views
    assert len(ref.marker_in_mask) == 3 and all(m > 0.5 for m in ref.marker_in_mask)
    # Turn angle stamped on the throw AND logged to the decision log
    st = arb["step3"]
    assert "cam_vert_deg" in st and st["cam_vert_deg"][0] == 0.0 and st["cam_vert_deg"][2] == 0.0
    assert abs(st["cam_vert_deg"][1]) == 90.0
    step3_logs = [k for ev, k in logs if ev == "step3"]
    assert len(step3_logs) == 1 and step3_logs[0]["cam_vert_deg"] == st["cam_vert_deg"]

    # Withholding sideways cam 1 leaves only upright cams 0 & 2 -> no turn stamped
    logs.clear()
    s.withheld_fn = lambda: [1]
    out_w = s.score_live(cur, prv, _Arbiter(), cal_key="c_rot")
    assert out_w is not None and "cam_vert_deg" not in out_w[1]["step3"]
    s.withheld_fn = None

    # DT_CAM_VERT off disables rotation for both PerCamTipNet and WireRefiner
    monkeypatch.setattr(params, "CAM_VERT", False)
    logs.clear()
    net_off, ref_off = _TipFindingNet(), _MaskCheckingRef()
    s_off = step3_shadow.Step3Shadow(
        "live", "unused.onnx", "unused.onnx",
        geometry_fn=lambda: (H_mix, None),
        elog=lambda ev, **k: logs.append((ev, k)),
        session_factory=lambda p: net_off, refiner_factory=lambda p: ref_off,
    )
    out_off = s_off.score_live(cur, prv, _Arbiter(), cal_key="c_rot")
    assert out_off is not None
    assert "cam_vert_deg" not in out_off[1]["step3"]
    assert "cam_vert_deg" not in [k for ev, k in logs if ev == "step3"][0]
    # Cam 1 stayed horizontal (unrotated) when DT_CAM_VERT is off
    assert abs(float(net_off.seen_wards[0][1, 0])) > 0.90
    assert abs(float(ref_off.seen_cam_meta[0][1, 1])) > 0.90

    # DT_CAM_VERT_DEADZONE_DEG=95 skips a 90-deg turn cleanly
    monkeypatch.setattr(params, "CAM_VERT", True)
    monkeypatch.setattr(params, "CAM_VERT_DEADZONE_DEG", 95.0)
    out_dz = s_off.score_live(cur, prv, _Arbiter(), cal_key="c_rot")
    assert out_dz is not None and "cam_vert_deg" not in out_dz[1]["step3"]
