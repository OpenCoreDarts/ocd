"""The moved-camera check wired into the board (0.11.45): every round's reference reaches it, its
verdict rides the round's uploads (reference AND darts, inside `context` — central stores it as
sent), /status and the heartbeat carry it, and step 3 withholds a flagged camera."""
import json

from fastapi.testclient import TestClient

from trainer import camera_fit
from trainer.tests.test_provenance_stamping import RecordingSubmitter, _app, _seed_cal


def _game(cl, pipe):
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})
    assert pipe.camera_fit.drain()
    for _ in range(3):
        cl.post("/throw", json={"confirmed_mm": {"x": 10.0, "y": 0.0}})


def test_the_rounds_uploads_carry_the_cameras_fit(tmp_path):
    cal = tmp_path / "calibration"
    _seed_cal(cal)
    sub = RecordingSubmitter()
    app = _app(tmp_path, sub, cal)
    cl = TestClient(app)
    pipe = app.state.pipe
    _game(cl, pipe)
    metas = [m for m, _ in sub.throws]
    assert len(metas) == 4
    fits = [m["context"]["camera_fit"] for m in metas]
    assert all(f == fits[0] for f in fits)                     # the reference and its three darts
    f = fits[0]
    assert f["state"] == "done" and f["moved"] == [] and set(f["cams"]) == {"0", "1", "2"}
    assert all(not c["j"] and c["why"] == "dark" for c in f["cams"].values())   # black test frames
    # the dart's own context survives beside it
    darts = [m for m in metas if m.get("ring") != "reference"]
    assert all(len(m["context"]) > 1 for m in darts)
    st = cl.get("/status").json()["calibration"]
    assert st["camera_fit"]["moved"] == [] and st["camera_fit"]["cams"]["1"]["label"].startswith("Camera 2")
    assert "drift" in st                                       # the old field keeps its place
    assert (tmp_path / "camera_fit" / "state.json").exists()   # on the data dir, not the ramdisk


def test_a_flagged_camera_is_named_on_every_upload_and_withheld_from_step_3(tmp_path):
    cal = tmp_path / "calibration"
    _seed_cal(cal)
    sub = RecordingSubmitter()
    app = _app(tmp_path, sub, cal)
    cl = TestClient(app)
    pipe = app.state.pipe
    pipe.camera_fit.detector.state = {"cal": pipe.st.calibration_id,
                                      "cams": {"1": {"base": [0.7], "streak": 2, "moved": True}}}
    _game(cl, pipe)
    metas = [m for m, _ in sub.throws]
    assert all(m["context"]["camera_fit"]["moved"] == [1] for m in metas)
    assert pipe.step3.withheld_fn() == [1]
    st = cl.get("/status").json()["calibration"]["camera_fit"]
    assert st["moved"] == [1] and st["cams"]["1"]["moved"]
    #: Step 3 live tells the check what it served without; /status carries the severe list
    assert pipe.step3.scored_fn == pipe.camera_fit.note_scored
    for _ in range(3):
        pipe.camera_fit.note_scored([1])
    st = cl.get("/status").json()["calibration"]["camera_fit"]
    assert st["severe"] == [1] and st["cams"]["1"]["severe"] == "unused" and st["cams"]["1"]["unused_darts"] == 3


def test_the_heartbeat_carries_a_compact_copy_and_keeps_drift(tmp_path):
    from trainer.telemetry import Telemetry
    cal = tmp_path / "calibration"
    _seed_cal(cal)
    app = _app(tmp_path, RecordingSubmitter(), cal)
    view = TestClient(app).get("/status").json()
    tel = Telemetry(RecordingSubmitter(), "rig-x", str(cal), str(tmp_path / "ev.jsonl"), lambda: view,
                    data_dir=str(tmp_path))
    detail = tel.health()["detail"]
    assert "drift" in detail                                   # central's readers see what they saw
    fit = detail["camera_fit"]
    assert set(fit) == {"cal", "moved", "keeps_moving", "sev", "cams"} and set(fit["cams"]["0"]) >= {"s", "j", "m", "lj"}
    assert json.dumps(fit)
    assert camera_fit.compact(None) is None


def test_a_mid_game_recalibration_clears_the_alarm_at_once(tmp_path, monkeypatch):
    """Recalibrate between visits of a running game: /status, step 3 and the next upload stop naming
    the camera before any new round opens."""
    from trainer.tests.test_provenance_stamping import _fake_calibrate
    cal = tmp_path / "calibration"
    _seed_cal(cal)
    sub = RecordingSubmitter()
    app = _app(tmp_path, sub, cal)
    cl = TestClient(app)
    pipe = app.state.pipe
    pipe.camera_fit.detector.state = {"cal": pipe.st.calibration_id,
                                      "cams": {"1": {"base": [0.7], "streak": 2, "moved": True}}}
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 2}})
    assert pipe.camera_fit.drain()
    assert cl.get("/status").json()["calibration"]["camera_fit"]["moved"] == [1]
    _fake_calibrate(monkeypatch, reproj_mm=5.0)
    assert cl.post("/calibrate").status_code == 200
    st = cl.get("/status").json()["calibration"]["camera_fit"]
    assert st["moved"] == [] and st["calibration_id"] == pipe.st.calibration_id
    assert pipe.step3.withheld_fn() == []
