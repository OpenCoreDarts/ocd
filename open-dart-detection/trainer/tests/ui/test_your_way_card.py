"""While the opponent throws: MY way at THEIR score, in the three dart fields.

The board sends `online.your_way` (the same finish rules as the
thrower's own slots, in the viewer's own style). The waiting board paints that route in the
suggestion slots — never the opponent's plan, never a line on their card, never in the bull-off.
Their camera does not hide the slots. The card row stays in the markup and takes no height.
"""
import copy
import json
from typing import Any

from playwright.sync_api import expect

from .test_opp_cam_cover import _FAKE_HOST, _WAIT

_CARD = "#match-ui-root [data-mu-seat='%d']"
_LINE = _CARD + " [data-mu='your-way']"
_WAY = {"seat": 1, "route": ["T20", "T19", "D12"], "kind": "checkout"}


def _at(seq, way, **online):
    body: dict[str, Any] = copy.deepcopy(_WAIT)
    body["rev"] = seq
    body["plan"] = ["S5", "S5", "D10"]            # the thrower's own plan: never my slots while I wait
    body["plan_kind"] = "checkout"
    body_online: dict[str, Any] = body["online"]
    body_online.update({"last_seq": seq, "your_way": way,
                        "open_visit": {"seat": None, "darts": []},
                        **online})
    return body


def _serve(ui, state):
    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=json.dumps(state["body"]))
    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)


def _heights(ui):
    return [ui.locator(_CARD % s).bounding_box()["height"] for s in (0, 1)]


def test_my_way_is_in_the_three_dart_fields(ui):
    state = {"body": _at(10, None)}
    _serve(ui, state)
    ui.reload(wait_until="domcontentloaded")
    expect(ui.locator(_CARD % 1 + " [data-mu='remaining']")).to_have_text("140", timeout=10_000)
    before = _heights(ui)
    state["body"] = _at(11, _WAY)
    slots = ui.locator("#darts .slot-sug")
    expect(slots).to_have_count(3, timeout=5_000)
    expect(slots.nth(0)).to_have_text("T20")
    expect(slots.nth(1)).to_have_text("T19")
    expect(slots.nth(2)).to_have_text("D12")
    expect(slots.nth(0)).not_to_have_class("slot-setup")
    text = ui.locator("#darts").inner_text()
    assert "S5" not in text and "D10" not in text, text
    expect(ui.locator(_LINE % 1)).to_have_text("")
    expect(ui.locator(_LINE % 0)).to_have_text("")
    assert _heights(ui) == before
    state["body"] = _at(12, {"seat": 1, "route": ["T19"], "kind": "setup"})
    expect(ui.locator("#darts .slot-setup")).to_have_count(1, timeout=5_000)
    expect(ui.locator("#darts .slot-sug").nth(0)).to_have_text("T19")
    state["body"] = _at(13, None, is_my_turn=True, waiting_on=None, waiting_for=None)
    expect(ui.locator("#darts .slot-sug").nth(0)).to_have_text("S5", timeout=5_000)
    assert "T19" not in ui.locator("#darts").inner_text()


def test_still_in_the_slots_under_their_camera(ui):
    state = {"body": _at(10, _WAY)}
    _serve(ui, state)
    ui.reload(wait_until="domcontentloaded")
    expect(ui.locator("#darts .slot-sug").nth(0)).to_have_text("T20", timeout=10_000)
    ui.evaluate(_FAKE_HOST)
    expect(ui.locator("#opp-cam")).to_be_visible(timeout=5_000)
    expect(ui.locator("#darts .slot-sug").nth(1)).to_have_text("T19")
    expect(ui.locator("#darts .slot-sug").nth(2)).to_have_text("D12")


def test_not_in_the_bull_off(ui):
    state = {"body": _at(10, _WAY)}
    _serve(ui, state)
    ui.reload(wait_until="domcontentloaded")
    expect(ui.locator("#darts .slot-sug").nth(0)).to_have_text("T20", timeout=10_000)
    body = _at(11, _WAY)
    body["state"] = {**body["state"], "game": "bulloff"}
    state["body"] = body
    expect(ui.locator("#darts .slot-sug")).to_have_count(0, timeout=5_000)
    assert "T20" not in ui.locator("#darts").inner_text()


_GAP = """() => {
  const r = document.getElementById('match-ui-root').getBoundingClientRect();
  return document.getElementById('darts').getBoundingClientRect().top - r.bottom;
}"""


def test_the_card_line_is_gone_and_the_cards_do_not_run_into_the_darts(ui):
    """The row takes no height (both cards equal). On a tablet the cards stay clear of the
    dart slots; the board took back the row's 1rem."""
    state = {"body": _at(10, {"seat": 1, "route": ["T20", "T20", "BULL"], "kind": "setup"})}
    _serve(ui, state)
    for w, h in ((1280, 800), (800, 1280), (412, 915)):
        ui.set_viewport_size({"width": w, "height": h})
        ui.reload(wait_until="domcontentloaded")
        expect(ui.locator("#darts .slot-setup").nth(0)).to_have_text("T20", timeout=10_000)
        gone = ui.evaluate(
            """(sel) => getComputedStyle(document.querySelector(sel)).display""", _LINE % 1)
        assert gone == "none", (w, h, gone)
        assert _heights(ui)[0] == _heights(ui)[1], (w, h)
        if w >= 600:
            gap = ui.evaluate(_GAP)
            assert gap >= -1, (w, h, gap)
