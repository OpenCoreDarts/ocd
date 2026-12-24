"""The status row must NOT change height with message length.

The field complaint: in portrait the dart slots and status share a row, so a long two-part
message wrapped to three lines and the whole column jumped mid-visit. The row is now a fixed
height; long copy clamps instead of reflowing.
"""
from pathlib import Path

SHOT = Path(__file__).resolve().parent / "status-row"

SHORT = "THROW 2"
# the longest message the board sends (board_prompts.PROMPT_STALE)
LONGEST = "⚠ Board not empty — pull ALL darts, then tap 🖐 Pulled (stuck? 📷 Cameras)"
LONG = ("all good? just pull. wrong? tap the dart · "
        "this message is deliberately far longer than anything the app sends")


def _in_game(page):
    page.click("#user-chip")
    page.wait_for_selector("#user-pane", state="visible")
    page.fill("#user-add", "status")
    page.click("#user-add-go")
    page.click("#user-close")
    page.locator("#modes button").filter(has_text="Count-Up").first.click()
    page.wait_for_selector("#setup-pane", state="visible")
    slot0 = page.locator("#slot-0")
    if not (slot0.input_value() or "").strip():
        slot0.fill("status")
    page.click("#setup-start")
    page.wait_for_function(
        "() => getComputedStyle(document.getElementById('start')).display === 'none'",
        timeout=10_000)


def _row_height(page):
    return page.locator("#status-bar").evaluate("e => e.getBoundingClientRect().height")


def test_row_height_is_identical_for_short_and_absurdly_long_messages(ui):
    _in_game(ui)
    ui.set_viewport_size({"width": 1200, "height": 1920})     # portrait: the shared row
    ui.wait_for_timeout(120)
    ui.evaluate("t => document.getElementById('msg').textContent = t", SHORT)
    ui.wait_for_timeout(60)
    h_short = _row_height(ui)
    SHOT.mkdir(exist_ok=True)
    ui.screenshot(path=str(SHOT / "portrait-short-msg.png"))
    ui.evaluate("t => document.getElementById('msg').textContent = t", LONG)
    ui.wait_for_timeout(60)
    h_long = _row_height(ui)
    ui.screenshot(path=str(SHOT / "portrait-long-msg.png"))
    assert h_short == h_long, "row grew with text: %s -> %s" % (h_short, h_long)
    # The absolute 38–46px pin died: rows now GROW to fill the panel
    # (max-space rule) — but growth is layout-driven, never text-driven, and the
    # --ctrl-h floor still holds.
    assert h_long >= 38, "status row fell under the --ctrl-h floor: %s" % h_long


def test_long_message_is_clamped_not_overflowing(ui):
    """Clamped means: the text box stays inside the row (no bleed over the slots)."""
    _in_game(ui)
    ui.set_viewport_size({"width": 1200, "height": 1920})
    ui.evaluate("t => document.getElementById('msg').textContent = t", LONG)
    ui.wait_for_timeout(80)
    over = ui.locator("#msg").evaluate(
        "e => e.scrollHeight - e.clientHeight")          # clipped content is fine…
    box = ui.locator("#msg").evaluate("e => e.getBoundingClientRect().height")
    row = _row_height(ui)
    assert box <= row + 1, "message box taller than its row (%s > %s)" % (box, row)
    assert over >= 0
    # Long copy may use three lines; a fourth must not peek (height stays layout-driven).
    lines = ui.locator("#msg").evaluate(
        "e => { const lh = parseFloat(getComputedStyle(e).lineHeight);"
        "  const pad = parseFloat(getComputedStyle(e).paddingTop)"
        "            + parseFloat(getComputedStyle(e).paddingBottom);"
        "  return (e.clientHeight - pad) / lh; }")
    assert lines <= 3.2, "a fourth line is peeking: %.2f lines fit the box" % lines


def test_bounce_value_fits_its_slot(ui):
    """A bounce (the BO label) must not burst the dart slot.

    Selector was `div:nth-child(2)` — the value sat under the "dart N" label. That
    label is gone, so the value is the FIRST child now and it carries `.slot-val`. Measure the text
    rect, not scrollWidth: scrollWidth is floored at clientWidth and cannot see overflow, so
    the old form of this assertion passed no matter how far the text spilled.
    """
    _in_game(ui)
    ui.set_viewport_size({"width": 1200, "height": 1920})
    ui.wait_for_timeout(120)
    ui.evaluate("""() => {
        const v = document.querySelector('#darts button .slot-val');
        if (v) v.textContent = 'BO';        // ✗ is a corner badge, not inline
        window.dispatchEvent(new Event('resize'));  // re-fit the current string
    }""")
    ui.wait_for_timeout(60)
    fits = ui.locator("#darts button").first.evaluate(
        "e => { const v = e.querySelector('.slot-val');"
        "  const cs = getComputedStyle(e);"
        "  const usable = e.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);"
        "  const r = document.createRange(); r.selectNodeContents(v);"
        "  return r.getBoundingClientRect().width <= usable; }")
    SHOT.mkdir(exist_ok=True)
    ui.screenshot(path=str(SHOT / "portrait-bounce-slot.png"))
    assert fits, "BO overflows its slot horizontally"


def test_control_rows_use_two_action_tiers(ui):
    """The primary action stays large, the rows beside it are compact so the
    dart numbers can grow. On a tall portrait Confirm is the right half over
    BOTH compact rows — corrections on top, Clear + Detect under them; Clear is one tap
    rarer, never a twin of Confirm. The status sits above Confirm, under the slots."""
    _in_game(ui)
    ui.set_viewport_size({"width": 1200, "height": 1920})
    ui.wait_for_timeout(120)
    ui.evaluate("""() => ['bounce','phantom','missing','detect']
                     .forEach(i => document.getElementById(i).classList.remove('hidden'))""")
    heights = ui.evaluate("""() => {
        const out = {};
        for (const id of ['status-bar', 'save', 'bounce', 'detect', 'newgame']) {
            const e = document.getElementById(id);
            if (e && e.offsetParent !== null) out[id] = Math.round(e.getBoundingClientRect().height);
        }
        const dart = document.querySelector('#darts button');
        if (dart) out.dart = Math.round(dart.getBoundingClientRect().height);
        return out;
    }""")
    assert all(k in heights for k in ('status-bar', 'save', 'bounce', 'detect', 'newgame', 'dart')), heights
    assert abs(heights['bounce'] - heights['detect']) <= 2, "compact rows differ: %s" % heights
    assert min(heights['bounce'], heights['newgame']) >= 46, "a compact row under the floor: %s" % heights
    assert 0 < heights['save'] - 2 * heights['bounce'] <= 12, "Confirm spans both compact rows: %s" % heights
    assert heights['status-bar'] >= heights['bounce'], "the status is not a compact row: %s" % heights
    assert heights['dart'] >= heights['save'], "the slots take the leftover height: %s" % heights


def test_status_fits_three_smaller_lines_when_the_box_is_tall(ui):
    """A fixed box, no reflow. The type is the title size and the COPY is cut to the box: the longest
    message the board sends — the wedged pull prompt — fits whole on the short portrait tier."""
    _in_game(ui)
    ui.set_viewport_size({"width": 800, "height": 1112})
    ui.wait_for_timeout(120)
    ui.evaluate("t => document.getElementById('msg').textContent = t", LONGEST)
    info = ui.evaluate("""() => {
      const bar = document.getElementById('status-bar');
      const msg = document.getElementById('msg');
      const cs = getComputedStyle(msg);
      const lh = parseFloat(cs.lineHeight);
      const pad = parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom);
      return {barH: bar.getBoundingClientRect().height,
              fs: parseFloat(cs.fontSize),
              msgH: msg.getBoundingClientRect().height,
              lines: (msg.clientHeight - pad) / lh};
    }""")
    assert info["barH"] >= 60, "status bar did not inherit the slot height: %s" % info
    assert info["fs"] == 16, "status font not the title size: %s" % info
    assert info["lines"] <= 4.2, "a fifth line is peeking: %s" % info
    assert info["msgH"] <= info["barH"], "the sentence is taller than its box: %s" % info


def test_ready_is_the_short_verb(ui):
    """v16: left cell is THROW 1 / PULL / OK? — never a sentence."""
    trainer = Path(__file__).resolve().parents[2]  # trainer/
    ui_src = trainer / "ui" / "src"
    phase = (ui_src / "matchview" / "phase.ts").read_text()
    for leftover in ("THROW DART", "PULL THE DARTS", "JUST PULL", "PULL THE",
                     "LEG DONE", "GAME OVER", "scoring…"):
        assert leftover not in phase, "PHASE still has a sentence: %r" % leftover
    for short in ("THROW", "PULL", "OK?", "WAIT", "BUST", "LEG", "OVER"):
        assert short in phase, "PHASE lost short verb %r" % short
    render = (ui_src / "app" / "render.ts").read_text()
    start = render.find("export function setReady")
    end = render.find("export function renderView")
    body = render[start:end]
    assert "lookupPhase" in body, "setReady no longer consumes PHASE"
    for leftover in ("THROW DART", "PULL THE DARTS", "JUST PULL", "PULL THE",
                     "LEG DONE", "GAME OVER", "scoring…"):
        assert leftover not in body, "setReady still has a sentence: %r" % leftover
    _in_game(ui)
    ready = ui.locator("#ready .ready-txt").inner_text().strip()
    assert ready.startswith("THROW"), "in-game ready is not the short verb: %r" % ready
    assert "DART" not in ready, "left cell still says DART: %r" % ready
    assert len(ready) <= 8, "left cell is not short: %r" % ready


def test_status_bar_crop_for_eyeball(ui):
    """Element-level crop: a later reader can SEE the clamp, not infer it."""
    _in_game(ui)
    ui.set_viewport_size({"width": 1200, "height": 1920})
    SHOT.mkdir(exist_ok=True)
    for name, text in (("crop-short", SHORT), ("crop-long", LONG)):
        ui.evaluate("t => document.getElementById('msg').textContent = t", text)
        ui.wait_for_timeout(80)
        ui.locator("#status-bar").screenshot(path=str(SHOT / (name + ".png")))
