"""The wire refiner's serve path (trainer/pipeline/wire_refine.py): what each mode serves and stamps,
and that a missing model, a slim install or a slow answer never changes the board's own answer."""
import sys
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from trainer.field_mass import MISS_FIELD, field_of
from trainer.pipeline import wire_refine

# 1 px = 0.5 mm, pixel (640, 360) is board (0, 100) mm: the middle of the treble 20
H = np.array([[0.5, 0.0, -320.0], [0.0, -0.5, 280.0], [0.0, 0.0, 1.0]], dtype=np.float64)
SERVED = {"x": 0.0, "y": 103.0}          # T20


def _frames(seed):
    rng = np.random.default_rng(seed)
    return {c: rng.integers(1, 255, (720, 1280, 3), dtype=np.uint8) for c in (0, 1, 2)}


class _Sess:
    """Names candidate `pick` (model.wire_crops.candidate_beds order: 0 = the served field,
    1 = the next field inward, 2 = outward)."""
    model_id = "stub"

    def __init__(self, pick=0, wait_s=0.0, boom=False, p=0.95):
        self.pick, self.wait_s, self.boom, self.calls, self.p = pick, wait_s, boom, 0, p

    def predict(self, inputs):
        self.calls += 1
        assert inputs["img"].shape == (3, 12, 96, 96) and inputs["cand_masks"].shape == (3, 6, 24, 24)
        if self.boom:
            raise RuntimeError("no")
        time.sleep(self.wait_s)
        probs = np.full(6, (1.0 - self.p) / 5.0, np.float32)
        probs[self.pick] = self.p
        return {"probs": probs}


def _mk(mode, sess=None, deadline_ms=2000.0, geometry=True):
    logs = []
    r = wire_refine.WireRefine(mode, "unused.onnx", geometry_fn=(lambda: ({0: H, 1: H, 2: H}, None)) if geometry
                               else (lambda: None), elog=lambda ev, **k: logs.append((ev, k)),
                               deadline_ms=deadline_ms, session_factory=lambda path: sess or _Sess())
    return r, logs


def _apply(r, served=SERVED):
    arb = {"estimator": "geom", "label_source": "geom", "arm": "d"}
    p = SimpleNamespace(contact_mm={"x": 0.0, "y": 101.0}, no_position=False, raw={})
    out = r.apply(_frames(1), _frames(2), served, p, arb)
    return out, arb


def _settled(arb, timeout=3.0):
    t0 = time.time()
    while arb["refiner"]["state"] == "pending" and time.time() - t0 < timeout:
        time.sleep(0.01)
    return arb["refiner"]


def test_an_unknown_mode_keeps_the_default(capsys):
    assert wire_refine.parse_mode("serve") == "serve"
    assert wire_refine.parse_mode("") == "shadow"
    assert wire_refine.parse_mode("on") == "shadow"
    assert "is not one of" in capsys.readouterr().out


def test_off_computes_and_stamps_nothing():
    sess = _Sess(pick=1)
    r, _ = _mk("off", sess)
    out, arb = _apply(r)
    assert out is SERVED and "refiner" not in arb and sess.calls == 0


def test_a_missing_model_file_turns_it_off_with_one_line(tmp_path, capsys):
    r = wire_refine.WireRefine("serve", str(tmp_path / "nope.onnx"), geometry_fn=lambda: None,
                               elog=lambda *a, **k: None)
    assert not r.enabled and r.status()["mode"] == "off"
    assert "no model file" in capsys.readouterr().out
    out, arb = _apply(r)
    assert out is SERVED and "refiner" not in arb


def test_a_slim_install_without_the_crop_code_turns_it_off(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "model.wire_crops", None)
    r, _ = _mk("shadow")
    assert not r.enabled
    assert "not installed" in capsys.readouterr().out


def test_shadow_stamps_the_answer_and_serves_stage_one():
    r, logs = _mk("shadow", _Sess(pick=1))
    out, arb = _apply(r)
    assert out is SERVED                                  # nothing served changes
    res = _settled(arb)
    assert res["state"] == "ok" and res["mode"] == "shadow"
    assert res["base_name"] == "T20" and res["name"] == "SI20"
    assert res["flip"] is True and res["served"] is False and "base_mm" not in res
    assert res["ms"] >= res["model_ms"] >= 0 and res["prep_ms"] >= 0 and res["cams"] == 3
    assert arb["estimator"] == "geom" and arb["label_source"] == "geom"      # stage 1's stamps stay
    assert r.status()["flips"] == 1 and r.status()["served"] == 0
    assert [k["name"] for ev, k in logs if ev == "wire_refine"] == ["SI20"]


def test_serve_moves_the_point_into_the_field_the_refiner_names():
    r, _ = _mk("serve", _Sess(pick=2))
    out, arb = _apply(r)
    res = arb["refiner"]
    assert res["state"] == "ok" and res["served"] is True and res["name"] == "SO20"
    assert field_of(out["x"], out["y"]) == res["field"]
    assert res["base_mm"] == {"x": 0.0, "y": 103.0} and res["base_name"] == "T20"
    assert arb["estimator"] == "geom"
    assert r.status()["served"] == 1


def test_serve_keeps_the_same_point_where_the_refiner_agrees():
    r, _ = _mk("serve", _Sess(pick=0))
    out, arb = _apply(r)
    assert out is SERVED and arb["refiner"]["flip"] is False and arb["refiner"]["served"] is False


def test_a_late_answer_serves_stage_one_and_is_stamped_when_it_lands():
    r, _ = _mk("serve", _Sess(pick=1, wait_s=0.3), deadline_ms=20.0)
    out, arb = _apply(r)
    assert out is SERVED and arb["refiner"]["state"] == "timeout"
    assert r.status()["timeout"] == 1
    t0 = time.time()
    while arb["refiner"]["state"] == "timeout" and time.time() - t0 < 3.0:
        time.sleep(0.01)
    res = arb["refiner"]
    assert res["state"] == "ok" and res["late"] is True and res["served"] is False and res["name"] == "SI20"
    assert r.status()["served"] == 0


def test_a_failing_model_serves_stage_one_and_reports_the_error():
    r, logs = _mk("serve", _Sess(boom=True))
    out, arb = _apply(r)
    assert out is SERVED and arb["refiner"]["state"] == "error" and "RuntimeError" in arb["refiner"]["err"]


def test_no_geometry_is_a_skip_not_an_error():
    r, _ = _mk("serve", geometry=False)
    out, arb = _apply(r)
    assert out is SERVED and arb["refiner"]["state"] == "no_geometry" and r.status()["skipped"] == 1


def test_the_stamp_never_grows_the_arb_dict_from_another_thread():
    """The key exists before the worker starts, so a reader that iterates the stamp while the
    answer lands never sees the dict change size."""
    r, _ = _mk("shadow", _Sess(pick=0, wait_s=0.05))
    _, arb = _apply(r)
    keys = set(arb)
    _settled(arb)
    assert set(arb) == keys and threading.active_count() >= 1


def test_the_refiner_can_take_a_dart_off_the_board_and_bring_one_back():
    r, _ = _mk("serve", _Sess(pick=2))
    out, arb = _apply(r, served={"x": 0.0, "y": 168.0})   # D20, one field out is a miss
    assert arb["refiner"]["field"] == MISS_FIELD and field_of(out["x"], out["y"]) == MISS_FIELD


def test_every_game_is_arm_d_and_guided_by_default(monkeypatch):
    import importlib
    import trainer.params as params
    for k in ("DT_GEOM_ARB_TIP_SHARE", "DT_GEOM_ARB_HEAD_SHARE", "DT_GEOM_ARB_HOLDBACK", "DT_GEOM_VISION_SHARE"):
        monkeypatch.delenv(k, raising=False)
    importlib.reload(params)
    try:
        assert (params.GEOM_ARB_HOLDBACK, params.GEOM_ARB_HEAD_SHARE, params.GEOM_ARB_TIP_SHARE,
                params.GEOM_VISION_SHARE) == (0.0, 0.0, 1.0, 1.0)
    finally:
        importlib.reload(params)


@pytest.mark.parametrize("arm_share", [1.0])
def test_the_arbiter_draws_arm_d_for_every_game(tmp_path, arm_share):
    from trainer.pipeline.geom_arbiter import GeomArbiter
    a = GeomArbiter(str(tmp_path), enabled=True, geometry_fn=lambda: None, elog=lambda *a, **k: None,
                    head_share=0.0, tip_share=arm_share, seed="rig-x")
    drawn = [a.on_game_start() for _ in range(40)]
    assert {d and d["arm"] for d in drawn} == {"d"}


# --- through the real pipeline: the stamp reaches the decision log, the commit and the label --------

def _pipeline(tmp_path, monkeypatch, mode, sess, batch_review=True):
    import json as _json
    from trainer import params
    from trainer.tests.test_geom_arbiter import _app as arb_app
    from trainer.tests.test_geom_shadow import _Est, _GeomModel, _rows, _throw
    monkeypatch.setenv("DT_STEP3", "off")                  # wire-refiner pipeline tests exercise the stage-1 + refiner path
    monkeypatch.setattr(params, "STEP3", "off")
    monkeypatch.setattr(_GeomModel, "geometry_for_refiner", lambda self: ({0: H, 1: H, 2: H}, None), raising=False)
    if not batch_review:
        import trainer.tests.test_geom_shadow as tgs
        real = tgs._app
        monkeypatch.setattr(tgs, "_app", lambda tp, mp, level, source=None, batch_review=True:
                            real(tp, mp, level, source=source, batch_review=False))
    cl, pipe, mon, src = arb_app(tmp_path, monkeypatch, True, _Est((0.0, 103.0), 1.0, 3), arm="d")
    pipe.wire_refine = wire_refine.WireRefine(
        mode, "unused.onnx", geometry_fn=lambda: src.geometry_for_refiner(), elog=pipe.ctx.elog,
        deadline_ms=2000.0, session_factory=lambda path: sess, wait_shadow=not batch_review)
    return cl, pipe, mon, lambda kind: _rows(tmp_path, kind), lambda: _throw(pipe, mon), _json


def test_shadow_stamp_reaches_the_decision_log_the_commit_and_the_label(tmp_path, monkeypatch):
    cl, pipe, mon, rows, throw, json = _pipeline(tmp_path, monkeypatch, "shadow", _Sess(pick=1))
    assert throw().get("event") is True
    held = cl.get("/status").json()["held"][0]
    assert held["score"] == "T20"                                  # shadow serves stage 1
    t0 = time.time()
    while not rows("wire_refine") and time.time() - t0 < 3.0:
        time.sleep(0.01)
    log = rows("wire_refine")[0]                                   # the real decision log took the row
    assert log["state"] == "ok" and log["name"] == "SI20" and log["mode"] == "shadow"
    cl.post("/visit/new")
    arb = rows("commit")[0]["arb"]
    assert arb["refiner"]["state"] == "ok" and arb["refiner"]["served"] is False
    assert arb["estimator"] == "geom"
    lab = json.loads(sorted(tmp_path.glob("**/throw-01/label.json"))[-1].read_text())
    assert lab["arb"]["refiner"]["name"] == "SI20" and lab["arb"]["refiner"]["base_name"] == "T20"
    assert "label_only" not in lab                        # shadow changed nothing: the point is stage 1's
    assert cl.get("/status").json()["wire_refiner"]["flips"] == 1


def test_serve_scores_the_refiners_field_and_keeps_stage_ones_point_in_the_stamp(tmp_path, monkeypatch):
    cl, pipe, mon, rows, throw, json = _pipeline(tmp_path, monkeypatch, "serve", _Sess(pick=1))
    assert throw().get("event") is True
    held = cl.get("/status").json()["held"][0]
    assert held["score"] == "S20"                                  # the inner single the refiner named
    cl.post("/visit/new")
    arb = rows("commit")[0]["arb"]
    assert arb["refiner"]["served"] is True and arb["refiner"]["base_mm"] == {"x": 0.0, "y": 103.0}
    lab = json.loads(sorted(tmp_path.glob("**/throw-01/label.json"))[-1].read_text())
    assert field_of(lab["model_contact_mm"]["x"], lab["model_contact_mm"]["y"]) == arb["refiner"]["field"]
    # the point is where the dot was drawn, not a measured position: field gold only
    assert lab["label_only"] is True and rows("commit")[0]["arb"]["refiner"]["served"] is True


def test_a_refiner_that_raises_on_the_decide_path_costs_no_dart(tmp_path, monkeypatch):
    cl, pipe, mon, rows, throw, json = _pipeline(tmp_path, monkeypatch, "serve", _Sess(pick=1))
    monkeypatch.setattr(pipe.wire_refine, "apply", lambda *a, **k: 1 / 0)
    assert throw().get("event") is True
    assert cl.get("/status").json()["held"][0]["score"] == "T20"
    cl.post("/visit/new")
    assert rows("commit")[0]["arb"]["refiner"]["state"] == "error"
    assert [r for r in rows("error") if r.get("where") == "wire_refine"]


def test_without_batch_review_the_shadow_answer_is_in_the_commit(tmp_path, monkeypatch):
    cl, pipe, mon, rows, throw, json = _pipeline(tmp_path, monkeypatch, "shadow", _Sess(pick=1, wait_s=0.05),
                                                 batch_review=False)
    assert throw().get("event") is True
    arb = rows("commit")[0]["arb"]
    assert arb["refiner"]["state"] == "ok" and arb["refiner"]["served"] is False


# --- where a refiner-changed dart is drawn -----------------------------------------

def test_a_changed_dart_is_drawn_inside_its_new_field_not_on_the_wire():
    import math
    base = {"x": 31.72, "y": -98.03}                       # T17, a dart on a board
    si17 = field_of(30.0, -90.0)
    p = wire_refine.place_in_field(base, si17, 3.0)
    assert field_of(p["x"], p["y"]) == si17
    r = math.hypot(p["x"], p["y"])
    assert 95.0 <= r <= 96.5                               # 3 mm inside the treble's inner wire (99 mm), not 0.5


def test_the_models_own_point_is_used_when_it_already_lies_in_the_field():
    base, dot = {"x": 31.72, "y": -98.03}, {"x": 20.0, "y": -66.0}
    si17 = field_of(dot["x"], dot["y"])
    assert wire_refine.place_in_field(base, si17, 3.0, dot=dot) == dot
    other = {"x": 2.9, "y": -68.7}                          # the dot in another field is not used
    p = wire_refine.place_in_field(base, si17, 3.0, dot=other)
    assert p != other and field_of(p["x"], p["y"]) == si17


def test_a_narrow_field_takes_a_smaller_step_and_never_leaves_the_field():
    for base, tgt in (({"x": 0.0, "y": 97.0}, field_of(0.0, 103.0)),      # into the treble (8 mm deep)
                      ({"x": 0.0, "y": 20.0}, field_of(0.0, 10.0)),       # into the outer bull
                      ({"x": 0.0, "y": 168.0}, field_of(0.0, 190.0)),     # off the board
                      ({"x": 16.5, "y": 103.0}, field_of(0.0, 103.0))):   # across a sector wire
        for margin in (3.0, 10.0, 0.0):
            p = wire_refine.place_in_field(base, tgt, margin)
            assert field_of(p["x"], p["y"]) == tgt, (base, margin)


def test_an_unsure_change_is_stamped_and_not_served():
    r, _ = _mk("serve", _Sess(pick=1, p=0.52))
    out, arb = _apply(r)
    res = arb["refiner"]
    assert out is SERVED                                   # stage 1's point is scored
    assert res["flip"] is True and res["served"] is False and res["low_p"] is True and res["name"] == "SI20"
    assert r.status()["low_p"] == 1 and r.status()["served"] == 0
    sure, _ = _mk("serve", _Sess(pick=1, p=0.61))
    out2, arb2 = _apply(sure)
    assert arb2["refiner"]["served"] is True and "low_p" not in arb2["refiner"]


def test_a_miss_onto_the_board_below_the_onto_board_threshold_is_not_served():
    """A dart stage 1 placed outside the scoring area is moved inside only when the
    refiner is sure: a wrong move gives points for a miss."""
    miss = {"x": 0.0, "y": 175.0}
    assert field_of(miss["x"], miss["y"]) == MISS_FIELD
    r, _ = _mk("serve", _Sess(pick=1, p=0.85))
    out, arb = _apply(r, served=miss)
    res = arb["refiner"]
    assert out is miss
    assert res["flip"] is True and res["served"] is False and res["low_p"] is True
    assert res["base_field"] == MISS_FIELD and res["field"] != MISS_FIELD
    assert res["gate"] == "onto_board" and res["p"] == 0.85
    assert field_of(out["x"], out["y"]) == MISS_FIELD


def test_a_miss_onto_the_board_at_or_above_the_onto_board_threshold_is_served():
    miss = {"x": 0.0, "y": 175.0}
    r, _ = _mk("serve", _Sess(pick=1, p=0.95))
    out, arb = _apply(r, served=miss)
    res = arb["refiner"]
    assert res["served"] is True and res["field"] != MISS_FIELD
    assert "low_p" not in res and "gate" not in res
    assert field_of(out["x"], out["y"]) == res["field"]


def test_a_board_to_board_change_at_0_70_is_still_served():
    r, _ = _mk("serve", _Sess(pick=1, p=0.70))
    out, arb = _apply(r)
    res = arb["refiner"]
    assert res["served"] is True and res["base_field"] != MISS_FIELD and res["field"] != MISS_FIELD
    assert field_of(out["x"], out["y"]) == res["field"]


def test_a_board_to_miss_change_at_0_70_is_still_served():
    board = {"x": 0.0, "y": 168.0}
    assert field_of(board["x"], board["y"]) != MISS_FIELD
    r, _ = _mk("serve", _Sess(pick=2, p=0.70))
    out, arb = _apply(r, served=board)
    res = arb["refiner"]
    assert res["served"] is True and res["field"] == MISS_FIELD
    assert field_of(out["x"], out["y"]) == MISS_FIELD


def test_the_onto_board_threshold_follows_params(monkeypatch):
    from trainer import params
    miss = {"x": 0.0, "y": 175.0}
    monkeypatch.setattr(params, "WIRE_REFINER_MIN_P_ONTO_BOARD", 0.80)
    r, _ = _mk("serve", _Sess(pick=1, p=0.85))
    out, arb = _apply(r, served=miss)
    assert arb["refiner"]["served"] is True and field_of(out["x"], out["y"]) != MISS_FIELD
    monkeypatch.setattr(params, "WIRE_REFINER_MIN_P_ONTO_BOARD", 0.90)
    r2, _ = _mk("serve", _Sess(pick=1, p=0.85))
    out2, arb2 = _apply(r2, served=miss)
    assert out2 is miss and arb2["refiner"]["gate"] == "onto_board"


# --- identity: which refiner and which mode a board runs (the heartbeat reads this) ------------------
def _shipped():
    """The committed model and the id its card names (data/wire_refiner.json) — not hard-coded, so a
    retrain does not break these tests."""
    import json
    import os
    data = os.path.join(os.path.dirname(__file__), "..", "..", "data")
    with open(os.path.join(data, "wire_refiner.json")) as f:
        return os.path.join(data, "wire_refiner.onnx"), json.load(f)["version"]


def test_onnx_version_is_read_from_the_file_without_a_session():
    """The beat at trainer start goes out before the first dart loads the session, so the model id
    must come out of the file itself — the committed model names itself as its card does."""
    path, version = _shipped()
    md = wire_refine.onnx_metadata(path)
    assert md["version"] == version and md["kind"].startswith("wire_refiner")


def test_onnx_metadata_of_a_missing_or_broken_file_is_empty(tmp_path):
    assert wire_refine.onnx_metadata(str(tmp_path / "nope.onnx")) == {}
    bad = tmp_path / "bad.onnx"
    bad.write_bytes(b"\xff\xff\xff\xff not a model")
    assert wire_refine.onnx_metadata(str(bad)) == {}


def test_identity_of_a_serving_board_before_its_first_dart(tmp_path, monkeypatch):
    import shutil
    src, version = _shipped()
    dst = tmp_path / "wire_refiner.onnx"
    shutil.copy(src, dst)
    r = wire_refine.WireRefine("serve", str(dst), geometry_fn=lambda: None, elog=lambda *a, **k: None,
                               session_factory=lambda path: _Sess())
    ident = r.identity()
    assert ident["mode"] == "serve"
    assert ident == {"mode": "serve", "model": version}      # no dart yet: from the file's own metadata
    assert r.identity() is not ident                          # a fresh dict each time


def test_identity_after_load_names_the_loaded_model():
    r, _ = _mk("shadow")
    _, arb = _apply(r)
    _settled(arb)
    assert r.identity()["model"] == "stub" and r.identity()["mode"] == "shadow"


def test_identity_of_a_refiner_that_turned_itself_off_says_off():
    r = wire_refine.WireRefine("serve", "/no/such/model.onnx", geometry_fn=lambda: None,
                               elog=lambda *a, **k: None)
    ident = r.identity()
    assert ident["mode"] == "off" and ident["model"] is None
    assert "no model file" in ident["off_reason"]


def test_wire_refine_turns_sideways_camera_and_stamps_angle(monkeypatch):
    """Legacy WireRefine uses the same shared cam_vert crop helper, honours DT_CAM_VERT, and
    stamps + logs `cam_vert_deg` when a camera is turned."""
    import math
    from trainer import params

    def _proj_H(roll_deg: float):
        H0 = np.array([[1.6, 0.0, 0.0], [0.0, -1.6, 0.0], [0.0, -0.0012, 1.0]], dtype=np.float64)
        rad = math.radians(roll_deg)
        c, s = math.cos(rad), math.sin(rad)
        R = np.array([[c, s, 640.0], [-s, c, 360.0], [0.0, 0.0, 1.0]], dtype=np.float64)
        return np.linalg.inv(R @ H0)

    H_mix = {0: _proj_H(0.0), 1: _proj_H(90.0), 2: _proj_H(180.0)}
    seen = []

    class _CapSess(_Sess):
        def predict(self, inputs):
            seen.append(inputs["cam_meta"].copy())
            return super().predict(inputs)

    logs = []
    r = wire_refine.WireRefine("serve", "unused.onnx", geometry_fn=lambda: (H_mix, None),
                               elog=lambda ev, **k: logs.append((ev, k)),
                               session_factory=lambda p: _CapSess(pick=0, p=0.95))
    _, arb = _apply(r, served={"x": 0.0, "y": 103.0})
    assert abs(float(seen[-1][1, 2])) > 0.90
    assert arb["refiner"]["cam_vert_deg"][0] == 0.0 and abs(arb["refiner"]["cam_vert_deg"][1]) == 90.0
    wr_logs = [k for ev, k in logs if ev == "wire_refine"]
    assert len(wr_logs) == 1 and wr_logs[0]["cam_vert_deg"] == arb["refiner"]["cam_vert_deg"]

    monkeypatch.setattr(params, "CAM_VERT", False)
    logs.clear()
    _, arb_off = _apply(r, served={"x": 0.0, "y": 103.0})
    assert abs(float(seen[-1][1, 1])) > 0.90
    assert "cam_vert_deg" not in arb_off["refiner"]
    assert "cam_vert_deg" not in [k for ev, k in logs if ev == "wire_refine"][0]
