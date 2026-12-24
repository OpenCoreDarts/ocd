"""A finished 3-player match has a result column per player."""
from playwright.sync_api import expect

from trainer.tests.ui.test_summary import _mm, _open_recap, _post


def _visit(page, scores):
    """Type a visit in and pull it — the board's own order. ✓ Confirm without the pull leaves the
    three darts standing, and a fourth is refused like /detect refuses it (0.11.43)."""
    for s in scores:
        _post(page, "/review/add", {"contact_mm": _mm(s)})
    _post(page, "/visit/new", {})


def test_a_three_player_match_has_three_columns(ui):
    _post(ui, "/game/new", {"mode": "match501", "player": "ann", "config": {
        "players": ["ann", "bob", "cat"], "legs": 1, "ranked": False, "starter_mode": "off"}})
    miss = ["S1", "S1", "S1"]
    for _ in range(2):                                        # ann 180, bob and cat miss
        _visit(ui, ["T20", "T20", "T20"])
        _visit(ui, miss)
        _visit(ui, miss)
    _visit(ui, ["T20", "T19", "D12"])                         # 501: ann checks out
    _open_recap(ui)
    box = ui.locator("#summary-match")
    expect(box).to_be_visible()
    for n in ("ann", "bob", "cat"):                         # entered names, never auto-capitalized
        expect(box).to_contain_text(n)
    expect(box).to_contain_text("ann wins 1–0–0")
    expect(box).not_to_contain_text("Elo")
    assert box.locator("[style*='repeat(3,']").count() >= 3
