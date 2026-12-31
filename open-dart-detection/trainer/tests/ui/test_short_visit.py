"""✓ Confirm with darts missing, where it ends the visit: it would give the turn to the other player,
and the third dart would count for them. The key row asks first."""
import pytest
from playwright.sync_api import expect

from trainer.tests.ui.test_party501 import MISS, T20, _hold, _post

ASK = ("#short-keep", "#short-pass")
SIZES = [(360, 740), (800, 1280), (1280, 800)]


def _match(ui, legs=2, size=(800, 1280), **config):
    ui.set_viewport_size({"width": size[0], "height": size[1]})
    _post(ui, "/game/new", {"mode": "match501", "player": "ann", "config": {
        "players": ["ann", "bob"], "legs": legs, "ranked": False, "starter_mode": "off", **config}})
    ui.reload(wait_until="domcontentloaded")
    expect(ui.locator("#save")).to_be_visible()


def _state(ui):
    return ui.evaluate("async () => (await (await fetch('/status')).json())")


def _asked(ui, words):
    expect(ui.locator("#msg")).to_have_text(words)
    for key in ASK:
        expect(ui.locator(key)).to_be_visible()
    expect(ui.locator("#save")).to_be_hidden()


def _gone(ui):
    for key in ASK:
        expect(ui.locator(key)).to_be_hidden()
    expect(ui.locator("#save")).to_be_visible()


@pytest.mark.parametrize("size", SIZES, ids=lambda s: "%dx%d" % s)
def test_two_darts_are_asked_about_and_the_third_still_counts_for_the_thrower(ui, size):
    _match(ui, size=size)
    _hold(ui, T20, T20)
    row = ui.locator("#action-main").bounding_box()
    ui.click("#save")
    _asked(ui, "Only two darts. Pass the turn?")
    assert ui.locator("#action-main").bounding_box() == row, "nothing on the panel moves"
    for key in ASK:
        k = ui.locator(key)
        assert k.bounding_box()["height"] >= 44 and k.evaluate(
            "e => e.scrollWidth <= e.clientWidth + 1 && e.scrollHeight <= e.clientHeight + 1"), key
    assert len(_state(ui)["held"]) == 2, "nothing is confirmed yet"
    _hold(ui, MISS)                                     # the third dart: the question has answered itself
    _gone(ui)
    ui.click("#save")
    expect(ui.locator("#msg")).not_to_contain_text("Pass the turn?")
    assert _state(ui)["state"]["remaining"] == [381, 501]


def test_one_dart_then_pass(ui):
    _match(ui)
    _hold(ui, T20)
    ui.click("#save")
    _asked(ui, "Only one dart. Pass the turn?")
    ui.wait_for_timeout(450)
    ui.click("#short-pass")
    _gone(ui)
    s = _state(ui)["state"]
    assert s["remaining"] == [441, 501] and s["current_player"] == "bob"


def test_cancel_confirms_nothing(ui):
    _match(ui)
    _hold(ui, T20, T20)
    ui.click("#save")
    _asked(ui, "Only two darts. Pass the turn?")
    ui.click("#short-keep")
    _gone(ui)
    expect(ui.locator("#msg")).not_to_contain_text("Pass the turn?")
    assert len(_state(ui)["held"]) == 2


def test_a_double_tap_on_confirm_does_not_answer_the_question(ui):
    _match(ui)
    _hold(ui, T20, T20)
    box = ui.locator("#save").bounding_box()
    ui.mouse.dblclick(box["x"] + box["width"] * 0.7, box["y"] + box["height"] / 2)
    _asked(ui, "Only two darts. Pass the turn?")
    assert len(_state(ui)["held"]) == 2


def test_a_bust_and_a_game_that_waits_for_the_pull_are_confirmed_at_once(ui):
    _match(ui, start=101)
    _hold(ui, T20, T20)                                 # 101 - 120: bust with two darts
    ui.click("#save")
    ui.wait_for_function("async () => !(await (await fetch('/status')).json()).held.length")
    _post(ui, "/game/abandon", {"reason": "new_game"})
    _post(ui, "/game/new", {"mode": "party501", "config": {"players": ["ann", "bob"]}})
    ui.reload(wait_until="domcontentloaded")
    _hold(ui, T20, T20)
    ui.click("#save")
    ui.wait_for_function("async () => !(await (await fetch('/status')).json()).held.length")


def _game(ui, mode, players=("ann", "bob"), **config):
    ui.set_viewport_size({"width": 360, "height": 740})
    _post(ui, "/game/new", {"mode": mode, "player": players[0], "config": {"players": list(players), **config}})
    ui.reload(wait_until="domcontentloaded")
    expect(ui.locator("#save")).to_be_visible()


@pytest.mark.parametrize("mode", ["cricket", "killer", "gotcha", "scram", "tictactoe", "beat_score"])
def test_the_games_that_pass_the_turn_at_confirm_ask_too(ui, mode):
    _game(ui, mode, ("ann", "bob", "cat") if mode == "killer" else ("ann", "bob"))
    _hold(ui, MISS, MISS)
    ui.click("#save")
    _asked(ui, "Only two darts. Pass the turn?")
    expect(ui.locator("#short-pass")).to_have_text("Pass the turn")
    ui.wait_for_timeout(450)
    ui.click("#short-pass")
    _gone(ui)
    assert _state(ui)["state"]["current"] == 1


def test_alone_at_cricket_it_is_the_visit_that_ends(ui):
    _game(ui, "cricket", ["ann"])
    _hold(ui, T20)
    ui.click("#save")
    _asked(ui, "Only one dart. End this visit?")
    key = ui.locator("#short-pass")
    expect(key).to_have_text("End the visit")
    assert key.evaluate("e => e.scrollWidth <= e.clientWidth + 1 && e.scrollHeight <= e.clientHeight + 1")
    ui.wait_for_timeout(450)
    key.click()
    _gone(ui)
    assert not _state(ui)["held"]


def test_the_one_dart_that_claims_a_number_for_killer_is_confirmed_at_once(ui):
    _post(ui, "/game/new", {"mode": "killer", "player": "ann", "config": {
        "players": ["ann", "bob", "cat"], "assign": "claim"}})
    ui.reload(wait_until="domcontentloaded")
    assert _state(ui)["state"]["game"] == "killer_claim"
    _hold(ui, T20)
    ui.click("#save")
    ui.wait_for_function("async () => !(await (await fetch('/status')).json()).held.length")
    _gone(ui)
