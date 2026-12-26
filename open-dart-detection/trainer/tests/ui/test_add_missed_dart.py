"""➕ Dart puts a missed dart where it was thrown: the darts after it shift down.

Three quick darts, the second one missed: darts 1 and 3 stand in slots 1 and 2. The missed dart
belongs in slot 2, which holds a dart — that dart must move to slot 3, never be overwritten.
"""
from playwright.sync_api import expect

from .test_drag import (bed_mm, drag_board, drag_delta_for, land_dart, set_correction, start_x01,
                        svg_view, wait_for_camera)


def _slots(page):
    return page.locator("#darts button")


def _arm_slot_two(ui):
    start_x01(ui)
    land_dart(ui, "T20")
    land_dart(ui, "S3")
    _slots(ui).nth(1).click()
    ui.click("#missing")


def _expect_inserted(ui):
    for i, score in enumerate(("T20", "S11", "S3")):
        expect(_slots(ui).nth(i)).to_contain_text(score, timeout=5_000)


def test_a_tap_inserts_the_missed_dart_before_the_one_in_its_slot(ui):
    _arm_slot_two(ui)
    box, (vx, vy, vw, vh) = svg_view(ui)
    at = bed_mm("S11")
    ui.mouse.click(box["x"] + (at["x"] - vx) / vw * box["width"],
                   box["y"] + (-at["y"] - vy) / vh * box["height"])
    _expect_inserted(ui)


def test_the_crosshair_inserts_the_missed_dart_before_the_one_in_its_slot(ui):
    set_correction(ui, "crosshair", "button")
    _arm_slot_two(ui)
    expect(ui.locator("#xh-bed")).to_be_visible(timeout=5_000)
    wait_for_camera(ui)
    expect(ui.locator("#xh-bed")).to_have_text("50")          # a new dart starts at the bull
    drag_board(ui, *drag_delta_for(ui, {"x": 0, "y": 0}, bed_mm("S11")))
    expect(ui.locator("#xh-bed")).to_have_text("S11", timeout=5_000)
    _slots(ui).filter(has_text="Confirm").click()
    _expect_inserted(ui)
