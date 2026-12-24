"""The result's leg list: a won leg says the darts its finish took, a lost leg
says lost and what was left — never the darts thrown in the finish's place.

on the hosted result of an online match: "Leg 5 · 24
darts" under the player who LOST leg 5 read as a better leg than the winner's 27. Here on the
built page with a real match played on the board: bob loses both legs, the second with as many
darts thrown (9) as ann's perfect finish.
"""
import os

import pytest
from playwright.sync_api import expect

from trainer.tests.ui.test_match_report_three import _visit
from trainer.tests.ui.test_summary import _open_recap, _post


@pytest.mark.parametrize("size", [{"width": 800, "height": 1280}, {"width": 412, "height": 880}],
                         ids=["tablet", "phone"])
def test_a_lost_leg_says_lost_and_what_was_left_never_a_dart_count(ui, size):
    ui.set_viewport_size(size)
    _post(ui, "/game/new", {"mode": "match501", "player": "ann", "config": {
        "players": ["ann", "bob"], "legs": 2, "ranked": False, "starter_mode": "off"}})
    miss = ["S1", "S1", "S1"]
    # leg 1, ann first: ann 180 · bob 3 · ann 180 · bob 3 · ann checks out (9 darts); bob threw 6
    for _ in range(2):
        _visit(ui, ["T20", "T20", "T20"])
        _visit(ui, miss)
    _visit(ui, ["T20", "T19", "D12"])
    # leg 2, bob first: bob throws 9 darts, ann finishes in 9 again
    for _ in range(2):
        _visit(ui, miss)
        _visit(ui, ["T20", "T20", "T20"])
    _visit(ui, miss)
    _visit(ui, ["T20", "T19", "D12"])
    _open_recap(ui)
    box = ui.locator("#summary-match")
    expect(box).to_contain_text("ann wins 2–0")
    shot = os.environ.get("SHOT_DIR")
    if shot:
        box.screenshot(path=os.path.join(shot, "legs-%s-%s.png" % (os.environ.get("SHOT_TAG", "after"), size["width"])))
    won = box.locator("[data-leg-result='won']")
    lost = box.locator("[data-leg-result='lost']")
    expect(won).to_have_count(2)
    expect(lost).to_have_count(2)
    expect(won.nth(0)).to_contain_text("Leg 1 · won in 9 darts · perfect")
    expect(lost.nth(0)).to_contain_text("Leg 1 · lost · 495 left")
    expect(lost.nth(1)).to_contain_text("Leg 2 · lost · 492 left")
    # bob's 6 and 9 thrown darts are nowhere as a finish
    for i in range(2):
        assert "darts" not in lost.nth(i).inner_text()
    # set apart beyond the words: the lost line is plain and quieter than the won one
    w = won.nth(0).evaluate("e => [getComputedStyle(e).fontWeight, getComputedStyle(e).color]")
    lo = lost.nth(0).evaluate("e => [getComputedStyle(e).fontWeight, getComputedStyle(e).color]")
    assert int(w[0]) >= 700 and int(lo[0]) < 700 and w[1] != lo[1], (w, lo)
