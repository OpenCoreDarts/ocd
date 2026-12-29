"""Find the 20: the board's own suggestion, the tap on the 20, the round arrows.

Standing rule: HTTP, DOM ids, user-visible text only."""
import json
import re

import pytest
from playwright.sync_api import expect

from trainer import identity
from trainer.tests.ui.test_admin_pin import PIN, _protect, _type
from trainer.tests.ui.test_way_out import _start

PORTRAIT = {"width": 800, "height": 1280}
LANDSCAPE = {"width": 1280, "height": 800}


@pytest.fixture(autouse=True)
def _drop_routes(ui):
    yield
    try:
        ui.unroute_all(behavior="ignoreErrors")
    except Exception:
        pass


def _open(ui, proposed, cams=("0",), autodetect=True):
    """The page over a board that suggests `proposed`. Returns what the page asked and saved."""
    seen = {"previews": [], "saved": []}
    _start(ui)

    def preview(route):
        ks = {c: int(k) for c, k in re.findall(r"k(\d+)=(\d+)", route.request.url)}
        seen["previews"].append(ks)
        route.fulfill(status=200, content_type="application/json", body=json.dumps(
            {"cams": {c: {"k": ks.get(c, 0), "jpeg_b64": ""} for c in cams}, "extent_mm": 236.0}))

    def save(route):
        seen["saved"].append(json.loads(route.request.post_data)["cams"])
        route.fulfill(status=200, content_type="application/json", body='{"ok": true}')
    if autodetect:
        ui.route("**/calibrate/orientation/autodetect", lambda r: r.fulfill(
            status=200, content_type="application/json", body=json.dumps({"proposed": proposed})))
    ui.route("**/calibrate/orientation/preview*", preview)
    ui.route("**/calibrate/orientation", save)
    ui.evaluate("void window.openOrient()")        # it waits for the PIN pad: not awaited here
    if autodetect:
        expect(ui.locator("#oimg" + cams[0])).to_be_visible()
    return seen


def _tap_field(ui, cam, fields):
    """Tap the number ring `fields` fields clockwise from the top."""
    import math
    box = ui.locator("#oimg" + cam).bounding_box()
    a, r = math.radians(18 * fields), box["width"] * 0.42
    ui.mouse.click(box["x"] + box["width"] / 2 + r * math.sin(a), box["y"] + box["height"] / 2 - r * math.cos(a))


def test_the_page_starts_where_the_board_read_the_20(ui):
    seen = _open(ui, {"0": {"k": 7, "from": "both", "sure": True}})
    assert seen["previews"][0] == {"0": 7}
    status = ui.locator("#orient-status")
    expect(status).to_contain_text("✓ The board found the 20")
    expect(status).to_have_attribute("data-tone", "ok")
    ui.click("#orient-confirm")
    expect(ui.locator("#orient-msg")).to_contain_text("Your board is ready")
    assert seen["saved"] == [{"0": 7}]


def test_a_tap_on_the_20_brings_it_to_the_top(ui):
    """The 20 lies three fields clockwise from the top: the picture turns back by three."""
    seen = _open(ui, {})
    expect(ui.locator("#orient-status")).to_contain_text("Tap the 20 in the picture")
    with ui.expect_response("**/orientation/preview?k0=3"):
        _tap_field(ui, "0", 3)
    with ui.expect_response("**/orientation/preview?k0=1"):       # two too far: the 20 is now left of the top
        _tap_field(ui, "0", 18)
    ui.click("#orient-confirm")
    expect(ui.locator("#orient-msg")).to_contain_text("Your board is ready")
    assert seen["saved"] == [{"0": 1}]


def test_round_arrows_turn_the_picture_by_one_field(ui):
    _open(ui, {"0": {"k": 7, "from": "both", "sure": True}})
    left, right = ui.get_by_label("Turn the picture anticlockwise"), ui.get_by_label("Turn the picture clockwise")
    assert "◀" not in ui.locator("#orient-pane").inner_text() and "▶" not in ui.locator("#orient-pane").inner_text()
    with ui.expect_response("**/orientation/preview?k0=8"):
        left.click()
    with ui.expect_response("**/orientation/preview?k0=7"):
        right.click()


def test_turning_away_from_the_numbers_is_said_and_can_be_undone(ui):
    seen = _open(ui, {"0": {"k": 7, "from": "numbers", "sure": True}})
    ui.get_by_label("Turn the picture clockwise").click()
    status = ui.locator("#orient-status")
    expect(status).to_contain_text("The numbers say something else")
    expect(status).to_have_attribute("data-tone", "warn")
    ui.click("#orient-use")
    expect(status).to_contain_text("✓ The board found the 20")
    expect(ui.locator("#orient-use")).to_be_hidden()
    ui.click("#orient-confirm")
    expect(ui.locator("#orient-msg")).to_contain_text("Your board is ready")
    assert seen["saved"] == [{"0": 7}]


def test_the_drawn_numbers_stand_inside_the_printed_ones(ui):
    """Between the double ring (170 mm) and the printed number ring (from about 195 mm), at the picture's scale."""
    _open(ui, {})
    twenty = ui.locator("#orient-cams svg text", has_text=re.compile("^20$"))
    r_mm = (100 - float(twenty.get_attribute("y"))) / 100 * 236
    assert 180 <= r_mm <= 188, r_mm


def test_without_a_picture_the_page_says_so(ui):
    _start(ui)
    ui.route("**/calibrate/orientation/autodetect", lambda r: r.fulfill(
        status=200, content_type="application/json", body='{"proposed": {}}'))
    ui.route("**/calibrate/orientation/preview*", lambda r: r.fulfill(
        status=200, content_type="application/json", body='{"cams": {}}'))
    ui.evaluate("void window.openOrient()")
    expect(ui.locator("#orient-status")).to_contain_text("No picture from the cameras")
    expect(ui.locator("#orient-confirm")).to_be_hidden()


def test_every_camera_has_its_own_line(ui):
    _open(ui, {"0": {"k": 7, "from": "both", "sure": True},
               "1": {"k": 2, "from": "numbers", "sure": False, "before": 4}}, cams=("0", "1", "2"))
    status = ui.locator("#orient-status")
    expect(status).to_contain_text("✓ The board found the 20")
    ui.click("#orient-next")
    expect(status).to_contain_text("it was somewhere else at your last calibration")
    expect(status).to_have_attribute("data-tone", "warn")
    ui.click("#orient-next")
    expect(status).to_contain_text("Tap the 20 in the picture")
    assert status.get_attribute("data-tone") in (None, "")


@pytest.mark.parametrize("size", [PORTRAIT, LANDSCAPE])
def test_nothing_moves_under_the_finger_while_turning(ui, size):
    ui.set_viewport_size(size)
    _open(ui, {"0": {"k": 7, "from": "both", "sure": True}})
    before = [ui.locator(s).first.bounding_box() for s in ("#oimg0", ".cal-orient-ctl button", "#orient-confirm")]
    ui.get_by_label("Turn the picture clockwise").click()
    expect(ui.locator("#orient-use")).to_be_visible()
    assert [ui.locator(s).first.bounding_box() for s in
            ("#oimg0", ".cal-orient-ctl button", "#orient-confirm")] == before


@pytest.mark.parametrize("size", [PORTRAIT, LANDSCAPE])
def test_the_picture_its_arrows_and_the_action_fit_on_the_tablet(ui, size):
    ui.set_viewport_size(size)
    _open(ui, {"0": {"k": 7, "from": "numbers", "sure": False, "before": 4}})
    ui.get_by_label("Turn the picture clockwise").click()
    expect(ui.locator("#orient-use")).to_be_visible()
    pic, arrow, bar = (ui.locator(s).first.bounding_box() for s in
                       ("#oimg0", ".cal-orient-ctl button", "#orient-confirm"))
    assert pic["y"] + pic["height"] <= bar["y"] and arrow["y"] + arrow["height"] <= bar["y"]
    assert bar["y"] + bar["height"] <= size["height"]
    assert min(arrow["width"], arrow["height"]) >= 44
    assert pic["width"] >= 380, "too small to find the 20 and tap it"


@pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")
def test_a_board_with_a_pin_asks_for_it_instead_of_giving_up_silently(ui):
    _protect(ui)
    _open(ui, {}, autodetect=False)
    expect(ui.locator("#pin-pane")).to_be_visible()
    ui.route("**/calibrate/orientation/autodetect", lambda r: r.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"proposed": {"0": {"k": 9, "from": "numbers", "sure": True}}})))
    _type(ui, PIN)
    expect(ui.locator("#pin-pane")).to_be_hidden()
    expect(ui.locator("#orient-status")).to_contain_text("✓ The board found the 20")
