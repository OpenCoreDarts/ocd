"""Lock the board's screens on Play."""
import pytest
from playwright.sync_api import expect

from trainer import identity
from trainer.tests.ui.test_admin_pin import A, PIN, _post, _protect, _type, unlock_settings_backup
from trainer.tests.ui.test_admins_card import _new_pin, _start
from trainer.tests.ui.test_guest_pane import _base, _http

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")


def _legacy(ui, pin):
    for d in pin:
        ui.locator("#pin-pad [data-pin='%s']" % d).click()


def _settings_through_the_tablet_lock(ui, pin):
    """From Play under the tablet's own lock: leave Play, then open Settings, each with the old PIN."""
    ui.get_by_role("button", name="Trainer").first.click()
    expect(ui.locator("#pin-title")).to_have_text("Enter PIN to leave Play")
    _legacy(ui, pin)
    expect(ui.locator("#start")).to_be_visible()
    ui.click("#start-settings")
    expect(ui.locator("#pin-title")).to_have_text("Enter PIN for Settings")
    _legacy(ui, pin)                                                     # checked here, 4 digits, no OK
    expect(ui.locator("#settings-pane")).to_be_visible()


def _reload(ui):
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="visible", timeout=10_000)
    _start(ui)


def test_without_a_pin_on_the_board_the_old_lock_stays_on_this_tablet_and_says_so(ui):
    _start(ui)
    ui.click("#start-settings")
    expect(ui.locator("#guest-lock-line")).to_contain_text("Set a PIN in Admins first")
    ui.locator("#set-guest-lock").click()
    _legacy(ui, "1357")
    _legacy(ui, "1357")
    expect(ui.locator("#settings-pane")).to_be_hidden()                 # it lands on Play, as before
    _settings_through_the_tablet_lock(ui, "1357")
    expect(ui.locator("#guest-lock-line")).to_have_text(
        "This lock is on this tablet only. Set a PIN in Admins to lock every screen of the board.")
    assert _http(_base(ui), A + "/state")["lock_on_play"] is False


def test_turning_the_boards_lock_on_asks_an_admins_pin(ui):
    _protect(ui)
    _reload(ui)
    ui.click("#start-settings")
    unlock_settings_backup(ui)                                           # GET /backup asks first
    expect(ui.locator("#guest-lock-line")).to_contain_text("Locks every screen of this board on Play")
    ui.locator("#set-guest-lock").click()
    # the backup read already opened this Settings visit, so the lock asks no second PIN
    expect(ui.locator("#settings-pane")).to_be_hidden()
    assert _http(_base(ui), A + "/state")["lock_on_play"] is True


def test_the_boards_lock_lets_a_screen_off_play_with_an_admins_pin(ui):
    owner = _protect(ui)
    base = _base(ui)
    tok = _post(base, A + "/unlock", {"npub": owner, "pin": PIN})[1]["token"]
    assert _post(base, A + "/lock_on_play", {"on": True}, {"X-OCD-Admin": tok})[0] == 200
    ui.reload(wait_until="domcontentloaded")
    # a screen that reloads lands on Play, as under the tablet's lock
    expect(ui.locator("#play-root")).to_be_visible(timeout=10_000)
    expect(ui.locator("#start")).to_be_hidden()
    ui.get_by_role("button", name="Trainer").first.click()
    expect(ui.locator("#pin-pane")).to_be_visible()
    expect(ui.locator("#pin-action")).to_have_text("Leave Play")
    _type(ui, "0000")
    expect(ui.locator("#pin-msg")).to_have_text("Wrong PIN. Try again.")
    expect(ui.locator("#settings-pane")).to_be_hidden()
    expect(ui.locator("#start")).to_be_hidden()
    _type(ui, PIN)
    expect(ui.locator("#start")).to_be_visible()                     # off Play, for 10 minutes
    ui.click("#start-settings")
    expect(ui.locator("#settings-pane")).to_be_visible()             # no second PIN in that time


def test_an_armed_tablet_lock_moves_to_the_board_when_the_owner_sets_a_pin(ui):
    """The old 4-digit PIN is asked once and never sent; the tablet lock clears only after the
    board confirmed Lock on Play."""
    _http(_base(ui), "/identity/new", {"player": "adowner"})
    _start(ui)
    ui.evaluate("() => { localStorage.setItem('dt_guest_lock', '1'); localStorage.setItem('dt_guest_pin', '1357') }")
    ui.reload(wait_until="domcontentloaded")                             # an armed tablet lock lands on Play
    expect(ui.get_by_role("button", name="Trainer").first).to_be_visible(timeout=10_000)
    _settings_through_the_tablet_lock(ui, "1357")                        # today's lock, as before
    ui.locator("#admins-list .admins-row").filter(has_text="adowner").locator("[data-act='set_pin']").click()
    _new_pin(ui, PIN)
    expect(ui.locator("#pin-title")).to_have_text("Enter the old lock PIN")
    _legacy(ui, "1357")
    expect(ui.locator("#admins-msg")).to_contain_text("Lock on Play is on for every screen of this board")
    assert _http(_base(ui), A + "/state")["lock_on_play"] is True
    assert ui.evaluate("() => localStorage.getItem('dt_guest_lock')") is None


def test_a_tablet_lock_left_on_a_board_that_got_a_pin_elsewhere_moves_from_the_card(ui):
    """The PIN was set on another screen; this tablet's old lock is not stranded."""
    _start(ui)
    ui.evaluate("() => { localStorage.setItem('dt_guest_lock', '1'); localStorage.setItem('dt_guest_pin', '1357') }")
    _protect(ui)                                                         # the PIN, set over HTTP
    ui.reload(wait_until="domcontentloaded")
    expect(ui.get_by_role("button", name="Trainer").first).to_be_visible(timeout=10_000)
    _settings_through_the_tablet_lock(ui, "1357")
    unlock_settings_backup(ui)                                           # GET /backup asks first
    move = ui.locator("#set-guest-lock-move")
    expect(move).to_be_visible()
    move.click()
    expect(ui.locator("#pin-title")).to_have_text("Enter the old lock PIN")
    _legacy(ui, "1357")
    # the backup read already opened this Settings visit, so the lock asks no second admin PIN
    expect(ui.locator("#guest-lock-msg")).to_have_text("This tablet's lock is the board's Lock on Play now.")
    assert ui.evaluate("() => localStorage.getItem('dt_guest_lock')") is None
    assert _http(_base(ui), A + "/state")["lock_on_play"] is True
    expect(move).to_be_hidden()
