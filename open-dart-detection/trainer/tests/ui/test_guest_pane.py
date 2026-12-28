"""Guest passes in game setup.

The visitor's phone is played over HTTP with the helper `phone()`: it reads the board's
challenge and posts a signed pass to /api/guest/v1/accept, as a real phone on the same Wi-Fi would.
The nonce is read off the waiting screen's address, the way the phone gets it from the QR.
"""
import json
import re
import urllib.request

import pytest
from playwright.sync_api import expect

from trainer import identity
from trainer.tests.test_guest_endpoints import _parent, phone
from trainer.tests.ui.setup_helpers import open_name, play_options, play_ranked
from trainer.tests.ui.test_setup_roster import _ensure_players

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")


def _http(base, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, headers={"Content-Type": "application/json"},
                                 method="GET" if body is None else "POST")
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read() or b"null")


def _base(ui):
    return ui.evaluate("location.origin")


def _setup_501(ui, first="gpalice"):
    """501's setup, opened on `first`."""
    _ensure_players(ui, [first])
    ui.locator("#modes button").filter(has_text="501").first.click()
    ui.wait_for_selector("#setup-pane", state="visible")


def _setup_guest(ui, first="gpalice"):
    """501's setup with the player's name cleared: the card waits for a name."""
    _setup_501(ui, first)
    open_name(ui)
    ui.fill("#slot-0", "")


def _open_guest(ui):
    ui.locator("#slot-id").click()
    ui.locator("#idpop").get_by_text("🎟 Guest pass").click()
    expect(ui.locator("#guest-pane")).to_be_visible()
    expect(ui.locator("#guest-url")).to_contain_text("/g/")
    return ui.locator("#guest-url").inner_text().rsplit("/g/", 1)[1].strip()


def _arrive(ui, nonce, name="Jöhn", seed="visitor"):
    base = _base(ui)
    ch = _http(base, "/api/guest/v1/challenge/%s" % nonce)
    assert _http(base, "/api/guest/v1/accept",
                 {"nonce": nonce, "event": phone(ch, name=name, parent=_parent(seed))}) == {"ok": True}
    expect(ui.locator("#guest-arrived")).to_be_visible()


def test_guest_pass_opens_the_waiting_screen_with_digits_and_a_code(ui):
    _setup_guest(ui)
    _open_guest(ui)
    expect(ui.locator("#guest-pane h2")).to_contain_text("Waiting for a guest")
    expect(ui.locator("#guest-digits")).to_have_text(re.compile(r"^\d{4}$"))
    expect(ui.locator("#guest-pane")).to_contain_text("On this Wi-Fi: scan with your phone")
    # the app's way in, said beside the camera's; no product name
    expect(ui.locator("#guest-app-way")).to_be_visible()
    expect(ui.locator("#guest-app-way")).to_have_text('Or in your Player ID app: tap "Play on a board".')
    expect(ui.locator("#guest-pane")).to_contain_text("Phone has no network? Scan its reply code")
    expect(ui.locator("#guest-left")).to_contain_text("s left")


def test_guest_pass_opens_without_a_name(ui):
    _setup_guest(ui, "gealice")
    _open_guest(ui)


def test_the_other_add_id_entries_still_need_a_name(ui):
    _setup_guest(ui, "gnalice")
    ui.locator("#slot-id").click()
    pop = ui.locator("#idpop")
    expect(pop.get_by_text("🎟 Guest pass")).to_be_enabled()
    expect(pop.get_by_text("Scan my ID code")).to_be_disabled()
    expect(pop.get_by_text("Create a new ID")).to_be_disabled()


def test_an_arrival_asks_the_host_and_fills_the_slot_only_on_add(ui):
    _setup_guest(ui, "gaalice")
    nonce = _open_guest(ui)
    _arrive(ui, nonce)
    expect(ui.locator("#guest-who")).to_contain_text("Jöhn")
    expect(ui.locator("#guest-who")).to_contain_text("add as guest?")
    assert "Jöhn" not in ui.locator("#setup-slots").inner_text()        # nothing filled yet
    ui.click("#guest-add")
    expect(ui.locator("#guest-pane")).to_be_hidden()
    expect(ui.locator("#setup-slots")).to_contain_text("Jöhn")


def test_the_slot_says_how_long_the_guest_has_left(ui):
    _setup_guest(ui, "gcalice")
    _arrive(ui, _open_guest(ui))
    ui.click("#guest-add")
    slot = ui.locator("#slot-id")
    # rule: the time left, as short as it gets, kept current by lib/guest_clock.ts
    expect(slot).to_have_text(re.compile(r"^🔑 (\d+h \d+m|\d+m|<1m)$"))
    expect(slot).to_have_attribute("data-guest-exp", re.compile(r"^\d+$"))


def test_not_them_keeps_the_slot_empty(ui):
    _setup_guest(ui, "gtalice")
    _arrive(ui, _open_guest(ui))
    ui.click("#guest-not")
    expect(ui.locator("#guest-wait")).to_be_visible()
    expect(ui.locator("#guest-arrived")).to_be_hidden()
    ui.click("#guest-close")
    assert "Jöhn" not in ui.locator("#setup-slots").inner_text()


def test_a_colliding_name_needs_a_board_name_first(ui):
    _ensure_players(ui, ["jöhn"])                  # a local player already has the name
    _setup_guest(ui, "gkalice")
    _arrive(ui, _open_guest(ui))
    expect(ui.locator("#guest-display")).to_be_visible()
    ui.click("#guest-add")
    expect(ui.locator("#guest-pane")).to_be_visible()                  # refused: no name yet
    ui.fill("#guest-display", "Jöhn B")
    ui.click("#guest-add")
    expect(ui.locator("#guest-pane")).to_be_hidden()
    expect(ui.locator("#setup-slots")).to_contain_text("Jöhn B")


def test_the_reply_code_input_does_not_force_a_camera(ui):
    assert ui.locator("#guest-reply").get_attribute("capture") is None


def test_a_locked_guest_cannot_be_picked(ui):
    _setup_guest(ui, "glalice")
    _arrive(ui, _open_guest(ui))
    ui.click("#guest-add")
    base = _base(ui)
    (g,) = _http(base, "/guest/list")["guests"]
    _http(base, "/guest/end", {"grant_id": g["grant_id"]})
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="visible")
    ui.locator("#modes button").filter(has_text="501").first.click()
    ui.wait_for_selector("#setup-pane", state="visible")
    open_name(ui)
    chip = ui.locator("#setup-roster button.is-locked")
    expect(chip).to_contain_text("🔒")
    chip.click()
    expect(ui.locator("#guest-pane")).to_be_visible()                  # a new pass, not a pick


def test_ranked_unlocks_with_a_live_guest(ui):
    _ensure_players(ui, ["gralice"])     # an added player has a board-made ID
    assert _http(_base(ui), "/identity/status?player=gralice")["claimed"] is True
    ui.click("#view-play")
    ui.click("#play-guest-go")
    expect(ui.locator("#guest-url")).to_contain_text("/g/")
    _arrive(ui, ui.locator("#guest-url").inner_text().rsplit("/g/", 1)[1].strip())
    ui.click("#guest-add")
    expect(ui.locator("#play-lineup")).to_contain_text("Jöhn")
    ui.click("#view-trainer")
    play_options(ui, "x01", ["gralice", "Jöhn"])
    play_ranked(ui)


def test_a_guest_under_a_board_made_name_is_asked_same_person_or_a_new_name(ui):
    """A guest whose signed name is a board-made ID nobody backed up is asked the same question
    as a household arrival: same person, or a new name."""
    _ensure_players(ui, ["gsbob"])
    _setup_guest(ui, "gsalice")
    nonce = _open_guest(ui)
    _arrive(ui, nonce, name="gsbob", seed="gsvisitor")
    expect(ui.locator("#guest-same")).to_be_visible()
    expect(ui.locator("#guest-same-say")).to_contain_text("gsbob already plays on this board")
    expect(ui.locator("#guest-same-say")).to_contain_text("The same person?")
    expect(ui.locator("#guest-same-yes")).to_have_text("Same person, keep the games")
    expect(ui.locator("#guest-display")).to_be_visible()
    ui.click("#guest-add")
    expect(ui.locator("#guest-pane")).to_be_visible()
    expect(ui.locator("#guest-msg")).to_have_text('Choose "Same person" or type a new name.')
    ui.locator("#guest-same-yes").click()
    expect(ui.locator("#guest-display")).to_be_hidden()
    ui.click("#guest-add")
    expect(ui.locator("#guest-pane")).to_be_hidden()
    expect(ui.locator("#setup-slots")).to_contain_text("gsbob")
    s = _http(_base(ui), "/identity/status?player=gsbob")
    assert s["guest"] is True
