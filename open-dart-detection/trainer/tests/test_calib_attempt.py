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


def board(cover=0):
    """An empty board, BGR. `cover`: this many fields are hidden behind something grey."""
    s, half = 4, 280                                        # flat drawing: 4 px per mm
    flat = np.full((2 * half * s, 2 * half * s, 3), 25, np.uint8)
    c = (half * s, half * s)
    white, black, red, green, wire = (205, 215, 215), (28, 28, 28), (45, 40, 190), (70, 135, 25), (190, 190, 190)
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
