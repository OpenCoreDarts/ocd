"""While the board's microphone is open, the board screen itself says Recording.

The line inside Feedback is not enough: every screen on this board shows it, including the
home screen, and it follows the board's own microphone rather than only this page's button.
"""
import json
import urllib.request

import pytest
from playwright.sync_api import expect

from trainer.server import create_app
from trainer.tests.conftest import StubMonitor, _blank_frames, _serve
from trainer.tests.ui.test_feedback_voice import _board_mic


@pytest.fixture
def board(tmp_path):
    app = create_app(str(tmp_path), capture_fn=_blank_frames, ts_fn=lambda: "1", monitor=StubMonitor(),
                     batch_review=True, telemetry_start=False)
    yield from _serve(app)


def test_the_board_screen_says_recording_while_its_microphone_is_open(board, page, monkeypatch):
    url = board
    _board_mic(monkeypatch)
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="visible", timeout=10_000)
    req = urllib.request.Request(
        url + "/feedback/mic/start", data=b"{}", method="POST",
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:
        assert r.status == 200 and json.loads(r.read())["recording"] is True
    banner = page.locator("#mic-recording")
    expect(banner).to_be_visible(timeout=5000)
    expect(banner).to_contain_text("Recording")
    expect(page.locator("#fb-pane")).to_be_hidden()
    expect(page.locator("#fb-rec-live")).to_be_hidden()
