"""The start screen's three views on the shell's edge.

- Trainer, Play and Tournaments put "OCD …" at the same place, and that place is every screen's
  edge: switching views moves nothing.
- The view switch is the app's main navigation: its keys are a thumb high (44 px) and it ends on
  the shell's right edge, where every screen's ✕ ends.
- On a landscape tablet the Trainer home is two columns: the quick cards on the left, the game groups
  on the right, so the right third of the screen is no longer empty. (The keys moved into the
  floating bottom bar: test_home_bar.py.)
- Play says "check a player" once, at the top of the games, and a game you cannot start yet still
  reads: its name is not faded below body contrast.

Standing rule: HTTP, DOM ids, user-visible text only.
"""
import pytest
from playwright.sync_api import expect

from trainer.tests.ui.test_setup_roster import _ensure_players

PORTRAIT = {"width": 800, "height": 1280}
LANDSCAPE = {"width": 1280, "height": 800}
SIZES = [pytest.param(PORTRAIT, id="portrait"), pytest.param(LANDSCAPE, id="landscape")]

_BOX = "(sel) => { const e = document.querySelector(sel); if (!e) return null; const r = e.getBoundingClientRect(); return {l: Math.round(r.left), r: Math.round(r.right), t: Math.round(r.top), b: Math.round(r.bottom), h: Math.round(r.height)} }"


def _start(ui, size):
    ui.set_viewport_size(size)
    if ui.locator("#user-pane").is_visible():
        ui.click("#user-close")


def _shell(ui):
    """Every screen's edge and right end, read from Leaderboards."""
    ui.click("#show-lb")
    t = ui.evaluate(_BOX, "#lb-pane .su-title")
    x = ui.evaluate(_BOX, "#lb-close")
    ui.click("#lb-close")
    return t["l"], x["r"]


@pytest.mark.parametrize("size", SIZES)
def test_the_three_views_put_ocd_on_the_shells_edge_and_the_switch_on_its_right_end(ui, size):
    _start(ui, size)
    edge, right = _shell(ui)
    heads = {}
    for view, root in (("#view-trainer", "#start"), ("#view-play", "#play-root"),
                       ("#view-tournaments", "#tournaments-root")):
        ui.click(view)
        expect(ui.locator(root)).to_be_visible()
        h1 = ui.evaluate(_BOX, root + " h1")
        heads[view] = (h1["l"], h1["t"], h1["h"])
        bar = ui.evaluate(_BOX, "#ocd-view-bar")
        assert abs(bar["r"] - right) <= 1, ("the view switch does not end on the shell's right edge", view, bar, right)
        for b in ("#view-trainer", "#view-play", "#view-tournaments"):
            assert ui.evaluate(_BOX, b)["h"] >= 44, ("a view key is not a thumb high", b)
    assert {h[0] for h in heads.values()} == {edge}, ("OCD … is not on the shell's edge", edge, heads)
    assert len({h[1] for h in heads.values()}) == 1, ("OCD … moves up or down between views", heads)
    assert len({h[2] for h in heads.values()}) == 1, ("OCD … changes size between views", heads)
    ui.click("#view-trainer")


def test_the_trainer_home_is_two_columns_on_a_landscape_tablet(ui):
    _start(ui, LANDSCAPE)
    edge, right = _shell(ui)
    quick = ui.evaluate(_BOX, "#home-quick")
    modes = ui.evaluate(_BOX, "#modes")
    assert quick["l"] == edge, (edge, quick)
    assert modes["l"] > quick["r"] and modes["t"] < quick["b"], ("the games are not beside the quick cards", quick, modes)
    assert abs(modes["r"] - right) <= 1, ("the games do not end on the shell's right edge", modes, right)


def test_the_trainer_home_is_one_column_on_a_portrait_tablet(ui):
    _start(ui, PORTRAIT)
    edge, right = _shell(ui)
    quick = ui.evaluate(_BOX, "#home-quick")
    modes = ui.evaluate(_BOX, "#modes")
    assert quick["l"] == modes["l"] == edge, (edge, quick, modes)
    assert modes["t"] >= quick["b"], ("the portrait order changed", quick, modes)
    assert abs(modes["r"] - right) <= 1, (modes, right)


def test_play_says_check_a_player_once_and_a_locked_game_still_reads(ui):
    _ensure_players(ui, ["hsann"])
    ui.evaluate("() => { localStorage.setItem('dt_play_lineup', '[]'); localStorage.setItem('ocd-view', 'play') }")
    ui.reload(wait_until="domcontentloaded")
    expect(ui.locator("#play-root")).to_be_visible(timeout=10_000)
    shown = ui.evaluate("""() => [...document.querySelectorAll('#play-root .play-shelf-why')]
        .filter(e => e.checkVisibility()).map(e => e.textContent.trim())""")
    assert len([t for t in shown if "Check at least" in t]) == 1, shown
    # the hint is at the top of the games: above the first tile
    hint = ui.locator("#play-root .play-shelf-why", has_text="Check at least").first.bounding_box()
    tile = ui.locator("#play-shelf-primary .play-tile").first.bounding_box()
    assert hint and tile and hint["y"] < tile["y"], (hint, tile)
    # a locked game's name keeps body contrast: no fade on the tile, the name in the muted ink
    look = ui.evaluate("""() => { const t = document.querySelector('#play-shelf-primary .play-tile.is-disabled .play-shelf-tile')
        return t ? getComputedStyle(t).opacity : null }""")
    assert look is not None and float(look) >= 0.99, look
    ratio = ui.evaluate("""() => {
        const tile = document.querySelector('#play-shelf-primary .play-tile.is-disabled')
        const rgb = (c) => c.match(/[\\d.]+/g).slice(0, 3).map(Number)
        const lum = ([r, g, b]) => { const f = (v) => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4 }
            return .2126 * f(r) + .7152 * f(g) + .0722 * f(b) }
        const bg = lum(rgb(getComputedStyle(tile).backgroundColor))
        return Math.min(...['.play-tn', '.play-td'].map(s => tile.querySelector(s)).filter(Boolean).map(e => {
            const L = lum(rgb(getComputedStyle(e).color)); return (Math.max(L, bg) + .05) / (Math.min(L, bg) + .05) })) }""")
    assert ratio >= 4.5, ("a locked game's words fall under body contrast", ratio)
