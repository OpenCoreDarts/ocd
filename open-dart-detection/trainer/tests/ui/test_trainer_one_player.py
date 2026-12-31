"""The Trainer is for one player: its setup seats nobody else, and Play is where a game for two or
more starts, goes back to and is repeated from. Play's X01 says when a match can be ranked.

Standing rule: HTTP, DOM ids and user-visible text only — never app globals.
"""
import json
import re

import pytest
from playwright.sync_api import expect

from trainer.tests.ui.setup_helpers import (
    fill_name, game_is_on, play_choose, play_opt, play_options, play_ranked, play_start,
)
from trainer.tests.ui.test_modes import _start_overlay_gone
from trainer.tests.ui.test_online_match_paint import _BOUND
from trainer.tests.ui.test_play_resume import _play_game_in_flight, _restart
from trainer.tests.ui.test_replay_rotates_order import _repeat, _run
from trainer.tests.ui.test_setup_roster import _ensure_players
from trainer.tests.ui.test_summary import _WEAK, _finish_x01, _open_recap, _with_diagnosis

PROMOTED = "This 501 can be ranked. Switch it on and it counts for the Elo ranking."


def _open_setup(ui, label):
    ui.locator("#modes button").filter(has_text=label).first.click()
    expect(ui.locator("#setup-pane")).to_be_visible()


def _remember(ui, key, mode, players, **cfg):
    ui.evaluate("([k, g]) => localStorage.setItem(k, JSON.stringify(g))",
                [key, {"mode": mode, "players": players, "cfg": {"players": players, **cfg}}])


# ── the Trainer's setup ──
@pytest.mark.parametrize("label", ["501", "Cricket", "Count-Up"])
def test_the_setup_seats_one_player_and_offers_nothing_for_two(ui, label):
    _ensure_players(ui, ["onebob", "oneann"])
    _open_setup(ui, label)
    pane = ui.locator("#setup-pane")
    expect(pane.locator("#setup-players h3")).to_have_text("Player")
    expect(pane.locator("#setup-slots input")).to_have_count(1)
    for word in ("Ranked", "Handicap", "Who throws first", "Catch-up", "First to"):
        expect(pane).not_to_contain_text(word)
    # another name takes the place of the first, it never joins it
    fill_name(ui, "")
    pane.locator("#setup-roster button", has_text="onebob").click()
    expect(pane.locator("#setup-slots input")).to_have_count(1)
    with ui.expect_request(lambda r: r.url.endswith("/game/new") and r.method == "POST") as req:
        ui.click("#setup-start")
    assert req.value.post_data_json["config"]["players"] == ["onebob"]


def test_open_play_closes_the_setup_and_shows_play(ui):
    _open_setup(ui, "501")
    row = ui.locator("#setup-open-play")
    expect(row).to_contain_text("Playing with others?")
    row.get_by_role("button", name="Open Play").click()
    expect(ui.locator("#play-root")).to_be_visible()
    expect(ui.locator("#setup-pane")).to_be_hidden()
    expect(ui.locator("#play-opts-pane")).to_be_hidden()


def test_open_play_from_a_results_drill_leaves_the_result_behind(ui):
    _finish_x01(ui)
    _with_diagnosis(ui, _WEAK)
    _open_recap(ui)
    ui.click("#summary-drill")
    ui.click("#setup-to-play")
    expect(ui.locator("#play-root")).to_be_visible()
    expect(ui.locator("#setup-pane")).to_be_hidden()
    expect(ui.locator("#summary-pane")).to_be_hidden()


def test_no_way_to_play_is_offered_while_no_game_may_start_from_the_page(ui):
    """An online match holds the board: the result offers neither its drill nor Pick another game."""
    def bound(route):
        resp = route.fetch()
        route.fulfill(response=resp, json={**resp.json(), "online": _BOUND["online"]})

    _finish_x01(ui)
    _with_diagnosis(ui, _WEAK)
    ui.route("**/status", bound)
    ui.route("**/poll*", bound)
    _open_recap(ui)
    expect(ui.locator("#summary-diagnosis")).to_have_text(_WEAK["text"])
    for key in ("#summary-play-actions", "#summary-drill", "#summary-play-again"):
        expect(ui.locator(key)).to_be_hidden()


def test_a_game_for_two_handed_to_the_setup_opens_one_card_and_a_plain_game(ui):
    """Its answers belong to a game that starts in Play: one card, one player, the plain 501."""
    old = {"players": ["oldann", "oldbob"], "ranked": True, "legs": 5, "start": [501, 301], "starter_mode": "random"}
    ui.route(re.compile(r"/home/recent\?player=oldann$"), lambda r: r.fulfill(json={
        "player": "oldann", "recent": [], "x01_avg": None, "x01_n": 0, "practice": {
            "last7": [{"label": "Match", "n": 1}],
            "focus": {"kind": "untouched", "line": "x", "drill": {"mode": "match501", "label": "Play 501", "config": old}}}}))
    _ensure_players(ui, ["oldann"])
    ui.click("#home-practice-go")
    expect(ui.locator("#setup-title")).to_have_text("501 · double-out")
    expect(ui.locator("#setup-slots input")).to_have_count(1)
    expect(ui.locator("#slot-0")).to_have_value("oldann")
    with ui.expect_request(lambda r: r.url.endswith("/game/new") and r.method == "POST") as req:
        ui.click("#setup-start")
    sent = req.value.post_data_json
    assert sent["mode"] == "x01"
    assert sent["config"] == {"players": ["oldann"], "start": 501, "origin": "trainer"}


# ── who a game goes back to ──
def test_a_two_player_game_resumed_from_the_trainer_goes_back_to_play(tmp_path, page):
    gen, url, run_id = _restart(tmp_path, _play_game_in_flight)
    try:
        page.goto(url, wait_until="domcontentloaded")
        if page.locator("#user-pane").is_visible():
            page.click("#user-close")
        expect(page.locator("#home-quick #resume-go")).to_be_visible(timeout=10_000)
        page.click("#resume-go")
        _start_overlay_gone(page)
        assert _run(page)["run_id"] == run_id
        page.click("#newgame")
        page.click("#abandon-yes")
        expect(page.locator("#play-root")).to_be_visible()
    finally:
        for _ in gen:
            pass


def test_a_drill_from_a_play_result_is_what_repeat_repeats(ui):
    """Play's own last game must not come back in the drill's place."""
    _finish_x01(ui)
    shown = _run(ui)["run_id"]
    _remember(ui, "dt_play_last", "x01", ["ann", "bob"], start=501, origin="play")
    ui.evaluate("() => localStorage.setItem('ocd-view', 'play')")
    _with_diagnosis(ui, _WEAK)
    _open_recap(ui)
    ui.click("#summary-drill")
    ui.click("#setup-start")
    first = _run(ui, after=shown)
    assert first["mode"] == "checkout_routes", first
    _repeat(ui)
    again = _run(ui, after=first["run_id"])
    assert (again["mode"], again["player"], again["state"]["target"]) == ("checkout_routes", "ann", 16), again


def test_a_repeated_2v2_leaves_play_on_2v2(ui):
    """Play's home opens on 4 Players after a reload; the game repeated is a 2v2, and so is the home
    it goes back to. The partners stay, the next player starts."""
    four = ["ann", "bob", "cat", "dan"]
    teams = [["ann", "cat"], ["bob", "dan"]]
    _ensure_players(ui, four)
    cfg = {"players": four, "teams": teams, "start": 301, "origin": "play"}
    r = ui.request.post(ui.url.rstrip("/") + "/game/new", headers={"Content-Type": "application/json"},
                        data=json.dumps({"mode": "x01", "player": "ann", "config": cfg}))
    assert r.ok, r.text()
    first = _run(ui)["run_id"]
    _remember(ui, "dt_play_last", "x01", four, teams=teams, start=301, origin="play")
    ui.reload(wait_until="domcontentloaded")
    expect(ui.locator("#start")).to_be_hidden(timeout=10_000)
    _repeat(ui)
    again = _run(ui, after=first)
    assert again["state"]["teams"] == [["bob", "dan"], ["cat", "ann"]], again["state"]
    assert again["state"]["players"] == ["bob", "cat", "dan", "ann"], again["state"]
    _start_overlay_gone(ui)
    ui.click("#newgame")
    ui.click("#abandon-yes")
    expect(ui.locator("#play-teams button", has_text="2v2 Teams")).to_have_attribute("aria-pressed", "true")


def test_a_result_offers_to_repeat_its_own_game_only(ui):
    """The tablet's last Trainer game was for two; the result is a game of one of them."""
    _finish_x01(ui)
    _remember(ui, "dt_last_game", "x01", ["ann", "bob"], start=170)
    _open_recap(ui)
    expect(ui.locator("#summary-play-pick")).to_be_visible()
    expect(ui.locator("#summary-play-again")).to_be_hidden()
    expect(ui.locator("#summary-play-shuffle")).to_be_hidden()
    # the same result once the stored game is the one shown
    _remember(ui, "dt_last_game", "x01", ["ann"], start=170)
    _open_recap(ui)
    expect(ui.locator("#summary-play-again")).to_be_visible()
    expect(ui.locator("#summary-play-shuffle")).to_be_hidden()       # one player has no order to shuffle


def test_an_online_result_offers_none_of_plays_keys(ui):
    """The board lets go of an online match when it ends; its result is still not a game of Play's,
    also when Play's last game had the same two players."""
    state = {"over": False}

    def answer(route):
        v = json.loads(json.dumps(_BOUND))
        v["run_id"] = "online-abc123"
        v["online"]["hub_url"] = "https://hub.example"
        if state["over"]:
            v.update(rev=2, is_over=True)
            v["state"].update(is_over=True, legs=[3, 2], remaining=[0, 140], winner="ann")
            v["online"] = {"bound": False, "last_match": {"match_id": "abc123", "status": "done"}}
        route.fulfill(json=v)

    _remember(ui, "dt_play_last", _BOUND["mode"], _BOUND["state"]["players"], legs=3, origin="play")
    ui.route("**/status", answer)
    ui.route("**/poll*", answer)
    ui.reload(wait_until="domcontentloaded")
    expect(ui.locator("#match-ui-root")).to_be_visible(timeout=10_000)
    state["over"] = True
    ui.click("#results")
    expect(ui.locator("#summary-pane")).to_be_visible(timeout=10_000)
    expect(ui.locator("#summary-lb")).to_have_text("Standings")
    expect(ui.locator("#summary-play-again")).to_be_hidden()
    expect(ui.locator("#summary-play-shuffle")).to_be_hidden()


# ── Play: Ranked ──
def test_play_recommends_ranked_when_the_game_set_up_is_the_ranked_game(ui):
    names = ["prann", "prbob"]
    _ensure_players(ui, names)
    ui.evaluate("() => localStorage.setItem('dt_starter_mode', 'bulloff_official')")
    play_options(ui, "x01", names)
    line = play_opt(ui, "ranked").locator("[data-promote]")
    expect(play_ranked(ui)).to_have_attribute("aria-pressed", "false")
    expect(line).to_have_text(PROMOTED)
    assert ui.locator("#play-opts-body [data-opt]").first.get_attribute("data-opt") == "ranked"
    # another start is another game: a plain switch
    play_choose(ui, "start", "301")
    expect(line).to_have_count(0)
    play_choose(ui, "start", "501")
    expect(line).to_have_text(PROMOTED)
    # the length chosen for the friendly is the length of the ranked match
    play_choose(ui, "match_legs", "5")
    play_ranked(ui).click()
    expect(play_ranked(ui)).to_have_attribute("aria-pressed", "true")
    expect(line).to_have_count(0)
    expect(play_opt(ui, "legs").get_by_role("button", name="5", exact=True)).to_have_attribute("aria-pressed", "true")
    # who throws first opens on the answer in Settings
    expect(play_opt(ui, "starter").get_by_role("button", name="Bull-off · official")).to_have_attribute("aria-pressed", "true")
    sent = play_start(ui)
    assert sent["mode"] == "match501"
    assert (sent["config"]["ranked"], sent["config"]["legs"], sent["config"]["starter_mode"]) == (True, 5, "bulloff_official")


def test_plays_x01_opens_on_501_over_an_old_answer_and_remembers_a_new_one(ui):
    names = ["mmann", "mmbob"]
    _ensure_players(ui, names)
    # what a tablet stored at every start before X01 opened on 501
    ui.evaluate("() => localStorage.setItem('dt_play_opts_x01', JSON.stringify({start: 301, ranked: false}))")
    play_options(ui, "x01", names)
    start = play_opt(ui, "start")
    expect(start.get_by_role("button", name="501")).to_have_attribute("aria-pressed", "true")
    play_choose(ui, "start", "301")
    assert play_start(ui)["config"]["start"] == 301
    expect(ui.locator(".pcards .pcard")).to_have_count(2)
    game_is_on(ui)
    ui.click("#newgame")
    ui.click("#abandon-yes")
    play_options(ui, "x01", names)
    expect(start.get_by_role("button", name="301")).to_have_attribute("aria-pressed", "true")


def test_ranked_unlocks_in_an_open_sheet_when_the_board_answers_late(ui):
    names = ["ltann", "ltbob"]
    _ensure_players(ui, names)
    held, answers = [], {"now": False}
    ui.route("**/identity/status*", lambda r: r.continue_() if answers["now"] else held.append(r))
    ui.evaluate("""(n) => { localStorage.setItem('dt_play_lineup', JSON.stringify(n))
                            localStorage.setItem('ocd-view', 'play') }""", names)
    ui.reload(wait_until="domcontentloaded")
    ui.click("button.play-shelf-tile[data-mode='x01']")
    expect(play_opt(ui, "ranked").get_by_role("button")).to_be_disabled()
    answers["now"] = True
    for r in held:
        r.continue_()
    play_ranked(ui)
    expect(play_opt(ui, "ranked").locator("[data-promote]")).to_have_text(PROMOTED)
