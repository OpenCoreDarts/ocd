"""Two setup details.

v63 — Checkout Routes: the number of rounds is free (1-20). Any count but 3 plays off the fixed
leaderboard, and the setup pane says so before the first dart.

v61 — Settings: a long backup list pushed "got it" off the page. The list shows the newest 7 and
folds the rest behind one button. Display only.

Standing rule: DOM ids and user-visible text only — never app globals.
"""
import json

from playwright.sync_api import expect


def _open_routes_setup(page):
    page.locator("#modes button").filter(has_text="Checkout Routes").first.click()
    page.wait_for_selector("#setup-pane", state="visible")


def test_rounds_stepper_counts_clamps_and_names_the_leaderboard(ui):
    _open_routes_setup(ui)
    val, note = ui.locator("#setup-rounds-val"), ui.locator("#setup-rounds-note")
    expect(val).to_have_text("3")
    expect(note).to_have_text("")
    ui.click("#setup-rounds-inc")
    ui.click("#setup-rounds-inc")
    expect(val).to_have_text("5")
    expect(note).to_contain_text("not ranked")
    # At a limit the button is DISABLED, so the count cannot leave 1-20 by construction.
    dec, inc = ui.locator("#setup-rounds-dec"), ui.locator("#setup-rounds-inc")
    for _ in range(4):
        dec.click()
    expect(val).to_have_text("1")            # never 0: that game is over before the first dart
    expect(dec).to_be_disabled()
    for _ in range(19):
        inc.click()
    expect(val).to_have_text("20")
    expect(inc).to_be_disabled()


def test_rounds_stepper_is_hidden_for_other_games(ui):
    ui.locator("#modes button").filter(has_text="Count-Up").first.click()
    ui.wait_for_selector("#setup-pane", state="visible")
    expect(ui.locator("#setup-rounds-val")).to_be_hidden()


def _serve_backups(page, n):
    rows = [{"name": "ocd-core-202611%02d-0300.tar.gz" % (30 - i), "size": 1000, "mtime": 0}
            for i in range(n)]

    def handler(route):
        if route.request.method != "GET":
            return route.continue_()
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"dir": "/tmp/b", "daily": True, "dir_ok": True,
                                       "archives": rows}))
    page.route("**/backup", handler)


def _open_settings(page):
    if page.locator("#user-pane").is_visible():
        page.click("#user-close")
    page.click("#start-settings")   # the Group ⚙ opens a Player ID screen
    page.wait_for_selector("#settings-pane", state="visible")


def test_backup_list_shows_seven_and_folds_the_rest(ui):
    _serve_backups(ui, 12)
    _open_settings(ui)
    imports = ui.locator("#backup-list button", has_text="Import")
    expect(imports).to_have_count(7)
    more = ui.locator("#backup-more")
    expect(more).to_have_text("show all 12 backups")
    more.click()
    expect(imports).to_have_count(12)
    ui.locator("#backup-more").click()
    expect(imports).to_have_count(7)


def test_a_short_backup_list_has_no_fold_button(ui):
    _serve_backups(ui, 7)
    _open_settings(ui)
    expect(ui.locator("#backup-list button", has_text="Import")).to_have_count(7)
    expect(ui.locator("#backup-more")).to_have_count(0)
