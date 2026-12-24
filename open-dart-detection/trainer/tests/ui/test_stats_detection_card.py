"""Rule: Stats → the board view shows the board's own detection, counted on the board.

Standing rule for this suite: HTTP, DOM ids and user-visible text only."""
import json
from urllib.parse import urlparse

from playwright.sync_api import expect


def _post(page, path, body=None):
    u = urlparse(page.url)
    r = page.request.post("%s://%s%s" % (u.scheme, u.netloc, path),
                          headers={"Content-Type": "application/json"}, data=json.dumps(body or {}))
    assert r.ok, "%s failed: %s %s" % (path, r.status, r.text())
    return r


def _an_evening(page):
    """Two darts the player had to add, committed and pulled. This board runs with no central."""
    _post(page, "/game/new", {"mode": "count_up", "player": "ann", "config": {"players": ["ann"], "rounds": 3}})
    for y in (103.0, 60.0):
        _post(page, "/review/add", {"contact_mm": {"x": 0.0, "y": y}})
    _post(page, "/visit/commit")
    _post(page, "/visit/new")


def test_the_board_view_has_a_detection_card_with_its_counts(ui):
    _an_evening(ui)
    ui.click("#show-stats")
    card = ui.locator("#stats-detection")
    expect(card).to_be_visible()
    expect(card).to_contain_text("Detection")
    # two darts the board did not see: 0 of 2 right by itself, and the count says what they were
    expect(ui.locator("#stats-detection-n")).to_have_text("2")
    expect(ui.locator("#stats-detection-share")).to_have_text("0.00%")
    expect(card).to_contain_text("Darts you had to add")
    expect(card).to_contain_text("Counted on this board itself, no internet needed.")


def test_a_board_with_nothing_counted_shows_a_dash_not_a_zero(ui):
    """A game exists, but no dart of it is one the meter can judge yet."""
    _post(ui, "/game/new", {"mode": "count_up", "player": "ann", "config": {"players": ["ann"], "rounds": 3}})
    ui.click("#show-stats")
    expect(ui.locator("#stats-pane")).to_be_visible()
    expect(ui.locator("#stats-detection")).to_have_count(0)      # nothing at all yet: no card
    ui.click("#stats-close")
    _post(ui, "/review/missed")                                  # a dart that never touched the board
    _post(ui, "/visit/commit")
    _post(ui, "/visit/new")
    ui.click("#show-stats")
    expect(ui.locator("#stats-detection-share")).to_have_text("—")
    expect(ui.locator("#stats-detection-n")).to_have_text("—")
    expect(ui.locator("#stats-detection")).to_contain_text("No darts counted yet.")
    expect(ui.locator("#stats-detection")).to_contain_text("1 dart that missed the board is not counted.")


def test_the_two_shares_on_the_page_have_two_different_names(ui):
    """The old board line said "acceptance" for the model darts' share; beside the Detection card
    that word would read as the same number."""
    _an_evening(ui)
    ui.click("#show-stats")
    expect(ui.locator("#stats-detection")).to_be_visible()
    text = ui.locator("#stats-body").inner_text().lower()
    assert "acceptance" not in text
    assert "right by itself" in text


def test_the_player_view_has_no_detection_card(ui):
    """Per board only."""
    _an_evening(ui)
    ui.click("#show-stats")
    expect(ui.locator("#stats-detection")).to_be_visible()
    ui.select_option("#stats-player-sel", "ann")
    expect(ui.locator("#stats-title")).to_have_text("ann")
    expect(ui.locator("#stats-detection")).to_have_count(0)
