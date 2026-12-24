"""The two-darts hint in a real browser at the tablet's two shapes. The board's
answers are patched at the HTTP layer to say one detection of the visit held two darts; nothing
else. Standing rule: DOM ids and user-visible text only, never app globals."""
import json

import pytest
from playwright.sync_api import expect

from trainer.tests.ui.test_cameras_pane import _in_game

SHAPES = [(800, 1280), (1280, 800)]
TEXT = "Two darts may have landed together. Check this visit: one may be missing."
HELD = [{"score": "MISS", "ring": "miss", "sector": 4, "confirmed_mm": {"x": 150, "y": 100},
         "proposed_mm": {"x": 150, "y": 100}, "source": "model", "confidence": 0.9}]


def _patch(page, state):
    """Every game view the board answers with carries state["hint"] and one held dart."""
    def handle(route):
        if "/camera/" in route.request.url or not route.request.url.startswith(("http://127.0.0.1", "http://localhost")):
            return route.continue_()
        resp = route.fetch()
        if "json" not in (resp.headers.get("content-type") or ""):
            return route.fulfill(response=resp)
        try:
            body = resp.json()
        except Exception:
            return route.fulfill(response=resp)
        if not isinstance(body, dict) or "calibration" not in body:
            return route.fulfill(response=resp)
        cal = body.get("calibration") or {}
        cal.update(id="test-cal", orientation_confirmed=True, orientation_unconfirmed_cams=[])
        body["calibration"] = cal
        body["has_model"] = True
        body["multi_dart_hint"] = state["hint"]
        body["held"] = HELD if state["hint"] else []
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
    page.route("**/*", handle)


@pytest.mark.parametrize("wh", SHAPES)
def test_the_hint_shows_while_the_board_flags_the_visit_and_goes_with_it(ui, wh):
    ui.set_viewport_size({"width": wh[0], "height": wh[1]})
    state = {"hint": True}
    _patch(ui, state)
    _in_game(ui)
    note = ui.locator("#drift")
    expect(note).to_contain_text(TEXT, timeout=10_000)
    expect(ui.locator("#board-svg")).to_be_visible()             # it covers nothing
    box = note.bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= wh[0] + 1, "the line runs off the screen"
    bar_with = ui.locator("#status-bar").bounding_box()["height"]
    state["hint"] = False                                         # committed, or a dart was added
    ui.reload()                                                   # the panel reads /status again
    expect(ui.locator("#board-svg")).to_be_visible(timeout=10_000)
    ui.wait_for_timeout(1200)
    expect(ui.locator("#drift")).not_to_contain_text("Two darts")
    #: the status bar is the same height with and without the hint
    assert ui.locator("#status-bar").bounding_box()["height"] == pytest.approx(bar_with, abs=1)
    ui.unroute_all(behavior="ignoreErrors")                       # the reload left requests in flight
