"""The floating bottom bar of the start screen ("Should the bottom
button line float in all three screens, Trainer, Play and Tournaments?" — yes).

- One bar, fixed at the foot of the screen, on Trainer, Play and Tournaments: the same six keys
  (Leaderboards · Stats · Calibrate · Settings · Feedback · What's new) in the same order at the same place on
  all three, on the shell's edges: the first key starts where "OCD …" starts, the last ends
  where the view switch ends. Every key is a thumb high (44 px); in landscape the bar is one flat row.
- It stays put while the view scrolls, and each view leaves room for it: at the end of the scroll the
  last thing of the view stands fully above the bar.
- The home's status line ("Checking the board — keep it clear…") lives in the bar.
- It belongs to the three home views only: never in a game, in setup, in a full-screen pane
  (Settings, the cameras), or in a tournament's own steps.

Measured on the board's tablet in portrait (800 × 1280) and landscape (1280 × 800).
Standing rule: HTTP, DOM ids, user-visible text only.
"""
import pytest
from playwright.sync_api import expect

PORTRAIT = {"width": 800, "height": 1280}
LANDSCAPE = {"width": 1280, "height": 800}
SIZES = [pytest.param(PORTRAIT, id="portrait"), pytest.param(LANDSCAPE, id="landscape")]
KEYS = ["Leaderboards", "Stats", "Calibrate", "Settings", "Feedback", "What's new"]
VIEWS = (("#view-trainer", "#start"), ("#view-play", "#play-root"), ("#view-tournaments", "#tournaments-root"))

_BOX = "(sel) => { const e = document.querySelector(sel); if (!e) return null; const r = e.getBoundingClientRect(); return {l: Math.round(r.left), r: Math.round(r.right), t: Math.round(r.top), b: Math.round(r.bottom), h: Math.round(r.height)} }"

# The bar as a player sees it: shown, and on top at its own centre (a pane laid over it hides it too).
_BAR = """() => {
  const bar = document.getElementById('home-bar')
  if (!bar || !bar.checkVisibility()) return null
  const R = (e) => { const r = e.getBoundingClientRect(); return {l: Math.round(r.left), r: Math.round(r.right), t: Math.round(r.top), b: Math.round(r.bottom), h: Math.round(r.height)} }
  const box = R(bar)
  const hit = document.elementFromPoint((box.l + box.r) / 2, box.b - 6)
  const keys = [...bar.querySelectorAll('.home-bkey')].filter(k => k.checkVisibility())
  return {box, onTop: !!hit && bar.contains(hit), vh: innerHeight,
          keys: keys.map(k => ({text: k.querySelector('span').textContent.trim(), sub: (k.querySelector('small') || {}).textContent || '', ...R(k)}))}
}"""

# The last visible thing of a view, after scrolling its scroller to the end.
_END = """(root) => {
  const r = document.querySelector(root)
  const scrollers = [r, ...r.querySelectorAll('*')].filter(e => e.scrollHeight > e.clientHeight + 1
      && ['auto', 'scroll'].includes(getComputedStyle(e).overflowY))
  for (const s of scrollers) s.scrollTop = s.scrollHeight
  const seen = (e) => { const b = e.getBoundingClientRect()
    return b.width >= 2 && b.height >= 2 && e.checkVisibility({visibilityProperty: true, opacityProperty: true}) }
  const leaves = [...r.querySelectorAll('button, a, input, h1, h2, h3, p, span, .home-tile, .play-tile, section > div')]
      .filter(seen).filter(e => !e.closest('#home-bar'))
  let last = null, bottom = -1
  for (const e of leaves) { const b = e.getBoundingClientRect().bottom; if (b > bottom) { bottom = b; last = e } }
  return {bottom: Math.round(bottom), what: last ? (last.id || last.className.toString().slice(0, 40) || last.tagName) : null}
}"""


def _start(ui, size):
    ui.set_viewport_size(size)
    if ui.locator("#user-pane").is_visible():
        ui.click("#user-close")


def _bar(ui):
    return ui.evaluate(_BAR)


def _shown(ui):
    b = _bar(ui)
    return bool(b and b["onTop"])


@pytest.mark.parametrize("size", SIZES)
def test_one_bar_with_the_same_six_keys_on_all_three_views(ui, size):
    _start(ui, size)
    seen = {}
    for view, root in VIEWS:
        ui.click(view)
        expect(ui.locator(root)).to_be_visible()
        bar = _bar(ui)
        assert bar and bar["onTop"], ("no bar at the foot of the view", view, bar)
        assert [k["text"] for k in bar["keys"]] == KEYS, (view, bar["keys"])
        assert abs(bar["box"]["b"] - bar["vh"]) <= 1, ("the bar is not at the foot of the screen", view, bar["box"])
        for k in bar["keys"]:
            assert k["h"] >= 44, ("a key is not a thumb high", view, k)
        cal = bar["keys"][2]
        assert "cameras first" in cal["sub"], ("Calibrate lost its 'cameras first' line", cal)
        h1 = ui.evaluate(_BOX, root + " h1")
        switch = ui.evaluate(_BOX, "#ocd-view-bar")
        assert bar["keys"][0]["l"] == h1["l"], ("the first key is not on the shell's edge", view, bar["keys"][0], h1)
        assert abs(bar["keys"][-1]["r"] - switch["r"]) <= 1, ("the last key does not end where the view switch ends", view, bar["keys"][-1], switch)
        seen[view] = [(k["l"], k["t"], k["r"], k["b"]) for k in bar["keys"]]
    assert len({tuple(v) for v in seen.values()}) == 1, ("the keys move between views", seen)
    if size == LANDSCAPE:
        keys = _bar(ui)["keys"]
        assert len({k["t"] for k in keys}) == 1, ("landscape: the keys are not one flat row", keys)
        assert _bar(ui)["box"]["h"] <= 96, ("landscape: the bar is not flat", _bar(ui)["box"])
    ui.click("#view-trainer")


@pytest.mark.parametrize("size", [(320, 640), (360, 740), (390, 844), (430, 932), (600, 960),
                                  (640, 360), (740, 360), (844, 390)], ids=lambda s: "%dx%d" % s)
def test_every_word_of_the_bar_fits_on_a_phone(ui, size):
    _start(ui, {"width": size[0], "height": size[1]})
    ui.click("#view-trainer")
    out = ui.evaluate("""() => { const keys = [...document.querySelectorAll('#home-bar .home-bkey')]
      const R = (e) => e.getBoundingClientRect()
      return {wide: document.documentElement.scrollWidth - innerWidth,
              keys: keys.map(k => ({name: k.innerText.trim(), l: R(k).left, r: R(k).right, t: R(k).top, h: R(k).height,
                out: [...k.children].filter(c => R(c).left < R(k).left - .5 || R(c).right > R(k).right + .5).length,
                lines: Math.round(R(k.querySelector('span')).height / parseFloat(getComputedStyle(k.querySelector('span')).lineHeight))}))} }""")
    assert out["wide"] <= 0, out
    assert len(out["keys"]) == len(KEYS)
    for k in out["keys"]:
        assert k["out"] == 0 and k["lines"] == 1, ("a word does not fit its key", k)
        assert k["l"] >= 0 and k["r"] <= size[0] and k["h"] >= 44, k
    for a, b in zip(out["keys"], out["keys"][1:]):
        assert b["t"] > a["t"] or b["l"] >= a["r"], ("two keys overlap", a, b)


# the tablet in portrait fits Trainer's home without scrolling, so portrait is read in a shorter window
@pytest.mark.parametrize("size", [pytest.param({"width": 800, "height": 1000}, id="portrait"),
                                  pytest.param(LANDSCAPE, id="landscape")])
def test_the_bar_stays_put_while_the_view_scrolls(ui, size):
    _start(ui, size)
    ui.click("#view-trainer")
    before = _bar(ui)
    assert before, "no bar on Trainer"
    ui.evaluate("() => document.getElementById('start').scrollTo(0, 1e6)")
    assert ui.evaluate("() => document.getElementById('start').scrollTop") > 0, "Trainer does not scroll at this size"
    after = _bar(ui)
    assert after and after["box"] == before["box"] and after["onTop"], (before, after)


@pytest.mark.parametrize("size", SIZES)
def test_the_last_thing_of_each_view_stands_above_the_bar(ui, size):
    _start(ui, size)
    for view, root in VIEWS:
        ui.click(view)
        expect(ui.locator(root)).to_be_visible()
        ui.wait_for_timeout(150)   # Play and Tournaments paint their lists on entry
        end = ui.evaluate(_END, root)
        bar = _bar(ui)
        assert bar, ("no bar", view)
        assert end["bottom"] <= bar["box"]["t"], ("the bar covers the end of the view", view, end, bar["box"])
    ui.click("#view-trainer")


def test_the_status_line_lives_in_the_bar_on_every_view(ui):
    _start(ui, PORTRAIT)
    assert ui.locator("#home-bar #msg-start").count() == 1, "the home's status line is not in the bar"
    # a long line (the board's own refusal) still leaves the end of every view above the bar
    ui.evaluate("() => { document.getElementById('msg-start').textContent ="
                " 'could not start: frame storage is probably full — free some space on the board and try again' }")
    for view, root in VIEWS:
        ui.click(view)
        expect(ui.locator("#msg-start")).to_be_visible()
        line = ui.evaluate(_BOX, "#msg-start")
        bar = _bar(ui)
        assert bar["box"]["t"] <= line["t"] and line["b"] <= bar["box"]["b"], (view, line, bar["box"])
        assert line["b"] <= min(k["t"] for k in bar["keys"]) or line["r"] <= min(k["l"] for k in bar["keys"]), \
            ("the status line runs into the keys", view, line, bar["keys"])
        end = ui.evaluate(_END, root)
        assert end["bottom"] <= _bar(ui)["box"]["t"], ("the longer bar covers the end of the view", view, end)
    ui.click("#view-trainer")


def test_the_bar_is_absent_in_panes_in_setup_in_a_tournaments_step_and_in_a_game(ui):
    _start(ui, PORTRAIT)
    ui.click("#view-trainer")
    assert _shown(ui), "no bar on Trainer"
    # Settings
    ui.click("#home-bar #start-settings")
    expect(ui.locator("#settings-pane")).to_be_visible()
    assert not _shown(ui), "the bar shows over Settings"
    ui.click("#settings-close")
    assert _shown(ui), "the bar did not come back after Settings"
    # Calibrate on a calibrated board: the cameras first (look-first, test_calibration)
    def _calibrated(route):
        route.fulfill(status=200, content_type="application/json",
                      body='{"state":{},"calibration":{"id":"test-cal-id","drift":null,'
                           '"orientation_confirmed":true,"orientation_unconfirmed_cams":[]}}')
    ui.route("**/status", _calibrated)
    ui.click("#home-bar #calib-start")
    expect(ui.locator("#cameras-pane")).to_be_visible(timeout=5_000)
    assert not _shown(ui), "the bar shows over the cameras"
    ui.click("#cameras-close")
    ui.unroute("**/status", _calibrated)
    assert _shown(ui), "the bar did not come back after the cameras"
    # a tournament's own step (New)
    ui.click("#view-tournaments")
    assert _shown(ui), "no bar on Tournaments"
    ui.click("#t-new-btn")
    expect(ui.locator("#t-screen-create")).to_be_visible()
    assert not _shown(ui), "the bar shows in a tournament's New step"
    ui.click("#view-trainer")
    # setup, then the game
    ui.locator("#modes button").filter(has_text="Count-Up").first.click()
    ui.wait_for_selector("#setup-pane", state="visible")
    assert not _shown(ui), "the bar shows in setup"
    slot0 = ui.locator("#slot-0")
    if not (slot0.input_value() or "").strip():
        slot0.fill("bartest")
    ui.click("#setup-start")
    ui.wait_for_selector("#board-svg", state="visible", timeout=10_000)
    ui.wait_for_function("() => getComputedStyle(document.getElementById('start')).display === 'none'", timeout=10_000)
    assert not _shown(ui), "the bar shows in a game"
    expect(ui.locator("#home-bar")).to_be_hidden()


def test_the_status_line_says_nothing_stale_after_a_game(ui):
    """"Checking the board — keep it clear…" belongs to the start; once the game has the board it
    must not wait in the bar for the next visit to the home."""
    _start(ui, PORTRAIT)
    ui.click("#view-trainer")
    ui.locator("#modes button").filter(has_text="Count-Up").first.click()
    ui.wait_for_selector("#setup-pane", state="visible")
    slot0 = ui.locator("#slot-0")
    if not (slot0.input_value() or "").strip():
        slot0.fill("bartest")
    ui.click("#setup-start")
    ui.wait_for_function("() => getComputedStyle(document.getElementById('start')).display === 'none'", timeout=10_000)
    ui.locator("#newgame").evaluate("el => el.click()")
    expect(ui.locator("#abandon-pane")).to_be_visible()
    ui.click("#abandon-yes")
    expect(ui.locator("#start")).to_be_visible(timeout=10_000)
    assert _shown(ui), "no bar back on the home after the game"
    assert "Checking the board" not in (ui.locator("#msg-start").text_content() or ""), \
        ui.locator("#msg-start").text_content()


@pytest.mark.parametrize("view,root", [pytest.param("#view-play", "#play-root", id="play"),
                                       pytest.param("#view-tournaments", "#tournaments-root", id="tournaments")])
def test_a_key_opened_from_play_or_tournaments_comes_back_to_that_view(ui, view, root):
    _start(ui, PORTRAIT)
    for key, pane, close in (("#show-lb", "#lb-pane", "#lb-close"), ("#show-stats", "#stats-pane", "#stats-close"),
                             ("#start-settings", "#settings-pane", "#settings-close"), ("#home-fb", "#fb-pane", "#fb-close")):
        ui.click(view)
        expect(ui.locator(root)).to_be_visible()
        ui.click("#home-bar " + key)
        expect(ui.locator(pane)).to_be_visible()
        assert not _shown(ui), ("the bar shows over", pane)
        ui.click(close)
        expect(ui.locator(pane)).to_be_hidden()
        expect(ui.locator(root)).to_be_visible()
        assert ui.evaluate("() => getComputedStyle(document.getElementById('start')).display") == "none", \
            ("closing it revealed Trainer's home", key)
        assert _shown(ui), ("the bar did not come back", key)
    ui.click("#view-trainer")
