"""The burst ledger (test kit for "keep the camera's own JPEGs").

When a median picture is made, the ledger remembers the raw frames it came from; when THAT picture
(the same array) is saved as a throw or a reference, the frames are written beside a fingerprint of
the median — so the offline kit can prove the saved burst reproduces the stored picture exactly."""
import gc
import json

import cv2
import numpy as np
import pytest

from trainer import burstkit
from trainer.burst_ledger import BurstLedger
from trainer.capture import median_burst


def _jpeg(seed, shape=(72, 128, 3)):
    rng = np.random.default_rng(seed)
    base = np.full(shape, 90, np.uint8)
    base[20:50, 40:90] = 180
    img = np.clip(base.astype(np.int16) + rng.normal(0, 6, shape), 0, 255).astype(np.uint8)
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
    assert ok
    return buf.reshape(1, -1)                       # the (1, N) shape the rig's passthrough delivers


def _median(raws):
    return median_burst([cv2.imdecode(r, cv2.IMREAD_COLOR) for r in raws])


@pytest.fixture
def led(tmp_path):
    return BurstLedger(str(tmp_path / "bursts"))


def test_the_saved_burst_reproduces_the_stored_picture(led, tmp_path):
    raws = [_jpeg(i) for i in range(5)]
    img = _median(raws[-3:])
    led.note(img, 0, used=raws[-3:], extra=raws[:2], raw=True)
    dest = tmp_path / "session-1" / "round-0001" / "throw-01"
    led.on_saved(dest, 0, img)
    out = tmp_path / "bursts" / "session-1" / "round-0001" / "throw-01"
    assert sorted(p.name for p in out.glob("cam0-*.jpg")) == [
        "cam0-u0.jpg", "cam0-u1.jpg", "cam0-u2.jpg", "cam0-x0.jpg", "cam0-x1.jpg"]
    assert (out / "cam0-u2.jpg").read_bytes() == raws[-1].tobytes()
    meta = json.loads((out / "burst.json").read_text())["0"]
    assert meta["mode"] == "jpeg" and meta["used"] == 3 and meta["extra"] == 2
    assert burstkit.verify_dir(out) == {"0": "ok"}


def test_a_tampered_frame_is_caught(led, tmp_path):
    raws = [_jpeg(i) for i in range(3)]
    img = _median(raws)
    led.note(img, 1, used=raws, raw=True)
    dest = tmp_path / "s" / "r" / "reference"
    led.on_saved(dest, 1, img)
    out = tmp_path / "bursts" / "s" / "r" / "reference"
    (out / "cam1-u1.jpg").write_bytes(_jpeg(99).tobytes())
    assert burstkit.verify_dir(out) == {"1": "mismatch"}


def test_only_the_very_same_picture_is_matched(led, tmp_path):
    raws = [_jpeg(i) for i in range(3)]
    img = _median(raws)
    led.note(img, 0, used=raws, raw=True)
    led.on_saved(tmp_path / "s" / "r" / "throw-01", 0, img.copy())     # a copy is another picture
    assert not (tmp_path / "bursts").exists() or not list((tmp_path / "bursts").rglob("*.jpg"))
    assert led.stats()["unmatched"] == 1


def test_a_decoded_camera_has_no_original_to_keep(led, tmp_path):
    frames = [cv2.imdecode(_jpeg(i), cv2.IMREAD_COLOR) for i in range(3)]
    img = median_burst(frames)
    led.note(img, 2, used=frames, raw=False)
    led.on_saved(tmp_path / "s" / "r" / "throw-01", 2, img)
    out = tmp_path / "bursts" / "s" / "r" / "throw-01"
    assert not list(out.glob("*.jpg"))
    assert json.loads((out / "burst.json").read_text())["2"]["mode"] == "decoded"


def test_the_ledger_forgets_a_picture_nobody_holds(led):
    raws = [_jpeg(i) for i in range(3)]
    img = _median(raws)
    led.note(img, 0, used=raws, raw=True)
    assert led.stats()["held"] == 1
    del img
    gc.collect()
    assert led.stats()["held"] == 0


def test_it_stops_at_its_size_cap(tmp_path):
    led = BurstLedger(str(tmp_path / "b"), max_bytes=1)
    raws = [_jpeg(i) for i in range(3)]
    for k in (1, 2):
        img = _median(raws)
        led.note(img, 0, used=raws, raw=True)
        led.on_saved(tmp_path / "s" / "r" / ("throw-%02d" % k), 0, img)
    assert len(list((tmp_path / "b").rglob("burst.json"))) == 1          # the first, then the cap


def test_a_label_is_kept_beside_the_burst(led, tmp_path):
    raws = [_jpeg(i) for i in range(3)]
    img = _median(raws)
    led.note(img, 0, used=raws, raw=True)
    td = tmp_path / "s" / "r" / "throw-01"
    led.on_saved(td, 0, img)
    led.on_label(td, {"score": "T20", "contact_mm": {"x": 0.0, "y": 103.0}})
    assert json.loads((tmp_path / "bursts" / "s" / "r" / "throw-01" / "label.json").read_text())["score"] == "T20"


def test_a_failure_never_reaches_the_caller(tmp_path):
    led = BurstLedger(str(tmp_path / "b"))
    led.on_saved(tmp_path / "x", 0, object())            # not a picture at all
    led.on_label(tmp_path / "x", {"a": object()})        # not JSON


# ── through the real producer and the real writer ───────────────────────────────────────────
def test_a_throw_and_its_reference_keep_their_bursts(tmp_path, monkeypatch):
    from trainer import burst_ledger, monitor, throw_store
    monkeypatch.setattr(burst_ledger, "LEDGER", BurstLedger(str(tmp_path / "bursts")))
    ref = {c: monitor._median_of(c, [_jpeg(10 * c + i) for i in range(3)]) for c in (0, 1, 2)}
    cur = {c: monitor._median_of(c, [_jpeg(100 + 10 * c + i) for i in range(3)], [_jpeg(900 + c)]) for c in (0, 1, 2)}
    sess = throw_store.new_session(str(tmp_path / "data"), "1")
    rd = throw_store.new_round(sess, 1, ref)
    throw_store.save_throw(rd, 1, cur, {"x": 0.0, "y": 103.0}, 1, "reference", "1")
    out = tmp_path / "bursts" / "session-1" / "round-0001"
    assert burstkit.verify_dir(out / "reference") == {"0": "ok", "1": "ok", "2": "ok"}
    assert burstkit.verify_dir(out / "throw-01") == {"0": "ok", "1": "ok", "2": "ok"}
    assert len(list((out / "throw-01").glob("cam*-x0.jpg"))) == 3          # the extra post-land frame
    assert json.loads((out / "throw-01" / "label.json").read_text())["score"] == "T20"
    # the stored picture itself is what the fingerprint describes
    png = cv2.imread(str(rd / "throw-01" / "cam0.png"))
    assert burst_ledger.pixels_sha(png) == json.loads((out / "throw-01" / "burst.json").read_text())["0"]["median_sha256"]


def test_nothing_is_kept_when_the_switch_is_off(tmp_path):
    from trainer import burst_ledger, monitor, throw_store
    assert burst_ledger.LEDGER is None
    ref = {0: monitor._median_of(0, [_jpeg(i) for i in range(3)])}
    throw_store.new_round(throw_store.new_session(str(tmp_path / "data"), "1"), 1, ref)
    assert not (tmp_path / "data" / "debug").exists()
