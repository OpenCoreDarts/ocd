"""On-demand board calibration (/calibrate) — fully faked: the capture is injected and
the per-camera detect+solve is monkeypatched, so this runs with no cameras and no real
ring/wire detection. Asserts the endpoint averages frames, calls calibration per cam,
writes calibration.json, reloads the live homographies, returns the per-cam report, and
refuses mid-visit.
"""
from trainer.monitor_port import MonitorBase
from pathlib import Path
import json

import numpy as np
from fastapi.testclient import TestClient
from trainer.central_client import NullCentral



def _frames():
    f = np.zeros((720, 1280, 3), np.uint8)
    return {0: f.copy(), 1: f.copy(), 2: f.copy()}


class FakeModelSource:
    """A model source with an observable reload() (the geometry hot-reload after calibrate)."""
    source = "model"

    def __init__(self):
        self.reloads = 0

    def propose(self, frames, prev_frames=None):
        from trainer.throw_source import Proposal
        return Proposal(contact_mm={"x": 1.0, "y": 2.0}, source="model")

    def reload(self):
        self.reloads += 1


def _fake_calibrate(monkeypatch, out_root, recorder):
    """Patch the calibration engine the endpoint imports lazily. Records (img, cam) and
    writes a stub calibration.json so the on-disk write is exercised too."""
    def fake(img, cam, out_root, overlay_root=None):
        recorder.append({"cam": cam, "shape": img.shape, "mean": float(img.mean()),
                         "out_root": str(out_root)})
        d = (Path(out_root) / f"cam{cam}") if out_root else None
        res = {"camera": cam, "homography": [1, 0, 0, 0, 1, 0, 0, 0, 1],
               "reproj_error_mm": 8.0 + cam * 0.2,
               "orientation": {"k": 0, "confidence": 0.9, "resolved": True},
               "wires": {"n_detected": 20, "n_interpolated": 0},
               "rings": {}, "rings_gate": {"triple_outer": {"flips": 20, "same": 0, "mean_score": 0.5}, "double_outer": {"flips": 20, "same": 0, "mean_score": 0.5}}}
        if d is not None:
            d.mkdir(parents=True, exist_ok=True)
            (d / "calibration.json").write_text(json.dumps(res))
        return res
    monkeypatch.setattr("calibration.autocalibrate.calibrate_camera_from_image", fake)


def test_calibrate_averages_writes_reloads_and_reports(tmp_path, mk_app, monkeypatch):
    rec = []
    cal_root = tmp_path / "calib"
    _fake_calibrate(monkeypatch, cal_root, rec)

    # injected capture: bright frames so the averaged image isn't all-zero (BGR -> the endpoint
    # converts to RGB; the value is preserved, so mean stays ~100)
    captures = {"n": 0}

    def cap():
        captures["n"] += 1
        return {c: np.full((720, 1280, 3), 100, np.uint8) for c in (0, 1, 2)}

    src = FakeModelSource()
    app = mk_app(_frames,
                     throw_source=src, calibrate_fn=cap, calibrate_out_root=cal_root)
    cl = TestClient(app)

    r = cl.post("/calibrate")
    assert r.status_code == 200
    d = r.json()
    assert d["ok"] is True and d["reloaded"] is True
    assert captures["n"] == 1                       # the injected capture was used
    assert src.reloads == 1                         # live geometry reloaded once

    # called once per camera, on the averaged image (mean ~100); an attempt is solved apart from the live files
    assert [c["cam"] for c in rec] == [0, 1, 2]
    assert all(abs(c["mean"] - 100) < 1 for c in rec)
    assert all(c["out_root"] != str(cal_root) for c in rec)
    assert not any(Path(c["out_root"]).exists() for c in rec)      # and nothing of it is left behind
    assert all((cal_root / f"cam{c}" / "calibration.json").is_file() for c in (0, 1, 2))

    # per-cam report
    cams = {c["cam"]: c for c in d["cams"]}
    assert cams[0]["ok"] and cams[0]["reproj_mm"] == 8.0 and cams[0]["wires"] == 20
    assert cams[2]["reproj_mm"] == 8.4 and cams[2]["interp"] == 0

    # calibration.json actually landed on disk where the model reads
    for c in (0, 1, 2):
        assert (cal_root / f"cam{c}" / "calibration.json").exists()


def test_calibrate_default_capture_uses_monitor(tmp_path, mk_app, monkeypatch):
    """With no calibrate_fn, an active monitor must supply the frames (it owns the devices)."""
    rec = []
    cal_root = tmp_path / "calib"
    _fake_calibrate(monkeypatch, cal_root, rec)

    class FakeMonitor(MonitorBase):
        def __init__(self):
            self.suppressed = 0
            self.calib_called = 0

        def calibration_frames(self, n=30, timeout_s=6.0, period_s=0.01):
            self.calib_called += 1
            return {c: np.full((720, 1280, 3), 50, np.uint8) for c in (0, 1, 2)}

        def suppress(self, seconds):
            self.suppressed += 1

        # the rest of the monitor API used by /status & /poll (unused here)
        def snapshot(self):
            return _frames()

        def fps(self):
            return {0: 30.0, 1: 30.0, 2: 30.0}

    mon = FakeMonitor()
    app = mk_app(_frames,
                     throw_source=FakeModelSource(), monitor=mon, calibrate_out_root=cal_root)
    cl = TestClient(app)
    d = cl.post("/calibrate").json()
    assert d["ok"] is True
    assert mon.calib_called == 1                    # frames pulled from the monitor, not re-opened
    assert mon.suppressed >= 1                      # hand-leaving suppressed during calibration
    assert [c["cam"] for c in rec] == [0, 1, 2]


def test_calibrate_refused_mid_visit(tmp_path, mk_app, monkeypatch):
    rec = []
    cal_root = tmp_path / "calib"
    _fake_calibrate(monkeypatch, cal_root, rec)

    src = FakeModelSource()
    app = mk_app(_frames,
                     throw_source=src, calibrate_fn=lambda: _frames(), calibrate_out_root=cal_root)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})
    cl.post("/throw", json={"confirmed_mm": {"x": 100, "y": 0}})   # a dart on the board -> not empty

    r = cl.post("/calibrate")
    assert r.status_code == 409 and "board not empty" in r.json()["detail"].lower()
    assert rec == [] and src.reloads == 0          # nothing calibrated, nothing reloaded


def test_calibrate_allowed_before_game_and_between_visits(tmp_path, mk_app, monkeypatch):
    """Empty board states must be allowed: before any game, and right after a visit reset."""
    rec = []
    cal_root = tmp_path / "calib"
    _fake_calibrate(monkeypatch, cal_root, rec)

    app = mk_app(_frames,
                     throw_source=FakeModelSource(), calibrate_fn=lambda: _frames(),
                     calibrate_out_root=cal_root)
    cl = TestClient(app)
    assert cl.post("/calibrate").status_code == 200           # before a game (board empty)

    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})
    assert cl.post("/calibrate").status_code == 200           # fresh game, no darts yet


def test_calibrate_partial_failure_rejects_and_does_not_reload(tmp_path, mk_app, monkeypatch):
    """If a camera fails to calibrate, the WHOLE calibration is rejected (422) and the live
    geometry is NOT reloaded — never go live on a half-derived board."""
    cal_root = tmp_path / "calib"

    def fake(img, cam, out_root, overlay_root=None):
        if cam == 1:
            raise RuntimeError("ring detection failed")
        return {"camera": cam, "reproj_error_mm": 8.0,
                "orientation": {"k": 0, "confidence": 1.0, "resolved": True},
                "wires": {"n_detected": 20, "n_interpolated": 0}, "rings": {}, "rings_gate": {"triple_outer": {"flips": 20, "same": 0, "mean_score": 0.5}, "double_outer": {"flips": 20, "same": 0, "mean_score": 0.5}}}
    monkeypatch.setattr("calibration.autocalibrate.calibrate_camera_from_image", fake)

    src = FakeModelSource()
    app = mk_app(_frames,
                     throw_source=src, calibrate_fn=lambda: _frames(), calibrate_out_root=cal_root)
    cl = TestClient(app)
    r = cl.post("/calibrate")
    assert r.status_code == 422 and src.reloads == 0          # rejected; geometry NOT reloaded
    cams = {c["cam"]: c for c in r.json()["detail"]["cams"]}
    assert cams[0]["ok"] is True and cams[1]["ok"] is False
    assert "ring detection failed" in cams[1]["error"]
    # a first calibration: there is no earlier one, so the 422 must not claim it kept one
    err = r.json()["detail"]["error"]
    assert "previous calibration" not in err and "no calibration yet" in err


def test_calibrate_rejects_poor_fit_and_rolls_back(tmp_path, mk_app, monkeypatch):
    """A well-formed but POOR fit (high reproj) must be rejected and the previous calibration
    restored — the regression where a bad calibrate silently mis-scored the board (T20 -> 17)."""
    cal_root = tmp_path / "calib"
    for c in (0, 1, 2):                                   # seed a known-good prior calibration
        d = cal_root / f"cam{c}"
        d.mkdir(parents=True)
        (d / "calibration.json").write_text(json.dumps({"camera": c, "reproj_error_mm": 8.0, "good": True}))

    def fake(img, cam, out_root, overlay_root=None):                   # poor fit (reproj over the limit) overwriting
        res = {"camera": cam, "reproj_error_mm": 25.0,
               "orientation": {"k": 0, "confidence": 0.0, "resolved": False},
               "wires": {"n_detected": 19, "n_interpolated": 1}, "rings": {}, "rings_gate": {"triple_outer": {"flips": 20, "same": 0, "mean_score": 0.5}, "double_outer": {"flips": 20, "same": 0, "mean_score": 0.5}}}
        d = Path(out_root) / f"cam{cam}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "calibration.json").write_text(json.dumps(res))
        return res
    monkeypatch.setattr("calibration.autocalibrate.calibrate_camera_from_image", fake)

    src = FakeModelSource()
    app = mk_app(_frames,
                     throw_source=src, calibrate_fn=lambda: _frames(), calibrate_out_root=cal_root)
    cl = TestClient(app)
    assert cl.post("/calibrate").status_code == 422 and src.reloads == 0
    restored = json.loads((cal_root / "cam0" / "calibration.json").read_text())
    assert restored.get("good") is True and restored["reproj_error_mm"] == 8.0   # rolled back


def test_calibrate_rejects_the_bad_solver_mode(tmp_path, mk_app, monkeypatch):
    """The anchor incident's exact fit — 15.26mm reproj, 19 wires + 1 interpolated,
    geometry rotated 6.5° — passed the old 20mm gate and poisoned three weeks of training. On a
    fresh rig (a friend onboarding) there is no anchor history to catch it later, so the front
    door must refuse it: 422 + previous calibration restored."""
    cal_root = tmp_path / "calib"
    for c in (0, 1, 2):                                   # seed a known-good prior calibration
        d = cal_root / f"cam{c}"
        d.mkdir(parents=True)
        (d / "calibration.json").write_text(json.dumps({"camera": c, "reproj_error_mm": 8.1, "good": True}))

    def fake(img, cam, out_root, overlay_root=None):
        good = {"reproj_error_mm": 8.0, "wires": {"n_detected": 20, "n_interpolated": 0}}
        bad = {"reproj_error_mm": 15.26, "wires": {"n_detected": 19, "n_interpolated": 1}}
        res = {"camera": cam, "orientation": {"k": 0, "confidence": 0.9, "resolved": True},
               "rings": {}, "rings_gate": {"triple_outer": {"flips": 20, "same": 0, "mean_score": 0.5}, "double_outer": {"flips": 20, "same": 0, "mean_score": 0.5}}, **(bad if cam == 1 else good)}
        d = Path(out_root) / f"cam{cam}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "calibration.json").write_text(json.dumps(res))
        return res
    monkeypatch.setattr("calibration.autocalibrate.calibrate_camera_from_image", fake)

    src = FakeModelSource()
    app = mk_app(_frames,
                     throw_source=src, calibrate_fn=lambda: _frames(), calibrate_out_root=cal_root)
    cl = TestClient(app)
    r = cl.post("/calibrate")
    assert r.status_code == 422 and src.reloads == 0
    assert r.json()["detail"]["limits"]["max_reproj_mm"] == 12.0
    restored = json.loads((cal_root / "cam1" / "calibration.json").read_text())
    assert restored.get("good") is True                   # rolled back, bad mode never went live


def test_calibrate_rejects_interpolated_wire_even_with_good_reproj(tmp_path, mk_app, monkeypatch):
    """An interpolated spoke is a fabricated correspondence — the bad mode's fingerprint. It must
    reject on its own, not only when reproj happens to be high too."""
    cal_root = tmp_path / "calib"
    for c in (0, 1, 2):
        d = cal_root / f"cam{c}"
        d.mkdir(parents=True)
        (d / "calibration.json").write_text(json.dumps({"camera": c, "good": True}))

    def fake(img, cam, out_root, overlay_root=None):
        res = {"camera": cam, "reproj_error_mm": 8.5,      # under the reproj bar...
               "orientation": {"k": 0, "confidence": 0.9, "resolved": True},
               "wires": {"n_detected": 19, "n_interpolated": 1}, "rings": {}, "rings_gate": {"triple_outer": {"flips": 20, "same": 0, "mean_score": 0.5}, "double_outer": {"flips": 20, "same": 0, "mean_score": 0.5}}}  # ...but invented a wire
        d = Path(out_root) / f"cam{cam}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "calibration.json").write_text(json.dumps(res))
        return res
    monkeypatch.setattr("calibration.autocalibrate.calibrate_camera_from_image", fake)

    src = FakeModelSource()
    app = mk_app(_frames,
                     throw_source=src, calibrate_fn=lambda: _frames(), calibrate_out_root=cal_root)
    cl = TestClient(app)
    r = cl.post("/calibrate")
    assert r.status_code == 422 and src.reloads == 0
    assert r.json()["detail"]["limits"]["max_interpolated"] == 0
    assert json.loads((cal_root / "cam0" / "calibration.json").read_text()).get("good") is True


def _seed_cal(cal, source=None, k=0):
    for c in (0, 1, 2):
        d = cal / f"cam{c}"
        d.mkdir(parents=True)
        ori = {"k": k, "resolved": source == "confirmed"}
        if source:
            ori["source"] = source
        (d / "calibration.json").write_text(json.dumps(
            {"camera": c, "homography": [1, 0, 0, 0, 1, 0, 0, 0, 1], "orientation": ori}))


def test_set_orientation_persists_confirmed_and_reloads(tmp_path, mk_app):
    """POST /calibrate/orientation writes the confirmed per-cam k (source=confirmed) + hot-reloads."""
    cal = tmp_path / "calibration"
    _seed_cal(cal)
    src = FakeModelSource()
    app = mk_app(_frames,
                     throw_source=src, calibrate_out_root=cal)
    cl = TestClient(app)
    r = cl.post("/calibrate/orientation", json={"cams": {"0": 5, "1": 11, "2": 12}}).json()
    assert r["ok"] and r["reloaded"] and src.reloads == 1
    c0 = json.loads((cal / "cam0" / "calibration.json").read_text())["orientation"]
    assert c0["k"] == 5 and c0["source"] == "confirmed" and c0["resolved"] is True
    # k is taken mod 20
    cl.post("/calibrate/orientation", json={"cams": {"0": 23}})
    assert json.loads((cal / "cam0" / "calibration.json").read_text())["orientation"]["k"] == 3


def test_orientation_missing_camera_changes_nothing(tmp_path, mk_app):
    """A request that names one good camera and one missing camera writes nothing."""
    cal = tmp_path / "calibration"
    _seed_cal(cal)
    (cal / "cam1" / "calibration.json").unlink()
    before = (cal / "cam0" / "calibration.json").read_text()
    app = mk_app(_frames, throw_source=FakeModelSource(), calibrate_out_root=cal)
    cl = TestClient(app)
    r = cl.post("/calibrate/orientation", json={"cams": {"0": 5, "1": 7}})
    assert r.status_code == 404
    assert (cal / "cam0" / "calibration.json").read_text() == before


def test_orientation_damaged_json_is_a_refusal(tmp_path, mk_app):
    cal = tmp_path / "calibration"
    _seed_cal(cal)
    (cal / "cam0" / "calibration.json").write_text("{not json")
    app = mk_app(_frames, throw_source=FakeModelSource(), calibrate_out_root=cal)
    cl = TestClient(app, raise_server_exceptions=False)
    r = cl.post("/calibrate/orientation", json={"cams": {"0": 5}})
    assert r.status_code != 500
    assert r.status_code in (400, 422)
    assert (cal / "cam0" / "calibration.json").read_text() == "{not json"


def test_orientation_failed_write_leaves_the_old_file(tmp_path, mk_app, monkeypatch):
    cal = tmp_path / "calibration"
    _seed_cal(cal)
    path = cal / "cam0" / "calibration.json"
    before = path.read_bytes()
    app = mk_app(_frames, throw_source=FakeModelSource(), calibrate_out_root=cal)
    cl = TestClient(app, raise_server_exceptions=False)

    def boom(fd):
        raise OSError("disk full")

    monkeypatch.setattr("trainer.calib_attempt.os.fsync", boom)
    r = cl.post("/calibrate/orientation", json={"cams": {"0": 5}})
    assert r.status_code >= 400
    assert path.read_bytes() == before
    assert [p.name for p in path.parent.iterdir()] == ["calibration.json"]


def test_orientation_preview_returns_warps_and_current_k(tmp_path, mk_app):
    cal = tmp_path / "calibration"
    _seed_cal(cal, source="confirmed", k=3)
    app = mk_app(_frames,
                     throw_source=FakeModelSource(), calibrate_fn=lambda: _frames(),
                     calibrate_out_root=cal)
    cl = TestClient(app)
    r = cl.get("/calibrate/orientation/preview").json()
    assert set(r["cams"].keys()) == {"0", "1", "2"}
    assert all(r["cams"][c]["k"] == 3 and r["cams"][c]["jpeg_b64"] for c in ("0", "1", "2"))
    # per-cam k override (the ◀▶ rotate-preview): cam0 -> 7, others keep their current k
    r2 = cl.get("/calibrate/orientation/preview?k0=7").json()
    assert r2["cams"]["0"]["k"] == 7 and r2["cams"]["1"]["k"] == 3


def test_orientation_autodetect_maps_vlm_reads_to_k(tmp_path, mk_app):
    """The VLM (via the submitter) returns sector reads; the rig maps them -> orientation k per cam."""
    from calibration.board_model import SECTOR_ORDER
    cal = tmp_path / "calibration"
    _seed_cal(cal)

    class Sub(NullCentral):   # stands in for the central Submitter
        def read_orientation(self, images):
            return {"0": {str(i): SECTOR_ORDER[(i + 5) % 20] for i in range(20)},  # rotated by 5
                    "1": {}}                                                        # unreadable
        def pending(self): return 0
        def post_events(self, *a, **k): return None

    app = mk_app(_frames, submitter=Sub(),
                     calibrate_fn=lambda: _frames(), calibrate_out_root=cal)
    cl = TestClient(app)
    r = cl.post("/calibrate/orientation/autodetect", json={}).json()["proposed"]
    # reads = SECTOR_ORDER rotated by +5 => propose_k=5; the endpoint negates to the apply_rotation
    # convention => k = (20-5)%20 = 15 (the rotation the UI/scoring actually applies).
    assert r["0"]["k"] == 15 and r["0"]["n"] == 20
    assert "1" not in r                                 # empty reads -> no proposal


def test_orientation_autodetect_graceful_without_central(tmp_path, mk_app):
    """No central / VLM -> empty proposals, UI falls back to manual (no error)."""
    cal = tmp_path / "calibration"
    _seed_cal(cal)
    app = mk_app(_frames,
                     calibrate_fn=lambda: _frames(), calibrate_out_root=cal)   # default NullCentral
    cl = TestClient(app)
    assert cl.post("/calibrate/orientation/autodetect", json={}).json() == {"proposed": {}}


def test_calibration_and_orientation_routes_require_admin_pin_and_post_autodetect(tmp_path, mk_app):
    """On a PIN-protected board, calibration & orientation routes require an admin token,
    and autodetect refuses GET so cross-origin <img>/no-cors requests cannot trigger camera
    capture or central upload."""
    cal = tmp_path / "calibration"
    _seed_cal(cal)
    captured = []

    def _cap():
        captured.append(1)
        return _frames()

    app = mk_app(_frames, calibrate_fn=_cap, calibrate_out_root=cal)
    cl = TestClient(app)
    assert cl.get("/calibrate/orientation/autodetect").status_code == 405

    owner_npub = cl.post("/identity/new", json={"player": "owner"}).json()["npub"]
    assert cl.post("/api/admin/v1/pin", json={"npub": owner_npub, "pin": "2580"}).status_code == 200

    for path, body in (
        ("/calibrate", {}),
        ("/calibrate/orientation", {"cams": {"0": 1}}),
        ("/calibrate/orientation/autodetect", {}),
    ):
        r = cl.post(path, json=body)
        assert r.status_code == 409 and r.json()["code"] == "admin_pin", (path, r.text)
    assert captured == [], "unauthenticated calls must not capture camera frames"

    tok = cl.post("/api/admin/v1/unlock", json={"npub": owner_npub, "pin": "2580"}).json()["token"]
    h = {"X-OCD-Admin": tok}
    assert cl.post("/calibrate/orientation/autodetect", json={}, headers=h).status_code == 200
    assert cl.post("/calibrate/orientation", json={"cams": {"0": 1}}, headers=h).status_code == 200


def test_a_failed_calibration_id_recompute_never_keeps_the_old_id(tmp_path, mk_app, monkeypatch):
    """Throws are stamped with st.calibration_id. If the post-write recompute fails, keeping the
    previous id would stamp them with a calibration they were not captured under."""
    rec = []
    cal_root = tmp_path / "calib"
    _fake_calibrate(monkeypatch, cal_root, rec)

    def boom(root):
        raise ValueError("unreadable calibration.json")
    monkeypatch.setattr("calibration.frames.calibration_id", boom)
    app = mk_app(_frames, throw_source=FakeModelSource(),
                 calibrate_fn=lambda: {c: np.full((720, 1280, 3), 100, np.uint8) for c in (0, 1, 2)},
                 calibrate_out_root=cal_root)
    st = app.state.test_hooks["st"]
    st.calibration_id = "the-previous-calibration"
    TestClient(app).post("/calibrate")
    assert st.calibration_id is None


def test_only_a_measured_clean_fit_skips_the_result_page():
    from trainer.routes.calibrate import fit_clean
    good = {"ok": True, "interp": 0, "ring_fit": 0.7}
    assert fit_clean([good, good, good])
    assert not fit_clean([])
    assert not fit_clean([good, {**good, "ring_fit": 0.09}, good])      # rings miss the board in one camera
    assert not fit_clean([good, {**good, "ring_fit": None}, good])      # unmeasured is not clean
    assert not fit_clean([good, {**good, "interp": 1}, good])
    assert not fit_clean([good, {**good, "ok": False}, good])

