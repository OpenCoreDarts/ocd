"""Change my name: a player with an ID on the board changes their
board name on their Player ID screen; the old name and its games stay theirs (an alias), and a name
already on the board is refused in the screen's own words."""
from playwright.sync_api import expect

from trainer.identity import generate
from trainer.tests.ui.test_player_id_screen import _open_player_id


def _key_for(ui, live_server, name):
    words, ident = generate()
    assert ui.request.post(live_server + "/identity/import", data={"player": name, "words": words}).ok
    return ident


def test_a_key_holder_changes_their_name_and_keeps_the_old_one(ui, live_server):
    ident = _key_for(ui, live_server, "rnhomer")
    _open_player_id(ui, "rnhomer")
    ui.click("#claim-rename")
    ui.fill("#claim-rename-name", "rnmax")
    ui.click("#claim-rename-go")
    expect(ui.locator("#claim-who")).to_have_text("rnmax")
    expect(ui.locator("#claim-rename-msg")).to_contain_text("Your games as rnhomer stay yours")
    st = ui.request.get(live_server + "/identity/status?player=rnmax").json()
    assert st["claimed"] is True and st["npub"] == ident.npub
    old = ui.request.get(live_server + "/identity/status?player=rnhomer").json()
    assert old["closed"] is True and old["npub"] == ident.npub


def test_a_name_already_on_the_board_is_refused_in_plain_words(ui, live_server):
    _key_for(ui, live_server, "rnann")
    assert ui.request.post(live_server + "/roster", data={"player": "rncarla"}).ok
    _open_player_id(ui, "rnann")
    ui.click("#claim-rename")
    ui.fill("#claim-rename-name", "rncarla")
    ui.click("#claim-rename-go")
    expect(ui.locator("#claim-rename-msg")).to_have_text("That name is already on this board.")
    expect(ui.locator("#claim-who")).to_have_text("rnann")


def test_a_player_without_an_id_has_no_rename(ui):
    # every added player gets an ID; `plain` builds one without
    _open_player_id(ui, "rnplain", plain=True)
    expect(ui.locator("#claim-rename-box")).to_be_hidden()


def test_a_change_of_capitals_sticks_and_keeps_everything_else(ui, live_server):
    """the head and
    the Players list show Camille, the screen says so, and the ID and the games are the same as before
    (the same name, shown with its capitals; no alias, nothing freed)."""
    ident = _key_for(ui, live_server, "rncase")
    _open_player_id(ui, "rncase")
    ui.click("#claim-rename")
    ui.fill("#claim-rename-name", "Rncase")
    ui.click("#claim-rename-go")
    expect(ui.locator("#claim-rename-msg")).to_have_text("Name changed to Rncase.")
    expect(ui.locator("#claim-who")).to_have_text("Rncase")
    for name in ("Rncase", "rncase"):
        st = ui.request.get(live_server + "/identity/status?player=" + name).json()
        assert st["claimed"] is True and st["npub"] == ident.npub and not st.get("closed")
    ui.click("#claim-close")
    if not ui.locator("#user-pane").is_visible():
        ui.click("#user-chip")
    # the list is redrawn after ✕: wait for it, then no lower-case row is left
    ui.wait_for_function("""() => [...document.querySelectorAll('#user-list .roster-name')]
        .some(e => e.textContent.trim() === 'Rncase')""", timeout=5000)
    names = ui.locator("#user-list .roster-name").all_text_contents()
    assert "rncase" not in names, names
