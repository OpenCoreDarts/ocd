"""Checkout 121 / Finishing 50: a finish before dart 3 ends the visit — the status says pull,
never THROW.

(Finishing 50, 50 out with the bull on dart 1): the board kept asking for
darts 2 and 3 and scored them on the 60 attempt. "I would expect that to be a new visit with pull
in between."

Standing rule: DOM ids, HTTP endpoints and user-visible text only — never app globals.
"""
import pytest
from playwright.sync_api import expect

from trainer.tests.ui.test_visit_flow import _post_json, _mm


@pytest.mark.parametrize("mode,config", [
    pytest.param("checkout", {"start": 50}, id="checkout121"),
    pytest.param("finishing50", {}, id="finishing50"),
])
def test_a_checkout_on_dart_one_asks_for_the_pull(ui, mode, config):
    _post_json(ui, "/game/new", {"mode": mode, "player": "pulltest",
                                 "config": {"players": ["pulltest"], **config}})
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="hidden", timeout=10_000)
    _post_json(ui, "/review/add", {"contact_mm": _mm("BULL")})      # 50 out on dart 1
    expect(ui.locator("#msg")).to_have_text("checked out — pull the darts", timeout=5_000)
    expect(ui.locator("#ready")).not_to_contain_text("THROW")
    # no route for the next attempt is shaded into the two empty slots
    expect(ui.locator("#darts button.slot-sug")).to_have_count(0)
