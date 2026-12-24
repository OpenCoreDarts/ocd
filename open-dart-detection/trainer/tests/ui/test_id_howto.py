"""The Player ID how-to, in place: a quiet "How does this
work?" on the Player ID screen and in Players opens one small card over the screen — its title and
five steps — never a page. ✕ top right is its only way out; Escape and the back key close the card
and nothing else; the screen underneath is as it was. Every control a step names is the board's own
label.

With OCD_SHOTS_DIR set, the card is written there at 800x1280 and 412x915. Without it, nothing
is written.

Standing rule: HTTP, DOM ids, user-visible text only.
"""
import os

import pytest
from playwright.sync_api import expect

from trainer import identity
from trainer.tests.ui.test_player_id_screen import _open_player_id

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

TITLE = "Your Player ID — how it works"
HEADS = [
    "Make one here.", "Play on another board.", "A second board?", "What stays where.",
    "Moving to another board?",
]


def _shot_howto(ui):
    shots = os.environ.get("OCD_SHOTS_DIR")
    if not shots:
        return
    os.makedirs(shots, exist_ok=True)
    loc = ui.locator("#howto-card")
    for w, h in ((800, 1280), (412, 915)):
        ui.set_viewport_size({"width": w, "height": h})
        loc.scroll_into_view_if_needed()
        loc.screenshot(path=os.path.join(shots, "howto-card-%dx%d.png" % (w, h)))
    ui.set_viewport_size({"width": 1280, "height": 800})


def _card_is_open(ui, fit=None):
    card = ui.locator("#howto-pane")
    expect(card).to_be_visible()
    expect(ui.locator("#howto-title")).to_have_text(TITLE)
    steps = ui.locator("#howto-steps > li")
    expect(steps).to_have_count(5)
    for i, head in enumerate(HEADS):
        expect(steps.nth(i).locator("b")).to_have_text(head)
    x = ui.locator("#howto-close")
    expect(x).to_be_visible()
    assert x.inner_text().strip() == "✕" and x.get_attribute("aria-label") == "Close"
    # the card's ✕ is top right of the card and outside its scroller
    cb, xb = ui.locator("#howto-card").bounding_box(), x.bounding_box()
    assert cb and xb
    assert xb["width"] >= 46 and xb["height"] >= 46
    assert xb["x"] + xb["width"] > cb["x"] + cb["width"] - 30 and xb["y"] < cb["y"] + 30, (cb, xb)
    marked = ui.evaluate("() => [...document.querySelectorAll('#howto-steps > li')].map(l => !!l.dataset.fit)")
    assert marked == [i + 1 == fit for i in range(5)], marked
    # the only buttons on the card: its ✕ (no Done, no Got it)
    assert ui.locator("#howto-pane button").count() == 1


def _players(ui):
    """The Players list, loaded (the first visit opens it by itself)."""
    if not ui.locator("#user-pane").is_visible():
        ui.click("#user-chip")
    expect(ui.locator("#user-pane")).to_be_visible()
    ui.wait_for_function("() => !document.getElementById('user-list').innerText.includes('loading')")


def _under(ui, pane):
    return ui.evaluate("p => document.getElementById(p).innerText", pane)


def test_the_player_id_screen_has_the_link_and_the_card_closes_three_ways(ui, live_server):
    _open_player_id(ui, "howmade")
    ui.wait_for_function("() => !document.getElementById('claim-pane').dataset.loading")
    link = ui.locator("#claim-howto")
    expect(link).to_have_text("How does this work?")
    before = _under(ui, "claim-pane")
    link.click()
    _card_is_open(ui, fit=1)                     # a board-made ID not backed up: step 1 fits
    _shot_howto(ui)
    ui.click("#howto-close")
    expect(ui.locator("#howto-pane")).to_be_hidden()
    expect(ui.locator("#claim-pane")).to_be_visible()
    assert _under(ui, "claim-pane") == before
    link.click()
    _card_is_open(ui, fit=1)
    ui.keyboard.press("Escape")
    expect(ui.locator("#howto-pane")).to_be_hidden()
    expect(ui.locator("#claim-pane")).to_be_visible()
    link.click()
    _card_is_open(ui, fit=1)
    ui.go_back()
    expect(ui.locator("#howto-pane")).to_be_hidden()
    expect(ui.locator("#claim-pane")).to_be_visible()
    assert _under(ui, "claim-pane") == before


def test_the_players_list_has_the_link_too(ui, live_server):
    _players(ui)
    link = ui.locator("#user-howto")
    expect(link).to_have_text("How does this work?")
    before = _under(ui, "user-pane")
    link.click()
    _card_is_open(ui, fit=None)                  # the list is no one player's state: no step marked
    ui.keyboard.press("Escape")
    expect(ui.locator("#howto-pane")).to_be_hidden()
    expect(ui.locator("#user-pane")).to_be_visible()
    link.click()
    ui.click("#howto-close")
    expect(ui.locator("#howto-pane")).to_be_hidden()
    expect(ui.locator("#user-pane")).to_be_visible()
    assert _under(ui, "user-pane") == before


def test_every_control_the_steps_name_is_the_boards_own_label(ui, live_server):
    """Never point at a control that does not exist. Each label the card names is read off the
    board's own control, and the card says it exactly."""
    from trainer.tests.ui.test_setup_roster import _ensure_plain_players
    ui.on("dialog", lambda d: d.accept())
    _ensure_plain_players(ui, ["howplain"])
    _open_player_id(ui, "howmade2")
    ui.wait_for_function("() => !document.getElementById('claim-pane').dataset.loading")
    ui.click("#claim-close")                     # closes back to Players
    _players(ui)
    labels = {
        "Players": ui.locator("#user-pane .su-title").inner_text().strip(),
        "Add": ui.locator("#user-add-go").inner_text().strip(),
        "Guest pass (QR)": ui.locator("#user-guest-go").inner_text().strip(),
        "Type my 12 words": ui.locator("#user-add-have").inner_text().strip(),
        "Back up ID": ui.locator("#user-list .roster-row[data-name='howmade2'] .roster-id").inner_text().strip(),
        "Save ID": ui.locator("#user-list .roster-row[data-name='howplain'] .roster-id").inner_text().strip(),
    }
    for el, label in (("#claim-backup-show", "Show my 12 words"), ("#claim-done", "I wrote them down"),
                      ("#claim-new", "Create my player ID")):
        labels[label] = ui.evaluate("s => document.querySelector(s).textContent.trim()", el)
    ui.locator("#user-list .roster-row[data-name='howmade2'] .roster-id").click()
    expect(ui.locator("#claim-pane")).to_be_visible()
    ui.wait_for_function("() => !document.getElementById('claim-pane').dataset.loading")
    ui.locator("#claim-more > summary").click()
    labels["More"] = ui.locator("#claim-more > summary").inner_text().strip()
    labels["Personal archive"] = ui.locator("#claim-archive").inner_text().strip()
    ui.locator("#claim-archive").click()
    expect(ui.locator("#arc-pick")).to_be_visible()
    labels["Choose the file"] = ui.locator("#arc-pick").inner_text().strip()
    labels["Restore this file"] = ui.locator("#arc-import-go").inner_text().strip()
    ui.locator("#arc-back").click()
    ui.locator("#claim-close").click()
    _players(ui)
    assert {k: v for k, v in labels.items() if k != v} == {}, labels
    ui.click("#user-howto")
    text = ui.locator("#howto-steps").inner_text()
    for label in labels:
        assert label in text, label
    # the board names no app
    assert "Player ID app" in text and "Amber" not in text and "dart-room" not in text.lower()


@pytest.mark.parametrize("size", [{"width": 800, "height": 1280}, {"width": 1280, "height": 800},
                                  {"width": 412, "height": 880}])
def test_the_card_fits_the_tablet_and_a_phone(ui, live_server, size):
    """SM-T510 portrait and landscape, and a phone: the card stays on screen and its ✕ reachable."""
    ui.set_viewport_size(size)
    _players(ui)
    ui.click("#user-howto")
    _card_is_open(ui)
    b = ui.locator("#howto-card").bounding_box()
    assert b
    assert b["x"] >= 0 and b["y"] >= 0 and b["x"] + b["width"] <= size["width"] + 1 \
        and b["y"] + b["height"] <= size["height"] + 1, (size, b)
