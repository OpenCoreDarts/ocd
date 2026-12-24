"""The Players list keeps each row on one line on the board's tablet.

The "?" beside Save ID pushed the row's ✕ onto a second line on the SM-T510 (1200×1920 px,
density 1.5: 800×1280 CSS px in portrait). Measured here at that viewport, by the bounding boxes of
the row's own controls. Standing rule: HTTP, DOM ids, user-visible text only.
"""
import json
import urllib.request

import pytest
from playwright.sync_api import expect

from trainer import identity
from trainer.tests.test_guest_endpoints import _parent, phone

TABLET_PORTRAIT = {"width": 800, "height": 1280}
TABLET_LANDSCAPE = {"width": 1280, "height": 800}


def _http(base, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, headers={"Content-Type": "application/json"},
                                 method="GET" if body is None else "POST")
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read() or b"null")


def _ended_guest(base, name="Jüna"):
    """A guest whose pass has ended: the row reads "ended" with Renew."""
    opened = _http(base, "/guest/open", {})
    ch = _http(base, "/api/guest/v1/challenge/%s" % opened["nonce"])
    _http(base, "/api/guest/v1/accept", {"nonce": opened["nonce"], "event": phone(ch, name=name, parent=_parent("ended"))})
    _http(base, "/guest/confirm", {"nonce": opened["nonce"], "host_key": opened["host_key"]})
    (g,) = [g for g in _http(base, "/guest/list")["guests"] if g["display"] == name]
    _http(base, "/guest/end", {"grant_id": g["grant_id"]})


# Each row's controls (and their tops) — the hidden explainer box is not a control on the line.
_ROWS = """() => [...document.querySelectorAll('#user-list .roster-row')].map(r => ({
  name: r.dataset.name,
  tops: [...r.children].filter(c => !c.classList.contains('roster-id-explainer') && c.offsetParent !== null)
        .map(c => { const b = c.getBoundingClientRect(); return [c.className.split(' ')[0] || c.tagName, Math.round(b.top), Math.round(b.bottom)] }),
  right: Math.round(r.getBoundingClientRect().right),
}))"""


@pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")
@pytest.mark.parametrize("viewport", [TABLET_PORTRAIT, TABLET_LANDSCAPE], ids=["portrait", "landscape"])
def test_every_players_row_stays_on_one_line_on_the_tablet(ui, viewport):
    ui.set_viewport_size(viewport)
    base = ui.evaluate("location.origin")
    for name in ("chelsea", "bobby", "camille"):          # no ID: Save ID, "?" and ✕ on the row
        _http(base, "/roster", {"player": name})
    _ended_guest(base)
    ui.click("#user-chip")
    expect(ui.locator("#user-pane")).to_be_visible()
    expect(ui.locator("#user-list .roster-row[data-name='camille'] .roster-id-help")).to_be_visible()
    expect(ui.locator("#user-list .roster-row .roster-renew")).to_be_visible()
    rows = ui.evaluate(_ROWS)
    assert len(rows) >= 4, rows
    for row in rows:
        tops = row["tops"]
        assert any(c[0] == "roster-rm" for c in tops), row          # the ✕ is on every row
        # one line: every control's box overlaps the first one's vertically
        first_top, first_bottom = tops[0][1], tops[0][2]
        off = [c for c in tops if c[1] >= first_bottom or c[2] <= first_top]
        assert not off, "row %s wraps at %s: %s" % (row["name"], viewport, off)


def _box(ui, sel):
    box = ui.locator(sel).bounding_box()
    assert box is not None, sel
    return box


@pytest.mark.parametrize("viewport", [TABLET_PORTRAIT, TABLET_LANDSCAPE], ids=["portrait", "landscape"])
def test_the_players_list_is_the_page_column_and_adding_someone_is_one_dock(ui, viewport):
    """The list uses the page column. Add player is a segment under it, on its own surface.
    Each way in is its own point: the field, then the three other methods stacked, never
    beside each other. How does this work sits at the segment's left edge. The current
    row is not a green fill."""
    ui.set_viewport_size(viewport)
    ui.click("#user-chip")
    expect(ui.locator("#user-pane")).to_be_visible()
    expect(ui.locator("#players-add-heading")).to_have_text("Add player")
    ui.fill("#user-add", "nola")
    ui.click("#user-add-go")
    row = ui.locator("#user-list .roster-row[data-name='nola']")
    expect(row).to_be_visible()
    cls = row.get_attribute("class") or ""
    assert "roster-row-current" in cls
    assert "bg-ok-soft" not in cls
    same = row.evaluate("""el => {
      const chip = el.querySelector('.roster-id');
      const rowBg = getComputedStyle(el).backgroundColor;
      const chipBg = getComputedStyle(chip).backgroundColor;
      const seg = document.querySelector('.players-add-seg');
      return {
        rowBg, chipBg, shadow: getComputedStyle(el).boxShadow,
        page: getComputedStyle(document.getElementById('user-pane')).backgroundColor,
        seg: getComputedStyle(seg).backgroundColor,
      };
    }""")
    assert same["rowBg"] != same["chipBg"], same
    assert same["shadow"] not in ("none", ""), same
    assert same["page"] != same["seg"], same

    add, go = _box(ui, "#user-add"), _box(ui, "#user-add-go")
    have = _box(ui, "#user-add-have")
    guest, home = _box(ui, "#user-guest-go"), _box(ui, "#user-household-go")
    heading, howto = _box(ui, "#players-add-heading"), _box(ui, "#user-howto")
    seg, lst = _box(ui, ".players-add-seg"), _box(ui, "#user-list")
    assert abs(add["y"] - go["y"]) < 8, (add, go)
    assert heading["y"] < add["y"]
    assert seg["y"] >= lst["y"] + lst["height"] + 12, (seg, lst)
    assert have["y"] >= add["y"] + add["height"] - 2
    assert guest["y"] >= have["y"] + have["height"] - 2
    assert home["y"] >= guest["y"] + guest["height"] - 2
    assert abs(have["x"] - guest["x"]) < 8 and abs(guest["x"] - home["x"]) < 8
    assert abs(have["width"] - guest["width"]) < 8 and abs(guest["width"] - home["width"]) < 8
    assert have["width"] > add["width"]
    assert howto["y"] >= home["y"] + home["height"] - 2
    assert abs(howto["x"] - heading["x"]) < 12, (howto, heading)


def test_each_add_method_names_the_action_and_says_what_you_get(ui):
    """Each way in is the board's own label, and the result sits under that button, not inside it.
    The button's text stays the control name the how-to quotes."""
    ui.set_viewport_size(TABLET_PORTRAIT)
    ui.click("#user-chip")
    expect(ui.locator("#user-pane")).to_be_visible()
    methods = (
        ("#user-add-have", "Type my 12 words", "#user-add-have-note", "this board keeps your ID"),
        ("#user-guest-go", "Guest pass (QR)", "#user-guest-go-note", "tonight, from your phone"),
        ("#user-household-go", "Home pass (QR)", "#user-household-go-note", "you stay, from your phone"),
    )
    prev = None
    for button, label, note, line in methods:
        btn = ui.locator(button)
        expect(btn).to_be_visible()
        expect(btn).to_have_text(label)
        assert btn.evaluate("el => el.querySelector('p') === null")
        n = ui.locator(note)
        expect(n).to_be_visible()
        expect(n).to_have_text(line)
        bb, nb = btn.bounding_box(), n.bounding_box()
        assert bb and nb
        assert nb["y"] >= bb["y"] + bb["height"] - 2, (label, bb, nb)
        assert abs(nb["x"] - bb["x"]) < 16, (label, bb, nb)
        assert bb["height"] < 64, (label, bb)          # the label stays one line
        if prev:
            assert bb["y"] >= prev["y"] + prev["height"] - 2, (label, prev, bb)
        prev = nb


def test_each_players_row_has_a_settings_button_that_opens_that_players_screen(ui):
    """Settings is a button on each Players row and opens that player's Player ID screen.
    The name stays the quick pick. Play's lineup has no Settings button."""
    ui.set_viewport_size(TABLET_PORTRAIT)
    ui.click("#user-chip")
    expect(ui.locator("#user-pane")).to_be_visible()
    ui.fill("#user-add", "nola")
    ui.click("#user-add-go")
    row = ui.locator("#user-list .roster-row[data-name='nola']")
    settings = row.locator(".roster-settings")
    expect(settings).to_be_visible()
    expect(settings).to_have_text("Settings")
    expect(settings).to_have_attribute("aria-label", "Settings for nola")
    ui.click("#user-close")
    ui.click("#view-play")
    play = ui.locator("#play-lineup .roster-row[data-name='nola']")
    expect(play).to_be_visible()
    expect(play.locator(".roster-settings")).to_have_count(0)
    ui.click("#view-trainer")
    ui.click("#user-chip")
    ui.locator("#user-list .roster-row[data-name='nola'] .roster-settings").click()
    expect(ui.locator("#claim-pane")).to_be_visible()
    expect(ui.locator("#claim-who")).to_have_text("nola")
    ui.click("#claim-close")
    expect(ui.locator("#user-pane")).to_be_visible()
    ui.locator("#user-list .roster-row[data-name='nola'] .roster-name").click()
    expect(ui.locator("#claim-pane")).to_be_hidden()
    expect(ui.locator("#name")).to_have_value("nola")
