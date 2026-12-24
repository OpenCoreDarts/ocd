"""Quick snap at the board, finished on a PC.

A tablet is a bad keyboard mid-match: the player sends the screen with no words, sees a short
reference and the link to this board's page, and later types the words on a PC at #feedback."""
import pytest
from playwright.sync_api import expect

from trainer.central_client import Submitter
from trainer.outbox import Outbox
from trainer.server import create_app
from trainer.tests.conftest import StubMonitor, _blank_frames, _serve


class Central:
    def __init__(self):
        self.reports, self.notes = [], []

    def post_feedback(self, payload):
        self.reports.append(payload)
        return {"ok": True, "id": 41}

    def post_feedback_note(self, central_id, note):
        self.notes.append((central_id, note))
        return {"ok": True, "id": central_id}


@pytest.fixture
def board(tmp_path):
    central = Central()
    sub = Submitter(central, Outbox(str(tmp_path)), auto_flush=False)
    app = create_app(str(tmp_path), capture_fn=_blank_frames, ts_fn=lambda: "1", monitor=StubMonitor(),
                     batch_review=True, telemetry_start=False, submitter=sub)
    for url in _serve(app):
        yield url, sub, central


def _start(page, url, path=""):
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(url + path, wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="visible", timeout=10_000)
    if page.locator("#user-pane").is_visible():
        page.click("#user-close")


def _open_fb(page):
    """Feedback from the leaderboards' 💬: the start screen reaches it in two taps."""
    if not page.locator("#lb-pane").is_visible():
        page.click("#show-lb")
    page.click("#lb-fb")
    expect(page.locator("#fb-pane")).to_be_visible()


def test_a_quick_snap_needs_no_words_and_shows_where_to_finish_it(board, page):
    url, sub, central = board
    _start(page, url)
    _open_fb(page)
    expect(page.locator("#fb-quick")).to_have_text("Quick snap")
    html = page.content()
    assert html.index('id="fb-close"') < html.index('id="fb-quick"') < html.index('id="fb-send"')
    page.click("#fb-quick")
    expect(page.locator("#fb-done")).to_be_visible()
    ref = page.locator("#fb-done-ref").inner_text()
    assert ref.startswith("#") and len(ref) == 7
    expect(page.locator("#fb-done-link")).to_have_text(url + "/#feedback")
    expect(page.locator("#fb-close")).to_have_text("Done")           #: the action is done
    expect(page.locator("#fb-send")).to_be_hidden()
    sub.flush()
    assert central.reports[0]["text"] == "" and central.reports[0]["ref"] == ref[1:]
    page.click("#fb-close")
    expect(page.locator("#fb-pane")).to_be_hidden()
    _open_fb(page)                                                     # the form is back next time
    expect(page.locator("#fb-done")).to_be_hidden()
    expect(page.locator("#fb-close")).to_have_text("Cancel")


def test_send_with_no_words_still_asks_for_one_line(board, page):
    url, _, central = board
    _start(page, url)
    _open_fb(page)
    page.click("#fb-send")
    expect(page.locator("#fb-msg")).to_contain_text("Quick snap")
    assert central.reports == []


def test_on_a_pc_the_words_are_added_to_the_report_at_feedback(board, page, browser):
    url, sub, central = board
    _start(page, url)
    _open_fb(page)
    page.click("#fb-quick")
    expect(page.locator("#fb-done")).to_be_visible()
    ref = page.locator("#fb-done-ref").inner_text()[1:]
    sub.flush()                                                        # delivered to the reports list

    pc = browser.new_page()
    pc.set_viewport_size({"width": 1366, "height": 800})
    pc.goto(url + "/#feedback", wait_until="domcontentloaded")
    expect(pc.locator("#reports-pane")).to_be_visible()
    card = pc.locator('.rep-card[data-ref="%s"]' % ref)
    expect(card).to_contain_text("Sent, no words yet.")
    card.locator("textarea").fill("It scored my T20 as a 5 in leg 2")
    card.get_by_role("button", name="Save").click()
    expect(card).to_contain_text("sending")
    sub.flush()
    assert central.notes == [(41, "It scored my T20 as a 5 in leg 2")]
    pc.reload(wait_until="domcontentloaded")
    expect(pc.locator('.rep-card[data-ref="%s"]' % ref)).to_contain_text("with your words")
    pc.keyboard.press("Escape")
    expect(pc.locator("#reports-pane")).to_be_hidden()
    pc.close()


def test_the_link_opens_the_reports_on_this_page_too(board, page):
    """The link changes only the hash of a page already open: it must still open Your reports."""
    url, _, _ = board
    _start(page, url)
    _open_fb(page)
    page.click("#fb-quick")
    expect(page.locator("#fb-done")).to_be_visible()
    ref = page.locator("#fb-done-ref").inner_text()[1:]
    page.click("#fb-done-link")
    expect(page.locator("#reports-pane")).to_be_visible()
    expect(page.locator('.rep-card[data-ref="%s"]' % ref)).to_be_visible()
    page.click("#reports-close")
    expect(page.locator("#reports-pane")).to_be_hidden()
    expect(page.locator("#fb-pane")).to_be_visible()                  #: back to where it opened
