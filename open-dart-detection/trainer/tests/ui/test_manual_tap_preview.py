"""Manual mode (no model, no batch review): a board tap previews its score.

placeMarker() writes '🎯 <score>' into the visit total (#dart-score) through a draw
hook that main must wire. When the board draw code left main (57804376) that hook
was never wired, so the preview silently disappeared on every manual tap until
8bfd20b3 — nothing caught it because every other UI test runs AUTO=true.

Standing rule: HTTP endpoints, DOM ids, and user-visible text only.
"""
from playwright.sync_api import expect

from .test_visit_flow import start_x01


def _client_at_board_mm(page, x, y):
    """Client px of board-mm (x, y): the board svg draws mm with y flipped (up = -y)."""
    return page.evaluate(
        """([x, y]) => {
            const svg = document.getElementById('board-svg');
            const pt = svg.createSVGPoint(); pt.x = x; pt.y = -y;
            const p = pt.matrixTransform(svg.getScreenCTM());
            return [p.x, p.y];
        }""",
        [x, y],
    )


def test_manual_tap_previews_the_score(ui_manual):
    start_x01(ui_manual)
    score = ui_manual.locator("#dart-score")
    expect(score).to_be_hidden()

    cx, cy = _client_at_board_mm(ui_manual, 0, 103)     # middle of the T20 bed
    ui_manual.mouse.click(cx, cy)

    expect(score).to_be_visible(timeout=5_000)
    expect(score).to_have_text("🎯 T20")
