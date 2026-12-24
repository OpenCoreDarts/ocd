"""The board microphone and the recent-report pictures ask for the admin PIN, and the clip
is given once to the session that started it."""
import pytest
from fastapi.testclient import TestClient

from trainer import board_mic, identity
from trainer.server import create_app
from trainer.tests.test_board_mic import WAV, FakeArecord
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity_endpoints import _frames

PIN = "2580"
HOSTED = {"x-dt-source": "hosted"}
MIC = "x-ocd-mic"


def _app(out):
    return create_app(str(out), capture_fn=_frames, ts_fn=lambda: "1", submitter=_ClaimSub(),
                      telemetry_start=False, rig_id="board-a")


def _arm(monkeypatch):
    """Stand in for arecord on the board mic this test builds.

    The stand-in is the mic's own popen, not subprocess.Popen. Patching the module's Popen
    also catches a telemetry beat on the same worker, and that beat then looks like a recording.
    """
    started = []
    real_init = board_mic.BoardMic.__init__

    def init(self, work_dir, **kw):
        def popen(argv, **_kw):
            proc = FakeArecord(argv)
            started.append(proc)
            return proc
        kw.setdefault("devices", lambda: ["plughw:1,0"])
        kw.setdefault("which", lambda _n: "/usr/bin/arecord")
        kw.setdefault("popen", popen)
        real_init(self, work_dir, **kw)

    monkeypatch.setattr(board_mic.BoardMic, "__init__", init)
    return started


def _open(tmp_path):
    return TestClient(_app(tmp_path))


def _pin_board(tmp_path):
    c = _open(tmp_path)
    assert c.post("/identity/new", json={"player": "tester"}).status_code == 200
    owner = _npub_of(tmp_path, "tester")
    assert c.post("/api/admin/v1/pin", json={"npub": owner, "pin": PIN}).status_code == 200
    tok = c.post("/api/admin/v1/unlock", json={"npub": owner, "pin": PIN}).json()["token"]
    return c, {"X-OCD-Admin": tok}


def test_the_clip_is_given_once_to_the_session_that_started_it(tmp_path, monkeypatch):
    started = _arm(monkeypatch)
    c = _open(tmp_path)
    r = c.post("/feedback/mic/start", json={})
    assert r.status_code == 200, r.text
    token = r.json().get("clip_token")
    assert isinstance(token, str) and len(token) >= 16
    assert "clip_token" not in c.get("/feedback/mic").json()
    assert c.post("/feedback/mic/stop", json={}).json()["clip"] is True
    assert started
    bare = c.get("/feedback/mic/clip.wav")
    assert bare.status_code == 404
    other = c.get("/feedback/mic/clip.wav", headers={MIC: "someone-elses-token"})
    assert other.status_code == 404
    once = c.get("/feedback/mic/clip.wav", headers={MIC: token})
    assert once.status_code == 200 and once.content == WAV
    assert c.get("/feedback/mic/clip.wav", headers={MIC: token}).status_code == 404


@pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")
def test_a_pin_board_asks_before_the_microphone_opens(tmp_path, monkeypatch):
    started = _arm(monkeypatch)
    c, h = _pin_board(tmp_path)
    r = c.post("/feedback/mic/start", json={})
    assert r.status_code == 409 and r.json()["code"] == "admin_pin", r.text
    assert r.json()["action"] == "feedback_mic"
    assert started == []
    assert c.get("/feedback/mic").json()["recording"] is False
    hosted = c.post("/feedback/mic/start", json={}, headers=HOSTED)
    assert hosted.status_code == 403 and hosted.json()["code"] == "at_board"
    assert started == []
    ok = c.post("/feedback/mic/start", json={}, headers=h)
    assert ok.status_code == 200 and ok.json()["recording"] is True, ok.text
    token = ok.json()["clip_token"]
    assert c.post("/feedback/mic/stop", json={}).status_code == 409
    assert c.post("/feedback/mic/stop", json={}, headers=h).status_code == 200
    assert c.post("/feedback/mic/discard", json={}).status_code == 409
    assert c.get("/feedback/mic/clip.wav").status_code == 409
    assert c.get("/feedback/mic/clip.wav", headers={**h, MIC: token}).status_code == 200


@pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")
def test_recent_reports_and_their_pictures_ask_on_a_pin_board(tmp_path):
    c, h = _pin_board(tmp_path)
    recent = c.get("/feedback/recent")
    assert recent.status_code == 409 and recent.json()["code"] == "admin_pin"
    assert recent.json()["action"] == "feedback_recent"
    shot = c.get("/feedback/abcdef/shot.png")
    assert shot.status_code == 409 and shot.json()["code"] == "admin_pin"
    hosted = c.get("/feedback/recent", headers=HOSTED)
    assert hosted.status_code == 403 and hosted.json()["code"] == "at_board"
    assert c.get("/feedback/recent", headers=h).status_code == 200
    assert c.get("/feedback/mic").status_code == 200


def test_recent_reports_stay_open_on_a_board_with_no_pin(tmp_path):
    c = _open(tmp_path)
    assert c.get("/feedback/recent").status_code == 200
    assert c.get("/feedback/mic").status_code == 200
