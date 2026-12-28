"""New game asks to abandon only a game that is RUNNING on the board.

a Gotcha (a party mode) ended and was released on the board at 21:52; at 23:14 a
tablet that had been idle since still remembered it, and New game asked "Start a new game? This
will abandon the current game" about a game that did not exist — twice, and flashed it once more
while the next game started. The question is now decided from a fresh /status: a running game is
asked about exactly as before; a finished one, or none, is not.

Standing rule: DOM ids and user-visible text only — never app globals.
"""
import json

from playwright.sync_api import expect

from trainer.tests.ui.test_invariants import _base_url


def _post(ui, path, body=None):
    r = ui.request.post(_base_url(ui) + path, headers={"Content-Type": "application/json"},
                        data=json.dumps(body or {}))
    assert r.ok, "POST %s failed: %s %s" % (path, r.status, r.text())
    return r


def _start_gotcha(ui, target=301):
    _post(ui, "/game/new", {"mode": "gotcha", "player": "cora",
                            "config": {"players": ["cora", "ann"], "target": target}})
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="hidden", timeout=10_000)   # the tab now knows the game


def _tap_new_game(ui):
    ui.locator("#newgame").evaluate("el => el.click()")


def test_a_running_game_is_still_asked_about(ui):
    _start_gotcha(ui)
    _tap_new_game(ui)
    expect(ui.locator("#abandon-pane")).to_be_visible()
    ui.locator("#abandon-no").click()
    expect(ui.locator("#abandon-pane")).to_be_hidden()


def test_a_finished_party_game_is_let_go_without_asking(ui):
    """Gotcha to 20: one S20 wins it. The pull finishes the game; New game asks nothing."""
    _start_gotcha(ui, target=20)
    _post(ui, "/review/add", {"contact_mm": {"x": 0.0, "y": 50.0}})
    _post(ui, "/visit/new")
    status = ui.request.get(_base_url(ui) + "/status").json()
    assert status["is_over"] is True
    _tap_new_game(ui)
    expect(ui.locator("#play-root")).to_be_visible()      # a party game leads back to Play
    ui.wait_for_timeout(600)
    expect(ui.locator("#abandon-pane")).to_be_hidden()
    assert ui.request.get(_base_url(ui) + "/status").json()["mode"] is None   # released (post_game)


def test_a_tab_that_remembers_a_game_the_board_released_asks_nothing(ui):
    """The field case: the board has no game, the tab still thinks one is on."""
    _start_gotcha(ui)
    # the tab sleeps (the field tablet was idle for an hour): it hears nothing from the board's
    # poll or event stream, so nothing on its own path can forget the game
    ui.route("**/poll*", lambda route: route.abort())
    ui.route("**/events*", lambda route: route.abort())
    # another tablet releases it; this tab is not told
    _post(ui, "/game/abandon", {"reason": "new_game"})
    _tap_new_game(ui)
    expect(ui.locator("#play-root")).to_be_visible()      # a party game leads back to Play
    ui.wait_for_timeout(600)
    expect(ui.locator("#abandon-pane")).to_be_hidden()
    _tap_new_game(ui)                      # and again: the stale game is forgotten, not re-asked
    ui.wait_for_timeout(600)
    expect(ui.locator("#abandon-pane")).to_be_hidden()


def test_clear_visit_says_it_is_checking_and_holds_the_key(ui):
    """The clean-board check can take seconds (4.5 s on a live board). While it runs
    the key is disabled and the line says so, then it says what it found."""
    _post(ui, "/game/new", {"mode": "count_up", "player": "cora",
                            "config": {"players": ["cora"], "rounds": 3}})
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="hidden", timeout=10_000)
    _post(ui, "/review/add", {"contact_mm": {"x": 0.0, "y": 50.0}})
    ui.wait_for_timeout(800)

    held = {}

    def slow(route):
        held["route"] = route              # answered later: the check is still running
    ui.route("**/review/clear", slow)
    ui.locator("#visit").evaluate("el => el.click()")
    expect(ui.locator("#msg")).to_have_text("checking the board…")
    expect(ui.locator("#visit")).to_be_disabled()
    ui.wait_for_timeout(1200)              # several poll ticks: nothing writes over the line
    expect(ui.locator("#msg")).to_have_text("checking the board…")
    held["route"].continue_()
    expect(ui.locator("#msg")).to_have_text("visit cleared — same player throws again")
    expect(ui.locator("#visit")).to_be_enabled()
