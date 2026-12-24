"""Someone who lives here.

The phone is played over HTTP with test_household's `member_phone`: it reads the board's challenge
and posts a signed household pass, as a phone on the same Wi-Fi would. The resident's tap is the
board's own screen, in the browser."""
import re

import pytest
from playwright.sync_api import expect

from trainer import identity
from trainer.tests.test_household import WORDS, _key, member_phone
from trainer.tests.ui.test_guest_pane import _base, _http

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")


def _resident(ui, name="hhowner"):
    return _http(_base(ui), "/identity/new", {"player": name})["npub"]


def _open_household(ui):
    ui.locator("#user-chip").click()
    expect(ui.locator("#user-pane")).to_be_visible()
    ui.locator("#user-household-go").click()
    expect(ui.locator("#guest-pane")).to_be_visible()


def _arrive(ui, name="hhmember", seed="member"):
    expect(ui.locator("#guest-url")).to_contain_text("/g/")
    nonce = ui.locator("#guest-url").inner_text().rsplit("/g/", 1)[1].strip()
    base = _base(ui)
    ch = _http(base, "/api/guest/v1/challenge/%s" % nonce)
    assert ch["household"] is True
    assert _http(base, "/api/guest/v1/accept",
                 {"nonce": nonce, "event": member_phone(ch, name=name, parent=_key(seed))}) == {"ok": True}
    expect(ui.locator("#guest-arrived")).to_be_visible()


def test_add_someone_who_lives_here_shows_the_residents_to_tap(ui):
    owner = _resident(ui)
    _open_household(ui)
    expect(ui.locator("#guest-title")).to_have_text("🏠 Add someone who lives here")
    expect(ui.locator("#guest-digits")).to_have_text(re.compile(r"^\d{4}$"))
    expect(ui.locator("#guest-app-way")).to_have_text('Or in your Player ID app: tap "Play on a board".')
    _arrive(ui)
    expect(ui.locator("#guest-who")).to_contain_text("hhmember")
    expect(ui.locator("#guest-who")).to_contain_text("lives here?")
    # not the host's Add: the residents, to tap
    expect(ui.locator("#guest-add")).to_be_hidden()
    expect(ui.locator("#guest-residents")).to_contain_text("Someone who lives here approves: tap your name")
    tap = ui.locator("#guest-resident-list .resident-tap")
    expect(tap).to_have_count(1)
    expect(tap).to_contain_text("hhowner")
    assert tap.get_attribute("data-npub") == owner
    tap.click()
    expect(ui.locator("#guest-pane")).to_be_hidden()
    expect(ui.locator("#user-msg")).to_contain_text("hhmember lives here")
    s = _http(_base(ui), "/identity/status?player=hhmember")
    assert s["household"] is True and s["npub"] == _key("member").npub


def test_a_board_with_no_player_id_says_where_the_first_one_goes(ui):
    _open_household(ui)
    expect(ui.locator("#guest-msg")).to_have_text(
        "This board has no Player ID yet — the first one is added from Player ID, not here")
    expect(ui.locator("#guest-wait")).to_be_hidden()


def test_a_residents_player_id_screen_lists_who_lives_here_with_remove(ui):
    _resident(ui)
    _open_household(ui)
    _arrive(ui)
    ui.locator("#guest-resident-list .resident-tap").first.click()
    expect(ui.locator("#guest-pane")).to_be_hidden()
    ui.locator("#user-list .roster-row[data-name='hhowner']").get_by_text("ID ✓").click()
    expect(ui.locator("#claim-pane")).to_be_visible()
    row = ui.locator("#claim-household-list > div")
    expect(row).to_have_count(1)
    expect(row).to_contain_text("hhmember")
    expect(ui.locator("#claim-close")).to_have_text("✕")               # the one way out
    ui.once("dialog", lambda d: d.accept())
    row.get_by_text("Remove").click()
    expect(ui.locator("#claim-household")).to_be_hidden()
    assert _http(_base(ui), "/identity/status?player=hhmember").get("household") is not True
    # the Remove is done; the way out stays ✕ on this screen
    expect(ui.locator("#claim-close")).to_have_text("✕")


def test_after_remove_from_this_board_the_cross_closes_back_to_the_players_list(ui):
    """✕ top right is the Player ID screen's one way out, before
    and after an action — it replaced Cancel / Done. A Remove that
    went through still redraws the Players list the screen closes back to."""
    _resident(ui)
    _open_household(ui)
    _arrive(ui)
    ui.locator("#guest-resident-list .resident-tap").first.click()
    expect(ui.locator("#guest-pane")).to_be_hidden()
    member = ui.locator("#user-list .roster-row[data-name='hhmember']")
    member.locator(".roster-id").click()
    expect(ui.locator("#claim-pane")).to_be_visible()
    expect(ui.locator("#claim-guest-end")).to_have_text("Remove from this board")
    expect(ui.locator("#claim-close")).to_have_text("✕")
    ui.locator("#claim-guest-end").click()
    expect(ui.locator("#claim-closed")).to_be_visible()               # the name is closed now
    expect(ui.locator("#claim-close")).to_have_text("✕")
    assert _http(_base(ui), "/identity/status?player=hhmember").get("household") is not True
    ui.locator("#claim-close").click()
    expect(ui.locator("#claim-pane")).to_be_hidden()
    expect(ui.locator("#user-pane")).to_be_visible()
    # redrawn: the member's row is the closed one now
    expect(ui.locator("#user-list .roster-row[data-name='hhmember'] .roster-closed-id")).to_be_visible()


def test_words_on_a_board_with_a_resident_wait_for_the_tap(ui):
    _resident(ui)
    # a player WITHOUT an ID (every added player now gets one; a name left open)
    from trainer.tests.conftest import LIVE_APPS
    LIVE_APPS[_base(ui)].state.ctx.bindings.mark_open(["hhwords"])
    _http(_base(ui), "/roster", {"player": "hhwords"})
    ui.locator("#user-chip").click()
    ui.locator("#user-list .roster-row[data-name='hhwords']").get_by_text("Save ID").click()
    expect(ui.locator("#claim-pane")).to_be_visible()
    ui.locator("#claim-have").click()
    ui.locator("#claim-phrase").fill(WORDS)
    ui.locator("#claim-import-go").click()
    expect(ui.locator("#claim-approve")).to_be_visible()
    expect(ui.locator("#claim-approve-say")).to_have_text("Someone who lives here approves: tap your name")
    assert _http(_base(ui), "/identity/status?player=hhwords")["claimed"] is False
    ui.locator("#claim-approve-list .resident-tap").filter(has_text="hhowner").click()
    expect(ui.locator("#claim-restore-msg")).to_contain_text("linked")
    assert _http(_base(ui), "/identity/status?player=hhwords")["npub"] == identity.from_mnemonic(WORDS).npub


def test_a_name_that_already_plays_here_is_asked_same_person_or_a_new_name(ui):
    """A name that already plays here is asked whether it is the same person or a new name."""
    _resident(ui, "hhowner2")
    _http(_base(ui), "/roster", {"player": "hhlocal"})                    # plays here, no ID
    _open_household(ui)
    _arrive(ui, name="hhlocal", seed="member2")
    expect(ui.locator("#guest-same")).to_be_visible()
    expect(ui.locator("#guest-same-say")).to_contain_text("hhlocal already plays on this board")
    expect(ui.locator("#guest-display")).to_be_visible()                  # or a new name
    tap = ui.locator("#guest-resident-list .resident-tap")
    tap.click()                                                           # neither chosen: no silent merge
    expect(ui.locator("#guest-pane")).to_be_visible()
    # ...and the line says what to choose
    expect(ui.locator("#guest-msg")).to_have_text('Choose "Same person" or type a new name.')
    ui.locator("#guest-same-yes").click()                                 # "Same person, keep the games"
    expect(ui.locator("#guest-display")).to_be_hidden()
    tap.click()
    expect(ui.locator("#guest-pane")).to_be_hidden()
    s = _http(_base(ui), "/identity/status?player=hhlocal")
    assert s["household"] is True and s["npub"] == _key("member2").npub


def test_the_players_list_says_who_needs_to_scan_once_after_a_new_board_id(ui, tmp_path_factory):
    """Household passes restored from a board with another id
    are kept aside, not members. The Players list — where the rescan starts (🏠 Lives here) — says
    how many people need to scan once."""
    from fastapi.testclient import TestClient

    from trainer import backup
    from trainer.tests.test_household import _app, _member
    from trainer.tests.test_household import _resident as _key_file
    old = tmp_path_factory.mktemp("old-board")
    c = TestClient(_app(old))                                      # another board, with its own rig id
    _key_file(c)
    _member(c, "hhbea", seed="bea")
    _member(c, "hhdan", seed="dan")
    dest = tmp_path_factory.mktemp("bk")
    res = backup.export_archive(str(old), str(dest))
    base = _base(ui)
    _http(base, "/backup", {"dir": str(dest), "daily": False})
    _http(base, "/backup/import", {"name": res["name"]})
    ui.locator("#user-chip").click()
    expect(ui.locator("#user-pane")).to_be_visible()
    expect(ui.locator("#user-rescan")).to_have_text("2 people need to scan once: this board has a new ID.")
    # the names are plain local players here: no resident mark
    expect(ui.locator("#user-list .roster-row[data-name='hhbea']")).not_to_contain_text("ID ✓")
    # nobody lives here yet, so no line points at a resident's Remove
    expect(ui.locator("#user-rescan-where")).to_be_hidden()


def _restore_two_set_aside(ui, tmp_path_factory):
    """hhbea and hhdan lived on another board; a plain backup of it is restored
    here, so both passes are set aside."""
    from fastapi.testclient import TestClient

    from trainer import backup
    from trainer.tests.test_household import _app, _member
    from trainer.tests.test_household import _resident as _key_file
    old = tmp_path_factory.mktemp("old-board")
    c = TestClient(_app(old))
    _key_file(c)
    _member(c, "hhbea", seed="bea")
    _member(c, "hhdan", seed="dan")
    dest = tmp_path_factory.mktemp("bk")
    res = backup.export_archive(str(old), str(dest))
    base = _base(ui)
    _http(base, "/backup", {"dir": str(dest), "daily": False})
    _http(base, "/backup/import", {"name": res["name"]})


def test_a_resident_removes_someone_who_needs_to_scan_once(ui, tmp_path_factory):
    """Someone who moved out with a lost phone must not stay counted
    forever. The Players line says where the Remove is (ID ✓ beside a resident's name); the
    resident's Player ID screen lists each set-aside person as "<name> — needs to scan once" with
    Remove, as it lists who lives here. Removing one makes the line count down; at
    0 the line is gone."""
    _restore_two_set_aside(ui, tmp_path_factory)
    _resident(ui, "hhcara")                                 # the first ID here goes on directly
    ui.locator("#user-chip").click()
    expect(ui.locator("#user-pane")).to_be_visible()
    expect(ui.locator("#user-rescan")).to_have_text("2 people need to scan once: this board has a new ID.")
    expect(ui.locator("#user-rescan-where")).to_have_text(
        "Moved out? Someone who lives here removes them: tap ID ✓ beside your name.")
    ui.locator("#user-list .roster-row[data-name='hhcara']").get_by_text("ID ✓").click()
    expect(ui.locator("#claim-pane")).to_be_visible()
    rows = ui.locator("#claim-household-list > div")
    expect(rows).to_have_count(2)
    bea = rows.filter(has_text="hhbea")
    expect(bea).to_contain_text("hhbea — needs to scan once")
    ui.once("dialog", lambda d: d.accept())
    bea.get_by_text("Remove").click()
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("hhdan — needs to scan once")
    ui.locator("#claim-close").click()
    # ✕ closes back to the Players list, redrawn: the line has counted down
    expect(ui.locator("#user-pane")).to_be_visible()
    expect(ui.locator("#user-rescan")).to_have_text("1 person needs to scan once: this board has a new ID.")
    ui.locator("#user-list .roster-row[data-name='hhcara']").get_by_text("ID ✓").click()
    expect(ui.locator("#claim-pane")).to_be_visible()
    ui.once("dialog", lambda d: d.accept())
    rows.filter(has_text="hhdan").get_by_text("Remove").click()
    expect(ui.locator("#claim-household")).to_be_hidden()
    ui.locator("#claim-close").click()
    expect(ui.locator("#user-pane")).to_be_visible()
    expect(ui.locator("#user-rescan")).to_be_hidden()
    expect(ui.locator("#user-rescan-where")).to_be_hidden()
    # the names stay plain local players
    expect(ui.locator("#user-list .roster-row[data-name='hhbea']")).to_be_visible()
    assert _http(_base(ui), "/guest/list")["new_board_id"] == 0


def test_no_line_when_nobody_needs_to_scan(ui):
    ui.locator("#user-chip").click()
    expect(ui.locator("#user-pane")).to_be_visible()
    expect(ui.locator("#user-rescan")).to_be_hidden()
