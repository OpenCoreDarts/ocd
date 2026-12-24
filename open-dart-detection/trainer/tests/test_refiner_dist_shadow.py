"""The wire-refiner distance check is a shadow: it stamps, it does not serve."""
import math

import numpy as np

from trainer import params
from trainer.field_mass import FIELD_NAMES, field_of
from trainer.pipeline import step3_shadow
from trainer.tests.test_step3_shadow import H, _Arbiter, _Net, _Ref, _dart_frames, _est, _mk, _run
from trainer.tests.test_wire_refine import SERVED, _Sess, _apply, _mk as _mk_refine, _settled


def test_the_distance_serve_switch_does_not_exist():
    assert not hasattr(params, "WIRE_REFINER_DIST_SERVE")
    assert "DT_WIRE_REFINER_DIST_SERVE" not in open(params.__file__, encoding="utf-8").read()


def test_the_shadow_distance_default_is_eight_millimetres():
    assert params.WIRE_REFINER_DIST_MM == 8.0


def test_step3_stamps_the_shadow_rule_and_still_lets_the_probability_gate_decide():
    net = _Net()
    net._uv = np.array([80.0, 80.0])
    s, logs = _mk(net=net, ref=_Ref(pick=1, p=0.61))
    st = _run(s, _est())["step3"]
    assert st["gated"] is False and st["field"] == st["ref_field"] != st["step3"]
    assert st["ref_dist_d"] == 8.0
    assert st["ref_dist_rule"] in ("allow", "block")
    assert isinstance(st["ref_dist_mm"], float)
    logged = [k for ev, k in logs if ev == "step3"][0]
    assert logged["ref_dist_rule"] == st["ref_dist_rule"]
    assert logged["ref_dist_mm"] == st["ref_dist_mm"]
    assert logged["ref_dist_d"] == st["ref_dist_d"]


def test_step3_a_far_flip_above_the_probability_gate_is_still_served_and_stamped_block(monkeypatch):
    net = _Net()
    net._uv = np.array([80.0, 80.0])
    monkeypatch.setattr("trainer.field_dist.dist_to_field", lambda *a, **k: 34.5)
    s, _ = _mk(net=net, ref=_Ref(pick=1, p=0.92))
    st = _run(s, _est())["step3"]
    assert st["gated"] is False and st["field"] == st["ref_field"] != st["step3"]
    assert st["ref_dist_mm"] == 34.5 and st["ref_dist_rule"] == "block" and st["ref_dist_d"] == 8.0


def test_step3_live_serving_ignores_the_shadow_block(monkeypatch):
    cur, prv = _dart_frames((0.0, 103.0))
    monkeypatch.setattr("trainer.field_dist.dist_to_field", lambda *a, **k: 34.5)
    s = step3_shadow.Step3Shadow(
        "live", "unused.onnx", "unused.onnx",
        geometry_fn=lambda: ({0: H, 1: H, 2: H}, None),
        elog=lambda *a, **k: None,
        session_factory=lambda p: _Net(conf=0.9), refiner_factory=lambda p: _Ref(pick=1, p=0.92),
    )
    served, arb, npos, _ = s.score_live(cur, prv, _Arbiter(), cal_key="c1")
    st = arb["step3"]
    assert not npos and st["gated"] is False and st["field"] == st["ref_field"] != st["step3"]
    assert field_of(served["x"], served["y"]) == st["field"]
    assert st["ref_dist_rule"] == "block"


def test_legacy_refiner_stamps_the_shadow_and_still_serves_on_probability_alone(monkeypatch):
    monkeypatch.setattr("trainer.field_dist.dist_to_field", lambda *a, **k: 34.5)
    r, logs = _mk_refine("serve", _Sess(pick=2, p=0.95))
    out, arb = _apply(r)
    res = arb["refiner"]
    assert res["served"] is True and res["flip"] is True
    assert field_of(out["x"], out["y"]) == res["field"]
    assert res["ref_dist_mm"] == 34.5 and res["ref_dist_rule"] == "block" and res["ref_dist_d"] == 8.0
    logged = [k for ev, k in logs if ev == "wire_refine"][0]
    assert logged["ref_dist_rule"] == "block"


def test_legacy_refiner_shadow_mode_stamps_without_moving_the_point():
    r, _ = _mk_refine("shadow", _Sess(pick=1, p=0.95))
    out, arb = _apply(r)
    res = _settled(arb)
    assert out is SERVED
    assert res["ref_dist_rule"] in ("allow", "block")
    assert res["ref_dist_d"] == 8.0
    assert math.isfinite(res["ref_dist_mm"])


def test_a_low_probability_flip_is_blocked_by_the_shadow_rule_too():
    net = _Net()
    net._uv = np.array([80.0, 80.0])
    s, _ = _mk(net=net, ref=_Ref(pick=1, p=0.55))
    st = _run(s, _est())["step3"]
    assert st["gated"] is True and st["field"] == st["step3"]
    assert st["ref_dist_rule"] == "block"


def test_field_names_used_by_the_cases_exist():
    assert "T1" in FIELD_NAMES and "SO5" in FIELD_NAMES and "SO20" in FIELD_NAMES


def _distance_raises(*_a, **_k):
    raise RuntimeError("distance failed")


def test_step3_a_distance_fault_still_serves_the_same_field_without_fallback(monkeypatch):
    cur, prv = _dart_frames((0.0, 103.0))

    def live():
        s = step3_shadow.Step3Shadow(
            "live", "unused.onnx", "unused.onnx",
            geometry_fn=lambda: ({0: H, 1: H, 2: H}, None),
            elog=lambda *a, **k: None,
            session_factory=lambda p: _Net(conf=0.9), refiner_factory=lambda p: _Ref(pick=1, p=0.92),
        )
        return s.score_live(cur, prv, _Arbiter(), cal_key="c1")

    served0, arb0, npos0, _ = live()
    monkeypatch.setattr("trainer.field_dist.dist_to_field", _distance_raises)
    got = live()
    assert got is not None
    served, arb, npos, _ = got
    st = arb["step3"]
    assert not npos0 and not npos and st["state"] == "ok"
    assert st["field"] == arb0["step3"]["field"]
    assert field_of(served["x"], served["y"]) == field_of(served0["x"], served0["y"])
    assert st["ref_dist_rule"] == "error"
    assert "ref_dist_mm" not in st and "ref_dist_d" not in st


def test_legacy_refiner_a_distance_fault_keeps_state_ok_and_the_field(monkeypatch):
    r0, _ = _mk_refine("serve", _Sess(pick=2, p=0.95))
    out0, arb0 = _apply(r0)
    monkeypatch.setattr("trainer.field_dist.dist_to_field", _distance_raises)
    r, _ = _mk_refine("serve", _Sess(pick=2, p=0.95))
    out, arb = _apply(r)
    res = arb["refiner"]
    assert res["state"] == "ok" and res["field"] == arb0["refiner"]["field"]
    assert field_of(out["x"], out["y"]) == field_of(out0["x"], out0["y"])
    assert res["ref_dist_rule"] == "error"
    assert "ref_dist_mm" not in res and "ref_dist_d" not in res


def test_a_non_finite_point_stamps_error_and_does_not_raise():
    from trainer.field_dist import safe_shadow_stamp
    st = safe_shadow_stamp(float("nan"), 103.0, FIELD_NAMES.index("T20"), 0.9,
                           FIELD_NAMES.index("T20"), 8.0, 0.6)
    assert st == {"ref_dist_rule": "error"}
