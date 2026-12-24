"""The Player ID screen: it says whose ID it is, a refused
code says what it was, restore is a button, a raw key on a board needs the tick."""
from playwright.sync_api import expect

from trainer.identity import generate
from trainer.tests.ui.test_setup_roster import _ensure_players


def _open_player_id(ui, name, plain=False):
    """`plain`: a player WITHOUT an ID (every added player now gets one)."""
    if plain:
        from trainer.tests.ui.test_setup_roster import _ensure_plain_players
        _ensure_plain_players(ui, [name])
    _ensure_players(ui, [name])
    ui.click("#user-chip")
    ui.wait_for_selector("#user-pane", state="visible")
    row = ui.locator("#user-list > div").filter(has_text=name).first
    row.locator(".roster-id").click()
    expect(ui.locator("#claim-pane")).to_be_visible()


def _other_words(ui):
    """A board-made ID (every added player has one): other words go in through More → Use a
    different ID. "I already have one" is only for a player without an ID."""
    ui.click("#claim-more > summary")
    ui.click("#claim-other")
    expect(ui.locator("#claim-import")).to_be_visible()


def _expect_restore(ui):
    """Restore history from central is a button under More."""
    expect(ui.locator("#claim-more")).to_be_visible()
    if ui.locator("#claim-more").get_attribute("open") is None:
        ui.click("#claim-more > summary")
    expect(ui.locator("#claim-restore")).to_be_visible()


def test_a_linked_player_sees_name_address_and_restore(ui_attached):
    """An attached board (/). The default live server is detached, and hides Restore."""
    words, ident = generate()
    _open_player_id(ui_attached, "lkann", plain=True)
    expect(ui_attached.locator("#claim-who")).to_have_text("lkann")
    expect(ui_attached.locator("#claim-restore")).to_be_hidden()
    ui_attached.click("#claim-have")
    ui_attached.fill("#claim-phrase", words)
    ui_attached.click("#claim-import-go")
    expect(ui_attached.locator("#claim-init")).to_be_visible()
    expect(ui_attached.locator("#claim-npub")).to_have_text("ID ✓")      # the head says ID ✓
    assert ui_attached.locator("#claim-npub").get_attribute("data-full") == ident.npub
    _expect_restore(ui_attached)
    expect(ui_attached.locator("#claim-restore-msg")).to_have_text("Player ID linked ✓")


def test_importing_an_id_does_not_prompt_for_restore(ui_attached):
    """An attached board (/). The default live server is detached, and hides Restore."""
    dialogs = []
    ui_attached.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
    words, _ident = generate()
    _open_player_id(ui_attached, "nrann")
    _other_words(ui_attached)
    ui_attached.fill("#claim-phrase", words)
    ui_attached.click("#claim-import-go")
    _expect_restore(ui_attached)
    assert dialogs == []


def test_a_public_address_is_refused_in_plain_words(ui):
    _w, ident = generate()
    _open_player_id(ui, "pbann")
    _other_words(ui)
    ui.fill("#claim-phrase", ident.npub)
    ui.click("#claim-import-go")
    expect(ui.locator("#claim-import-msg")).to_have_text("That is your public address. It can't sign you in.")


def test_a_key_on_an_empty_board_needs_the_tick(ui_attached):
    """An attached board (/). The default live server is detached, and hides Restore."""
    _w, ident = generate()
    _open_player_id(ui_attached, "kfann")
    _other_words(ui_attached)
    ui_attached.fill("#claim-phrase", ident.nsec)
    ui_attached.click("#claim-import-go")
    expect(ui_attached.locator("#claim-confirm-notice")).to_have_text(
        "This gives this board permanent permission to play and upload as you. Only do this on your own board.")
    expect(ui_attached.locator("#claim-confirm-npub")).to_have_text(ident.npub[:13] + "…" + ident.npub[-4:])
    go = ui_attached.locator("#claim-confirm-go")
    expect(go).to_be_disabled()
    ui_attached.check("#claim-confirm-tick")
    expect(go).to_be_enabled()
    go.click()
    _expect_restore(ui_attached)


def test_a_key_on_a_board_with_a_player_is_refused(ui, live_server):
    words, _i = generate()
    ui.request.post(live_server + "/identity/import", data={"player": "kpfirst", "words": words})
    _w, ident = generate()
    _open_player_id(ui, "kpsecond")
    _other_words(ui)
    ui.fill("#claim-phrase", ident.nsec)
    ui.click("#claim-import-go")
    expect(ui.locator("#claim-import-msg")).to_have_text(
        "That is your private key. Don't put it on a board that isn't yours — use a guest pass.")
    expect(ui.locator("#claim-confirm")).to_be_hidden()


def test_the_scan_input_does_not_force_a_camera(ui):
    assert ui.locator("#claim-scan-file").get_attribute("capture") is None


def test_a_double_tap_on_put_my_key_sends_one_request(ui_attached):
    """An attached board (/). The default live server is detached, and hides Restore."""
    _w, ident = generate()
    _open_player_id(ui_attached, "dtann")
    _other_words(ui_attached)
    ui_attached.fill("#claim-phrase", ident.nsec)
    ui_attached.click("#claim-import-go")
    ui_attached.check("#claim-confirm-tick")
    sent = []

    def slow(route):
        sent.append(route.request.url)
        import time
        time.sleep(0.4)
        route.continue_()
    ui_attached.route("**/identity/import", slow)
    ui_attached.locator("#claim-confirm-go").dblclick()
    _expect_restore(ui_attached)
    assert len(sent) == 1
