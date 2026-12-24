"""After an online match the results screen's button is the room's Standings.
An online match writes no row to this board's
leaderboards, so "Leaderboards" there led to a table the match had not changed.

Standing rule: HTTP, DOM ids, user-visible text only — never app globals."""
import json

from playwright.sync_api import expect

from trainer.tests.ui.test_online_match_paint import _BOUND
from trainer.tests.ui.test_summary import _finish_count_up

_HUB = "https://dart-room.example"


def _view(over):
    v = json.loads(json.dumps(_BOUND))
    v["run_id"] = "online-abc123"
    v["online"]["hub_url"] = _HUB
    if over:
        v.update(rev=2, is_over=True)
        v["state"].update(is_over=True, legs=[3, 2], remaining=[0, 140], winner="ann")
        v["online"] = {"bound": False, "last_match": {"match_id": "abc123", "status": "done"}}
    return v


def test_the_results_button_reads_standings_after_an_online_match(ui):
    state = {"over": False}

    def _ok(route):
        route.fulfill(status=200, content_type="application/json", body=json.dumps(_view(state["over"])))

    ui.route("**/status", _ok)
    ui.route("**/poll*", _ok)
    ui.context.route(_HUB + "/**", lambda r: r.fulfill(status=200, content_type="text/html", body="standings"))
    ui.reload(wait_until="domcontentloaded")
    expect(ui.locator("#match-ui-root")).to_be_visible(timeout=10_000)   # bound: the hub is known
    state["over"] = True
    results = ui.locator("#results")
    expect(results).to_be_visible(timeout=10_000)
    results.click()
    expect(ui.locator("#summary-pane")).to_be_visible(timeout=10_000)
    button = ui.locator("#summary-lb")
    expect(button).to_have_text("Standings")       # a drawn icon, not 📊
    with ui.expect_popup() as pop:
        button.click()
    assert pop.value.url == _HUB + "/match/abc123/standings"
    expect(ui.locator("#summary-pane")).to_be_visible()       # the board's own page stays put
    expect(ui.locator("#lb-pane")).to_be_hidden()


def test_the_results_button_stays_leaderboards_after_a_game_on_this_board(ui):
    _finish_count_up(ui)
    ui.locator("#results").click()
    expect(ui.locator("#summary-pane")).to_be_visible(timeout=10_000)
    button = ui.locator("#summary-lb")
    expect(button).to_have_text("Leaderboards")    # a drawn icon, not 📊
    button.click()
    expect(ui.locator("#lb-pane")).to_be_visible()
