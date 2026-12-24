"""x01 for 2–3 players in legs, and its catch-up round."""
from playwright.sync_api import expect

from trainer.tests.ui.setup_helpers import fill_slot
from trainer.tests.ui.test_setup_roster import _ensure_players


def _three(ui):
    _ensure_players(ui, ["tpann", "tpbob", "tpcat"])
    ui.locator("#modes button").filter(has_text="501").first.click()
    ui.wait_for_selector("#setup-pane", state="visible")
    ui.locator(".setup-n[data-n='3']").click()
    for i, n in enumerate(["tpann", "tpbob", "tpcat"]):
        fill_slot(ui, i, n)


def test_one_game_offers_the_catch_up_round(ui):
    _three(ui)
    expect(ui.locator("#setup-pane")).to_contain_text("Catch-up round")
    sw = ui.locator("#setup-catch_up")
    expect(sw).to_be_visible()
    expect(sw).not_to_be_checked()
    expect(ui.locator("#setup-catch_up-note")).to_contain_text("ends on the first finish")
    sw.click()
    expect(sw).to_be_checked()
    expect(ui.locator("#setup-catch_up-note")).to_contain_text("same number of visits")
    expect(ui.locator("[data-opt='start']")).to_be_visible()


def test_three_players_first_to_two_starts_a_legged_game(ui):
    _three(ui)
    ui.locator("[data-opt='match_legs'] button[data-v='2']").click()
    expect(ui.locator("[data-opt='start']")).to_have_count(0)            # 501 double-out: no start
    expect(ui.locator("#setup-pane")).not_to_contain_text("Catch-up round")
    ui.locator("[data-opt='match_starter'] button[data-v='off']").click()
    ui.click("#setup-start")
    cards = ui.locator(".pcards[data-n='3'] .pcard")
    expect(cards).to_have_count(3)
    for n in ("tpann", "tpbob", "tpcat"):
        expect(ui.locator(".pcards")).to_contain_text(n)
    expect(ui.locator("body")).to_contain_text("first to 2")
