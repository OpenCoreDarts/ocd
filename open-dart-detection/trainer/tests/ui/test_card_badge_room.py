"""The visit badge never covers the score on a portrait card with room (test
game: "when the legs are shown the numbers overlay without need" — "(1) 371" ran under the "130"
badge on a portrait tablet). There the badge has its own column at the top right and "(1) 371"
centres in what is left. Narrow cards (a phone, landscape) keep the badge in front
of the number. The real online card, painted from a served board state, measured."""
import json

import pytest
from playwright.sync_api import expect

from trainer.tests.ui.test_online_match_paint import _BOUND


def _state():
    b = json.loads(json.dumps(_BOUND))
    b["state"].update({"remaining": [471, 371], "legs": [0, 1], "current": 1, "display_current": 1})
    b["held"] = [{"score": "T20", "ring": "triple", "sector": 20, "confirmed_mm": {"x": 0, "y": 100},
                  "proposed_mm": {"x": 0, "y": 100}, "source": "model", "confidence": 1.0,
                  "bounce": False}] * 2
    b["online"]["is_my_turn"] = True
    return json.dumps(b)


def _overlap(a, b):
    return not (a["x"] + a["width"] <= b["x"] or b["x"] + b["width"] <= a["x"]
                or a["y"] + a["height"] <= b["y"] or b["y"] + b["height"] <= a["y"])


@pytest.mark.parametrize("w,h", [(800, 1280), (600, 960)])
def test_the_visit_badge_never_covers_the_score_on_a_portrait_card(ui, w, h):
    body = _state()
    ui.route("**/status", lambda r: r.fulfill(status=200, content_type="application/json", body=body))
    ui.route("**/poll*", lambda r: r.fulfill(status=200, content_type="application/json", body=body))
    ui.set_viewport_size({"width": w, "height": h})
    ui.reload(wait_until="domcontentloaded")
    col = ui.locator("#match-ui-root [data-mu-seat='1']")
    expect(col.locator("[data-mu='legs']")).to_have_text("(1)", timeout=10_000)
    expect(col.locator("[data-mu='visit-total']")).to_have_text("120")
    card = col.bounding_box()
    boxes = {k: col.locator("[data-mu='%s']" % k).bounding_box() for k in ("legs", "remaining", "visit-total")}
    assert not _overlap(boxes["visit-total"], boxes["remaining"]), (w, boxes)
    assert not _overlap(boxes["legs"], boxes["remaining"]), (w, boxes)
    for k, b in boxes.items():                          # all of it inside the card, nothing cut off
        assert card["x"] - 1 <= b["x"] and b["x"] + b["width"] <= card["x"] + card["width"] + 1, (k, b, card)


@pytest.mark.parametrize("w,h", [(1280, 800), (1024, 600), (1366, 768)])
def test_the_visit_badge_never_covers_the_score_on_a_landscape_card(ui, w, h):
    """In landscape the badge has its own corner in the name's row and
    the score with its "(1)" scales to fit beside it — on the 1280x800 tablet "(1) 240" ran under
    the "180" badge. Both cards keep one score size."""
    body = _state()
    ui.route("**/status", lambda r: r.fulfill(status=200, content_type="application/json", body=body))
    ui.route("**/poll*", lambda r: r.fulfill(status=200, content_type="application/json", body=body))
    ui.set_viewport_size({"width": w, "height": h})
    ui.reload(wait_until="domcontentloaded")
    col = ui.locator("#match-ui-root [data-mu-seat='1']")
    expect(col.locator("[data-mu='legs']")).to_have_text("(1)", timeout=10_000)
    expect(col.locator("[data-mu='visit-total']")).to_have_text("120")
    card = col.bounding_box()
    boxes = {k: col.locator("[data-mu='%s']" % k).bounding_box() for k in ("legs", "remaining", "visit-total")}
    assert not _overlap(boxes["visit-total"], boxes["remaining"]), (w, boxes)
    assert not _overlap(boxes["visit-total"], boxes["legs"]), (w, boxes)
    assert not _overlap(boxes["legs"], boxes["remaining"]), (w, boxes)
    for k, b in boxes.items():                          # all of it inside the card, nothing cut off
        assert card["x"] - 1 <= b["x"] and b["x"] + b["width"] <= card["x"] + card["width"] + 1, (k, b, card)
    sizes = ui.eval_on_selector_all("#match-ui-root [data-mu='remaining']",
                                    "els => els.map(e => getComputedStyle(e).fontSize)")
    assert len(sizes) == 2 and sizes[0] == sizes[1], sizes   # the two cards stay identical
