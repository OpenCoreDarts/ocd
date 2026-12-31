"""Tournament entrants: the board's players are one tap each.

On a tournament's Entrants screen the board's players could not be selected. The roster was offered only through a
`<datalist>` on the name box, and the tablet's browser shows no datalist dropdown — so the
board's players were invisible and every entrant had to be typed.

Standing rule: DOM ids, HTTP endpoints and user-visible text only — never app globals.
"""
import json

from playwright.sync_api import expect

from trainer.tests.ui.test_invariants import _base_url
from trainer.tests.ui.test_setup_roster import _ensure_players




def _open_new_tournament(page, name):
    resp = page.request.post(
        _base_url(page) + "/tournament/new",
        headers={"Content-Type": "application/json"},
        data=json.dumps({"name": name, "format": "single_elim", "legs_to_win": 1,
                         "ranked": False}),
    )
    assert resp.ok, "POST /tournament/new failed: %s %s" % (resp.status, resp.text())
    page.click("#view-tournaments")
    expect(page.locator("#tournaments-root")).to_be_visible()
    page.locator("#t-list button", has_text=name).first.click()
    expect(page.locator("#t-entrants-block")).to_be_visible()


def test_tournament_entrants_are_one_tap_from_the_boards_players(ui):
    _ensure_players(ui, ["cupalice", "cupbob"])
    _open_new_tournament(ui, "friday")

    # no browser suggestion list: it shows nothing on the tablet
    expect(ui.locator("#t-roster-dl")).to_have_count(0)
    assert ui.locator("#t-entrant-name").get_attribute("list") is None

    alice = ui.locator("#t-roster button", has_text="cupalice")
    expect(alice).to_be_visible()
    expect(ui.locator("#t-roster button", has_text="cupbob")).to_be_visible()
    alice.click()

    expect(ui.locator("#t-entrants")).to_contain_text("cupalice")
    # an entered player is not offered again; the others still are
    expect(ui.locator("#t-roster button", has_text="cupalice")).to_have_count(0)
    expect(ui.locator("#t-roster button", has_text="cupbob")).to_be_visible()
    # the typed name box stays, empty, for a new name
    expect(ui.locator("#t-entrant-name")).to_have_value("")

    ui.locator("#t-roster button", has_text="cupbob").click()
    expect(ui.locator("#t-entrants")).to_contain_text("cupbob")
    expect(ui.locator("#t-goto-plan")).to_be_enabled()


def test_a_typed_new_name_still_adds_an_entrant(ui):
    _ensure_players(ui, ["cupalice"])
    _open_new_tournament(ui, "saturday")
    ui.fill("#t-entrant-name", "newcomer")
    ui.click("#t-entrant-add")
    expect(ui.locator("#t-entrants")).to_contain_text("newcomer")
    expect(ui.locator("#t-roster button", has_text="cupalice")).to_be_visible()


def test_a_typed_name_already_entered_is_refused_with_a_message(ui):
    _ensure_players(ui, ["cupalice"])
    _open_new_tournament(ui, "sunday")
    ui.locator("#t-roster button", has_text="cupalice").click()
    expect(ui.locator("#t-entrants")).to_contain_text("cupalice")
    ui.fill("#t-entrant-name", "  CupAlice ")
    ui.click("#t-entrant-add")
    expect(ui.locator("#t-msg")).to_contain_text("already entered")
    expect(ui.locator("#t-entrants > div")).to_have_count(1)


def test_a_name_entered_by_mistake_goes_with_one_tap(ui):
    _ensure_players(ui, ["cupalice"])
    _open_new_tournament(ui, "tuesday")
    expect(ui.locator("#t-goto-why")).to_have_text("Two players or more, then the overview.")
    for name in ("bbo", "cat"):
        ui.fill("#t-entrant-name", name)
        ui.click("#t-entrant-add")
        expect(ui.locator("#t-entrants")).to_contain_text(name)
    expect(ui.locator("#t-goto-why")).to_have_text("")
    key = ui.get_by_role("button", name="Remove bbo")
    box = key.bounding_box()
    assert min(box["width"], box["height"]) >= 44, box
    key.click()
    expect(ui.locator("#t-msg")).to_have_text("bbo is out")
    expect(ui.locator("#t-entrants")).not_to_contain_text("bbo")
    expect(ui.locator("#t-entrants")).to_contain_text("cat")
