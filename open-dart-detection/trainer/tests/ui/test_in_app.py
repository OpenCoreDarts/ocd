"""The OCD Board tablet app is fullscreen already: the page offers no Fullscreen button there.

The app says who it is with ` OCDBoard/<version>` at the end of its user agent (app >= 0.1.6).
Standing rule: HTTP, DOM ids, user-visible text only.
"""
from playwright.sync_api import expect

APP_UA = ("Mozilla/5.0 (Linux; Android 9; SM-T510) AppleWebKit/537.36 (KHTML, like Gecko) "
          "Version/4.0 Chrome/120.0.0.0 Safari/537.36 OCDBoard/0.1.6")


def _open(browser, live_server, **ctx):
    # A browser window is smaller than the screen it sits on (tabs, address bar, system bars).
    ctx.setdefault("screen", {"width": 1280, "height": 880})
    context = browser.new_context(viewport={"width": 1280, "height": 800}, **ctx)
    page = context.new_page()
    page.goto(live_server, wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="visible", timeout=10_000)
    return context, page


DART_ROOM_APP_UA = ("Mozilla/5.0 (Linux; Android 11; SM-T510 Build/RP1A.200720.012; wv) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Version/4.0 Chrome/157.0.8103.50 Safari/537.36 DartRoomApp/1.8.2")


def test_the_fullscreen_button_is_not_shown_inside_the_dart_room_app(browser, live_server):
    """in the dart-room app the page's fullscreen toggle goes; the app's own menu
    takes its place. The app says who it is with ` DartRoomApp/<version>` (1.8.2+)."""
    context, page = _open(browser, live_server, user_agent=DART_ROOM_APP_UA)
    try:
        expect(page.locator("#fs-toggle")).to_be_hidden()
        expect(page.get_by_text("Tap for fullscreen")).to_have_count(0)
    finally:
        context.close()


def test_the_fullscreen_button_is_not_shown_inside_the_app(browser, live_server):
    context, page = _open(browser, live_server, user_agent=APP_UA)
    try:
        expect(page.locator("#fs-toggle")).to_be_hidden()
        # Nor the one-time hint that points at it on a first visit.
        expect(page.get_by_text("Tap for fullscreen")).to_have_count(0)
    finally:
        context.close()


def test_a_browser_still_gets_the_fullscreen_button(browser, live_server):
    context, page = _open(browser, live_server)
    try:
        expect(page.locator("#fs-toggle")).to_be_visible()
        expect(page.get_by_text("Tap for fullscreen")).to_have_count(1)
    finally:
        context.close()


def test_a_user_agent_that_only_resembles_the_app_keeps_the_button(browser, live_server):
    context, page = _open(browser, live_server, user_agent=APP_UA.replace("OCDBoard/", "NotOCDBoard-"))
    try:
        expect(page.locator("#fs-toggle")).to_be_visible()
    finally:
        context.close()


def test_a_page_that_already_fills_the_screen_gets_no_button(browser, live_server):
    """Any shell that is fullscreen by itself (an app, a kiosk, F11) — measured, not announced:
    the page has the whole screen and never asked for it."""
    context, page = _open(browser, live_server, screen={"width": 1280, "height": 800})
    try:
        expect(page.locator("#fs-toggle")).to_be_hidden()
        expect(page.get_by_text("Tap for fullscreen")).to_have_count(0)
    finally:
        context.close()


def test_firefox_android_keeps_the_fullscreen_button_even_when_screen_matches_viewport(browser, live_server):
    """Field a in Firefox Android Custom Tabs / GeckoView, window.screen reports the
    content viewport (720x1024) while Firefox's toolbar and Android nav bar are still visible."""
    ff_android = ("Mozilla/5.0 (Android 14; Tablet; rv:133.0) Gecko/133.0 Firefox/133.0")
    context, page = _open(browser, live_server, user_agent=ff_android, screen={"width": 1280, "height": 800})
    try:
        expect(page.locator("#fs-toggle")).to_be_visible()
    finally:
        context.close()


def test_the_button_is_arrows_never_a_cross(browser, live_server):
    """a cross in the corner read as "close this pane". Leaving fullscreen is
    corners pointing in; the button says which way it goes."""
    context, page = _open(browser, live_server)
    try:
        btn = page.locator("#fs-toggle")
        expect(btn.locator("svg")).to_have_count(1)
        assert btn.get_attribute("data-fs") == "off" and btn.get_attribute("title") == "Fullscreen"
        out = btn.inner_html()
        btn.click()
        page.wait_for_function("document.getElementById('fs-toggle').dataset.fs === 'on'")
        expect(btn).to_be_visible()                      # our own fullscreen: the way back stays
        assert btn.get_attribute("title") == "Leave fullscreen"
        assert btn.inner_html() != out
        assert "✕" not in btn.inner_text() and "⛶" not in btn.inner_text()
    finally:
        context.close()
