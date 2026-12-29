"""A board without a calibration starts in tap mode. Its first calibration must bring the model in, without a restart.

These tests run the real start-up (`trainer.__main__.main`). Only the cameras, the camera solver and the model file
are stood in for: the fault was in how start-up wires the parts together, where a test of one part cannot see it.
"""
import json
import os
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer import __main__ as main
from trainer.throw_source import Proposal

GONE = "0:/dev/no-such-camera0,1:/dev/no-such-camera1,2:/dev/no-such-camera2"
RINGS = {k: {"flips": 20, "same": 0, "mean_score": 0.5} for k in ("triple_outer", "double_outer")}


class Model:
    """Like ModelThrowSource: it cannot be built without the three cameras' geometry."""
    source = "model"
    channel_order = "rig"
    broken = False

    def __init__(self, weights, device="cpu", cal_dir=None):
        if Model.broken:
            raise RuntimeError("the model file is damaged")
        self.weights = weights
        self.cal_dir = str(cal_dir)
        self.reload()

    def reload(self):
        self.reproj = [json.loads(Path(self.cal_dir, "cam%d" % n, "calibration.json").read_text())["reproj_error_mm"]
                       for n in (0, 1, 2)]

    def propose(self, frames, prev_frames=None):
        return Proposal(contact_mm={"x": 0.0, "y": 103.0}, source="model")


class Sync:
    """The model download, without a network."""
    made: list = []

    def __init__(self, base_url, token, model_path, on_ready, make_source, **kw):
        self.make_source, self.on_ready, self.wakes = make_source, on_ready, 0
        Sync.made.append(self)

    def start(self):
        pass

    def wake(self):
        self.wakes += 1


@pytest.fixture
def board(tmp_path, monkeypatch):
    """run(scenario): start the board, hand the scenario a client and the app, stop the board."""
    weights = tmp_path / "deb" / "tipnet.onnx"
    weights.parent.mkdir()
    weights.write_bytes(b"model")
    fit = {"reproj": 2.0}

    def solve(img, cam, out_root, overlay_root=None):
        res = {"camera": cam, "homography": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "reproj_error_mm": fit["reproj"],
               "orientation": {"k": 0, "confidence": 0.9, "resolved": True},
               "wires": {"n_detected": 20, "n_interpolated": 0}, "rings": {}, "rings_gate": RINGS}
        d = Path(out_root) / ("cam%d" % cam)
        d.mkdir(parents=True, exist_ok=True)
        (d / "calibration.json").write_text(json.dumps(res))
        return res

    real_create = main.create_app

    def create_app(**kw):
        frame = np.full((72, 128, 3), 100, np.uint8)
        return real_create(calibrate_fn=lambda: {c: frame.copy() for c in range(4)}, telemetry_start=False, **kw)

    monkeypatch.setattr("calibration.autocalibrate.calibrate_camera_from_image", solve)
    monkeypatch.setattr("model.infer.CAL", str(tmp_path / "no-bundled-calibration"))
    monkeypatch.setattr("trainer.model_sync.ModelSync", Sync)
    monkeypatch.setattr("trainer.control.announce.Announcer.start", lambda self: None)
    monkeypatch.setattr(main, "create_app", create_app)
    monkeypatch.setattr("trainer.board_model.ModelThrowSource", Model)
    monkeypatch.setattr(main.faulthandler, "enable", lambda **kw: None)
    monkeypatch.setenv("DT_STAGE_DIR", "")
    monkeypatch.setenv("DT_FIELDAB", "0")
    Sync.made.clear()
    Model.broken = False

    class Board:
        out = tmp_path / "data"
        packaged = weights

        def fits(self, good: bool, mm=2.0):
            fit["reproj"] = mm if good else 40.0

        def run(self, scenario, *extra):
            done: list = []

            def serve(server):
                app: Any = server.config.app
                scenario(TestClient(app), app)
                done.append(True)
            monkeypatch.setattr(main.uvicorn.Server, "run", serve)
            main.main(["--out-dir", str(self.out), "--rig-id", "board-a", "--devices", GONE, "--no-monitor",
                       "--no-autodarts-control", "--model-weights", str(weights), *extra])
            assert done
    return Board()


CENTRAL = ("--central-url", "http://127.0.0.1:9", "--central-token", "t")


def _has_model(client):
    """What the board page goes by."""
    return client.get("/status").json()["has_model"]


def test_the_first_calibration_brings_the_model_in(board, capsys):
    def scenario(client, app):
        assert "NO USABLE CALIBRATION" in capsys.readouterr().out
        assert not _has_model(client)
        r = client.post("/calibrate")
        assert r.status_code == 200, r.text
        assert r.json()["reloaded"] is True
        assert _has_model(client)
        src = app.state.ctx.st.throw_source
        assert src.weights == str(board.packaged) and src.cal_dir == str(board.out / "calibration")
        # and it is a source like any other from here on: the next calibration reloads it
        board.fits(True)
        (board.out / "calibration" / "cam0" / "calibration.json").unlink()
        assert client.post("/calibrate").json()["reloaded"] is True
        assert app.state.ctx.st.throw_source is src
    board.run(scenario)


def test_the_downloaded_model_is_the_one_that_comes_in_with_its_version(board):
    board.out.mkdir()
    ota = board.out / "tipnet.onnx"
    ota.write_bytes(b"newer")
    Path(str(ota) + ".version").write_text("20270101-1")

    def scenario(client, app):
        client.post("/calibrate")
        assert app.state.ctx.st.throw_source.weights == str(ota)
        assert app.state.ctx.st.model_version == "20270101-1"
    board.run(scenario)


def test_a_rejected_first_calibration_brings_nothing_in(board):
    """Not now, not with a model that arrives later, and not at the next start."""
    board.fits(False)

    def scenario(client, app):
        assert client.post("/calibrate").status_code == 422
        assert not list((board.out / "calibration").rglob("*.json"))
        assert not _has_model(client)
        with pytest.raises(RuntimeError, match="calibration"):
            Sync.made[0].make_source(str(board.packaged))
    board.run(scenario, *CENTRAL)
    board.run(lambda client, app: _still_without(client))


def _still_without(client):
    assert not _has_model(client)
    assert client.get("/status").json()["calibration"]["id"] is None


def test_a_model_that_arrives_after_the_first_calibration_loads(board):
    """No model file yet: the calibration asks for the download at once, and what arrives can be built."""
    board.packaged.unlink()

    def scenario(client, app):
        sync = Sync.made[0]
        with pytest.raises(RuntimeError, match="calibration"):
            sync.make_source("arrived.onnx")
        r = client.post("/calibrate")
        assert r.status_code == 200 and r.json()["reloaded"] is False
        assert not _has_model(client)
        assert sync.wakes == 1
        sync.on_ready(sync.make_source("arrived.onnx"), "20270101-2")
        app.state.ctx.maybe_swap_model()
        assert _has_model(client) and app.state.ctx.st.model_version == "20270101-2"
    board.run(scenario, *CENTRAL)


FOUR_DEVICES = ("--devices", GONE + ",3:/dev/no-such-camera3")


def test_a_board_with_four_cameras_goes_live_without_the_three_camera_model(board, capsys):
    """It scores with all four, fetches no model it cannot run, and names none on its darts."""
    def scenario(client, app):
        assert "missing cam0, cam1, cam2, cam3" in capsys.readouterr().out
        assert not _has_model(client)
        assert client.post("/calibrate").json()["reloaded"] is True
        assert _has_model(client)
        serves_four(client, app)

    def serves_four(client, app):
        st = app.state.ctx.st
        assert sorted(st.throw_source.geometry_for_refiner()[0]) == [0, 1, 2, 3]
        assert st.model_version == "unknown" and st.calibration_id
        assert not Sync.made and client.get("/status").json()["camera_ids"] == [0, 1, 2, 3]
    board.run(scenario, *CENTRAL, *FOUR_DEVICES)
    board.run(serves_four, *CENTRAL, *FOUR_DEVICES)      # and after a restart


def test_the_packaged_calibration_is_never_put_on_a_board_with_other_cameras(board, tmp_path, monkeypatch):
    from calibration.tests.synthetic_rig import ring, write_calibration
    monkeypatch.setattr("model.infer.CAL", str(write_calibration(tmp_path / "bundled", ring(90, 198, 324))))
    two = ("--devices", "0:/dev/no-such-camera0,1:/dev/no-such-camera1")
    board.run(lambda client, app: _still_without(client), *two)
    board.run(lambda client, app: _still_without(client), *FOUR_DEVICES)
    assert not list(board.out.rglob("calibration.json"))


def test_a_restored_calibration_brings_the_model_in(board):
    from trainer.routes.backup import _apply_calibration

    def scenario(client, app):
        for n in (0, 1, 2):
            d = board.out / "calibration" / ("cam%d" % n)
            d.mkdir(parents=True)
            (d / "calibration.json").write_text(json.dumps({"reproj_error_mm": 1.0, "homography": np.eye(3).tolist()}))
        _apply_calibration(app.state.ctx)
        assert _has_model(client)
    board.run(scenario)


def test_a_model_that_does_not_load_leaves_the_calibration_saved_and_the_board_running(board):
    Model.broken = True

    def scenario(client, app):
        r = client.post("/calibrate")
        assert r.status_code == 200 and r.json()["reloaded"] is False
        assert app.state.ctx.st.calibration_id
        assert not _has_model(client)
    board.run(scenario)


def test_a_calibrated_board_starts_with_the_model_as_before(board):
    board.run(lambda client, app: client.post("/calibrate"))

    def scenario(client, app):
        assert _has_model(client)
        src = app.state.ctx.st.throw_source
        assert src.weights == str(board.packaged) and os.path.isdir(src.cal_dir)
    board.run(scenario)


def test_a_model_that_was_waiting_scores_on_the_new_calibration(board):
    """Downloaded and built before the board was calibrated again, swapped in after it."""
    def scenario(client, app):
        ctx = app.state.ctx
        assert client.post("/calibrate").status_code == 200
        Sync.made[0].on_ready(Sync.made[0].make_source("newer.onnx"), "20270101-3")
        assert ctx.st.pending_source.reproj == [2.0, 2.0, 2.0]
        board.fits(True, 3.0)
        assert client.post("/calibrate").status_code == 200
        ctx.maybe_swap_model()
        assert ctx.st.model_version == "20270101-3" and ctx.st.throw_source.reproj == [3.0, 3.0, 3.0]
    board.run(scenario, *CENTRAL)


def test_a_waiting_model_that_cannot_read_the_calibration_stays_out(board, capsys):
    def scenario(client, app):
        ctx = app.state.ctx
        assert client.post("/calibrate").status_code == 200
        serving = ctx.st.throw_source
        Sync.made[0].on_ready(Sync.made[0].make_source("newer.onnx"), "20270101-3")
        cam = board.out / "calibration" / "cam1" / "calibration.json"
        good = cam.read_text()
        cam.write_text("{")
        capsys.readouterr()
        for _ in range(3):                                   # asked at every quiet moment
            ctx.maybe_swap_model()
        assert ctx.st.throw_source is serving
        assert capsys.readouterr().out.count("20270101-3") == 1
        cam.write_text(good)
        ctx.maybe_swap_model()
        assert ctx.st.model_version == "20270101-3"
    board.run(scenario, *CENTRAL)


def test_a_newer_model_that_came_in_meanwhile_serves_in_the_end(board, monkeypatch):
    """The download runs beside the first calibration: the installed file it read first is the older one."""
    def scenario(client, app):
        ctx = app.state.ctx
        real = ctx.board_model.installed

        def slow():
            older = real()
            Sync.made[0].on_ready(Sync.made[0].make_source("newer.onnx"), "20270101-4")
            ctx.maybe_swap_model()
            return older
        monkeypatch.setattr(ctx.board_model, "installed", slow)
        r = client.post("/calibrate")
        assert r.status_code == 200 and r.json()["reloaded"] is True
        ctx.maybe_swap_model()                               # the next quiet moment
        assert ctx.st.model_version == "20270101-4"
    board.run(scenario, *CENTRAL)


def test_no_model_comes_in_while_the_calibration_files_change(board, monkeypatch):
    """Between the first camera's file and the last one a model would read two calibrations at once."""
    from trainer import calib_attempt

    def scenario(client, app):
        ctx = app.state.ctx
        assert client.post("/calibrate").status_code == 200
        Sync.made[0].on_ready(Sync.made[0].make_source("newer.onnx"), "20270101-3")
        waiting, serving = ctx.st.pending_source, ctx.st.throw_source
        real = os.replace
        seen = []

        def step(tmp, path):
            real(tmp, path)
            if str(path).endswith(os.path.join("cam0", "calibration.json")):
                ctx.maybe_swap_model()                       # the decision loop's quiet moment
                seen.append((ctx.st.throw_source is serving, waiting.reproj))
        monkeypatch.setattr(calib_attempt.os, "replace", step)
        board.fits(True, 3.0)
        assert client.post("/calibrate").status_code == 200
        monkeypatch.setattr(calib_attempt.os, "replace", real)
        assert seen == [(True, [2.0, 2.0, 2.0])]
        ctx.maybe_swap_model()
        assert ctx.st.throw_source is waiting and waiting.reproj == [3.0, 3.0, 3.0]
    board.run(scenario, *CENTRAL)


def test_a_model_replaced_while_it_is_read_never_gets_the_other_ones_version(board):
    """A throw stamped with a version that did not score it would be trained on as that version's work."""
    board.out.mkdir()
    ota = board.out / "tipnet.onnx"
    ota.write_bytes(b"older")
    version = Path(str(ota) + ".version")
    version.write_text("20270101-1")

    def scenario(client, app):
        bm = app.state.ctx.board_model
        bm.calibrated = True
        for n in (0, 1, 2):
            d = board.out / "calibration" / ("cam%d" % n)
            d.mkdir(parents=True)
            (d / "calibration.json").write_text(json.dumps({"reproj_error_mm": 1.0}))
        build, reads = bm.source, []

        def replaced_meanwhile(path):
            src = build(path)
            src.data = Path(path).read_bytes()
            if not reads:
                ota.write_bytes(b"newer")
                version.write_text("20270101-2")
            reads.append(path)
            return src
        bm.source = replaced_meanwhile
        src, ver = bm.installed()
        assert (src.data, ver) == (b"newer", "20270101-2") and len(reads) == 2
    board.run(scenario)
