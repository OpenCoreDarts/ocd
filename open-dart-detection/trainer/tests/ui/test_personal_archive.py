"""Personal archive on the Player ID screen.

The hosted build has no field for it. On the player's own board the file is enough.
On a board that does not hold the key, the archive key is first and the 12 recovery
words stay out of the page until the warning is confirmed.

With OCD_SHOTS_DIR set, element screenshots are written there at 800x1280 and 412x915.
Without it, nothing is written.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from playwright.sync_api import expect

from trainer import identity
from trainer.tests.ui.test_player_id_layout import (
    _dialogs, _open_row, _reload, _state_closed, _state_guest, _state_household,
    _state_key, _state_made, _state_made_backed,
)

needs_crypto = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

SHOTS = os.environ.get("OCD_SHOTS_DIR")
SIZES = ((800, 1280), (412, 915))
NEEDLES = (
    "arc-words", "arc-key", "arc-export-pass", "arc-import-pass", "arc-npub",
    "arc-show-key", "arc-key-text", "arc-key-qr", "arc-key-purpose",
    "Show my archive key",
    "This opens your saved archive files on another board.",
)
WARN = ("Your 12 words can do anything as you. Only type them on a board you trust. "
        "Your archive key is safer and is enough to restore.")
UNOWNED = ("Your archive is saved. 3 older games on this board are not linked to your "
           "Player ID and were not included.")
REFUSALS = (
    ("game_in_progress", 409, "A game is in progress."),
    ("resumable_game_pending", 409, "A game is waiting to be resumed."),
    ("invalid_key_or_corrupt_archive", 400, "That was the wrong key, or the file is damaged."),
    ("invalid_archive", 400, "That file could not be read."),
    ("archive_too_large", 413, "That file is too large."),
    ("admin_pin", 409, "This needs the board admin."),
    ("admin_required", 403, "This needs the board admin."),
    ("at_board", 403, "Change this at the board."),
    ("player_ids_unavailable", 501, "Player IDs are not available on this board."),
    ("archive_failed", 500, "That did not work. Try again."),
    ("no_key_here", 409, "This board does not keep an archive key for this player."),
)


def _shot(ui, name, selector):
    if not SHOTS:
        return
    os.makedirs(SHOTS, exist_ok=True)
    loc = ui.locator(selector)
    for w, h in SIZES:
        ui.set_viewport_size({"width": w, "height": h})
        loc.scroll_into_view_if_needed()
        loc.screenshot(path=os.path.join(SHOTS, "%s-%dx%d.png" % (name, w, h)))


def _open(ui):
    ui.wait_for_function("() => !document.getElementById('claim-pane').dataset.loading")
    ui.locator("#claim-more > summary").click()
    ui.locator("#claim-archive").click()
    expect(ui.locator("#claim-archive-step")).to_be_visible()


def _words_absent(ui):
    assert ui.locator("#claim-archive-step textarea").count() == 0
    assert ui.locator("#arc-words").count() == 0


def _text_link(ui, sel):
    """A secondary path is a text link with a 44 px thumb, not a full-width button."""
    link = ui.locator(sel)
    expect(link).to_have_class("cl-text-link")
    box = link.bounding_box()
    assert box["height"] >= 44
    weight = link.evaluate("el => getComputedStyle(el).fontWeight")
    assert weight in ("400", "normal")
    assert "underline" in link.evaluate("el => getComputedStyle(el).textDecorationLine")
    return box


def test_the_hub_alias_has_no_archive_word_field():
    """The hub build aliases the step to a module with no inputs."""
    ui = Path(__file__).resolve().parents[2] / "ui"
    vite = (ui / "vite.config.ts").read_text(encoding="utf-8")
    assert "archive_step_none.ts" in vite
    none = (ui / "src" / "lib" / "archive_step_none.ts").read_text(encoding="utf-8")
    html = (ui / "index.html").read_text(encoding="utf-8")
    for needle in NEEDLES:
        assert needle not in none, needle
        assert needle not in html, needle


@needs_crypto
def test_more_open_shows_personal_archive_after_restore(ui_attached, live_server_attached):
    _dialogs(ui_attached)
    _state_made(ui_attached, live_server_attached)
    ui_attached.wait_for_function("() => !document.getElementById('claim-pane').dataset.loading")
    ui_attached.locator("#claim-more > summary").click()
    expect(ui_attached.locator("#claim-restore")).to_have_text("Restore history from central")
    expect(ui_attached.locator("#claim-archive")).to_have_text("Personal archive")
    _shot(ui_attached, "more-open", "#claim-more")


@needs_crypto
def test_own_board_asks_for_the_file_only(ui, live_server):
    """Opening the row does not import, and a board that holds the key asks for nothing else."""
    hits = []

    def spy(route):
        hits.append(route.request.url)
        route.fallback()

    ui.route("**/identity/archive/**", spy)
    _dialogs(ui)
    _state_key(ui, live_server)
    _open(ui)
    assert hits == []
    expect(ui.locator("#arc-body")).to_contain_text(
        "This board already has your Player ID, so nothing else is asked.")
    assert ui.locator("#arc-export-pass").count() == 0
    assert ui.locator("#arc-key").count() == 0
    assert ui.locator("#arc-npub").count() == 0
    _words_absent(ui)
    expect(ui.locator("#arc-export-go")).to_have_text("Save my archive")
    expect(ui.locator("#arc-import-go")).to_have_text("Restore this file")
    _shot(ui, "export-own", "#claim-archive-step")
    ui.locator("#arc-file").set_input_files({
        "name": "mine.ocd-archive", "mimeType": "application/octet-stream", "buffer": b"ocd"})
    expect(ui.locator("#arc-file-name")).to_have_text("mine.ocd-archive")
    _shot(ui, "import-own", "#claim-archive-step")

    def fulfill(route):
        route.fulfill(
            status=200,
            headers={
                "Content-Type": "application/octet-stream",
                "Content-Disposition": 'attachment; filename="lykey.ocd-archive"',
                "X-OCD-Archive-Legacy-Unowned": "3",
            },
            body=b"ocd",
        )

    ui.route("**/identity/archive/export", fulfill)
    with ui.expect_download():
        ui.locator("#arc-export-go").click()
    expect(ui.locator("#arc-msg")).to_have_text(UNOWNED)
    _shot(ui, "export-unowned", "#claim-archive-step")


@needs_crypto
def test_the_archive_key_is_first_on_a_foreign_board(ui, live_server):
    posts = []

    def spy(route):
        posts.append(route.request.url)
        route.fallback()

    ui.route("**/identity/archive/**", spy)
    _dialogs(ui)
    _state_closed(ui, live_server)
    _open(ui)
    assert posts == []
    expect(ui.locator("#arc-body")).to_contain_text("This board does not have your Player ID.")
    expect(ui.locator("#arc-body")).to_contain_text(
        "On your own board: Personal archive, then Show my archive key.")
    assert "phone" not in ui.locator("#arc-body").inner_text()
    assert ui.locator("#arc-show-key").count() == 0
    expect(ui.locator("#arc-export-pass")).to_be_visible()
    expect(ui.locator("#arc-key")).to_be_visible()
    # A closed name already has a Player ID on this board: the field is not shown, and the
    # raw key is not on this step. The board sends the one it has.
    assert ui.locator("#arc-npub").count() == 0
    assert "npub1" not in ui.locator("#arc-body").inner_text()
    expect(ui.locator("#arc-words-link")).to_have_text("Use my 12 recovery words instead")
    expect(ui.locator("#arc-pass-link")).to_have_text("This file uses a passphrase")
    _text_link(ui, "#arc-words-link")
    phrase = _text_link(ui, "#arc-pass-link")
    restore = ui.locator("#arc-import-go").bounding_box()
    assert phrase["width"] < restore["width"] - 8
    expect(ui.locator("#arc-export-go")).to_have_class("cl-secondary")
    expect(ui.locator("#arc-import-go")).to_have_class("cl-secondary")
    _words_absent(ui)
    key_y = ui.locator("#arc-key").bounding_box()["y"]
    assert key_y < ui.locator("#arc-words-link").bounding_box()["y"]
    assert key_y < ui.locator("#arc-pass-link").bounding_box()["y"]
    _shot(ui, "export-passphrase", "#claim-archive-step")
    _shot(ui, "import-foreign", "#claim-archive-step")
    ui.locator("#arc-export-pass").fill("short")
    ui.locator("#arc-export-go").click()
    expect(ui.locator("#arc-msg")).to_have_text("Use at least 8 characters.")
    assert posts == []

    sent = {}

    def answer(route):
        if "/identity/archive/export" in route.request.url:
            sent["export"] = route.request.post_data_json
            route.fulfill(
                status=200,
                headers={
                    "Content-Type": "application/octet-stream",
                    "Content-Disposition": 'attachment; filename="lyclosed.ocd-archive"',
                },
                body=b"ocd",
            )
            return
        if "/identity/archive/import" in route.request.url:
            sent["npub"] = route.request.headers.get("x-ocd-npub", "")
            route.fulfill(status=200, content_type="application/json", body='{"games_written":1}')
            return
        route.fallback()

    ui.route("**/identity/archive/**", answer)
    ui.locator("#arc-file").set_input_files({
        "name": "theirs.ocd-archive", "mimeType": "application/octet-stream", "buffer": b"ocd"})
    ui.locator("#arc-import-go").click()
    expect(ui.locator("#arc-msg")).to_have_text("Type the archive key.")
    ui.locator("#arc-export-pass").fill("long-enough")
    with ui.expect_download():
        ui.locator("#arc-export-go").click()
    assert sent["export"]["npub"].startswith("npub1")
    ui.locator("#arc-key").fill("ocdak1example")
    ui.locator("#arc-import-go").click()
    expect(ui.locator("#arc-msg")).to_have_text("Restored 1 game.")
    assert sent["npub"] == sent["export"]["npub"]


@needs_crypto
def test_a_board_that_does_not_know_the_player_id_asks_beside_the_archive_key(ui, live_server):
    """The field starts empty, in Restore, beside the archive key. It is not in Save a file."""
    words, _ident = identity.generate()
    assert ui.request.post(
        live_server + "/identity/import", data={"player": "lyclosed", "words": words}).ok
    assert ui.request.post(live_server + "/identity/forget", data={"player": "lyclosed"}).ok

    def status(route):
        route.fulfill(
            status=200, content_type="application/json",
            body='{"_name":"lyclosed","claimed":false,"closed":true,"locked":true,"npub":null}',
        )

    ui.route("**/identity/status**", status)
    _dialogs(ui)
    _reload(ui)
    _open_row(ui, "lyclosed", ".roster-closed-id")
    _open(ui)
    field = ui.locator("#arc-npub")
    expect(field).to_be_visible()
    expect(field).to_have_value("")
    assert "npub1" not in ui.locator("#arc-body").inner_text()
    save_y = ui.locator("#arc-export-go").bounding_box()["y"]
    key_y = ui.locator("#arc-key").bounding_box()["y"]
    field_y = field.bounding_box()["y"]
    words_y = ui.locator("#arc-words-link").bounding_box()["y"]
    assert save_y < key_y < field_y < words_y


@needs_crypto
def test_the_words_field_is_absent_until_the_warning_is_confirmed(ui, live_server):
    _dialogs(ui)
    _state_closed(ui, live_server)
    _open(ui)
    _words_absent(ui)
    ui.locator("#arc-words-link").click()
    _words_absent(ui)
    expect(ui.locator("#arc-warn")).to_have_text(WARN)
    expect(ui.locator("#arc-words-confirm")).to_have_text("Show the 12 words")
    expect(ui.locator("#arc-words-confirm")).to_have_class("cl-secondary")
    expect(ui.locator("#arc-key")).to_be_visible()
    assert ui.locator("#arc-npub").count() == 0
    _shot(ui, "words-warning", "#claim-archive-step")
    ui.locator("#arc-words-confirm").click()
    expect(ui.locator("#arc-words")).to_be_visible()
    assert ui.locator("#claim-archive-step textarea").count() == 1
    assert ui.locator("#arc-key").count() == 0
    _text_link(ui, "#arc-key-link")
    expect(ui.locator("#claim-archive-step")).to_contain_text(
        "These words are used in memory only and are not saved on this board.")
    _shot(ui, "words-field", "#claim-archive-step")


@needs_crypto
def test_each_refusal_code_is_a_plain_sentence(ui, live_server):
    current = {"code": "archive_failed", "status": 500}

    def fulfill(route):
        if "archive/import" not in route.request.url:
            route.fallback()
            return
        code = current["code"]
        route.fulfill(
            status=current["status"],
            content_type="application/json",
            body='{"code":"%s","detail":"%s"}' % (code, code),
        )

    ui.route("**/identity/archive/import", fulfill)
    _dialogs(ui)
    _state_key(ui, live_server)
    _open(ui)
    ui.locator("#arc-file").set_input_files({
        "name": "mine.ocd-archive", "mimeType": "application/octet-stream", "buffer": b"ocd"})
    for code, status, sentence in REFUSALS:
        current["code"] = code
        current["status"] = status
        ui.locator("#arc-import-go").click()
        expect(ui.locator("#arc-msg")).to_have_text(sentence)
        _shot(ui, "refuse-%s" % code, "#claim-archive-step")


PURPOSE = "This opens your saved archive files on another board. It cannot be used to play as you."


def _no_show_key(ui):
    """No reveal control and no key. The note may name the control: that is where to read it."""
    assert ui.locator("#arc-show-key").count() == 0
    assert ui.locator("#arc-key-panel").count() == 0
    assert ui.locator("#arc-key-text").count() == 0
    assert ui.locator("#arc-key-qr").count() == 0
    note = ui.locator("#claim-archive-step").inner_text()
    assert "On your own board: Personal archive, then Show my archive key." in note


@needs_crypto
def test_show_my_archive_key_on_a_board_that_holds_the_key(ui, live_server):
    """The key and its QR appear on the step. They are not written into the message line."""
    _dialogs(ui)
    _state_key(ui, live_server)
    _open(ui)
    button = ui.locator("#arc-show-key")
    expect(button).to_have_text("Show my archive key")
    expect(button).to_have_class("cl-secondary")
    button.click()
    approve = ui.locator("#claim-approve")
    text = ui.locator("#arc-key-text")
    expect(approve.or_(text)).to_be_visible()
    if approve.is_visible():
        ui.locator("#claim-approve-list button").first.click()
    expect(text).to_contain_text("ocdak1")
    key = text.inner_text()
    expect(ui.locator("#arc-key-purpose")).to_have_text(PURPOSE)
    qr = ui.locator("#arc-key-qr")
    expect(qr).to_be_visible()
    src = qr.get_attribute("src") or ""
    assert src.startswith("data:image/png")
    assert key not in (ui.locator("#arc-msg").inner_text() or "")
    _shot(ui, "archive-key", "#claim-archive-step")


@needs_crypto
def test_show_my_archive_key_on_a_board_made_id(ui, live_server):
    _dialogs(ui)
    _state_made(ui, live_server)
    _open(ui)
    expect(ui.locator("#arc-show-key")).to_have_text("Show my archive key")


@needs_crypto
def test_show_my_archive_key_after_the_words_are_written_down(ui, live_server):
    _dialogs(ui)
    _state_made_backed(ui, live_server)
    _open(ui)
    expect(ui.locator("#arc-show-key")).to_have_text("Show my archive key")


@needs_crypto
def test_a_closed_name_is_not_offered_the_archive_key(ui, live_server):
    _dialogs(ui)
    _state_closed(ui, live_server)
    _open(ui)
    _no_show_key(ui)


@needs_crypto
def test_someone_who_lives_here_is_not_offered_the_archive_key(ui, live_server):
    _dialogs(ui)
    _state_household(ui, live_server)
    _open(ui)
    _no_show_key(ui)


@needs_crypto
def test_a_guest_is_not_offered_the_archive_key(ui, live_server):
    _dialogs(ui)
    _state_guest(ui, live_server)
    assert ui.locator("#claim-archive").count() == 0 or not ui.locator("#claim-archive").is_visible()
    assert ui.locator("#arc-show-key").count() == 0
