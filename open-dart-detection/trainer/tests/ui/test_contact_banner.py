"""A client that has stopped talking to the board must SAY SO.

the tablet went silent at the moment of POST /game/new and
never asked again. The rig detected all three darts and had nobody to hand them to.
The screen kept showing a normal-looking game, so the player threw into a void and
it took a journal to find out why.

Standing rule: DOM ids and user-visible text only — never app globals.
"""
from playwright.sync_api import expect


def _in_game(page):
    page.click("#user-chip")
    page.wait_for_selector("#user-pane", state="visible")
    page.fill("#user-add", "banntest")
    page.click("#user-add-go")
    page.click("#user-close")
    page.locator("#modes button").filter(has_text="Count-Up").first.click()
    page.wait_for_selector("#setup-pane", state="visible")
    slot0 = page.locator("#slot-0")
    if not (slot0.input_value() or "").strip():
        slot0.fill("banntest")
    page.click("#setup-start")
    page.wait_for_function(
        "() => getComputedStyle(document.getElementById('start')).display === 'none'",
        timeout=10_000)


def test_banner_appears_when_the_board_stops_answering(ui):
    _in_game(ui)
    expect(ui.locator("#offline-banner")).to_be_hidden()
    # Every request to the rig fails from here on — the tablet-went-quiet case.
    ui.route("**/poll*", lambda route: route.abort())
    ui.route("**/status*", lambda route: route.abort())
    expect(ui.locator("#offline-banner")).to_be_visible(timeout=8_000)
    expect(ui.locator("#offline-banner")).to_contain_text("board")


def test_banner_clears_when_the_board_answers_again(ui):
    _in_game(ui)
    ui.route("**/poll*", lambda route: route.abort())
    expect(ui.locator("#offline-banner")).to_be_visible(timeout=8_000)
    ui.unroute("**/poll*")
    expect(ui.locator("#offline-banner")).to_be_hidden(timeout=8_000)


def test_one_slow_response_does_not_flash_the_banner(ui):
    """Hysteresis: WiFi power-save RTT spikes are normal on the tablet (79-160ms
    LAN pings were measured on the SM-T510 while dozing). A single late response
    must not strobe a red banner over the board."""
    _in_game(ui)
    flashes = []
    ui.expose_function("noteFlash", lambda: flashes.append(1))
    ui.evaluate("""() => {
      const el = document.getElementById('offline-banner');
      new MutationObserver(() => { if (!el.classList.contains('hidden')) window.noteFlash(); })
        .observe(el, {attributes: true, attributeFilter: ['class']});
    }""")
    ui.wait_for_timeout(2500)
    assert not flashes, "banner appeared during a healthy session"


def test_low_global_banner_follows_poll_cameras(ui):
    """Observe-only: show when poll says low_global, hide when it clears. Not a restart."""
    _in_game(ui)
    expect(ui.locator("#low-global-banner")).to_be_hidden()

    # One handler for the whole test, switched by a variable: an unroute/route swap while a poll is
    # inside route.fetch() fails that poll with "Route is already handled" (flaked CI 2 runs in 3).
    status = {"value": "low_global"}

    def inject(route):
        resp = route.fetch()
        try:
            body = resp.json()
        except Exception:
            route.fulfill(response=resp)
            return
        body["cameras"] = {
            "0": {"status": "ok", "fps": 14},
            "1": {"status": "ok", "fps": 14},
            "2": {"status": "ok", "fps": 14},
            "_global": {"status": status["value"]},
        }
        route.fulfill(response=resp, json=body)

    ui.route("**/poll*", inject)
    expect(ui.locator("#low-global-banner")).to_be_visible(timeout=8_000)
    expect(ui.locator("#low-global-banner")).to_contain_text("slow")
    expect(ui.locator("#low-global-banner")).not_to_contain_text("restart")
    status["value"] = "ok"
    expect(ui.locator("#low-global-banner")).to_be_hidden(timeout=8_000)
    ui.unroute_all(behavior="wait")     # no poll may outlive the page mid-fetch


def test_returning_to_the_tab_resyncs_before_rendering(ui):
    """A tab that was frozen holds a stale view. It must fetch full state on wake —
    not wait for the next poll tick to maybe tell it something changed."""
    _in_game(ui)
    urls = []
    ui.on("request", lambda r: urls.append(r.url))
    ui.evaluate("""() => {
      Object.defineProperty(document, 'visibilityState', {value: 'visible', configurable: true});
      document.dispatchEvent(new Event('visibilitychange'));
    }""")
    ui.wait_for_timeout(1000)
    assert any("/status" in u for u in urls), "no full-state fetch on resume: %s" % urls[-8:]
