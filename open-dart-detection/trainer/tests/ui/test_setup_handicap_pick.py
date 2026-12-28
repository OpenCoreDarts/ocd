"""Per-player answers from the shared setup schema, in Play: X01's Handicap and Killer's "Pick by
hand".
"""
import json

from playwright.sync_api import expect

from trainer.tests.ui.setup_helpers import play_opt, play_options, play_start
from trainer.tests.ui.test_setup_roster import _ensure_players


def test_x01_handicap_sends_each_players_start_and_finish(ui):
    names = ["hcann", "hcbob", "hccat"]
    _ensure_players(ui, names)
    play_options(ui, "x01", names)
    body = ui.locator("#play-opts-body")
    seats = body.locator("[data-play-seats]")
    # one Finish for everyone, no per-player rows
    expect(play_opt(ui, "finish")).to_be_visible()
    expect(seats).to_have_count(0)
    play_opt(ui, "handicap").get_by_role("button").click()
    # Handicap: the shared start and finish and the legs give way to a start and finish per player
    for gone in ("start", "finish", "match_legs"):
        expect(play_opt(ui, gone)).to_have_count(0)
    for name in names:
        for own in ("start", "finish"):
            expect(body.get_by_label("%s %s" % (name, own), exact=True)).to_be_visible()
    body.get_by_label("hcbob start", exact=True).get_by_role("button", name="301").click()
    body.get_by_label("hccat finish", exact=True).get_by_role("button", name="Straight out").click()
    cfg = play_start(ui)["config"]
    assert cfg["start"] == [501, 301, 501]
    assert cfg["double_out"] == [True, True, False]
    assert cfg["catch_up"] is False
    expect(ui.locator(".pcards[data-n='3'] .pcard")).to_have_count(3)


def test_play_killer_pick_by_hand_sends_one_number_each_and_remembers_it_in_play_only(ui):
    names = ["pkann", "pkbob", "pkcat"]
    _ensure_players(ui, names)
    ui.evaluate("""(names) => {
        localStorage.setItem('dt_play_lineup', JSON.stringify(names));
        localStorage.setItem('ocd-view', 'play');
    }""", names)
    ui.reload(wait_until="domcontentloaded")
    tile = ui.locator("button.play-shelf-tile[data-mode='killer']")
    expect(tile).to_be_visible(timeout=10_000)
    tile.click()
    ui.wait_for_selector("#play-opts-pane", state="visible")
    body = ui.locator("#play-opts-body")
    body.get_by_role("button", name="Pick by hand").click()
    picks = body.locator("select")
    expect(picks).to_have_count(3)
    # D20, D19, D18 to start; a number another player holds is not offered
    assert [picks.nth(i).input_value() for i in range(3)] == ["20", "19", "18"]
    assert picks.nth(0).locator("option[value='19']").count() == 0
    picks.nth(2).select_option("7")
    with ui.expect_request(lambda r: r.url.endswith("/game/new") and r.method == "POST") as req:
        ui.click("#play-opts-start")
    cfg = json.loads(req.value.post_data or "{}")["config"]
    assert cfg["assign"] == "pick" and cfg["numbers"] == [20, 19, 7]
    stored = ui.evaluate("""() => ({
        seats: localStorage.getItem('dt_play_seats_killer'),
        trainer: Object.keys(localStorage).filter((k) => k.startsWith('dt_') && !k.startsWith('dt_play_')
            && !['dt_name', 'dt_last_game'].includes(k)),
    })""")
    by = json.loads(stored["seats"])["by"]
    assert {n: by[n]["number"] for n in names} == dict(zip(names, [20, 19, 7]))
    assert not [k for k in stored["trainer"] if "killer" in k or "assign" in k], stored["trainer"]
