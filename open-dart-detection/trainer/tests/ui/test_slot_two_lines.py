"""A dart slot's two-word label breaks onto two lines.

(tablet portrait, Checkout: "T2 | T12 | NO OUT"): the third slot's "NO OUT"
was wider than the slot and clipped at its right edge (Checkout 121 and Finishing 50 alike) — "No out could be two lines." The fit in
visit.ts sized one line; a label of two words now stands as "NO" over "OUT" and is fitted as a
block, so it never leaves its box.

Standing rule: DOM ids, HTTP endpoints and user-visible text only — never app globals.
"""
import pytest
from playwright.sync_api import expect

from trainer.tests.ui.test_visit_flow import _post_json, _mm


# Every mode whose scoreboard sets `empty_note` ("no out"): Checkout 121 (games/checkout.py) and
# Finishing 50 (games/finishing50.py, a Checkout subclass). The label is painted by one renderer
# (app/visit.ts renderSlots), so one fix covers both — and this test holds both to it.
NO_OUT_GAMES = [
    # Checkout 121 from its default 41: S20, S10 leaves 11 with one dart — odd, no double finishes it
    pytest.param("checkout", {}, ["S20", "S10"], id="checkout121"),
    # Finishing 50: S20, S19 leaves 11 with one dart — odd, no double finishes it
    pytest.param("finishing50", {}, ["S20", "S19"], id="finishing50"),
]


def _game_with_no_out(page, mode, config, darts):
    _post_json(page, "/game/new", {"mode": mode, "player": "noouttest",
                                   "config": {"players": ["noouttest"], **config}})
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="hidden", timeout=10_000)
    for score in darts:
        _post_json(page, "/review/add", {"contact_mm": _mm(score)})
    slot = page.locator("#darts button").nth(2)
    expect(slot).to_contain_text("NO", timeout=5_000)
    return slot


@pytest.mark.parametrize("mode,config,darts", NO_OUT_GAMES)
def test_a_two_word_slot_label_stands_on_two_lines_and_fits(ui, mode, config, darts):
    slot = _game_with_no_out(ui, mode, config, darts)
    for w, h in ((1200, 1920), (800, 1280), (1920, 1200)):
        ui.set_viewport_size({"width": w, "height": h})
        ui.wait_for_timeout(200)
        lines, text_w, text_h, usable_w, usable_h = slot.evaluate(
            """(slot) => {
              const val = slot.querySelector('.slot-val');
              const cs = getComputedStyle(slot);
              const r = document.createRange(); r.selectNodeContents(val);
              const box = r.getBoundingClientRect();
              return [val.innerText.split('\\n').map(s => s.trim()).filter(Boolean),
                      box.width, box.height,
                      slot.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight),
                      slot.clientHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom)];
            }""")
        assert lines == ["NO", "OUT"], "at %dx%d the label reads %r" % (w, h, lines)
        assert text_w <= usable_w + 0.5, "NO/OUT overflows the slot's width at %dx%d: %.1f > %.1f" % (
            w, h, text_w, usable_w)
        assert text_h <= usable_h + 0.5, "NO/OUT overflows the slot's height at %dx%d: %.1f > %.1f" % (
            w, h, text_h, usable_h)
