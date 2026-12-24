"""Groups travel with the player: the leaderboards' Group tab
picks among the selected player's groups and the board's own; with one group it looks as before; its ⚙
opens the selected player's Player ID screen, where "My settings" joins and leaves groups."""
import json

from playwright.sync_api import expect

from trainer import boards
from trainer.tests.ui.test_setup_roster import _ensure_players

CLUB = "the club's own long passphrase here"
FRI = "seven bright darts under the old moon"


def _post(ui, live_server, path, body):
    r = ui.request.post(live_server + path, headers={"Content-Type": "application/json"}, data=json.dumps(body))
    assert r.ok, r.text()
    return r


def _group_tab(ui):
    ui.click("#show-lb")
    expect(ui.locator("#lb-pane")).to_be_visible()
    ui.locator("#lb-scope > button").filter(has_text="Group").click()


def test_one_group_looks_as_today(ui, live_server):
    _post(ui, live_server, "/settings/groups", {"passphrase": CLUB, "name": "Club"})
    _ensure_players(ui, ["gpone"])
    _group_tab(ui)
    expect(ui.locator("#lb-scope > button").filter(has_text="Group")).to_contain_text("Club")
    expect(ui.locator("#lb-groups")).to_be_hidden()


def test_two_groups_give_a_picker_that_opens_on_the_players_group_and_keeps_the_last(ui, live_server):
    _post(ui, live_server, "/settings/groups", {"passphrase": CLUB, "name": "Club"})
    _ensure_players(ui, ["gpann"])
    _post(ui, live_server, "/roster/groups", {"player": "gpann", "passphrase": FRI, "name": "Friday"})
    with ui.expect_request(lambda r: "/leaderboard?" in r.url and "scope=group" in r.url) as req:
        _group_tab(ui)
    assert "group=" + boards.group_hash(FRI) in req.value.url, "the selected player's group first"
    picker = ui.locator("#lb-groups")
    expect(picker).to_be_visible()
    expect(picker.locator("button")).to_have_count(2)
    expect(picker.locator("button.on")).to_have_text("Friday")
    with ui.expect_request(lambda r: "/leaderboard?" in r.url and "scope=group" in r.url) as req:
        picker.locator("button").filter(has_text="Club").click()
    assert "group=" + boards.group_hash(CLUB) in req.value.url
    expect(picker.locator("button.on")).to_have_text("Club")
    expect(ui.locator("#lb-scope > button").filter(has_text="Group")).to_contain_text("Club")
    # the last one viewed is where the tab opens next time
    ui.click("#lb-close")
    _group_tab(ui)
    expect(ui.locator("#lb-groups button.on")).to_have_text("Club")


def test_the_gear_opens_the_players_id_screen_where_groups_are_joined(ui, live_server):
    _ensure_players(ui, ["gpbob"])
    _group_tab(ui)
    ui.click("#lb-scope .lb-gear")
    expect(ui.locator("#claim-pane")).to_be_visible()
    expect(ui.locator("#claim-who")).to_have_text("gpbob")
    expect(ui.locator("#ms-groups")).to_be_visible()
    ui.fill("#ms-grp-pass", "darts")
    expect(ui.locator("#ms-grp-warn")).to_have_text("Short passphrases are easy to guess. Six words are safer.")
    ui.click("#ms-grp-new")
    expect(ui.locator("#ms-msg")).to_contain_text("Six words for a new group")
    expect(ui.locator("#ms-grp-warn")).to_be_hidden()
    assert len(ui.locator("#ms-grp-pass").input_value().split()) == 6
    ui.fill("#ms-grp-name", "Bob's")
    ui.click("#ms-grp-join")
    expect(ui.locator("#ms-msg")).to_contain_text("Joined")
    expect(ui.locator("#ms-grp-list li")).to_have_count(1)
    expect(ui.locator("#ms-grp-list li")).to_contain_text("Bob's")
    # ✕ closes back to the leaderboards, now on the player's new group
    ui.click("#claim-close")
    expect(ui.locator("#claim-pane")).to_be_hidden()
    expect(ui.locator("#lb-pane")).to_be_visible()
    expect(ui.locator("#lb-scope > button").filter(has_text="Group")).to_contain_text("Bob's")
    # leave it again
    ui.click("#lb-scope .lb-gear")
    ui.locator("#ms-grp-list li button").filter(has_text="leave").click()
    expect(ui.locator("#ms-grp-list li")).to_have_count(0)
