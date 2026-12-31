"""Inside the tablet app, nothing of the page sits in the ☰ corner.

The OCD Board app (and the dart-room app) lay their ☰ over the page's top-left corner: 36 dp with an
8 dp margin. In a browser the page's own Fullscreen button sits there and every screen's title
starts beside it; in an app that button is hidden, and the Players title sat against the ☰.
the rule: nothing may be in that corner. Every full screen is opened here, in both
orientations of the board's tablet, and no text or control of it may touch the corner.

Standing rule: HTTP, DOM ids, user-visible text only. A screen is shown by its root's `hidden`
class, as app/panes.ts showScreen does; the list of roots is lib/screen.ts SCREENS plus the start
screen.
"""
import pytest
from playwright.sync_api import expect

OCD_BOARD_UA = ("Mozilla/5.0 (Linux; Android 11; SM-T510) AppleWebKit/537.36 (KHTML, like Gecko) "
                "Version/4.0 Chrome/120.0.0.0 Safari/537.36 OCDBoard/0.1.14")
DART_ROOM_UA = ("Mozilla/5.0 (Linux; Android 11; SM-T510 Build/RP1A.200720.012; wv) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Version/4.0 Chrome/157.0.8103.50 Safari/537.36 DartRoomApp/1.8.2")

# The ☰: 8 dp margin + 36 dp, so it covers up to 44 px; 4 px of air around it.
CORNER = 48

# lib/screen.ts SCREENS (pane, root gains flex)
SCREENS = [("lb-pane", False), ("help-pane", True), ("guide", False), ("settings-pane", True),
           ("setup-pane", True), ("stats-pane", True), ("calib-pane", True), ("cameras-pane", True),
           ("abandon-pane", True), ("follow-pane", False), ("join-pane", False), ("game-players-pane", False), ("sharing-pane", True), ("fb-pane", True), ("reports-pane", True), ("orient-pane", True),
           ("guest-pane", False), ("callouts-pane", False), ("claim-pane", False), ("user-pane", False), ("big-pane", False),
           ("summary-pane", False), ("play-opts-pane", False), ("pin-pane", True), ("howto-pane", False),
           ("play-root", True), ("tournaments-root", True)]          # the Play and Tournaments views

# Text and controls inside `root` whose box touches the corner; hidden ones do not count.
_IN_CORNER = """([id, corner]) => {
  const root = document.getElementById(id);
  const hit = (b) => b.width > 0 && b.height > 0 && b.left < corner && b.top < corner && b.right > 0 && b.bottom > 0;
  const out = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    if (!n.textContent.trim()) continue;
    const el = n.parentElement;
    if (!el || !el.checkVisibility || !el.checkVisibility({visibilityProperty: true, opacityProperty: true})) continue;
    const r = document.createRange(); r.selectNodeContents(n);
    for (const b of r.getClientRects()) if (hit(b)) { out.push(id + ': "' + n.textContent.trim().slice(0, 30) + '"'); break; }
  }
  for (const el of root.querySelectorAll('button,input,select,textarea,img,svg,canvas,video')) {
    if (!el.checkVisibility({visibilityProperty: true, opacityProperty: true})) continue;
    if (hit(el.getBoundingClientRect())) out.push(id + ': <' + el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + '>');
  }
  return out;
}"""


def _open(browser, live_server, ua, viewport):
    # a browser window is smaller than its screen (bars, tabs): the Fullscreen button then shows
    screen = {"width": viewport["width"], "height": viewport["height"] + 120}
    context = browser.new_context(viewport=viewport, user_agent=ua, screen=screen)
    page = context.new_page()
    page.goto(live_server, wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="visible", timeout=10_000)
    return context, page


@pytest.mark.parametrize("ua", [OCD_BOARD_UA, DART_ROOM_UA], ids=["ocd-board", "dart-room-app"])
@pytest.mark.parametrize("viewport", [{"width": 800, "height": 1280}, {"width": 1280, "height": 800}],
                         ids=["portrait", "landscape"])
def test_nothing_of_any_screen_sits_in_the_app_menus_corner(browser, live_server, ua, viewport):
    context, page = _open(browser, live_server, ua, viewport)
    try:
        bad = page.evaluate(_IN_CORNER, ["start", CORNER])
        for pane, flex in SCREENS:
            page.evaluate("([id, flex]) => { const r = document.getElementById(id); r.classList.remove('hidden');"
                          " if (flex) r.classList.add('flex'); }", [pane, flex])
            expect(page.locator("#" + pane)).to_be_visible()
            bad += page.evaluate(_IN_CORNER, [pane, CORNER])
            page.evaluate("([id]) => { const r = document.getElementById(id); r.classList.add('hidden');"
                          " r.classList.remove('flex'); }", [pane])
        assert not bad, "\n".join(bad)
    finally:
        context.close()


def test_a_browser_keeps_its_fullscreen_button_in_the_corner_and_the_titles_beside_it(browser, live_server):
    """Outside an app the corner is the page's own Fullscreen button; the Players title starts beside it."""
    context, page = _open(browser, live_server, None, {"width": 800, "height": 1280})
    try:
        page.click("#user-chip")
        expect(page.locator("#user-pane")).to_be_visible()
        expect(page.locator("#fs-toggle")).to_be_visible()
        title = page.locator("#user-pane .su-title").bounding_box()
        assert title and title["x"] >= CORNER, title
    finally:
        context.close()
