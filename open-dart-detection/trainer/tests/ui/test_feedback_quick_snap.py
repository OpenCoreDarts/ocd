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


@pytest.mark.parametrize("view", ["trainer", "play", "tournaments"])
def test_a_report_from_the_start_page_is_thanked_for_there(board, page, view):
    """The thanks used to go to the game screen's line only, which nobody sees from the start page."""
    url, sub, central = board
    _start(page, url)
    page.click("#view-" + view)
    page.click("#home-fb")
    expect(page.locator("#fb-pane")).to_be_visible()
    expect(page.locator("#fb-preview")).to_be_visible(timeout=10_000)
    page.fill("#fb-text", "Where do I start?")
    page.click("#fb-send")
    expect(page.locator("#fb-pane")).to_be_hidden()
    expect(page.locator("#home-bar #msg-start")).to_be_visible()
    expect(page.locator("#home-bar #msg-start")).to_contain_text("feedback sent (#")
    sub.flush()
    report = central.reports[0]
    assert report["text"] == "Where do I start?" and report["context"]["client"]["home"] == view


@pytest.fixture
def offline_board(tmp_path):
    app = create_app(str(tmp_path), capture_fn=_blank_frames, ts_fn=lambda: "1", monitor=StubMonitor(),
                     batch_review=True, telemetry_start=False)
    yield from _serve(app)


@pytest.mark.parametrize("size", [(390, 844), (1280, 800)], ids=["phone", "tablet"])
def test_an_offline_board_says_so_before_anybody_types(offline_board, page, size):
    """A fresh board is offline. It used to take the words first and refuse them at Send."""
    _start(page, offline_board)
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.click("#home-fb")
    expect(page.locator("#fb-offline")).to_be_visible()
    expect(page.locator("#fb-offline")).to_contain_text("not connected to ocdarts.com")
    for text, href in (("hello@ocdarts.com", "mailto:hello@ocdarts.com"),
                       ("github.com/opencoredarts/ocd/discussions", "https://github.com/opencoredarts/ocd/discussions")):
        link = page.locator("#fb-offline a", has_text=text)             # the address is readable, not only a link
        expect(link).to_have_attribute("href", href)
        box = link.bounding_box()
        assert box and box["x"] >= 0 and box["x"] + box["width"] <= size[0], (text, box)
    for gone in ("#fb-text", "#fb-shot", "#fb-voice", "#fb-quick", "#fb-send"):
        expect(page.locator(gone)).to_be_hidden()
    page.click("#fb-close")
    expect(page.locator("#fb-pane")).to_be_hidden()
    expect(page.locator("#start")).to_be_visible()


def test_the_form_is_back_once_the_board_is_connected(offline_board, page):
    _start(page, offline_board)
    page.click("#home-fb")
    expect(page.locator("#fb-offline")).to_be_visible()
    page.click("#fb-close")
    page.route("**/feedback/connected", lambda r: r.fulfill(json={"connected": True}))
    page.click("#home-fb")
    expect(page.locator("#fb-text")).to_be_visible()
    expect(page.locator("#fb-send")).to_be_visible()
    expect(page.locator("#fb-offline")).to_be_hidden()


@pytest.mark.parametrize("answer", ["404", "silence"])
def test_no_clear_answer_opens_the_form(board, page, answer):
    """Only a plain "no" takes the form away: a report is worth more than a wrong guess."""
    url, _, _ = board
    _start(page, url)
    page.route("**/feedback/connected", lambda r: r.fulfill(status=404, json={"detail": "Not Found"}) if answer == "404" else None)
    page.click("#home-fb")
    expect(page.locator("#fb-text")).to_be_visible(timeout=8_000)
    expect(page.locator("#fb-offline")).to_be_hidden()


def test_a_second_tap_while_it_opens_does_not_open_it_again(board, page):
    """It would clear the first words and photograph the feedback screen itself."""
    url, _, _ = board
    _start(page, url)
    asked: list = []
    page.route("**/feedback/connected", lambda r: asked.append(r))
    page.click("#home-fb")
    page.click("#home-fb")
    page.wait_for_timeout(200)
    asked[0].fulfill(json={"connected": True})
    expect(page.locator("#fb-preview")).to_be_visible(timeout=10_000)
    page.fill("#fb-text", "The first words")
    page.wait_for_timeout(2_000)                   # a second question would have given up by now
    expect(page.locator("#fb-text")).to_have_value("The first words")
    assert len(asked) == 1
    page.click("#fb-close")
    page.unroute("**/feedback/connected")
    page.click("#home-fb")
    expect(page.locator("#fb-text")).to_be_visible(timeout=8_000)


def test_a_report_from_a_screen_over_the_start_page_is_thanked_for_there(board, page):
    url, sub, central = board
    _start(page, url)
    page.click("#show-stats")
    page.click("#stats-fb")
    expect(page.locator("#fb-preview")).to_be_visible(timeout=10_000)
    page.fill("#fb-text", "What does this figure count?")
    page.click("#fb-send")
    expect(page.locator("#fb-pane")).to_be_hidden()
    expect(page.locator("#msg-start")).to_contain_text("feedback sent (#")


def test_a_report_from_a_game_is_still_thanked_for_in_the_game(board, page):
    url, sub, central = board
    page.request.post(url + "/game/new", data={"mode": "x01", "player": "Ann"})
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(url, wait_until="domcontentloaded")
    expect(page.locator("#fb")).to_be_visible(timeout=10_000)
    page.click("#fb")
    page.fill("#fb-text", "It scored my T20 as a 5")
    page.click("#fb-send")
    expect(page.locator("#msg")).to_contain_text("feedback sent (#")
    assert (page.locator("#msg-start").text_content() or "") == ""
    sub.flush()
    assert "home" not in central.reports[0]["context"]["client"]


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
