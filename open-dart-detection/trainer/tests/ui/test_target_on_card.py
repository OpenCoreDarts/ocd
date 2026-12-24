"""Around the Clock with two or more players: every card says the number its player is on,
because each player can be on a different number.

Each player moves to the next number on their own hits, so the players are on different numbers
and the board highlights only the thrower's. The big number stays the game's score;
the number to hit leads the round's row on every card ("on 14 · Rd 6"), waiting or throwing, so no
card grows a row.

Standing rule: DOM ids, HTTP endpoints and user-visible text only — never app globals.
"""
from playwright.sync_api import expect

from trainer.tests.ui.test_visit_flow import _base_url, _mm, _post_json


def _start(page, config=None, players=("tgtann", "tgtbob")):
    _post_json(page, "/game/new", {"mode": "around_the_clock", "player": players[0],
                                   "config": {"players": list(players), **(config or {})}})
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="hidden", timeout=10_000)


def _cards(page):
    return page.locator("#match-board .pcard")


def _status(page):
    return page.request.get(_base_url(page) + "/status").json()


def test_every_card_says_the_number_its_player_is_on(ui):
    ui.set_viewport_size({"width": 800, "height": 1280})
    _start(ui)
    cards = _cards(ui)
    expect(cards).to_have_count(2)
    # Before a dart both are on 1, and both cards say so (the waiting one too).
    expect(cards.nth(0).locator(".sc-target")).to_have_text("on 1")
    expect(cards.nth(1).locator(".sc-target")).to_have_text("on 1")
    # It leads the round's row; the card has no extra row (four cards in portrait are tight).
    expect(cards.nth(1).locator(".sc-meta", has=ui.locator(".sc-target"))).to_have_text("on 1 · Rd 1")
    # The first player hits 1, 2, 3: their card moves with the darts in the board, as the board does.
    for s in ("S1", "S2", "S3"):
        _post_json(ui, "/review/add", {"contact_mm": _mm(s)})
    expect(cards.nth(0).locator(".sc-target")).to_have_text("on 4")
    st = _status(ui)
    assert str(st.get("preview_target")) == "4", "the card and the board highlight disagree: %r" % st
    _post_json(ui, "/visit/new", {})       # the pull: the visit counts and the turn moves
    # Now the second player throws: the first player's card, waiting, still says 4.
    expect(cards.nth(0).locator(".sc-target")).to_have_text("on 4")
    expect(cards.nth(1).locator(".sc-target")).to_have_text("on 1")
    _post_json(ui, "/review/add", {"contact_mm": _mm("S1")})
    expect(cards.nth(1).locator(".sc-target")).to_have_text("on 2")
    expect(cards.nth(0).locator(".sc-target")).to_have_text("on 4")
    # The big number is still the game's score, digits only.
    assert cards.nth(0).locator(".sc-score").inner_text().strip().isdigit()


def test_doubles_say_the_double(ui):
    _start(ui, {"variant": "doubles"})
    cards = _cards(ui)
    expect(cards.nth(0).locator(".sc-target")).to_have_text("on D1")
    expect(cards.nth(1).locator(".sc-target")).to_have_text("on D1")


def test_a_game_where_everyone_is_on_the_rounds_number_has_no_target_row(ui):
    """Around the World, Shanghai, Bob's 27: every player throws at the round's number, which the
    board highlights — a row per card would only repeat it."""
    _post_json(ui, "/game/new", {"mode": "shanghai", "player": "tgtann",
                                 "config": {"players": ["tgtann", "tgtbob"]}})
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="hidden", timeout=10_000)
    expect(_cards(ui)).to_have_count(2)
    expect(ui.locator("#match-board .sc-target")).to_have_count(0)
