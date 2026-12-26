"""One reader for stored pictures: a camera's picture in a throw or
reference folder is either a legacy file (cam<N>.webp|png) or its three camera JPEGs
(cam<N>.burst.<k>.jpg) with a `frames` entry — and reads as the same array either way."""
import hashlib
import json

import cv2
import numpy as np
import pytest

from trainer import frames_io
from trainer.capture import median_burst


def _jpegs(seed, n=3, shape=(72, 128, 3)):
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(n):
        img = np.clip(np.full(shape, 100, np.int16) + rng.normal(0, 8, shape), 0, 255).astype(np.uint8)
        ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
        assert ok
        out.append(buf.tobytes())
    return out


def _median(jpegs):
    return median_burst([cv2.imdecode(np.frombuffer(j, np.uint8), cv2.IMREAD_COLOR) for j in jpegs])


def _burst(d, cam, jpegs, meta_file="label.json"):
    d.mkdir(parents=True, exist_ok=True)
    for k, j in enumerate(jpegs):
        (d / ("cam%d.burst.%d.jpg" % (cam, k))).write_bytes(j)
    p = d / meta_file
    meta = json.loads(p.read_text()) if p.exists() else {}
    meta.setdefault("frames", {})["cam%d" % cam] = {
        "form": "jpeg3", "agg": "median3", "jpeg_sha256": [hashlib.sha256(j).hexdigest() for j in jpegs],
        "median_sha256": hashlib.sha256(_median(jpegs).tobytes()).hexdigest()}
    p.write_text(json.dumps(meta))


def _legacy(d, cam, img, ext="webp"):
    d.mkdir(parents=True, exist_ok=True)
    params = [cv2.IMWRITE_WEBP_QUALITY, 101] if ext == "webp" else []
    assert cv2.imwrite(str(d / ("cam%d.%s" % (cam, ext))), img, params)


def test_a_legacy_picture_reads_as_before(tmp_path):
    img = _median(_jpegs(1))
    for ext in ("webp", "png"):
        d = tmp_path / ext
        _legacy(d, 0, img, ext)
        assert np.array_equal(frames_io.read_cam(d, 0), img)
        assert frames_io.has_cam(d, 0) and frames_io.verify(d, 0) == "legacy"
        assert [p.name for p in frames_io.cam_files(d, 0)] == ["cam0.%s" % ext]
    assert frames_io.read_cam(tmp_path / "webp", 1) is None and not frames_io.has_cam(tmp_path / "webp", 1)
    assert frames_io.verify(tmp_path / "webp", 1) == "missing"


def test_a_burst_reads_as_the_median_the_rig_computed(tmp_path):
    js = _jpegs(2)
    _burst(tmp_path, 1, js)
    assert np.array_equal(frames_io.read_cam(tmp_path, 1), _median(js))
    assert frames_io.verify(tmp_path, 1) == "ok"
    assert [p.name for p in frames_io.cam_files(tmp_path, 1)] == ["cam1.burst.%d.jpg" % k for k in range(3)]


def test_a_mixed_throw_reads_each_camera_in_its_own_form(tmp_path):
    js = _jpegs(3)
    pic = _median(_jpegs(4))
    _burst(tmp_path, 0, js)
    _legacy(tmp_path, 1, pic, "png")
    assert np.array_equal(frames_io.read_cam(tmp_path, 0), _median(js))
    assert np.array_equal(frames_io.read_cam(tmp_path, 1), pic)
    assert (frames_io.verify(tmp_path, 0), frames_io.verify(tmp_path, 1)) == ("ok", "legacy")


def test_a_reference_as_picture_and_a_throw_as_burst(tmp_path):
    ref_img, js = _median(_jpegs(5)), _jpegs(6)
    _legacy(tmp_path / "reference", 0, ref_img)
    _burst(tmp_path / "throw-01", 0, js)
    assert np.array_equal(frames_io.read_cam(tmp_path / "reference", 0), ref_img)
    assert np.array_equal(frames_io.read_cam(tmp_path / "throw-01", 0), _median(js))


def test_a_reference_keeps_its_entry_in_frames_json(tmp_path):
    js = _jpegs(7)
    _burst(tmp_path / "reference", 2, js, meta_file="frames.json")
    assert np.array_equal(frames_io.read_cam(tmp_path / "reference", 2), _median(js))
    assert frames_io.verify(tmp_path / "reference", 2) == "ok"


def test_verify_flags_a_changed_frame_and_a_missing_one(tmp_path):
    js = _jpegs(8)
    _burst(tmp_path / "a", 0, js)
    (tmp_path / "a" / "cam0.burst.1.jpg").write_bytes(_jpegs(99, n=1)[0])
    assert frames_io.verify(tmp_path / "a", 0) == "mismatch"
    _burst(tmp_path / "b", 0, js)
    (tmp_path / "b" / "cam0.burst.2.jpg").unlink()
    assert frames_io.verify(tmp_path / "b", 0) == "missing" and frames_io.read_cam(tmp_path / "b", 0) is None
    assert not frames_io.has_cam(tmp_path / "b", 0)


def test_the_entry_decides_when_both_forms_are_present(tmp_path):
    js = _jpegs(9)
    _burst(tmp_path, 0, js)
    _legacy(tmp_path, 0, _median(_jpegs(10)), "png")            # a stray legacy file beside the burst
    assert np.array_equal(frames_io.read_cam(tmp_path, 0), _median(js))
    assert frames_io.verify(tmp_path, 0) == "both"
    assert all(".burst." in p.name for p in frames_io.cam_files(tmp_path, 0))


def test_burst_files_without_an_entry_are_not_a_picture(tmp_path):
    for k, j in enumerate(_jpegs(11)):
        (tmp_path / ("cam0.burst.%d.jpg" % k)).write_bytes(j)
    assert frames_io.read_cam(tmp_path, 0) is None                # no entry: never "whichever file exists"


@pytest.mark.parametrize("name,cam", [("cam0.webp", 0), ("cam2.png", 2), ("cam1.burst.0.jpg", 1)])
def test_names_come_from_one_place(name, cam):
    assert name in (frames_io.legacy_name(cam, "webp"), frames_io.legacy_name(cam, "png"), frames_io.burst_name(cam, 0))


def test_the_uploader_sends_a_burst_cameras_picture_and_never_drops_a_camera(tmp_path):
    """Until a central takes the JPEGs themselves, a burst camera uploads the picture
    its frames make — bit-identical to what the rig scored on."""
    from trainer.central_client import _read_throw_files
    js, pic = _jpegs(20), _median(_jpegs(21))
    _burst(tmp_path, 0, js)
    _legacy(tmp_path, 1, pic, "png")
    _legacy(tmp_path, 2, pic, "webp")
    files = {name: (data, mime) for _f, (name, data, mime) in _read_throw_files(str(tmp_path))}
    assert sorted(files) == ["cam0.median", "cam1.median", "cam2.median"]
    sent = cv2.imdecode(np.frombuffer(files["cam0.median"][0], np.uint8), cv2.IMREAD_COLOR)
    assert sent is not None and np.array_equal(sent, _median(js)) and files["cam0.median"][1] == "image/png"
    assert files["cam2.median"][1] == "image/webp"


# ── hardening ──────────────────────────────────────────────────
def _set_entry(d, cam, **over):
    p = d / "label.json"
    meta = json.loads(p.read_text())
    meta["frames"]["cam%d" % cam].update(over)
    p.write_text(json.dumps(meta))


def test_a_short_or_missing_hash_list_is_a_mismatch_not_a_pass(tmp_path):
    for i, shas in enumerate(([], ["0" * 64], None)):
        d = tmp_path / str(i)
        _burst(d, 0, _jpegs(30 + i))
        full = json.loads((d / "label.json").read_text())["frames"]["cam0"]["jpeg_sha256"]
        _set_entry(d, 0, jpeg_sha256=(full[:1] if shas == ["0" * 64] else shas))
        assert frames_io.verify(d, 0) == "mismatch", shas


@pytest.mark.parametrize("over", [{"form": "jpeg5"}, {"agg": "mean3"}, {"form": None}])
def test_an_unknown_form_or_averaging_is_refused_not_guessed(tmp_path, over):
    _burst(tmp_path, 0, _jpegs(40))
    _set_entry(tmp_path, 0, **over)
    assert frames_io.read_cam(tmp_path, 0) is None
    assert frames_io.verify(tmp_path, 0) == "unknown" and not frames_io.has_cam(tmp_path, 0)


def test_one_pass_gives_the_picture_and_its_verdict(tmp_path, monkeypatch):
    js = _jpegs(50)
    _burst(tmp_path, 0, js)
    want = _median(js)                                       # before the counter is in place
    calls = []
    real = cv2.imdecode
    monkeypatch.setattr(cv2, "imdecode", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    img, status = frames_io.read_cam_verified(tmp_path, 0)
    assert len(calls) == 3                                   # each JPEG decoded once, not twice
    assert status == "ok" and np.array_equal(img, want)
    _legacy(tmp_path / "old", 1, _median(js), "png")
    img, status = frames_io.read_cam_verified(tmp_path / "old", 1)
    assert status == "legacy" and img is not None
    assert frames_io.read_cam_verified(tmp_path / "old", 2) == (None, "missing")
