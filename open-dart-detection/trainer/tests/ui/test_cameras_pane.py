"""📷 Cameras: look at the feeds with the saved calibration on them, then decide.

Standing rule: DOM ids and user-visible text only — never app globals.

⚠ #calib lives in the IN-GAME utility row (index.html row 6). #start is a `fixed inset-0
z-10` overlay that covers it on the start screen, so every test here starts a game first —
a bare ui.click("#calib") on the start screen times out on actionability.
"""
import json

from playwright.sync_api import expect


def _in_game(page):
    """Start a solo Count-Up so the start overlay is gone and the utility row is clickable."""
    page.click("#user-chip")
    page.wait_for_selector("#user-pane", state="visible")
    page.fill("#user-add", "camtest")
    page.click("#user-add-go")
    page.click("#user-close")
    page.locator("#modes button").filter(has_text="Count-Up").first.click()
    page.wait_for_selector("#setup-pane", state="visible")
    slot0 = page.locator("#slot-0")
    if not (slot0.input_value() or "").strip():
        slot0.fill("camtest")
    page.click("#setup-start")
    page.wait_for_selector("#board-svg", state="visible", timeout=10_000)
    page.wait_for_function(
        "() => getComputedStyle(document.getElementById('start')).display === 'none'",
        timeout=10_000,
    )


def test_cameras_button_opens_the_viewer_with_three_feeds(ui):
    _in_game(ui)
    ui.click("#calib")
    expect(ui.locator("#cameras-pane")).to_be_visible()
    for cam in (0, 1, 2):
        expect(ui.locator("#cam-feed-%d" % cam)).to_be_visible()
    ui.click("#cameras-close")
    expect(ui.locator("#cameras-pane")).to_be_hidden()


def test_each_feed_requests_its_overlay(ui):
    urls = []
    ui.on("request", lambda r: urls.append(r.url))
    _in_game(ui)
    ui.click("#calib")
    ui.wait_for_timeout(1500)
    for cam in (0, 1, 2):
        assert any("/camera/%d/overlay.jpg" % cam in u for u in urls), \
            "cam%d never requested its overlay: %s" % (cam, urls[-6:])


def test_polling_stops_when_the_pane_closes(ui):
    _in_game(ui)
    ui.click("#calib")
    ui.wait_for_timeout(1200)
    ui.click("#cameras-close")
    urls = []
    ui.on("request", lambda r: urls.append(r.url))
    ui.wait_for_timeout(2500)
    assert not [u for u in urls if "/camera/" in u], "feeds kept polling after close: %s" % urls


def test_close_then_reopen_does_not_double_poll_chains(ui):
    """closeCameras used to only flip a boolean; pending setTimeouts saw the next open's
    alive=true and re-armed a second set of chains (6 on the Pi). Generation counter pins it."""
    _in_game(ui)
    ui.click("#calib")
    ui.wait_for_timeout(300)
    ui.click("#cameras-close")
    urls = []
    ui.on("request", lambda r: urls.append(r.url))
    ui.click("#calib")                         # reopen inside the 1s throttle window
    ui.wait_for_timeout(1200)
    n0 = sum(1 for u in urls if "/camera/0/overlay.jpg" in u)
    # One chain: immediate + one re-arm ≈ 1–2 in 1.2s. Two chains: ≈ 2–4.
    assert n0 <= 2, "doubled poll chains after close/reopen: %d cam0 overlay requests" % n0


def test_raw_toggle_switches_that_feed_only(ui):
    _stub_saved_overlays(ui)                   # the rings can be hidden only where a calibration draws them
    _in_game(ui)
    ui.click("#calib")
    ui.wait_for_selector("#cam-feed-1")
    ui.click("#cam-toggle-1")
    urls = []
    ui.on("request", lambda r: urls.append(r.url))
    ui.wait_for_timeout(2000)
    assert any("/camera/1.jpg" in u for u in urls), "cam1 should be raw now"
    assert any("/camera/0/overlay.jpg" in u for u in urls), "cam0 must stay on overlay"


# Minimal 1x1 JPEG so overlay stubs still give the feed an image body.
_MIN_JPEG = (
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    b"\xff\xdb\x00C\x00\x08\x06\x06\x07\x06\x05\x08\x07\x07\x07\t\t"
    b"\x08\n\x0c\x14\r\x0c\x0b\x0b\x0c\x19\x12\x13\x0f\x14\x1d\x1a"
    b"\x1f\x1e\x1d\x1a\x1c\x1c $.\' \",#\x1c\x1c(7),01444\x1f\'9=82<.342"
    b"\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x01\x01\x11\x00"
    b"\xff\xc4\x00\x1f\x00\x00\x01\x05\x01\x01\x01\x01\x01\x01\x00\x00\x00"
    b"\x00\x00\x00\x00\x00\x01\x02\x03\x04\x05\x06\x07\x08\t\n\x0b"
    b"\xff\xc4\x00\xb5\x10\x00\x02\x01\x03\x03\x02\x04\x03\x05\x05\x04\x04"
    b"\x00\x00\x01}\x01\x02\x03\x00\x04\x11\x05\x12!1A\x06\x13Qa\x07\"q"
    b"\x142\x81\x91\xa1\x08#B\xb1\xc1\x15R\xd1\xf0$3br\x82\t\n\x16\x17"
    b"\x18\x19\x1a%&\'()*456789:CDEFGHIJSTUVWXYZcdefghijstuvwxyz"
    b"\x83\x84\x85\x86\x87\x88\x89\x8a\x92\x93\x94\x95\x96\x97\x98\x99"
    b"\x9a\xa2\xa3\xa4\xa5\xa6\xa7\xa8\xa9\xaa\xb2\xb3\xb4\xb5\xb6\xb7"
    b"\xb8\xb9\xba\xc2\xc3\xc4\xc5\xc6\xc7\xc8\xc9\xca\xd2\xd3\xd4\xd5"
    b"\xd6\xd7\xd8\xd9\xda\xe1\xe2\xe3\xe4\xe5\xe6\xe7\xe8\xe9\xea\xf1"
    b"\xf2\xf3\xf4\xf5\xf6\xf7\xf8\xf9\xfa\xff\xda\x00\x08\x01\x01\x00"
    b"\x00?\x00\xfb\xd5\x1f\xff\xd9"
)


def _stub_saved_overlays(page):
    """live_server has no cal — without x-cal:saved the viewer hides Check drift (spec)."""
    page.route("**/camera/*/overlay.jpg*", lambda route: route.fulfill(
        status=200, content_type="image/jpeg",
        headers={"x-cal": "saved", "cache-control": "no-store"},
        body=_MIN_JPEG))


def _stub_drift(page, payload):
    page.route("**/calibrate/drift", lambda route: route.fulfill(
        status=200, content_type="application/json", body=json.dumps(payload)))


def test_drift_chips_report_degrees_and_never_a_bare_mm(ui):
    """reproj_mm is the throwaway solve's FIT QUALITY, not spatial drift. A bare "2.0mm"
    next to the degrees reads as "the board moved 2mm" — it does not mean that."""
    _stub_saved_overlays(ui)
    _stub_drift(ui, {"ok": True, "per_cam_deg": {"0": 0.21, "1": 1.22, "2": 0.05},
                     "reproj_mm": {"0": 2.0, "1": 2.1, "2": 1.9},
                     "max_deg": 1.22, "warn_deg": 2.5, "needs_recalibration": False})
    _in_game(ui)
    ui.click("#calib")
    expect(ui.locator("#cam-drift")).to_be_visible(timeout=5_000)
    ui.click("#cam-drift")
    out = ui.locator("#cam-drift-out")
    expect(out).to_contain_text("1.22°")
    body = out.inner_text()
    assert "mm" not in body or "fit" in body, body


def test_a_failed_drift_check_says_why(ui):
    _stub_saved_overlays(ui)
    _stub_drift(ui, {"ok": False, "reason": "cam0: fit too poor to judge — board not empty"})
    _in_game(ui)
    ui.click("#calib")
    expect(ui.locator("#cam-drift")).to_be_visible(timeout=5_000)
    ui.click("#cam-drift")
    expect(ui.locator("#cam-drift-out")).to_contain_text("board not empty")


def test_recalibrate_closes_the_viewer_before_the_wizard_opens(ui):
    """Two full-screen panes must never stack (both are z-40)."""
    _in_game(ui)
    ui.click("#calib")
    expect(ui.locator("#cameras-pane")).to_be_visible()
    ui.click("#cam-recal")
    expect(ui.locator("#calib-pane")).to_be_visible()
    expect(ui.locator("#cameras-pane")).to_be_hidden()


def _stub_verify(page, payload):
    page.route("**/calibrate/verify", lambda route: route.fulfill(
        status=200, content_type="application/json", body=json.dumps(payload)))


def test_verify_landmarks_renders_a_readable_card_above_the_actions(ui):
    """Results used to dump a dense one-liner under the button row on the tablet.
    The card must live in the scroll body, not behind #cam-actions."""
    _stub_saved_overlays(ui)
    _stub_verify(ui, {
        "ok": True, "verdict": "ok", "summary": "machine dump should not be the UI",
        "per_cam": {
            "0": {"verdict": "ok",
                  "bull": {"err_mm": 1.99},
                  "double": {"n_ok": 20, "n": 20, "median_abs_r_err_mm": 0.88}},
            "1": {"verdict": "ok",
                  "bull": {"err_mm": 1.3},
                  "double": {"n_ok": 20, "n": 20, "median_abs_r_err_mm": 0.9}},
            "2": {"verdict": "warn",
                  "bull": {"err_mm": 1.18},
                  "double": {"n_ok": 19, "n": 19, "median_abs_r_err_mm": 1.57}},
        },
        "cross_cam": {"ok": True, "n_ok": 15, "n_landmarks": 21},
    })
    _in_game(ui)
    ui.click("#calib")
    expect(ui.locator("#cam-verify")).to_be_visible(timeout=5_000)
    ui.click("#cam-verify")
    out = ui.locator("#cam-verify-out")
    expect(out).to_be_visible()
    expect(out).to_contain_text("Landmarks")
    expect(out).to_contain_text("Camera 1")                 # named by where it sits, never cam0
    expect(out).to_contain_text("1.99")
    expect(out).to_contain_text("Cross-cam")
    expect(out).to_contain_text("15 / 21")
    # Machine summary string is for logs — not the human card.
    body = out.inner_text()
    assert "machine dump" not in body, body
    # Card is a sibling of the feeds in #cam-scroll, not stacked under the sticky bar.
    assert ui.locator("#cam-scroll #cam-verify-out").count() == 1
    assert ui.locator("#cam-actions #cam-verify-out").count() == 0


def test_each_feed_is_labelled_and_feedback_is_in_the_head(ui):
    """Field: easy to confuse which feed is which when the overlay is off on one of them. Each feed
    is named by where it sits, counted from one (no USB name); 💬 is a head icon, as on the
    calibration screens."""
    _in_game(ui)
    ui.click("#calib")
    expect(ui.locator("#cameras-pane")).to_be_visible()
    body = ui.locator("#cam-feeds").inner_text()
    for label in ("Camera 1", "Camera 2", "Camera 3"):
        assert label in body, body
    expect(ui.locator("#cameras-pane .su-head #cam-fb")).to_be_visible()
    expect(ui.locator("#cam-fb")).to_have_attribute("aria-label", "Feedback")


def test_a_board_without_cameras_says_so_once(ui_manual):
    """No empty pictures, no error text, and no key that cannot work."""
    urls = []
    ui_manual.on("request", lambda r: urls.append(r.url))
    _in_game(ui_manual)
    ui_manual.click("#calib")
    expect(ui_manual.locator("#cam-status-line")).to_have_text("This board runs without cameras")
    expect(ui_manual.locator("#cam-feeds")).to_be_hidden()
    expect(ui_manual.locator("#cam-actions")).to_be_hidden()
    ui_manual.wait_for_timeout(1000)
    assert not [u for u in urls if "/overlay.jpg" in u]
    assert "error" not in ui_manual.locator("#cameras-pane").inner_text().lower()
    ui_manual.click("#cameras-close")
    expect(ui_manual.locator("#cameras-pane")).to_be_hidden()
