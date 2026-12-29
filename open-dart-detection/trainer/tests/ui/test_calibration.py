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
    expect(badge).to_contain_text("Only 14 of the 20 wires found")
    expect(badge).to_contain_text("turn the lens")


def test_the_live_view_ends_with_try_again_once_the_camera_fits(ui):
    """The one screen for turning a camera: what is wrong, then that it fits, and the next step right there."""
    fits = {"now": False}
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="36"><rect width="64" height="36" fill="#345"/></svg>'

    def _live(r):
        head = {"x-cal-ok": "1"} if fits["now"] else {"x-cal-ok": "0", "x-cal-why": "no_board", "x-cal-hint": "blurred"}
        r.fulfill(status=200, content_type="image/svg+xml", body=svg, headers=head)
    _reject(ui, [_solved(0), NO_BOARD, _solved(2)])
    ui.route("**/calibrate/live/**", _live)
    ui.locator("#calib-body").get_by_role("button", name="Live view of Camera 2").click()
    live = ui.locator("#calib-live")
    expect(live.locator(".su-title")).to_have_text("Camera 2")
    expect(live).to_contain_text("turn the lens until the wires look sharp")
    expect(ui.locator("#calib-live-retry")).to_be_hidden()
    fits["now"] = True
    expect(live).to_contain_text("✓ Camera 2 fits")
    with ui.expect_request(lambda r: r.method == "POST" and r.url.endswith("/calibrate")):
        ui.click("#calib-live-retry")
    expect(live).to_have_count(0)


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
    expect(rows.nth(0)).to_have_text("Camera 1✓ still done")
    expect(rows.nth(2)).to_contain_text("done")
    expect(rows.nth(2)).not_to_contain_text("still")


def test_while_it_calibrates_the_page_shows_what_each_camera_sees(ui):
    """Several seconds pass before the answer: the page shows that something happens, and on what."""
    held = []
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="36"><rect width="64" height="36" fill="#345"/></svg>'
    ui.route("**/camera/*.jpg*", lambda r: r.fulfill(status=200, content_type="image/svg+xml", body=svg))
    ui.route("**/calibrate", lambda r: held.append(r))
    ui.evaluate("void window.calibrate()")
    body = ui.locator("#calib-body")
    expect(body).to_contain_text("Looking at your board")
    expect(body).to_contain_text("no darts, no hands")
    tiles = body.locator(".cal-look")
    expect(tiles).to_have_count(3)
    expect(tiles.nth(2)).to_contain_text("Camera 3")
    for i in range(3):
        expect(tiles.nth(i).locator("img")).to_have_js_property("naturalWidth", 64)
    held[0].fulfill(status=409, content_type="application/json", body='{"detail": "Pull the darts first."}')
    expect(body).to_contain_text("Pull the darts first.")
    expect(tiles).to_have_count(0)


def test_a_camera_that_shows_nothing_yet_leaves_no_broken_picture(ui):
    ui.route("**/camera/*.jpg*", lambda r: r.fulfill(status=503, body=""))
    ui.route("**/calibrate", lambda r: None)
    ui.evaluate("void window.calibrate()")
    img = ui.locator("#calib-body .cal-look img").first
    expect(img).to_be_attached()
    assert img.evaluate("e => getComputedStyle(e).visibility") == "hidden"


def test_a_good_fit_is_said_without_numbers_nobody_can_judge(ui):
    ui.route("**/status", _stub_calibration(ui, fit_clean=True))
    _start_calibration(ui)
    fit = ui.locator("#orient-fit")
    expect(fit).to_have_text("✓ The cameras are calibrated")
    expect(ui.locator("#orient-fit-back")).to_have_text("See how it fits")
    expect(ui.locator("#orient-pane .su-title")).to_have_text("Find the 20")


def test_repeated_rejections_nudge_to_send_feedback(ui):
    """The first refusal stays quiet. The second says where help is, also when the page was closed in between."""
    body = _reject(ui, [_solved(0), NO_BOARD, _solved(2)])
    hint = body.locator("#calib-stuck-hint")
    expect(hint).to_have_count(0)
    ui.click("#calib-close")
    ui.evaluate("window.calibrate()")
    expect(hint).to_have_text("Still not working? Send feedback so we can help.", timeout=10_000)
    ui.route("**/feedback/connected", lambda r: r.fulfill(json={"connected": True}))
    hint.get_by_role("button").click()
    expect(ui.locator("#fb-text")).to_be_visible(timeout=10_000)
    ui.click("#fb-close")


def test_the_hint_of_an_offline_board_leads_to_the_other_ways_to_write(ui):
    body = _reject(ui, [_solved(0), NO_BOARD, _solved(2)])
    ui.click("#calib-retry")
    ui.route("**/feedback/connected", lambda r: r.fulfill(json={"connected": False}))
    body.locator("#calib-stuck-fb").click(timeout=10_000)
    expect(ui.locator("#fb-offline")).to_contain_text("hello@ocdarts.com", timeout=10_000)


def test_a_saved_calibration_ends_the_count_of_refusals(ui):
    body = _reject(ui, [_solved(0), NO_BOARD, _solved(2)])
    ui.unroute("**/calibrate")
    ui.route("**/calibrate", lambda r: r.fulfill(json={"cams": [_solved(c) for c in (0, 1, 2)], "fit_clean": False}))
    ui.click("#calib-retry")
    expect(ui.locator("#calib-orient")).to_be_visible(timeout=10_000)
    ui.unroute_all()
    body = _reject(ui, [_solved(0), NO_BOARD, _solved(2)])
    expect(body.locator("#calib-stuck-hint")).to_have_count(0)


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
# "every score can be a whole field off" with the big orange button for it,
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
            "next": "find the 20 now"}))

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
    expect(body).to_contain_text("The cameras are calibrated and the 20 is confirmed", timeout=10_000)
    text = body.inner_text()
    assert "field off" not in text, text
    assert "orient" not in text.lower(), text
    # one filled button, and it leaves; checking the 20 again is a quiet link, not a primary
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
    expect(ui.locator("#orient-msg")).to_contain_text("Your board is ready")
    ui.click("#orient-fit-back")
    expect(ui.locator("#calib-pane")).to_be_visible()
    _assert_done_state(ui)
    ui.click("#calib-done")
    expect(ui.locator("#calib-pane")).to_be_hidden()


def test_a_saved_20_ends_with_every_camera_and_no_key_that_does_nothing(ui):
    """The turn keys would change nothing any more once it is saved. A way back to them stays."""
    ui.route("**/status", _stub_calibration(ui, fit_clean=True))
    _start_calibration(ui)
    ui.click("#orient-confirm")
    expect(ui.locator("#orient-status")).to_contain_text("Your board is ready")
    expect(ui.locator("#orient-cams img")).to_have_count(1)         # this board's preview has one camera
    expect(ui.locator("#orient-cams .cal-turn")).to_have_count(0)
    ui.click("#orient-again")
    expect(ui.locator("#orient-cams .cal-turn")).to_have_count(2)
    expect(ui.locator("#orient-confirm")).to_be_visible()
    expect(ui.locator("#orient-close")).to_have_text("Cancel")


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
    on each camera, and the orange Find the 20 button. Going back without confirming
    keeps all of it."""
    status = _stub_calibration(ui, fit_clean=False)
    ui.route("**/status", status)
    _start_calibration(ui)
    body = ui.locator("#calib-body")
    expect(body).to_contain_text("every score can be a whole field off", timeout=10_000)
    expect(body).not_to_contain_text("orient")
    expect(ui.locator("#calib-orient")).to_be_visible()
    expect(ui.locator("#calib-orient")).to_contain_text("Find the 20")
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
    expect(body).to_contain_text("every score can be a whole field off")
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
        ui.click("#calib-live-close")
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
        expect(ui.locator("#orient-msg")).to_contain_text("Your board is ready")
        expect(ui.locator("#orient-close")).to_have_text("Done")
        assert "su-start" in (ui.locator("#orient-close").get_attribute("class") or "")
        _assert_segments(ui, "#orient-pane", "#orient-status", "#orient-cams", "#orient-pane .su-bar")
        ui.click("#orient-close")
        expect(ui.locator("#orient-pane")).to_be_hidden()
