"""Calibration is the flow with the worst failure mode in the product: skip the
orientation confirm and every score is a whole sector out.

Blank frames cannot produce a good fit — we characterize what the UI does in
that harness state (error messaging vs silent success), not a full geometric
solve.
"""
from playwright.sync_api import expect


def test_calibrate_button_is_reachable_from_start(ui):
    expect(ui.locator("#calib-start")).to_be_visible()


def test_calib_start_opens_cameras_when_already_calibrated(ui):
    """with a live calibration, the start-screen button must
    look first (cameras pane) — not POST /calibrate. Recalibrate lives inside the viewer.
    """
    # live_server starts empty; inject a calibration id only for /status (the look-first probe).
    def _status(route):
        route.fulfill(
            status=200,
            content_type="application/json",
            body='{"state":{},"calibration":{"id":"test-cal-id","drift":null,'
                 '"orientation_confirmed":true,"orientation_unconfirmed_cams":[]}}',
        )

    ui.route("**/status", _status)
    cal_posts = []

    def _track(req):
        # bare POST /calibrate only — not /calibrate/drift, overlays, live, etc.
        u = req.url.split("?")[0].rstrip("/")
        if req.method == "POST" and u.endswith("/calibrate"):
            cal_posts.append(u)

    ui.on("request", _track)
    ui.click("#calib-start")
    expect(ui.locator("#cameras-pane")).to_be_visible(timeout=5_000)
    expect(ui.locator("#calib-pane")).to_be_hidden()
    assert not cal_posts, "already-calibrated start button must not POST /calibrate: %s" % cal_posts


def test_calibration_with_blank_frames_does_not_silently_succeed(ui):
    """Black capture frames must not leave the player believing calibration worked.

    Recorded behaviour on the StubMonitor harness (blank 720p frames): the calib
    pane opens and ends with a failure/close path rather than an unattended
    success that skips orientation.
    """
    # Empty rig (no calibration.id) → wizard, not cameras.
    ui.click("#calib-start")
    expect(ui.locator("#calib-pane")).to_be_visible(timeout=10_000)
    # Wait for the async calibrate call to finish (success → orient, or error → close btn).
    ui.wait_for_function(
        """() => {
          const close = document.getElementById('calib-close');
          const orient = document.getElementById('orient-pane');
          const body = document.getElementById('calib-body');
          const closeShown = close && !close.classList.contains('hidden');
          const orientShown = orient && !orient.classList.contains('hidden');
          const bodyText = (body && body.textContent) || '';
          return closeShown || orientShown || /fail|error|could not|need/i.test(bodyText);
        }""",
        timeout=60_000,
    )
    orient_visible = ui.locator("#orient-pane").is_visible()
    close_visible = ui.locator("#calib-close").is_visible()
    body = ui.locator("#calib-body").inner_text()
    # Either the UI offers orientation confirm (unlikely on black frames) or it
    # surfaces a failure the player can close — never a silent no-op.
    assert orient_visible or close_visible or body.strip(), (
        "calibration finished with no orient pane, no close button, and empty body"
    )
    if orient_visible:
        expect(ui.locator("#orient-confirm")).to_be_visible()
    else:
        # Failure path: message must admit something went wrong (not a fake success).
        assert not re_success(body), "blank frames must not report calibration success: %r" % body


def test_rejected_calib_shows_why_reproj_fine_but_wires_short(ui):
    """a when reproj is fine and wires are short, the pane must
    print the shipped reason — not only 'need all 20 wires'."""
    import json
    import trainer.routes.calibrate as calmod

    cam = {
        "cam": 1, "ok": True, "reproj_mm": 1.6, "wires": 14, "interp": 0,
        "rings_gate": {
            "triple_outer": {"flips": 20, "colored_same": 0, "mean_score": 0.5},
            "double_outer": {"flips": 20, "colored_same": 0, "mean_score": 0.5},
        },
    }
    why = calmod.camera_reject_reason(cam)
    assert why is not None and why["code"] == "wires"

    def _cal(route):
        u = route.request.url.split("?")[0].rstrip("/")
        if route.request.method == "POST" and u.endswith("/calibrate"):
            route.fulfill(
                status=422,
                content_type="application/json",
                body=json.dumps({
                    "detail": {
                        "error": "calibration rejected — " + why["text"],
                        "limits": {"max_reproj_mm": 12.0},
                        "cams": [
                            {"cam": 0, "ok": True, "reproj_mm": 1.6, "wires": 20, "interp": 0, "overlays": []},
                            {**cam, "why": why, "overlays": []},
                            {"cam": 2, "ok": True, "reproj_mm": 1.6, "wires": 20, "interp": 0, "overlays": []},
                        ],
                    }
                }),
            )
        else:
            route.fallback()

    ui.route("**/calibrate*", _cal)
    ui.click("#calib-start")
    expect(ui.locator("#calib-pane")).to_be_visible(timeout=10_000)
    expect(ui.locator("#calib-body")).to_contain_text(why["text"], timeout=10_000)
    body = ui.locator("#calib-body").inner_text()
    assert "cannot fill" in body.lower()
    assert "14" in body


def re_success(text: str) -> bool:
    t = (text or "").lower()
    return ("success" in t or "calibrated" in t or "done" in t) and not any(
        w in t for w in ("fail", "error", "could not", "need", "retry")
    )


# --- the result page after the orientation is confirmed --------
# After the orientation was confirmed, the result page still said
# "every score is a whole sector off" with the big orange Confirm orientation button,
# which invited confirming the calibration again and starting over.

def _cam(c):
    return {"cam": c, "ok": True, "reproj_mm": 2.1, "wires": 20, "interp": 0,
            "orientation_resolved": False, "ring_fit": 0.97, "overlays": []}


def _stub_calibration(ui, *, fit_clean, confirmed_after_post=True, status_confirmed=None):
    """POST /calibrate succeeds with an unconfirmed orientation; the orientation routes answer for
    one camera. /status reports the live calibration's orientation: unconfirmed until the
    orientation POST went through (or `status_confirmed` when given)."""
    import json as _json
    state = {"confirmed": False}

    def _cal(route):
        if route.request.method != "POST":
            return route.fallback()
        route.fulfill(status=200, content_type="application/json", body=_json.dumps({
            "ok": True, "reloaded": True, "cams": [_cam(0), _cam(1), _cam(2)],
            "calibration_id": "cal-new", "orientation_confirmed": False, "fit_clean": fit_clean,
            "next": "confirm the board orientation now"}))

    def _orient(route):
        state["confirmed"] = confirmed_after_post
        route.fulfill(status=200, content_type="application/json", body=_json.dumps({
            "ok": True, "applied": {"0": 3}, "calibration_id": "cal-new-o",
            "orientation_confirmed": confirmed_after_post}))

    def _status(route):
        conf = state["confirmed"] if status_confirmed is None else status_confirmed
        route.fulfill(status=200, content_type="application/json", body=_json.dumps({
            "state": {}, "calibration": {
                "id": "cal-new" if not state["confirmed"] else "cal-new-o", "drift": None,
                "orientation_confirmed": conf,
                "orientation_unconfirmed_cams": [] if conf else [0, 1, 2]}}))

    one = {"cams": {"0": {"k": 3, "jpeg_b64": ""}}}
    ui.route("**/calibrate", _cal)
    ui.route("**/calibrate/orientation", _orient)
    ui.route("**/calibrate/orientation/autodetect", lambda r: r.fulfill(
        status=200, content_type="application/json", body=_json.dumps({"proposed": {}})))
    ui.route("**/calibrate/orientation/preview*", lambda r: r.fulfill(
        status=200, content_type="application/json", body=_json.dumps(one)))
    return _status


def _start_calibration(ui):
    """Never-calibrated /status for the start button's look-first probe → the wizard runs."""
    ui.evaluate("window.calibrate()")


def _assert_done_state(ui):
    body = ui.locator("#calib-body")
    expect(body).to_contain_text("Calibrated and orientation confirmed", timeout=10_000)
    text = body.inner_text()
    assert "sector off" not in text, text
    assert "orient" not in text.replace("orientation confirmed", "").replace(
        "Confirm orientation again", "").lower(), text
    # one filled button, and it leaves; Confirm orientation is a quiet link, not a primary
    expect(ui.locator("#calib-done")).to_be_visible()
    expect(ui.locator("#calib-done")).to_have_text("Done")
    expect(ui.locator("#calib-orient")).to_have_count(0)
    assert not ui.locator("#calib-body .bg-calib").count(), "an orange call to action is still there"
    again = ui.locator("#calib-orient-again")
    expect(again).to_be_visible()
    look = again.evaluate("e => { const c = getComputedStyle(e); return [c.textDecorationLine, c.backgroundColor] }")
    assert "underline" in look[0] and look[1] in ("rgba(0, 0, 0, 0)", "transparent"), look


def test_after_confirming_the_orientation_the_result_page_says_done(ui):
    """Calibrate (a clean fit goes straight to the orientation) → Confirm all → back to the
    fit overlays: the result page says it is done, the warning and every ⚠ orient are gone, and
    the one filled button is Done, which closes the page."""
    status = _stub_calibration(ui, fit_clean=True)
    ui.route("**/status", status)
    _start_calibration(ui)
    expect(ui.locator("#orient-pane")).to_be_visible(timeout=10_000)
    expect(ui.locator("#orient-confirm")).to_be_visible()
    ui.click("#orient-confirm")
    expect(ui.locator("#orient-msg")).to_contain_text("orientation saved")
    ui.click("#orient-fit-back")
    expect(ui.locator("#calib-pane")).to_be_visible()
    _assert_done_state(ui)
    ui.click("#calib-done")
    expect(ui.locator("#calib-pane")).to_be_hidden()


def test_the_result_page_reopened_on_a_confirmed_calibration_says_done(ui):
    """The result page re-reads the board when it opens again — a calibration whose
    orientation is already confirmed (here: confirmed elsewhere) shows the done state, never the
    stale warning from the /calibrate answer."""
    status = _stub_calibration(ui, fit_clean=True, status_confirmed=True)
    ui.route("**/status", status)
    _start_calibration(ui)
    expect(ui.locator("#orient-pane")).to_be_visible(timeout=10_000)
    ui.click("#orient-fit-back")
    expect(ui.locator("#calib-pane")).to_be_visible()
    _assert_done_state(ui)


def test_an_unconfirmed_calibration_still_warns_and_asks_to_confirm(ui):
    """Before the orientation is confirmed the page stays as it was — the warning, ⚠ orient
    on each camera, and the orange Confirm orientation button. Going back without confirming
    keeps all of it."""
    status = _stub_calibration(ui, fit_clean=False)
    ui.route("**/status", status)
    _start_calibration(ui)
    body = ui.locator("#calib-body")
    expect(body).to_contain_text("every score is a whole sector off", timeout=10_000)
    expect(body).to_contain_text("⚠ orient")
    expect(ui.locator("#calib-orient")).to_be_visible()
    expect(ui.locator("#calib-orient")).to_contain_text("Confirm orientation")
    expect(ui.locator("#calib-done")).to_have_count(0)
    # the clean-fit route: leave the orientation unconfirmed and look at the overlays again
    ui.unroute("**/calibrate")
    status2 = _stub_calibration(ui, fit_clean=True)
    ui.route("**/status", status2)
    ui.click("#calib-close")
    _start_calibration(ui)
    expect(ui.locator("#orient-pane")).to_be_visible(timeout=10_000)
    ui.click("#orient-fit-back")
    expect(ui.locator("#calib-pane")).to_be_visible()
    expect(body).to_contain_text("every score is a whole sector off")
    expect(ui.locator("#calib-orient")).to_be_visible()
    expect(ui.locator("#calib-done")).to_have_count(0)


# --- one layout for the calibration flow ------------------------
# "again proper clear segments. There's some status line up top, another completely at the bottom,
# easy to miss. Alignment, font sizes." Head · ONE status cell · the work · the action bar under it.

def _labelled_status(status):
    """Wrap a /status stub so the board names its cameras by where they sit ('s labels)."""
    import json as _json

    def _route(route):
        resp = {}

        class _R:
            def fulfill(self, status=200, content_type="", body=""):
                resp["body"] = _json.loads(body)
        status(_R())
        resp["body"]["calibration"]["camera_fit"] = {"cams": {
            "0": {"label": "Camera 1 (top)"}, "1": {"label": "Camera 2 (lower left)"},
            "2": {"label": "Camera 3 (right)"}}}
        route.fulfill(status=200, content_type="application/json", body=_json.dumps(resp["body"]))
    return _route


def _boxes(ui, *sels):
    return [ui.locator(s).first.bounding_box() for s in sels]


def _assert_segments(ui, pane, status, work, bar):
    """The status cell sits right under the head, the work under it, and the bar right under the
    work — never stranded at the bottom of a tall screen under an empty gap."""
    head, st, wk, br = _boxes(ui, pane + " .su-head", status, work, bar)
    assert head and st and wk and br, (head, st, wk, br)
    assert st["y"] - (head["y"] + head["height"]) < 40, ("status not under the head", head, st)
    assert st["y"] + st["height"] <= wk["y"] + 1, ("status not above the work", st, wk)
    gap = br["y"] - (wk["y"] + wk["height"])
    assert -1 <= gap < 48, ("the action bar is not right under the work", gap)
    vh = (ui.viewport_size or {"height": 0})["height"]
    assert br["y"] + br["height"] <= vh + 1, ("the action bar is off the screen", br, vh)
    # one status area: no second message line anywhere else on the screen
    assert ui.locator(pane + " .su-msg").count() == 0, "a second status line"


def test_the_result_page_is_head_status_work_and_the_action_under_it(ui):
    """On a portrait and a landscape tablet the result page reads head · status cell ·
    cameras · the one filled action right under them; cameras are named by where they sit."""
    for size in ({"width": 800, "height": 1280}, {"width": 1280, "height": 800}):
        ui.set_viewport_size(size)
        ui.unroute("**/calibrate")
        status = _stub_calibration(ui, fit_clean=False)
        ui.route("**/status", _labelled_status(status))
        _start_calibration(ui)
        expect(ui.locator("#calib-orient")).to_be_visible(timeout=10_000)
        _assert_segments(ui, "#calib-pane", "#calib-body .cal-status", "#calib-body .cal-cams", "#calib-actions")
        body = ui.locator("#calib-body").inner_text()
        assert "Camera 3 (right)" in body and "cam 2" not in body, body
        assert ui.locator("#calib-actions .su-start").count() == 1
        # a tile's live view names its camera the same way
        ui.evaluate("window.liveCalibCam(2)")
        expect(ui.locator("#calib-live")).to_contain_text("Camera 3 (right)")
        assert "cam 2" not in ui.locator("#calib-live").inner_text()
        ui.locator("#calib-live").click(position={"x": 5, "y": 5})
        expect(ui.locator("#calib-live")).to_have_count(0)
        ui.click("#calib-close")


def test_the_orientation_screen_has_one_status_cell_and_the_action_under_the_camera(ui):
    """The orientation screen's fit line, instruction and "saved" all sit in ONE status cell
    under the head; the step names the camera by where it sits, with no k= jargon; the bar is right
    under the camera, and once saved Done is its one filled button."""
    for size in ({"width": 800, "height": 1280}, {"width": 1280, "height": 800}):
        ui.set_viewport_size(size)
        ui.unroute("**/calibrate")
        status = _stub_calibration(ui, fit_clean=True)
        ui.route("**/status", _labelled_status(status))
        _start_calibration(ui)
        expect(ui.locator("#orient-confirm")).to_be_visible(timeout=10_000)
        expect(ui.locator("#orient-step")).to_contain_text("Camera 1 (top)")
        for sel in ("#orient-fit", "#orient-msg", "#orient-fit-back"):
            assert ui.locator("#orient-status " + sel).count() == 1, sel
        seen = ui.locator("#orient-pane").inner_text()
        assert "k=" not in seen and "cam 0" not in seen, seen
        _assert_segments(ui, "#orient-pane", "#orient-status", "#orient-cams", "#orient-pane .su-bar")
        ui.click("#orient-confirm")
        expect(ui.locator("#orient-msg")).to_contain_text("orientation saved")
        expect(ui.locator("#orient-close")).to_have_text("Done")
        assert "su-start" in (ui.locator("#orient-close").get_attribute("class") or "")
        _assert_segments(ui, "#orient-pane", "#orient-status", "#orient-cams", "#orient-pane .su-bar")
        ui.click("#orient-close")
        expect(ui.locator("#orient-pane")).to_be_hidden()
