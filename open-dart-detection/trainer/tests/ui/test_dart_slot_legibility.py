"""The dart slots must be READABLE.

Field (leftie, 0.9.53): "the 3 dart fields are not readable. try just not writing dart1 2 3.
it is known that these are the 3 darts. use bigger fonts."

0.9.53's compaction shrank the slot UNIFORMLY — the "dart N" label ended up the same 9px as
the value it explained, eating a third of the slot. Two fixes, both pinned here:

  * the label is gone (position already says which dart it is), and
  * the ✓/✗ hit marker left the value LINE for a corner badge. That marker was the binding
    constraint: "BOUNCE ✗" capped every value at 15.3px where "BOUNCE" alone allows 19.2px.
    Bounce is now BO, bull is 50 (v16); Confirm is the wide case.

The size is ONE value for all three slots, derived from the slot's own width — the slot is
narrower in landscape (76px) than in portrait (82px), so a hardcoded px would overflow.
"""
from pathlib import Path

from playwright.sync_api import expect

SHOT = Path(__file__).resolve().parent / "dart-slots"

# Every string a slot can hold. Bounce is BO and a miss is M20 (v16) — short.
# Confirm is the wide case. Sources: score.ts fmtScore (BO / M<sector≤20> / 50),
# visit.ts crosshair-confirm state (Confirm).
WORST = ["BO", "M20", "50", "25", "Confirm"]

def _in_game(page):
    page.click("#user-chip")
    page.wait_for_selector("#user-pane", state="visible")
    page.fill("#user-add", "slots")
    page.click("#user-add-go")
    page.click("#user-close")
    page.locator("#modes button").filter(has_text="Count-Up").first.click()
    page.wait_for_selector("#setup-pane", state="visible")
    slot0 = page.locator("#slot-0")
    if not (slot0.input_value() or "").strip():
        slot0.fill("slots")
    page.click("#setup-start")
    page.wait_for_function(
        "() => getComputedStyle(document.getElementById('start')).display === 'none'",
        timeout=10_000)


def test_slots_carry_no_dart_n_label(ui):
    _in_game(ui)
    text = ui.locator("#darts").inner_text()
    assert "dart 1" not in text.lower(), "the redundant per-slot label is back: %r" % text


def test_every_possible_value_fits_without_overflowing(ui):
    """As big as possible, but nothing may ever overflow.

    Each value is sized to the text it currently holds, so the measure
    must re-fit after swapping in BO / M20 (resize re-runs sizeSlotText).
    """
    _in_game(ui)
    for w, h in ((1200, 1920), (1920, 1200), (800, 1280)):
        ui.set_viewport_size({"width": w, "height": h})
        ui.wait_for_timeout(150)
        for text, text_w, usable in ui.evaluate(
                """(worst) => {
                  const slot = document.querySelector('#darts button');
                  const val = slot.querySelector('.slot-val');
                  const cs = getComputedStyle(slot);
                  const usable = slot.clientWidth - parseFloat(cs.paddingLeft)
                               - parseFloat(cs.paddingRight);
                  const textW = (el) => { const r = document.createRange();
                    r.selectNodeContents(el); return r.getBoundingClientRect().width; };
                  const keep = val.textContent;
                  const out = [];
                  for (const t of worst) {
                    val.textContent = t;
                    window.dispatchEvent(new Event('resize'));
                    out.push([t, textW(val), usable]);
                  }
                  val.textContent = keep;
                  window.dispatchEvent(new Event('resize'));
                  return out;
                }""",
                WORST):
            assert text_w <= usable + 0.5, (
                "%r overflows the slot at %dx%d: %.1f > %.1f" % (text, w, h, text_w, usable))


def test_empty_slots_share_one_size(ui):
    """Same displayed text → same size. (a fits per string, so a '5'
    can be larger than BO; three empty slots must still agree.)"""
    _in_game(ui)
    sizes = ui.locator("#darts").evaluate(
        "e => [...e.querySelectorAll('.slot-val')]"
        "      .map(v => getComputedStyle(v).fontSize)")
    assert len(set(sizes)) <= 1, "empty slot values disagree on size: %s" % sizes


def test_value_is_bigger_than_the_0_9_53_compaction(ui):
    """0.9.53 rendered results at 14px (short) / 12px (long) — that was the complaint.
    a raised the floor further: a short value must read from the oche."""
    _in_game(ui)
    ui.set_viewport_size({"width": 1200, "height": 1920})
    ui.wait_for_timeout(200)
    px = ui.locator("#darts .slot-val").first.evaluate(
        "v => parseFloat(getComputedStyle(v).fontSize)")
    assert px >= 18, "slot value is still small (%.1fpx); #46 asked for bigger" % px
    SHOT.mkdir(exist_ok=True)
    ui.screenshot(path=str(SHOT / "portrait-slots.png"))


def test_slots_do_not_say_suggested(ui):
    """a yellow + dashed already say 'plan'; the word is gone."""
    from .test_modes import start_mode
    start_mode(ui, "around_the_world")
    text = ui.locator("#darts").inner_text().lower()
    assert "suggested" not in text, "suggested caption is back: %r" % text
    assert ui.locator("#darts .slot-val-sug").count() == 0


def test_atw_score_field_is_a_number(ui):
    """v15: the box is digits, not '6 pt' / 'Rd 5' / 'points · at 5'."""
    from .test_modes import start_mode
    start_mode(ui, "around_the_world")
    score = ui.locator("#gscore").inner_text().strip()
    assert score.isdigit(), "score is not digits: %r" % score
    # The round has its own row, as on the cards — #ground, never
    # mixed into the score or the info line.
    box = (score + " " + ui.locator("#ginfo").inner_text()).lower()
    for word in ("pt", "rd", "point", "remain", "visit", "number", "at "):
        assert word not in box, "description leaked into the score box: %r" % box
    assert ui.locator("#ground").inner_text().lower().startswith("rd "), "the round row is missing"
    SHOT.mkdir(exist_ok=True)
    ui.set_viewport_size({"width": 800, "height": 1280})
    ui.wait_for_timeout(200)
    ui.screenshot(path=str(SHOT / "atw-portrait.png"))
    ui.set_viewport_size({"width": 1280, "height": 800})
    ui.wait_for_timeout(200)
    ui.screenshot(path=str(SHOT / "atw-landscape.png"))


def test_x01_objective_is_remaining_visit_avg(ui):
    """v15: 501 paints remaining, this visit (no minus), avg — no 'remaini…' / 'this vi…'."""
    from .test_modes import start_mode
    start_mode(ui, "x01")
    score = ui.locator("#gscore").inner_text().strip()
    box = ui.locator("#objective").inner_text().lower()
    assert score == "501", "remaining is not the headline: %r" % score
    for word in ("remain", "visit", "this", "avg", "pt"):
        assert word not in box, "description leaked into the 501 box: %r" % box
    ui.evaluate("""() => {
      const v = document.getElementById('dart-score');
      v.textContent = '30';
      v.classList.remove('hidden');
      const a = document.getElementById('ginfo');
      a.textContent = 'Ø42.3';
      a.classList.remove('hidden');
    }""")
    assert ui.locator("#dart-score").inner_text().strip() == "30"
    assert ui.locator("#ginfo").inner_text().strip() == "Ø42.3"


def test_two_player_cards_show_each_avg(ui):
    """2-player 501 cards carry Ø next to remaining — same symbol as solo."""
    from .test_modes import start_mode
    from .test_visit_flow import inject_held_dart
    start_mode(ui, "match501")
    expect(ui.locator("#match-board")).to_be_visible()
    inject_held_dart(ui, "T20")
    board = ui.locator("#match-board")
    expect(board).to_contain_text("Ø180", timeout=5_000)
    text = board.inner_text()
    assert text.count("Ø") == 1, "idle player must not show Ø0: %r" % text
    for word in ("avg", "average", "remain"):
        assert word not in text.lower(), "description leaked onto the cards: %r" % text


def test_setup_route_shows_yellow_setup_while_checkout_keeps_aim(ui):
    """Rule: a setup leave (bogey >3 darts, or after a miss kills the checkout) paints in
    warn yellow with the 'setup' corner tag; a real checkout stays accent + 'aim'."""
    from .test_visit_flow import _post_json, inject_held_dart
    _in_game(ui)

    def _slot_styles():
        return ui.evaluate("""() => [...document.querySelectorAll('#darts > button')].map(b => ({
          val: (b.querySelector('.slot-val')?.textContent || '').trim(),
          sug: b.classList.contains('slot-sug'),
          setup: b.classList.contains('slot-setup'),
          tag: getComputedStyle(b, '::before').content.replace(/['"]/g, ''),
          border: getComputedStyle(b).borderTopColor,
          color: getComputedStyle(b).color,
        }))""")

    # 170 with 3 darts: real checkout (T20 · T20 · 50) — accent, 'aim', NOT setup.
    _post_json(ui, "/game/new", {"mode": "x01", "player": "slots", "config": {"start": 170}})
    expect(ui.locator("#gscore")).to_have_text("170", timeout=5_000)
    expect(ui.locator("#darts")).to_contain_text("T20", timeout=5_000)
    co = _slot_styles()
    assert [s["val"] for s in co] == ["T20", "T20", "50"], co
    assert all(s["sug"] and not s["setup"] and s["tag"] == "aim" for s in co), co

    # Miss dart 1 into S20 -> 150 with 2 darts: cannot finish -> slots 2 & 3 switch to yellow setup.
    inject_held_dart(ui, "S20")
    expect(ui.locator("#gscore")).to_have_text("150", timeout=5_000)
    after_miss = _slot_styles()
    assert after_miss[0]["val"] == "S20" and not after_miss[0]["sug"]
    for s in after_miss[1:]:
        assert s["sug"] and s["setup"] and s["tag"] == "setup", after_miss
        assert s["border"] != co[0]["border"] and s["color"] != co[0]["color"], (co[0], s)

    # 168 (bogey — needs >3 darts): start at 170, throw S2 and confirm visit -> 168 on fresh visit,
    # all three slots open in yellow setup (T20 · T20 · S8).
    _post_json(ui, "/game/new", {"mode": "x01", "player": "slots", "config": {"start": 170}})
    expect(ui.locator("#gscore")).to_have_text("170", timeout=5_000)
    inject_held_dart(ui, "S2")
    expect(ui.locator("#gscore")).to_have_text("168", timeout=5_000)
    ui.click("#save")
    expect(ui.locator("#darts")).to_contain_text("S8", timeout=5_000)
    bogey = _slot_styles()
    assert [s["val"] for s in bogey] == ["T20", "T20", "S8"], bogey
    assert all(s["sug"] and s["setup"] and s["tag"] == "setup" for s in bogey), bogey
    assert bogey[0]["color"] != co[0]["color"], (co[0], bogey[0])
