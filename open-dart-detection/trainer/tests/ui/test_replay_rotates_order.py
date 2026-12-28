"""🔁 in an unranked game with several players: the next player starts the next game.

the starting order rotates, so the next player starts the next game.
"""
import json

from playwright.sync_api import expect

from trainer.tests.ui.test_invariants import _base_url
from trainer.tests.ui.test_modes import _start_overlay_gone
from trainer.tests.ui.test_setup_roster import _ensure_players
from trainer.tests.ui.setup_helpers import fill_name, game_is_on


def _state(page):
    return page.evaluate("fetch('/status').then(r => r.json()).then(v => v.state)")



def test_replay_moves_the_starting_order_up_by_one(ui):
    _ensure_players(ui, ["rotalice", "rotbob", "rotcarl"])
    ui.evaluate("(names) => localStorage.setItem('dt_play_lineup', JSON.stringify(names))",
                ["rotalice", "rotbob", "rotcarl"])
    ui.click("#view-play")
    ui.click("button.play-shelf-tile[data-mode='count_up']")
    _start_overlay_gone(ui)
    s = _wait_for(ui, "rotalice", 3, "count_up")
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


FIVE = ["ann", "bob", "cat", "dan", "eve"]


def _wait_for(page, first, n, mode):
    for _ in range(50):
        v = page.evaluate("fetch('/status').then(r => r.json())")
        s = v.get("state") or {}
        if s.get("players") and s["players"][0] == first:
            break
        page.wait_for_timeout(200)
    assert (v["mode"], len(s.get("players") or []), (s.get("players") or [None])[0]) == (mode, n, first), v
    game_is_on(page)
    return s


def _run(page, after=None):
    """The board's view of the running game, once it is another one than `after`."""
    for _ in range(50):
        v = page.evaluate("fetch('/status').then(r => r.json())")
        if v.get("state") and v["run_id"] != after:
            game_is_on(page)
            return v
        page.wait_for_timeout(200)
    raise AssertionError("no new game on the board: %s" % v)


def _leave(ui):
    ui.click("#newgame")
    ui.locator("#abandon-yes").click()
    expect(ui.locator("#view-play")).to_be_visible()


def _trainer_game(ui):
    """A solo game started on the Trainer side: the one this tablet remembers for Trainer."""
    _ensure_players(ui, FIVE)
    ui.locator("#modes button").filter(has_text="Count-Up").first.click()
    ui.wait_for_selector("#setup-pane", state="visible")
    fill_name(ui, "ann")
    ui.click("#setup-start")
    _start_overlay_gone(ui)
    _leave(ui)


def _party(ui):
    ui.evaluate("(names) => localStorage.setItem('dt_play_lineup', JSON.stringify(names))", FIVE)
    ui.click("#view-play")
    ui.click("button.play-shelf-tile[data-mode='party501']")
    ui.click("#play-opts-start")
    _start_overlay_gone(ui)
    _wait_for(ui, "ann", 5, "party501")


def _repeat(ui):
    ui.click("#repeatgame")
    ui.locator("#abandon-yes").click()


def test_repeat_in_a_play_game_starts_that_game_again_with_all_its_players(ui):
    _trainer_game(ui)
    _party(ui)
    _repeat(ui)
    s = _wait_for(ui, "bob", 5, "party501")
    assert s["players"] == ["bob", "cat", "dan", "eve", "ann"]      # the next player starts, as in every repeat
    _repeat(ui)
    _wait_for(ui, "cat", 5, "party501")


def _post(ui, path, body=None):
    r = ui.request.post(_base_url(ui) + path, headers={"Content-Type": "application/json"}, data=json.dumps(body or {}))
    assert r.ok, "POST %s: %s %s" % (path, r.status, r.text())


def _play_to_the_end(ui):
    """Everybody finishes 501 in ten darts, all of them in the 20 but one single 1."""
    t20, d20, s1 = (0.0, 103.0), (0.0, 166.0), (15.45, 47.55)
    visits = {name: [[t20] * 3, [t20] * 3, [t20, s1, d20], [d20]] for name in FIVE}
    for _ in range(4 * len(FIVE)):
        v = ui.evaluate("fetch('/status').then(r => r.json())")
        if v.get("is_over"):
            break
        s = v["state"]
        for x, y in visits[s.get("current_player") or s["players"][s["current"]]].pop(0):
            _post(ui, "/review/add", {"contact_mm": {"x": x, "y": y}})
        _post(ui, "/visit/new")
    expect(ui.locator("#results")).to_be_visible()


def test_repeat_after_a_finished_play_game_starts_it_with_all_its_players(ui):
    _trainer_game(ui)
    _party(ui)
    _play_to_the_end(ui)
    ui.click("#repeatgame")                            # the game is over: nothing to ask
    _wait_for(ui, "bob", 5, "party501")


def test_repeat_still_knows_the_play_game_after_the_page_was_reloaded(ui):
    _trainer_game(ui)
    _party(ui)
    ui.reload()
    expect(ui.locator(".pcards[data-many='1'] .pcard")).to_have_count(5)
    _repeat(ui)
    _wait_for(ui, "bob", 5, "party501")


def test_repeat_in_a_trainer_game_does_not_bring_back_the_play_game(ui):
    _ensure_players(ui, FIVE)
    _party(ui)
    _leave(ui)
    ui.click("#view-trainer")
    ui.locator("#modes button").filter(has_text="Count-Up").first.click()
    ui.wait_for_selector("#setup-pane", state="visible")
    fill_name(ui, "ann")
    ui.click("#setup-start")
    _start_overlay_gone(ui)
    first = _run(ui)
    _repeat(ui)
    again = _run(ui, after=first["run_id"])
    for v in (first, again):
        assert (v["mode"], v["player"]) == ("count_up", "ann") and "bob" not in json.dumps(v["state"]), v
