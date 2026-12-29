"""Every pane a player reads outside the game panel, opened the way a player opens it.

One table for the measuring tests of the UI layout pass: the type scale, the hit areas, the colour of a button and the words on the screen are
checked on the same panes, so a pane added here is checked by all four.

Each opener takes the page (start screen up, no pane open) and returns the CSS selectors of the
roots to measure. Standing rule: HTTP, DOM ids and user-visible text only.
"""
import pytest
from playwright.sync_api import expect

from trainer import identity
from trainer.tests.ui import test_shell_edges as se
from trainer.tests.ui.test_setup_roster import _ensure_players

PORTRAIT = {"width": 800, "height": 1280}
LANDSCAPE = {"width": 1280, "height": 800}
SIZES = [pytest.param(PORTRAIT, id="portrait"), pytest.param(LANDSCAPE, id="landscape")]


def _home(view):
    def go(ui):
        _ensure_players(ui, ["tourann", "tourbob"])
        ui.evaluate("v => localStorage.setItem('ocd-view', v)", view)
        ui.reload(wait_until="domcontentloaded")
        root = {"trainer": "#start", "play": "#play-root", "tournaments": "#tournaments-root"}[view]
        expect(ui.locator(root)).to_be_visible(timeout=10_000)
        expect(ui.locator("#home-bar")).to_be_visible(timeout=10_000)
        ui.wait_for_timeout(300)
        return [root, "#home-bar"]
    return go


def _home_again(ui):
    """The Trainer home of a player with a finished game: the Play again card and its numbers."""
    from trainer.tests.ui.test_stats_player_pane import _seed_count_up_game
    _ensure_players(ui, ["tourann"])
    _seed_count_up_game(ui, "tourann")
    ui.evaluate("() => { localStorage.setItem('dt_name', 'tourann'); localStorage.setItem('ocd-view', 'trainer') }")
    ui.request.post(ui.evaluate("location.origin") + "/game/abandon",
                    headers={"Content-Type": "application/json"}, data="{}")
    ui.reload(wait_until="domcontentloaded")
    expect(ui.locator("#home-again")).to_be_visible(timeout=10_000)
    ui.wait_for_timeout(300)
    return ["#start", "#home-bar"]


def _tournament_new(ui):
    ui.click("#view-tournaments")
    expect(ui.locator("#tournaments-root")).to_be_visible()
    ui.click("#t-new-btn")
    expect(ui.locator("#t-screen-create")).to_be_visible()
    return ["#tournaments-root"]


def _player_id_words(ui):
    """Player ID's words step: the 12 words to write down."""
    from trainer.tests.ui.test_player_id_screen import _open_player_id
    _ensure_players(ui, ["tourwords"])
    _open_player_id(ui, "tourwords")
    ui.locator("#claim-backup-show").click()
    if ui.locator("#claim-approve").is_visible():
        ui.locator("#claim-approve-list button").first.click()
    expect(ui.locator("#claim-words")).to_be_visible()
    return ["#claim-pane"]


def _sharing(ui):
    """The question before a player's games are sent. The tour's board has no server to send to: the
    answers it would give are put in its place."""
    import json
    row = {"name": "tourann", "sharing": "ask"}
    ui.route("**/roster", lambda r: r.fulfill(json={
        "players": [row], "sending": {"host": "stats.example", "photos": True}})
        if r.request.method == "POST" and json.loads(r.request.post_data)["player"] == "tourann" else r.continue_())
    ui.click("#user-chip")
    ui.fill("#user-add", "tourann")
    ui.click("#user-add-go")
    expect(ui.locator("#sharing-pane")).to_be_visible()
    return ["#sharing-pane"]


def _tournament(ui):
    from trainer.tests.ui.test_tournament_entrants import _open_new_tournament
    _ensure_players(ui, ["tourann", "tourbob"])
    _open_new_tournament(ui, "thursday")
    return ["#tournaments-root"]


def _tournament_pool(ui):
    """An open pool in play: one name tapped, a player's own rules, the add row open."""
    r = ui.request.post(ui.evaluate("location.origin") + "/tournament/new", data={
        "name": "party", "format": "open_pool", "legs_to_win": 1, "ranked": False, "handicap": True,
        "target_games": 3, "entrants": [{"name": "tourann"}, {"name": "tourbob", "start": 301},
                                        {"name": "tourcat"}, {"name": "tourdan"}]})
    assert r.ok, r.text()
    ui.click("#view-tournaments")
    ui.locator("#t-list button", has_text="party").first.click()
    ui.locator("#t-who-chips button", has_text="tourcat").click()
    ui.click("#t-pool-add")
    expect(ui.locator("#t-add")).to_be_visible()
    return ["#tournaments-root"]


def _tournament_playoffs(ui):
    roots = _tournament_pool(ui)
    ui.click("#t-pool-playoffs")
    expect(ui.locator("#t-po-go")).to_be_visible()
    return roots


def _stats_player(ui):
    from trainer.tests.ui.test_stats_player_pane import _seed_count_up_game
    _seed_count_up_game(ui, "tourann")
    ui.click("#show-stats")
    expect(ui.locator("#stats-pane")).to_be_visible()
    ui.select_option("#stats-player-sel", "tourann")
    expect(ui.locator("#stats-sec-summary")).to_be_visible(timeout=10_000)
    return ["#stats-pane"]


def open_result(ui, from_play=False, player="tourann"):
    """A 170 checkout finished in one visit, its result opened from the game panel's See results.
    `from_play`: a two-player game started in Play (its result offers Play again and Swap order)."""
    from trainer.tests.ui.test_id_nudges import _checkout_170
    from trainer.tests.ui.test_summary import _open_recap
    players = [player, "tourbob"] if from_play else [player]
    if from_play:
        _ensure_players(ui, players)
        ui.evaluate("ps => { localStorage.setItem('dt_play_lineup', JSON.stringify(ps));"
                    " localStorage.setItem('dt_play_last', JSON.stringify({mode: 'x01', players: ps,"
                    " cfg: {players: ps, start: 170, double_out: false, catch_up: false,"
                    " origin: 'play'}}));"
                    " localStorage.setItem('ocd-view', 'play') }", players)
    else:   # the tablet started it (setup / the home's Play again write it): the game to repeat
        ui.evaluate("p => localStorage.setItem('dt_last_game', JSON.stringify({mode: 'x01', players: [p],"
                    " cfg: {players: [p], start: 170, double_out: false}}))", player)
    _checkout_170(ui, *players)
    _open_recap(ui)
    expect(ui.locator("#summary-recap")).to_be_visible(timeout=10_000)
    expect(ui.locator("#summary-id-nudge")).to_be_visible(timeout=10_000)
    ui.wait_for_timeout(300)
    return ["#summary-pane"]


def _result(ui):
    return open_result(ui)


def _result_play(ui):
    return open_result(ui, from_play=True)


def _wrap(opener):
    def go(ui):
        return [opener(ui)]
    return go


PANES = {name: _wrap(fn) for name, fn in se.SCREENS.items()}
PANES.update({
    "home-trainer": _home("trainer"), "home-play": _home("play"),
    "home-tournaments": _home("tournaments"), "tournament": _tournament,
    "stats-player": _stats_player, "result": _result, "result-play": _result_play,
    "home-again": _home_again, "tournament-new": _tournament_new, "sharing": _sharing,
    "tournament-pool": _tournament_pool, "tournament-playoffs": _tournament_playoffs,
})
if identity.AVAILABLE:
    PANES["player-id-words"] = _player_id_words
if not identity.AVAILABLE:
    PANES.pop("player-id", None)


def open_pane(ui, name, size):
    ui.set_viewport_size(size)
    if ui.locator("#user-pane").is_visible():
        ui.click("#user-close")
    roots = PANES[name](ui)
    ui.wait_for_timeout(150)
    return roots
