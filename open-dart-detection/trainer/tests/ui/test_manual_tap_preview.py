"""Manual mode (no model, no batch review): a board tap previews its score.

placeMarker() writes '🎯 <score>' into the visit total (#dart-score) through a draw
hook that main must wire. When the board draw code left main (57804376) that hook
was never wired, so the preview silently disappeared on every manual tap until
8bfd20b3 — nothing caught it because every other UI test runs AUTO=true.

Standing rule: HTTP endpoints, DOM ids, and user-visible text only.
"""
from playwright.sync_api import expect

from .test_visit_flow import start_x01

SLOTS = "#darts .slot-val"


def _client_at_board_mm(page, x, y):
    """Client px of board-mm (x, y): the board svg draws mm with y flipped (up = -y)."""
    return page.evaluate(
        """([x, y]) => {
            const svg = document.getElementById('board-svg');
            const pt = svg.createSVGPoint(); pt.x = x; pt.y = -y;
            const p = pt.matrixTransform(svg.getScreenCTM());
            return [p.x, p.y];
        }""",
        [x, y],
    )


def test_manual_tap_previews_the_score(ui_manual):
    start_x01(ui_manual)
    score = ui_manual.locator("#dart-score")
    expect(score).to_be_hidden()

    cx, cy = _client_at_board_mm(ui_manual, 0, 103)     # middle of the T20 bed
    ui_manual.mouse.click(cx, cy)

    expect(score).to_be_visible(timeout=5_000)
    expect(score).to_have_text("🎯 T20")


def _tap_and_save(page, x, y):
    cx, cy = _client_at_board_mm(page, x, y)
    page.mouse.click(cx, cy)
    page.locator("#save").click()


def test_a_saved_dart_stands_in_its_field(ui_manual):
    """Every saved dart is in its field at once, the route only in the fields still to throw."""
    start_x01(ui_manual)
    slots = ui_manual.locator(SLOTS)
    _tap_and_save(ui_manual, 0, 103)
    expect(slots.nth(0)).to_have_text("T20", timeout=5_000)
    _tap_and_save(ui_manual, 0, 0)
    expect(slots.nth(1)).to_have_text("50", timeout=5_000)
    expect(slots.nth(0)).to_have_text("T20")

    ui_manual.reload(wait_until="domcontentloaded")         # the board knows them, not the tab
    expect(slots.nth(0)).to_have_text("T20", timeout=10_000)
    expect(slots.nth(1)).to_have_text("50")


def test_undo_and_the_next_visit_empty_the_fields(ui_manual, live_server_manual):
    """The page has no undo key in this mode; another program may still undo a dart."""
    start_x01(ui_manual)
    slots = ui_manual.locator(SLOTS)
    _tap_and_save(ui_manual, 0, 103)
    expect(slots.nth(0)).to_have_text("T20", timeout=5_000)
    _tap_and_save(ui_manual, 0, 103)
    expect(slots.nth(1)).to_have_text("T20", timeout=5_000)
    undone = ui_manual.request.post(live_server_manual + "/undo", data={})
    assert undone.ok, undone.text()
    ui_manual.reload(wait_until="domcontentloaded")
    expect(slots.nth(0)).to_have_text("T20", timeout=10_000)
    expect(slots.nth(1)).not_to_have_text("T20")
    ui_manual.locator("#visit").click()
    expect(slots.nth(0)).not_to_have_text("T20", timeout=5_000)


def test_a_tap_on_a_field_changes_nothing(ui_manual):
    """Nothing here can be corrected by its field, so a tap must not mark one."""
    start_x01(ui_manual)
    _tap_and_save(ui_manual, 0, 103)
    fields = ui_manual.locator("#darts button")
    expect(ui_manual.locator(SLOTS).nth(0)).to_have_text("T20", timeout=5_000)
    before = [fields.nth(i).get_attribute("class") for i in range(3)]
    view = ui_manual.locator("#board-svg").get_attribute("viewBox")
    fields.nth(0).click()
    fields.nth(2).click()
    assert [fields.nth(i).get_attribute("class") for i in range(3)] == before
    assert ui_manual.locator("#board-svg").get_attribute("viewBox") == view


def test_a_board_played_by_tapping_is_not_told_to_calibrate(ui_manual):
    """Started without the cameras watching: nothing on it needs a calibration."""
    expect(ui_manual.locator("#home-firstrun")).to_be_visible()
    expect(ui_manual.locator("#firstrun-calib")).to_be_hidden()
    start_x01(ui_manual)
    expect(ui_manual.locator("#drift")).not_to_contain_text("calibrate the board first")
