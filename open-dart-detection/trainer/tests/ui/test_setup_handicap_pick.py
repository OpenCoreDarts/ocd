"""Per-player answers from the shared setup schema: the Trainer's x01 Handicap, and
Play's Killer "Pick by hand". Both screens draw them from lib/setup_schema; each keeps its own memory.
"""
import json

from playwright.sync_api import expect

from trainer.tests.ui.setup_helpers import fill_slot
from trainer.tests.ui.test_setup_roster import _ensure_players


def _x01_three(ui):
    _ensure_players(ui, ["hcann", "hcbob", "hccat"])
    ui.locator("#modes button").filter(has_text="501").first.click()
    ui.wait_for_selector("#setup-pane", state="visible")
    ui.locator(".setup-n[data-n='3']").click()
    for i, n in enumerate(["hcann", "hcbob", "hccat"]):
        fill_slot(ui, i, n)


def test_trainer_x01_handicap_sends_each_players_start_and_finish(ui):
    _x01_three(ui)
    # one Finish for everyone, no per-player finish rows
    expect(ui.locator("[data-opt='finish']")).to_be_visible()
    expect(ui.locator("[data-seat='finish']")).to_have_count(0)
    ui.locator("#setup-handicap").click()
    # Handicap: the shared start and finish and the legs give way to a start and finish per player
    expect(ui.locator("[data-opt='start']")).to_have_count(0)
    expect(ui.locator("[data-opt='finish']")).to_have_count(0)
    expect(ui.locator("[data-opt='match_legs']")).to_have_count(0)
    expect(ui.locator("[data-seat='start']")).to_have_count(3)
    expect(ui.locator("[data-seat='finish']")).to_have_count(3)
    ui.locator("[data-seat='start'][data-i='1'] button[data-v='301']").click()
    ui.locator("[data-seat='finish'][data-i='2'] button[data-v='straight']").click()
    expect(ui.locator("#setup-title")).to_contain_text("handicap · mixed finish")
    with ui.expect_request(lambda r: r.url.endswith("/game/new") and r.method == "POST") as req:
        ui.click("#setup-start")
    cfg = json.loads(req.value.post_data or "{}")["config"]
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
