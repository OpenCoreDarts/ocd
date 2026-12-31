"""Darts on a board with four cameras, from the motion trigger to the saved throw.

The whole board runs: its calibration on disk, the scoring source, Step 3, the visit and the stored pictures.
Only the cameras and the per-camera model are stood in for (test_ncam_step3.PointFinder)."""
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from calibration.tests.synthetic_rig import pictures, ring, write_calibration
from trainer.board_model import BoardModel
from trainer.central_client import build_throw_upload
from trainer.server import create_app
from trainer.tests.test_ncam_step3 import QUARTERS, PointFinder, Refiner
from trainer.tests.test_release_cooldown import _SpyMon, _Sub

T20, S5, D8 = (0.0, 103.0), (-40.0, 125.0), (-157.9, -51.3)


class Central(_Sub):
    def __init__(self):
        self.throws: list = []

    def submit_throw(self, meta, throw_dir, **kw):
        self.throws.append((meta, Path(throw_dir)))


class Cameras(_SpyMon):
    """What the cameras see: the board with the darts thrown so far."""

    def __init__(self, cams):
        super().__init__()
        self.cams, self.darts, self.t = cams, [], 1.0
        self.now = pictures(cams)

    def throw(self, tip, hidden=()):
        self.darts.append(tip)
        self.now = pictures(self.cams, tips=self.darts, hidden=hidden)
        self.t += 1.0
        self.arm(self.now, landed_at=self.t, peak=900)

    def snapshot(self):
        return self.now

    def fps(self):
        return {c: 30.0 for c in self.cams}


class Board:
    def __init__(self, tmp_path, cams, true=None):
        root = write_calibration(tmp_path / "calibration", cams)
        self.mon = Cameras(true or cams)
        ids = tuple(sorted(cams))
        installed = BoardModel(root, "/model/file.onnx", "", True, cams=ids).installed()
        assert installed is not None
        source, version = installed
        self.central = Central()
        self.app = create_app(str(tmp_path), capture_fn=self.mon.snapshot, ts_fn=lambda: "1", throw_source=source,
                              model_version=version, monitor=self.mon, batch_review=True, cams=ids,
                              submitter=self.central)
        self.pipe, self.st = self.app.state.pipe, self.app.state.ctx.st
        self.pipe.step3._session_factory = lambda p: PointFinder()
        self.pipe.step3._refiner_factory = lambda p: Refiner()
        self.client = TestClient(self.app)
        r = self.client.post("/game/new", json={"mode": "x01", "config": {"start": 501}, "player": "Ann"})
        assert r.status_code == 200, r.text

    def throw(self, tip, **kw):
        self.mon.throw(tip, **kw)
        self.pipe.decide_once()
        return self.status()["held"][-1]

    def status(self):
        return self.client.get("/status").json()


@pytest.fixture
def board(tmp_path, monkeypatch):
    monkeypatch.setattr("trainer.params.STEP3", "live")
    # any file that exists: the finder and the refiner are stand-ins, and a source checkout has no model files
    monkeypatch.setattr("trainer.params.STEP3_MODEL", __file__)
    monkeypatch.setattr("trainer.params.WIRE_REFINER_MODEL", __file__)
    monkeypatch.setattr("trainer.params.GEOM_ARBITRATE", True)
    monkeypatch.setattr("trainer.params.GEOM_ARB_DEADLINE_MS", 30000.0)     # a busy test machine is not the subject
    # The board photographs itself again 1.5 s after a start. Drawing the first dart takes longer than that on a slow
    # computer, and these cameras show it at once, so the new empty picture would already have the dart in it.
    monkeypatch.setattr("trainer.params._GAME_START_ANCHOR_SETTLE_S", 3600.0)
    return lambda cams, **kw: Board(tmp_path, cams, **kw)


@pytest.mark.parametrize("cams", [ring(*QUARTERS), ring(*QUARTERS[:3], ids=(0, 1, 3)), ring(90, 210),
                                  ring(*QUARTERS, hw=(480, 640)), ring(*QUARTERS, hw=(1080, 1920))],
                         ids=["four", "ids-with-gaps", "two", "640x480", "1920x1080"])
def test_a_visit_scores_dart_by_dart(cams, board):
    b = board(cams)
    held = [b.throw(t) for t in (T20, S5, D8)]
    assert [(h["ring"], h["sector"]) for h in held] == [("triple", 20), ("single", 5), ("double", 8)]
    assert not any(h["no_position"] for h in held)
    assert b.status()["camera_ids"] == sorted(cams)


def test_one_covered_and_one_bumped_camera(board):
    b = board(ring(*QUARTERS, shift={2: (0.0, 40.0)}), true=ring(*QUARTERS))
    held = [b.throw(T20), b.throw(D8, hidden=(0,))]
    assert [(h["ring"], h["sector"]) for h in held] == [("triple", 20), ("double", 8)]


def test_the_upload_has_every_camera_and_the_calibration_it_was_scored_on(board):
    b = board(ring(*QUARTERS))
    for t in (T20, S5, D8):
        b.throw(t)
    b.pipe.commit_held()
    b.pipe.flush_visit()
    assert len(b.central.throws) == 4, "the empty board and three darts"
    for meta, folder in b.central.throws:
        assert meta["calibration_id"] == b.st.calibration_id
        assert meta.get("model_version", "unknown") == "unknown", "no three-camera model scored this"
        files, _ = build_throw_upload(meta, str(folder), jpeg3=True)
        assert {f[1][0].partition(".")[0] for f in files} == {"cam0", "cam1", "cam2", "cam3"}


def test_a_dart_is_never_lost_when_scoring_fails(board):
    """Without the per-camera model the lines of the cameras still place it; without both it is a MISS the
    player can place by hand. It must not vanish."""
    b = board(ring(*QUARTERS))

    def broken(*a, **kw):
        raise RuntimeError("the model file is damaged")
    b.pipe.step3._evaluate = broken
    h = b.throw(T20)
    assert (h["ring"], h["sector"]) == ("triple", 20) and h["source"] == "model"
    b.pipe.geom_arbiter.start = lambda *a, **kw: None
    h = b.throw(S5)
    assert h["no_position"] and h["score"] == "MISS"
    assert len(b.status()["held"]) == 2
