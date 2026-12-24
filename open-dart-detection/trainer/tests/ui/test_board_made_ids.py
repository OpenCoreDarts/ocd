"""Every player gets a Player ID, and Free this name, on the board's screens, including pass players.

A player added in Players reads `Back up ID` until their 12 words are written down; their Player ID
screen says the ID lives only on this board until then and shows the words; "I wrote them down" makes
it `ID ✓`. ✕ on such a row drops the row and keeps the ID. A closed name's screen offers Free this
name, asked first in the words, and the name comes back with a new ID to back up.
"""
from playwright.sync_api import expect

from trainer.identity import from_mnemonic, generate
from trainer.tests.ui.test_global_needs_id import _row
from trainer.tests.ui.test_player_id_screen import _open_player_id
from trainer.tests.ui.test_setup_roster import _ensure_players


def test_an_added_player_has_an_id_to_back_up(ui, live_server):
    _ensure_players(ui, ["bkann"])
    status = ui.request.get(live_server + "/identity/status?player=bkann").json()
    assert status["claimed"] is True and status["made_here"] is True and status["backed_up"] is False
    row = _row(ui, "bkann")
    expect(row.locator(".roster-id")).to_have_text("Back up ID")
    expect(row.locator(".roster-id-help")).to_be_visible()              # the "?" stays beside it
    expect(row.locator(".roster-global")).to_be_enabled()               # an ID: Global is theirs


def test_the_player_id_screen_shows_the_words_and_i_wrote_them_down_backs_it_up(ui, live_server):
    _ensure_players(ui, ["bkbea"])
    npub = ui.request.get(live_server + "/identity/status?player=bkbea").json()["npub"]
    _open_player_id(ui, "bkbea")
    expect(ui.locator("#claim-backup")).to_be_visible()
    expect(ui.locator("#claim-backup-say")).to_have_text(
        "bkbea’s Player ID lives only on this board until it is backed up: write down its 12 words.")
    expect(ui.locator("#claim-words-check")).to_be_hidden()            # the backup replaces the paper check
    ui.locator("#claim-backup-show").click()
    if ui.locator("#claim-approve").is_visible():                      # someone lives on the shared board
        ui.locator("#claim-approve-list button").first.click()
    expect(ui.locator("#claim-words")).to_be_visible()
    words = " ".join(ui.locator("#claim-wordlist li").all_text_contents())
    assert from_mnemonic(words).npub == npub
    expect(ui.locator("#claim-words-warn")).to_contain_text("tap I wrote them down")
    ui.locator("#claim-done").click()
    expect(ui.locator("#claim-backed")).to_have_text("Backed up ✓")     # the card says it
    expect(ui.locator("#claim-backup")).to_be_hidden()
    assert ui.request.get(live_server + "/identity/status?player=bkbea").json()["backed_up"] is True
    assert ui.locator("#claim-wordlist li").count() == 0                # the words left the page
    # ...and the board: it says so plainly, and a second ask gets no words
    expect(ui.locator("#claim-key-not-words")).to_have_text(
        "This board made this Player ID. It no longer keeps its 12 words: they are on your paper.")
    again = ui.request.post(live_server + "/identity/backup", data={"player": "bkbea"})
    assert again.status == 409 and again.json()["code"] == "backed_up"


def test_i_wrote_them_down_that_the_board_refused_is_not_called_backed_up(ui, live_server):
    """Step 3: "I wrote them down" needs the showing's token; when the board refuses it (the showing ran
    out, a restart), the screen says so and offers Show my 12 words again — never "Backed up ✓"."""
    _ensure_players(ui, ["bkeva"])
    _open_player_id(ui, "bkeva")
    ui.locator("#claim-backup-show").click()
    if ui.locator("#claim-approve").is_visible():
        ui.locator("#claim-approve-list button").first.click()
    expect(ui.locator("#claim-words")).to_be_visible()
    ui.route("**/identity/backup/done", lambda route: route.fulfill(
        status=403, content_type="application/json",
        body='{"detail": "Only the screen that showed the 12 words can say they are written down.", '
             '"code": "not_this_screen"}'))
    ui.locator("#claim-done").click()
    expect(ui.locator("#claim-restore-msg")).to_have_text(
        "Not backed up yet: this showing ran out. Tap Show my 12 words again, then I wrote them down.")
    expect(ui.locator("#claim-backup")).to_be_visible()
    assert ui.request.get(live_server + "/identity/status?player=bkeva").json()["backed_up"] is False


def test_the_words_are_shown_once_per_tap_and_a_replay_gets_nothing(ui, live_server):
    """The board's screen gets a one-time display token; the same showing asked again is refused."""
    _ensure_players(ui, ["bkdan"])
    _open_player_id(ui, "bkdan")
    tokens = []
    ui.on("request", lambda r: tokens.append(r.post_data_json.get("token"))
          if r.url.endswith("/identity/backup/show") else None)
    ui.locator("#claim-backup-show").click()
    if ui.locator("#claim-approve").is_visible():
        ui.locator("#claim-approve-list button").first.click()
    expect(ui.locator("#claim-words")).to_be_visible()
    assert tokens and tokens[0]
    replay = ui.request.post(live_server + "/identity/backup/show", data={"token": tokens[0]})
    assert replay.status == 410 and "words" not in replay.json()


def test_remove_on_a_board_made_id_drops_the_row_and_keeps_the_id(ui, live_server):
    dialogs = []
    ui.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))
    _ensure_players(ui, ["bkcid"])
    npub = ui.request.get(live_server + "/identity/status?player=bkcid").json()["npub"]
    _row(ui, "bkcid").locator(".roster-rm").click()
    expect(ui.locator("#user-list > div").filter(has_text="bkcid")).to_have_count(0)
    assert dialogs and dialogs[0].startswith("Remove bkcid from the list?")
    s = ui.request.get(live_server + "/identity/status?player=bkcid").json()
    assert s["claimed"] is True and s["npub"] == npub                    # the ID stays on the board


def test_a_closed_name_is_freed_and_gets_a_new_id(ui, live_server):
    dialogs = []
    ui.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))
    words, ident = generate()
    assert ui.request.post(live_server + "/identity/import", data={"player": "frhomer", "words": words}).ok
    assert ui.request.post(live_server + "/identity/forget", data={"player": "frhomer"}).ok
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="visible")
    _row(ui, "frhomer").locator(".roster-closed-id").click()           # the closed label opens its screen
    expect(ui.locator("#claim-closed")).to_be_visible()
    free = ui.locator("#claim-free")
    expect(free).to_have_text("Free this name")
    free.click()
    if ui.locator("#claim-approve").is_visible():                      # someone lives on the shared board
        ui.locator("#claim-approve-list button").first.click()
    expect(ui.locator("#claim-restore-msg")).to_contain_text("frhomer is free again, with a new Player ID")
    assert dialogs[0].startswith("frhomer\u2019s old games stay with their old ID. Only do this if frhomer lost their 12 words.")
    s = ui.request.get(live_server + "/identity/status?player=frhomer").json()
    assert s["claimed"] is True and s["npub"] != ident.npub and s["made_here"] is True
    expect(ui.locator("#claim-backup")).to_be_visible()


def test_the_backup_screen_says_board_made_ids_live_only_here(ui):
    from trainer.tests.ui.test_routes_rounds_and_backup_fold import _open_settings
    _open_settings(ui)
    expect(ui.locator("#backup-ids-line")).to_contain_text("live only on this board until backed up")


def test_settings_asks_once_for_a_key_backup_of_the_players_ids(ui, live_server):
    """Once after the update, the top of Settings asks for one key
    backup; Back up now opens the Backup card with the player keys ticked; Not now ends it for good on
    this board. The Backup card says plainly that the daily backup never holds player keys."""
    from trainer.tests.ui.test_routes_rounds_and_backup_fold import _open_settings
    _ensure_players(ui, ["bknudge"])
    assert ui.request.get(live_server + "/backup").json()["ids_nudge"] is True
    _open_settings(ui)
    expect(ui.locator("#ids-nudge")).to_be_visible()
    expect(ui.locator("#ids-nudge-title")).to_have_text("Back up your players’ IDs once")
    expect(ui.locator("#ids-nudge-text")).to_contain_text("The daily backup never holds player keys.")
    expect(ui.locator("#backup-daily-no-keys")).to_have_text(
        "The daily backup never holds player keys: only the key backup does (Export now with the box for"
        " the player keys ticked).")
    ui.locator("#ids-nudge-go").click()
    expect(ui.locator("#backup-keys")).to_be_checked()
    expect(ui.locator("#backup-keys-box")).to_be_visible()
    expect(ui.locator("#ids-nudge")).to_be_visible()                 # until the key backup is written
    ui.locator("#ids-nudge-later").click()
    expect(ui.locator("#ids-nudge")).to_be_hidden()
    assert ui.request.get(live_server + "/backup").json()["ids_nudge"] is False


def test_an_ended_guests_name_is_freed_from_the_players_list(ui, live_server):
    """An ended guest whose phone is lost follows the same rule as a
    closed name. The ended label opens the guest's screen, which offers Free this name; a resident
    taps where someone lives."""
    from trainer.tests.ui.test_players_row_fit import _ended_guest
    dialogs = []
    ui.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))
    _ended_guest(live_server, name="frgast")
    old = ui.request.get(live_server + "/identity/status?player=frgast").json()
    assert old["guest"] is True and old["locked"] is True
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="visible")
    _row(ui, "frgast").locator(".roster-closed-id").click()           # the ended label opens its screen
    expect(ui.locator("#claim-guest")).to_be_visible()
    free = ui.locator("#claim-guest-free")
    expect(free).to_have_text("Free this name")
    free.click()
    if ui.locator("#claim-approve").is_visible():                      # someone lives on the shared board
        ui.locator("#claim-approve-list button").first.click()
    expect(ui.locator("#claim-restore-msg")).to_contain_text("frgast is free again, with a new Player ID")
    assert dialogs[0].startswith("frgast’s old games stay with their old ID.")
    s = ui.request.get(live_server + "/identity/status?player=frgast").json()
    assert s["claimed"] is True and s["npub"] != old["npub"] and s["made_here"] is True
    expect(ui.locator("#claim-backup")).to_be_visible()


def test_after_free_this_name_stats_show_the_old_games_under_the_previous_id(ui, live_server, tmp_path):
    """The board's Stats list the old ID's games as "<name> (previous
    ID)", apart from the new holder of the name."""
    from trainer.stats.store import StatsStore
    _ensure_players(ui, ["fralex"])
    old = ui.request.get(live_server + "/identity/status?player=fralex").json()["npub"]
    s = StatsStore(str(tmp_path))                     # the live board's own data folder
    s.new_game("fr-old", "count_up", {"player_npubs": {"fralex": old}}, "fralex", "rig", 1000.0)
    for k in range(3):
        s.add_throw("fr-old", 1, k + 1, 1000.0 + k, "S20", 20, "single", 0.0, 100.0, None, "manual",
                    False, False, {"thrower_npub": old})
    s.finish_game(run_id="fr-old", ended_ts=1005.0, metric=60.0, metric_kind="higher_better", summary={})
    assert ui.request.post(live_server + "/identity/forget", data={"player": "fralex"}).ok
    r = ui.request.post(live_server + "/identity/free", data={"player": "fralex"})
    if r.status == 403:                                # someone lives on the shared board: their tap
        r = ui.request.post(live_server + "/identity/free",
                            data={"player": "fralex", "approver": r.json()["residents"][0]["npub"]})
    assert r.ok, r.text()
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="visible")
    ui.click("#show-stats")
    expect(ui.locator("#stats-pane")).to_be_visible()
    expect(ui.locator("#stats-player-sel option").filter(has_text="previous ID")).to_have_count(1)
    options = ui.locator("#stats-player-sel option").all_text_contents()
    assert "fralex (previous ID) · 3 darts" in options, options
    assert not any(o.startswith("fralex ·") for o in options), options    # the new holder has none yet


def test_a_live_guest_is_not_offered_free_this_name(ui, live_server):
    from trainer.tests.test_guest_endpoints import _parent, phone
    from trainer.tests.ui.test_players_row_fit import _http
    opened = _http(live_server, "/guest/open", {})
    ch = _http(live_server, "/api/guest/v1/challenge/%s" % opened["nonce"])
    _http(live_server, "/api/guest/v1/accept", {"nonce": opened["nonce"],
                                               "event": phone(ch, name="frlive", parent=_parent("frlive"))})
    _http(live_server, "/guest/confirm", {"nonce": opened["nonce"], "host_key": opened["host_key"]})
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="visible")
    _row(ui, "frlive").locator(".roster-id").click()
    expect(ui.locator("#claim-guest")).to_be_visible()
    expect(ui.locator("#claim-guest-free")).to_be_hidden()
