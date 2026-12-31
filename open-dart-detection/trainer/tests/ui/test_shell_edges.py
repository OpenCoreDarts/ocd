"""One shell, one edge ("alignment! it's always about alignment,
we have a nice grid system"). Every screen in the page shell puts its title, its content and its
action bar on ONE left edge, and that edge is the same on every screen, so going from Stats to
Settings, from Players to a player's ID, or from Leaderboards to 💬 moves nothing. ✕ and the head's
icons end on the shell's right edge, and nothing of the content runs past it. Where a screen has an
action bar, the bar sits right under the work, never stranded at the foot of a tall screen.

Measured, not described: each screen is opened the way a player opens it and the boxes are read
from the built page, on the board's tablet in portrait (800 × 1280) and landscape (1280 × 800), and
once more inside the tablet app, whose ☰ takes the top-left corner: there the whole shell
moves off the corner, not the title alone.

Standing rule: HTTP, DOM ids, user-visible text only.
"""
import pytest
from playwright.sync_api import expect

from trainer import identity
from trainer.tests.ui.setup_helpers import fill_name
from trainer.tests.ui.test_calibration import _labelled_status, _start_calibration, _stub_calibration
from trainer.tests.ui.test_cameras_pane import _in_game
from trainer.tests.ui.test_player_id_screen import _open_player_id
from trainer.tests.ui.test_setup_roster import _ensure_players

PORTRAIT = {"width": 800, "height": 1280}
LANDSCAPE = {"width": 1280, "height": 800}
SIZES = [pytest.param(PORTRAIT, id="portrait"), pytest.param(LANDSCAPE, id="landscape")]

# The boxes of one screen: the head's title and its rightmost icon, every visible thing in the
# scroller (its left and right extremes), the action bar, and the bottom of the work above the bar.
_MEASURE = """(pane) => {
  const root = document.querySelector(pane)
  const seen = (e) => { const r = e.getBoundingClientRect()
    return r.width >= 2 && r.height >= 2 && e.checkVisibility({visibilityProperty: true, opacityProperty: true}) }
  const title = [...root.querySelectorAll('.su-head .su-title')].find(seen)
  const head = title.closest('.su-head')
  const icons = [...head.querySelectorAll('button')].filter(seen)
  const scroller = [...root.querySelectorAll('.pg-body, .su-body, #lb-app')].find(seen)
  const parts = [...scroller.querySelectorAll('*')].filter(seen)
    .filter(e => !e.closest('.su-bar'))
  const R = (e) => e.getBoundingClientRect()
  const bar = [...root.querySelectorAll('.su-bar')].find(seen)
  const scrolls = scroller.scrollHeight > scroller.clientHeight + 1
  // the blocks of the column: a card, a player row, the rules' text, the guide, the options sheet.
  // Each starts on the title's edge, unless another block stands to its left (a second column).
  const edge = R(title).left
  const blocks = [...scroller.querySelectorAll(
      '.su-card, #help-body, .g-wrap, #user-list .roster-row, .players-add-seg, .cal-col, .cam-col, #play-opts-body > *, .summary-recap-main > *, #summary-tabs, .sum-mode')]
    .filter(seen).filter(b => !b.parentElement.closest('.su-card'))
  const astray = blocks.filter(b => Math.abs(R(b).left - edge) > 1
      && !blocks.some(o => o !== b && R(o).right <= R(b).left + 1))
    .map(b => (b.id || b.className.toString().slice(0, 30)) + '@' + Math.round(R(b).left))
  return {
    astray,
    title: Math.round(R(title).left),
    right: icons.length ? Math.round(Math.max(...icons.map(i => R(i).right))) : null,
    left: Math.round(Math.min(...parts.map(e => R(e).left))),
    lefts: [...new Set(parts.filter(e => R(e).left < R(title).left - 1).map(e => e.id || e.className.toString().slice(0, 30)))].slice(0, 6),
    far: Math.round(Math.max(...parts.map(e => R(e).right))),
    bar: bar ? {left: Math.round(R(bar).left), right: Math.round(R(bar).right), top: Math.round(R(bar).top), bottom: Math.round(R(bar).bottom)} : null,
    blocksRight: blocks.length ? Math.round(Math.max(...blocks.map(b => R(b).right))) : null,
    workBottom: Math.round(Math.max(...parts.map(e => R(e).bottom))),
    scrolls,
    vw: innerWidth, vh: innerHeight,
  }
}"""


def _start(ui, size, app=False):
    ui.set_viewport_size(size)
    if app:   # what the page does first thing inside the OCD Board app (its ☰ is in the corner)
        ui.evaluate("() => document.documentElement.classList.add('in-app')")
    if ui.locator("#user-pane").is_visible():
        ui.click("#user-close")


def _open_settings(ui):
    ui.click("#start-settings")
    return "#settings-pane"


def _open_stats(ui):
    ui.click("#show-stats")
    return "#stats-pane"


def _open_leaderboards(ui):
    ui.click("#show-lb")
    return "#lb-pane"


def _open_guide(ui):
    ui.click("#show-guide")
    return "#guide"


def _open_rules(ui):
    ui.locator("#home .home-help").first.click()
    expect(ui.locator("#help-body")).not_to_be_empty()
    return "#help-pane"


def _open_players(ui):
    _ensure_players(ui, ["edgeann", "edgebob"])
    ui.click("#user-chip")
    return "#user-pane"


def _open_player_id_screen(ui):
    _open_player_id(ui, "edgeann")
    return "#claim-pane"


def _open_feedback(ui):
    ui.route("**/feedback/connected", lambda r: r.fulfill(json={"connected": True}))
    ui.click("#show-lb")
    ui.click("#lb-fb")
    expect(ui.locator("#fb-text")).to_be_visible()
    return "#fb-pane"


def _open_feedback_offline(ui):
    """The same screen on a board that cannot send: a card in place of the form, Cancel alone."""
    ui.click("#show-lb")
    ui.click("#lb-fb")
    expect(ui.locator("#fb-offline")).to_be_visible()
    return "#fb-pane"


def _open_setup_501(ui):
    _ensure_players(ui, ["edgeann", "edgebob"])
    ui.locator("#modes button").filter(has_text="501").first.click()
    ui.wait_for_selector("#setup-pane", state="visible")
    fill_name(ui, "edgeann")
    return "#setup-pane"


def _open_setup_one_card(ui):
    """JDC Challenge: a mode whose setup is the players card alone."""
    ui.locator("#modes button").filter(has_text="JDC").first.click()
    ui.wait_for_selector("#setup-pane", state="visible")
    return "#setup-pane"


def _open_play_options(ui):
    names = ["edgeann", "edgebob"]
    _ensure_players(ui, names)
    ui.evaluate("""(names) => { localStorage.setItem('dt_play_lineup', JSON.stringify(names))
                                localStorage.setItem('ocd-view', 'play') }""", names)
    ui.reload(wait_until="domcontentloaded")
    tile = ui.locator("button.play-shelf-tile[data-mode='cricket']")
    expect(tile).to_be_visible(timeout=10_000)
    tile.click()
    ui.wait_for_selector("#play-opts-pane", state="visible")
    return "#play-opts-pane"


def _open_callouts(ui):
    from trainer.tests.conftest import LIVE_APPS
    LIVE_APPS[ui.evaluate("location.origin")].state.ctx.recorder.port = 0      # no door for a picture
    _ensure_players(ui, ["edgeann", "edgebob"])
    ui.evaluate("() => localStorage.setItem('ocd-view', 'play')")
    ui.reload(wait_until="domcontentloaded")
    ui.click("#play-callouts")
    expect(ui.locator("#callouts-list li")).to_have_count(2)
    return "#callouts-pane"


def _open_abandon(ui):
    """Its words do not depend on the game, so it is shown the way lib/screen shows it."""
    ui.evaluate("() => { const r = document.getElementById('abandon-pane'); r.classList.remove('hidden'); r.classList.add('flex') }")
    return "#abandon-pane"


def _open_calibration(ui):
    ui.unroute("**/calibrate")
    ui.route("**/status", _labelled_status(_stub_calibration(ui, fit_clean=False)))
    _start_calibration(ui)
    expect(ui.locator("#calib-orient")).to_be_visible(timeout=10_000)
    return "#calib-pane"


def _open_orientation(ui):
    ui.unroute("**/calibrate")
    ui.route("**/status", _labelled_status(_stub_calibration(ui, fit_clean=True)))
    _start_calibration(ui)
    expect(ui.locator("#orient-confirm")).to_be_visible(timeout=10_000)
    return "#orient-pane"


def _open_result(ui):
    """The results screen: Game over is on the shell too."""
    from trainer.tests.ui.pane_tour import open_result
    open_result(ui)
    return "#summary-pane"


def _open_cameras(ui):
    """Cameras uses the calibration layout."""
    _in_game(ui)
    ui.click("#calib")
    expect(ui.locator("#cameras-pane")).to_be_visible()
    return "#cameras-pane"


def _open_join(ui):
    """Add a player, from the question New game asks about a running Party 501."""
    from trainer.tests.ui.test_party501 import _post
    _post(ui, "/roster", {"player": "cat"})
    _post(ui, "/game/new", {"mode": "party501", "config": {"players": ["ann", "bob"]}})
    ui.reload(wait_until="domcontentloaded")
    ui.click("#newgame")
    ui.click("#abandon-join-go")
    expect(ui.locator("#join-names button").first).to_be_visible()
    return "#join-pane"


def _open_game_players(ui):
    """Everybody in a running Party 501."""
    from trainer.tests.ui.test_party501 import _post
    _post(ui, "/game/new", {"mode": "party501", "config": {"players": ["ann", "bob", "cat"]}})
    ui.reload(wait_until="domcontentloaded")
    ui.click("#game-players")
    expect(ui.locator("#game-players-list li").first).to_be_visible()
    return "#game-players-pane"


SCREENS = {
    "settings": _open_settings, "stats": _open_stats, "leaderboards": _open_leaderboards,
    "how-to-train": _open_guide, "rules": _open_rules, "players": _open_players,
    "feedback": _open_feedback, "feedback-offline": _open_feedback_offline, "setup-501": _open_setup_501, "setup-one-card": _open_setup_one_card,
    "play-options": _open_play_options, "abandon": _open_abandon, "add-player": _open_join, "game-players": _open_game_players, "calibration": _open_calibration,
    "orientation": _open_orientation, "cameras": _open_cameras, "result": _open_result, "callouts": _open_callouts,
}
if identity.AVAILABLE:
    SCREENS["player-id"] = _open_player_id_screen


def _shell_edge(ui):
    """The reference: Leaderboards, whose title and cards stood on one edge before this rule."""
    pane = _open_leaderboards(ui)
    m = ui.evaluate(_MEASURE, pane)
    ui.click("#lb-close")
    return m["title"], m["right"]


def _check(ui, pane, edge, right):
    m = ui.evaluate(_MEASURE, pane)
    where = (pane, m)
    assert m["title"] == edge, ("the title is not on the shell's edge", edge, where)
    assert m["left"] >= edge - 1, ("content starts left of the title", where)
    assert m["left"] <= edge + 1, ("the content's column does not start under the title", where)
    assert not m["astray"], ("a block of the column is off the title's edge", m["astray"], where)
    if m["right"] is not None:
        assert m["right"] == right, ("the head's icon is not on the shell's right edge", right, where)
    assert m["far"] <= right + 1, ("content runs past the shell's right edge", right, where)
    if m["bar"]:
        assert abs(m["bar"]["left"] - edge) <= 1, ("the action bar is not on the edge", where)
        assert m["bar"]["bottom"] <= m["vh"] + 1, ("the action bar is off the screen", where)
        if m["blocksRight"] is not None:
            assert m["bar"]["right"] <= m["blocksRight"] + 1, ("the action bar is wider than the work", where)
        if not m["scrolls"]:
            gap = m["bar"]["top"] - m["workBottom"]
            assert gap < 48, ("the action bar is stranded under an empty page", gap, where)
    return m


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("screen", list(SCREENS))
def test_every_screen_puts_its_head_column_and_bar_on_one_edge(ui, size, screen):
    _start(ui, size)
    edge, right = _shell_edge(ui)
    pane = SCREENS[screen](ui)
    _check(ui, pane, edge, right)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("screen", ["settings", "players", "setup-501", "feedback", "calibration", "orientation",
                                    "cameras"])
def test_inside_the_tablet_app_the_whole_shell_steps_off_the_menu_corner(ui, size, screen):
    """The shell keeps the corner free and the one edge: the shell moves, not the title alone."""
    _start(ui, size, app=True)
    edge, right = _shell_edge(ui)
    assert edge >= 48, ("the shell's edge sits in the app's menu corner", edge)
    pane = SCREENS[screen](ui)
    _check(ui, pane, edge, right)


@pytest.mark.parametrize("size", SIZES)
def test_setup_rows_share_one_label_column_and_one_control_column(ui, size):
    """Inside the setup cards every row's control starts at the same x — the players' sub-card
    too — and every row label is one size."""
    _start(ui, size)
    _open_setup_501(ui)
    got = ui.evaluate("""() => {
      const seen = (e) => e.checkVisibility() && e.getBoundingClientRect().width > 2
      const rows = [...document.querySelectorAll('#setup-pane .su-row')].filter(seen)
        .filter(r => r.querySelector(':scope > .su-lbl'))
      const out = {}
      for (const r of rows) {
        const col = r.closest('.su-col') || r.closest('.su-body')
        const k = col.id || col.className
        const ctl = r.querySelector(':scope > .su-lbl + *')
        if (!ctl || !seen(ctl)) continue
        ;(out[k] = out[k] || []).push([r.querySelector('.su-lbl').textContent.trim(),
                                       Math.round(ctl.getBoundingClientRect().left)])
      }
      const sizes = [...new Set(rows.map(r => getComputedStyle(r.querySelector('.su-lbl')).fontSize))]
      return {cols: out, sizes}
    }""")
    assert got["sizes"] and len(got["sizes"]) == 1, ("row labels in more than one size", got["sizes"])
    for col, rows in got["cols"].items():
        xs = {x for _, x in rows}
        assert len(xs) == 1, ("controls start at different x", col, rows)
