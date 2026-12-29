"""The Cameras pane on the calibration layout: Cameras follows the calibration layout, with no USB name.

Head (title, 💬, ✕) · ONE status cell that says the board's camera state once · the three feeds,
each named by where it sits and carrying only its own measurements · the action bar right under the
work, with one filled primary (Recalibrate) and the two tools as quiet keys in one style. Measured on
the board's tablet in portrait (800 × 1280) and landscape (1280 × 800).

Standing rule: HTTP, DOM ids, user-visible text only.
"""
import re
from typing import Any

import pytest
from playwright.sync_api import expect

from trainer.tests.ui.test_camera_moved_notice import _fit, _patch, _severe
from trainer.tests.ui.test_cameras_pane import _in_game, _stub_drift, _stub_saved_overlays, _stub_verify

PORTRAIT = {"width": 800, "height": 1280}
LANDSCAPE = {"width": 1280, "height": 800}
SIZES = [pytest.param(PORTRAIT, id="portrait"), pytest.param(LANDSCAPE, id="landscape")]


@pytest.fixture(autouse=True)
def _drop_routes(ui):
    yield
    try:
        ui.unroute_all(behavior="ignoreErrors")
    except Exception:
        pass


def _open(ui, size, fit=None, deep=None, stubs=None):
    ui.set_viewport_size(size)
    if fit is not None:
        _patch(ui, fit)
    _stub_saved_overlays(ui)
    if stubs:            # after the catch-all: the route registered last answers first
        stubs()
    _in_game(ui)
    if deep:
        note = ui.locator("#drift")
        expect(note).to_contain_text(deep, timeout=10_000)
        note.get_by_text(deep).click()
    else:
        ui.click("#calib")
    expect(ui.locator("#cameras-pane")).to_be_visible()
    expect(ui.locator("#cam-label-2")).not_to_be_empty(timeout=5_000)


def _pane_text(ui):
    return ui.locator("#cameras-pane").inner_text()


_LAYOUT = """() => {
  const pane = document.getElementById('cameras-pane')
  const seen = (e) => { const r = e.getBoundingClientRect()
    return r.width >= 2 && r.height >= 2 && e.checkVisibility({visibilityProperty: true, opacityProperty: true}) }
  const R = (e) => e.getBoundingClientRect()
  const sc = document.getElementById('cam-scroll')
  const statuses = [...pane.querySelectorAll('.cal-status, [id$="banner"], .cam-status-extra')].filter(seen)
  const feeds = [0, 1, 2].map(c => document.getElementById('cam-feed-' + c))
  const s = R(sc)
  return {
    statuses: statuses.map(e => e.id || e.className),
    statusTop: statuses.length ? R(statuses[0]).top : null,
    firstFeedTop: Math.min(...feeds.map(f => R(f).top)),
    feeds: feeds.map(f => ({top: R(f).top, bottom: R(f).bottom, left: R(f).left, right: R(f).right, w: R(f).width})),
    scroller: {top: s.top, bottom: s.bottom},
    scrolls: sc.scrollHeight > sc.clientHeight + 1,
  }
}"""


@pytest.mark.parametrize("size", SIZES)
def test_the_board_s_camera_state_is_said_once_in_one_status_cell_at_the_top(ui, size):
    """A moved camera: the status cell names it and says what to do; its feed carries the numbers.
    No second banner, no hint line, no line that repeats the state."""
    _open(ui, size, _fit())
    status = ui.locator("#cam-status")
    expect(status).to_contain_text("Camera 2 (lower left) has moved")
    expect(status).to_contain_text("Tap 🎯 Recalibrate")
    m = ui.evaluate(_LAYOUT)
    assert m["statuses"] == ["cam-status"], ("more than one status area", m["statuses"])
    assert m["statusTop"] < m["firstFeedTop"], ("the status cell is not above the feeds", m)
    text = _pane_text(ui)
    assert text.count("has moved") == 1, ("the moved state is said more than once", text)
    assert text.count("13 mm") == 1, ("the camera's numbers are said more than once", text)
    expect(ui.locator("#cam-fit-1")).to_contain_text("rings about 13 mm off")


@pytest.mark.parametrize("size", SIZES)
def test_the_severe_state_is_said_once_with_its_steps_at_the_top(ui, size):
    """The severe state is said once on this page: the status cell says since when the camera is unused and the steps to take, and the feed says how far off it is."""
    _open(ui, size, _severe(), deep="Camera 1 (top) is too far off")
    status = ui.locator("#cam-status")
    expect(status).to_contain_text("Camera 1 (top) is not used for scoring since")
    expect(status).to_contain_text("Check its mount")
    expect(status).to_contain_text("Tap 🎯 Recalibrate, then find the 20.")
    m = ui.evaluate(_LAYOUT)
    assert m["statuses"] == ["cam-status"], m["statuses"]
    assert m["statusTop"] < m["firstFeedTop"], m
    text = _pane_text(ui)
    for once in ("not used for scoring", "45 mm", "ring fit 6 %"):
        assert text.count(once) == 1, ("said more than once", once, text)


PHONE = {"width": 412, "height": 915}


def _in_view(m, c):
    f, s = m["feeds"][c], m["scroller"]
    return f["top"] >= s["top"] - 1 and f["bottom"] <= s["bottom"] + 1


def test_the_severe_link_opens_the_page_at_that_camera(ui):
    """The deep link scrolls to the camera it names. On a phone (the hosted page) the third camera
    starts below the fold: opened plainly it is out of view, opened from the notice it is in view."""
    _open(ui, PHONE, _severe(cams=(2,)))
    assert not _in_view(ui.evaluate(_LAYOUT), 2), "Camera 3 is in view without the link: proves nothing"
    ui.click("#cameras-close")
    note = ui.locator("#drift")
    expect(note).to_contain_text("Camera 3 (right) is too far off", timeout=10_000)
    note.get_by_text("Camera 3 (right) is too far off").click()
    expect(ui.locator("#cameras-pane")).to_be_visible()
    ui.wait_for_timeout(800)                                      # the smooth scroll settles
    m = ui.evaluate(_LAYOUT)
    assert _in_view(m, 2), ("Camera 3 is not in view", m)


def test_in_landscape_the_three_captions_stand_on_one_line(ui):
    """A long line under one camera must not shift its name or its key against the others."""
    _open(ui, LANDSCAPE, _severe())
    tops = ui.evaluate("""() => ['.cam-name', '.cam-raw'].map(sel =>
      [...document.querySelectorAll('#cam-feeds ' + sel)].map(e => Math.round(e.getBoundingClientRect().top)))""")
    for sel, t in zip(("name", "key"), tops):
        assert len(set(t)) == 1, ("the captions' %s do not line up" % sel, tops)


@pytest.mark.parametrize("size", SIZES)
def test_feeds_are_named_by_where_they_sit_and_no_usb_name_shows(ui, size):
    """No "cam0" anywhere on the page, the drift chips and the landmark card included."""
    def stubs():
        _stub_drift(ui, {"ok": True, "per_cam_deg": {"0": 0.21, "1": 1.22, "2": 0.05},
                         "max_deg": 1.22, "warn_deg": 2.5, "needs_recalibration": False})
        _stub_verify(ui, {"ok": True, "verdict": "ok",
                          "per_cam": {"0": {"verdict": "ok", "bull": {"err_mm": 1.9},
                                            "double": {"n_ok": 20, "n": 20, "median_abs_r_err_mm": 0.8}},
                                      "1": {"why": "board too dark"}},
                          "cross_cam": {"ok": True, "n_ok": 15, "n_landmarks": 21}})
    _open(ui, size, _fit(), stubs=stubs)
    for c, name in enumerate(("Camera 1 (top)", "Camera 2 (lower left)", "Camera 3 (right)")):
        expect(ui.locator("#cam-label-%d" % c)).to_have_text(name)
    ui.click("#cam-drift")
    expect(ui.locator("#cam-drift-out")).to_contain_text("1.22°")
    ui.click("#cam-verify")
    expect(ui.locator("#cam-verify-out")).to_contain_text("Landmarks")
    text = _pane_text(ui)
    assert not re.search(r"\bcam ?\d\b", text, re.I), ("a USB name on the page", text)
    expect(ui.locator("#cam-drift-out")).to_contain_text("Camera 2 (lower left)")
    expect(ui.locator("#cam-verify-out")).to_contain_text("Camera 1 (top)")


@pytest.mark.parametrize("size", SIZES)
def test_one_filled_primary_under_the_work_and_feedback_in_the_head(ui, size):
    _open(ui, size, _fit(moved=()))
    expect(ui.locator("#cam-drift")).to_be_visible(timeout=5_000)
    got = ui.evaluate("""() => {
      const seen = (e) => e.checkVisibility() && e.getBoundingClientRect().width > 2
      const bar = document.getElementById('cam-actions')
      const keys = [...bar.querySelectorAll('button')].filter(seen)
      const st = (e) => { const s = getComputedStyle(e); return [s.backgroundColor, s.borderColor, s.fontSize, s.fontWeight, s.height].join('|') }
      const filled = keys.filter(k => { const c = getComputedStyle(k).backgroundColor
        const bg = getComputedStyle(document.getElementById('cameras-pane')).backgroundColor
        const quiet = getComputedStyle(document.getElementById('cam-drift')).backgroundColor
        return c !== bg && c !== quiet && c !== 'rgba(0, 0, 0, 0)' })
      const fb = document.getElementById('cam-fb')
      const R = (e) => e.getBoundingClientRect()
      const work = document.getElementById('cam-feeds')
      return {
        keys: keys.map(k => k.id), filled: filled.map(k => k.id),
        toolStyles: [...new Set(['cam-drift', 'cam-verify'].map(i => st(document.getElementById(i))))],
        fbInHead: !!fb.closest('.su-head'), fbInBar: !!fb.closest('#cam-actions'),
        barBelowWork: R(bar).top >= R(work).bottom - 1,
        wrapped: keys.filter(k => k.scrollHeight > k.clientHeight + 2 || R(k).right > innerWidth).map(k => k.id),
      }
    }""")
    assert got["filled"] == ["cam-recal"], ("not exactly one filled primary", got)
    assert len(got["toolStyles"]) == 1, ("the two tools are not one quiet style", got)
    assert got["fbInHead"] and not got["fbInBar"], ("💬 belongs in the head", got)
    assert got["barBelowWork"], got
    assert not got["wrapped"], got


@pytest.mark.parametrize("size", SIZES)
def test_all_three_feeds_fit_on_the_tablet_without_scrolling(ui, size):
    """Landscape had one feed per screen (two scrolls for three cameras)."""
    _open(ui, size, _fit(moved=()))
    m = ui.evaluate(_LAYOUT)
    s = m["scroller"]
    for f in m["feeds"]:
        assert f["top"] >= s["top"] - 1 and f["bottom"] <= s["bottom"] + 1, ("a feed is off the screen", m)
    if size is LANDSCAPE:
        tops = {round(f["top"]) for f in m["feeds"]}
        assert len(tops) == 1, ("landscape puts the three feeds in one row", m)


def _fit_of(ids):
    """The board's check of these cameras: all of them fit."""
    row = next(iter(_fit()["cams"].values()))
    names = ("upper left", "upper right", "lower right", "lower left")
    return {**_fit(), "moved": [], "keeps_moving": [], "severe": [], "cams": {
        str(c): {**row, "label": "Camera %d (%s)" % (c + 1, names[c]), "position": names[c], "judged": True, "why": None,
                 "fail": False, "moved": False, "shift_mm": None, "keeps_moving": False, "score": 0.9} for c in ids}}


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("ids", [[0, 1], [0, 1, 3], [0, 1, 2, 3]], ids=["two", "ids-with-gaps", "four"])
def test_every_camera_of_the_board_has_its_feed_and_all_fit(ui, size, ids):
    """One feed for each camera the board names, asked under its own number, all on the screen at once."""
    ui.set_viewport_size(size)
    _patch(ui, _fit_of(ids), cams=ids)
    _stub_saved_overlays(ui)
    _in_game(ui)
    asked = []
    ui.on("request", lambda r: asked.append(r.url))
    ui.click("#calib")
    expect(ui.locator("#cam-feeds .cam-row")).to_have_count(len(ids))
    for c in ids:
        expect(ui.locator("#cam-label-%d" % c)).to_contain_text("Camera %d (" % (c + 1))
        expect(ui.locator("#cam-toggle-%d" % c)).to_be_visible(timeout=5_000)
    expect(ui.locator("#cam-status")).to_contain_text("Every camera fits the board")
    assert {int(m.group(1)) for u in asked if (m := re.search(r"/camera/(\d+)/overlay", u))} == set(ids)
    m = ui.evaluate("""() => { const R = e => e.getBoundingClientRect(), s = R(document.getElementById('cam-scroll'))
      return { top: s.top, bottom: s.bottom, width: innerWidth,
        rows: [...document.querySelectorAll('.cam-row')].map(e => ({top: R(e).top, bottom: R(e).bottom, right: R(e).right})),
        caps: ['.cam-cap', '.cam-raw', '.cam-state'].map(q => [...new Set([...document.querySelectorAll(q)].map(e => Math.round(R(e).top)))]),
        broken: [...document.querySelectorAll('.cam-name')].filter(e => { const r = document.createRange(), t = e.firstChild
          r.setStart(t, t.data.indexOf('(')); r.setEnd(t, t.data.length); return r.getClientRects().length > 1 }).length } }""")
    for r in m["rows"]:
        assert r["top"] >= m["top"] - 1 and r["bottom"] <= m["bottom"] + 1 and r["right"] <= m["width"], ("off the screen", m)
    assert not m["broken"], "a name breaks inside its position"
    if size is LANDSCAPE:
        assert [len(tops) for tops in m["caps"]] == [1, 1, 1], ("the captions do not line up", m)


def test_on_a_phone_the_bar_fits_and_no_key_wraps(ui):
    """The hosted page is on phones too."""
    _open(ui, {"width": 412, "height": 915}, _fit(moved=()))
    expect(ui.locator("#cam-drift")).to_be_visible(timeout=5_000)
    bad = ui.evaluate("""() => [...document.querySelectorAll('#cam-actions button, #cameras-pane .su-head button')]
      .filter(k => k.checkVisibility())
      .filter(k => { const r = k.getBoundingClientRect(); return r.right > innerWidth + 1 || r.left < -1
                     || k.scrollWidth > k.clientWidth + 2 || r.height < 44 })
      .map(k => k.id)""")
    assert not bad, bad


def test_without_a_calibration_the_page_says_so_once(ui):
    """The test board has no calibration: the status cell says it once, with the way to fix it; no
    feed repeats it, and nothing that needs a calibration is offered (the tools, Hide rings)."""
    ui.set_viewport_size(PORTRAIT)
    _in_game(ui)
    ui.click("#calib")
    status = ui.locator("#cam-status")
    expect(status).to_contain_text("This board is not calibrated yet", timeout=5_000)
    expect(status).to_contain_text("Tap 🎯 Recalibrate")
    assert _pane_text(ui).count("not calibrated") == 1, _pane_text(ui)
    for c in (0, 1, 2):
        expect(ui.locator("#cam-fit-%d" % c)).to_be_empty()
        expect(ui.locator("#cam-toggle-%d" % c)).to_be_hidden()
    expect(ui.locator("#cam-drift")).to_be_hidden()
    expect(ui.locator("#cam-verify")).to_be_hidden()
    expect(ui.locator("#cam-recal")).to_be_visible()


def test_opening_the_cameras_page_starts_sleeping_cameras(ui):
    """No button to look for: the page asks the board to start them, says so, and shows the pictures."""
    board: dict[str, Any] = {"state": "asleep", "wakes": 0}

    def picture(route):
        if board["state"] == "on":
            return route.fallback()
        route.fulfill(status=503, headers={"x-camera-state": board["state"]},
                      content_type="application/json", body='{"detail": "no frame yet"}')

    def wake(route):
        board["wakes"] += 1
        board["state"] = "waking"
        route.fulfill(status=200, content_type="application/json", body='{"camera_state": "waking"}')

    def stubs():
        ui.route("**/camera/**", picture)
        ui.route("**/cameras/wake", wake)
    _open(ui, LANDSCAPE, _fit(moved=()), stubs=stubs)
    expect(ui.locator("#cam-status")).to_contain_text("Cameras starting…")
    for c in (0, 1, 2):
        expect(ui.locator("#cam-fit-%d" % c)).to_have_text("starting…")
    assert "camera down" not in _pane_text(ui)
    assert board["wakes"] == 1
    board["state"] = "on"
    expect(ui.locator("#cam-status")).to_contain_text("Every camera fits the board", timeout=10_000)
    assert "starting" not in _pane_text(ui)
    assert board["wakes"] == 1


def test_a_camera_that_does_not_start_gets_one_new_try_and_is_named(ui):
    board: dict[str, Any] = {"state": "failed", "wakes": 0}

    def picture(route):
        if "/camera/1" not in route.request.url:
            return route.fallback()
        route.fulfill(status=503, headers={"x-camera-state": board["state"]},
                      content_type="application/json", body='{"detail": "no frame yet"}')

    def wake(route):
        board["wakes"] += 1
        route.fulfill(status=200, content_type="application/json", body='{"camera_state": "waking"}')

    def stubs():
        ui.route("**/camera/**", picture)
        ui.route("**/cameras/wake", wake)
    _open(ui, LANDSCAPE, _fit(moved=()), stubs=stubs)
    expect(ui.locator("#cam-status")).to_contain_text("Camera 2 (lower left) did not start", timeout=8_000)
    expect(ui.locator("#cam-status")).to_contain_text("Check its cable at both ends, then open this page again.")
    expect(ui.locator("#cam-fit-1")).to_have_text("did not start")
    assert board["wakes"] == 1
