"""Party 501 — Play launches it with more than four players, cards compact, Skip player works."""
import json

from playwright.sync_api import expect

from trainer.tests.ui.test_invariants import _base_url

NAMES = ["ann", "bob", "cat", "dan", "eve", "fay"]


def _post(ui, path, body=None):
    r = ui.request.post(_base_url(ui) + path, headers={"Content-Type": "application/json"},
                        data=json.dumps(body or {}))
    assert r.ok, "POST %s failed: %s %s" % (path, r.status, r.text())
    return r


def test_party501_play_six_players_has_a_many_grid_and_skips_the_turn(ui):
    for name in NAMES:
        _post(ui, "/roster", {"player": name})
    ui.evaluate("(names) => localStorage.setItem('dt_play_lineup', JSON.stringify(names))", NAMES)
    ui.click("#view-play")
    expect(ui.locator("#play-root")).to_be_visible()

    # With 6 checked, ordinary tiles are capped at four; Party 501 stays playable.
    party = ui.locator("button.play-shelf-tile[data-mode='party501']")
    expect(party).to_be_visible()
    expect(party).not_to_have_attribute("aria-disabled", "true")
    expect(ui.locator("button.play-shelf-tile[data-mode='x01']")).to_have_attribute("aria-disabled", "true")
    party.click()
    expect(ui.locator("#play-opts-pane")).to_be_visible()
    expect(ui.locator("#play-opts-body")).to_contain_text("Skip player")
    ui.click("#play-opts-start")
    ui.wait_for_selector("#board-svg", state="visible")
    ui.wait_for_function("() => getComputedStyle(document.getElementById('start')).display === 'none'")

    expect(ui.locator(".pcards[data-many='1'] .pcard")).to_have_count(6)
    expect(ui.locator("#skip-player")).to_be_visible()
    expect(ui.locator(".pcards .pcard.is-turn .pcard-name").first).to_have_text("ann")
    ui.click("#skip-player")
    expect(ui.locator("#msg")).to_contain_text("Skipped ann — bob to throw")
    expect(ui.locator(".pcards .pcard.is-turn .pcard-name").first).to_have_text("bob")

    # A dart in the visit takes the Skip key away; the pull brings it back for the next player.
    _post(ui, "/review/add", {"contact_mm": {"x": 0.0, "y": 50.0}})
    expect(ui.locator("#skip-player")).to_be_hidden()
    _post(ui, "/visit/new")
    expect(ui.locator("#skip-player")).to_be_visible()
    expect(ui.locator(".pcards .pcard.is-turn .pcard-name").first).to_have_text("cat")
