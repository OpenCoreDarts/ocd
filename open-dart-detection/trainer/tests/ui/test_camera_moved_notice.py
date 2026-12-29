"""The moved-camera notice (trainer 0.11.45,..), in a real browser at the tablet's
two shapes. The board's /status is patched at the HTTP layer to say camera 1 moved; nothing else.

Standing rule: DOM ids and user-visible text only — never app globals."""
import json

import pytest
from playwright.sync_api import expect

from trainer.tests.ui.test_cameras_pane import _in_game
from trainer.tests.ui.test_invariants import _base_url

SHAPES = [(800, 1280), (1280, 800)]


@pytest.fixture(autouse=True)
def _drop_routes(ui):
    """Remove this file's catch-all route before the page closes. Its handler fetches every request
    itself; a fetch still in flight when the test ends was disposed and broke the NEXT test's
    Browser.new_context ("Route.fulfill: Fetch response has been disposed", 0.11.98 gate, 1 in 3)."""
    yield
    try:
        ui.unroute_all(behavior="ignoreErrors")
    except Exception:
        pass


def _fit(moved=(1,), keeps=()):
    def cam(c, label):
        return {"label": label, "position": label.split("(")[-1].rstrip(")"), "azimuth": 0.0, "score": 0.2 if c in moved else 0.7,
                "judged": True, "why": None, "fail": c in moved, "moved": c in moved, "last_judged_ts": 1.0,
                "shift_mm": 12.6 if c in moved else None, "keeps_moving": c in keeps}
    return {"enabled": True, "calibration_id": "test-cal", "moved": list(moved), "keeps_moving": list(keeps),
            "cams": {"0": cam(0, "Camera 1 (top)"), "1": cam(1, "Camera 2 (lower left)"), "2": cam(2, "Camera 3 (right)")}}


def _patch(page, fit, held=None, cams=None):
    """Every game view the board answers with (/status, /poll, /game/new, ...) carries this camera check;
    `cams`: and names these cameras.
    `fit` may be {"fit": ...}, which the test changes later: the next view the board sends carries it."""
    def handle(route):
        if "/camera/" in route.request.url or not route.request.url.startswith(("http://127.0.0.1", "http://localhost")):
            return route.continue_()
        resp = route.fetch()
        if "json" not in (resp.headers.get("content-type") or ""):
            return route.fulfill(response=resp)
        try:
            body = resp.json()
        except Exception:
            return route.fulfill(response=resp)
        if not isinstance(body, dict) or "calibration" not in body:
            return route.fulfill(response=resp)
        cal = body.get("calibration") or {}
        cf = fit["fit"] if isinstance(fit, dict) and "fit" in fit else fit
        cal.update(id="test-cal", orientation_confirmed=True, orientation_unconfirmed_cams=[], camera_fit=cf)
        body["calibration"] = cal
        body["has_model"] = True
        if held is not None:
            body["held"] = held
        if cams is not None:
            body["camera_ids"] = cams
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
    page.route("**/*", handle)


def _shape(ui, wh):
    ui.set_viewport_size({"width": wh[0], "height": wh[1]})


@pytest.mark.parametrize("wh", SHAPES)
def test_a_moved_camera_is_said_between_visits_by_where_it_sits(ui, wh):
    """A moved camera is named by position, on the status line; a tap opens the Cameras pane at that camera."""
    _shape(ui, wh)
    _patch(ui, _fit())
    _in_game(ui)
    note = ui.locator("#drift")
    expect(note).to_contain_text("Camera 2 (lower left) has moved — scores may be off. Recalibrate?", timeout=10_000)
    # it never covers the board: it lives in the status bar, and the board stays visible
    expect(ui.locator("#board-svg")).to_be_visible()
    note.get_by_text("Camera 2 (lower left) has moved").click()
    expect(ui.locator("#cameras-pane")).to_be_visible()
    expect(ui.locator("#cam-status")).to_contain_text("Camera 2 (lower left) has moved")
    expect(ui.locator("#cam-fit-1")).to_contain_text("rings about 13 mm off")
    expect(ui.locator("#cam-label-1")).to_have_text("Camera 2 (lower left)")      #: no USB name
    expect(ui.locator("#cam-recal")).to_be_visible()


@pytest.mark.parametrize("wh", SHAPES)
def test_the_notice_can_be_dismissed_and_stays_gone(ui, wh):
    _shape(ui, wh)
    _patch(ui, _fit())
    _in_game(ui)
    note = ui.locator("#drift")
    expect(note).to_contain_text("has moved", timeout=10_000)
    note.get_by_role("button", name="Dismiss").click()
    expect(note).not_to_contain_text("has moved")
    ui.wait_for_timeout(1500)                                  # the next /status renders: still gone
    expect(note).not_to_contain_text("has moved")


def test_the_notice_is_silent_while_a_visits_darts_stand(ui):
    """The notice stays silent while a visit's darts stand."""
    _patch(ui, _fit(), held=[{"score": "S20", "ring": "single", "sector": 20, "confirmed_mm": {"x": 0, "y": 60}}])
    _in_game(ui)
    ui.wait_for_timeout(1500)
    expect(ui.locator("#drift")).not_to_contain_text("has moved")


@pytest.mark.parametrize("wh", SHAPES)
def test_a_camera_that_keeps_moving_asks_for_its_mount(ui, wh):
    """."""
    _shape(ui, wh)
    _patch(ui, _fit(moved=(1,), keeps=(1,)))
    _in_game(ui)
    expect(ui.locator("#drift")).to_contain_text(
        "Camera 2 (lower left) keeps moving — tighten its mount, then recalibrate", timeout=10_000)


# ---- scoring runs without a camera -----------------------------------

def _severe(cams=(0,), unused=True):
    """Camera 1 (lower left) 45 mm off, Step 3 serving without it."""
    f = _fit(moved=cams)
    f["severe"] = list(cams)
    for c in cams:
        f["cams"][str(c)].update(score=0.056, base=0.694, shift_mm=45.0, severe="unused" if unused else "far_off",
                                 unused_darts=5 if unused else 0, unused_since=1797031718.0 if unused else None)
    return f


@pytest.mark.parametrize("wh", SHAPES)
def test_scoring_without_a_camera_is_said_between_visits_and_opens_its_page(ui, wh):
    """Scoring without a camera is named by where it sits, how many cameras score, and where to go; a tap opens the Cameras
    pane at that camera with its state and the two next steps."""
    _shape(ui, wh)
    _patch(ui, _severe())
    _in_game(ui)
    note = ui.locator("#drift")
    expect(note).to_contain_text("Camera 1 (top) is too far off — scoring uses 2 cameras. Check the calibration page.",
                                 timeout=10_000)
    expect(note).not_to_contain_text("has moved")                    # the mild line stands aside
    expect(ui.locator("#board-svg")).to_be_visible()
    note.get_by_text("Camera 1 (top) is too far off").click()
    expect(ui.locator("#cameras-pane")).to_be_visible()
    status = ui.locator("#cam-status")                               #: the pane's one status cell
    expect(status).to_contain_text("Camera 1 (top) is not used for scoring since")
    expect(status).to_contain_text("Check its mount")
    expect(status).to_contain_text("Tap 🎯 Recalibrate, then find the 20.")
    expect(ui.locator("#cam-fit-0")).to_contain_text("rings about 45 mm off")    # how far off: on its feed
    expect(ui.locator("#cam-fit-0")).to_contain_text("ring fit 6 % (69 % when calibrated)")
    expect(ui.locator("#cam-feed-0")).to_be_visible()                # the live view with the rings drawn
    expect(ui.locator("#cam-recal")).to_be_visible()


def test_two_cameras_out_are_said_in_one_line(ui):
    _patch(ui, _severe(cams=(0, 1)))
    _in_game(ui)
    expect(ui.locator("#drift")).to_contain_text(
        "Camera 1 (top) and Camera 2 (lower left) are too far off — scoring uses 1 camera.", timeout=10_000)


def _next_game(page):
    """The board starts the next game (a new run id); the tab learns it from the next view."""
    from trainer.tests.ui.test_new_game_abandon import _post
    before = page.request.get(_base_url(page) + "/status").json()["run_id"]
    _post(page, "/game/new", {"mode": "count_up", "player": "camtest"})
    assert page.request.get(_base_url(page) + "/status").json()["run_id"] not in (None, "", before)
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("#start", state="hidden", timeout=10_000)


def test_the_severe_line_hides_for_this_game_and_comes_back_next_game(ui):
    _patch(ui, _severe())
    _in_game(ui)
    note = ui.locator("#drift")
    expect(note).to_contain_text("too far off", timeout=10_000)
    note.get_by_role("button", name="Hide for this game").click()
    expect(note).not_to_contain_text("too far off")
    ui.wait_for_timeout(1500)                                         # the next views of THIS game: still hidden
    expect(note).not_to_contain_text("too far off")
    expect(note).not_to_contain_text("has moved")                     # and the mild line does not stand in
    ui.reload(wait_until="domcontentloaded")                          # a reload is still this game
    ui.wait_for_timeout(1500)
    expect(note).not_to_contain_text("too far off")
    _next_game(ui)                                                    # the next game brings it back
    expect(note).to_contain_text("Camera 1 (top) is too far off", timeout=10_000)


def test_the_severe_line_is_gone_once_the_camera_fits_again(ui):
    state = {"fit": _severe()}
    _patch(ui, state)
    _in_game(ui)
    note = ui.locator("#drift")
    expect(note).to_contain_text("too far off", timeout=10_000)
    state["fit"] = _fit(moved=())                                     # recalibrated: a new calibration, nothing moved
    ui.reload(wait_until="domcontentloaded")
    ui.wait_for_timeout(1500)
    expect(note).not_to_contain_text("too far off")
    expect(note).not_to_contain_text("has moved")


def test_the_severe_line_is_silent_while_a_visits_darts_stand(ui):
    """The severe line stays silent while a visit's darts stand."""
    _patch(ui, _severe(), held=[{"score": "S20", "ring": "single", "sector": 20, "confirmed_mm": {"x": 0, "y": 60}}])
    _in_game(ui)
    ui.wait_for_timeout(1500)
    expect(ui.locator("#drift")).not_to_contain_text("too far off")
