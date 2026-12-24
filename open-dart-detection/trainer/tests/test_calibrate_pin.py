"""Drift and verify are calibration checks: on a PIN board they ask for an admin's PIN
before the empty-board check, before the cameras wake, and before a capture.
The startup drift check stays ungated. An open board answers as before.
"""
import json
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.server import create_app
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

A = "/api/admin/v1"
PIN = "2580"


def _seed_cal(cal_root: Path) -> None:
    for c in (0, 1, 2):
        d = cal_root / ("cam%d" % c)
        d.mkdir(parents=True, exist_ok=True)
        (d / "calibration.json").write_text(json.dumps({
            "camera": c,
            "homography": [1, 0, 0, 0, 1, 0, 0, 0, 1],
            "reproj_error_mm": 2.0,
            "orientation": {"k": 0, "source": "confirmed", "resolved": True},
            "wires": {"n_detected": 20, "n_interpolated": 0},
            "rings_gate": {
                "triple_outer": {"flips": 20, "same": 0, "colored_same": 0},
                "double_outer": {"flips": 20, "same": 0, "colored_same": 0},
            },
            "pixel_space": "raw",
        }))


def _app(out, cal, captures):
    def cap():
        captures["n"] += 1
        return {c: np.zeros((720, 1280, 3), np.uint8) for c in (0, 1, 2)}

    return create_app(str(out), capture_fn=_frames, ts_fn=lambda: "1", submitter=_ClaimSub(),
                      telemetry_start=False, rig_id="seat-n1",
                      calibrate_fn=cap, calibrate_out_root=cal)


def _pin_board(tmp_path):
    cal = tmp_path / "calibration"
    _seed_cal(cal)
    captures = {"n": 0}
    c = TestClient(_app(tmp_path, cal, captures))
    assert c.post("/identity/new", json={"player": "tester"}).status_code == 200
    owner = _npub_of(tmp_path, "tester")
    assert c.post(A + "/pin", json={"npub": owner, "pin": PIN}).status_code == 200
    captures["n"] = 0
    return c, owner, captures


def _tok(c, owner):
    return {"X-OCD-Admin": c.post(A + "/unlock", json={"npub": owner, "pin": PIN}).json()["token"]}


@pytest.mark.parametrize("path", ["/calibrate/drift", "/calibrate/verify"])
def test_a_pin_board_refuses_the_check_before_any_capture(tmp_path, path):
    c, _owner, captures = _pin_board(tmp_path)
    # a dart on the board would 409 "board not empty" if the gate ran later
    c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})
    c.post("/throw", json={"confirmed_mm": {"x": 100.0, "y": 0.0}})
    r = c.post(path, json={})
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "admin_pin"
    assert r.json()["action"] == "calibrate"
    assert captures["n"] == 0


@pytest.mark.parametrize("path", ["/calibrate/drift", "/calibrate/verify"])
def test_a_token_lets_the_check_run(tmp_path, path, monkeypatch):
    c, owner, captures = _pin_board(tmp_path)
    if path.endswith("drift"):
        monkeypatch.setattr(
            "trainer.pipeline.core.Pipeline.drift_check",
            lambda self: {"ok": True, "per_cam_deg": {}, "warn_deg": 2.5},
        )
    r = c.post(path, json={}, headers=_tok(c, owner))
    assert r.status_code == 200, r.text
    if path.endswith("verify"):
        assert captures["n"] == 1


@pytest.mark.parametrize("path", ["/calibrate/drift", "/calibrate/verify"])
def test_an_open_board_still_runs_the_check(tmp_path, path):
    cal = tmp_path / "calibration"
    _seed_cal(cal)
    captures = {"n": 0}
    c = TestClient(_app(tmp_path, cal, captures))
    r = c.post(path, json={})
    assert r.status_code == 200, r.text


def test_the_startup_drift_check_stays_ungated(tmp_path, monkeypatch):
    c, _owner, _captures = _pin_board(tmp_path)
    monkeypatch.setattr(
        "trainer.pipeline.core.Pipeline.drift_check",
        lambda self: {"ok": True, "per_cam_deg": {}, "warn_deg": 2.5},
    )
    d = c.app.state.drift_check()
    assert d["ok"] is True
