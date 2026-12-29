"""An admin's PIN at the board.

The board is set up over HTTP (an owner, a PIN); the approval happens on the board's own screen."""
import json
import urllib.error
import urllib.request

import pytest
from playwright.sync_api import expect

from trainer import identity
from trainer.tests.test_household import WORDS, _key, member_phone
from trainer.tests.ui.test_guest_pane import _base, _http

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

A = "/api/admin/v1"
PIN = "2580"


def _post(base, path, body, headers=None):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def _protect(ui, name="adowner"):
    """An owner (the first Player ID) with a PIN: the board is PIN-protected."""
    base = _base(ui)
    npub = _http(base, "/identity/new", {"player": name})["npub"]
    assert _post(base, A + "/pin", {"npub": npub, "pin": PIN})[0] == 200
    return npub


def _type(ui, pin):
    for d in pin:
        ui.locator("#pin-pad [data-pin='%s']" % d).click()
    ui.locator("#pin-ok").click()


def unlock_settings_backup(ui):
    """Settings reads GET /backup on open; a PIN board asks before that read."""
    expect(ui.locator("#pin-pane")).to_be_visible()
    expect(ui.locator("#pin-action")).to_have_text("Change the backup folder")
    _type(ui, PIN)
    expect(ui.locator("#pin-pane")).to_be_hidden()


def _words_for(ui, name):
    from trainer.tests.conftest import LIVE_APPS
    LIVE_APPS[_base(ui)].state.ctx.bindings.mark_open([name])           # a name left without an ID
    _http(_base(ui), "/roster", {"player": name})
    ui.locator("#user-chip").click()
    ui.locator("#user-list .roster-row[data-name='%s']" % name).get_by_text("Save ID").click()
    expect(ui.locator("#claim-pane")).to_be_visible()
    ui.locator("#claim-have").click()
    ui.locator("#claim-phrase").fill(WORDS)
    ui.locator("#claim-import-go").click()


def test_a_new_id_is_approved_with_an_admins_pin_naming_the_action(ui):
    _protect(ui)
    _words_for(ui, "adwords")
    expect(ui.locator("#pin-pane")).to_be_visible()
    expect(ui.locator("#pin-action")).to_have_text("Put a Player ID on this board")
    expect(ui.locator("#pin-who .pin-who-btn")).to_have_text(["adowner"])
    expect(ui.locator("#claim-approve")).to_be_hidden()            # no residents to tap any more
    assert _http(_base(ui), "/identity/status?player=adwords")["claimed"] is False
    _type(ui, PIN)
    expect(ui.locator("#pin-pane")).to_be_hidden()
    expect(ui.locator("#claim-restore-msg")).to_contain_text("linked")
    assert _http(_base(ui), "/identity/status?player=adwords")["npub"] == identity.from_mnemonic(WORDS).npub


def test_a_tap_on_a_name_approves_nothing(ui):
    """The household sheet lists the admins; tapping the name opens the pad and approves nothing."""
    owner = _protect(ui)
    ui.locator("#user-chip").click()
    ui.locator("#user-household-go").click()
    expect(ui.locator("#guest-url")).to_contain_text("/g/")
    nonce = ui.locator("#guest-url").inner_text().rsplit("/g/", 1)[1].strip()
    base = _base(ui)
    ch = _http(base, "/api/guest/v1/challenge/%s" % nonce)
    _http(base, "/api/guest/v1/accept", {"nonce": nonce, "event": member_phone(ch, name="adbea", parent=_key("m"))})
    expect(ui.locator("#guest-residents-say")).to_have_text("An admin approves: tap your name, then type your PIN")
    tap = ui.locator("#guest-resident-list .resident-tap")
    expect(tap).to_have_count(1)
    assert tap.get_attribute("data-npub") == owner
    tap.click()
    expect(ui.locator("#pin-pane")).to_be_visible()
    expect(ui.locator("#pin-action")).to_have_text("Add someone who lives here")
    ui.locator("#pin-close").click()                                    # a tap alone: nothing
    expect(ui.locator("#pin-pane")).to_be_hidden()
    assert _http(base, "/identity/status?player=adbea").get("household") is not True
    tap.click()
    _type(ui, PIN)
    expect(ui.locator("#guest-pane")).to_be_hidden()
    assert _http(base, "/identity/status?player=adbea")["household"] is True


def test_five_wrong_pins_say_when_to_try_again(ui):
    _protect(ui)
    _words_for(ui, "adwait")
    expect(ui.locator("#pin-pane")).to_be_visible()
    for _ in range(4):
        _type(ui, "0000")
        expect(ui.locator("#pin-msg")).to_have_text("Wrong PIN. Try again.")
    _type(ui, "0000")
    expect(ui.locator("#pin-msg")).to_have_text("Wrong PIN. Try again in 1 minute.")
    _type(ui, PIN)                                                      # even the right one waits
    expect(ui.locator("#pin-msg")).to_contain_text("Try again in")
    assert _http(_base(ui), "/identity/status?player=adwait")["claimed"] is False


def test_one_pin_serves_the_next_approval_too(ui):
    """Nobody types a PIN twice in a row: it stays open on this screen."""
    _protect(ui)
    _words_for(ui, "adwords")
    _type(ui, PIN)
    expect(ui.locator("#claim-restore-msg")).to_contain_text("linked")
    assert ui.evaluate("fetch('/api/admin/v1/state').then(r => r.json())")["pin_keep_s"] == 900
    ui.locator("#claim-close").click()
    if ui.locator("#user-pane").is_visible():
        ui.locator("#user-close").click()
    ui.locator("#start-settings").click()
    expect(ui.locator("#admins-open")).to_have_text(
        "adowner's PIN stays open on this screen until 15 minutes pass without a tap. Lock ends it now.")
    expect(ui.locator("#pin-pane")).to_be_hidden()
    ui.locator("#admins-lock").click()
    expect(ui.locator("#admins-open")).to_be_hidden()


def test_removing_a_player_asks_every_time_and_cancel_removes_nothing(ui):
    _protect(ui)
    _words_for(ui, "adwords")
    _type(ui, PIN)
    expect(ui.locator("#claim-restore-msg")).to_contain_text("linked")
    ui.locator("#claim-close").click()
    base = _base(ui)
    if not ui.locator("#user-pane").is_visible():
        ui.locator("#user-chip").click()
    ui.on("dialog", lambda d: d.accept())
    remove = ui.locator("#user-list .roster-row[data-name='adwords'] .roster-rm")
    remove.click()
    expect(ui.locator("#pin-action")).to_have_text("Remove a Player ID from this board")
    expect(ui.locator("#pin-msg")).to_have_text("This asks for a PIN every time. Enter adowner's PIN")
    ui.locator("#pin-close").click()
    expect(ui.locator("#user-msg")).to_contain_text("nothing removed")
    assert _http(base, "/identity/status?player=adwords")["claimed"] is True
    expect(remove).to_be_visible()
    remove.click()
    with ui.expect_request("**/api/admin/v1/unlock") as sent:
        _type(ui, PIN)
    assert sent.value.post_data_json["action"] == "identity_forget", "the board has to know what the PIN is for"
    expect(remove).to_have_count(0)
    assert _http(base, "/identity/status?player=adwords")["claimed"] is False
