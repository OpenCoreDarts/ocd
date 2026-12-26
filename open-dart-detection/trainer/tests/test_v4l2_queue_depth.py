"""BUFFERSIZE=1 starves the V4L2 driver. It was the entire "FPS drop bug".

This is a guard, not a discovery — it exists because the value that broke us looks like the SAFE
one. `CAP_PROP_BUFFERSIZE = 1` reads as "keep only the newest frame, never serve a stale one", and
it was set here deliberately, with a comment saying exactly that. It is wrong: with one buffer the
driver has nowhere to put the next frame while userspace holds the only one, so every frame arriving
in the dequeue -> requeue gap is DROPPED.

Measured on the rig (1280x720 MJPG, cam0, raw MJPEG reads, nothing else running):

    BUFFERSIZE = 1  ->  19.0 fps
    BUFFERSIZE = 2  ->  29.9 fps
    BUFFERSIZE = 3  ->  29.9 fps
    BUFFERSIZE = 4  ->  29.9 fps      (the OpenCV default)
    unset           ->  29.9 fps

and with all three cameras plus JPEG decode — the trainer's real workload:

    BUFFERSIZE = 1  ->  15.0 / 15.2 / 17.8 fps    (uneven, exactly what the rig reported)
    BUFFERSIZE = 2  ->  29.9 / 29.9 / 29.9 fps

It cost 37% of the frame rate and hid completely: `v4l2-ctl --get-parm` keeps reporting the 30 fps we
negotiated, so every diagnostic said the cameras were fine. Months of "FPS drop bug" — blamed on USB
autosuspend, on usbfs memory, on the uvcvideo bandwidth quirk, on auto-exposure, on the autodarts
application — were one line of our own code. (For the record: bandwidth uses 24% of the cap; one
camera alone is just as slow; killing every LED moves fps by zero; Python decodes 90 fps fine.)

Why 2 and not the default 4: two is the smallest depth that keeps the driver fed, so we get the full
frame rate while bounding how far behind a frame can be if a reader thread stalls. Frame staleness is
not academic here — a stale frame set is precisely how darts got voted out of the median burst
(test_settled_frames.py). Deeper queue = more backlog to read through after a stall = staler frames.
"""
from typing import Any

import cv2
import pytest

from trainer.monitor import CameraMonitor


class _RecordingCap:
    """Stands in for cv2.VideoCapture: records every property the monitor sets."""

    def __init__(self, dev, backend=None):
        self.dev, self.backend, self.props = dev, backend, []

    def set(self, prop, value):
        self.props.append((prop, value))
        return True


@pytest.mark.parametrize("raw", [False, True])
def test_the_queue_is_never_starved_to_one_buffer(monkeypatch, raw):
    # the open+configure lives in _open_cap (shared by start() and the half-rate re-open path,
    # decoded and raw-MJPEG alike), so that is what gets driven here — with a recording capture,
    # no camera needed.
    monkeypatch.setattr(cv2, "VideoCapture", _RecordingCap)
    no_monitor: Any = object()                       # opening a camera reads nothing of it
    cap = CameraMonitor._open_cap(no_monitor, "/dev/video-test", raw=raw)
    depths = [v for p, v in cap.props if p == cv2.CAP_PROP_BUFFERSIZE]
    assert 1 not in depths, (
        "BUFFERSIZE=1 starves the V4L2 driver and silently costs 37% of the frame rate "
        "(19.0 fps vs 29.9, measured). It LOOKS like the safe choice — it is not."
    )
    assert depths == [2], \
        "expected a queue depth of 2: the smallest depth that reaches full frame rate (got %r)" % depths

# A second test here asserted that the comment carrying the 19.0/29.9 fps measurement
# still sits next to the BUFFERSIZE line in _open_cap, by grepping the function's source. A comment
# is not observable at runtime, so it was deleted rather than faked; the measurement itself is in
# this module's docstring.
