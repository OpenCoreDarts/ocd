"""Raw MJPEG passthrough (DT_RAW_CAPTURE): buffers hold the camera's own JPEG bytes, every
consumer decodes on demand.

Why: full-frame decode inside cap.read() was ~90% of the trainer's continuous CPU — 45% of a
Pi 5 core for three idle cameras, all spent decoding 720p frames whose only continuous consumer
is a 320x180 motion plane at 20Hz (rig-measured, docs/PERFORMANCE_PI.md). With raw
passthrough the 30fps loop does no decode at all; full BGR appears only where something actually
looks at it: throw events (median burst), flight frames, calibration, /latest.

The invariants these tests pin:
  * every accessor still returns BGR — the raw representation must never leak to a caller;
  * a corrupt JPEG frame (USB glitch) is SKIPPED, never crashes a median and never becomes a
    black frame that erases a dart from the vote;
  * mixed buffers work — a camera that fell back to decoded mode mid-process shares all the
    consumer code, which is also what keeps every older test (injecting BGR directly) valid.
"""
import time

import cv2
import numpy as np

from trainer.monitor import CameraMonitor, looks_like_jpeg, to_bgr

H, W = 720, 1280


def board(dart=False):
    f = np.full((H, W, 3), 60, np.uint8)
    if dart:
        f[300:390, 600:690] = 255            # a dart: a small bright cluster
    return f


def jpeg(img):
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return buf.reshape(1, -1)                # V4L2 hands raw frames back flat, not 1-D


def _monitor(dart_from=2, raw=True):
    """Buffers hold 5 frames per camera at ~30fps ages; frames from index `dart_from` on have
    the dart. raw=True buffers JPEG bytes (the DT_RAW_CAPTURE representation), else BGR."""
    m = CameraMonitor(devices={0: "/dev/null", 1: "/dev/null", 2: "/dev/null"}, raw_capture=True)
    now = time.time()
    for c in (0, 1, 2):
        m._caps[c] = object()
        m._raw[c] = raw
        for k in range(5):
            img = board(dart=k >= dart_from)
            m._buf[c].append((now - (4 - k) * 0.033, jpeg(img) if raw else img))
        m._latest[c] = m._buf[c][-1][1]
        m._seq[c] = 5
    return m, now


def test_looks_like_jpeg_classifies_raw_vs_decoded():
    assert looks_like_jpeg(jpeg(board()))
    assert not looks_like_jpeg(board())            # a decoded BGR frame
    assert not looks_like_jpeg(None)
    assert not looks_like_jpeg(np.zeros((1, 100), np.uint8))   # flat but no JPEG magic


def test_to_bgr_roundtrips_and_keeps_the_dart():
    b = to_bgr(jpeg(board(dart=True)))
    assert b is not None and b.shape == (H, W, 3)
    assert b[300:390, 600:690].mean() > 200        # the dart survives the JPEG roundtrip
    assert abs(float(b[:100, :100].mean()) - 60) < 8
    same = board()
    assert to_bgr(same) is same                    # BGR passes through untouched, no copy


def test_median_frames_decodes_raw_buffers():
    m, _ = _monitor(dart_from=1)                   # dart in 4 of 5 frames: majority keeps it
    out = m._median_frames()
    assert set(out) == {0, 1, 2}
    for c in out:
        assert out[c].shape == (H, W, 3)
        assert out[c][300:390, 600:690].mean() > 200


def test_settled_frames_decodes_and_still_gates_on_fresh_count():
    m, now = _monitor(dart_from=2)
    ev = m._settled_frames(landed_at=now - 0.10, min_frames=3)   # 3 frames newer than landing
    assert ev is not None
    for c in ev:
        assert ev[c].shape == (H, W, 3)
        assert ev[c][300:390, 600:690].mean() > 200
    # the not-enough-fresh-frames gate must survive the representation change: it is the fix
    # for the median ERASING a late-landing dart (test_settled_frames.py)
    assert m._settled_frames(landed_at=now + 1.0, min_frames=3) is None


def test_corrupt_raw_frame_is_skipped_not_crashed():
    m, now = _monitor(dart_from=0)
    garbage = np.frombuffer(b"\xff\xd8" + b"\x00" * 400, np.uint8).reshape(1, -1)
    m._buf[0].append((now, garbage))               # looks like JPEG, does not decode
    out = m._median_frames()
    assert out[0].shape == (H, W, 3)               # median over the 5 good frames
    # a camera whose EVERY frame is corrupt drops out rather than contributing black frames
    m._buf[1].clear()
    for k in range(5):
        m._buf[1].append((now - k * 0.033, garbage))
    out = m._median_frames()
    assert 1 not in out and 0 in out and 2 in out


def test_snapshot_and_latest_return_bgr():
    m, _ = _monitor(dart_from=0)
    snap = m.snapshot()
    assert all(snap[c].shape == (H, W, 3) for c in snap)
    fr = m.latest(0)
    assert fr[0].shape == (H, W, 3)
    assert fr[0][300:390, 600:690].mean() > 200


def test_pop_flight_decodes():
    m, _ = _monitor()
    m._flight = {0: jpeg(board(dart=True)), 1: board(dart=True), 2: None}
    fl = m.pop_flight()
    assert fl[0].shape == (H, W, 3) and fl[1].shape == (H, W, 3) and fl[2] is None
    assert m.pop_flight() is None                  # consumed


def test_calibration_frames_averages_decoded_raw():
    m, _ = _monitor(dart_from=5)                   # empty board in _latest
    out = m.calibration_frames(n=1, timeout_s=0.5)
    assert set(out) == {0, 1, 2}
    for c in out:
        assert out[c].shape == (H, W, 3)
        assert abs(float(out[c][:100, :100].mean()) - 60) < 8


def test_mixed_raw_and_decoded_buffers_share_consumers():
    """A camera that fell back to decoded mode mid-process (probe, reopen) mixes representations
    in one buffer; per-item decode must not care."""
    m, now = _monitor(dart_from=0)
    m._buf[0].append((now, board(dart=True)))      # decoded frame lands in a raw buffer
    out = m._median_frames()
    assert out[0].shape == (H, W, 3)
    assert out[0][300:390, 600:690].mean() > 200


def test_motion_counts_equivalent_between_decode_paths():
    """The per-rig motion thresholds are raw changed-pixel counts; the scaled-decode gray must
    count a dart-sized change like the resize path does (rig-measured within 4%; this pins the
    invariant against cv2 behaviour drift)."""
    from trainer.monitor import motion_pixels
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    ja, jb = jpeg(board()), jpeg(board(dart=True))
    size = (320, 180)
    def decode(j, flag):
        img = cv2.imdecode(j, flag)
        assert img is not None
        return img
    gA = [cv2.cvtColor(cv2.resize(decode(j, cv2.IMREAD_COLOR), size), cv2.COLOR_BGR2GRAY) for j in (ja, jb)]
    gB = [decode(j, cv2.IMREAD_REDUCED_GRAYSCALE_4) for j in (ja, jb)]
    assert gB[0].shape == (size[1], size[0])       # 1280x720 / 4 IS the motion plane
    ca, _ = motion_pixels(gA[0], gA[1], 25, kernel)
    cb, _ = motion_pixels(gB[0], gB[1], 25, kernel)
    assert ca > 0
    assert abs(ca - cb) <= max(6, 0.08 * ca)


def test_raw_capture_is_the_default_and_zero_turns_it_off(monkeypatch):
    """Default on since 0.11.16: camera-JPEG storage (DT_FRAME_STORE=jpeg3) needs the JPEG bytes."""
    monkeypatch.delenv("DT_RAW_CAPTURE", raising=False)
    assert CameraMonitor(devices={0: "/dev/null"}).raw_capture is True
    monkeypatch.setenv("DT_RAW_CAPTURE", "0")
    assert CameraMonitor(devices={0: "/dev/null"}).raw_capture is False
