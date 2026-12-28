"""`--no-monitor` without cameras: the board page works by tapping.

The install guide offers that command as the way to look at the board on any computer, so a
missing camera must not stop a game, and a computer's own webcam must never be opened for it."""
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer import capture, params
from trainer.central_client import NullCentral
from trainer.server import create_app
from trainer.session import SessionState
from trainer.throw_source import ManualThrowSource

ROOT = Path(__file__).resolve().parents[2]
GONE = "0:/dev/no-such-camera0,1:/dev/no-such-camera1,2:/dev/no-such-camera2"
T20 = {"x": 0.0, "y": 103.0}


def _app(tmp_path, capture_fn=dict, **kw):
    return TestClient(create_app(str(tmp_path), capture_fn=capture_fn, ts_fn=lambda: "1",
                                 monitor=None, telemetry_start=False, **kw))


def _state():
    return SessionState(session_dir=Path("."), throw_source=ManualThrowSource(), model_version="m",
                        player="Ann", calibration_id=None)


def _left(c):
    return c.get("/status").json()["state"]["score"]


# ---- the capture -----------------------------------------------------------------------------

def test_a_missing_camera_opens_none_of_them(tmp_path, monkeypatch, capsys):
    """A laptop has its own webcam at the first path. It is no board camera: leave it off."""
    webcam = tmp_path / "video0"
    webcam.touch()
    opened = []
    monkeypatch.setattr(capture, "grab_camera", lambda dev, n=9: opened.append(dev))
    grab = capture.manual_capture({0: str(webcam), 1: str(tmp_path / "video2")}, settle_ms=0)
    assert grab() == {}
    assert grab() == {}
    assert opened == []
    said = capsys.readouterr().out
    assert said.count("video2") == 1, "said once, not at every visit"


def test_a_camera_that_fails_leaves_no_half_set(tmp_path, monkeypatch, capsys):
    paths = {c: str(tmp_path / ("video%d" % c)) for c in (0, 1)}
    for p in paths.values():
        Path(p).touch()
    broken = {paths[1]}

    def grab_camera(dev, n=9):
        if dev in broken:
            raise RuntimeError("could not open camera " + dev)
        return np.zeros((2, 2, 3), np.uint8)
    monkeypatch.setattr(capture, "grab_camera", grab_camera)
    grab = capture.manual_capture(paths, settle_ms=0)
    assert grab() == {}
    assert "video1" in capsys.readouterr().out
    broken.clear()                           # plugged in again: pictures again, no restart
    assert sorted(grab()) == [0, 1]
    broken.add(paths[0])                     # and a new failure is said again
    assert grab() == {}
    assert "video0" in capsys.readouterr().out


# ---- the game --------------------------------------------------------------------------------

def test_a_game_is_played_by_tapping(tmp_path):
    c = _app(tmp_path)
    assert c.post("/game/new", json={"mode": "x01", "player": "Ann"}).status_code == 200
    for _ in range(3):
        assert c.post("/throw", json={"confirmed_mm": T20}).status_code == 200
    assert _left(c) == 321
    assert c.post("/undo", json={}).status_code == 200
    assert _left(c) == 381
    assert c.post("/throw", json={"confirmed_mm": T20}).status_code == 200
    assert c.post("/visit/new", json={}).status_code == 200
    assert c.post("/throw", json={"confirmed_mm": T20}).status_code == 200
    assert _left(c) == 261


def test_the_next_game_does_not_ask_for_a_pull(tmp_path, capsys):
    """No picture is not a picture of an empty board: kept as one, every later game read against it
    said "board not empty?"."""
    app = create_app(str(tmp_path), capture_fn=dict, ts_fn=lambda: "1", monitor=None,
                     telemetry_start=False)
    c = TestClient(app)
    for _ in range(3):
        r = c.post("/game/new", json={"mode": "x01", "player": "Ann"})
        assert r.status_code == 200 and not r.json().get("warning")
        assert c.get("/status").json()["awaiting_pull"] is False
        c.post("/throw", json={"confirmed_mm": T20})
        c.post("/visit/new", json={})
    assert app.state.ctx.st.empty_anchor is None
    said = capsys.readouterr().out
    assert "clean-board" not in said and "save failed" not in said and "not empty" not in said


def test_a_lost_picture_never_replaces_the_empty_board():
    from trainer.pipeline import anchor
    st = _state()
    empty = {0: np.zeros((2, 2, 3), np.uint8)}
    log = []
    elog = lambda ev, **k: log.append((ev, k))    # noqa: E731
    assert anchor.write_anchor(st, empty, "manual_pull", elog=elog) is True
    st.dirty_new_streak = 1
    assert anchor.write_anchor(st, {}, "manual_pull", elog=elog) is False
    assert st.empty_anchor is empty
    assert st.dirty_new_streak == 0, "the pull itself still counts"
    assert log[-1] == ("anchor_write_skipped", {"who": "manual_pull", "reason": "no_frames"})


def test_a_start_without_a_picture_takes_one_when_a_camera_answers():
    """On a board whose cameras are late, the picture is taken after the start, as it always was."""
    from trainer.pipeline import anchor
    st = _state()
    elog = lambda ev, **k: None    # noqa: E731
    anchor.request_transition_anchor(st, {}, "game_new", elog=elog, now=100.0)
    late = {0: np.zeros((2, 2, 3), np.uint8)}
    assert anchor.maybe_commit_seat_anchor(st, capture_fn=lambda: late, monitor=None, elog=elog,
                                           now=200.0)
    assert st.empty_anchor is late


def test_the_start_does_not_wait_for_cameras_that_are_not_there(tmp_path, monkeypatch):
    slept = []
    monkeypatch.setattr(params, "_CLEAN_BOARD_WAIT_S", 1.0)
    monkeypatch.setattr("trainer.pipeline.anchor.time.sleep", slept.append)
    assert _app(tmp_path).post("/game/new", json={"mode": "x01", "player": "Ann"}).status_code == 200
    assert slept == []


def test_detect_says_that_there_is_no_picture(tmp_path):
    """Never a proposal from an empty picture set: say it, and the tap still counts."""
    class Model:
        source = "model"

        def propose(self, frames, prev_frames=None):
            raise AssertionError("the model was asked about no picture")
    c = _app(tmp_path, throw_source=Model())
    c.post("/game/new", json={"mode": "x01", "player": "Ann"})
    r = c.post("/detect", json={})
    assert r.status_code == 503
    assert r.json()["detail"] == "no picture from the cameras. Tap the dart on the board."
    assert c.post("/throw", json={"confirmed_mm": T20}).status_code == 200
    assert _left(c) == 441


# ---- the command in the guides ---------------------------------------------------------------

@pytest.mark.parametrize("doc", ["README.md", "INSTALL.md", "docs/TROUBLESHOOTING.md"])
def test_the_guides_name_the_command(doc):
    assert "python3 -m trainer --no-autodarts-control --no-monitor" in (ROOT / doc).read_text()


def test_the_command_from_the_guide_starts_a_game(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if not re.match(r"DT_", k)}
    env["DT_HUB_URL"] = "http://127.0.0.1:9"
    log = tmp_path / "log"
    with log.open("w") as out:
        p = subprocess.Popen([sys.executable, "-m", "trainer", "--no-autodarts-control", "--no-monitor",
                              "--devices", GONE, "--out-dir", str(tmp_path / "data"), "--port", str(port)],
                             cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT)
    base = "http://127.0.0.1:%d" % port
    try:
        for _ in range(240):
            try:
                httpx.get(base + "/status", timeout=1)
                break
            except httpx.HTTPError:
                assert p.poll() is None, log.read_text()
                time.sleep(0.25)
        r = httpx.post(base + "/game/new", json={"mode": "x01", "player": "Ann"}, timeout=30)
        assert r.status_code == 200, log.read_text()
        assert httpx.post(base + "/throw", json={"confirmed_mm": T20}, timeout=30).status_code == 200
        assert httpx.get(base + "/status", timeout=5).json()["state"]["score"] == 441
        assert "no-such-camera0" in log.read_text()
    finally:
        p.terminate()
        p.wait(timeout=20)


def test_a_camera_that_does_not_answer_is_not_asked_at_every_tick():
    """Each try opens the cameras while the board is locked: once per settle time is enough."""
    from trainer.pipeline import anchor
    st, asked = _state(), []
    elog = lambda ev, **k: None    # noqa: E731
    anchor.request_transition_anchor(st, {}, "game_new", elog=elog, now=100.0)
    for tick in range(50):
        anchor.maybe_commit_seat_anchor(st, capture_fn=lambda: asked.append(1) or {}, monitor=None,
                                        elog=elog, now=110.0 + tick * 0.1)
    assert 2 <= len(asked) <= 5


def test_a_tapped_dart_is_no_dart_the_detection_missed(tmp_path):
    """There were no cameras to see it, so it says nothing about the detection."""
    from trainer.stats import detection
    app = create_app(str(tmp_path), capture_fn=dict, ts_fn=lambda: "1", monitor=None,
                     telemetry_start=False)
    c, stats = TestClient(app), app.state.ctx.stats
    assert c.post("/game/new", json={"mode": "x01", "player": "Ann"}).status_code == 200
    for _ in range(3):
        c.post("/throw", json={"confirmed_mm": T20})
    rows = stats._db.execute("SELECT context FROM throws").fetchall()
    origins = [json.loads(r[0])["dart_origin"] for r in rows]
    assert origins == ["unknown"] * 3
    meter = detection.summarize([detection.throw_bucket(o, False, False, False) for o in origins], [])
    assert meter["detection_acceptance"] is None


# ---- what a board without cameras sends ------------------------------------------------------

class _Central(NullCentral):
    configured = True

    def __init__(self):
        self.darts: list[str] = []

    def submit_throw(self, meta, throw_dir):
        self.darts.append(meta["capture_id"])


def _visit(c, *points):
    for point in points:
        assert c.post("/throw", json={"confirmed_mm": point}).status_code == 200
    assert c.post("/visit/new", json={}).status_code == 200


def _errors(c):
    lines = Path(c.app.state.ctx.elog_path).read_text().splitlines()
    return [e for e in map(json.loads, lines) if e["type"] == "error"]


def test_a_dart_without_a_picture_is_not_sent(tmp_path):
    """The dataset takes no throw without a picture: each one would be refused and kept for nothing."""
    central = _Central()
    c = _app(tmp_path, submitter=central)
    c.post("/game/new", json={"mode": "x01", "player": "Ann"})
    _visit(c, T20, T20, T20)
    assert central.darts == []
    run = c.app.state.ctx.stats.games()[0]["run_id"]
    assert [t["score"] for t in c.app.state.ctx.stats.throws(run)] == ["T20", "T20", "T20"]
    assert _errors(c) == [], "no camera is no fault here"


def test_nor_is_its_correction_after_the_game(tmp_path):
    central = _Central()
    c = _app(tmp_path, submitter=central)
    c.post("/game/new", json={"mode": "x01", "player": "Ann", "config": {"start": 170}})
    for point in (T20, T20, {"x": 0.0, "y": 0.0}):
        done = c.post("/throw", json={"confirmed_mm": point}).json()
    assert done["is_over"]
    assert c.post("/correct", json={"contact_mm": {"x": 0.0, "y": 10.0}}).status_code == 200
    run = c.app.state.ctx.stats.games()[0]["run_id"]
    assert [t["score"] for t in c.app.state.ctx.stats.throws(run) if not t["voided"]] == ["T20", "T20", "25"]
    assert central.darts == []


def test_one_dart_without_a_picture_does_not_hold_back_the_others(tmp_path):
    shots = iter([True, True, False] + [True] * 20)
    black = np.zeros((720, 1280, 3), np.uint8)
    central = _Central()
    c = _app(tmp_path, submitter=central, capture_fn=lambda: {n: black for n in range(3)} if next(shots) else {})
    c.post("/game/new", json={"mode": "x01", "player": "Ann"})
    _visit(c, T20, T20, T20)
    assert [d.rsplit("-", 1)[1] for d in central.darts] == ["ref", "t01", "t03"]
