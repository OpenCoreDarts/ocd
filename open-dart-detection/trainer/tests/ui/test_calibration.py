"""Calibration is the flow with the worst failure mode in the product: skip the
orientation confirm and every score is a whole sector out.

Blank frames cannot produce a good fit — we characterize what the UI does in
that harness state (error messaging vs silent success), not a full geometric
solve.
"""
import re

from playwright.sync_api import expect


def test_calibrate_button_is_reachable_from_start(ui):
    expect(ui.locator("#calib-start")).to_be_visible()


def test_calib_start_opens_cameras_when_already_calibrated(ui):
    """with a live calibration, the start-screen button must
    look first (cameras pane) — not POST /calibrate. Recalibrate lives inside the viewer.
    """
    # The page shows this bar once it has read the board's first status. The fake below is not a
    # whole status, so it may only answer after that.
    expect(ui.locator("#calib-start")).to_be_visible(timeout=10_000)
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


# --- a calibration that did not pass ---
RINGS = {k: {"flips": 20, "colored_same": 0, "mean_score": 0.5} for k in ("triple_outer", "double_outer")}


def _solved(cam, **over):
    return {"cam": cam, "ok": True, "reproj_mm": 1.6, "wires": 20, "interp": 0, "rings_gate": RINGS,
            "overlays": ["stage3_blueprint"], **over}


def _reject(ui, cams, /, calibration_id=None, width=1280, height=800, **detail):
    """Press Calibrate on a board whose answer is a rejection of `cams`; the reasons are the board's own."""
    import json
    import trainer.routes.calibrate as calmod
    body = calmod._reject_detail(detail.pop("had_previous", False), cams, calmod._gate_limits())
    body.update(detail)
    ui.set_viewport_size({"width": width, "height": height})
    ui.route("**/calibrate", lambda r: r.fulfill(status=422, content_type="application/json",
                                                 body=json.dumps({"detail": body})))
    ui.route("**/calibrate/overlay/**", lambda r: r.fulfill(
        status=200, content_type="image/svg+xml",
        body='<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720"><rect width="1280" height="720" fill="#345"/></svg>'))
    ui.route("**/status", lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(
        {"state": {}, "calibration": {"id": calibration_id, "drift": None, "orientation_confirmed": False,
                                      "orientation_unconfirmed_cams": []}})))
    ui.evaluate("window.calibrate()")
    expect(ui.locator("#calib-retry")).to_be_visible(timeout=10_000)
    return ui.locator("#calib-body")


NO_BOARD = {"cam": 1, "ok": False, "code": "no_board", "error": "cam1: blueprint failed: ring detection failed",
            "hint": "dark", "overlays": ["stage0_picture", "stage1_rings"]}


def test_a_first_calibration_that_fails_says_which_camera_and_what_to_do(ui):
    body = _reject(ui, [_solved(0), NO_BOARD, _solved(2)])
    expect(body.locator(".cal-status-line")).to_have_text("2 of 3 cameras are done. Still to do: Camera 2.")
    text = body.inner_text()
    assert "too dark" in text and "board not found" in text
    assert "previous" not in text.lower(), "there never was one: " + text
    assert "did you move" not in text.lower(), text
    for engine in ("blueprint", "no_board", "cam1", "ring detection", "stage"):
        assert engine not in text, engine + " in " + text


def test_a_failed_camera_shows_its_picture_and_opens_its_live_view(ui):
    body = _reject(ui, [_solved(0), NO_BOARD, _solved(2)])
    shots = body.locator("img[data-ovl]")
    expect(shots).to_have_count(3)
    assert shots.nth(1).get_attribute("data-ovl") == "/calibrate/overlay/1/stage0_picture"
    ui.route("**/calibrate/live/1.jpg*", lambda r: r.fulfill(
        status=200, content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg"/>',
        headers={"x-cal-ok": "0", "x-cal-why": "few_wires", "x-cal-hint": "blurred", "x-cal-wires": "14"}))
    body.get_by_role("button", name="Live view of Camera 2").click()
    badge = ui.locator("#calib-live-badge")
    expect(badge).to_contain_text("only 14 of the 20 wires found")
    expect(badge).to_contain_text("turn the lens")


def test_a_board_that_had_a_calibration_is_warned_about_the_old_one(ui):
    """"Keeps the previous one" is reassurance, and it is false when the board or a camera was moved: every score is
    then silently wrong. Only whoever stands at the board knows, so the page asks."""
    body = _reject(ui, [_solved(0), NO_BOARD, _solved(2)], calibration_id="old", had_previous=True)
    text = body.inner_text()
    assert "keeps its previous calibration" in text and "Did you move the board or a camera?" in text
    assert "scores will be wrong" in text and "don't play on until a calibration succeeds" in text
    assert "2 of 3 cameras are done" in text


def test_missing_wires_are_counted_and_the_other_cameras_cannot_help(ui):
    """A close fit with too few wires still fails, and the player asks why three cameras are not enough."""
    text = _reject(ui, [_solved(0), _solved(1, wires=14), _solved(2)]).inner_text()
    assert "only 14 of the 20 wires found, 18 are needed" in text
    assert "other cameras cannot fill them in" in text


def test_a_camera_done_in_an_earlier_try_says_so(ui):
    body = _reject(ui, [_solved(0, kept=True), NO_BOARD, _solved(2)])
    rows = body.locator(".cal-cam")
    expect(rows.nth(0)).to_contain_text("done in an earlier try")
    expect(rows.nth(2)).to_contain_text("done")
    expect(rows.nth(2)).not_to_contain_text("earlier")


def test_an_older_board_that_only_says_failed_still_gets_plain_words(ui):
    """The hosted page meets boards that send no reason, no picture and no word about an earlier calibration."""
    old = {"cam": 1, "ok": False, "error": "cam1: blueprint failed: ring detection failed",
           "why": {"cam": 1, "code": "solver_failed", "text": "cam1: blueprint failed: ring detection failed"}}
    body = _reject(ui, [_solved(0), NO_BOARD, _solved(2)], cams=[_solved(0), old, _solved(2)], had_previous=None)
    text = body.inner_text()
    assert "could not be calibrated" in text and "blueprint" not in text
    assert "previous" not in text.lower(), "its status says it has no calibration: " + text
    expect(body.get_by_role("button", name="Live view of Camera 2")).to_be_visible()


def test_no_block_of_the_failure_page_is_a_wall_of_text(ui):
    bad = [{**NO_BOARD, "cam": c} for c in (0, 1, 2)]
    for w, h in ((1280, 800), (800, 1280), (390, 780)):
        body = _reject(ui, [dict(c) for c in bad], calibration_id="old", had_previous=True, width=w, height=h)
        blocks = body.evaluate("b => [...b.querySelectorAll('p, li')].map(p => p.innerText.trim())")
        assert max(map(len, blocks)) <= 220, max(blocks, key=len)
        assert body.evaluate("b => b.scrollWidth <= b.clientWidth + 1"), "sideways overflow at %d" % w
        ui.evaluate("window.hideCalib()")
        ui.unroute_all()


def test_after_the_first_calibration_the_home_stops_asking_for_it(ui):
    expect(ui.locator("#home-firstrun")).to_be_visible()
    expect(ui.locator("#calib-start")).to_have_class(re.compile(r"\bneeded\b"))
    step = ui.locator("#firstrun-calib")
    expect(step).to_be_visible()
    _stub_calibration(ui, fit_clean=False)
    step.click()
    expect(ui.locator("#calib-orient")).to_be_visible(timeout=10_000)
    ui.click("#calib-close")
    expect(step).to_be_hidden()
    expect(ui.locator("#calib-start")).not_to_have_class(re.compile(r"\bneeded\b"))


def test_a_new_board_starts_with_calibrate_and_then_the_guide(ui):
    card = ui.locator("#home-firstrun")
    keys = card.locator("button:visible")
    expect(keys).to_have_count(2)
    assert keys.nth(0).get_attribute("id") == "firstrun-calib"
    assert keys.nth(1).get_attribute("id") == "show-guide"
    filled = [k.evaluate("e => getComputedStyle(e).backgroundColor") for k in keys.all()]
    assert filled[0] != filled[1], "one filled key: the step that comes first"
    expect(card).to_contain_text("Two steps")
    bodies = []
    ui.route("**/calibrate", lambda r: (bodies.append(r.request.method), r.fulfill(
        status=409, content_type="application/json", body='{"detail": "Pull the darts first."}')))
    keys.nth(0).click()
    expect(ui.locator("#calib-body")).to_contain_text("Pull the darts first.")
    assert bodies == ["POST"]


def re_success(text: str) -> bool:
    t = (text or "").lower()
    return ("success" in t or "calibrated" in t or "done" in t) and not any(
        w in t for w in ("fail", "error", "could not", "need", "retry", "not calibrated")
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
