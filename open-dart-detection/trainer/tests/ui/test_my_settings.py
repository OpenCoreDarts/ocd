"""My settings on the Player ID screen: a player's own checkout,
correction style, colour, Stats and Global sit on their Player ID screen, and the correction style is
the thrower's — the tablet's own style is the fallback, set in Settings → Correction."""
from playwright.sync_api import expect

from trainer.tests.ui.test_drag import land_dart, pick_slot, wait_for_camera
from trainer.tests.ui.test_player_id_screen import _open_player_id
from trainer.tests.ui.test_visit_flow import start_x01


def _row(ui, live_server, name):
    return next(p for p in ui.request.get(live_server + "/roster").json()["players"] if p["name"] == name)


def test_my_settings_sit_on_the_player_id_screen_and_are_stored_for_the_player(ui, live_server):
    _open_player_id(ui, "msann")
    card = ui.locator("#claim-mine")
    expect(card).to_be_visible()
    expect(card.locator(".cl-h")).to_have_text("My settings")
    expect(ui.locator("#ms-note")).to_contain_text("These follow you")
    # nothing set yet: the tablet's style, said so
    expect(ui.locator("#ms-style")).to_have_value("")
    expect(ui.locator("#ms-style option").first).to_have_text("As this tablet (Tap)")
    ui.select_option("#ms-checkout", "d16")
    expect(ui.locator("#ms-msg")).to_have_text("Checkout saved.")
    ui.select_option("#ms-style", "crosshair")
    expect(ui.locator("#ms-msg")).to_have_text("Correction saved.")
    ui.select_option("#ms-confirm", "button")
    expect(ui.locator("#ms-msg")).to_have_text("Correction saved.")
    row = _row(ui, live_server, "msann")
    assert row["checkout"] == "d16"
    assert row["correction"] == {"style": "crosshair", "confirm": "button"}
    expect(ui.locator("#ms-stats")).to_have_text("Stats ON")
    ui.click("#ms-stats")
    expect(ui.locator("#ms-stats")).to_have_text("Stats OFF")
    assert _row(ui, live_server, "msann")["no_stats"] is True
    # the tablet's own style did not move
    assert ui.evaluate("() => localStorage.getItem('dt_correction_style')") in (None, "tap")


def test_the_correction_style_is_the_throwers_not_the_tablets(ui, live_server):
    """The tablet stays on tap; the thrower set crosshair on their Player ID screen: picking their dart
    opens the crosshair."""
    _open_player_id(ui, "chartest")
    ui.select_option("#ms-style", "crosshair")
    expect(ui.locator("#ms-msg")).to_have_text("Correction saved.")
    ui.click("#claim-close")
    expect(ui.locator("#claim-pane")).to_be_hidden()
    ui.click("#user-close")
    start_x01(ui)
    land_dart(ui, "T20")
    pick_slot(ui, "T20")
    expect(ui.locator("#xh-bed")).to_be_visible(timeout=5_000)
    wait_for_camera(ui)


def test_settings_correction_says_where_the_style_lives(ui):
    if ui.locator("#user-pane").is_visible():
        ui.click("#user-close")
    ui.click("#start-settings")
    expect(ui.locator("#settings-pane")).to_be_visible()
    expect(ui.locator("#set-corr-note")).to_have_text("Correction style is set per player on Player ID.")
    expect(ui.locator("#set-style")).to_be_visible()        # the tablet's own, for players who set none


def test_in_a_two_player_game_each_visit_takes_its_throwers_style(ui, live_server):
    """A set crosshair, B set none (the tablet stays on tap): A's held darts open the crosshair, B's do
    not — including after A's third dart, while A's darts still stand (the display thrower)."""
    import json as _json
    from trainer.tests.ui.test_visit_flow import _post_json
    for n in ("cs_ann", "cs_bob"):
        _post_json(ui, "/roster", {"player": n})
    _post_json(ui, "/roster/correction", {"player": "cs_ann", "style": "crosshair", "confirm": "button"})
    r = ui.request.post(live_server + "/game/new", headers={"Content-Type": "application/json"},
                        data=_json.dumps({"mode": "x01", "player": "cs_ann",
                                          "config": {"players": ["cs_ann", "cs_bob"], "start": 501}}))
    assert r.ok, r.text()
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="hidden", timeout=10_000)
    for s in ("T20", "T19", "T18"):
        land_dart(ui, s)
    pick_slot(ui, "T19")
    expect(ui.locator("#xh-bed")).to_be_visible(timeout=5_000)
    # A's visit is confirmed and the darts pulled (the board's own routes): B's turn
    _post_json(ui, "/visit/commit", {})
    _post_json(ui, "/visit/new", {})
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="hidden", timeout=10_000)
    expect(ui.locator("#obj-name")).to_have_text("cs_bob", timeout=5_000)
    land_dart(ui, "T17")
    pick_slot(ui, "T17")
    ui.wait_for_timeout(600)
    expect(ui.locator("#xh-bed")).to_be_hidden()
    # the control: with B on crosshair too, B's dart opens it — the check above is not a blind spot
    _post_json(ui, "/roster/correction", {"player": "cs_bob", "style": "crosshair", "confirm": "button"})
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="hidden", timeout=10_000)
    pick_slot(ui, "T17")
    expect(ui.locator("#xh-bed")).to_be_visible(timeout=5_000)
