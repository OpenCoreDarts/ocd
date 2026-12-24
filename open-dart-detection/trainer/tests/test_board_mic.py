"""The voice note on the board's own microphone.

Never a dead button: the Record button shows only when this board has a capture device the
trainer may open AND a recorder. Never in the background: only a JSON POST from the Record button
starts it, one at a time, at most 60 s, and the clip is gone once sent or discarded."""
import base64
import subprocess

import pytest
from fastapi.testclient import TestClient

from trainer import board_mic
from trainer.board_mic import BoardMic, MicBusy, audio_kind, capture_devices
from trainer.central_client import Submitter
from trainer.outbox import Outbox
from trainer.server import create_app

PCM = """00-00: bcm2835 HDMI : bcm2835 HDMI : playback 1
01-00: USB Audio : USB Audio : playback 1 : capture 1
02-00: Headset : USB Audio : capture 1
"""
WAV = b"RIFF" + (36 + 3200).to_bytes(4, "little") + b"WAVEfmt " + b"\x00" * 32 + b"\x01\x00" * 1600


def _sound(tmp_path, pcm=PCM, nodes=("pcmC1D0c", "pcmC2D0c"), mode=0o660):
    (tmp_path / "pcm").write_text(pcm)
    snd = tmp_path / "snd"
    snd.mkdir()
    for n in nodes:
        (snd / n).write_text("")
        (snd / n).chmod(mode)
    return str(tmp_path / "pcm"), str(snd)


def test_the_probe_lists_capture_devices_and_opens_none(tmp_path):
    pcm, snd = _sound(tmp_path)
    assert capture_devices(pcm, snd) == ["plughw:1,0", "plughw:2,0"]


def test_a_device_the_trainer_may_not_open_does_not_count(tmp_path, monkeypatch):
    """The trainer runs as `opendarts`, outside the audio group. A mode-000 node is not enough to
    show that here: CI runs as root, and root may open it anyway. So the access check itself says
    no, for exactly the nodes asked about (0.11.88's first CI run)."""
    pcm, snd = _sound(tmp_path, mode=0o000)
    asked = []
    monkeypatch.setattr(board_mic.os, "access", lambda p, m: asked.append(str(p)) or False)
    assert capture_devices(pcm, snd) == []
    assert asked and all("/pcmC" in p and p.endswith("c") for p in asked)


def test_no_sound_cards_no_microphone(tmp_path):
    assert capture_devices(str(tmp_path / "missing"), str(tmp_path)) == []
    pcm, snd = _sound(tmp_path, pcm="00-00: HDMI : HDMI : playback 1\n", nodes=())
    assert capture_devices(pcm, snd) == []


class FakeArecord:
    """Stands in for arecord: writes the WAV when stopped (SIGINT), or exits at once if busy."""
    def __init__(self, argv, busy=False, **kw):
        self.argv, self.busy, self.code = argv, busy, (1 if busy else None)
        self.stderr = type("E", (), {"read": lambda s: b"audio open error: Device or resource busy"})()
        self.signals = []

    def poll(self):
        return self.code

    def send_signal(self, sig):
        self.signals.append(sig)
        open(self.argv[-1], "wb").write(WAV)
        self.code = 0

    def wait(self, timeout=None):
        return self.code

    def kill(self):
        self.code = -9


def _mic(tmp_path, devices=("plughw:1,0",), which="/usr/bin/arecord", busy=False):
    made = []

    def popen(argv, **kw):
        made.append(FakeArecord(argv, busy=busy, **kw))
        return made[-1]
    return BoardMic(tmp_path, devices=lambda: list(devices), which=lambda n: which,
                    popen=popen), made


def test_a_recording_is_bounded_and_runs_without_a_shell(tmp_path):
    mic, made = _mic(tmp_path)
    mic.start()
    argv = made[0].argv
    assert argv[0] == "/usr/bin/arecord" and argv[argv.index("-d") + 1] == "60"
    assert argv[argv.index("-D") + 1] == "plughw:1,0" and argv[argv.index("-r") + 1] == "16000"
    assert mic.status()["recording"] is True
    with pytest.raises(MicBusy):
        mic.start()                                              # one at a time
    got = mic.stop()
    assert made[0].signals and got["bytes"] == len(WAV)
    assert mic.status()["clip"] is True and mic.clip() == WAV
    assert mic.take() == WAV and not mic.path.exists(), "a sent clip is gone"


def test_no_microphone_or_no_recorder_refuses_to_start(tmp_path):
    for devices, which in (((), "/usr/bin/arecord"), (("plughw:1,0",), None)):
        mic, made = _mic(tmp_path, devices=devices, which=which)
        assert mic.available() is False
        with pytest.raises(MicBusy):
            mic.start()
        assert made == []


def test_a_busy_card_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(board_mic.time, "sleep", lambda s: None)
    mic, _ = _mic(tmp_path, busy=True)
    with pytest.raises(MicBusy, match="busy"):
        mic.start()
    assert mic.status()["recording"] is False and not mic.path.exists()


def test_discard_stops_and_deletes(tmp_path):
    mic, _ = _mic(tmp_path)
    mic.start()
    mic.discard()
    assert mic.status() ["recording"] is False and not mic.path.exists()


def test_the_watchdog_kills_a_recording_that_overruns(tmp_path):
    mic, made = _mic(tmp_path)
    mic.start()
    mic._kill()                                               # what the timer does at 62 s
    assert made[0].code == -9 and mic.status()["recording"] is False


def test_audio_kind_reads_the_bytes():
    assert audio_kind(WAV) == "wav" and audio_kind(b"OggS" + b"0" * 8) == "ogg"
    assert audio_kind(b"\x1a\x45\xdf\xa3" + b"0" * 8) == "webm"
    assert audio_kind(b"\x00\x00\x00\x18ftypM4A ") == "m4a"
    assert audio_kind(b"\x89PNG\r\n\x1a\n") is None


# --- the routes -------------------------------------------------------------------------------
class Central:
    def __init__(self):
        self.reports = []

    def post_feedback(self, payload):
        self.reports.append(payload)
        return {"ok": True, "id": 9, "audio": bool(payload.get("audio_b64"))}    # a central that keeps clips


@pytest.fixture
def board(tmp_path, monkeypatch):
    monkeypatch.setattr(board_mic.time, "sleep", lambda s: None)
    central = Central()
    sub = Submitter(central, Outbox(str(tmp_path)), auto_flush=False)
    c = TestClient(create_app(out_dir=str(tmp_path), stage_dir=str(tmp_path / "stage"), submitter=sub,
                              telemetry_start=False))
    return c, sub, central


def test_no_microphone_means_no_record_button(board, monkeypatch):
    c, _, _ = board
    monkeypatch.setattr(board_mic, "capture_devices", lambda: [])
    assert c.get("/feedback/mic").json()["available"] is False
    assert c.post("/feedback/mic/start", json={}).status_code == 409


def test_the_microphone_starts_only_from_a_json_post(board, monkeypatch):
    c, _, _ = board
    started = []
    monkeypatch.setattr(board_mic, "capture_devices", lambda: ["plughw:1,0"])
    monkeypatch.setattr(board_mic.shutil, "which", lambda n: "/usr/bin/arecord")
    monkeypatch.setattr(board_mic.subprocess, "Popen",
                        lambda argv, **kw: started.append(FakeArecord(argv)) or started[-1])
    for ctype, body in (("text/plain", "{}"), ("application/x-www-form-urlencoded", "a=1"),
                        ("multipart/form-data; boundary=x", "--x--")):
        assert c.post("/feedback/mic/start", content=body, headers={"Content-Type": ctype}).status_code == 415
    assert c.get("/feedback/mic").json()["recording"] is False and started == []
    started_clip = c.post("/feedback/mic/start", json={})
    assert started_clip.json()["recording"] is True
    assert c.post("/feedback/mic/stop", json={}).json()["clip"] is True
    assert c.get("/feedback/mic/clip.wav",
                 headers={"X-OCD-Mic": started_clip.json()["clip_token"]}).content == WAV


def test_a_report_takes_the_board_clip_once(board, monkeypatch):
    c, sub, central = board
    monkeypatch.setattr(board_mic, "capture_devices", lambda: ["plughw:1,0"])
    monkeypatch.setattr(board_mic.shutil, "which", lambda n: "/usr/bin/arecord")
    monkeypatch.setattr(board_mic.subprocess, "Popen", lambda argv, **kw: FakeArecord(argv))
    c.post("/feedback/mic/start", json={})
    c.post("/feedback/mic/stop", json={})
    r = c.post("/feedback", json={"text": "", "board_mic": True})
    assert r.status_code == 200
    sub.flush()
    assert base64.b64decode(central.reports[0]["audio_b64"]) == WAV
    assert c.get("/feedback/mic/clip.wav").status_code == 404, "the clip is sent once"
    assert c.get("/feedback/recent").json()["reports"][0]["has_audio"] is True
    assert c.post("/feedback", json={"text": "", "board_mic": True}).status_code == 409


def test_a_browser_recording_is_checked_before_it_is_queued(board):
    c, sub, central = board
    ogg = base64.b64encode(b"OggS" + b"\x00" * 100).decode()
    assert c.post("/feedback", json={"text": "", "audio_b64": ogg}).status_code == 200
    junk = base64.b64encode(b"<script>").decode()
    assert c.post("/feedback", json={"text": "x", "audio_b64": junk}).status_code == 415
    big = base64.b64encode(b"OggS" + b"\x00" * (2 * 1024 * 1024)).decode()
    assert c.post("/feedback", json={"text": "x", "audio_b64": big}).status_code == 413
    sub.flush()
    assert len(central.reports) == 1 and central.reports[0]["audio_b64"] == ogg


def test_the_voice_note_reaches_central_as_its_own_part(monkeypatch):
    from trainer.central_client import CentralClient
    sent = {}

    def fake_post(url, data=None, files=None, headers=None, timeout=None):
        sent.update(files=files)
        return type("R", (), {"raise_for_status": lambda self: None, "json": lambda self: {"id": 1}})()
    monkeypatch.setattr("httpx.post", fake_post)
    CentralClient("https://central.example", "tok").post_feedback(
        {"rig_id": "r", "text": "", "audio_b64": base64.b64encode(WAV).decode()})
    assert sent["files"]["audio"][1] == WAV


def test_subprocess_is_never_given_a_shell(tmp_path):
    calls = []

    def popen(argv, **kw):
        calls.append((argv, kw))
        return FakeArecord(argv)
    mic = BoardMic(tmp_path, devices=lambda: ["plughw:1,0"], which=lambda n: "/usr/bin/arecord", popen=popen)
    mic.start()
    argv, kw = calls[0]
    assert isinstance(argv, list) and not kw.get("shell") and kw["stdin"] is subprocess.DEVNULL
    mic.discard()
