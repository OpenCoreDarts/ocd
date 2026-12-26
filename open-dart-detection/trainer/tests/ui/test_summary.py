"""Post-game recap: names the mode/variant that was played, Share next to Feedback.

Standing rule: HTTP, DOM ids, user-visible text only — never app globals.
"""
import json
import math
from urllib.parse import urlparse

import pytest
from playwright.sync_api import expect

from calibration.board_geometry import score_parts


def _base(page):
    u = urlparse(page.url)
    return "%s://%s" % (u.scheme, u.netloc)


def _mm(score):
    for r in (3, 10, 60, 103, 130, 166, 190):
        for deg in range(0, 360, 3):
            x = r * math.cos(math.radians(deg))
            y = r * math.sin(math.radians(deg))
            if score_parts(x, y)[0] == score:
                return {"x": x, "y": y}
    raise AssertionError("no point scores %s" % score)


def _post(page, path, body=None):
    r = page.request.post(
        _base(page) + path,
        headers={"Content-Type": "application/json"},
        data=json.dumps(body or {}),
    )
    assert r.ok, "%s failed: %s %s" % (path, r.status, r.text())
    return r


def _open_recap(page):
    page.reload(wait_until="domcontentloaded")
    page.wait_for_function(
        "() => getComputedStyle(document.getElementById('start')).display === 'none'",
        timeout=10_000)
    results = page.locator("#results")
    expect(results).to_be_visible(timeout=10_000)
    results.click()
    expect(page.locator("#summary-pane")).to_be_visible(timeout=10_000)


def _finish_count_up(page):
    _post(page, "/game/new", {"mode": "count_up", "player": "ann",
                              "config": {"players": ["ann"], "rounds": 1}})
    for _ in range(3):
        _post(page, "/review/add", {"contact_mm": {"x": 0.0, "y": 103.0}})
    _post(page, "/visit/commit", {})
    page.reload(wait_until="domcontentloaded")
    page.wait_for_function(
        "() => getComputedStyle(document.getElementById('start')).display === 'none'",
        timeout=10_000)
    expect(page.locator("#results")).to_be_visible(timeout=10_000)


def test_game_over_status_names_the_mode_and_offers_share_on_the_live_board(ui):
    """OVER keeps the live board. Mode + Share live on THAT screen, next to Feedback."""
    _finish_count_up(ui)
    expect(ui.locator("#board-svg")).to_be_visible()
    expect(ui.locator("#summary-pane")).to_be_hidden()
    expect(ui.locator("#msg")).to_contain_text("Count-Up")
    expect(ui.locator("#share")).to_be_visible()
    expect(ui.locator("#fb")).to_be_visible()
    assert ui.locator("#share").evaluate(
        "el => el.compareDocumentPosition(document.getElementById('fb'))") & 0x04, \
        "Share must sit next to Feedback on the OVER chrome"


def test_recap_names_count_up_and_offers_share(ui):
    _finish_count_up(ui)
    ui.locator("#results").click()
    expect(ui.locator("#summary-pane")).to_be_visible(timeout=10_000)
    expect(ui.locator("#summary-mode")).to_contain_text("Count-Up")
    expect(ui.locator("#summary-mode")).to_contain_text("1 round")
    share = ui.locator("#summary-share")
    fb = ui.locator("#summary-fb")
    expect(share).to_be_visible()
    expect(fb).to_be_visible()
    expect(share).to_contain_text("Share")
    # 💬 is a head icon beside ✕; Share is a quiet key in the bar under the work.
    assert fb.evaluate("el => !!el.closest('.su-head')"), "💬 sits in the head row"
    assert share.evaluate("el => !!el.closest('.su-bar')"), "Share is in the bar under the work"


def test_a_saved_recap_is_named_after_the_game_the_player_and_the_time(ui):
    """Every recap of a mode used to be saved as the same `ocd-<mode>.png`."""
    import re
    _finish_count_up(ui)
    ui.locator("#results").click()
    expect(ui.locator("#summary-pane")).to_be_visible(timeout=10_000)
    # No share sheet in this browser, so Share saves the picture.
    assert ui.evaluate("() => !navigator.share")
    with ui.expect_download(timeout=20_000) as dl:
        ui.locator("#summary-share").click()
    name = dl.value.suggested_filename
    assert re.fullmatch(r"ocd-count-up-[a-z0-9-]*ann-\d{8}-\d{6}\.png", name), name


def test_recap_names_the_x01_start_and_out(ui):
    """A 170 straight-out game must not be labelled as the 501 double-out tile."""
    _post(ui, "/game/new", {"mode": "x01", "player": "ann",
                            "config": {"players": ["ann"], "start": 170, "double_out": False}})
    for score in ("T20", "T20", "BULL"):
        _post(ui, "/review/add", {"contact_mm": _mm(score)})
    _post(ui, "/visit/commit", {})
    _open_recap(ui)
    expect(ui.locator("#summary-mode")).to_contain_text("170")
    expect(ui.locator("#summary-mode")).to_contain_text("straight-out")
    expect(ui.locator("#summary-mode")).not_to_contain_text("501")
    expect(ui.locator("#summary-mode")).not_to_contain_text("double-out")


def test_hidden_actually_hides_the_recap_block(ui):
    """`.summary-recap-layout{display:flex}` sits in a <style> AFTER the generated Tailwind
    sheet, at the SAME specificity as `.hidden{display:none}` — so it won the cascade and
    `#summary-recap` was never hidden. The fallback path ("stats unavailable") hides the
    recap and leaves its nodes alone, so the PREVIOUS game's recap stayed painted under the
    fallback: a 501 match's game-over screen was full of the earlier ATW run's
    numbers. Same class of bug as `#controls #objective` — see the note in index.html.

    Standing rule: an element that carries `hidden` must compute to display:none.
    """
    ui.evaluate("""() => {
      const el = document.getElementById('summary-recap');
      el.classList.add('hidden');
      document.getElementById('summary-pane').classList.remove('hidden');
    }""")
    assert ui.evaluate(
        "() => getComputedStyle(document.getElementById('summary-recap')).display") == "none"


def _region_colours(path, box):
    from PIL import Image
    im = Image.open(path).convert("RGB")
    w, h = im.size
    crop = im.crop((int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)))
    colours = crop.resize((96, 96)).getcolors(96 * 96)
    assert colours is not None
    return len(colours)


def test_a_shared_game_over_picture_shows_the_score_panel_not_a_blank_half(ui):
    """The share. The picture was a
    PNG of the bare board drawing with the whole score panel blank: the capture copied a fixed
    list of ~35 CSS properties, and the panel (grid areas) and the dart marks (SVG fill/stroke)
    need ones it never copied."""
    _finish_count_up(ui)
    with ui.expect_download(timeout=20_000) as dl:
        ui.locator("#share").click()
    p = dl.value.path()
    from PIL import Image
    w, h = Image.open(p).size
    landscape = w > h
    panel = (0.66, 0.05, 0.98, 0.95) if landscape else (0.05, 0.66, 0.95, 0.98)
    assert _region_colours(p, panel) > 12, "the score panel came out blank"


def test_a_shared_picture_is_set_in_the_faces_of_the_page(ui, tmp_path):
    """The picture is a document of its own and may load nothing, so the faces travel inside it.
    Without them the score, the board's numbers and the small lines come out in a system font."""
    from PIL import Image, ImageChops
    _finish_count_up(ui)
    ui.evaluate("() => document.fonts.ready")
    ui.wait_for_timeout(400)
    boxes = {s: ui.locator(s).first.bounding_box() for s in ("#gscore", "#numbers")}
    seen = tmp_path / "seen.png"
    ui.screenshot(path=str(seen))
    with ui.expect_download(timeout=20_000) as dl:
        ui.locator("#share").click()
    page, shared = Image.open(seen).convert("L"), Image.open(dl.value.path()).convert("L")
    assert page.size == shared.size
    for what, b in boxes.items():
        assert b, what
        at = (int(b["x"]), int(b["y"]), int(b["x"] + b["width"]), int(b["y"] + b["height"]))
        off = ImageChops.difference(page.crop(at), shared.crop(at)).histogram()
        ink = sum(page.crop(at).histogram()[110:])
        assert sum(off[70:]) < 0.12 * ink, (what, sum(off[70:]), ink)


def _finish_x01(page):
    _post(page, "/game/new", {"mode": "x01", "player": "ann",
                              "config": {"players": ["ann"], "start": 170, "double_out": True}})
    for score in ("T20", "T20", "BULL"):
        _post(page, "/review/add", {"contact_mm": _mm(score)})
    _post(page, "/visit/commit", {})


def _with_diagnosis(page, diagnosis):
    """Serve the board's own recap with `diagnosis` set INLINE on every player's block and no
    `diagnosis_pending`: what a board from before answers, which the page still shows."""
    def handle(route):
        resp = route.fetch()
        body = resp.json()
        for blk in (body.get("by_player") or {}).values():
            blk["diagnosis"] = diagnosis
            blk.pop("diagnosis_pending", None)
        route.fulfill(response=resp, json=body)
    page.route("**/stats/run/**", handle)


def test_the_result_shows_before_its_diagnosis_then_the_line_fills_in(ui):
    """The result does not wait for the diagnosis (200 games' darts, most of a
    second on a Pi). Its place shows a quiet "…", then the board's line and its practice key."""
    _finish_x01(ui)
    held, asked = [], []
    ui.on("request", lambda r: asked.append(r.url) if "/stats/run/" in r.url else None)
    ui.route("**/stats/diagnosis/**", lambda route: held.append(route))
    _open_recap(ui)
    expect(ui.locator("#summary-hero")).to_contain_text("3-dart avg")
    box = ui.locator("#summary-diagnosis")
    expect(box).to_be_visible()
    expect(box).to_have_text("…")
    expect(ui.locator("#summary-drill")).to_be_hidden()
    assert asked and all("diagnosis=later" in u for u in asked), asked
    for _ in range(50):                                 # the handler runs while Playwright waits
        if held:
            break
        ui.wait_for_timeout(100)
    assert held, "the page never asked for the diagnosis"
    held[0].fulfill(json={"run_id": "x", "by_player": {"ann": _WEAK}})
    expect(box).to_have_text(_WEAK["text"])
    expect(ui.locator("#summary-drill")).to_have_text("Practise D16")
    expect(ui.locator("#summary-fallback")).to_be_hidden()


@pytest.mark.parametrize("how", ["500", "abort"])
def test_a_failing_diagnosis_call_leaves_no_line_and_no_error(ui, how):
    """The line simply stays out; the result stays as it is."""
    _finish_x01(ui)
    asked = []

    def fail(route):
        asked.append(route.request.url)
        route.fulfill(status=500, body="boom") if how == "500" else route.abort()
    ui.route("**/stats/diagnosis/**", fail)
    _open_recap(ui)
    expect(ui.locator("#summary-hero")).to_contain_text("3-dart avg")
    box = ui.locator("#summary-diagnosis")
    expect(box).to_be_hidden()
    assert asked, "the page never asked for the diagnosis"
    # nothing said about it anywhere: not in the status line either
    for word in ("server error", "network", "retry"):
        expect(ui.locator("#msg")).not_to_contain_text(word)
    expect(box).to_have_text("")
    expect(ui.locator("#summary-drill")).to_be_hidden()
    expect(ui.locator("#summary-fallback")).to_be_hidden()
    expect(ui.locator("#summary-recap")).to_be_visible()


def test_the_board_fills_in_its_own_diagnosis_after_the_result(ui):
    """Unmocked: the board answers the result with the line pending and the diagnosis route
    answers it (no evidence after one game, so no line and no placeholder left behind)."""
    _finish_x01(ui)
    with ui.expect_response(lambda r: "/stats/diagnosis/" in r.url, timeout=10_000) as resp:
        _open_recap(ui)
    assert resp.value.ok and resp.value.json()["by_player"] == {"ann": None}
    expect(ui.locator("#summary-hero")).to_contain_text("3-dart avg")
    expect(ui.locator("#summary-diagnosis")).to_be_hidden()
    expect(ui.locator("#summary-diagnosis")).to_have_text("")


def test_an_x01_result_shows_the_diagnosis_line_the_board_sends(ui):
    """One line under the tiles, in the server's words, with its dart count."""
    line = "D16: 2 of 31 darts over 9 games. Other doubles: 30 of 88."
    _finish_x01(ui)
    _with_diagnosis(ui, {"kind": "weak_double", "text": line})
    _open_recap(ui)
    box = ui.locator("#summary-diagnosis")
    expect(box).to_be_visible()
    expect(box).to_have_text(line)
    # under the tiles, above the board card
    assert box.evaluate("el => el.previousElementSibling.id") == "summary-companions"


def test_without_evidence_the_result_shows_no_diagnosis_line(ui):
    """No line is the default. One finished game is no evidence, and the board
    sends none."""
    _finish_x01(ui)
    seen = []
    ui.on("response", lambda r: seen.append(r.json()) if "/stats/run/" in r.url and r.ok else None)
    _open_recap(ui)
    expect(ui.locator("#summary-hero")).to_contain_text("3-dart avg")
    expect(ui.locator("#summary-diagnosis")).to_be_hidden()
    assert ui.locator("#summary-diagnosis").inner_text() == ""
    assert seen and all(b["diagnosis"] is None for r in seen for b in r["by_player"].values())


_WEAK = {"kind": "weak_double", "text": "D16: 2 of 31 darts over 9 games. Other doubles: 30 of 88.",
         "drill": {"mode": "checkout_routes", "label": "Practise D16",
                   "config": {"routes": "D16,D16,D16", "rounds": 10}}}


def test_the_practice_button_opens_the_drills_setup_for_that_player(ui):
    """Under the line, one button in the board's words. It opens the drill's own
    setup screen with the target set, for the player the line is about."""
    _finish_x01(ui)
    _with_diagnosis(ui, _WEAK)
    _open_recap(ui)
    btn = ui.locator("#summary-drill")
    expect(btn).to_be_visible()
    expect(btn).to_have_text("Practise D16")
    assert btn.evaluate("el => el.previousElementSibling.id") == "summary-diagnosis"
    assert btn.bounding_box()["height"] >= 44
    # the tablet's home player is someone else: the drill is still the line's player's
    ui.evaluate("() => { document.getElementById('name').value = 'zed' }")
    btn.click()
    expect(ui.locator("#setup-pane")).to_be_visible()
    expect(ui.locator("#summary-pane")).to_be_hidden()
    expect(ui.locator("#setup-title")).to_contain_text("Checkout Routes")
    assert ui.locator("#slot-0").input_value() == "ann"       # as the roster spells it
    expect(ui.get_by_role("textbox", name="Own routes (optional)")).to_have_value("D16,D16,D16")
    expect(ui.get_by_role("status", name="Rounds")).to_have_text("10")


def test_cancel_in_the_drills_setup_returns_to_the_result(ui):
    """Cancel in the drill's setup returns to the result. Escape does
    the same."""
    _finish_x01(ui)
    _with_diagnosis(ui, _WEAK)
    _open_recap(ui)
    ui.locator("#summary-drill").click()
    expect(ui.locator("#setup-pane")).to_be_visible()
    ui.locator("#setup-cancel").click()
    expect(ui.locator("#setup-pane")).to_be_hidden()
    expect(ui.locator("#summary-pane")).to_be_visible()
    ui.locator("#summary-drill").click()
    expect(ui.locator("#setup-pane")).to_be_visible()
    ui.keyboard.press("Escape")
    expect(ui.locator("#setup-pane")).to_be_hidden()
    expect(ui.locator("#summary-pane")).to_be_visible()
    ui.locator("#summary-close").click()
    expect(ui.locator("#summary-pane")).to_be_hidden()


def test_start_in_the_drills_setup_starts_that_drill_and_keeps_the_tablets_own_routes(ui):
    """Start plays the drill (an existing mode, its existing config) and leaves the routes
    this tablet remembers for Checkout Routes alone."""
    _finish_x01(ui)
    _with_diagnosis(ui, _WEAK)
    _open_recap(ui)
    ui.evaluate("() => { localStorage.setItem('dt_routes', 'D20,D10,D5'); localStorage.setItem('dt_route_rounds', '3') }")
    ui.locator("#summary-drill").click()
    with ui.expect_request(lambda r: r.url.endswith("/game/new") and r.method == "POST") as started:
        ui.locator("#setup-start").click()
    sent = started.value.post_data_json
    assert sent["mode"] == "checkout_routes" and sent["player"] == "ann"
    assert sent["config"]["routes"] == [[16, 16, 16]] and sent["config"]["rounds"] == 10
    expect(ui.locator("#setup-pane")).to_be_hidden()
    expect(ui.locator("#summary-pane")).to_be_hidden()
    assert ui.evaluate("() => [localStorage.getItem('dt_routes'), localStorage.getItem('dt_route_rounds')]") \
        == ["D20,D10,D5", "3"]
    st = ui.request.get(_base(ui) + "/status").json()
    assert st["state"]["game"] == "checkout_routes" and st["state"]["target"] == 16


def test_a_line_without_a_drill_has_no_practice_button(ui):
    """No button is the default. A route line names no drill, and no line has none."""
    _finish_x01(ui)
    _with_diagnosis(ui, {"kind": "route", "drill": None,
                         "text": "119: you went for the 20s, 6 of 7 times. A single 20 leaves no "
                                 "finish, the board's 19 does."})
    _open_recap(ui)
    expect(ui.locator("#summary-diagnosis")).to_be_visible()
    expect(ui.locator("#summary-drill")).to_be_hidden()
    assert ui.locator("#summary-drill").inner_text() == ""


# --- the Targets block on a drill's result ----------------------------------

_TARGETS = {
    "key": "bobs_27", "games": 12,
    "caption": "Weakest first, from your last 12 games of this drill, this one included.",
    "rows": [
        {"target": "D8", "hit": {"v": "0%", "sub": "0/36", "tone": None},
         "miss": {"v": "12.5 mm", "sub": "1000 measured", "tone": None},
         "go": {"v": "in 33% · out 33% · wrong 34%", "sub": "of 1000 · wrong mostly 16", "tone": None}},
        {"target": "D5", "hit": {"v": "8%", "sub": "3/36", "tone": None},
         "miss": {"v": None, "sub": "9 measured", "tone": None},
         "go": {"v": None, "sub": "of 9", "tone": None}},
        {"target": "D16", "hit": {"v": "11%", "sub": "4/36", "tone": None},
         "miss": {"v": "6.0 mm", "sub": "30 measured", "tone": None},
         "go": {"v": "in 20% · out 70% · wrong 10%", "sub": "of 30", "tone": None}},
    ],
}


def _finish_bobs_27(page, player="ann"):
    """A finished Bob's 27 through the real game: every dart 3 mm outside its double, so the
    score is gone after D5 (15 darts, three at each double)."""
    from calibration.board_model import DOUBLE_OUTER_MM, SECTOR_ORDER
    _post(page, "/game/new", {"mode": "bobs_27", "player": player, "config": {"players": [player]}})
    for number in (1, 2, 3, 4, 5):
        a = math.radians(90.0 - 18.0 * SECTOR_ORDER.index(number))
        pt = {"x": (DOUBLE_OUTER_MM + 3.0) * math.cos(a), "y": (DOUBLE_OUTER_MM + 3.0) * math.sin(a)}
        for _ in range(3):
            _post(page, "/review/add", {"contact_mm": pt})
        _post(page, "/visit/commit", {})
        _post(page, "/visit/new", {})


def _with_targets(page, targets):
    def handle(route):
        resp = route.fetch()
        body = resp.json()
        for blk in (body.get("by_player") or {}).values():
            blk["targets"] = targets
        route.fulfill(response=resp, json=body)
    page.route("**/stats/run/**", handle)


def test_a_drill_result_shows_its_weakest_targets_with_their_counts(ui):
    """Under the tiles, the board's rows in the board's order, every figure with the count
    under it, a dash where the darts do not carry a figure."""
    _finish_bobs_27(ui)
    _with_targets(ui, _TARGETS)
    _open_recap(ui)
    box = ui.locator("#summary-targets")
    expect(box).to_be_visible()
    rows = box.locator("[data-target]")
    assert [r.get_attribute("data-target") for r in rows.all()] == ["D8", "D5", "D16"]
    expect(rows.nth(0)).to_contain_text("0%")
    expect(rows.nth(0)).to_contain_text("0/36")
    expect(rows.nth(0)).to_contain_text("12.5 mm")
    expect(rows.nth(0)).to_contain_text("wrong mostly 16")
    expect(rows.nth(1)).to_contain_text("9 measured")
    expect(rows.nth(1)).not_to_contain_text("mm")
    expect(box).to_contain_text("from your last 12 games of this drill")
    expect(ui.locator("#summary-targets-all")).to_have_text("See all targets")


def test_a_drill_result_without_enough_darts_shows_no_targets_block(ui):
    """Nothing is the default. One game of three darts a double carries no hit rate, the
    board sends no block, and an X01 result never has one."""
    _finish_bobs_27(ui)
    seen = []
    ui.on("response", lambda r: seen.append(r.json()) if "/stats/run/" in r.url and r.ok else None)
    _open_recap(ui)
    expect(ui.locator("#summary-hero")).to_be_visible()
    expect(ui.locator("#summary-targets")).to_be_hidden()
    assert ui.locator("#summary-targets-rows").inner_text() == ""
    assert seen and all(b["targets"] is None for r in seen for b in r["by_player"].values())


def test_see_all_targets_opens_the_stats_card_of_that_drill_and_every_way_out_returns(ui):
    """,,: Stats opens on this player and this drill with the Targets card
    in view; ✕, Escape and the back key each return to the result."""
    _finish_count_up(ui)                      # another mode with games, so the drill is a choice
    _finish_bobs_27(ui)
    _with_targets(ui, _TARGETS)
    _open_recap(ui)
    for leave in (lambda: ui.locator("#stats-close").click(),
                  lambda: ui.keyboard.press("Escape"),
                  lambda: ui.go_back()):
        ui.locator("#summary-targets-all").click()
        expect(ui.locator("#stats-pane")).to_be_visible()
        expect(ui.locator("#summary-pane")).to_be_hidden()
        expect(ui.locator("#stats-mode-sel")).to_have_value("bobs_27")
        expect(ui.locator("#stats-player-sel")).to_have_value("ann")
        expect(ui.locator("#stats-sec-targets")).to_be_in_viewport()
        leave()
        expect(ui.locator("#stats-pane")).to_be_hidden()
        expect(ui.locator("#summary-pane")).to_be_visible()
        expect(ui.locator("#summary-targets")).to_be_visible()
    ui.locator("#summary-close").click()
    expect(ui.locator("#summary-pane")).to_be_hidden()


@pytest.mark.parametrize("size", [(800, 1280), (1280, 800)])
def test_the_targets_block_fits_the_result_upright_and_on_its_side(ui, size):
    """The longest cells the board can send, no sideways scroll, nothing cut off."""
    _finish_bobs_27(ui)
    _with_targets(ui, _TARGETS)
    ui.set_viewport_size({"width": size[0], "height": size[1]})
    _open_recap(ui)
    box = ui.locator("#summary-targets")
    expect(box).to_be_visible()
    assert ui.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    assert box.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
    for span in box.locator("[data-target=D8] > span").all():
        assert span.evaluate("e => e.scrollWidth <= e.clientWidth + 1"), span.inner_text()


def _match_visit(page, scores):
    """Type a visit in and pull it — the board's own order."""
    for s in scores:
        _post(page, "/review/add", {"contact_mm": _mm(s)})
    _post(page, "/visit/new", {})


def _finish_match501(page):
    """A one-leg local match: the recap carries the match table for both players."""
    _post(page, "/game/new", {"mode": "match501", "player": "ann", "config": {
        "players": ["ann", "bob"], "legs": 1, "ranked": False, "starter_mode": "off"}})
    miss = ["S1", "S1", "S1"]
    for _ in range(2):
        _match_visit(page, ["T20", "T20", "T20"])
        _match_visit(page, miss)
    _match_visit(page, ["T20", "T19", "D12"])


def test_with_the_match_table_this_game_shows_the_average_only(ui):
    """Each leg is listed once: the match table has the legs, THIS GAME has the average."""
    _finish_match501(ui)
    _open_recap(ui)
    match = ui.locator("#summary-match")
    expect(match).to_be_visible()
    expect(match).to_contain_text("Leg 1")
    hero = ui.locator("#summary-hero")
    this_game = hero.locator(":scope > div").nth(0)
    usual = hero.locator(":scope > div").nth(1)
    expect(this_game).to_contain_text("This game")
    expect(this_game).to_contain_text("3-dart avg")
    expect(this_game).not_to_contain_text("Leg 1")
    expect(this_game).not_to_contain_text("won in")
    expect(this_game).not_to_contain_text("lost")
    expect(usual).to_contain_text("Your usual")
    tabs = ui.locator("#summary-tabs button")
    expect(tabs).to_have_count(2)
    first = tabs.nth(0).inner_text()
    second = tabs.nth(1).inner_text()
    assert " · " in first and " · " in second, (first, second)
    tabs.nth(0).click()
    expect(this_game.locator(".sum-fig")).to_contain_text(first.split(" · ", 1)[1])
    tabs.nth(1).click()
    expect(this_game.locator(".sum-fig")).to_contain_text(second.split(" · ", 1)[1])
    expect(this_game).not_to_contain_text("Leg 1")
    expect(usual).to_contain_text("Your usual")


def test_without_a_match_table_this_game_keeps_its_finish_line(ui):
    """A solo game has no match table, so THIS GAME still says how the finish went."""
    _finish_x01(ui)
    _open_recap(ui)
    expect(ui.locator("#summary-match")).to_be_hidden()
    hero = ui.locator("#summary-hero")
    this_game = hero.locator(":scope > div").nth(0)
    expect(this_game).to_contain_text("3-dart avg")
    expect(this_game).to_contain_text("3 darts")
    expect(hero.locator(":scope > div").nth(1)).to_contain_text("Your usual")
