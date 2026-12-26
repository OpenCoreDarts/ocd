"""DT_NEARMISS_DUMP=1 (the first dart after a takeout is often
a near-miss): the recorder keeps the last seconds of every camera's frames and per-camera motion, and
on a near-miss (or a share of detected darts, for comparison) writes them to disk off the camera loop."""
import json
import time

import numpy as np

from trainer.nearmiss_recorder import NearMissRecorder


JPEG = b"\xff\xd8" + b"x" * 100 + b"\xff\xd9"


def _wait(rec):
    for _ in range(200):
        if rec.idle():
            return
        time.sleep(0.01)


def test_a_near_miss_writes_each_cameras_recent_frames_and_the_motion_trace(tmp_path):
    rec = NearMissRecorder(str(tmp_path), seconds=1.0)
    now = 1000.0
    for i in range(40):                              # 40 frames over 1.3 s per camera
        for c in (0, 1, 2):
            rec.add_frame(c, now - 1.3 + i * 0.033, JPEG)
            rec.add_motion(c, now - 1.3 + i * 0.033, i if c == 0 else 0)
    path = rec.dump("near_miss", {"trig_peak": 0.45}, now=now)
    _wait(rec)
    files = sorted(p.name for p in (tmp_path / path).iterdir())
    assert "event.json" in files
    cams = {n.split("-")[0] for n in files if n.endswith(".jpg")}
    assert cams == {"cam0", "cam1", "cam2"}
    assert 25 <= sum(1 for n in files if n.startswith("cam0")) <= 31     # only the last second
    ev = json.loads((tmp_path / path / "event.json").read_text())
    assert ev["kind"] == "near_miss" and ev["meta"]["trig_peak"] == 0.45
    assert max(m for _, c, m in ev["motion"] if c == 0) > 0 and all(m == 0 for _, c, m in ev["motion"] if c == 1)


def test_decoded_frames_are_written_as_jpeg(tmp_path):
    rec = NearMissRecorder(str(tmp_path), seconds=1.0)
    rec.add_frame(0, 999.5, np.zeros((72, 128, 3), np.uint8))
    path = rec.dump("emit", {}, now=1000.0)
    _wait(rec)
    (jpg,) = [p for p in (tmp_path / path).iterdir() if p.suffix == ".jpg"]
    assert jpg.read_bytes()[:2] == b"\xff\xd8"


def test_dumps_are_capped(tmp_path):
    rec = NearMissRecorder(str(tmp_path), seconds=1.0, max_events=3)
    for i in range(5):
        rec.add_frame(0, 1000.0 + i, JPEG)
        rec.dump("near_miss", {}, now=1000.0 + i)
        _wait(rec)
    assert len([p for p in tmp_path.iterdir() if p.is_dir()]) == 3


def test_comparison_darts_are_a_share_of_emits(tmp_path):
    rec = NearMissRecorder(str(tmp_path), seconds=1.0, emit_every=4)
    picked = [rec.want_emit() for _ in range(8)]
    assert picked.count(True) == 2


def test_the_monitor_dumps_a_near_miss_only_when_asked(tmp_path):
    import threading
    from trainer.monitor import CameraMonitor
    m = CameraMonitor.__new__(CameraMonitor)
    m._lock, m._near_misses, m._caps = threading.Lock(), [], {0: None}
    m._nm = None
    a = {"ts": 1000.0, "trig_peak": 0.45, "peak_a": 18, "peak_b": None, "thresh_a": 40, "thresh_b": 139,
         "driver": "maxcam"}
    m._on_near_miss(a, {0: 29.9})                    # off: nothing written anywhere
    m._nm = NearMissRecorder(str(tmp_path), seconds=1.0)
    m._nm.add_frame(0, 999.8, JPEG)
    m._on_near_miss(a, {0: 29.9})
    _wait(m._nm)
    (d,) = [p for p in tmp_path.iterdir() if p.is_dir()]
    assert d.name.endswith("-near_miss") and json.loads((d / "event.json").read_text())["meta"]["trig_peak"] == 0.45


def test_dumps_stop_at_a_size_cap_and_say_so_once(tmp_path, capsys):
    """270 pictures per event fills an SD card in a session or two."""
    rec = NearMissRecorder(str(tmp_path), seconds=1.0, max_bytes=3000)
    big = b"\xff\xd8" + b"x" * 1000 + b"\xff\xd9"
    for i in range(6):
        rec.add_frame(0, 1000.0 + i, big)
        rec.dump("near_miss", {}, now=1000.0 + i)
        _wait(rec)
    written = sum(f.stat().st_size for f in tmp_path.rglob("*.jpg"))
    assert written <= 3000 + 1010
    assert capsys.readouterr().out.count("capture stopped") == 1


def test_no_dump_when_the_card_is_nearly_full(tmp_path, monkeypatch):
    import shutil
    rec = NearMissRecorder(str(tmp_path), seconds=1.0, min_free_bytes=5 * 1024 ** 3)
    monkeypatch.setattr(shutil, "disk_usage", lambda p: type("U", (), {"free": 4 * 1024 ** 3})())
    rec.add_frame(0, 999.9, JPEG)
    assert rec.dump("near_miss", {}, now=1000.0) is None


def test_raw_mjpeg_frames_are_written_as_they_came(tmp_path):
    """raw MJPEG passthrough hands the monitor a FLAT uint8 array holding the
    JPEG, not bytes — the recorder tried to re-encode it, failed quietly and wrote no pictures."""
    import numpy as np
    rec = NearMissRecorder(str(tmp_path), seconds=1.0)
    rec.add_frame(0, 999.9, np.frombuffer(JPEG, np.uint8))
    rec.dump("near_miss", {}, now=1000.0)
    _wait(rec)
    (pic,) = list(tmp_path.rglob("cam0-*.jpg"))
    assert pic.read_bytes() == JPEG


def test_a_one_row_mjpeg_array_is_written_too(tmp_path):
    """OpenCV's raw MJPEG passthrough hands over shape (1, N), not (N,);
    the flat-array check missed it and every frame was skipped ('could not be saved (ndarray (1, 99848))')."""
    import numpy as np
    rec = NearMissRecorder(str(tmp_path), seconds=1.0)
    rec.add_frame(0, 999.9, np.frombuffer(JPEG, np.uint8).reshape(1, -1))
    rec.dump("near_miss", {}, now=1000.0)
    _wait(rec)
    (pic,) = list(tmp_path.rglob("cam0-*.jpg"))
    assert pic.read_bytes() == JPEG
