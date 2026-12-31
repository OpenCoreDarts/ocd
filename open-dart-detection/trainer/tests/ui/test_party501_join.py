"""Party 501: somebody new comes into the running game from the board's page."""
import json
import re

import pytest
from playwright.sync_api import expect

from trainer.tests.ui.test_party501 import MISS, NARROW, T20, _base_url, _card, _hold, _launch, _open_party, _post, _start, _turn, _whole_visit

SIZES = [(360, 740), NARROW, (1280, 800)]


def _roster(ui, *names):
    for name in names:
        _post(ui, "/roster", {"player": name})


def _names(ui):
    return ui.locator("#join-names button")


def _open_from_card(ui, name="bob"):
    _card(ui, name).click()
    key = ui.locator("#vs-host #join-open")
    expect(key).to_have_text("Add a player")
    key.click()
    expect(ui.locator("#join-pane")).to_be_visible()


@pytest.mark.parametrize("size", SIZES, ids=lambda s: "%dx%d" % s)
def test_somebody_joins_from_a_players_card(ui, size):
    _start(ui, ["ann", "bob", "cat", "dan", "eve"], size)
    _roster(ui, "fay")
    for _ in range(5):
        _whole_visit(ui, T20, T20, MISS)
    _card(ui, "bob").click()
    keys = ui.locator("#vs-host .vs-foot")
    expect(keys).to_have_text(["Sit out", "Add a player"])
    for key in keys.all():
        box = key.bounding_box()
        assert box["height"] >= 44 and box["x"] >= 0 and box["x"] + box["width"] <= size[0], box
        assert box["y"] >= 0 and box["y"] + box["height"] <= size[1], box
        assert key.evaluate("(k) => k.scrollWidth <= k.clientWidth"), "the key's words are cut off"
    darts = ui.locator("#vs-host .vs-row .vs-d")
    assert darts.first.evaluate("(d) => d.scrollWidth <= d.clientWidth"), "MISS loses a letter"
    keys.last.click()
    expect(ui.locator("#join-note")).to_contain_text("starts on 381, the most anybody still has, and throws last")
    expect(_names(ui)).to_have_text(["fay · double out"])            # everybody else plays already
    box = _names(ui).bounding_box()
    assert box["height"] >= 44
    _names(ui).click()
    expect(ui.locator("#join-pane")).to_be_hidden()
    expect(ui.locator("#msg")).to_have_text("fay joins on 381, double out, and throws last in the round")
    expect(ui.locator(".pcards .pcard")).to_have_count(6)
    expect(_card(ui, "fay")).to_contain_text("381")
    _turn(ui, "ann")


@pytest.mark.parametrize("size", SIZES, ids=lambda s: "%dx%d" % s)
def test_with_handicap_the_screen_says_how_somebody_finishes_and_one_tap_changes_it(ui, size):
    _start(ui, ["ann", "bob", "cat", "dan", "eve"], size)
    _roster(ui, "fay")
    _open_from_card(ui)
    expect(_names(ui)).to_have_text(["fay · double out"])
    keys = ui.locator("#join-out-keys")
    expect(keys.locator("[aria-checked='true']")).to_have_text("Their usual")
    for key in keys.locator("button").all():
        box = key.bounding_box()
        assert box["height"] >= 40 and box["x"] >= 0 and box["x"] + box["width"] <= size[0], box
    keys.get_by_role("radio", name="Straight out").click()
    expect(_names(ui)).to_have_text(["fay · straight out"])
    _names(ui).click()
    expect(ui.locator("#msg")).to_have_text("fay joins on 501, straight out, and throws last in the round")
    state = ui.request.get(_base_url(ui) + "/status").json()["state"]
    assert [p["out"] for p in state["per_player"]] == ["double"] * 5 + ["straight"]
    # the next game has it too
    last = ui.evaluate("() => JSON.parse(localStorage.getItem('dt_play_last'))")
    assert last is None or last["cfg"]["double_out"][-1] is False


def test_a_new_name_joins_too_and_is_asked_what_everybody_is_asked(ui):
    _start(ui, ["ann", "bob", "cat", "dan", "eve"], NARROW)
    _open_from_card(ui)
    expect(ui.locator("#join-names")).to_be_hidden()
    ui.fill("#join-name", "no")
    ui.click("#join-go")
    expect(ui.locator("#join-msg")).to_have_text("Names need 3 letters or more.")
    ui.fill("#join-name", "Bob")
    ui.click("#join-go")
    expect(ui.locator("#join-msg")).to_contain_text("in this game already")
    ui.fill("#join-name", "gus")
    ui.press("#join-name", "Enter")
    expect(_card(ui, "gus")).to_contain_text("501")
    roster = ui.request.get(_base_url(ui) + "/roster").json()["players"]
    assert "gus" in [p["name"] for p in roster]


def test_new_game_offers_to_add_a_player_instead(ui):
    _start(ui, ["ann", "bob", "cat", "dan", "eve"], NARROW)
    _roster(ui, "fay")
    ui.click("#newgame")
    expect(ui.locator("#abandon-join")).to_contain_text("Somebody wants to play too? They can come into this game.")
    ui.click("#abandon-join-go")
    expect(ui.locator("#abandon-pane")).to_be_hidden()
    _names(ui).click()
    expect(ui.locator(".pcards .pcard")).to_have_count(6)


def test_play_again_has_them_from_the_start(ui):
    """They joined on what was left; the next game they start like everybody."""
    _open_party(ui, ["ann", "bob"], NARROW)
    ui.locator("#play-opts-body > div").filter(has_text="Handicap").get_by_role("button").click()
    ui.locator("#play-opts-body").get_by_role("button", name="301", exact=True).click()
    _launch(ui)
    _roster(ui, "cat")
    _whole_visit(ui, T20, T20, MISS)
    _whole_visit(ui, T20, MISS, MISS)
    _open_from_card(ui)
    _names(ui).click()
    expect(_card(ui, "cat")).to_contain_text("241")
    ui.click("#repeatgame")
    with ui.expect_request(lambda r: r.url.endswith("/game/new") and r.method == "POST") as req:
        ui.click("#abandon-yes")
    cfg = json.loads(req.value.post_data)["config"]
    assert sorted(cfg["players"]) == ["ann", "bob", "cat"] and cfg["start"] == 301
    expect(ui.locator(".pcards .pcard")).to_have_count(3)


def test_nobody_is_added_once_somebody_has_finished_or_to_another_game(ui):
    _post(ui, "/game/new", {"mode": "x01", "config": {"players": ["ann", "bob"], "start": 501}})
    ui.reload(wait_until="domcontentloaded")
    expect(ui.locator(".pcards .pcard, #match-board [data-vs-seat]").first).to_be_visible()
    ui.click("#newgame")
    expect(ui.locator("#abandon-pane")).to_be_visible()
    expect(ui.locator("#abandon-join")).to_be_hidden()


def test_a_game_of_pairs_takes_nobody(ui):
    _post(ui, "/game/new", {"mode": "party501", "config": {
        "players": ["ann", "cat", "bob", "dan"], "teams": [["ann", "bob"], ["cat", "dan"]]}})
    ui.reload(wait_until="domcontentloaded")
    ui.locator(".pcards .pcard").first.click()
    expect(ui.locator("#vs-host .vs-sheet")).to_be_visible()
    expect(ui.locator("#vs-host #join-open")).to_have_count(0)
    expect(ui.locator(".pcards .pcard").first).to_have_class(re.compile("is-turn"))


# --- "Players": the same without knowing about the tap on a card --------------------------------------
@pytest.mark.parametrize("size", SIZES, ids=lambda s: "%dx%d" % s)
def test_the_players_key_lets_somebody_sit_out_come_back_and_join(ui, size):
    _start(ui, ["ann", "bob", "cat", "dan", "eve"], size)
    _roster(ui, "fay")
    key, pane = ui.locator("#game-players"), ui.locator("#game-players-pane")
    expect(key).to_have_text("Players")
    key.click()
    expect(pane.locator(".su-title")).to_have_text("Players in this game")
    rows = pane.locator("li")
    expect(rows).to_have_count(5)
    expect(rows.nth(0)).to_contain_text("501 left · to throw")
    expect(rows.nth(1)).to_contain_text("501 left · next")
    expect(rows.locator("button")).to_have_text(["Sit out"] * 5)
    for b in rows.locator("button").all():
        assert b.bounding_box()["height"] >= 44
    rows.nth(1).locator("button").dblclick()                    # the second tap is no answer
    expect(rows.nth(1)).to_contain_text("501 left · sitting out")
    expect(rows.nth(1).locator("button")).to_have_text("Back in")
    expect(rows.nth(2)).to_contain_text("next")
    ui.wait_for_timeout(450)
    rows.nth(1).locator("button").click()
    expect(rows.nth(1)).to_contain_text("501 left · next")
    pane.locator("#game-players-add").click()
    expect(pane).to_be_hidden()
    expect(ui.locator("#join-pane")).to_be_visible()
    _names(ui).click()
    expect(ui.locator("#msg")).to_contain_text("fay joins on 501")
    key.click()
    expect(rows).to_have_count(6)
    ui.click("#game-players-close")
    expect(pane).to_be_hidden()


def test_the_players_key_stands_beside_skip_and_makes_room_for_the_darts(ui):
    _start(ui, ["ann", "bob", "cat", "dan", "eve"], NARROW)
    expect(ui.locator("#game-players")).to_be_visible()
    ui.click("#skip-player")
    for key in ("#skip-player", "#undo-skip", "#game-players"):
        expect(ui.locator(key)).to_be_visible()
    _post(ui, "/review/add", {"contact_mm": {"x": T20[0], "y": T20[1]}})
    expect(ui.locator("#game-players")).to_be_hidden()
    ui.click("#save")                                           # no legs: Confirm asks nothing
    _post(ui, "/visit/new")
    expect(ui.locator("#game-players")).to_be_visible()


def test_the_list_follows_the_game_and_closes_with_it(ui):
    _post(ui, "/game/new", {"mode": "party501", "config": {"players": ["ann", "bob", "cat"], "start": 170,
                                                             "double_out": False, "catch_up": False}})
    ui.reload(wait_until="domcontentloaded")
    ui.click("#game-players")
    rows = ui.locator("#game-players-pane li")
    _post(ui, "/review/add", {"contact_mm": {"x": T20[0], "y": T20[1]}})
    expect(rows.nth(0)).to_contain_text("110 left · to throw")
    expect(rows.nth(0).locator("button")).to_have_count(0)      # who throws cannot leave
    expect(rows.nth(1).locator("button")).to_have_text("Sit out")
    _hold(ui, T20, (0.0, 0.0))
    _post(ui, "/visit/commit")                                  # ann has won, nobody plays on
    expect(ui.locator("#game-players-pane")).to_be_hidden()


def test_while_the_others_play_for_the_places_the_game_can_end_from_there(ui):
    for name in ("ann", "bob", "cat"):
        _post(ui, "/roster", {"player": name})
    _post(ui, "/game/new", {"mode": "party501", "config": {"players": ["ann", "bob", "cat"], "start": 170,
                                                             "double_out": False, "catch_up": False, "places": True}})
    ui.reload(wait_until="domcontentloaded")
    ui.click("#game-players")
    expect(ui.locator("#game-players-end")).to_be_hidden()      # nobody has won yet
    ui.click("#game-players-close")
    _whole_visit(ui, T20, T20, (0.0, 0.0))
    ui.click("#game-players")
    expect(ui.locator("#game-players-pane li").first).to_contain_text("1st place")
    expect(ui.locator("#game-players-end")).to_contain_text("ann wins, and that counts.")
    expect(ui.locator("#game-players-add")).to_be_hidden()      # too late to join
    ui.click("#game-players-see")
    expect(ui.locator("#summary-pane")).to_be_visible()
    expect(ui.locator("#summary-pane")).to_contain_text("ann wins")


def test_only_party_501_has_the_players_key(ui):
    _post(ui, "/game/new", {"mode": "x01", "config": {"players": ["ann", "bob", "cat"], "start": 501}})
    ui.reload(wait_until="domcontentloaded")
    expect(ui.locator("#save")).to_be_visible()
    expect(ui.locator("#game-players")).to_be_hidden()
