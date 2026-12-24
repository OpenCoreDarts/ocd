"""The optional voice note on the feedback screen.

Never a dead button, never in the background: the Record button shows only when this screen or the
board can record, the microphone is asked for only when Record is pressed, and a recording shows a
red dot, the time and Stop."""
import base64

import pytest
from playwright.sync_api import expect

from trainer import board_mic
from trainer.central_client import Submitter
from trainer.outbox import Outbox
from trainer.server import create_app
from trainer.tests.conftest import StubMonitor, _blank_frames, _serve
from trainer.tests.test_board_mic import WAV, FakeArecord

NO_BROWSER_MIC = "delete Navigator.prototype.mediaDevices; delete window.MediaRecorder;"
# A stand-in microphone: an oscillator, and a count of every time the page asks for one.
FAKE_MIC = """
window.__gum = 0;
navigator.mediaDevices.getUserMedia = async () => {
  window.__gum += 1;
  const ac = new AudioContext(); const o = ac.createOscillator(); const d = ac.createMediaStreamDestination();
  o.connect(d); o.start(); return d.stream;
};
"""


class Central:
    def __init__(self):
        self.reports = []

    def post_feedback(self, payload):
        self.reports.append(payload)
        return {"ok": True, "id": 5, "audio": bool(payload.get("audio_b64"))}


@pytest.fixture
def board(tmp_path):
    central = Central()
    sub = Submitter(central, Outbox(str(tmp_path)), auto_flush=False)
    app = create_app(str(tmp_path), capture_fn=_blank_frames, ts_fn=lambda: "1", monitor=StubMonitor(),
                     batch_review=True, telemetry_start=False, submitter=sub)
    for url in _serve(app):
        yield url, sub, central


def _open_fb(page, url, init_script=""):
    if init_script:
        page.add_init_script(init_script)
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="visible", timeout=10_000)
    if page.locator("#user-pane").is_visible():
        page.click("#user-close")
    page.click("#show-lb")
    page.click("#lb-fb")
    expect(page.locator("#fb-pane")).to_be_visible()


def _no_board_mic(monkeypatch):
    monkeypatch.setattr(board_mic, "capture_devices", lambda: [])


def _board_mic(monkeypatch):
    monkeypatch.setattr(board_mic, "capture_devices", lambda: ["plughw:1,0"])
    monkeypatch.setattr(board_mic.shutil, "which", lambda n: "/usr/bin/arecord")
    monkeypatch.setattr(board_mic.subprocess, "Popen", lambda argv, **kw: FakeArecord(argv))
    monkeypatch.setattr(board_mic.time, "sleep", lambda s: None)


def test_no_microphone_anywhere_means_no_voice_button(board, page, monkeypatch):
    url, _, _ = board
    _no_board_mic(monkeypatch)
    _open_fb(page, url, NO_BROWSER_MIC)
    page.wait_for_timeout(300)                                  # the board's answer has arrived
    expect(page.locator("#fb-voice")).to_be_hidden()
    expect(page.locator("#fb-rec")).to_be_hidden()


def test_a_board_microphone_records_with_a_visible_timer_and_goes_with_the_report(board, page, monkeypatch):
    url, sub, central = board
    _board_mic(monkeypatch)
    _open_fb(page, url, NO_BROWSER_MIC)
    rec = page.locator("#fb-rec")
    expect(rec).to_have_text("🎙️ Record on the board’s mic")
    rec.click()
    expect(page.locator("#fb-rec-live")).to_be_visible()                 # the red dot, the time, Stop
    expect(page.locator("#fb-rec-live")).to_contain_text("Recording")
    expect(page.locator("#fb-rec-stop")).to_be_visible()
    expect(page.locator("#fb-rec-time")).to_have_text("0:01", timeout=3000)
    page.click("#fb-rec-stop")
    expect(page.locator("#fb-rec-done")).to_be_visible()
    expect(page.locator("#fb-rec-live")).to_be_hidden()
    page.click("#fb-quick")
    expect(page.locator("#fb-done")).to_be_visible()
    sub.flush()
    assert base64.b64decode(central.reports[0]["audio_b64"]) == WAV


def test_the_browser_asks_for_the_microphone_only_when_record_is_pressed(board, page, monkeypatch):
    url, sub, central = board
    _no_board_mic(monkeypatch)
    _open_fb(page, url, FAKE_MIC)
    rec = page.locator("#fb-rec")
    expect(rec).to_have_text("🎙️ Record a voice note")
    assert page.evaluate("window.__gum") == 0, "opening the screen must not touch the microphone"
    rec.click()
    expect(page.locator("#fb-rec-live")).to_be_visible()
    assert page.evaluate("window.__gum") == 1
    page.wait_for_timeout(600)
    page.click("#fb-rec-stop")
    expect(page.locator("#fb-rec-done")).to_be_visible()
    page.fill("#fb-text", "listen to this")
    page.click("#fb-send")
    expect(page.locator("#fb-pane")).to_be_hidden()
    sub.flush()
    clip = base64.b64decode(central.reports[0]["audio_b64"])
    assert clip[:4] in (b"\x1a\x45\xdf\xa3", b"OggS") or clip[4:8] == b"ftyp"


def test_cancel_throws_the_note_away(board, page, monkeypatch):
    url, _, central = board
    _board_mic(monkeypatch)
    _open_fb(page, url, NO_BROWSER_MIC)
    page.click("#fb-rec")
    expect(page.locator("#fb-rec-live")).to_be_visible()
    page.click("#fb-close")
    expect(page.locator("#fb-pane")).to_be_hidden()
    page.wait_for_timeout(300)
    assert page.request.get(url + "/feedback/mic").json()["recording"] is False
    assert page.request.get(url + "/feedback/mic/clip.wav").status == 404
    assert central.reports == []
