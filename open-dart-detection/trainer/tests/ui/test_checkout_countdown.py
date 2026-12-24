"""Checkout 121 / Finishing 50: the big number counts down like 501, the game's score is the line
under it.

"a big number like normal 501: it starts at the attempt's target (43) and
counts down with every dart (43 → 32 after S11 → 0 on D16) … the game score moves to the
secondary line."

Standing rule: DOM ids, HTTP endpoints and user-visible text only — never app globals.
"""
from playwright.sync_api import expect

from trainer.tests.ui.test_visit_flow import _post_json, _mm


def _start(page, mode, config, players=("cdtest",)):
    _post_json(page, "/game/new", {"mode": mode, "player": players[0],
                                   "config": {"players": list(players), **config}})
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="hidden", timeout=10_000)


def _line_fits(page, sel):
    return page.locator(sel).evaluate("e => e.scrollWidth <= e.clientWidth + 0.5")


def test_checkout121_counts_down_like_501_with_the_score_underneath(ui):
    ui.set_viewport_size({"width": 800, "height": 1280})       # the narrow portrait tablet
    _start(ui, "checkout", {"start": 43})
    expect(ui.locator("#gscore")).to_have_text("43")
    expect(ui.locator("#ginfo")).to_have_text("0 made")
    _post_json(ui, "/review/add", {"contact_mm": _mm("S11")})
    expect(ui.locator("#gscore")).to_have_text("32")
    expect(ui.locator("#ginfo")).to_have_text("out 43 · 0 made")
    assert _line_fits(ui, "#ginfo")
    _post_json(ui, "/review/add", {"contact_mm": _mm("D16")})
    expect(ui.locator("#gscore")).to_have_text("0")
    expect(ui.locator("#ginfo")).to_have_text("next 44 · 1 made")
    assert _line_fits(ui, "#ginfo")
    expect(ui.locator("#dart-score")).to_have_text("43")      # the visit, as 501 shows it


def test_finishing50_counts_down_with_the_ladder_number_underneath(ui):
    ui.set_viewport_size({"width": 800, "height": 1280})
    _start(ui, "finishing50", {})
    expect(ui.locator("#gscore")).to_have_text("50")
    expect(ui.locator("#ginfo")).to_have_text("out 50")
    _post_json(ui, "/review/add", {"contact_mm": _mm("S18")})
    expect(ui.locator("#gscore")).to_have_text("32")
    expect(ui.locator("#ginfo")).to_have_text("out 50")
    _post_json(ui, "/review/add", {"contact_mm": _mm("D16")})
    expect(ui.locator("#gscore")).to_have_text("0")
    expect(ui.locator("#ginfo")).to_have_text("next 60")


def test_pass_the_board_cards_carry_the_score_line_too(ui):
    _start(ui, "checkout", {"start": 43}, players=("cdann", "cdbob"))
    card = ui.locator("#match-board .pcard").first
    expect(card.locator(".sc-score")).to_have_text("43")
    expect(card).to_contain_text("0 made")
    _post_json(ui, "/review/add", {"contact_mm": _mm("S11")})
    expect(card.locator(".sc-score")).to_have_text("32")
    expect(card).to_contain_text("out 43 · 0 made")
