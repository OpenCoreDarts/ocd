"""Beat the Score and Scram panels in a real browser: Beat the Score paints one lives card per player and the
bar line; Scram paints two side cards with their role and one row with every target (7 or 20)."""
import json
from urllib.parse import urlparse


def _start(page, mode, config):
    u = urlparse(page.url)
    r = page.request.post("%s://%s/game/new" % (u.scheme, u.netloc),
                          headers={"Content-Type": "application/json"},
                          data=json.dumps({"mode": mode, "config": config}))
    assert r.ok, "game/new failed: %s %s" % (r.status, r.text())
    page.reload(wait_until="domcontentloaded")          # the app resumes the active game on load
    page.wait_for_function("() => document.querySelector('#match-board .pcards') !== null", timeout=10_000)


def test_beat_score_shows_lives_cards_and_the_bar(ui):
    _start(ui, "beat_score", {"players": ["ann", "bob", "cy"], "lives": 5})
    board = ui.locator("#match-board")
    assert board.locator(".pcards[data-n='3'] > .pcard").count() == 3
    assert [t.strip() for t in board.locator(".pcard-score").all_inner_texts()] == ["5", "5", "5"]
    assert "Set the bar" in board.inner_text()
    assert ui.evaluate("() => document.getElementById('game-shell').dataset.board") == "cards"


def test_scram_shows_side_roles_and_one_row_of_targets(ui):
    _start(ui, "scram", {"players": ["ann", "bob"], "targets": "all20"})
    board = ui.locator("#match-board")
    assert board.locator(".pcards[data-n='2'] > .pcard").count() == 2
    text = board.inner_text()
    assert "BLOCKER" in text and "SCORER" in text
    strip = board.locator(".scram-strip[data-n='20'] > .scram-t")
    assert strip.count() == 20
    # one row: every target sits on the same line
    tops = ui.evaluate("() => [...document.querySelectorAll('.scram-t')].map(e => e.getBoundingClientRect().top)")
    assert len(set(round(t) for t in tops)) == 1


def test_scram_2v2_names_both_teams(ui):
    _start(ui, "scram", {"players": ["ann", "cy", "bob", "di"], "teams": [["ann", "cy"], ["bob", "di"]]})
    names = ui.locator("#match-board .pcard-name").all_inner_texts()
    assert [n.strip() for n in names] == ["ann + cy", "bob + di"]
    assert ui.locator("#match-board .scram-strip[data-n='7'] > .scram-t").count() == 7
