"""Callouts: every player records their own sound on the tablet, and the caller plays it in party games.

The recorder window is a real https door of the board under test; the microphone is the browser's
own test device. Where a test is about the screen and not about the sound, the window is a stand-in
that hands over a finished recording or closes without one.

Standing rule: HTTP, DOM ids, user-visible text only.
"""
import base64
import io
import json
import math
import socket
import struct
import wave
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect

from trainer.tests.conftest import LIVE_APPS
from trainer.tests.ui.test_setup_roster import _ensure_plain_players

TABLET = {"width": 686, "height": 1097}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wav(seconds=1.0, level=8000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(b"".join(struct.pack("<h", int(level * math.sin(i / 17))) for i in range(int(24000 * seconds))))
    return out.getvalue()


@pytest.fixture
def door(live_server):
    """The board's recorder on a port of this test."""
    recorder = LIVE_APPS[live_server].state.ctx.recorder
    recorder.port, recorder.host = _free_port(), "127.0.0.1"
    yield recorder
    recorder.close()


def _to_play(page, live_server, *players, checked=()):
    _ensure_plain_players(page, list(players))
    page.evaluate("n => localStorage.setItem('dt_play_lineup', JSON.stringify(n))", list(checked))
    page.reload(wait_until="domcontentloaded")
    page.click("#view-play")
    expect(page.locator("#play-root")).to_be_visible()


@pytest.fixture
def board(live_server, door, context, page):
    page.set_viewport_size(TABLET)
    page.goto(live_server, wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="visible")
    return page


def _window(context, door, script):
    """Stand in for the recorder window: the same address, another page. What it sends reaches the board."""
    def answer(route):
        r = route.request
        if r.method == "POST":
            asked = parse_qs(urlsplit(r.url).query)
            route.fulfill(status=door.hand_in(asked["k"][0], asked["who"][0], r.post_data_buffer or b""))
        else:
            route.fulfill(content_type="text/html", body="<!doctype html><title>x</title><script>%s</script>" % script)
    context.route("https://127.0.0.1:%d/**" % door.port, answer)


def _hands_over(wav):
    return ("fetch('/' + location.search + '&who=' + location.hash.slice(1), {method: 'POST',"
            "body: Uint8Array.from(atob('%s'), c => c.charCodeAt(0))}).then(() => close())"
            % base64.b64encode(wav).decode())


def _row(page, name):
    return page.locator("#callouts-list li", has_text=name)


def _callouts(page, live_server):
    return page.request.get(live_server + "/caller/callouts").json()["callouts"]


def test_a_player_records_on_the_tablet_and_the_board_keeps_it(browser_type, live_server, door):
    """The whole way with a real window, a real certificate and the browser's test microphone."""
    browser = browser_type.launch(args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"])
    try:
        context = browser.new_context(ignore_https_errors=True, viewport=TABLET)
        page = context.new_page()
        page.goto(live_server, wait_until="domcontentloaded")
        _to_play(page, live_server, "Ann", "Bob", checked=["Bob"])
        page.click("#play-callouts")
        expect(page.locator("#callouts-list li")).to_have_count(2)
        expect(page.locator("#callouts-list li").first).to_contain_text("Bob")       # checked first
        expect(page.locator("#callouts-steps")).to_have_attribute("open", "")
        with context.expect_page() as opened:
            _row(page, "Ann").get_by_role("button", name="Record").click()
        window = opened.value
        expect(window.locator("#title")).to_have_text("Callout for Ann")
        expect(page.locator("#callouts-msg")).to_have_text("Saved for Ann.", timeout=15_000)
        expect(_row(page, "Ann").get_by_role("button", name="Listen")).to_be_visible()
        expect(page.locator("#callouts-steps")).not_to_have_attribute("open", "")
        [mine] = _callouts(page, live_server)
        assert mine["name"] == "Ann"
        clip = page.request.get(live_server + "/caller/callouts/" + mine["clip"])
        with wave.open(io.BytesIO(clip.body())) as w:
            assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, 24000)
            assert 0.15 < w.getnframes() / 24000 <= 3.05
        page.wait_for_timeout(600)
        assert window.is_closed()
    finally:
        browser.close()


def test_listen_record_again_and_delete(live_server, door, context, board):
    page = board
    _to_play(page, live_server, "Ann", "Bob")
    _window(context, door, _hands_over(_wav()))
    page.click("#play-callouts")
    _row(page, "Ann").get_by_role("button", name="Record").click()
    expect(page.locator("#callouts-msg")).to_have_text("Saved for Ann.")
    first = _callouts(page, live_server)[0]["clip"]
    with page.expect_response("**/caller/callouts/" + first):
        _row(page, "Ann").get_by_role("button", name="Listen").click()
    context.unroute_all()
    _window(context, door, _hands_over(_wav(0.5)))
    _row(page, "Ann").get_by_role("button", name="Record again").click()
    page.wait_for_function("f => fetch('/caller/callouts').then(r => r.json()).then(b => b.callouts[0].clip !== f)", arg=first)
    page.once("dialog", lambda d: d.accept())
    _row(page, "Ann").get_by_role("button", name="Delete").click()
    expect(_row(page, "Ann").get_by_role("button", name="Listen")).to_have_count(0)
    assert _callouts(page, live_server) == []


def test_a_window_that_closes_without_a_sound_shows_the_steps(live_server, door, context, board):
    page = board
    _to_play(page, live_server, "Ann")
    page.evaluate("localStorage.setItem('dt_callout_recorded', '1')")
    _window(context, door, "setTimeout(() => close(), 100)")
    page.click("#play-callouts")
    expect(page.locator("#callouts-steps")).not_to_have_attribute("open", "")
    _row(page, "Ann").get_by_role("button", name="Record").click()
    expect(page.locator("#callouts-msg")).to_contain_text("No recording came back.")
    expect(page.locator("#callouts-steps li:not(.hidden)").first).to_be_visible()
    assert _callouts(page, live_server) == []


def test_silence_is_not_kept(live_server, door, context, board):
    page = board
    _to_play(page, live_server, "Ann")
    _window(context, door, _hands_over(_wav(level=0)))
    page.click("#play-callouts")
    _row(page, "Ann").get_by_role("button", name="Record").click()
    expect(page.locator("#callouts-msg")).to_contain_text("That was silent.")
    assert _callouts(page, live_server) == []


def test_a_caller_that_is_off_is_said_and_can_be_turned_on_there(live_server, door, board):
    page = board
    _to_play(page, live_server, "Ann")
    page.route("**/caller/settings", _voice_installed)
    page.click("#play-callouts")
    expect(page.locator("#callouts-caller-why")).to_have_text("The caller is off, so nobody would hear these.")
    page.click("#callouts-caller-on")
    expect(page.locator("#callouts-caller")).to_be_hidden()
    assert page.request.get(live_server + "/caller/settings").json()["mode"] == "tablet"


def _voice_installed(route):
    r = route.fetch()
    route.fulfill(response=r, body=json.dumps({**r.json(), "voice_installed": True}))


def test_a_board_that_cannot_open_the_window_says_so(live_server, door, board):
    page = board
    _to_play(page, live_server, "Ann")
    door.port = 0
    page.click("#play-callouts")
    expect(page.locator("#callouts-msg")).to_have_text("The recorder window cannot be opened on this board.")
    expect(_row(page, "Ann").get_by_role("button", name="Record")).to_be_disabled()


IN_REACH = """id => { const e = document.getElementById(id), r = e.getBoundingClientRect();
  const top = r.width && document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
  return !!top && e.contains(top) }"""


@pytest.mark.parametrize("size", [(360, 740), (412, 870), (686, 1097), (800, 1280), (1280, 800)])
def test_the_key_is_in_reach_the_moment_play_opens(live_server, door, board, size):
    page = board
    page.set_viewport_size({"width": size[0], "height": size[1]})
    _to_play(page, live_server, "Ann", "Bob", checked=["Ann", "Bob"])
    expect(page.locator("#play-order-btns")).to_be_visible()
    assert page.evaluate(IN_REACH, "play-callouts"), "the key needs scrolling or lies under the bottom bar"
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def _options(page, mode):
    page.locator("button.play-shelf-tile[data-mode='%s']" % mode).click()
    expect(page.locator("#play-opts-pane")).to_be_visible()


def test_a_party_games_options_open_it_and_keep_what_was_chosen(live_server, door, board):
    page = board
    _to_play(page, live_server, "Ann", "Bob", checked=["Bob", "Ann"])
    _options(page, "party501")
    ann = page.get_by_role("button", name="Ann double in")
    ann.click()
    page.click("#play-opts-callouts")
    expect(page.locator("#callouts-list li").first).to_contain_text("Bob")
    page.keyboard.press("Escape")                   # the screen on top, not the options under it
    expect(page.locator("#callouts-pane")).to_be_hidden()
    expect(page.locator("#play-opts-pane")).to_be_visible()
    expect(ann).to_have_attribute("aria-pressed", "true")
    page.click("#play-opts-cancel")
    _options(page, "cricket")                       # plays none, so it offers none
    expect(page.locator("#play-opts-callouts")).to_have_count(0)


def test_settings_has_it_under_caller_and_shows_a_caller_turned_on_there(live_server, door, board):
    page = board
    _to_play(page, live_server, "Ann", "Bob", checked=["Bob"])
    page.route("**/caller/settings", _voice_installed)
    page.click("#start-settings")
    expect(page.locator("#caller-mode")).to_have_value("off")
    page.locator("#caller-section").get_by_role("button", name="Record callouts").click()
    expect(page.locator("#callouts-list li").first).to_contain_text("Bob")
    page.click("#callouts-caller-on")
    expect(page.locator("#callouts-caller")).to_be_hidden()
    page.click("#callouts-close")
    expect(page.locator("#settings-pane")).to_be_visible()
    expect(page.locator("#caller-mode")).to_have_value("tablet")


def test_a_sound_that_was_waiting_is_saved_when_the_screen_opens(live_server, door, board):
    """The page was loaded anew while the player was recording."""
    page = board
    _to_play(page, live_server, "Ann")
    page.request.post(live_server + "/caller/callouts/recorder", data={})
    assert door.hand_in(door.key, "Ann", _wav()) == 204
    page.click("#play-callouts")
    expect(page.locator("#callouts-msg")).to_have_text("Saved for Ann.")
    assert door.waiting() == [] and _callouts(page, live_server)[0]["name"] == "Ann"


@pytest.fixture
def in_app(browser, live_server, door):
    """The board's page inside its app: an https address opens over it or in a browser, the page stays."""
    contexts = []

    def open_page(version):
        context = browser.new_context(viewport=TABLET, user_agent=(
            "Mozilla/5.0 (Linux; Android 14) Chrome/149.0.0.0 Safari/537.36 OCDBoard/" + version))
        contexts.append(context)
        page = context.new_page()
        page.sent = []
        context.route("https://127.0.0.1:%d/**" % door.port,
                      lambda r: (page.sent.append(r.request.url), r.fulfill(status=204)))
        page.goto(live_server, wait_until="domcontentloaded")
        _to_play(page, live_server, "Ann", "Bob", checked=["Ann"])
        page.click("#play-callouts")
        return page
    yield open_page
    for context in contexts:
        context.close()


def _steps(page):
    return " ".join(page.locator("#callouts-steps li:not(.hidden)").all_inner_texts())


@pytest.mark.parametrize("version", ["0.1.25", "0.1.26"])
def test_inside_the_app_the_page_saves_what_was_recorded(live_server, door, in_app, version):
    page = in_app(version)
    _row(page, "Ann").get_by_role("button", name="Record").click()
    page.wait_for_timeout(300)
    [url] = page.sent
    assert parse_qs(urlsplit(url).query)["k"] == [door.key]
    expect(page.locator("#callouts-pane")).to_be_visible()
    assert door.hand_in(door.key, "Ann", _wav()) == 204
    expect(page.locator("#callouts-msg")).to_have_text("Saved for Ann.")
    assert _callouts(page, live_server)[0]["name"] == "Ann"


HEARD = """window.heard = []
const play = HTMLMediaElement.prototype.play
HTMLMediaElement.prototype.play = function () {
  return play.call(this).then(() => { window.heard.push(this.src) })
}"""


def test_a_new_recording_is_heard_where_only_a_tap_may_start_a_sound(browser_type, live_server, door):
    """The board's app holds a page to that; the tap on Record is long over when the sound is saved."""
    browser = browser_type.launch(args=["--autoplay-policy=user-gesture-required"])
    try:
        context = browser.new_context(viewport=TABLET, user_agent="Chrome/149.0.0.0 OCDBoard/0.1.26")
        context.route("https://127.0.0.1:%d/**" % door.port, lambda r: r.fulfill(status=204))
        context.add_init_script(HEARD)
        page = context.new_page()
        page.goto(live_server, wait_until="domcontentloaded")
        _to_play(page, live_server, "Ann", checked=["Ann"])
        page.click("#play-callouts")
        for take in ("Record", "Record again"):
            _row(page, "Ann").get_by_role("button", name=take).click()
            page.wait_for_timeout(5500)                     # a tap counts for five seconds
            assert door.hand_in(door.key, "Ann", _wav(0.5 if take == "Record" else 0.8)) == 204
            page.wait_for_timeout(2500)                     # no look at the page here: that counts as a tap
            clip = _callouts(page, live_server)[0]["clip"]
            assert page.evaluate("window.heard.splice(0)") == [live_server + "/caller/callouts/" + clip]
            expect(page.locator("#callouts-msg")).to_have_text("Saved for Ann.")
    finally:
        browser.close()


def test_only_a_tap_on_listen_says_that_nothing_was_played(live_server, door, board):
    page = board
    page.add_init_script("HTMLMediaElement.prototype.play = () => Promise.reject(new DOMException('', 'NotAllowedError'))")
    _to_play(page, live_server, "Ann")
    page.request.post(live_server + "/caller/callouts/recorder", data={})
    assert door.hand_in(door.key, "Ann", _wav()) == 204
    page.click("#play-callouts")
    listen = _row(page, "Ann").get_by_role("button", name="Listen")
    expect(listen).to_be_visible()
    page.wait_for_timeout(300)
    expect(page.locator("#callouts-msg")).to_have_text("Saved for Ann.")
    listen.click()
    expect(page.locator("#callouts-msg")).to_contain_text("did not play it")


def test_folded_steps_show_that_they_open(live_server, door, board):
    page = board
    _to_play(page, live_server, "Ann")
    page.evaluate("localStorage.setItem('dt_callout_recorded', '1')")
    page.click("#play-callouts")
    heading = page.locator("#callouts-steps summary")
    assert heading.evaluate("e => getComputedStyle(e).display") == "list-item"      # the browser's own triangle
    assert heading.bounding_box()["height"] >= 44
    heading.click()
    expect(page.locator("#callouts-steps li:not(.hidden)").first).to_be_visible()


def test_an_older_app_says_that_a_browser_opens_and_how_to_come_back(in_app):
    steps = _steps(in_app("0.1.25"))
    assert "This tablet's browser opens" in steps and "Advanced" in steps and "press Back" in steps


def test_an_app_that_records_itself_speaks_of_no_browser(in_app):
    steps = _steps(in_app("0.1.26"))
    assert "Allow the microphone" in steps and "3 seconds" in steps
    assert "browser" not in steps and "Back" not in steps and "opens" not in steps


def test_inside_the_app_coming_back_without_a_sound_is_said(in_app):
    page = in_app("0.1.26")
    _row(page, "Ann").get_by_role("button", name="Record").click()
    for hidden in ("true", "false"):
        page.evaluate("""() => { Object.defineProperty(document, 'hidden', {configurable: true, get: () => %s})
                                 document.dispatchEvent(new Event('visibilitychange')) }""" % hidden)
    expect(page.locator("#callouts-msg")).to_contain_text("No recording came back.")


def test_the_rows_fit_a_phone_with_a_long_name(live_server, door, board):
    page = board
    _to_play(page, live_server, "Annika-Roberta Frieda", "Bob")
    page.request.post(live_server + "/caller/callouts", data={
        "player": "Annika-Roberta Frieda", "wav": base64.b64encode(_wav()).decode()})
    page.click("#play-callouts")
    for size in ({"width": 412, "height": 915}, {"width": 360, "height": 740}, TABLET, {"width": 1280, "height": 800}):
        page.set_viewport_size(size)
        out = page.evaluate("""() => [...document.querySelectorAll('#callouts-pane .pg-body, #callouts-pane .pg-body *')]
            .filter(e => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).display !== 'inline').map(e => e.className)""")
        assert out == [], (size, out)
        heights = page.locator("#callouts-list button").evaluate_all("b => b.map(e => e.getBoundingClientRect().height)")
        assert min(heights) >= 44
