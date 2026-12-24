"""Global needs a Player ID: a name-only player's runs stay on
the board (and its Board / Group lists), so the Players list offers them no Global switch;
a player with an ID keeps it."""
from playwright.sync_api import expect

from trainer.identity import generate
from trainer.tests.ui.test_setup_roster import _ensure_plain_players


def _row(ui, name):
    ui.click("#user-chip")
    ui.wait_for_selector("#user-pane", state="visible")
    return ui.locator("#user-list > div").filter(has_text=name).first


def test_a_name_only_player_has_no_global_switch(ui):
    _ensure_plain_players(ui, ["gnplain"])        # a name the board left without an ID
    glob = _row(ui, "gnplain").locator(".roster-global")
    expect(glob).to_be_disabled()
    expect(glob).to_have_attribute("title", "Global needs a Player ID")


def test_a_player_with_an_id_keeps_the_switch(ui, live_server):
    words, _ident = generate()
    assert ui.request.post(live_server + "/identity/import", data={"player": "gnkey", "words": words}).ok
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="visible")
    glob = _row(ui, "gnkey").locator(".roster-global")
    expect(glob).to_be_enabled()
    expect(glob).to_have_text("Global ON")            # no stats server here: nothing to ask about
