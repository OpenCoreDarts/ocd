"""The player stats view: pickers, chips, sections — driven through the real UI.

Standing rule for this suite: HTTP, DOM ids and user-visible text only. Never
assert on app globals or JS source strings.
"""
import json
from urllib.parse import urlparse

import pytest
from playwright.sync_api import expect


def _base(page) -> str:
    u = urlparse(page.url)
    return "%s://%s" % (u.scheme, u.netloc)


def _seed_count_up_game(page, player="ann"):
    """A finished Count-Up game so the player has one complete unit."""
    base = _base(page)
    r = page.request.post(base + "/game/new", headers={"Content-Type": "application/json"},
                          data=json.dumps({"mode": "count_up", "player": player,
                                           "config": {"players": [player], "rounds": 1}}))
    assert r.ok, "game/new failed: %s %s" % (r.status, r.text())
    for _ in range(3):
        # ReviewAddReq is {contact_mm: Pt, idx: int | None} — trainer/schemas.py:98
        a = page.request.post(base + "/review/add", headers={"Content-Type": "application/json"},
                              data=json.dumps({"contact_mm": {"x": 0.0, "y": 103.0}}))
        assert a.ok, "review/add failed: %s %s" % (a.status, a.text())
    c = page.request.post(base + "/visit/commit", headers={"Content-Type": "application/json"},
                          data=json.dumps({}))
    assert c.ok, "visit/commit failed: %s %s" % (c.status, c.text())


def test_player_view_shows_the_mode_and_window_pickers(ui):
    _seed_count_up_game(ui)
    ui.click("#show-stats")
    expect(ui.locator("#stats-pane")).to_be_visible()
    ui.select_option("#stats-player-sel", "ann")
    expect(ui.locator("#stats-mode-sel")).to_be_visible()
    expect(ui.locator("#stats-win-10")).to_be_visible()
    expect(ui.locator("#stats-win-5")).to_be_visible()
    expect(ui.locator("#stats-win-100")).to_be_visible()


def test_changing_the_window_reloads_the_view(ui):
    _seed_count_up_game(ui)
    ui.click("#show-stats")
    ui.select_option("#stats-player-sel", "ann")
    ui.click("#stats-win-5")
    expect(ui.locator("#stats-window-note")).to_contain_text("5")


def test_sections_render_with_a_chip_per_section(ui):
    _seed_count_up_game(ui)
    ui.click("#show-stats")
    ui.select_option("#stats-player-sel", "ann")
    expect(ui.locator("#stats-sec-summary")).to_be_visible()
    chips = ui.locator("#stats-chips button")
    expect(chips).to_have_count(3)          # Summary · Scoring · Accuracy for count_up


def test_a_player_with_no_finished_games_gets_a_plain_empty_state(ui):
    base = _base(ui)
    r = ui.request.post(base + "/game/new", headers={"Content-Type": "application/json"},
                        data=json.dumps({"mode": "count_up", "player": "zoe",
                                         "config": {"players": ["zoe"], "rounds": 1}}))
    assert r.ok
    ui.click("#show-stats")
    ui.select_option("#stats-player-sel", "zoe")
    expect(ui.locator("#stats-body")).to_contain_text("no finished games yet")


def test_the_reconciliation_note_is_shown_when_units_were_excluded(ui):
    _seed_count_up_game(ui)
    # start a second game and leave it open -> one incomplete unit
    # (even with zero throws: an in-flight games-kind unit still counts)
    base = _base(ui)
    ui.request.post(base + "/game/new", headers={"Content-Type": "application/json"},
                    data=json.dumps({"mode": "count_up", "player": "ann",
                                     "config": {"players": ["ann"], "rounds": 1}}))
    ui.click("#show-stats")
    ui.select_option("#stats-player-sel", "ann")
    expect(ui.locator("#stats-window-note")).to_contain_text("unfinished")


def test_a_time_range_is_asked_for_and_named(ui):
    """Week / Month / Year beside the counts; the page asks the board for the period and the
    one before, and the line under the switch names both sides."""
    _seed_count_up_game(ui)
    ui.click("#show-stats")
    ui.select_option("#stats-player-sel", "ann")
    for key in ("week", "month", "year"):
        expect(ui.locator("#stats-win-" + key)).to_be_visible()
    with ui.expect_request(lambda r: "/stats/player" in r.url and "since=" in r.url) as asked:
        ui.click("#stats-win-month")
    url = asked.value.url
    assert "prev_since=" in url and "window=" not in url
    expect(ui.locator("#stats-window-note")).to_contain_text("this month: 1 game")
    expect(ui.locator("#stats-window-note")).to_contain_text("last month: 0 games")
    # one choice for the whole page: a count takes over again
    with ui.expect_request(lambda r: "/stats/player" in r.url and "window=5" in r.url):
        ui.click("#stats-win-5")
    expect(ui.locator("#stats-window-note")).to_contain_text("window 5")


def test_the_time_range_is_remembered(ui):
    _seed_count_up_game(ui)
    ui.click("#show-stats")
    ui.select_option("#stats-player-sel", "ann")
    ui.click("#stats-win-year")
    expect(ui.locator("#stats-window-note")).to_contain_text("this year")
    assert ui.evaluate("localStorage.getItem('dt_stats_win')") == "year"
    ui.click("#stats-close")                    # leaving the page resets its view; the choice stays
    ui.click("#show-stats")
    ui.select_option("#stats-player-sel", "ann")
    expect(ui.locator("#stats-window-note")).to_contain_text("this year")


def _seed_count_up_at(page, centre, rounds, player="lefty", visit=None):
    """A finished Count-Up game: every dart near `centre` (board mm), or, with `visit`, the
    three darts of every visit at those three points."""
    base = _base(page)
    r = page.request.post(base + "/game/new", headers={"Content-Type": "application/json"},
                          data=json.dumps({"mode": "count_up", "player": player,
                                           "config": {"players": [player], "rounds": rounds}}))
    assert r.ok, "game/new failed: %s %s" % (r.status, r.text())
    jitter = ((0, 0), (4, -3), (-3, 4))
    for rnd in range(rounds):
        if rnd:                                             # pull the darts before the next visit
            n = page.request.post(base + "/visit/new", headers={"Content-Type": "application/json"},
                                  data=json.dumps({}))
            assert n.ok, "visit/new failed: %s %s" % (n.status, n.text())
        for i, (dx, dy) in enumerate(jitter):
            cx, cy = visit[i] if visit else centre
            a = page.request.post(base + "/review/add", headers={"Content-Type": "application/json"},
                                  data=json.dumps({"contact_mm": {"x": cx + dx, "y": cy + dy}}))
            assert a.ok, "review/add failed: %s %s" % (a.status, a.text())
        c = page.request.post(base + "/visit/commit", headers={"Content-Type": "application/json"},
                              data=json.dumps({}))
        assert c.ok, "visit/commit failed: %s %s" % (c.status, c.text())


def test_the_treble_tile_names_the_treble_the_darts_were_thrown_at(ui):
    """The treble a player scores at is read from where the darts landed — a
    player at T19 is never shown a Treble 20 rate."""
    _seed_count_up_at(ui, (-31.8, -98.0), rounds=10)       # the T19 treble centre
    ui.click("#show-stats")
    ui.select_option("#stats-player-sel", "lefty")
    summary = ui.locator("#stats-sec-summary")
    expect(summary).to_contain_text("Treble 19")
    expect(summary).not_to_contain_text("Treble 20")


def test_too_few_darts_say_the_aim_is_not_clear(ui):
    _seed_count_up_game(ui)                                 # three darts
    ui.click("#show-stats")
    ui.select_option("#stats-player-sel", "ann")
    expect(ui.locator("#stats-sec-summary")).to_contain_text("aim not clear yet")
    expect(ui.locator("#stats-sec-summary")).not_to_contain_text("Treble 20")


def test_two_home_trebles_get_a_tile_each(ui):
    """T20 with T19 when the 20 is blocked — within the same visit."""
    t20, t19 = (0.0, 103.0), (-31.8, -98.0)
    _seed_count_up_at(ui, t20, rounds=10, player="switcher", visit=(t20, t20, t19))
    ui.click("#show-stats")
    ui.select_option("#stats-player-sel", "switcher")
    summary = ui.locator("#stats-sec-summary")
    expect(summary).to_contain_text("Treble 20")
    expect(summary).to_contain_text("Treble 19")


def _seed_bobs_27_all_missed(page, player="ann"):
    """A finished Bob's 27 through the real game: every dart 3 mm outside its double, so the
    score is gone after D5 (15 darts)."""
    import math
    from calibration.board_model import DOUBLE_OUTER_MM, SECTOR_ORDER
    base = _base(page)
    hdr = {"Content-Type": "application/json"}
    r = page.request.post(base + "/game/new", headers=hdr,
                          data=json.dumps({"mode": "bobs_27", "player": player, "config": {"players": [player]}}))
    assert r.ok, "game/new failed: %s %s" % (r.status, r.text())
    for number in (1, 2, 3, 4, 5):
        a = math.radians(90.0 - 18.0 * SECTOR_ORDER.index(number))
        pt = {"x": (DOUBLE_OUTER_MM + 3.0) * math.cos(a), "y": (DOUBLE_OUTER_MM + 3.0) * math.sin(a)}
        for _ in range(3):
            add = page.request.post(base + "/review/add", headers=hdr, data=json.dumps({"contact_mm": pt}))
            assert add.ok, "review/add failed: %s %s" % (add.status, add.text())
        c = page.request.post(base + "/visit/commit", headers=hdr, data=json.dumps({}))
        assert c.ok, "visit/commit failed: %s %s" % (c.status, c.text())
        page.request.post(base + "/visit/new", headers=hdr, data=json.dumps({}))   # the darts are pulled


def test_a_target_drill_shows_its_targets_card_with_counts_and_dashes(ui):
    """Every figure with its count; too few darts is a dash, never a 0."""
    _seed_bobs_27_all_missed(ui)
    ui.click("#show-stats")
    ui.select_option("#stats-player-sel", "ann")
    card = ui.locator("#stats-sec-targets")
    expect(card).to_be_visible()
    heads = card.locator("[data-table=wide] > div").first.locator("span")
    assert [h.inner_text() for h in heads.all()] == [
        "Target", "Darts", "Hit %", "vs before", "Miss", "vs before", "Misses go"]
    everything = card.locator("[data-row=All]")
    expect(everything).to_contain_text("0%")            # 15 darts carry a rate
    expect(everything).to_contain_text("0/15")
    # these darts were added by hand: a tap is no measurement, so no mm and no split
    expect(everything).not_to_contain_text("mm")
    expect(card).to_contain_text("15 missed darts not measured")
    expect(everything).to_contain_text("15 v 0")        # nothing before: no arrow, the counts
    expect(everything).to_contain_text("0 v 0")         # and no measured miss on either side
    d1 = card.locator("[data-row=D1]")
    expect(d1).to_contain_text("0/3")                   # three darts: counted, no figure
    expect(d1).not_to_contain_text("%")
    expect(d1).not_to_contain_text("mm")
    expect(card.locator("[data-chart=rate]")).to_contain_text("15")
    expect(card.locator("[data-chart=miss]")).to_have_count(0)    # no measured miss, no chart of them


def test_the_targets_card_fits_the_stats_page_in_portrait(ui):
    """ /: one card of the page shell, nothing cut off or scrolled sideways."""
    _seed_bobs_27_all_missed(ui)
    ui.set_viewport_size({"width": 800, "height": 1280})
    ui.click("#show-stats")
    ui.select_option("#stats-player-sel", "ann")
    card = ui.locator("#stats-sec-targets")
    expect(card).to_be_visible()
    assert "su-card" in (card.get_attribute("class") or "")
    wide = card.locator("[data-table=wide]")
    assert wide.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
    assert ui.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    for span in wide.locator("[data-row=All] > span").all():
        assert span.evaluate("e => e.scrollWidth <= e.clientWidth + 1"), span.inner_text()


def _with_the_longest_cells(page):
    """The board's Targets block with the longest cells it can write, and both week charts."""
    weeks = [{"label": "%d Nov" % (2 + 7 * i), "count": 1000, "hot": True, "hollow": False,
              "pct": 12.5 - i, "top": "%.1f" % (12.5 - i)} for i in range(4)]
    longest = [
        {"v": "100%", "sub": "1000/1000", "tone": None}, {"v": "▼ 100", "sub": "1000 v 1000", "tone": "down"},
        {"v": "12.5 mm", "sub": "1000 measured", "tone": None},
        {"v": "▼ 12.5 mm", "sub": "further · 1000 v 1000", "tone": "down"},
        {"v": "in 33% · out 33% · wrong 34%", "sub": "of 1000 · wrong mostly 20", "tone": None}]

    def handle(route):
        resp = route.fetch()
        body = resp.json()
        for sec in body.get("sections") or []:
            if sec["key"] != "targets":
                continue
            for b in sec["blocks"]:
                if b["kind"] == "table":
                    b["rows"] = [[name, "1000"] + longest for name in ("All", "D16", "Bull")]
            sec["blocks"].append({"kind": "histogram", "chart": "miss", "bins": weeks,
                                  "caption": "Median miss per week in mm"})
        route.fulfill(response=resp, json=body)
    page.route("**/stats/player?**", handle)


@pytest.mark.parametrize("size", [(800, 1280), (1280, 800)])
def test_the_targets_card_fits_with_both_arrows_upright_and_on_its_side(ui, size):
    """Seven columns with the longest cells the board can write, at the tablet's two
    sizes: no sideways scroll and no cell cut off. The miss chart stands under the hit chart."""
    _seed_bobs_27_all_missed(ui)
    _with_the_longest_cells(ui)
    ui.set_viewport_size({"width": size[0], "height": size[1]})
    ui.click("#show-stats")
    ui.select_option("#stats-player-sel", "ann")
    card = ui.locator("#stats-sec-targets")
    expect(card).to_be_visible()
    wide = card.locator("[data-table=wide]")
    expect(wide.locator("[data-row=D16]")).to_contain_text("further · 1000 v 1000")
    assert wide.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
    assert ui.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    for span in wide.locator("[data-row=D16] > span").all():
        assert span.evaluate("e => e.scrollWidth <= e.clientWidth + 1"), span.inner_text()
    charts = card.locator("[data-chart]")
    assert [c.get_attribute("data-chart") for c in charts.all()] == ["rate", "miss"]
    expect(charts.nth(1)).to_contain_text("12.5")
    # a longer bar for a longer miss: 12.5, 11.5, 10.5 and 9.5 mm are four different heights
    heights = [b.bounding_box()["height"] for b in charts.nth(1).locator("[data-bar-room] > div").all()]
    assert len(heights) == 4 and all(a > b + 2 for a, b in zip(heights, heights[1:])), heights


@pytest.mark.parametrize("font", ['"DejaVu Sans"', "monospace"])
def test_the_targets_card_still_fits_with_a_wider_system_font(ui, font):
    """CI's browser had a wider default font than a workstation and cut "1000/1000" off. The short number columns keep at least their own text's width under any font."""
    ui.add_init_script(
        "document.addEventListener('DOMContentLoaded',()=>{const s=document.createElement('style');"
        "s.textContent='*{font-family:%s !important;letter-spacing:0.3px}';document.head.appendChild(s)})" % font)
    ui.reload()
    test_the_targets_card_fits_with_both_arrows_upright_and_on_its_side(ui, (800, 1280))


def test_stats_opens_on_the_homes_player_with_the_whole_board_one_step_away(ui):
    """The player picked on the home, with a finished game here, is where Stats
    opens; the whole board stays in the selector."""
    _seed_count_up_game(ui)
    ui.evaluate("document.getElementById('name').value = 'ann'")
    ui.click("#show-stats")
    expect(ui.locator("#stats-player-sel")).to_have_value("ann")
    ui.select_option("#stats-player-sel", "")
    expect(ui.locator("#stats-title")).to_have_text("Board stats")


def test_a_name_without_a_finished_game_opens_the_whole_board(ui):
    _seed_count_up_game(ui)
    ui.evaluate("document.getElementById('name').value = 'dana'")
    ui.click("#show-stats")
    expect(ui.locator("#stats-title")).to_have_text("Board stats")


def test_the_player_stats_strip_shows_the_match_average(ui):
    _seed_count_up_game(ui)

    def handle(route):
        route.fulfill(json={
            "xp": 10, "level": 2, "streak": 1,
            "match_average": {"avg_x100": 5235, "legs": 30, "min_legs": 10, "ranked": True},
        })

    ui.route("**/profile?**", handle)
    ui.click("#show-stats")
    ui.select_option("#stats-player-sel", "ann")
    expect(ui.locator("#stats-body")).to_contain_text("501 match average 52.4 · last 30 legs")
    expect(ui.locator("#stats-body")).to_contain_text("Level 2")


def test_the_player_stats_strip_has_no_match_average_line_without_one(ui):
    _seed_count_up_game(ui)

    def handle(route):
        route.fulfill(json={"xp": 10, "level": 2, "streak": 1})

    ui.route("**/profile?**", handle)
    ui.click("#show-stats")
    ui.select_option("#stats-player-sel", "ann")
    expect(ui.locator("#stats-body")).to_contain_text("Level 2")
    expect(ui.locator("#stats-body")).not_to_contain_text("501 match average")
    expect(ui.locator("#stats-body")).not_to_contain_text("match average")
