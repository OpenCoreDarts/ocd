"""Feedback on a board that has no server. The form is not offered then (test_feedback_quick_snap.py),
but it opens when the board does not answer that question in time. Send then says it, keeps the
words, and names the public page that takes a report."""
import pytest
from playwright.sync_api import expect

from trainer.server import create_app
from trainer.tests.conftest import StubMonitor, _blank_frames, _serve


@pytest.fixture
def board(tmp_path):
    app = create_app(str(tmp_path), capture_fn=_blank_frames, ts_fn=lambda: "1", monitor=StubMonitor(),
                     batch_review=True, telemetry_start=False)
    yield from _serve(app)


def test_a_board_without_a_server_names_the_public_page_and_keeps_the_words(board, page):
    page.route("**/feedback/connected", lambda route: route.abort())
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(board, wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="visible", timeout=10_000)
    if page.locator("#user-pane").is_visible():
        page.click("#user-close")
    page.click("#show-lb")
    page.click("#lb-fb")
    page.fill("#fb-text", "the board reads one sector off")
    page.click("#fb-send")
    expect(page.locator("#fb-msg")).to_have_text(
        "This board is not connected to a server, so the report stays here. "
        "You can post it at github.com/opencoredarts/ocd/discussions.")
    expect(page.locator("#fb-msg a")).to_have_attribute(
        "href", "https://github.com/opencoredarts/ocd/discussions")
    expect(page.locator("#fb-pane")).to_be_visible()
    expect(page.locator("#fb-text")).to_have_value("the board reads one sector off")
