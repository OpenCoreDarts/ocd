"""Scanning a code ON the board's tablet: live in the tablet app, a photo in a browser.

The board page is plain http, so a browser gives it no live camera and the
reply code / words code had to be photographed ("would never pass good UX"). The OCD Board app now
puts ONE bridge method on the board's page, `window.OCDBoard.scanQr(requestId)`, and hands the
decoded text back through `window.ocdBoardScanResult(requestId, result)`. Here the bridge is faked
the way the app behaves; the board server, its routes and the pass are real.

Standing rule: HTTP, DOM ids, user-visible text only (the bridge is the app's contract, not an app
global of the page).
"""
import json

import pytest
from playwright.sync_api import expect

from trainer import identity
from trainer.tests.test_guest_endpoints import phone
from trainer.tests.ui.test_guest_pane import _base, _http, _open_guest, _setup_501, _setup_guest
from trainer.tests.ui.test_setup_roster import _ensure_plain_players as _ensure_players

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

# What the OCD Board app puts on the board's page: one method, which opens its scanner.
FAKE_BRIDGE = "window.OCDBoard = { scanQr: function (id) { window.__scanAsked = (window.__scanAsked || []).concat([id]) } }"


def _with_bridge(ui):
    ui.add_init_script(FAKE_BRIDGE)
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="visible")


def _answer(ui, result):
    """The app hands back the last scan it was asked for."""
    ui.wait_for_function("(window.__scanAsked || []).length > 0")
    ui.evaluate("([r]) => window.ocdBoardScanResult(window.__scanAsked[window.__scanAsked.length - 1], r)", [result])


def _posts(ui, paths):
    seen = []
    ui.on("request", lambda r: seen.append(r.url.split("//", 1)[1].split("/", 1)[1]) if r.method == "POST"
          and any(r.url.endswith(p) for p in paths) else None)
    return seen


def _reply_text(ui, nonce, name="Jöhn"):
    ch = _http(_base(ui), "/api/guest/v1/challenge/%s" % nonce)
    evt = phone(ch, name=name)
    return json.dumps({"pubkey": evt["pubkey"], "created_at": evt["created_at"], "exp": int(evt["tags"][3][1]),
                       "name": name, "sig": evt["sig"]}, separators=(",", ":"))


def _no_chooser(ui, click):
    """Click, and prove no file chooser opened."""
    opened = []
    ui.on("filechooser", lambda f: opened.append(f))
    click()
    ui.wait_for_timeout(300)
    assert not opened, "the photo picker opened although the app's live scanner is there"


def test_a_live_scanned_reply_code_fills_the_waiting_screen(ui):
    _with_bridge(ui)
    seen = _posts(ui, ["/guest/answer-text", "/guest/answer-scan"])
    _setup_guest(ui)
    nonce = _open_guest(ui)
    _no_chooser(ui, lambda: ui.get_by_text("Phone has no network? Scan its reply code").click())
    _answer(ui, {"ok": True, "text": _reply_text(ui, nonce, "Zoë")})
    expect(ui.locator("#guest-arrived")).to_be_visible()
    expect(ui.locator("#guest-who")).to_contain_text("Zoë")
    assert seen == ["guest/answer-text"], seen
    ui.click("#guest-add")
    expect(ui.locator("#guest-pane")).to_be_hidden()
    expect(ui.locator("#setup-slots")).to_contain_text("Zoë")


def test_a_cancelled_live_scan_says_nothing_and_sends_nothing(ui):
    _with_bridge(ui)
    seen = _posts(ui, ["/guest/answer-text", "/guest/answer-scan"])
    _setup_guest(ui)
    _open_guest(ui)
    ui.get_by_text("Phone has no network? Scan its reply code").click()
    _answer(ui, {"ok": False, "reason": "cancel"})
    ui.wait_for_timeout(200)
    expect(ui.locator("#guest-msg")).to_have_text("")
    expect(ui.locator("#guest-wait")).to_be_visible()
    assert seen == []


def test_a_refused_live_scan_says_so(ui):
    _with_bridge(ui)
    _setup_guest(ui)
    _open_guest(ui)
    ui.get_by_text("Phone has no network? Scan its reply code").click()
    _answer(ui, {"ok": True, "text": "http://example.org/not-a-reply"})
    expect(ui.locator("#guest-msg")).to_contain_text("did not hold a guest pass reply")


def test_without_the_app_the_reply_code_is_still_a_photo(ui):
    _setup_guest(ui)
    _open_guest(ui)
    with ui.expect_file_chooser() as fc:
        ui.get_by_text("Phone has no network? Scan its reply code").click()
    assert fc.value.element.get_attribute("id") == "guest-reply"


def test_the_words_code_is_scanned_live_on_the_player_id_screen(ui):
    _with_bridge(ui)
    seen = _posts(ui, ["/identity/scan-text", "/identity/scan"])
    words, ident = identity.generate()
    _ensure_players(ui, ["lvwords"])
    ui.click("#user-chip")
    ui.locator("#user-list .roster-row[data-name='lvwords'] .roster-id").click()
    ui.click("#claim-have")
    _no_chooser(ui, lambda: ui.click("#claim-scan"))
    _answer(ui, {"ok": True, "text": words})
    expect(ui.locator("#claim-restore-msg")).to_contain_text("linked")
    assert _http(_base(ui), "/identity/status?player=lvwords")["npub"] == ident.npub
    assert seen == ["identity/scan-text"], seen


def test_without_the_app_the_words_code_is_still_a_photo(ui):
    _ensure_players(ui, ["lvphoto"])
    ui.click("#user-chip")
    ui.locator("#user-list .roster-row[data-name='lvphoto'] .roster-id").click()
    ui.click("#claim-have")
    with ui.expect_file_chooser() as fc:
        ui.click("#claim-scan")
    assert fc.value.element.get_attribute("id") == "claim-scan-file"


def test_game_setups_scan_is_live_too(ui):
    _with_bridge(ui)
    seen = _posts(ui, ["/identity/scan-text", "/identity/scan"])
    words, ident = identity.generate()
    from trainer.tests.conftest import LIVE_APPS          # a player WITHOUT an ID (a name left open)
    LIVE_APPS[_base(ui)].state.ctx.bindings.mark_open(["lvsetup"])
    _setup_501(ui, "lvsetup")
    ui.locator("#slot-id").click()
    _no_chooser(ui, lambda: ui.locator("#idpop").get_by_text("Scan my ID code").click())
    _answer(ui, {"ok": True, "text": words})
    expect(ui.locator("#setup-pane")).to_contain_text("Player ID is linked")
    assert _http(_base(ui), "/identity/status?player=lvsetup")["npub"] == ident.npub
    assert seen == ["identity/scan-text"], seen


def test_a_refused_reply_says_the_boards_reason(ui):
    """The board answers with the real refusal (a bad signature here), and the screen says it in
    words instead of "did not hold a guest pass reply"."""
    _with_bridge(ui)
    _setup_guest(ui)
    nonce = _open_guest(ui)
    reply = json.loads(_reply_text(ui, nonce))
    reply["sig"] = ("0" if reply["sig"][0] != "0" else "1") + reply["sig"][1:]
    ui.get_by_text("Phone has no network? Scan its reply code").click()
    _answer(ui, {"ok": True, "text": json.dumps(reply, separators=(",", ":"))})
    expect(ui.locator("#guest-msg")).to_contain_text("signature does not check out")
