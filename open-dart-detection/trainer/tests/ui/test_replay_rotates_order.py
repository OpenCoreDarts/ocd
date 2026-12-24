"""🔁 in an unranked game with several players: the next player starts the next game.

the starting order rotates, so the next player starts the next game.
"""
from playwright.sync_api import expect

from trainer.tests.ui.test_modes import _start_overlay_gone
from trainer.tests.ui.test_setup_roster import _ensure_players
from trainer.tests.ui.setup_helpers import fill_slot


def _state(page):
    return page.evaluate("fetch('/status').then(r => r.json()).then(v => v.state)")



def test_replay_moves_the_starting_order_up_by_one(ui):
    _ensure_players(ui, ["rotalice", "rotbob", "rotcarl"])
    ui.locator("#modes button").filter(has_text="Count-Up").first.click()
    ui.wait_for_selector("#setup-pane", state="visible")
    ui.locator(".setup-n[data-n='3']").click()
    for i, n in enumerate(["rotalice", "rotbob", "rotcarl"]):
        fill_slot(ui, i, n)
    ui.click("#setup-start")
    _start_overlay_gone(ui)
    s = _state(ui)
    assert s["players"] == ["rotalice", "rotbob", "rotcarl"] and s["current_player"] == "rotalice"
    tablet_player = ui.locator("#name").input_value()

    ui.click("#repeatgame")
    ui.locator("#abandon-yes").click()                 # a game is running: replay asks first
    # The board has no game for a moment between "abandon" and "new" — wait for the new one.
    s = None
    for _ in range(50):
        s = _state(ui)
        if s and s.get("players", [None])[0] == "rotbob":
            break
        ui.wait_for_timeout(200)
    assert s and s["players"] == ["rotbob", "rotcarl", "rotalice"] and s["current_player"] == "rotbob"
    # the order moved by itself — that must not hand the tablet to another player
    expect(ui.locator("#name")).to_have_value(tablet_player)
