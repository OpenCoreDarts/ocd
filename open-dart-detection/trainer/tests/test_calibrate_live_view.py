"""A rejected camera must be fixable, not just refused — a LIVE view to re-aim it by.

After the ring-placement gate rejects cam2 and rolls back, that camera
needs a live view to click and re-aim. A rejection that only says no is a
dead end; whoever stands at the board has to physically move or focus the camera and watch the result.

`GET /calibrate/live/{cam}.jpg` returns the camera's CURRENT frame with the current blueprint
solve drawn on it (rings on the metal when it locks), plus the ring-crossing verdict in headers so
the pane can show live pass/fail. When the solve fails — a badly-aimed camera — it returns the raw
frame rather than nothing, so the feed is never blank while the player is adjusting.
"""
import pathlib

import pytest

import numpy as np
from PIL import Image

FIXTURE = (
    pathlib.Path(__file__).resolve().parents[2]
    / "calibration" / "testdata" / "boards" / "sample-board" / "cam0.png"
)


def _monitor_serving(frame_bgr):
    """A monitor whose latest(cam) returns a fixed BGR frame for every camera."""
    from trainer.tests.conftest import StubMonitor

    class _M(StubMonitor):
        def latest(self, c=0):
            return {c: frame_bgr.copy()}
    return _M()


def _jpeg_bytes_to_rgb(b):
    import io
    return np.asarray(Image.open(io.BytesIO(b)).convert("RGB"))


def test_live_view_returns_annotated_jpeg_when_the_board_solves(mk_client):
    import cv2
    rgb = np.asarray(Image.open(_require_board(FIXTURE)).convert("RGB"))
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    client = mk_client(monitor=_monitor_serving(bgr))

    r = client.get("/calibrate/live/0.jpg")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert r.headers.get("cache-control") == "no-store"
    # solved: verdict headers present and passing on this good empty-board frame
    assert r.headers["x-cal-ok"] == "1"
    assert float(r.headers["x-cal-reproj-mm"]) < 8.0
    # the model was actually drawn — coloured ink not present in the dim source frame
    out = _jpeg_bytes_to_rgb(r.content).astype(int)
    ink = ((out.max(axis=2) - out.min(axis=2)) > 120) & (out.max(axis=2) > 200)
    assert ink.sum() > 2000, f"only {int(ink.sum())} ink pixels — overlay not drawn"


def test_live_view_falls_back_to_raw_frame_when_the_solve_fails(mk_client):
    """A black / badly-aimed camera must still stream, so the player can see what it sees."""
    black = np.zeros((720, 1280, 3), np.uint8)
    client = mk_client(monitor=_monitor_serving(black))

    r = client.get("/calibrate/live/2.jpg")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert r.headers["x-cal-ok"] == "0"          # no lock
    assert len(r.content) > 0


def test_live_view_503_when_no_frame_yet(mk_client):
    from trainer.tests.conftest import StubMonitor

    class _Empty(StubMonitor):
        def latest(self, c=0):
            return {}
    client = mk_client(monitor=_Empty())
    assert client.get("/calibrate/live/1.jpg").status_code == 503


def test_pane_opens_a_live_view_when_a_camera_is_tapped():
    """The shipped UI must wire the camera cell to the live endpoint, or the fix loop is unreachable."""
    page = pathlib.Path(__file__).resolve().parents[1] / "static" / "index.html"
    html = page.read_text()
    assert "/calibrate/live/" in html, "no live-view endpoint referenced in the built UI"
    assert "liveCalibCam" in html, "no live-view opener wired into the built UI"

def _require_board(path):
    if not pathlib.Path(path).is_file():
        pytest.skip("sample board photo is not in this tree")
    return path

