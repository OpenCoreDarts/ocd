"""Handicap: the result has one key that lets the winner start one step higher in the next game."""
import json

import pytest
from playwright.sync_api import expect

from trainer.tests.ui.test_party501 import (
    LYING, NARROW, T20, _block, _hold, _launch, _open_party, _post, _start_button,
)

BULL = (0.0, 0.0)


def _result(ui):
    _post(ui, "/visit/commit")
    ui.click("#results")
    expect(ui.locator("#summary-title")).to_have_text("🏆 ann wins!")
    return ui.locator("#summary-step-key")


def _ann_wins_from_170(ui, size=NARROW):
    _open_party(ui, ["ann", "bob", "cat"], size)
    _start_button(ui, "ann", 170).click()
    _block(ui, "Catch-up round").get_by_role("button").click()
    _launch(ui)
    _hold(ui, T20, T20, BULL)
    return _result(ui)


def _next_start(ui):
    """Play again, and on which score everybody starts then."""
    with ui.expect_response(lambda r: r.url.endswith("/game/new") and r.request.method == "POST") as new:
        ui.click("#summary-play-again")
    assert new.value.ok, new.value.text()
    cfg = json.loads(new.value.request.post_data)["config"]
    starts = cfg["start"] if isinstance(cfg["start"], list) else [cfg["start"]] * len(cfg["players"])
    return dict(zip(cfg["players"], starts))


@pytest.mark.parametrize("size", [(360, 740), NARROW, LYING], ids=lambda s: "%dx%d" % s)
def test_the_winner_starts_higher_in_the_next_game_and_from_its_options(ui, size):
    key = _ann_wins_from_170(ui, size)
    expect(key).to_have_text("ann starts on 301 next time · no")
    box = key.bounding_box()
    assert box["height"] >= 44 and box["x"] >= 0 and box["x"] + box["width"] <= size[0], box
    assert box["y"] + box["height"] <= ui.locator(".sum-bar").bounding_box()["y"], box
    key.click()
    expect(key).to_have_text("ann starts on 301 next time · yes")
    expect(key).to_have_attribute("aria-pressed", "true")
    assert key.bounding_box()["y"] == box["y"]
    assert _next_start(ui) == {"bob": 501, "cat": 501, "ann": 301}
    _post(ui, "/game/abandon", {"reason": "new_game"})
    _open_party(ui, ["ann", "bob", "cat"], size)
    expect(_start_button(ui, "ann", 301)).to_have_attribute("aria-pressed", "true")
    expect(_start_button(ui, "bob", 501)).to_have_attribute("aria-pressed", "true")


def test_the_same_tap_takes_it_back(ui):
    key = _ann_wins_from_170(ui)
    key.click()
    expect(key).to_have_text("ann starts on 301 next time · yes")
    key.click()
    expect(key).to_have_text("ann starts on 301 next time · no")
    assert _next_start(ui) == {"bob": 501, "cat": 501, "ann": 170}


def test_no_key_without_handicap(ui):
    _open_party(ui, ["ann", "bob", "cat"], NARROW)
    for label in ("Catch-up round", "Handicap"):
        _block(ui, label).get_by_role("button").click()
    ui.wait_for_timeout(450)                    # 170 lies there now: sooner is a double tap
    ui.locator("#play-opts-body button", has_text="170").click()
    _launch(ui)
    _hold(ui, T20, T20, BULL)
    expect(_result(ui)).to_be_hidden()
    expect(ui.locator("#summary-play-again")).to_be_visible()


def test_a_301_with_handicap_has_the_key_too(ui):
    for name in ("ann", "bob"):
        _post(ui, "/roster", {"player": name})
    ui.evaluate("""() => { localStorage.setItem('dt_play_lineup', '["ann","bob"]')
        localStorage.setItem('ocd-view', 'play') }""")
    ui.set_viewport_size({"width": NARROW[0], "height": NARROW[1]})
    ui.reload(wait_until="domcontentloaded")
    ui.click("button.play-shelf-tile[data-mode='x01']")
    if _block(ui, "Ranked").get_by_role("button").first.get_attribute("aria-pressed") == "true":
        _block(ui, "Ranked").get_by_role("button").first.click()
    _block(ui, "Handicap").get_by_role("button").click()
    _start_button(ui, "ann", 170).click()
    if _block(ui, "Catch-up round").get_by_role("button").inner_text() == "On":
        _block(ui, "Catch-up round").get_by_role("button").click()
    _launch(ui)
    _hold(ui, T20, T20, BULL)
    key = _result(ui)
    expect(key).to_have_text("ann starts on 301 next time · no")
    key.click()
    assert _next_start(ui) == {"bob": 501, "ann": 301}
