"""sync_calibration: the ONE place a geometry write (or startup) recomputes st.calibration_id and
posts the three cam JSONs to central. It used to be copy-pasted three times — startup without the
`configured` guard — and computed the id twice per call."""
import json

import numpy as np
from fastapi.testclient import TestClient

from calibration.frames import calibration_id
from trainer.central_client import NullCentral
from trainer.routes.calibrate import sync_calibration


class _Sub(NullCentral):
    def __init__(self, configured=True, boom=False):
        self.configured = configured
        self.boom = boom
        self.calibs = []

    def post_calibration(self, payload):
        if self.boom:
            raise OSError("outbox full")
        self.calibs.append(payload)


def _seed(cal_root):
    for c in (0, 1, 2):
        d = cal_root / f"cam{c}"
        d.mkdir(parents=True)
        (d / "calibration.json").write_text(json.dumps({"camera": c, "homography": [1, 0, 0, 0, 1, 0, 0, 0, 1]}))


def _ctx(mk_app, cal_root, sub):
    app = mk_app(lambda: {}, submitter=sub, rig_id="rig-x", calibrate_out_root=cal_root)
    return app.state.ctx


def _elog_records(ctx):
    try:
        with open(ctx.elog_path) as f:
            return [json.loads(line) for line in f]
    except FileNotFoundError:
        return []


def test_configured_central_gets_the_snapshot_under_the_recomputed_id(tmp_path, mk_app):
    cal = tmp_path / "calib"
    _seed(cal)
    sub = _Sub()
    ctx = _ctx(mk_app, cal, sub)
    ctx.st.calibration_id = "stale"
    sync_calibration(ctx, "startup")
    assert ctx.st.calibration_id == calibration_id(str(cal))
    assert len(sub.calibs) == 1
    p = sub.calibs[0]
    assert p["rig_id"] == "rig-x" and p["calibration_id"] == ctx.st.calibration_id
    assert set(p["cams"]) == {"0", "1", "2"} and p["cams"]["1"]["camera"] == 1


def test_unconfigured_central_recomputes_but_posts_nothing(tmp_path, mk_app):
    cal = tmp_path / "calib"
    _seed(cal)
    sub = _Sub(configured=False)
    ctx = _ctx(mk_app, cal, sub)
    ctx.st.calibration_id = "stale"
    sync_calibration(ctx, "startup")
    assert ctx.st.calibration_id == calibration_id(str(cal))
    assert sub.calibs == []


def test_unknown_id_is_never_posted(tmp_path, mk_app, monkeypatch):
    cal = tmp_path / "calib"
    _seed(cal)
    sub = _Sub()
    ctx = _ctx(mk_app, cal, sub)

    def boom(root):
        raise ValueError("unreadable")
    monkeypatch.setattr("calibration.frames.calibration_id", boom)
    sync_calibration(ctx, "calibrate")
    assert ctx.st.calibration_id is None and sub.calibs == []


def test_a_failed_post_is_logged_and_never_raises(tmp_path, mk_app):
    cal = tmp_path / "calib"
    _seed(cal)
    ctx = _ctx(mk_app, cal, _Sub(boom=True))
    sync_calibration(ctx, "orientation")
    recs = [r for r in _elog_records(ctx) if r.get("where") == "calibration_enqueue_orientation"]
    assert recs and "outbox full" in recs[0]["err"]


def test_orientation_confirm_posts_once_with_the_new_id(tmp_path, mk_app):
    cal = tmp_path / "calib"
    _seed(cal)
    sub = _Sub()
    app = mk_app(lambda: {}, submitter=sub, calibrate_out_root=cal)
    r = TestClient(app).post("/calibrate/orientation", json={"cams": {"0": 3}})
    assert r.status_code == 200
    assert len(sub.calibs) == 1
    assert sub.calibs[0]["calibration_id"] == r.json()["calibration_id"] == calibration_id(str(cal))


class _BadReload:
    source = "model"

    def propose(self, frames, prev_frames=None):
        return None

    def reload(self):
        raise RuntimeError("homography load failed")


def test_a_failed_reload_reaches_the_decision_log(tmp_path, mk_app):
    cal = tmp_path / "calib"
    _seed(cal)
    app = mk_app(lambda: {}, throw_source=_BadReload(), calibrate_out_root=cal)
    r = TestClient(app).post("/calibrate/orientation", json={"cams": {"0": 3}})
    assert r.status_code == 200 and r.json()["reloaded"] is False
    recs = [x for x in _elog_records(app.state.ctx) if x.get("where") == "orientation_reload"]
    assert recs and "homography load failed" in recs[0]["err"]


def test_a_failed_autodetect_reaches_the_decision_log(tmp_path, mk_app):
    cal = tmp_path / "calib"
    _seed(cal)

    class _Sub2(_Sub):
        def read_orientation(self, images):
            raise TimeoutError("vlm timeout")
    f = np.zeros((720, 1280, 3), np.uint8)
    app = mk_app(lambda: {}, submitter=_Sub2(), calibrate_out_root=cal,
                 calibrate_fn=lambda: {0: f, 1: f, 2: f})
    assert TestClient(app).post("/calibrate/orientation/autodetect", json={}).json() == {"proposed": {}}
    recs = [x for x in _elog_records(app.state.ctx) if x.get("where") == "orientation_autodetect"]
    assert recs and "vlm timeout" in recs[0]["err"]


def test_incomplete_calibration_on_disk_stamps_unknown_not_the_old_id(tmp_path, mk_app):
    """better-qualified training data wins. With a camera's
    calibration.json gone, the old id no longer describes the geometry — an 'unknown' throw is
    kept apart by training, a wrongly-stamped one is trained on silently."""
    cal = tmp_path / "calib"
    _seed(cal)
    sub = _Sub()
    ctx = _ctx(mk_app, cal, sub)
    ctx.st.calibration_id = "the-previous-calibration"
    (cal / "cam2" / "calibration.json").unlink()
    sync_calibration(ctx, "calibrate")
    assert ctx.st.calibration_id is None and sub.calibs == []
    recs = [r for r in _elog_records(ctx) if r.get("where") == "calibration_id_calibrate"]
    assert recs and "incomplete" in recs[0]["err"]


def test_no_calibration_yet_stays_quietly_unknown(tmp_path, mk_app):
    ctx = _ctx(mk_app, tmp_path / "calib", _Sub())
    sync_calibration(ctx, "startup")
    assert ctx.st.calibration_id is None
    assert not [r for r in _elog_records(ctx) if r.get("where") == "calibration_id_startup"]


class _Model:
    source = "model"

    def __init__(self):
        self.on_reload = lambda: None

    def propose(self, frames, prev_frames=None):
        return None

    def reload(self):
        self.on_reload()


def test_no_dart_is_decided_between_the_new_geometry_and_its_id(tmp_path, mk_app):
    """A dart decided in between would be scored on the new calibration and stamped with the old one's id."""
    import threading
    cal = tmp_path / "calib"
    _seed(cal)
    model = _Model()
    app = mk_app(lambda: {}, throw_source=model, calibrate_out_root=cal)
    st = app.state.ctx.st
    st.calibration_id = "the-previous-calibration"
    ids, threads = [], []

    def decide():
        with st.scoring_lock:
            ids.append(st.calibration_id)

    def on_reload():
        t = threading.Thread(target=decide)
        t.start()
        t.join(timeout=0.3)                 # time enough to be decided, were it not held back
        threads.append(t)
    model.on_reload = on_reload
    r = TestClient(app).post("/calibrate/orientation", json={"cams": {"0": 3}})
    threads[0].join(timeout=5)
    assert ids == [r.json()["calibration_id"]] == [calibration_id(str(cal))]


def test_a_model_that_kept_the_old_geometry_stamps_unknown(tmp_path, mk_app):
    """The files are new and the model could not read them: neither id describes its darts."""
    cal = tmp_path / "calib"
    _seed(cal)
    sub = _Sub()
    app = mk_app(lambda: {}, throw_source=_BadReload(), submitter=sub, calibrate_out_root=cal)
    r = TestClient(app).post("/calibrate/orientation", json={"cams": {"0": 3}})
    assert r.status_code == 200 and r.json()["calibration_id"] is None
    assert app.state.ctx.st.calibration_id is None and sub.calibs == []
