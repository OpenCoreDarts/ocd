"""What a failed camera is told about its picture, and when an earlier result of a camera may still count.

The boards here are drawn: rings, wires and fields in their real colours, seen at an angle, with the light ring
around them. The solver runs for real on them.
"""
import json
import math

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from trainer import calib_attempt as ca

SIZE = (1280, 720)
# board mm (x right, y up) -> picture: the board seen from below at an angle, as a mounted camera sees it
CORNERS_MM = np.array([[-225, 225], [225, 225], [225, -225], [-225, -225]], np.float32)
CORNERS_PX = np.array([[330, 60], [950, 60], [1130, 640], [150, 640]], np.float32)
MM_TO_PX = cv2.getPerspectiveTransform(CORNERS_MM, CORNERS_PX)
PX_TO_MM = np.linalg.inv(MM_TO_PX)


def board(cover=0, led_ring=True):
    """An empty board, BGR. `cover`: this many fields are hidden behind something grey."""
    s, half = 4, 280                                        # flat drawing: 4 px per mm
    flat = np.full((2 * half * s, 2 * half * s, 3), 25, np.uint8)
    c = (half * s, half * s)
    white, black, red, green, wire = (205, 215, 215), (28, 28, 28), (45, 40, 190), (70, 135, 25), (190, 190, 190)
    if led_ring:
        cv2.circle(flat, c, 262 * s, (255, 255, 255), 18 * s)   # the light ring
    cv2.circle(flat, c, 225 * s, (22, 22, 22), -1)
    for r, even, odd in ((170, red, green), (162, black, white), (107, red, green), (99, black, white)):
        for i in range(20):
            a = -(81 - 18 * i) - 18
            cv2.ellipse(flat, c, (r * s, r * s), 0, a, a + 18, even if i % 2 else odd, -1)
    for i in range(20):
        a = math.radians(81 - 18 * i)
        p = [(int(c[0] + r * s * math.cos(a)), int(c[1] - r * s * math.sin(a))) for r in (16, 178)]
        cv2.line(flat, p[0], p[1], wire, s)
    for r in (99, 107, 162, 170):
        cv2.circle(flat, c, r * s, wire, s)
    cv2.circle(flat, c, 16 * s, green, -1)
    cv2.circle(flat, c, int(6.35 * s), red, -1)
    if cover:
        cv2.ellipse(flat, c, (178 * s, 178 * s), 0, 20, 20 + 18 * cover, (90, 90, 90), -1)
    to_flat = np.array([[1 / s, 0, -half], [0, -1 / s, half], [0, 0, 1.0]])
    img = cv2.warpPerspective(flat, MM_TO_PX @ to_flat, SIZE, flags=cv2.INTER_AREA)
    return cv2.GaussianBlur(img, (0, 0), 0.8)


BULL_PX = (float(MM_TO_PX[0, 2] / MM_TO_PX[2, 2]), float(MM_TO_PX[1, 2] / MM_TO_PX[2, 2]))


def nudge(img, px=0.0, turn=0.0):
    m = cv2.getRotationMatrix2D(BULL_PX, turn, 1.0)
    m[0, 2] += px
    m[1, 2] += px / 2
    return cv2.warpAffine(img, m, SIZE, borderMode=cv2.BORDER_REPLICATE)


def something_in_front(img):
    out = img.copy()
    x, y = int(BULL_PX[0] - 250), int(BULL_PX[1] - 60)      # on the treble ring, left of the bull
    out[y:y + 80, x:x + 120] = 90
    return out


def light(img, factor):
    return np.clip(img.astype(np.float32) * factor, 0, 255).astype(np.uint8)


# ---- the picture itself ----

@pytest.mark.parametrize("change, hint", [
    (lambda i: i, None),
    (lambda i: light(i, 0.4), "dark"),
    (lambda i: np.zeros_like(i), "dark"),
    (lambda i: light(i, 3.0), "bright"),
    (lambda i: cv2.GaussianBlur(i, (0, 0), 5), "blurred"),
])
def test_the_hint_names_what_is_wrong_with_the_picture(change, hint):
    assert ca.picture_hint(ca.picture_facts(change(board()))) == hint


# ---- did the camera move? ----

@pytest.mark.parametrize("now, same", [
    (lambda i: i, True),
    (lambda i: light(i, 0.8), True),                        # the light may differ, the place may not
    (lambda i: nudge(i, px=4), False),
    (lambda i: nudge(i, turn=1.0), False),                  # turned about the bull: the middle stays where it was
    (something_in_front, False),                            # nothing moved, but a part cannot be compared
    (lambda i: np.zeros_like(i), False),
    (lambda i: i[:360, :640], False),                       # another resolution
])
def test_a_camera_that_moved_is_noticed(now, same):
    before = board()
    assert ca.unmoved(ca.grey(before), ca.grey(now(before)), PX_TO_MM) is same


# ---- a whole press, with the real solver ----

@pytest.fixture
def rig(tmp_path, mk_app):
    pics = {c: board() for c in (0, 1, 2)}
    root = tmp_path / "calib"
    app = mk_app(pics, calibrate_fn=lambda: dict(pics), calibrate_out_root=root)
    return pics, root, TestClient(app)


def _by_cam(r):
    body = r.json()
    return {c["cam"]: c for c in (body.get("cams") or body["detail"]["cams"])}


def test_the_drawn_board_calibrates(rig):
    pics, root, client = rig
    r = client.post("/calibrate")
    assert r.status_code == 200, r.text


def test_a_board_without_a_visible_led_ring_calibrates(tmp_path, mk_app):
    """A baffled/hooded light setup shows no white LED ring in the camera frame — /calibrate must still pass."""
    pics = {c: board(led_ring=False) for c in (0, 1, 2)}
    # Also add a bright white wall patch beside the board on cam 1 so a naive LED-ring heuristic would latch onto it.
    pics[1][:, :180] = (245, 245, 245)
    app = mk_app(pics, calibrate_fn=lambda: dict(pics), calibrate_out_root=tmp_path / "calib")
    r = TestClient(app).post("/calibrate")
    assert r.status_code == 200, r.text


def test_failed_calibration_attaches_non_pii_diagnostics_to_response_and_event_log(tmp_path, mk_app):
    """When a camera fails, its report carries compact picture + ring diagnostics so central's rig_event can
    diagnose an outside board without seeing its pictures."""
    pics = {0: board(), 1: np.zeros((720, 1280, 3), np.uint8), 2: board()}
    app = mk_app(pics, calibrate_fn=lambda: dict(pics), calibrate_out_root=tmp_path / "calib")
    r = TestClient(app).post("/calibrate")
    assert r.status_code == 422
    cam1 = _by_cam(r)[1]
    diag = cam1["diag"]
    assert (diag["w"], diag["h"]) == (1280, 720)
    for key in ("bright", "washed_out_pct", "blur", "led_pct", "red_pct", "green_pct", "comps"):
        assert key in diag, diag
    events = [json.loads(line) for p in tmp_path.glob("events-*.jsonl")
              for line in p.read_text().splitlines() if line]
    cal_evs = [e for e in events if e.get("type") == "calibrate"]
    assert cal_evs and cal_evs[-1]["cams"][1]["diag"] == diag
    assert "diag" not in _by_cam(r)[0]


@pytest.mark.parametrize("fault, code, hint", [
    (lambda i: None, "no_picture", None),
    (lambda i: np.zeros_like(i), "no_board", "dark"),
    (lambda i: cv2.GaussianBlur(i, (0, 0), 9), None, "blurred"),
])
def test_a_failed_camera_says_why_and_shows_its_picture(rig, fault, code, hint):
    pics, root, client = rig
    pics[1] = fault(pics[1])
    r = client.post("/calibrate")
    assert r.status_code == 422
    cam = _by_cam(r)[1]
    assert cam["why"]["code"] != "solver_failed"
    if code:
        assert cam["why"]["code"] == code
    assert cam.get("hint") == hint
    if fault(board()) is not None:
        # the solved board where there is one, else what the camera saw, also when nothing was found in it
        assert cam["overlays"][0] == ("stage3_blueprint" if cam["ok"] else "stage0_picture")
        assert client.get("/calibrate/overlay/1/%s" % cam["overlays"][0]).status_code == 200
    assert "why" not in _by_cam(r)[0]


def test_too_few_wires_says_how_many_were_found(rig):
    pics, root, client = rig
    pics[1] = board(cover=7)
    cam = _by_cam(client.post("/calibrate"))[1]
    assert cam["why"]["code"] in ("few_wires", "wires")
    assert 5 <= cam["wires"] < 18


def test_a_failed_camera_never_shows_the_picture_of_an_earlier_attempt(rig):
    pics, root, client = rig
    assert client.post("/calibrate").status_code == 200
    pics[1] = np.zeros_like(pics[1])
    cam = _by_cam(client.post("/calibrate"))[1]
    assert "stage3_blueprint" not in cam["overlays"]
    assert client.get("/calibrate/overlay/1/stage3_blueprint").status_code == 404


# ---- cameras that are done stay done ----

def test_a_camera_that_was_done_counts_on_the_next_press_while_it_has_not_moved(rig, monkeypatch):
    """Camera 1 was good, Camera 2 was not. On the next press Camera 2 is good and Camera 1's solve misses by a
    hair, in the same picture: its earlier result still describes it."""
    pics, root, client = rig
    pics[1] = np.zeros_like(pics[1])
    assert client.post("/calibrate").status_code == 422
    pics[1] = board()
    _fail_solve(monkeypatch, cam=0)
    r = client.post("/calibrate")
    assert r.status_code == 200, r.text
    assert _by_cam(r)[0]["kept"] is True and "kept" not in _by_cam(r)[1]
    assert _by_cam(r)[0]["overlays"] == ["stage3_blueprint"]
    assert json.loads((root / "cam0" / "calibration.json").read_text())["camera"] == 0


def test_a_camera_that_moved_since_it_was_done_does_not_count(rig, monkeypatch):
    pics, root, client = rig
    pics[1] = np.zeros_like(pics[1])
    assert client.post("/calibrate").status_code == 422
    pics[1], pics[0] = board(), nudge(pics[0], px=6)
    _fail_solve(monkeypatch, cam=0)
    r = client.post("/calibrate")
    assert r.status_code == 422
    assert "kept" not in _by_cam(r)[0] and _by_cam(r)[0]["why"]
    assert not (root / "cam0").exists()


def test_a_fresh_good_result_replaces_the_kept_one(rig):
    pics, root, client = rig
    pics[1] = np.zeros_like(pics[1])
    client.post("/calibrate")
    pics[1], pics[0] = board(), nudge(board(), px=30)
    r = client.post("/calibrate")
    assert r.status_code == 200 and "kept" not in _by_cam(r)[0]


def test_nothing_is_kept_once_a_calibration_was_accepted(rig, monkeypatch):
    """The next calibration starts from nothing: a mix with results from before would hide what changed."""
    pics, root, client = rig
    assert client.post("/calibrate").status_code == 200
    _fail_solve(monkeypatch, cam=0)
    r = client.post("/calibrate")
    assert r.status_code == 422 and "kept" not in _by_cam(r)[0]


# ---- several pictures in one press ----

PICTURES = ca.params.CAL_PICTURES


@pytest.fixture(autouse=True)
def one_picture_is_enough(monkeypatch):
    """The board takes several; only the tests about that (`series`) wait for them, however slow this machine is."""
    monkeypatch.setattr(ca.params, "CAL_PICTURES", 1)
    monkeypatch.setattr(ca.params, "CAL_PICTURES_S", 600.0)


@pytest.fixture
def series(tmp_path, mk_app, monkeypatch):
    """A board whose cameras see something else in each picture: `make([first, second, ...])`, the last one stays."""
    monkeypatch.setattr(ca.params, "CAL_PICTURES", PICTURES)

    def make(pictures):
        taken = []

        def capture():
            taken.append(1)
            return dict(pictures[min(len(taken), len(pictures)) - 1])
        app = mk_app(pictures[-1], calibrate_fn=capture, calibrate_out_root=tmp_path / "calib")
        return TestClient(app), taken
    return make


def _count_solves(monkeypatch, wires=None):
    """Which cameras were solved, in order. `wires`: what the solver finds in Camera 0's pictures, one after another."""
    import calibration.autocalibrate as auto
    real, asked, left = auto.calibrate_camera_from_image, [], list(wires or [])

    def solve(img, c, **kw):
        asked.append(c)
        if c == 0 and left:
            raise auto.CalibrationError("cam0: only %d wires" % left[0], "few_wires", left.pop(0))
        return real(img, c, **kw)
    monkeypatch.setattr(auto, "calibrate_camera_from_image", solve)
    return asked


def test_one_good_picture_of_several_is_enough(series, monkeypatch):
    bad = {0: np.zeros((720, 1280, 3), np.uint8), 1: board(), 2: board()}
    client, taken = series([bad, bad, {**bad, 0: board()}])
    asked = _count_solves(monkeypatch)
    r = client.post("/calibrate")
    assert r.status_code == 200, r.text
    assert len(taken) == 3 and sorted(asked) == [0, 0, 0, 1, 2], "only the camera that did not fit is tried again"


def test_a_board_that_fits_at_once_is_photographed_once(rig, monkeypatch):
    asked = _count_solves(monkeypatch)
    assert rig[2].post("/calibrate").status_code == 200
    assert asked == [0, 1, 2]


def test_the_page_hears_about_the_best_of_the_pictures(series, monkeypatch):
    client, taken = series([{c: board() for c in (0, 1, 2)}])
    monkeypatch.setattr(ca.params, "CAL_PICTURES", 3)
    _count_solves(monkeypatch, wires=[12, 17, 15])
    r = client.post("/calibrate")
    assert r.status_code == 422 and len(taken) == 3
    c0 = _by_cam(r)[0]
    assert c0["wires"] == 17 and c0["pictures"] == 3
    assert c0["overlays"] == ["stage0_picture"]


def test_no_more_pictures_once_the_time_is_up(series, monkeypatch):
    client, taken = series([{c: np.zeros((720, 1280, 3), np.uint8) for c in (0, 1, 2)}])
    monkeypatch.setattr(ca.params, "CAL_PICTURES_S", 0.0)
    assert client.post("/calibrate").status_code == 422
    assert len(taken) == 1


def test_a_single_picture_may_fit_where_the_averaged_one_does_not(tmp_path, mk_app, monkeypatch):
    from trainer.tests.conftest import StubMonitor
    monkeypatch.setattr(ca.params, "CAL_PICTURES", 2)

    class Cameras(StubMonitor):
        def calibration_frames(self, n=30, timeout_s=6.0, period_s=0.01):
            return {0: np.zeros((720, 1280, 3), np.uint8), 1: board(), 2: board()}

        def latest(self, c=0):
            return {c: board()}
    r = TestClient(mk_app({}, monitor=Cameras(), calibrate_out_root=tmp_path / "calib")).post("/calibrate")
    assert r.status_code == 200, r.text
    assert _by_cam(r)[0]["pictures"] == 2 and "pictures" not in _by_cam(r)[1]


# ---- the live view found it ----

@pytest.fixture
def live(tmp_path, mk_app):
    """The live view sees `seen`, a press on Calibrate `pics`."""
    from trainer.tests.conftest import StubMonitor
    seen, pics = {0: board()}, {c: board() for c in (0, 1, 2)}

    class Live(StubMonitor):
        def latest(self, c=0):
            return {c: seen[c].copy()} if c in seen else {}
    app = mk_app(pics, monitor=Live(), calibrate_fn=lambda: dict(pics), calibrate_out_root=tmp_path / "calib")
    return seen, pics, TestClient(app)


def _only_the_live_picture_fits(monkeypatch, seen):
    """Camera 0's own pictures miss by a hair; the one the live view showed as fitting does not."""
    import calibration.autocalibrate as auto
    real, good = auto.calibrate_camera_from_image, cv2.cvtColor(seen[0], cv2.COLOR_BGR2RGB)

    def solve(img, c, **kw):
        if c == 0 and not np.array_equal(img, good):
            raise auto.CalibrationError("cam0: only 17 wires", "few_wires", 17)
        return real(img, c, **kw)
    monkeypatch.setattr(auto, "calibrate_camera_from_image", solve)


def test_what_the_live_view_calls_good_counts_on_the_next_press(live, monkeypatch):
    seen, pics, client = live
    pics[0] = light(board(), 0.97)
    _only_the_live_picture_fits(monkeypatch, seen)
    assert client.post("/calibrate").status_code == 422
    assert client.get("/calibrate/live/0.jpg").headers["x-cal-ok"] == "1"
    r = client.post("/calibrate")
    assert r.status_code == 200, r.text
    assert _by_cam(r)[0]["from_live"] is True and "from_live" not in _by_cam(r)[1]


def test_it_does_not_count_for_a_camera_that_moved_since(live, monkeypatch):
    seen, pics, client = live
    pics[0] = nudge(board(), px=6)
    _only_the_live_picture_fits(monkeypatch, seen)
    assert client.get("/calibrate/live/0.jpg").headers["x-cal-ok"] == "1"
    r = client.post("/calibrate")
    assert r.status_code == 422 and "from_live" not in _by_cam(r)[0]


def _fail_solve(monkeypatch, cam):
    import calibration.autocalibrate as auto
    real = auto.calibrate_camera_from_image

    def solve(img, c, **kw):
        if c == cam:
            raise auto.CalibrationError("cam%d: only 15 wires" % c, "few_wires", 15)
        return real(img, c, **kw)
    monkeypatch.setattr(auto, "calibrate_camera_from_image", solve)


# ---- the live view says the same ----

def test_the_live_view_says_why_a_camera_does_not_fit_yet(mk_client):
    from trainer.tests.conftest import StubMonitor

    class Live(StubMonitor):
        def latest(self, c=0):
            return {c: np.zeros((720, 1280, 3), np.uint8)}
    r = mk_client(monitor=Live()).get("/calibrate/live/0.jpg")
    assert r.headers["x-cal-ok"] == "0"
    assert r.headers["x-cal-why"] == "no_board" and r.headers["x-cal-hint"] == "dark"
