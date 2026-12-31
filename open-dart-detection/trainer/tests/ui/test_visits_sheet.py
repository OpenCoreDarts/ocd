"""A tapped score card opens its player's visits sheet. It rolls over the screen:
nothing under or beside it moves, open or closed; it closes on a second tap, ✕, Escape and the
next dart."""
import pytest
from playwright.sync_api import expect

from trainer.tests.ui.test_summary import _mm, _post

MEASURE = """() => [...document.querySelectorAll('[data-vs-seat], #controls button, #darts > *, #objective, #board-col, #match-board')]
  .filter(e => e.offsetParent).map(e => { const r = e.getBoundingClientRect();
    return [e.id || e.className.slice(0, 24), Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)] })"""


def _visit(page, scores):
    for s in scores:
        _post(page, "/review/add", {"contact_mm": _mm(s)})
    _post(page, "/visit/new", {})


def _match(ui, players):
    _post(ui, "/game/new", {"mode": "match501", "player": players[0], "config": {
        "players": players, "legs": 1, "ranked": False, "starter_mode": "off"}})
    for _ in range(2):
        for i, _p in enumerate(players):
            _visit(ui, ["T20", "T20", "T20"] if i == 0 else ["S20", "S5", "S1"])
    ui.reload()                                             # the page picks up the game started by API
    expect(ui.locator('[data-vs-seat="1"]')).to_be_visible(timeout=8_000)


@pytest.mark.parametrize("vp", [(1280, 800), (400, 850)])
def test_a_tapped_card_shows_that_players_visits_and_nothing_moves(ui, vp):
    ui.set_viewport_size({"width": vp[0], "height": vp[1]})
    _match(ui, ["ann", "bob"])
    ui.wait_for_timeout(300)
    before = ui.evaluate(MEASURE)
    ui.locator('[data-vs-seat="1"]').click()
    sheet = ui.locator("#vs-host .vs-sheet")
    expect(sheet).to_be_visible()
    name = ui.locator('[data-vs-seat="1"] .sc-name').first.inner_text().strip()
    expect(sheet).to_have_attribute("aria-label", name + "'s visits")   # the name the card shows
    expect(sheet.locator(".vs-head")).not_to_contain_text("First 9")    # the card's numbers, not again
    expect(sheet).to_contain_text("20 · 5 · 1")             # a single is its number
    expect(sheet).not_to_contain_text("T20 · T20 · T20")    # only the tapped player
    assert ui.evaluate(MEASURE) == before, "something moved when the sheet opened"
    # it sits on the card's edge: above it, or below when the card is at the top of its column
    edge = ui.evaluate("""() => { const s = document.querySelector('#vs-host .vs-sheet').getBoundingClientRect();
        const c = document.querySelector('[data-vs-seat="1"]').getBoundingClientRect();
        return [Math.round(s.bottom - c.top), Math.round(s.top - c.bottom)] }""")
    assert 0 in edge or min(abs(x) for x in edge) <= 1, edge
    ui.locator('[data-vs-seat="1"]').click()                # a second tap closes it
    expect(sheet).to_have_count(0)
    assert ui.evaluate(MEASURE) == before, "something moved when the sheet closed"


def test_a_pairs_card_opens_the_visits_of_both_partners(ui):
    four, teams = ["ann", "bob", "cat", "dan"], [["ann", "cat"], ["bob", "dan"]]
    _post(ui, "/game/new", {"mode": "match501", "player": "ann", "config": {
        "players": four, "teams": teams, "legs": 1, "ranked": False, "starter_mode": "off"}})
    for scores in (["T20"] * 3, ["S5"] * 3, ["T19"] * 3, ["S1"] * 3):
        _visit(ui, scores)
    ui.reload()
    ui.locator('[data-vs-seat="0"]').click(timeout=8_000)
    sheet = ui.locator("#vs-host .vs-sheet")
    expect(sheet).to_have_attribute("aria-label", "ann + cat's visits")
    expect(sheet).to_contain_text("T20 · T20 · T20")
    expect(sheet).to_contain_text("T19 · T19 · T19")
    expect(sheet).not_to_contain_text("1 · 1 · 1")          # dan's


def test_the_sheet_closes_on_its_cross_on_escape_and_on_the_next_dart(ui):
    _match(ui, ["ann", "bob"])
    sheet = ui.locator("#vs-host .vs-sheet")
    ui.locator('[data-vs-seat="0"]').click()
    expect(sheet).to_be_visible()
    ui.click("#vs-close")
    expect(sheet).to_have_count(0)
    ui.locator('[data-vs-seat="0"]').click()
    expect(sheet).to_be_visible()
    ui.keyboard.press("Escape")
    expect(sheet).to_have_count(0)
    ui.locator('[data-vs-seat="0"]').click()
    expect(sheet).to_be_visible()
    _post(ui, "/review/add", {"contact_mm": _mm("T20")})   # a dart lands: never scored behind it
    expect(sheet).to_have_count(0, timeout=5_000)


@pytest.mark.parametrize("vp", [(1280, 800), (400, 850), (800, 1280)])
def test_the_sheet_is_as_wide_as_the_tapped_card_and_at_most_half_the_screen(ui, vp):
    """Mid-match the sheet is half size and only above the clicked score: the
    sheet sits on the tapped card, exactly as wide, and is never taller than half the screen —
    no longer the whole row, no longer full cover over the board."""
    ui.set_viewport_size({"width": vp[0], "height": vp[1]})
    _match(ui, ["ann", "bob"])
    for _ in range(6):                                      # a long leg: more rows than half a screen
        _visit(ui, ["S1", "S1", "S1"])
    for seat in ("0", "1"):
        ui.locator('[data-vs-seat="%s"]' % seat).click()
        box = ui.evaluate("""(seat) => { const s = document.querySelector('#vs-host .vs-sheet').getBoundingClientRect();
            const c = document.querySelector('[data-vs-seat="' + seat + '"]').getBoundingClientRect();
            return {sl: s.left, sw: s.width, sh: s.height, st: s.top, sb: s.bottom,
                    cl: c.left, cw: c.width, ct: c.top, cb: c.bottom, vh: innerHeight} }""", seat)
        assert abs(box["sl"] - box["cl"]) <= 1 and abs(box["sw"] - box["cw"]) <= 1, box
        assert box["sh"] <= box["vh"] / 2 + 1, box
        assert abs(box["sb"] - box["ct"]) <= 1 or abs(box["st"] - box["cb"]) <= 1, box
        ui.keyboard.press("Escape")


def test_another_players_visit_repaints_the_sheet_and_its_own_dart_closes_it(ui):
    """."""
    _match(ui, ["ann", "bob"])                               # ann (seat 0) throws next
    sheet = ui.locator("#vs-host .vs-sheet")
    ui.locator('[data-vs-seat="1"]').click()                 # bob's sheet, while ann throws
    expect(sheet).to_be_visible()
    rows = sheet.locator(".vs-d")
    n = rows.count()
    _visit(ui, ["T20", "T20", "S1"])                         # ann's whole visit
    ui.wait_for_timeout(1500)
    expect(sheet).to_be_visible()
    assert rows.count() == n
    _visit(ui, ["S5", "S5", "S5"])                           # bob's own visit: the sheet closes
    expect(sheet).to_have_count(0, timeout=5_000)


@pytest.mark.parametrize("vp", [(800, 1280), (412, 915)])
def test_the_sheet_is_the_card_grown_open(ui, vp):
    """The card's fill and corners, no frame or shadow; the card gives up its corners at the seam and gets them back."""
    ui.set_viewport_size({"width": vp[0], "height": vp[1]})
    _match(ui, ["ann", "bob"])
    ui.locator('[data-vs-seat="0"]').click()
    expect(ui.locator("#vs-host .vs-sheet")).to_be_visible()
    st = ui.evaluate("""() => { const s = getComputedStyle(document.querySelector('#vs-host .vs-sheet'));
        const card = document.querySelector('[data-vs-seat="0"]'); const c = getComputedStyle(card);
        return {sbg: s.backgroundColor, cbg: c.backgroundColor, bw: s.borderTopWidth, sh: s.boxShadow,
                dir: document.querySelector('#vs-host .vs-sheet').dataset.dir, op: c.opacity,
                seam: c.borderTopLeftRadius, far: s.borderTopLeftRadius} }""")
    assert st["sbg"] == st["cbg"], st
    assert st["bw"] == "0px", st
    assert st["dir"] == "up" and st["seam"] == "0px" and st["far"] != "0px", st
    assert st["op"] == "1", st
    # a narrow card: one line per visit (the darts never wrap)
    tall = ui.evaluate("""() => Math.max(...[...document.querySelectorAll('#vs-host .vs-d')].map(e => e.getBoundingClientRect().height))""")
    assert tall < 24, tall
    ui.keyboard.press("Escape")
    assert ui.evaluate("""() => getComputedStyle(document.querySelector('[data-vs-seat="0"]')).borderTopLeftRadius""") != "0px"


def test_in_the_finish_range_the_last_score_is_struck_and_the_number_left_stands(ui):
    """As a chalker writes it: ann is on 141 (a checkout exists), bob on 449 (none)."""
    ui.set_viewport_size({"width": 1280, "height": 800})
    _match(ui, ["ann", "bob"])
    # The panel's chalkboard lists the visits only; the number left stands on the card,
    # so the finish-range strike is the sheet's.
    deco = """(i) => { const col = document.querySelectorAll('#chalk .ch-col')[i];
        const rows = [...col.querySelectorAll('.ch-row')]; const r = rows[rows.length - 1];
        return [...r.children].map(e => e.textContent) }"""
    ui.wait_for_selector("#chalk .ch-row", state="attached", timeout=5_000)
    assert ui.evaluate(deco, 0) == ["180"]
    assert ui.evaluate(deco, 1) == ["26"]
    ui.locator('[data-vs-seat="0"]').click()                 # the sheet strikes as a chalker does
    sheet = ui.locator("#vs-host .vs-sheet")
    expect(sheet.locator(".is-struck")).to_have_count(2)
    expect(sheet.locator(".vs-c2.is-new")).to_have_text("141")
    ui.keyboard.press("Escape")
    ui.locator('[data-vs-seat="1"]').click()
    expect(sheet.locator(".is-struck")).to_have_count(0)
