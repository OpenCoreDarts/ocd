"""The crosshair drag path and the board camera (pan + zoom).

This is the ONE part of the UI carrying measured device-perf work: the SM-T510
jank fixes (rAF coalescing, dirty-checked textContent writes, pure-math pending
with no mid-drag CTM reads, the reticle as a FIXED html overlay). Nothing tested
it. These tests were written BEFORE that code moved into lib/board/ and must pass
unchanged after it — that is their entire value.

Standing rule, same as the rest of the suite: no app globals, no JS source
strings. Board coordinates are derived HERE from #board-svg's own `viewBox`
attribute and its bounding box, so the tests survive any refactor of the JS.

Behaviour discovered and pinned down here:

  * The reticle does NOT follow the pointer. #xh-fixed is placed ONCE at a fixed
    screen anchor and never moves during a drag — the BOARD slides under it, and
    `pending` is DEFINED as the board-mm under that anchor. That is what makes
    per-frame reticle work zero.
  * #xh-fixed is a zero-size div (all four arms are position:absolute children),
    so Playwright reports it as hidden even when it is on screen. Its bounding
    box x/y IS the anchor point; #xh-bed is the visible part.
  * There is NO pinch / double-tap / wheel zoom gesture anywhere in the app. The
    camera is driven programmatically: selecting a dart zooms to it (viewBox
    400 -> 180 mm), deselecting or committing resets to the full board. The only
    finger-driven camera move is the pan.
  * Default correction style is `tap`; the crosshair styles are `crosshair`
    (classic JS viewBox drag) and `glide` (native scroll). A MOUSE always takes
    the classic drag path, even in glide, so these tests exercise the same code
    on both.
  * The pan converts pixels to mm with vb/rect per axis rather than the true
    (uniform, meet-fitted) CTM. On a non-square board box the two differ — but
    the same factor is used to move the viewBox and to derive `pending`, so the
    mid-drag readout and the post-release CTM re-read always agree. The maths
    below deliberately mirrors the app's factor, not the CTM.
"""
import math
import time

from playwright.sync_api import expect

from calibration.board_geometry import score_parts

from .test_visit_flow import _post_json, start_x01

FULL_BOARD_VB = (-200.0, -200.0, 400.0, 400.0)


def bed_mm(score):
    """A point comfortably INSIDE the bed `score` — never on a boundary.

    test_visit_flow._mm() returns the first hit of a coarse scan, which for T20
    lands on the 81.0 deg sector edge. Python's score_parts and the browser's own
    localScore round that edge differently, so the reticle read "T1" for a dart
    the server called "T20". Requiring the whole +/-2 mm, +/-2 deg neighbourhood
    to agree removes the ambiguity for both implementations at once.
    """
    for r in (3, 10, 60, 103, 130, 166, 190):
        for deg in range(0, 360, 3):
            interior = True
            for dr in (-2, 0, 2):
                for dd in (-2, 0, 2):
                    rr, ddg = r + dr, deg + dd
                    if score_parts(rr * math.cos(math.radians(ddg)),
                                   rr * math.sin(math.radians(ddg)))[0] != score:
                        interior = False
            if interior:
                return {"x": r * math.cos(math.radians(deg)),
                        "y": r * math.sin(math.radians(deg))}
    raise AssertionError("no interior point scores %s" % score)


# ── settings ────────────────────────────────────────────────────────────────
def set_correction(page, style, confirm="timeout"):
    """Set the TABLET's correction style/confirm through the real UI, from the start screen.

    Settings open from the start screen's Settings button (#start-settings). The leaderboard
    Group tab's ⚙ now opens the selected player's Player ID screen. A player who set their own
    style on their Player ID screen overrides this
    one; the players these tests make set none.
    """
    if page.locator("#user-pane").is_visible():
        page.click("#user-close")
    page.click("#start-settings")
    expect(page.locator("#settings-pane")).to_be_visible()
    page.select_option("#set-style", style)
    page.select_option("#set-confirm", confirm)
    page.click("#settings-close")
    expect(page.locator("#settings-pane")).to_be_hidden()


def set_correction_in_game(page, style):
    """Mid-game the gear is on the board screen (#settings), not behind the lb."""
    page.click("#settings")
    expect(page.locator("#settings-pane")).to_be_visible()
    page.select_option("#set-style", style)
    page.click("#settings-close")
    expect(page.locator("#settings-pane")).to_be_hidden()


# ── board geometry, computed from the SVG itself ────────────────────────────
def svg_view(page):
    """(bounding box, viewBox tuple) of #board-svg — pure DOM, no app state."""
    box = page.locator("#board-svg").bounding_box()
    assert box, "#board-svg has no layout box"
    raw = page.get_attribute("#board-svg", "viewBox")
    vx, vy, vw, vh = (float(t) for t in raw.replace(",", " ").split())
    return box, (vx, vy, vw, vh)


def drag_delta_for(page, from_mm, to_mm):
    """Pixel delta that slides board point `to_mm` under the fixed reticle.

    Mirrors the app's own per-axis vb/rect factor (see module docstring): the
    board translates by the drag, so pending moves by the inverse.
    """
    box, (_vx, _vy, vw, vh) = svg_view(page)
    sx = vw / box["width"]
    sy = vh / box["height"]
    return (from_mm["x"] - to_mm["x"]) / sx, (to_mm["y"] - from_mm["y"]) / sy


def wait_for_camera(page, timeout_ms=4000):
    """Block until the viewBox stops changing (the 250 ms zoom ease-out is done)."""
    deadline = time.time() + timeout_ms / 1000.0
    last, stable = None, 0
    while time.time() < deadline:
        vb = page.get_attribute("#board-svg", "viewBox")
        if vb == last:
            stable += 1
            if stable >= 3:
                return vb
        else:
            last, stable = vb, 0
        page.wait_for_timeout(30)
    raise AssertionError("viewBox never settled (last=%r)" % last)


def drag_board(page, dx, dy, steps=10):
    """Press on the visible board, move by (dx, dy), release.

    Press at the centre of #board-scroll, NOT of #board-svg: in glide the SVG is
    CSS-scaled far larger than its container, so its own centre is off-screen and
    the press would land nowhere. The scroll box is always exactly the visible
    board, and the SVG covers it in both drivers.

    Travel must exceed the 8 px slop or the gesture stays a TAP.
    """
    box = page.locator("#board-scroll").bounding_box()
    x0 = box["x"] + box["width"] / 2
    y0 = box["y"] + box["height"] / 2
    page.mouse.move(x0, y0)
    page.mouse.down()
    page.mouse.move(x0 + dx, y0 + dy, steps=steps)
    page.mouse.up()


def reticle_anchor(page):
    """The fixed screen point the reticle is pinned to (zero-size div's origin)."""
    box = page.locator("#xh-fixed").bounding_box()
    assert box, "#xh-fixed is not rendered — no crosshair edit is open"
    return box["x"], box["y"]


# ── injection ───────────────────────────────────────────────────────────────
def land_dart(page, score):
    """Land a dart at the INTERIOR of `score` via POST /review/add.

    Interior (not test_visit_flow._mm) so the browser's localScore and the
    server's score_parts name the same bed — the reticle readout is asserted.
    """
    _post_json(page, "/review/add", {"contact_mm": bed_mm(score)})
    expect(page.locator("#darts")).to_contain_text(score, timeout=5_000)


def pick_slot(page, score):
    """Tap the visit slot chip showing `score`."""
    slot = page.locator("#darts button").filter(has_text=score).first
    expect(slot).to_be_visible(timeout=5_000)
    slot.click()


def open_crosshair_on(page, score="T20", confirm="button"):
    """Land a dart, pick its slot, wait for the crosshair edit to be live."""
    set_correction(page, "crosshair", confirm)
    start_x01(page)
    land_dart(page, score)
    pick_slot(page, score)
    expect(page.locator("#xh-bed")).to_be_visible(timeout=5_000)
    wait_for_camera(page)


# ── the crosshair ───────────────────────────────────────────────────────────
def test_selecting_a_held_slot_opens_the_crosshair(ui):
    """Picking a slot in crosshair style shows the reticle, reading the dart's bed."""
    open_crosshair_on(ui, "T20")
    expect(ui.locator("#xh-bed")).to_have_text("T20", timeout=5_000)
    expect(ui.locator("#msg")).to_contain_text("pending T20")


def test_selecting_a_slot_zooms_the_camera_onto_the_dart(ui):
    """The app's only zoom: select a dart and the camera zooms to it (400 -> 180)."""
    set_correction(ui, "crosshair", "button")
    start_x01(ui)
    _, vb = svg_view(ui)
    assert vb == FULL_BOARD_VB, "board does not start fully zoomed out: %r" % (vb,)

    land_dart(ui, "T20")
    pick_slot(ui, "T20")
    expect(ui.locator("#xh-bed")).to_be_visible(timeout=5_000)
    wait_for_camera(ui)

    _, (vx, vy, vw, vh) = svg_view(ui)
    assert (vw, vh) == (180.0, 180.0), "expected the 180 mm zoom window, got %r" % ((vw, vh),)
    dart = bed_mm("T20")
    assert abs((vx + vw / 2) - dart["x"]) < 1.0, "zoom window not centred on the dart in x"
    assert abs((vy + vh / 2) + dart["y"]) < 1.0, "zoom window not centred on the dart in y"


def test_the_reticle_is_fixed_and_the_board_moves_under_it(ui):
    """#xh-fixed is an ANCHOR, not a cursor: it must not move while dragging.

    This is the load-bearing perf property. Because the reticle never moves there
    is zero per-frame reticle work; if a refactor makes it chase the pointer this
    test fails and the measured SM-T510 work is gone.
    """
    open_crosshair_on(ui, "T20")
    before_anchor = reticle_anchor(ui)
    _, before_vb = svg_view(ui)

    drag_board(ui, 0, -90)

    after_anchor = reticle_anchor(ui)
    _, after_vb = svg_view(ui)
    assert abs(after_anchor[0] - before_anchor[0]) < 1.5, "reticle moved horizontally"
    assert abs(after_anchor[1] - before_anchor[1]) < 1.5, "reticle moved vertically"
    assert after_vb != before_vb, "the board did not pan under the reticle"


def test_dragging_moves_the_pending_bed_to_the_expected_score(ui):
    """The live #xh-bed readout tracks the board-mm under the anchor.

    Drag by exactly the delta that puts S20 under the reticle, assert the readout
    says S20 — the drag maths end to end, with no app state read.
    """
    open_crosshair_on(ui, "T20")
    expect(ui.locator("#xh-bed")).to_have_text("T20")

    dx, dy = drag_delta_for(ui, bed_mm("T20"), bed_mm("S20"))
    drag_board(ui, dx, dy)

    expect(ui.locator("#xh-bed")).to_have_text("S20", timeout=5_000)


def test_button_confirm_commits_the_dragged_position(ui):
    """Button mode: the selected slot turns into Confirm; pressing it saves the move."""
    open_crosshair_on(ui, "T20", confirm="button")
    dx, dy = drag_delta_for(ui, bed_mm("T20"), bed_mm("S20"))
    drag_board(ui, dx, dy)
    expect(ui.locator("#xh-bed")).to_have_text("S20", timeout=5_000)

    confirm = ui.locator("#darts button").filter(has_text="Confirm")
    expect(confirm).to_be_visible(timeout=5_000)
    expect(confirm).to_contain_text("S20")
    confirm.click()

    expect(ui.locator("#darts")).to_contain_text("S20", timeout=5_000)
    expect(ui.locator("#darts")).not_to_contain_text("T20")


def test_timeout_confirm_commits_when_the_drag_goes_idle(ui):
    """Timeout mode: stop moving and the pending correction commits by itself."""
    open_crosshair_on(ui, "T20", confirm="timeout")
    dx, dy = drag_delta_for(ui, bed_mm("T20"), bed_mm("S20"))
    drag_board(ui, dx, dy)

    # The idle hold is 2 s; allow slack for a loaded box.
    expect(ui.locator("#darts")).to_contain_text("S20", timeout=15_000)
    expect(ui.locator("#darts")).not_to_contain_text("T20")


def test_a_drag_too_small_to_latch_does_not_move_the_dart(ui):
    """Under the 8 px slop the gesture is a TAP, and in crosshair style a stray
    tap must never place or move anything — that guard exists because an eager
    tap during the 260 ms zoom settle used to move the dart in the one mode that
    promises tap never places."""
    open_crosshair_on(ui, "T20", confirm="button")
    drag_board(ui, 4, 3, steps=3)
    ui.wait_for_timeout(400)
    expect(ui.locator("#xh-bed")).to_have_text("T20")
    expect(ui.locator("#darts")).to_contain_text("T20")
    expect(ui.locator("#darts button").filter(has_text="Confirm")).to_have_count(0)


# ── pan / zoom with no edit in progress ─────────────────────────────────────
def test_dragging_with_no_slot_selected_pans_without_touching_a_dart(ui):
    """Default (tap) style: a board drag is a pure camera pan, never an edit."""
    start_x01(ui)
    land_dart(ui, "T20")
    _, before_vb = svg_view(ui)

    drag_board(ui, 70, 50)

    _, after_vb = svg_view(ui)
    assert after_vb != before_vb, "drag did not pan the board"
    expect(ui.locator("#darts")).to_contain_text("T20")


def test_pan_moves_the_camera_with_the_finger_and_keeps_the_zoom(ui):
    """Drag right => the viewBox origin moves LEFT (content follows the finger)."""
    start_x01(ui)
    land_dart(ui, "T20")
    _, (bx, _by, bw, bh) = svg_view(ui)

    drag_board(ui, 80, 0)

    _, (ax, _ay, aw, ah) = svg_view(ui)
    assert ax < bx, "dragging right must decrease the viewBox x origin"
    assert (aw, ah) == (bw, bh), "a pan must not change the zoom level"


def test_deselecting_a_dart_resets_the_camera(ui):
    """Tap style: select zooms in, tapping the same slot again zooms back out."""
    start_x01(ui)
    land_dart(ui, "T20")
    pick_slot(ui, "T20")
    wait_for_camera(ui)
    _, (_x, _y, zw, _zh) = svg_view(ui)
    assert zw < 400.0, "selecting a dart did not zoom in (viewBox width %r)" % zw

    pick_slot(ui, "T20")  # same slot again = deselect
    wait_for_camera(ui)
    _, vb = svg_view(ui)
    assert vb == FULL_BOARD_VB, "deselect did not reset the camera: %r" % (vb,)


def scroll_pos(page):
    """#board-scroll's scroll offsets — the glide camera's actual position."""
    return tuple(page.evaluate(
        "() => { const c = document.getElementById('board-scroll');"
        "        return [c.scrollLeft, c.scrollTop]; }"))


def test_glide_is_no_longer_reachable(ui):
    """Glide's two behaviour tests were retired with it (0.7.14): a native-scroll pan driver whose
    price was Chrome's directional scroll lock. Nothing can select it any more, so nothing can
    exercise it — this pins that it stays gone rather than silently returning as a dead branch."""
    styles = ui.eval_on_selector_all("#set-style option", "els => els.map(e => e.value)")
    assert "glide" not in styles
    ui.evaluate("() => localStorage.setItem('dt_correction_style','glide')")
    ui.reload()
    assert ui.evaluate("() => localStorage.getItem('dt_correction_style')") == "crosshair"
