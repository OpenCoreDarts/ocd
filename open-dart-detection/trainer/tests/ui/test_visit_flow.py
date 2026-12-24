"""The core loop: throw, review, correct, commit. This is the flow that must not
break — everything else in the app is chrome around it.

Standing rule: HTTP endpoints, DOM ids, and user-visible text only — never app
globals or JS source strings. Injection is POST /review/add; the StubMonitor
keeps AUTO=true so the 400 ms poller rev-resyncs the DOM (production-faithful).
"""
import json
import math
from urllib.parse import urlparse

from playwright.sync_api import expect

from calibration.board_geometry import score_parts


def _mm(score: str) -> dict:
    """Board-mm point that score_parts() reads as `score` (same search as unit tests)."""
    for r in (3, 10, 60, 103, 130, 166, 190):
        for deg in range(0, 360, 3):
            x = r * math.cos(math.radians(deg))
            y = r * math.sin(math.radians(deg))
            if score_parts(x, y)[0] == score:
                return {"x": x, "y": y}
    raise AssertionError("no point scores %s" % score)


def _base_url(page) -> str:
    u = urlparse(page.url)
    return "%s://%s" % (u.scheme, u.netloc)


def _post_json(page, path: str, body: dict):
    resp = page.request.post(
        _base_url(page) + path,
        headers={"Content-Type": "application/json"},
        data=json.dumps(body),
    )
    assert resp.ok, "%s failed: %s %s" % (path, resp.status, resp.text())
    return resp


def start_x01(page):
    """Start a 501 game as a throwaway player. Returns once the board is live.

    Real DOM:
      #user-chip → #user-add / #user-add-go
      mode tile "501 · double-out" opens #setup-pane; #setup-start starts
      #board-svg is the live board; visit slots live in #darts
    """
    page.click("#user-chip")
    page.wait_for_selector("#user-pane", state="visible")
    page.fill("#user-add", "chartest")
    page.click("#user-add-go")
    page.click("#user-close")
    page.locator("#modes button").filter(has_text="501").first.click()
    page.wait_for_selector("#setup-pane", state="visible")
    page.click("#setup-start")
    page.wait_for_selector("#board-svg", state="visible", timeout=10_000)
    page.wait_for_function(
        "() => getComputedStyle(document.getElementById('start')).display === 'none'",
        timeout=10_000,
    )


def inject_held_dart(page, score="T20"):
    """Land a dart in the batch-review held buffer via POST /review/add.

    The poller (AUTO=true via StubMonitor) rev-resyncs; wait for #darts text.
    """
    _post_json(page, "/review/add", {"contact_mm": _mm(score)})
    expect(page.locator("#darts")).to_contain_text(score, timeout=5_000)


def select_held_slot(page, score="T20"):
    """Tap the visit slot chip that shows `score` (required before Bounce/Phantom)."""
    slot = page.locator("#darts button").filter(has_text=score).first
    expect(slot).to_be_visible(timeout=5_000)
    slot.click()


def correct_held_dart(page, idx: int, score: str):
    """Move held dart `idx` to a new board-mm via POST /review/correct."""
    _post_json(page, "/review/correct", {"idx": idx, "contact_mm": _mm(score)})
    expect(page.locator("#darts")).to_contain_text(score, timeout=5_000)


def commit_visit(page):
    """Confirm the held visit via the #save button (batch: '✓ Confirm visit')."""
    page.click("#save")


def test_throw_review_correct_commit(ui):
    """throw → held shows T20 → correct to S5 → commit clears held."""
    start_x01(ui)
    inject_held_dart(ui, "T20")
    expect(ui.locator("#darts")).to_contain_text("T20")

    correct_held_dart(ui, 0, "S5")
    expect(ui.locator("#darts")).to_contain_text("S5")
    expect(ui.locator("#darts")).not_to_contain_text("T20")

    commit_visit(ui)
    # After confirm, held is empty — slot chips show suggestion dashes, not S5.
    expect(ui.locator("#darts")).not_to_contain_text("S5", timeout=5_000)


def test_bounce_records_a_miss_with_no_position(ui):
    """Bounce keeps the dart on the card as BO (real dart, no resting position)."""
    start_x01(ui)
    inject_held_dart(ui, "T20")
    select_held_slot(ui, "T20")
    ui.click("#bounce")
    expect(ui.locator("#darts")).to_contain_text("BO", timeout=5_000)


def test_phantom_removes_the_dart(ui):
    """Phantom removes a false positive — opposite of bounce (no MISS on the card)."""
    start_x01(ui)
    inject_held_dart(ui, "T20")
    select_held_slot(ui, "T20")
    ui.click("#phantom")
    expect(ui.locator("#darts")).not_to_contain_text("T20", timeout=5_000)
    expect(ui.locator("#darts")).not_to_contain_text("BO")


def test_repeat_keeps_the_ui_following_the_worker(ui):
    """a 🔁 and the worker keeps scoring, but the tablet freezes.

    confirmAbandonIfPlaying clears MODE, startGame POSTs /game/new (camera gap).
    An in-flight /poll in that gap sees no game; renderView treats it as a
    restart and clears MODE; pollOnce then no-ops forever (LEDs flash, slots
    stay on the opening suggestion). Force that gap, then inject a dart — the
    slot must still update.
    """
    import time

    start_x01(ui)

    # While /game/new is in flight the server has no game. Fake that gap on
    # /poll + /status so renderView takes the "board restarted" path.
    gap_until = {"t": 0.0}

    def on_poll(route):
        if time.time() < gap_until["t"]:
            route.fulfill(json={"event": False, "rev": 99_999})
        else:
            route.continue_()

    def on_status(route):
        if time.time() < gap_until["t"]:
            route.fulfill(json={"rev": 99_999})     # no `state`
        else:
            route.continue_()

    ui.route("**/poll*", on_poll)
    ui.route("**/status", on_status)
    ui.locator("#repeatgame").click()
    gap_until["t"] = time.time() + 1.2
    ui.locator("#abandon-yes").click()
    # page.request bypasses the stub routes — wait until the worker actually
    # has the new game. The stub keeps poisoning the TAB's /poll for 1.2s.
    deadline = time.time() + 10
    while time.time() < deadline:
        r = ui.request.get(_base_url(ui) + "/status")
        if r.ok and (r.json() or {}).get("state"):
            break
        ui.wait_for_timeout(100)
    else:
        raise AssertionError("repeat did not start a new game on the server")
    ui.wait_for_timeout(400)          # one more poisoned poll after the game exists
    ui.unroute("**/poll*")
    ui.unroute("**/status")

    inject_held_dart(ui, "T20")
    expect(ui.locator("#darts")).to_contain_text("T20")


def test_dart_added_names_the_dart_it_added_not_the_new_selection(ui):
    """reviewAdd read the selected slot AFTER awaiting /review/add.

    Pick an empty slot, tap the board, then pick another slot while the request is
    in flight: the confirmation named the newly selected slot's dart (T20) instead
    of the one just added. The slot is captured before the await now.
    """
    start_x01(ui)
    inject_held_dart(ui, "T20")
    slots = ui.locator("#darts button")
    expect(slots).to_have_count(3, timeout=5_000)
    held = []
    ui.route("**/review/add", lambda route: held.append(route))
    slots.nth(2).click()                                   # the empty third slot
    box = ui.locator("#board-svg").bounding_box()
    ui.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)  # the bull
    for _ in range(60):
        if held:
            break
        ui.wait_for_timeout(50)
    assert held, "the board tap never sent /review/add"
    select_held_slot(ui, "T20")                            # change selection mid-flight
    held[0].continue_()
    expect(ui.locator("#msg")).to_contain_text("dart added", timeout=5_000)
    assert "T20" not in ui.locator("#msg").inner_text()
    # The confirmation stays long enough to be read: a poll answering right behind the add used
    # to put the status line ("2 darts") over it within milliseconds (CI, 0.11.44 first push).
    ui.wait_for_timeout(1500)                               # at least one poll re-render
    expect(ui.locator("#msg")).to_contain_text("dart added")
