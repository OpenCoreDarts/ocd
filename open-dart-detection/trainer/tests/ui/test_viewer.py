"""The board page as a viewer (`?viewer=1`): it follows the board, takes no input, only reads.

Every request the page makes is recorded, so "only reads" is checked on the wire.

Standing rule: HTTP, DOM ids and user-visible text only.
"""
import json
import time
from urllib.parse import urlparse

import pytest
from playwright.sync_api import expect

from trainer.tests.conftest import LIVE_APPS
from trainer.tests.ui.test_summary import _mm

READS = ("/status", "/board-geometry", "/plugins/ui", "/events")
STATS = ("/stats/run/", "/stats/diagnosis/")
# the page's own files
FILES = ("/assets/", "/static/", "/fonts/", "/favicon")


@pytest.fixture
def asked(page):
    """Every request of the page: (method, path)."""
    seen = []
    page.on("request", lambda r: seen.append((r.method, urlparse(r.url).path))
            if r.url.startswith("http") else None)
    return seen


def _open(page, base, query="?viewer=1"):
    page.set_viewport_size({"width": 1920, "height": 1080})
    page.goto(base + "/" + query, wait_until="domcontentloaded")


def _post(page, base, path, body=None):
    """The tablet's part: a call that is not the viewer page's own."""
    r = page.request.post(base + path, headers={"Content-Type": "application/json"},
                          data=json.dumps(body or {}))
    assert r.ok, "%s failed: %s %s" % (path, r.status, r.text())


def _start(page, base, players=("Ann",), start=170):
    _post(page, base, "/game/new", {"mode": "x01", "player": players[0],
                                    "config": {"players": list(players), "start": start, "double_out": False}})


def _visit(page, base, *scores):
    for s in scores:
        _post(page, base, "/review/add", {"contact_mm": _mm(s)})
    _post(page, base, "/visit/commit")


def _only_reads(asked):
    return [(m, p) for m, p in asked if m != "GET" or not (
        p == "/" or p in READS or p.startswith(STATS) or p.startswith(FILES)
        or p.endswith((".woff2", ".css", ".js", ".svg", ".png")))]


def test_it_follows_a_whole_evening_and_only_reads(live_server, page, asked):
    _open(page, live_server)
    wait = page.locator("#viewer-wait")
    expect(wait).to_be_visible(timeout=10_000)
    expect(wait).to_contain_text("Waiting for the next game")
    expect(page.locator("#start")).to_be_hidden()

    _start(page, live_server)                                  # on the tablet
    expect(wait).to_be_hidden(timeout=5_000)
    expect(page.locator("#board-svg")).to_be_visible()
    expect(page.locator("#controls")).to_contain_text("Ann")
    _visit(page, live_server, "T20", "T20", "BULL")            # 170, out
    summary = page.locator("#summary-pane")
    expect(page.locator("#results")).to_be_visible(timeout=5_000)
    expect(summary).to_be_hidden()                             # the winning dart first
    expect(summary).to_be_visible(timeout=8_000)
    expect(page.locator("#summary-recap")).to_be_visible(timeout=5_000)
    expect(page.locator("#summary-id-nudge")).to_be_hidden()
    expect(page.locator("#summary-play-nudge")).to_be_hidden()
    # a board with a server puts its players' open question here: not for a room or a stream
    page.evaluate("document.getElementById('summary-sharing').classList.remove('hidden')")
    expect(page.locator("#summary-sharing")).to_be_hidden()

    _post(page, live_server, "/game/abandon", {"reason": "post_game"})   # the tablet leaves the results
    page.wait_for_timeout(3_500)
    expect(summary).to_be_visible()

    _start(page, live_server, players=("Cat", "Max"), start=501)
    expect(summary).to_be_hidden(timeout=5_000)
    expect(page.locator("#controls")).to_contain_text("Cat")
    _post(page, live_server, "/game/abandon", {"reason": "new_game"})    # given up, no result
    expect(wait).to_be_visible(timeout=5_000)
    expect(wait).not_to_contain_text("Cat")

    assert _only_reads(asked) == []
    assert "/poll" not in [p for _m, p in asked]
    assert page.evaluate("() => Object.keys(localStorage).length + Object.keys(sessionStorage).length") == 0
    expect(page.locator("#offline-banner")).to_be_hidden()
    assert page.evaluate("() => document.getElementById('settings').style.color") == "", "the gear is red"


def test_a_corrected_game_over_closes_the_result_again(live_server, page):
    _open(page, live_server)
    _start(page, live_server)
    _visit(page, live_server, "T20", "T20", "BULL")
    summary = page.locator("#summary-pane")
    expect(summary).to_be_visible(timeout=12_000)
    _post(page, live_server, "/correct", {"contact_mm": _mm("S1")})      # the last dart was no bull
    expect(summary).to_be_hidden(timeout=5_000)
    expect(page.locator("#board-svg")).to_be_visible()


def test_a_new_game_shows_without_the_event_stream(live_server, page):
    page.route("**/events", lambda r: r.fulfill(status=503, content_type="application/json",
                                                body='{"detail": "subscriber cap reached"}'))
    _open(page, live_server)
    expect(page.locator("#viewer-wait")).to_be_visible(timeout=10_000)
    page.wait_for_timeout(500)
    _start(page, live_server)
    expect(page.locator("#viewer-wait")).to_be_hidden(timeout=3_800)


def test_taps_keys_and_scrolling_do_nothing(live_server, page, asked):
    _open(page, live_server)
    _start(page, live_server)
    expect(page.locator("#viewer-wait")).to_be_hidden(timeout=5_000)

    def poke(selector):
        box = page.locator(selector).bounding_box()
        page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)

    before = page.request.get(live_server + "/status").json()["rev"]
    for sel in ("#board-svg", "#settings", "#newgame"):
        poke(sel)
    for key in ("Escape", "Tab", "Enter", "Space"):
        page.keyboard.press(key)
    page.mouse.wheel(0, 600)
    page.wait_for_timeout(300)
    expect(page.locator("#settings-pane")).to_be_hidden()
    expect(page.locator("#abandon-pane")).to_be_hidden()
    assert page.request.get(live_server + "/status").json()["rev"] == before

    _visit(page, live_server, "T20", "T20", "BULL")
    expect(page.locator("#summary-pane")).to_be_visible(timeout=12_000)
    poke("#summary-close")
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    expect(page.locator("#summary-pane")).to_be_visible()
    assert _only_reads(asked) == []


def test_the_reports_link_opens_nothing_in_a_viewer(live_server, page, asked):
    _open(page, live_server, "?viewer=1#reports")
    expect(page.locator("#viewer-wait")).to_be_visible(timeout=10_000)
    page.evaluate("() => { location.hash = '#feedback' }")
    page.evaluate("() => { location.hash = '#reports' }")
    page.wait_for_timeout(500)
    expect(page.locator("#reports-pane")).to_be_hidden()
    assert _only_reads(asked) == []


def test_the_microphone_notice_never_shows(live_server, page):
    page.route("**/feedback/mic", lambda r: r.fulfill(status=200, content_type="application/json",
                                                      body='{"recording": true}'))
    _open(page, live_server)
    expect(page.locator("#viewer-wait")).to_be_visible(timeout=10_000)
    page.wait_for_timeout(2_500)
    expect(page.locator("#mic-recording")).to_be_hidden()


def test_only_an_add_on_named_in_the_link_loads(live_server, page, asked):
    exts = [{"id": i, "label": i, "script": "/plugins/%s/x.js" % i, "default_enabled": True} for i in ("one", "two")]
    page.route("**/plugins/ui", lambda r: r.fulfill(status=200, content_type="application/json",
                                                    body=json.dumps({"extensions": exts})))
    page.route("**/plugins/*/x.js", lambda r: r.fulfill(status=200, content_type="text/javascript", body=""))
    _open(page, live_server, "?viewer=1&ext=two=1")
    expect(page.locator("script[data-ocd-ext=two]")).to_have_count(1, timeout=10_000)
    page.wait_for_timeout(300)
    expect(page.locator("script[data-ocd-ext=one]")).to_have_count(0)


def test_a_new_board_version_reloads_a_viewer_once_no_game_is_on(live_server, page):
    version = {"v": "1.0.0"}

    def status(route):
        body = route.fetch().json()
        body["version"] = version["v"]
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
    page.route("**/status", status)
    _start(page, live_server)
    _open(page, live_server)
    expect(page.locator("#controls")).to_contain_text("Ann", timeout=10_000)
    page.evaluate("() => { window.__same = true }")
    version["v"] = "1.0.1"
    page.wait_for_timeout(3_500)
    assert page.evaluate("() => window.__same === true"), "never under a running game"
    expect(page.locator("#stale-tab-banner")).to_be_hidden()   # nobody can tap it here
    _post(page, live_server, "/game/abandon", {"reason": "new_game"})
    page.wait_for_function("() => window.__same === undefined", timeout=8_000)
    expect(page.locator("#viewer-wait")).to_be_visible(timeout=10_000)
    page.evaluate("() => { window.__same = true }")
    page.wait_for_timeout(3_500)
    assert page.evaluate("() => window.__same === true"), "one reload per version"


def test_an_open_correction_survives_a_viewer(live_server, page, context):
    """The tablet is moving a dart: the viewer must not end the hold that keeps the pull waiting."""
    _start(page, live_server)
    st = LIVE_APPS[live_server].state.ctx.st
    page.request.get(live_server + "/poll?dirty=1&page=tablet")
    _open(page, live_server)
    expect(page.locator("#controls")).to_contain_text("Ann", timeout=10_000)
    page.wait_for_timeout(3_500)
    assert st.crosshair_dirty_ts is not None and st.crosshair_dirty_by == "tablet"


def test_without_the_option_the_start_menu_is_there_and_the_page_polls(live_server, page, asked):
    _open(page, live_server, "")
    expect(page.locator("#start")).to_be_visible(timeout=10_000)
    expect(page.locator("#viewer-wait")).to_be_hidden()
    _start(page, live_server)
    page.reload(wait_until="domcontentloaded")
    end = time.time() + 8
    while "/poll" not in [p for _m, p in asked] and time.time() < end:
        page.wait_for_timeout(100)
    assert "/poll" in [p for _m, p in asked]
