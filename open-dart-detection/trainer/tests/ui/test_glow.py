"""LED-parity edge glow: the screen edge mirrors the LED ring's phase language
(ocd_wled/state_machine.py — green ready / yellow visit-full / red bust), driven by the
same envelope every other UI element renders from. #glow exposes its phase as
data-state, which is the DOM-visible contract these tests pin."""
import json

from urllib.parse import urlparse


def _base(page):
    u = urlparse(page.url)
    return "%s://%s" % (u.scheme, u.netloc)


def _new_game(page, mode="count_up", player="ann", rounds=1):
    r = page.request.post(_base(page) + "/game/new",
                          headers={"Content-Type": "application/json"},
                          data=json.dumps({"mode": mode, "player": player,
                                           "config": {"players": [player], "rounds": rounds}}))
    assert r.ok, "game/new failed: %s %s" % (r.status, r.text())


def test_glow_idle_on_start_screen(ui):
    glow = ui.locator("#glow")
    assert glow.count() == 1
    ui.wait_for_function(
        "() => (document.getElementById('glow').dataset.state || 'idle') === 'idle'")


def test_glow_goes_ready_when_a_game_starts(ui):
    _new_game(ui)
    ui.reload(wait_until="domcontentloaded")    # the app resumes an active game on load
    ui.wait_for_function(
        "() => document.getElementById('glow').dataset.state === 'ready'",
        timeout=10_000)


def test_glow_setting_off_kills_it(ui):
    _new_game(ui)
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_function(
        "() => document.getElementById('glow').dataset.state === 'ready'",
        timeout=10_000)
    ui.evaluate("() => localStorage.setItem('dt_glow', 'off')")
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_function(
        "() => getComputedStyle(document.getElementById('glow')).boxShadow === 'none'",
        timeout=10_000)


def test_glow_keeps_the_same_node_across_phase_changes(ui):
    """One #glow element for the page lifetime. Colour is the box-shadow, not a remount."""
    _new_game(ui, rounds=8)
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_function(
        "() => document.getElementById('glow').dataset.state === 'ready'",
        timeout=10_000)
    ui.evaluate("() => document.getElementById('glow').setAttribute('data-test-node', 'a')")
    ready_shadow = ui.evaluate(
        "() => getComputedStyle(document.getElementById('glow')).boxShadow")
    assert ready_shadow and ready_shadow != "none"
    for _ in range(3):
        r = ui.request.post(_base(ui) + "/review/add",
                            headers={"Content-Type": "application/json"},
                            data=json.dumps({"contact_mm": {"x": 0.0, "y": 50.0}}))
        assert r.ok, "review/add failed: %s %s" % (r.status, r.text())
    ui.wait_for_function(
        "() => ['visit','review'].includes(document.getElementById('glow').dataset.state)",
        timeout=10_000)
    assert ui.evaluate(
        "() => document.getElementById('glow').getAttribute('data-test-node')") == "a", \
        "phase change remounted #glow — paint the same node"
    visit_shadow = ui.evaluate(
        "() => getComputedStyle(document.getElementById('glow')).boxShadow")
    assert visit_shadow != ready_shadow, "visit must actually change the shadow colour"
    r = ui.request.post(_base(ui) + "/visit/new",
                        headers={"Content-Type": "application/json"}, data="{}")
    assert r.ok, "visit/new failed: %s %s" % (r.status, r.text())
    ui.wait_for_function(
        "() => ['ready','pulled'].includes(document.getElementById('glow').dataset.state)",
        timeout=10_000)
    assert ui.evaluate(
        "() => document.getElementById('glow').getAttribute('data-test-node')") == "a"


def test_glow_clears_when_the_start_picker_is_shown(ui):
    """Home surfaces are a view: showing #start must clear the vignette. Not
    setReady('idle') at each call site — glow.ts watches the picker itself."""
    _new_game(ui, rounds=8)
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_function(
        "() => document.getElementById('glow').dataset.state === 'ready'",
        timeout=10_000)
    ui.locator("#newgame").scroll_into_view_if_needed()
    ui.locator("#newgame").click()
    ui.locator("#abandon-yes").wait_for(state="visible", timeout=10_000)
    ui.locator("#abandon-yes").click()
    ui.wait_for_function(
        "() => getComputedStyle(document.getElementById('start')).display !== 'none'",
        timeout=10_000)
    ui.wait_for_function(
        "() => getComputedStyle(document.getElementById('glow')).boxShadow === 'none'",
        timeout=10_000)


def test_glow_is_not_the_hit_target_at_the_screen_edge(ui):
    """The vignette paints over the board edge; it must never be the element
    under the finger. A position:fixed overlay failed this on Android even
    with pointer-events:none (crosshair drag near the screen edge)."""
    _new_game(ui, rounds=8)
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_function(
        "() => document.getElementById('glow').dataset.state === 'ready'",
        timeout=10_000)
    info = ui.evaluate(
        """() => {
          const glow = document.getElementById('glow');
          const shell = document.getElementById('game-shell');
          const x = 6, y = Math.floor(window.innerHeight * 0.35);
          const hit = document.elementFromPoint(x, y);
          return {
            insideShell: !!(shell && glow && shell.contains(glow)),
            pe: getComputedStyle(glow).pointerEvents,
            hitId: hit && hit.id,
            hitTag: hit && hit.tagName,
            hitIsGlow: !!(hit && (hit.id === 'glow' || (hit.closest && hit.closest('#glow')))),
          };
        }""")
    assert info["insideShell"], "glow must be a descendant of #game-shell"
    assert info["pe"] == "none"
    assert not info["hitIsGlow"], "edge hit-test landed on #glow: %s" % info
