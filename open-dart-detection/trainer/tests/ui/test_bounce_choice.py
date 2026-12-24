"""💥 Bounce on an EMPTY slot asks which it was: "Hit the board, fell out" (a bounce-out, BO) or "Missed the
board" (POST /review/missed, a plain MISS, M). 💥 on a dart that is on the card stays one tap.
A board that cannot take a missed dart keeps the one-tap bounce-out; one that refuses the route
says so and records nothing in its place.

Standing rule (ui/conftest): HTTP endpoints, DOM ids and user-visible text only.
"""
import json
from pathlib import Path

from playwright.sync_api import expect

from trainer.tests.ui.test_visit_flow import _base_url, inject_held_dart, select_held_slot, start_x01

SHOT = Path(__file__).resolve().parent / "layout-pass"
CHOICE = ("#bounce-hit", "#bounce-missed", "#bounce-cancel")
ROW = ("#bounce", "#phantom", "#missing")


def _held(page):
    return page.request.get(_base_url(page) + "/status").json()["held"]


def _pick_empty_slot(page, idx=1):
    page.locator("#darts button").nth(idx).click()


def _open_choice(page):
    inject_held_dart(page, "T20")
    _pick_empty_slot(page, 1)
    page.click("#bounce")
    for k in CHOICE:
        expect(page.locator(k)).to_be_visible(timeout=5_000)
    for k in ROW:
        expect(page.locator(k)).to_be_hidden()


def test_missed_the_board_from_the_bounce_choice_reads_M_and_counts(ui):
    start_x01(ui)
    _open_choice(ui)
    expect(ui.locator("#msg")).to_contain_text("missed the board?")
    ui.click("#bounce-missed")
    slots = ui.locator("#darts")
    expect(slots).to_contain_text("M", timeout=5_000)
    expect(slots).not_to_contain_text("BO")
    held = _held(ui)
    assert [h["source"] for h in held] == ["manual-add", "missed-board"]
    assert held[1]["bounce"] is False and held[1]["confirmed_mm"] is None
    for k in ROW:                                       # the row is given back
        expect(ui.locator(k)).to_be_visible()
    for k in CHOICE:
        expect(ui.locator(k)).to_be_hidden()
    ui.click("#save")                                   # it is a dart of the visit
    ui.wait_for_function("() => true")
    expect(ui.locator("#darts")).not_to_contain_text("T20", timeout=5_000)
    st = ui.request.get(_base_url(ui) + "/status").json()
    assert st["throw_in_visit"] == 2


def test_hit_the_board_from_the_bounce_choice_is_the_bounce_out(ui):
    start_x01(ui)
    _open_choice(ui)
    ui.click("#bounce-hit")
    expect(ui.locator("#darts")).to_contain_text("BO", timeout=5_000)
    held = _held(ui)
    assert len(held) == 2 and held[1]["bounce"] is True


def test_bounce_on_a_selected_dart_stays_one_tap(ui):
    start_x01(ui)
    inject_held_dart(ui, "T20")
    select_held_slot(ui, "T20")
    ui.click("#bounce")
    expect(ui.locator("#darts")).to_contain_text("BO", timeout=5_000)
    expect(ui.locator("#bounce-hit")).to_be_hidden()
    assert len(_held(ui)) == 1


def test_cancel_gives_the_row_back_and_adds_nothing(ui):
    start_x01(ui)
    _open_choice(ui)
    ui.click("#bounce-cancel")
    for k in ROW:
        expect(ui.locator(k)).to_be_visible()
    expect(ui.locator("#bounce-hit")).to_be_hidden()
    assert len(_held(ui)) == 1


def _strip_review_missed(route):
    resp = route.fetch()
    try:
        body = resp.json()
    except Exception:
        route.fulfill(response=resp)
        return
    if isinstance(body, dict):
        body.pop("review_missed", None)
    route.fulfill(response=resp, body=json.dumps(body))


def test_an_older_board_keeps_the_one_tap_bounce_out(ui):
    """A board before 0.11.43 sends no `review_missed`: 💥 on an empty slot adds the bounce-out at
    once, as it always did — the choice is never offered."""
    ui.route("**/*", _strip_review_missed)
    start_x01(ui)
    inject_held_dart(ui, "T20")
    _pick_empty_slot(ui, 1)
    ui.click("#bounce")
    expect(ui.locator("#darts")).to_contain_text("BO", timeout=5_000)
    expect(ui.locator("#bounce-hit")).to_be_hidden()
    assert len(_held(ui)) == 2


def test_a_board_that_refuses_missed_the_board_says_so_and_adds_nothing(ui):
    """The trainer says it takes the route, but the way to it does not (a bridge that does not
    relay it: 403, or a 404): the player reads why, nothing is recorded in its place (a bounce-out
    would count against detection), and 💥 offers the bounce-out alone from then on."""
    ui.route("**/review/missed", lambda r: r.fulfill(
        status=404, content_type="application/json", body='{"detail":"Not Found"}'))
    start_x01(ui)
    _open_choice(ui)
    ui.click("#bounce-missed")
    expect(ui.locator("#msg")).to_contain_text("nothing was added", timeout=5_000)
    assert len(_held(ui)) == 1
    for k in ROW:
        expect(ui.locator(k)).to_be_visible()
    ui.click("#bounce")                                 # the slot stays picked; no choice any more: one tap, BO
    expect(ui.locator("#darts")).to_contain_text("BO", timeout=5_000)
    expect(ui.locator("#bounce-hit")).to_be_hidden()


def test_the_bounce_choice_fits_its_row_on_every_size(ui):
    """No word leaves its key, in both orientations of the SM-T510
    and the sweep the panel test uses."""
    start_x01(ui)
    _open_choice(ui)
    SHOT.mkdir(exist_ok=True)
    for vp in ({"width": 1280, "height": 800}, {"width": 800, "height": 1280},
               {"width": 1280, "height": 632}, {"width": 800, "height": 1112},
               {"width": 1920, "height": 1200}, {"width": 1200, "height": 1920},
               {"width": 700, "height": 1100}, {"width": 640, "height": 1000}):
        ui.set_viewport_size(vp)
        ui.wait_for_timeout(150)
        bad = ui.evaluate("""() => ['bounce-hit','bounce-missed','bounce-cancel']
          .map(i => document.getElementById(i))
          .filter(b => b.scrollWidth > b.clientWidth + 1 || b.scrollHeight > b.clientHeight + 1)
          .map(b => b.id + ': ' + b.scrollWidth + 'x' + b.scrollHeight + '>' + b.clientWidth + 'x' + b.clientHeight)""")
        assert bad == [], "the choice overflows at %sx%s: %s" % (vp["width"], vp["height"], bad)
        if vp in ({"width": 1280, "height": 800}, {"width": 800, "height": 1280}):
            ui.screenshot(path=str(SHOT / ("bounce-choice-%dx%d.png" % (vp["width"], vp["height"]))))


def test_add_after_a_full_confirm_asks_for_the_pull(ui):
    """Three darts confirmed, the card empty — ➕ Dart never asks to aim a
    dart the board would refuse, and never says to phantom one: the next thing is the pull."""
    start_x01(ui)
    for s in ("T20", "S5", "S1"):
        inject_held_dart(ui, s)
    held = _held(ui)
    assert len(held) == 3, held
    ui.click("#save")
    for _ in range(50):                                 # the commit lands dart by dart
        st = ui.request.get(_base_url(ui) + "/status").json()
        if st["throw_in_visit"] == 3:
            break
        ui.wait_for_timeout(100)
    assert st["throw_in_visit"] == 3 and st["held"] == []
    ui.wait_for_timeout(500)                            # the tab's poll has the committed visit
    ui.locator("#darts button").nth(2).click()
    ui.click("#missing")
    expect(ui.locator("#msg")).to_contain_text("pull the darts", timeout=5_000)
    expect(ui.locator("#msg")).not_to_contain_text("phantom")
