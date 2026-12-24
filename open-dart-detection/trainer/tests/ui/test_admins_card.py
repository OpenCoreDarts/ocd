"""Settings → Admins and the one-time owner line."""
import pytest
from playwright.sync_api import expect

from trainer import identity
from trainer.tests.ui.test_admin_pin import A, PIN, _post, _protect, _type, unlock_settings_backup
from trainer.tests.ui.test_guest_pane import _base, _http

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")


def _start(ui):
    if ui.locator("#user-pane").is_visible():
        ui.click("#user-close")
    return ui


def _settings(ui):
    _start(ui)
    ui.click("#start-settings")
    expect(ui.locator("#settings-pane")).to_be_visible()
    expect(ui.locator("#admins-section")).to_be_visible()


def _new_pin(ui, pin):
    _type(ui, pin)
    expect(ui.locator("#pin-title")).to_have_text("Enter the same PIN again")
    _type(ui, pin)


def test_a_new_board_names_its_owner_once_and_suggests_a_pin(ui):
    """The card sits inline on Players, with Set PIN and Not now; Not now ends it for good."""
    _http(_base(ui), "/identity/new", {"player": "adowner"})
    _start(ui)
    ui.locator("#user-chip").click()
    line = ui.locator("#user-admin-line")
    expect(line).to_contain_text("adowner owns this board. Set a PIN so only admins can add Player IDs "
                                 "and change board settings.")
    expect(line.get_by_role("button")).to_have_text(["Set PIN", "Not now"])
    line.get_by_text("Not now").click()
    expect(line).to_be_hidden()
    assert _http(_base(ui), A + "/state")["lines"] == []
    assert _http(_base(ui), A + "/state")["protected"] is False


def test_set_pin_from_the_owner_line_protects_the_board(ui):
    _http(_base(ui), "/identity/new", {"player": "adowner"})
    _start(ui)
    ui.locator("#user-chip").click()
    ui.locator("#user-admin-line").get_by_text("Set PIN").click()
    expect(ui.locator("#pin-title")).to_have_text("adowner: choose a PIN")
    _new_pin(ui, PIN)
    expect(ui.locator("#pin-pane")).to_be_hidden()
    expect(ui.locator("#user-admin-line")).to_be_hidden()
    s = _http(_base(ui), A + "/state")
    assert s["protected"] is True and s["admins"][0]["has_pin"] is True


def test_the_card_names_the_owner_and_adds_an_admin_with_one_pin_for_the_visit(ui):
    owner = _protect(ui)
    base = _base(ui)
    tok = _post(base, A + "/unlock", {"npub": owner, "pin": PIN})[1]["token"]
    st, body = _post(base, "/identity/new", {"player": "adsecond"}, {"X-OCD-Admin": tok})
    assert st == 200, body
    _settings(ui)
    unlock_settings_backup(ui)                                           # GET /backup asks first
    expect(ui.locator("#admins-owner")).to_have_text("Owner: adowner")
    expect(ui.locator("#admins-list .admins-row")).to_have_count(1)
    expect(ui.locator("#admins-list")).to_contain_text("PIN set")
    ui.locator("#admins-add").click()
    ui.locator("#admins-pick .admins-btn").filter(has_text="adsecond").click()
    # the backup read already opened this Settings visit, so Add admin asks no second PIN
    expect(ui.locator("#pin-title")).to_have_text("adsecond: choose a PIN")
    _new_pin(ui, "13579")
    expect(ui.locator("#admins-msg")).to_have_text("adsecond is an admin, with a PIN.")
    expect(ui.locator("#admins-list .admins-row")).to_have_count(2)
    # the same visit: Make owner asks no second PIN
    ui.once("dialog", lambda d: d.accept())
    ui.locator("#admins-list .admins-row[data-npub]").filter(has_text="adsecond").locator("[data-act='make_owner']").click()
    expect(ui.locator("#admins-owner")).to_have_text("Owner: adsecond")
    expect(ui.locator("#pin-pane")).to_be_hidden()
    # Lock ends the visit's session: the next change asks again
    ui.locator("#admins-lock").click()
    expect(ui.locator("#admins-msg")).to_have_text("Locked. The next change asks for a PIN again.")


def test_who_owns_this_board_pick_your_name(ui):
    """A board where nobody owns it yet; a tap on the board's own screen sets it (claimed)."""
    _http(_base(ui), "/roster", {"player": "adkid"})                   # a board-made ID, never an owner by itself
    _settings(ui)
    expect(ui.locator("#admins-owner")).to_have_text("Who owns this board? Pick your name.")
    ui.locator("#admins-claim .admins-btn").filter(has_text="adkid").click()
    expect(ui.locator("#admins-owner")).to_have_text("Owner: adkid")
    assert _http(_base(ui), A + "/state")["owner"]["how"] == "claimed"


def test_a_reset_on_the_pi_is_said_once(ui):
    from trainer import admin_reset
    from trainer.tests.conftest import LIVE_APPS
    _protect(ui)
    out = LIVE_APPS[_base(ui)].state.ctx.out_dir
    assert admin_reset.main(["--out-dir", out, "--rig-id", "x", "--clear-pins"]) == 0
    _settings(ui)
    line = ui.locator("#admins-lines .admins-line[data-line='reset']")
    expect(line).to_contain_text("Admins were reset on the Pi.")
    line.get_by_text("OK").click()
    expect(line).to_have_count(0)
