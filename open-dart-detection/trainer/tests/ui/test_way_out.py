"""The way out of a screen. Reads the built page and drives it."""
import re

from playwright.sync_api import expect

# a screen you only look at: [opener on the start screen, the screen, its ✕]
LOOK = [("#show-lb", "#lb-pane", "#lb-close"), ("#show-stats", "#stats-pane", "#stats-close"),
        ("#start-settings", "#settings-pane", "#settings-close"), ("#show-guide", "#guide", "#guide-x"),
        ("#user-chip", "#user-pane", "#user-close")]
CLOSE_IDS = ["lb-close", "stats-close", "settings-close", "guide-x", "user-close", "help-close",
             "calib-close", "cameras-close", "summary-close", "big-close", "claim-close"]
# the Player ID screen's way out is ✕, no longer Cancel / Done
CANCEL_IDS = ["setup-cancel", "fb-close", "orient-close", "abandon-no", "guest-close", "sharing-cancel"]


def _start(ui):
    """The first visit opens the players list by itself; these tests start from the bare start screen."""
    if ui.locator("#user-pane").is_visible():
        ui.click("#user-close")
    return ui


def test_close_is_a_cross_top_right_and_never_scrolls_away(ui):
    """Every look-at screen has its ✕ in the head row, top right, 46 px or more, and
    outside the part that scrolls."""
    _start(ui)
    for opener, pane, x in LOOK:
        ui.click(opener)
        expect(ui.locator(pane)).to_be_visible()
        box = ui.locator(x).bounding_box()
        assert box and box["width"] >= 46 and box["height"] >= 46, (x, box)
        assert box["x"] + box["width"] > 1280 - 120 and box["y"] < 90, (x, box)
        assert ui.locator(x).inner_text().strip() == "✕"
        scrolls_with_page = ui.evaluate(
            """x => { let e = document.getElementById(x.slice(1)).parentElement
                 for (; e && e !== document.body; e = e.parentElement) {
                   const o = getComputedStyle(e).overflowY
                   if ((o === 'auto' || o === 'scroll') && e.scrollHeight > e.clientHeight) return true
                 } return false }""", x)
        assert not scrolls_with_page, x + " sits inside a scroller"
        ui.click(x)
        expect(ui.locator(pane)).to_be_hidden()


def test_a_screen_with_an_action_says_cancel_left_of_it(ui):
    """Cancel, in that spelling, and before the action in the row."""
    html = ui.content()
    for i in CANCEL_IDS:
        m = re.search(r'<button[^>]*id="%s"[^>]*>([^<]*)<' % i, html)
        assert m and m.group(1).strip() == "Cancel", (i, m and m.group(1))
    for cancel, action in (("setup-cancel", "setup-start"), ("fb-close", "fb-send"),
                           ("orient-close", "orient-confirm"), ("abandon-no", "abandon-yes")):
        assert html.index('id="%s"' % cancel) < html.index('id="%s"' % action), cancel


def test_orientation_reads_done_once_saved_and_cancel_at_the_next_open(ui):
    """Once the orientation
    is saved the screen stays, and its way out reads Done; the next open starts at Cancel."""
    import json as _json
    _start(ui)
    one = {"cams": {"0": {"k": 3, "jpeg_b64": ""}}}
    ui.route("**/calibrate/orientation/autodetect", lambda r: r.fulfill(
        status=200, content_type="application/json", body=_json.dumps({"proposed": {}})))
    ui.route("**/calibrate/orientation/preview*", lambda r: r.fulfill(
        status=200, content_type="application/json", body=_json.dumps(one)))
    ui.route("**/calibrate/orientation", lambda r: r.fulfill(
        status=200, content_type="application/json", body=_json.dumps({"ok": True})))
    ui.evaluate("window.openOrient()")
    expect(ui.locator("#orient-pane")).to_be_visible()
    expect(ui.locator("#orient-confirm")).to_be_visible()
    expect(ui.locator("#orient-close")).to_have_text("Cancel")
    ui.click("#orient-confirm")
    expect(ui.locator("#orient-msg")).to_contain_text("orientation saved")
    expect(ui.locator("#orient-msg")).to_contain_text("press Done")
    expect(ui.locator("#orient-close")).to_have_text("Done")
    ui.click("#orient-close")
    expect(ui.locator("#orient-pane")).to_be_hidden()
    ui.evaluate("window.openOrient()")
    expect(ui.locator("#orient-close")).to_have_text("Cancel")


def test_only_three_words_leave_a_screen(ui):
    """← Back for a step inside a screen; no "got it", "close", "done" or
    lower-case "cancel" / "back" on any button."""
    labels = ui.evaluate("[...document.querySelectorAll('button')].map(b => b.textContent.trim())")
    bad = [t for t in labels if t in ("got it", "close", "done", "cancel", "back", "← back", "Done", "Got it")]
    assert not bad, bad
    html = ui.content()
    for i in ("claim-import-back", "orient-back"):
        assert re.search(r'id="%s"[^>]*>← Back<' % i, html), i
    for i in CLOSE_IDS:
        assert re.search(r'id="%s"[^>]*aria-label="Close"' % i, html), i


def test_escape_and_the_back_key_close_the_top_screen(ui):
    """Escape presses the top screen's way out; so does the browser's / Android's back,
    which then never leaves the page while a screen is open."""
    _start(ui)
    url = ui.url
    ui.click("#show-lb")
    expect(ui.locator("#lb-pane")).to_be_visible()
    ui.keyboard.press("Escape")
    expect(ui.locator("#lb-pane")).to_be_hidden()
    ui.click("#start-settings")
    expect(ui.locator("#settings-pane")).to_be_visible()
    ui.go_back()
    expect(ui.locator("#settings-pane")).to_be_hidden()
    assert ui.url == url
    expect(ui.locator("#start")).to_be_visible()
    # closing by the button gives the history entry back: nothing is left to "go back" into
    ui.click("#show-stats")
    ui.click("#stats-close")
    ui.click("#show-stats")
    expect(ui.locator("#stats-pane")).to_be_visible()
    ui.go_back()
    expect(ui.locator("#stats-pane")).to_be_hidden()
    assert ui.url == url


def test_a_screen_opened_from_a_screen_closes_back_to_it(ui):
    """Leaderboards → ⚙ on the Group tab → the selected player's Player ID screen.
    ✕ there returns to the leaderboards, and their ✕ to the start screen."""
    _start(ui)
    from trainer.tests.ui.test_setup_roster import _ensure_players
    _ensure_players(ui, ["nvsix"])
    ui.click("#show-lb")
    ui.click("#lb-scope .lb-gear")
    expect(ui.locator("#claim-pane")).to_be_visible()
    ui.click("#claim-close")
    expect(ui.locator("#claim-pane")).to_be_hidden()
    expect(ui.locator("#lb-pane")).to_be_visible()
    ui.click("#lb-close")
    expect(ui.locator("#lb-pane")).to_be_hidden()
    # opened from the start screen, Settings closes to the start screen
    ui.click("#start-settings")
    ui.click("#settings-close")
    expect(ui.locator("#lb-pane")).to_be_hidden()


def test_leaderboards_use_the_page_shell(ui):
    """The title and the way out in the head row, the filters as segmented controls, the
    games and the board as two cards — and nothing leaves the screen on a phone."""
    _start(ui)
    ui.click("#show-lb")
    assert ui.locator("#lb-pane .su-head .su-title").inner_text() == "Leaderboards"
    assert ui.locator("#lb-scope.su-seg > button").count() == 3
    assert ui.locator("#lb-time.su-seg > button").count() == 4
    assert ui.locator("#lb-pane .su-card").count() == 2
    ui.set_viewport_size({"width": 412, "height": 880})
    out = ui.evaluate("""() => [...document.querySelectorAll('#lb-pane .su-head, #lb-scope, #lb-time, #lb-pane .su-card')]
        .filter(e => { const r = e.getBoundingClientRect(); return r.right > innerWidth + 1 || r.left < -1 || r.bottom > innerHeight + 1 })
        .map(e => e.id || e.className)""")
    assert not out, out


def test_settings_blocks_are_cards(ui):
    """Eight blocks are cards (Guest lock joined in 0.11.78; Admins is one of them and the
    lock is named Lock on Play). Selects, the volume slider and the text fields stay.
    Outside control, the pair step and the key box are not cards.
    Add-ons is a card too, hidden until the board offers one."""
    _start(ui)
    ui.click("#start-settings")
    got = ui.evaluate("""() => {
      const head = (sel) => {
        const el = document.querySelector(sel)
        const card = el && el.closest('.su-card')
        const h = card && card.querySelector(':scope > .su-h')
        return h ? h.textContent : ''
      }
      const kind = (sel) => {
        const el = document.querySelector(sel)
        if (!el) return ''
        return el.tagName === 'INPUT' ? 'INPUT:' + el.type : el.tagName
      }
      const carded = (sel) => document.querySelector(sel).classList.contains('su-card')
      return {
        heads: ['#set-style', '#caller-volume', '#grp-pass', '#set-model-src', '#backup-dir', '#dartroom-status',
                '#admins-owner', '#guest-lock-section'].map(head),
        cards: document.querySelectorAll('#settings-pane .su-card').length,
        control: carded('#control-section'),
        pair: carded('#dartroom-pair'),
        keys: carded('#backup-keys-box'),
        controls: ['#set-style', '#set-render', '#set-starter', '#set-confirm', '#caller-mode', '#set-model-src',
                   '#caller-volume', '#caller-pi-user', '#grp-pass', '#grp-name', '#backup-dir', '#backup-pass',
                   '#dartroom-code', '#dartroom-token-in'].map(kind),
      }
    }""")
    assert got["heads"] == ["Correction", "Caller", "Groups", "Model", "Backup", "ocdarts.com",
                            "Admins", "Lock on Play"], got["heads"]
    # eight blocks, the one-time "Back up your players' IDs once" card, Add-ons
    # hidden until a plugin offers one, and Detection hidden until the server can list a score without pictures
    assert got["cards"] == 11
    addons = ui.locator("#addons-section")
    assert "su-card" in (addons.get_attribute("class") or "")
    assert "hidden" in (addons.get_attribute("class") or "")
    assert addons.locator(".su-h").inner_text() == "Add-ons"
    assert got["control"] is False and got["pair"] is False and got["keys"] is False
    assert got["controls"] == [
        "SELECT", "SELECT", "SELECT", "SELECT", "SELECT", "SELECT",
        "INPUT:range", "INPUT:text", "INPUT:text", "INPUT:text",
        "INPUT:text", "INPUT:password", "INPUT:text", "INPUT:text",
    ], got["controls"]


def test_settings_cards_sit_side_by_side_on_a_landscape_tablet(ui):
    """Two columns of cards where there is the width, one column on a phone."""
    _start(ui)
    ui.click("#start-settings")
    xs = "() => [...new Set([...document.querySelectorAll('#settings-pane .su-card')]" \
         ".filter(e => e.getClientRects().length).map(e => Math.round(e.getBoundingClientRect().left)))].length"
    assert ui.evaluate(xs) == 2
    ui.set_viewport_size({"width": 412, "height": 880})
    assert ui.evaluate(xs) == 1


# the action screens moved into the page shell: pane → (its exit, its action or None)
ACTION_PANES = {"#abandon-pane": ("#abandon-no", "#abandon-yes"), "#fb-pane": ("#fb-close", "#fb-send"),
                "#orient-pane": ("#orient-close", None), "#guest-pane": ("#guest-close", None)}
# Player ID left this list: ✕ top right over a full-width head, like Players.
# test_player_id_layout.py holds its shell.


def _show(ui, pane):
    """Show a screen as lib/screen does (hidden off, flex on), without the flows that fill it."""
    ui.evaluate("p => { const el = document.querySelector(p); el.classList.remove('hidden'); el.classList.add('flex') }", pane)


def _hide(ui, pane):
    ui.evaluate("p => { const el = document.querySelector(p); el.classList.add('hidden'); el.classList.remove('flex') }", pane)


def test_the_action_screens_use_the_page_shell(ui):
    """Abandon, Feedback, Orientation and Guest are the page shell — one
    .pg-body scroller, an opaque page (no game showing through), the way out in the bar under
    the card, and nothing leaves the screen on a phone. Player ID uses ✕ in the head;
    test_player_id_layout.py covers that screen."""
    _start(ui)
    for size in ({"width": 1280, "height": 800}, {"width": 400, "height": 850}):
        ui.set_viewport_size(size)
        for pane, (exit_, action) in ACTION_PANES.items():
            _show(ui, pane)
            assert ui.locator(pane + " .su-page.pg-page.pg-act").count() == 1, pane
            assert ui.locator(pane + " .pg-body").count() == 1, pane
            bg = ui.evaluate("p => getComputedStyle(document.querySelector(p)).backgroundColor", pane)
            assert not bg.startswith("rgba") or bg.endswith(", 1)"), (pane, bg)
            assert ui.locator(pane + " .su-head .su-title").count() == 1, pane
            assert ui.locator(pane + " .su-bar " + exit_).count() == 1, pane
            if action:
                assert ui.locator(pane + " .su-bar " + action).count() == 1, pane
            out = ui.evaluate("""p => [...document.querySelectorAll(p + ' .su-head, ' + p + ' .su-card, ' + p + ' .su-bar')]
                .filter(e => e.offsetParent && (() => { const r = e.getBoundingClientRect()
                  return r.right > innerWidth + 1 || r.left < -1 })())
                .map(e => e.className)""", pane)
            assert not out, (pane, size, out)
            _hide(ui, pane)


def test_plays_options_open_settings_and_close_back_to_them(ui):
    """The cogwheel stands beside the cross; Settings closes back to the options, by its cross and by Escape."""
    _start(ui)
    for name in ("Ann", "Bob"):
        ui.request.post(ui.url.split("#")[0].rstrip("/") + "/roster", data={"player": name})
    ui.evaluate("""() => { localStorage.setItem('dt_play_lineup', '["Ann", "Bob"]')
                           localStorage.setItem('ocd-view', 'play') }""")
    ui.reload(wait_until="domcontentloaded")
    ui.click("button.play-shelf-tile[data-mode='cricket']")
    expect(ui.locator("#play-opts-pane")).to_be_visible()
    cog = ui.locator("#play-opts-settings")
    assert cog.inner_text().strip() == "⚙"
    a, x = cog.bounding_box(), ui.locator("#play-opts-cancel").bounding_box()
    assert a["height"] >= 46 and a["y"] == x["y"] and a["x"] + a["width"] <= x["x"]
    for leave in (lambda: ui.click("#settings-close"), lambda: ui.keyboard.press("Escape")):
        cog.click()
        expect(ui.locator("#settings-pane")).to_be_visible()
        leave()
        expect(ui.locator("#settings-pane")).to_be_hidden()
        expect(ui.locator("#play-opts-pane")).to_be_visible()
