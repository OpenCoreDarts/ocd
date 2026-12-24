"""One ID = one name on the board's screens: a key holder switches to a guest pass,
and a name with no live proof is the one closed state — locked in the Players
list and setup, Renew opens a guest pass, its Player ID screen offers the way back and never a new ID."""
from playwright.sync_api import expect

from trainer.identity import generate
from trainer.tests.ui.test_player_id_screen import _open_player_id


def _key_for(ui, live_server, name):
    words, ident = generate()
    r = ui.request.post(live_server + "/identity/import", data={"player": name, "words": words})
    assert r.ok, r.text()
    return ident


def test_a_key_holder_switches_to_a_guest_pass_and_keeps_the_name(ui, live_server):
    dialogs = []
    ui.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))
    ident = _key_for(ui, live_server, "swhomer")
    _open_player_id(ui, "swhomer")
    switch = ui.locator("#claim-switch")
    expect(switch).to_be_visible()
    expect(switch).to_have_text("Switch to a guest pass")
    switch.click()
    expect(ui.locator("#claim-switch-say")).to_contain_text("Next time, open Guest pass (QR) here")
    assert dialogs and "Your key leaves this board" in dialogs[0] and "swhomer" in dialogs[0]
    # the same screen now shows the closed state: the way back, and no new ID for this name
    expect(ui.locator("#claim-closed")).to_be_visible()
    expect(ui.locator("#claim-closed-say")).to_contain_text("belongs to a Player ID")
    expect(ui.locator("#claim-new")).to_be_hidden()
    expect(ui.locator("#claim-have")).to_be_visible()
    expect(ui.locator("#claim-switch")).to_be_hidden()
    status = ui.request.get(live_server + "/identity/status?player=swhomer").json()
    assert status["closed"] is True and status["npub"] == ident.npub


def test_a_closed_name_is_locked_in_the_players_list_and_renew_opens_a_guest_pass(ui, live_server):
    _key_for(ui, live_server, "clhomer")
    assert ui.request.post(live_server + "/identity/forget", data={"player": "clhomer"}).ok
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="visible")
    ui.click("#user-chip")
    ui.wait_for_selector("#user-pane", state="visible")
    row = ui.locator("#user-list > div").filter(has_text="clhomer").first
    expect(row).to_contain_text("🔒 needs their ID")
    expect(row.locator(".roster-id")).to_have_count(0)            # no Save ID, no new ID for it
    row.locator(".roster-renew").click()
    expect(ui.locator("#guest-pane")).to_be_visible()


def test_a_plain_player_cannot_be_added_under_a_closed_name(ui, live_server):
    _key_for(ui, live_server, "pbhomer")
    assert ui.request.post(live_server + "/identity/forget", data={"player": "pbhomer"}).ok
    r = ui.request.post(live_server + "/roster", data={"player": "pbhomer"})
    assert r.status == 409 and r.json()["code"] == "name_bound"
