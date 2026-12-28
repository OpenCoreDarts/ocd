"""Shared steps for the browser tests: the Trainer's setup, which seats one player, and Play's
options, where a game for two or more is set up.

A named player is a compact row "colour · name · from home · ID · Change"; its name field is in
the page but hidden. A test changes the player the way a person does: Change, then type.
"""
import json

from playwright.sync_api import expect


def open_name(page) -> None:
    """Press Change when the player is the compact row; no-op when the field is already open."""
    ch = page.locator('[data-change="0"]')
    if ch.count() and ch.is_visible():
        ch.click()


def fill_name(page, name: str) -> None:
    open_name(page)
    page.fill("#slot-0", name)


def play_options(page, mode: str, names: list[str]) -> None:
    """Play with `names` checked in that order, and the options of `mode` open."""
    page.evaluate("(names) => localStorage.setItem('dt_play_lineup', JSON.stringify(names))", names)
    page.locator("#view-play").click()
    expect(page.locator("#play-root")).to_be_visible()
    expect(page.locator("#play-lineup .play-check[aria-pressed='true']")).to_have_count(len(names))
    page.locator("button.play-shelf-tile[data-mode='%s']" % mode).click()
    expect(page.locator("#play-opts-pane")).to_be_visible()


def play_opt(page, option: str):
    """One option's row in Play's options."""
    return page.locator("#play-opts-body [data-opt='%s']" % option)


def play_choose(page, option: str, choice: str) -> None:
    b = play_opt(page, option).get_by_role("button", name=choice, exact=True)
    b.click()
    expect(play_opt(page, option).get_by_role("button", name=choice, exact=True)).to_have_attribute(
        "aria-pressed", "true")


def play_ranked(page):
    """The Ranked switch, once the board has said who has a Player ID."""
    sw = play_opt(page, "ranked").get_by_role("button")
    expect(sw).to_be_enabled()
    return sw


def play_set_ranked(page, on: bool) -> None:
    """Ranked opens as it was last left on this tablet; set it whatever that was."""
    want = "true" if on else "false"
    if play_ranked(page).get_attribute("aria-pressed") != want:
        play_ranked(page).click()
    expect(play_ranked(page)).to_have_attribute("aria-pressed", want)


def game_is_on(page) -> None:
    """The page is through with starting the game. The board has the game a moment earlier, and until
    then the page drops a tap on Repeat or New game."""
    expect(page.locator("#msg-start")).not_to_contain_text("Checking the board", timeout=10_000)


def play_start(page) -> dict:
    """Start the game from Play's options and return the /game/new request it sent."""
    with page.expect_request(lambda r: r.url.endswith("/game/new") and r.method == "POST") as req:
        page.click("#play-opts-start")
    return json.loads(req.value.post_data or "{}")
