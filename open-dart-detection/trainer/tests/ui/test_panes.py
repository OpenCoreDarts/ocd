"""Every pane opens from the start screen and closes again. Cheap tests, but they
are what catches a pane that silently stopped being wired up.

Standing rule: DOM ids and user-visible text only — never app globals.
"""
from playwright.sync_api import expect

from trainer.tests.ui.test_invariants import _base_url


def test_guide_opens_and_closes(ui):
    """One way out, the ✕ in the head row; the second button at the end of the
    page is gone."""
    ui.click("#show-guide")
    expect(ui.locator("#guide")).to_be_visible()
    ui.click("#guide-x")
    expect(ui.locator("#guide")).to_be_hidden()
    assert ui.locator("#guide-close").count() == 0


def test_leaderboard_opens_and_closes(ui):
    ui.click("#show-lb")
    expect(ui.locator("#lb-pane")).to_be_visible()
    # Close must stay clickable — purged-sheet trap (six releases) put ✕ under fullscreen.
    ui.click("#lb-close")
    expect(ui.locator("#lb-pane")).to_be_hidden()


def test_stats_pane_opens(ui):
    ui.click("#show-stats")
    expect(ui.locator("#stats-pane")).to_be_visible()


def test_settings_persist_across_reload(ui):
    """The tablet's correction style is client-only localStorage (dt_correction_style)."""
    # Settings open from the start screen's Settings button (the Group ⚙ opens a player's Player ID
    # screen).
    if ui.locator("#user-pane").is_visible():
        ui.click("#user-close")
    ui.click("#start-settings")
    expect(ui.locator("#settings-pane")).to_be_visible()
    ui.select_option("#set-style", "crosshair")
    # Change fires onchange → saveCorrectionPrefs
    ui.click("#settings-close")
    expect(ui.locator("#settings-pane")).to_be_hidden()

    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="visible", timeout=10_000)

    if ui.locator("#user-pane").is_visible():
        ui.click("#user-close")
    ui.click("#start-settings")
    expect(ui.locator("#settings-pane")).to_be_visible()
    expect(ui.locator("#set-style")).to_have_value("crosshair")


def test_view_selector_never_in_game_ui(ui):
    """The OCD Trainer|Tournaments selector belongs to the HOME surfaces only: visible on the start screen and in the Tournaments view, never during play."""
    import json as _json
    expect(ui.locator("#ocd-view-bar")).to_be_visible()            # start screen = home
    resp = ui.request.post(
        _base_url(ui) + "/game/new",
        headers={"Content-Type": "application/json"},
        data=_json.dumps({"mode": "count_up", "player": "bartest",
                          "config": {"players": ["bartest"], "rounds": 3}}),
    )
    assert resp.ok, "POST /game/new failed: %s %s" % (resp.status, resp.text())
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="hidden", timeout=10_000)  # boot resumes the live game
    expect(ui.locator("#ocd-view-bar")).to_be_hidden()              # in-game: never shown
    ui.locator("#newgame").evaluate("el => el.click()")             # back to the start screen
    # 0.9.25+: mid-game New game opens abandon confirm first
    ui.locator("#abandon-yes").click()
    expect(ui.locator("#start")).to_be_visible()
    expect(ui.locator("#ocd-view-bar")).to_be_visible()


def test_tournaments_view_does_not_raise_offline_banner(ui):
    """Switching to Tournaments must keep the contact heartbeat alive: the game poll loop does
    not run without a live game, and the start screen's 3s /status beat stops when #start hides —
    so without the pane's own beat, the offline watchdog fired 3s after the switch and the red
    "not talking to the board" banner covered the tournaments home."""
    ui.click("#view-tournaments")
    expect(ui.locator("#tournaments-root")).to_be_visible()
    ui.wait_for_timeout(4500)          # > watchdog threshold (3s) + one heartbeat interval
    expect(ui.locator("#offline-banner")).to_be_hidden()
    ui.click("#view-trainer")
    expect(ui.locator("#start")).to_be_visible()
