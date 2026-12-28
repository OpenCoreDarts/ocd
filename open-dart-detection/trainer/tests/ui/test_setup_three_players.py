"""X01 for three players in legs, and its catch-up round: set up in Play."""
from playwright.sync_api import expect

from trainer.tests.ui.setup_helpers import play_choose, play_opt, play_options
from trainer.tests.ui.test_setup_roster import _ensure_players


def _three(ui):
    _ensure_players(ui, ["tpann", "tpbob", "tpcat"])
    play_options(ui, "x01", ["tpann", "tpbob", "tpcat"])


def test_one_game_offers_the_catch_up_round(ui):
    _three(ui)
    row = play_opt(ui, "catch_up")
    expect(row).to_contain_text("Catch-up round")
    expect(row.get_by_role("button")).to_have_attribute("aria-pressed", "false")
    expect(row).to_contain_text("ends on the first finish")
    row.get_by_role("button").click()
    expect(row.get_by_role("button")).to_have_attribute("aria-pressed", "true")
    expect(row).to_contain_text("same number of visits")
    expect(play_opt(ui, "start")).to_be_visible()


def test_three_players_first_to_two_starts_a_legged_game(ui):
    _three(ui)
    play_choose(ui, "match_legs", "2")
    expect(play_opt(ui, "start")).to_have_count(0)            # 501 double-out: no start
    expect(play_opt(ui, "catch_up")).to_have_count(0)
    play_choose(ui, "match_starter", "Player 1")
    ui.click("#play-opts-start")
    cards = ui.locator(".pcards[data-n='3'] .pcard")
    expect(cards).to_have_count(3)
    for n in ("tpann", "tpbob", "tpcat"):
        expect(ui.locator(".pcards")).to_contain_text(n)
    expect(ui.locator("body")).to_contain_text("first to 2")
