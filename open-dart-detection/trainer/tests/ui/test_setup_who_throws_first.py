"""Who throws first in one unranked game: an unranked match offers a bull-off."""
from playwright.sync_api import expect

from trainer.tests.ui.setup_helpers import fill_slot
from trainer.tests.ui.test_setup_roster import _ensure_players


def test_a_two_player_one_game_501_offers_who_throws_first_and_a_bulloff_opens_the_bulloff(ui):
    _ensure_players(ui, ["wtann", "wtbob"])
    ui.locator("#modes button").filter(has_text="501").first.click()
    ui.wait_for_selector("#setup-pane", state="visible")
    ui.locator(".setup-n[data-n='2']").click()
    for i, n in enumerate(["wtann", "wtbob"]):
        fill_slot(ui, i, n)
    # the board signs both in a moment later and Ranked opens on: switch it off — a friendly of
    # one game, with its start row
    sw = ui.locator("#setup-ranked")
    expect(sw).to_be_enabled()
    sw.uncheck()
    expect(ui.locator("[data-opt='start']")).to_be_visible()
    expect(ui.locator("[data-opt='match_legs'] button[data-v='1']")).to_have_attribute("aria-checked", "true")
    row = ui.locator("[data-opt='match_starter']")
    expect(row).to_be_visible()
    for label in ("Player 1", "Random", "Bull-off · nearest dart", "Bull-off · official"):
        expect(row).to_contain_text(label)
    expect(row.locator("button[data-v='off']")).to_have_attribute("aria-checked", "true")
    row.locator("button[data-v='bulloff_official']").click()
    ui.click("#setup-start")
    # the board's bull-off panel (the #bull-screen cover is the online one), then the game
    expect(ui.locator("#game-shell")).to_have_attribute("data-board", "bulloff", timeout=10_000)
    expect(ui.locator("#match-board")).to_contain_text("Bull-off · official")
    expect(ui.locator("#match-board")).to_contain_text("to throw at the bull")
