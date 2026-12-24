"""Holding a control shows its quick info and does NOT press it; a tap still
presses, and a tile's `?` still opens the full rules (a phone)."""
from playwright.sync_api import expect

from trainer.tests.ui.test_modes import start_mode
from trainer.tests.ui.test_setup_roster import _ensure_players


def _hold(page, locator, ms=700):
    locator.scroll_into_view_if_needed()
    page.wait_for_timeout(100)               # a scroll closes a tip; let it settle first
    box = locator.bounding_box()
    assert box, "nothing to hold"
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.wait_for_timeout(ms)
    page.mouse.up()


def _game_news(page):
    hits = []
    page.on("request", lambda r: hits.append(r.url) if r.url.endswith("/game/new") and r.method == "POST" else None)
    return hits


def test_holding_repeat_shows_its_quick_info_and_does_not_repeat(ui):
    start_mode(ui, "count_up")
    key = ui.locator("#repeatgame")
    expect(key).to_be_visible()
    news = _game_news(ui)
    _hold(ui, key)
    tip = ui.locator("#tip-popover")
    expect(tip).to_be_visible()
    expect(tip).to_have_attribute("role", "tooltip")
    expect(tip).to_contain_text("Repeat")
    expect(tip).to_contain_text("same setup")
    ui.wait_for_timeout(400)
    expect(ui.locator("#abandon-yes")).to_be_hidden()      # Repeat on a running game asks first
    assert news == []
    # the popover sits inside the viewport
    box = tip.bounding_box()
    assert box and box["x"] >= 0 and box["x"] + box["width"] <= 1280
    # the next touch anywhere closes it; then a plain tap presses Repeat as before
    ui.mouse.click(5, 400)
    expect(tip).to_be_hidden()
    key.click()
    expect(ui.locator("#abandon-yes")).to_be_visible()


def test_holding_a_home_tile_shows_its_quick_info_and_the_rules_key_still_opens_the_rules(ui):
    _ensure_players(ui, ["tipper"])
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_selector("#start", state="visible", timeout=10_000)
    tile = ui.locator("#modes button.home-play").filter(has_text="Shanghai").first
    expect(tile).to_be_visible()
    _hold(ui, tile)
    tip = ui.locator("#tip-popover")
    expect(tip).to_be_visible()
    expect(tip.locator(".tip-title")).to_have_text("Shanghai")
    expect(tip.locator(".tip-body")).to_contain_text("single, double and treble")
    expect(tip.locator(".tip-foot")).to_have_text("Tap ? for full rules")
    ui.wait_for_timeout(400)
    expect(ui.locator("#setup-pane")).to_be_hidden()
    ui.keyboard.press("Escape")
    expect(tip).to_be_hidden()
    ui.locator(".home-tile").filter(has=ui.locator("button.home-play", has_text="Shanghai")) \
        .first.locator("button.home-help").click()
    expect(ui.locator("#help-pane")).to_be_visible()
    expect(ui.locator("#help-title")).to_have_text("Shanghai")


def test_holding_an_instant_play_tile_starts_nothing(ui):
    _ensure_players(ui, ["tipper"])
    ui.evaluate("""() => {
        localStorage.setItem('dt_play_lineup', JSON.stringify(['tipper']));
        localStorage.setItem('ocd-view', 'play');
    }""")
    ui.reload(wait_until="domcontentloaded")
    tile = ui.locator("button.play-shelf-tile[data-mode='finishing50']")
    ui.click("#play-more-toggle")             # Finishing 50 lives under "More games…"
    expect(tile).to_be_visible(timeout=10_000)
    news = _game_news(ui)
    _hold(ui, tile)
    tip = ui.locator("#tip-popover")
    expect(tip).to_be_visible()
    expect(tip.locator(".tip-title")).to_have_text("Finishing 50")
    expect(tip.locator(".tip-foot")).to_have_text("Tap ? for full rules")
    ui.wait_for_timeout(500)
    assert news == []


def _touch(page, cdp, locator, ms):
    """A real touch through Chrome's input pipeline (CDP), so its long-press gesture and
    context menu happen exactly as on a phone, not a mouse button held down."""
    locator.scroll_into_view_if_needed()
    page.wait_for_timeout(100)
    box = locator.bounding_box()
    assert box, "nothing to touch"
    pt = {"x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2}
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [pt]})
    page.wait_for_timeout(ms)
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})


def test_a_finger_held_on_repeat_at_phone_width_shows_the_tip_and_a_tap_still_presses(ui):
    """The phone case: a finger on an icon-only menu row."""
    start_mode(ui, "count_up")
    ui.set_viewport_size({"width": 390, "height": 844})
    cdp = ui.context.new_cdp_session(ui)
    cdp.send("Emulation.setTouchEmulationEnabled", {"enabled": True, "maxTouchPoints": 5})
    key = ui.locator("#repeatgame")
    expect(key).to_be_visible()
    news = _game_news(ui)
    _touch(ui, cdp, key, 900)          # past Chrome's own long-press (~500 ms) too
    tip = ui.locator("#tip-popover")
    expect(tip).to_be_visible()
    expect(tip).to_contain_text("Repeat")
    ui.wait_for_timeout(500)
    expect(ui.locator("#abandon-yes")).to_be_hidden()
    assert news == []
    box = tip.bounding_box()
    assert box and box["x"] >= 8 - 0.5 and box["x"] + box["width"] <= 390 - 8 + 0.5
    # a short finger tap closes the tip and presses Repeat, as before
    _touch(ui, cdp, key, 60)
    expect(tip).to_be_hidden()
    expect(ui.locator("#abandon-yes")).to_be_visible()
