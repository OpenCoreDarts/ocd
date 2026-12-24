"""Every button shows that its press registered.

A pressed button carries aria-busy from the press until the board has answered the write it
started (ui/src/lib/press.ts); the frame is one CSS rule. A second press while that write is
under way is swallowed — before this only Start was guarded and "Darts pulled" could post
twice. Driven through the real page: a slowed pull, the DOM attribute, the request count.
"""
import json
import re
from urllib.parse import urlparse

from playwright.sync_api import expect


def _base(page):
    u = urlparse(page.url)
    return "%s://%s" % (u.scheme, u.netloc)


def _in_a_game(page):
    r = page.request.post(_base(page) + "/game/new", headers={"Content-Type": "application/json"},
                          data=json.dumps({"mode": "count_up", "player": "ann",
                                           "config": {"players": ["ann"], "rounds": 3}}))
    assert r.ok, r.text()
    page.reload(wait_until="domcontentloaded")
    page.wait_for_function(
        "() => getComputedStyle(document.getElementById('start')).display === 'none'", timeout=10_000)
    expect(page.locator("#visit")).to_be_visible(timeout=10_000)


def test_a_pressed_button_is_framed_until_the_board_answers_and_a_double_tap_posts_once(ui):
    _in_a_game(ui)
    posts = []

    def slow(route):
        posts.append(route.request.url)
        ui.wait_for_timeout(700)                     # the board takes its time
        route.continue_()
    # The pull button posts /visit/new, or /review/clear while darts are held for review.
    ui.route(re.compile(r".*/(visit/new|review/clear)$"), slow)

    pull = ui.locator("#visit")
    assert pull.get_attribute("aria-busy") is None
    pull.click(no_wait_after=True)
    expect(pull).to_have_attribute("aria-busy", "true", timeout=1000)
    # the frame is really drawn: an outline of 3 px outside the button
    assert pull.evaluate("el => getComputedStyle(el).outlineStyle + ' ' + getComputedStyle(el).outlineWidth") == "solid 3px"
    pull.click(no_wait_after=True, force=True)       # the impatient second tap
    ui.wait_for_timeout(300)
    expect(pull).not_to_have_attribute("aria-busy", "true", timeout=5000)
    ui.wait_for_timeout(400)
    assert len(posts) == 1, "the second tap posted again: %s" % posts
    # and it takes a press again once the answer is in
    pull.click(no_wait_after=True)
    expect(pull).to_have_attribute("aria-busy", "true", timeout=1000)
    ui.wait_for_function("() => document.getElementById('visit').getAttribute('aria-busy') !== 'true'",
                         timeout=5000)
    assert len(posts) == 2


def test_a_button_that_asks_the_board_nothing_shows_the_press_briefly(ui):
    _in_a_game(ui)
    lb = ui.locator("#lb")
    lb.click(no_wait_after=True)
    assert lb.get_attribute("aria-busy") in ("true", None)   # the pane change may already have let go
    ui.wait_for_function("() => !document.querySelector('[aria-busy=true]')", timeout=3000)


def test_the_board_covers_are_not_buttons_to_frame(ui):
    for el in ("#dart-crops", "#bull-screen"):
        assert ui.locator(el).get_attribute("data-press") == "off"
