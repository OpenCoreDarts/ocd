"""Game setup: "Add ID" offers a scan or a new ID, and Ranked waits for both IDs.

should be reframed ("add id"), and "it should offer the scan
or go to user manager to create a new id". And: "Ranked can only work with authentication."
"""
from playwright.sync_api import expect

from trainer.tests.ui.test_setup_roster import _ensure_plain_players as _ensure_players
from trainer.tests.ui.setup_helpers import fill_slot


def _open_501(page):
    page.locator("#modes button").filter(has_text="501").first.click()
    page.wait_for_selector("#setup-pane", state="visible")


def test_add_id_offers_scan_or_a_new_id_and_returns_to_setup(ui):
    _ensure_players(ui, ["idalice", "idbob"])
    _open_501(ui)
    ui.locator(".setup-n[data-n='2']").click()
    fill_slot(ui, 0, "idalice")
    fill_slot(ui, 1, "idbob")
    default_player = ui.locator("#name").input_value()

    btn = ui.locator(".slot-id[data-slot='1']")
    expect(btn).to_have_text("Add ID")
    btn.click()
    pop = ui.locator("#idpop-1")
    expect(pop.get_by_text("Scan my ID code")).to_be_visible()
    pop.get_by_text("Create a new ID").click()

    # the user manager's Player ID screen, for THIS player, on top of setup
    expect(ui.locator("#claim-pane")).to_be_visible()
    expect(ui.locator("#name")).to_have_value("idbob")
    ui.click("#claim-new")
    expect(ui.locator("#claim-words")).to_be_visible()
    ui.click("#claim-done")

    # back on setup: the names are still there, the button is a quiet status, and creating
    # player 2's ID did not make player 2 this tablet's default player
    expect(ui.locator("#claim-pane")).to_be_hidden()
    expect(ui.locator("#setup-pane")).to_be_visible()
    expect(ui.locator("#slot-1")).to_have_value("idbob")
    expect(btn).to_have_text("ID ✓")
    expect(ui.locator("#name")).to_have_value(default_player)


def test_ranked_is_locked_until_both_players_have_an_id(ui):
    _ensure_players(ui, ["rkalice", "rkbob"])
    _open_501(ui)
    ui.locator(".setup-n[data-n='2']").click()
    fill_slot(ui, 0, "rkalice")
    fill_slot(ui, 1, "rkbob")

    sw = ui.locator("#setup-ranked")
    expect(sw).to_be_disabled()
    expect(sw).not_to_be_checked()
    expect(ui.locator("#setup-ranked-note")).to_contain_text("Player ID for both players")
    # a plain game is on offer meanwhile: the starting score, no legs, no "who throws first"
    expect(ui.locator("[data-opt='start']")).to_be_visible()
    expect(ui.locator("[data-opt='legs']")).to_have_count(0)
    expect(ui.locator("[data-opt='starter']")).to_have_count(0)


def _open_add_id(ui, names):
    _ensure_players(ui, names)
    _open_501(ui)
    ui.locator(".setup-n[data-n='2']").click()
    fill_slot(ui, 0, names[0])
    fill_slot(ui, 1, names[1])
    ui.locator(".slot-id[data-slot='1']").click()
    return ui.locator("#idpop-1")


def test_add_id_offers_scan_type_or_create(ui):
    pop = _open_add_id(ui, ["twalice", "twbob"])
    expect(pop.get_by_text("Scan my ID code")).to_be_visible()
    expect(pop.get_by_text("⌨ Type my 12 words")).to_be_visible()
    expect(pop.get_by_text("Create a new ID")).to_be_visible()


def test_type_my_words_opens_the_import_box_and_returns_to_setup(ui):
    pop = _open_add_id(ui, ["tyalice", "tybob"])
    pop.get_by_text("⌨ Type my 12 words").click()
    expect(ui.locator("#claim-import")).to_be_visible()
    expect(ui.locator("#claim-phrase")).to_be_focused()
    expect(ui.locator("#claim-who")).to_have_text("tybob")
    ui.click("#claim-import-back")
    ui.click("#claim-close")
    expect(ui.locator("#setup-pane")).to_be_visible()
    expect(ui.locator("#slot-0")).to_have_value("tyalice")
    expect(ui.locator("#slot-1")).to_have_value("tybob")


def test_a_setup_scan_error_survives_a_tap(ui, tmp_path):
    pop = _open_add_id(ui, ["scalice", "scbob"])
    ui.route("**/identity/scan", lambda route: route.fulfill(
        status=422, content_type="application/json",
        body='{"detail": "That is your public address. It can\'t sign you in.", "code": "npub"}'))
    photo = tmp_path / "code.png"
    photo.write_bytes(bytes.fromhex(
        "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
        "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"))
    with ui.expect_file_chooser() as fc:
        pop.get_by_text("Scan my ID code").click()
    fc.value.set_files(str(photo))
    msg = ui.locator("#setup-msg")
    expect(msg).to_contain_text("public address")
    ui.locator("#setup-title").click()
    expect(msg).to_contain_text("public address")


def test_a_key_scanned_from_setup_on_an_empty_board_reaches_the_tick(ui, tmp_path):
    pop = _open_add_id(ui, ["kyalice", "kybob"])
    ui.route("**/identity/scan", lambda route: route.fulfill(
        status=409, content_type="application/json",
        body='{"detail": "x", "code": "confirm_own_board", "npub": "npub1' + "a" * 54 + 'wxyz",'
             ' "notice": "This gives this board permanent permission to play and upload as you.'
             ' Only do this on your own board."}'))
    photo = tmp_path / "code.png"
    photo.write_bytes(bytes.fromhex(
        "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
        "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"))
    with ui.expect_file_chooser() as fc:
        pop.get_by_text("Scan my ID code").click()
    fc.value.set_files(str(photo))
    expect(ui.locator("#claim-confirm")).to_be_visible()
    expect(ui.locator("#claim-confirm-notice")).to_contain_text("Only do this on your own board.")
    expect(ui.locator("#claim-confirm-go")).to_be_disabled()
    ui.click("#claim-import-back")
    ui.click("#claim-close")
    expect(ui.locator("#setup-pane")).to_be_visible()


def test_back_from_the_key_step_shows_the_right_player(ui, tmp_path, live_server):
    """the confirmation opened from setup must paint ITS player — going back
    must not show the heading and linked address another player left on the screen."""
    from trainer.identity import generate
    words, _i = generate()
    ui.request.post(live_server + "/identity/import", data={"player": "bkalice", "words": words})
    # paint alice's linked Player ID screen once, then close it
    _ensure_players(ui, ["bkalice"])
    ui.click("#user-chip")
    ui.locator("#user-list > div").filter(has_text="bkalice").first.locator(".roster-id").click()
    expect(ui.locator("#claim-linked")).to_be_visible()
    ui.click("#claim-close")
    ui.click("#user-close")          # opened from the players list, it closed back to it
    pop = _open_add_id(ui, ["bkalice", "bkbob"])
    ui.route("**/identity/scan", lambda route: route.fulfill(
        status=409, content_type="application/json",
        body='{"detail": "x", "code": "confirm_own_board", "npub": "npub1' + "a" * 54 + 'wxyz",'
             ' "notice": "n"}'))
    photo = tmp_path / "code.png"
    photo.write_bytes(bytes.fromhex(
        "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
        "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"))
    with ui.expect_file_chooser() as fc:
        pop.get_by_text("Scan my ID code").click()
    fc.value.set_files(str(photo))
    expect(ui.locator("#claim-confirm")).to_be_visible()
    ui.click("#claim-import-back")
    expect(ui.locator("#claim-who")).to_have_text("bkbob")
    expect(ui.locator("#claim-linked")).to_be_hidden()


def test_a_name_error_clears_once_the_name_is_typed(ui):
    """Errors stay through a tap, but typing in a field answers them."""
    _ensure_players(ui, ["nealice"])
    _open_501(ui)
    ui.locator(".setup-n[data-n='2']").click()
    fill_slot(ui, 0, "nealice")
    from trainer.tests.ui.setup_helpers import open_slot
    open_slot(ui, 1)
    ui.locator(".slot-id[data-slot='1']").click()
    msg = ui.locator("#setup-msg")
    expect(msg).to_contain_text("Name this player first")
    ui.locator("#setup-title").click()
    expect(msg).to_contain_text("Name this player first")      # a tap does not wipe it
    ui.locator("#slot-1").type("nebob")
    expect(msg).to_have_text("")


def test_the_scan_progress_line_is_gone_after_the_hand_off(ui, tmp_path):
    pop = _open_add_id(ui, ["sgalice", "sgbob"])
    ui.route("**/identity/scan", lambda route: route.fulfill(
        status=409, content_type="application/json",
        body='{"detail": "x", "code": "confirm_own_board", "npub": "npub1' + "a" * 54 + 'wxyz", "notice": "n"}'))
    photo = tmp_path / "code.png"
    photo.write_bytes(bytes.fromhex(
        "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
        "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"))
    with ui.expect_file_chooser() as fc:
        pop.get_by_text("Scan my ID code").click()
    fc.value.set_files(str(photo))
    expect(ui.locator("#claim-confirm")).to_be_visible()
    expect(ui.locator("#setup-msg")).to_have_text("")
