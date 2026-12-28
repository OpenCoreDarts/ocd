"""Who throws first in one unranked game: an unranked match offers a bull-off."""
from playwright.sync_api import expect

from trainer.tests.ui.setup_helpers import play_choose, play_opt, play_options, play_ranked
from trainer.tests.ui.test_setup_roster import _ensure_players


def test_a_two_player_one_game_501_offers_who_throws_first_and_a_bulloff_opens_the_bulloff(ui):
    _ensure_players(ui, ["wtann", "wtbob"])
    play_options(ui, "x01", ["wtann", "wtbob"])
    # both have a Player ID and Ranked stays off until it is chosen: a friendly of one game, with
    # its start row
    expect(play_ranked(ui)).to_have_attribute("aria-pressed", "false")
    expect(play_opt(ui, "start")).to_be_visible()
    expect(play_opt(ui, "match_legs").get_by_role("button", name="1", exact=True)).to_have_attribute("aria-pressed", "true")
    row = play_opt(ui, "match_starter")
    expect(row).to_be_visible()
    for label in ("Player 1", "Random", "Bull-off · nearest dart", "Bull-off · official"):
        expect(row).to_contain_text(label)
    expect(row.get_by_role("button", name="Player 1")).to_have_attribute("aria-pressed", "true")
    play_choose(ui, "match_starter", "Bull-off · official")
    ui.click("#play-opts-start")
    # the board's bull-off panel (the #bull-screen cover is the online one), then the game
    expect(ui.locator("#game-shell")).to_have_attribute("data-board", "bulloff", timeout=10_000)
    expect(ui.locator("#match-board")).to_contain_text("Bull-off · official")
    expect(ui.locator("#match-board")).to_contain_text("to throw at the bull")
