"""Renew is its own action and one Player ID has one row ().

Renew on a closed row opens a code for THAT row's Player ID, titled "Renew <name>'s pass" with a
Renew button; the Players list's Guest pass (QR) stays the way to bring in someone new. An old name
of a Player ID is never a row, and typing it to add a player says whose history it is."""
from playwright.sync_api import expect

from trainer.tests.ui.test_switch_to_guest_pass import _key_for


def _players(ui):
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="visible")
    ui.click("#user-chip")
    ui.wait_for_selector("#user-pane", state="visible")


def test_renew_on_a_closed_row_is_its_own_action(ui, live_server):
    _key_for(ui, live_server, "rnhomer")
    assert ui.request.post(live_server + "/identity/forget", data={"player": "rnhomer"}).ok
    _players(ui)
    row = ui.locator("#user-list > div").filter(has_text="rnhomer").first
    row.locator(".roster-renew").click()
    expect(ui.locator("#guest-pane")).to_be_visible()
    expect(ui.locator("#guest-title")).to_have_text("🔄 Renew rnhomer’s pass")
    expect(ui.locator("#guest-add")).to_have_text("Renew")
    # the slot the board opened is bound to that row (server side), not a plain guest code
    p = ui.request.get(live_server + "/guest/pending").json()
    assert p["state"] == "waiting" and p["for_name"] == "rnhomer"
    ui.click("#guest-close")


def test_the_players_guest_pass_still_brings_in_someone_new(ui, live_server):
    _players(ui)
    ui.click("#user-guest-go")
    expect(ui.locator("#guest-pane")).to_be_visible()
    expect(ui.locator("#guest-title")).to_have_text("🎟 Waiting for a guest")
    expect(ui.locator("#guest-add")).to_have_text("Add")
    p = ui.request.get(live_server + "/guest/pending").json()
    assert p["state"] == "waiting" and p["for_name"] is None
    ui.click("#guest-close")


def test_an_old_name_is_no_row_and_adding_it_says_whose_history_it_is(ui, live_server):
    _key_for(ui, live_server, "orhomer")
    r = ui.request.post(live_server + "/identity/rename", data={"player": "orhomer", "new_name": "ormax"})
    assert r.ok, r.text()
    _players(ui)
    expect(ui.locator("#user-list > div").filter(has_text="ormax")).to_have_count(1)
    expect(ui.locator("#user-list > div").filter(has_text="orhomer")).to_have_count(0)
    ui.fill("#user-add", "orhomer")
    ui.click("#user-add-go")
    expect(ui.locator("#user-msg")).to_have_text("That name belongs to ormax's history — pick another name.")
