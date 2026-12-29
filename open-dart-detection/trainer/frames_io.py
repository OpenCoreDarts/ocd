"""THE reader for a stored camera picture.

A throw or reference folder holds, per camera, one of two forms:

    legacy   cam<N>.webp | cam<N>.png          the rig's median picture, lossless
    jpeg3    cam<N>.burst.<0..2>.jpg           the camera's own three frames, oldest first, plus an
                                               entry in the folder's metadata:
             "frames": {"cam<N>": {"form": "jpeg3", "agg": "median3",
                                   "jpeg_sha256": [..3..], "median_sha256": "…"}}
             (label.json for a throw, frames.json for a reference)

Both read as the SAME array: the pixel-wise median of the three newest post-landing frames — the
picture the rig scored on (proved bit-identical on real throws).
No other file names a stored picture; trainer/tests/test_no_hardcoded_frame_names
keeps it that way.

Precedence — one rule for read_cam, cam_files and verify: THE ENTRY DECIDES. A camera with an entry
is its burst (a stray legacy file beside it is ignored; verify says "both"); a camera without one is
its legacy file. Never "whichever file exists": burst files without an entry are not a picture.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

import cv2
import numpy as np

from trainer.capture import median_burst

LEGACY_EXTS = ("webp", "png")        # .webp: central exports and the SD copy; .png: the rig's first save
BURST_N = 3
_META = ("label.json", "frames.json")


def legacy_name(cam, ext: str = "webp") -> str:
    return "cam%s.%s" % (cam, ext)


def burst_name(cam, k: int) -> str:
    return "cam%s.burst.%d.jpg" % (cam, k)


def flight_name(cam) -> str:
    """In-flight picture snapped at the motion peak, written beside the throw."""
    return "flight_cam%s.png" % cam


_PICTURE = re.compile(r"(?:flight_)?cam(\d+)\.")


def picture_cams(dirpath) -> list[int]:
    """The cameras a folder can hold pictures of: 0, 1 and 2, and every other one a file is named after."""
    try:
        names = os.listdir(dirpath)
    except OSError:
        names = []
    return sorted({0, 1, 2} | {int(m[1]) for m in map(_PICTURE.match, names) if m})


def picture_paths(dirpath) -> list:
    """Every camera image the board can write into a throw, reference or removed folder.

    Includes the legacy picture, a half-written burst, and the in-flight frames.
    The label and frames metadata are not pictures.
    """
    d = Path(dirpath)
    out = []
    for cam in picture_cams(d):
        for ext in LEGACY_EXTS:
            out.append(d / legacy_name(cam, ext))
        for k in range(BURST_N):
            out.append(d / burst_name(cam, k))
        out.append(d / flight_name(cam))
    return out


def entry(dirpath, cam) -> dict | None:
    """The camera's `frames` entry, or None (= legacy form)."""
    d = Path(dirpath)
    for name in _META:
        p = d / name
        if p.is_file():
            try:
                e = (json.loads(p.read_text()).get("frames") or {}).get("cam%s" % cam)
            except (ValueError, OSError, AttributeError):
                e = None
            if e:
                return e
    return None


def _legacy_path(d: Path, cam, order=LEGACY_EXTS) -> Path | None:
    for ext in order:
        p = d / legacy_name(cam, ext)
        if p.is_file():
            return p
    return None


FORM, AGG = "jpeg3", "median3"       # the only burst form and averaging this build reads


def _known(e: dict) -> bool:
    """An entry this build understands. Anything else is refused — never averaged on a guess: a
    future form or averaging read as median3 would be a silent train/serve mismatch."""
    return e.get("form") == FORM and e.get("agg") == AGG


def cam_files(dirpath, cam, prefer=LEGACY_EXTS) -> list:
    """The files that ARE this camera's picture (to copy or upload), in order; [] if incomplete or
    of an unknown form. `prefer`: which legacy extension wins when both exist (the uploader takes
    the rig's .png first)."""
    d = Path(dirpath)
    e = entry(d, cam)
    if e is None:
        p = _legacy_path(d, cam, prefer)
        return [p] if p else []
    if not _known(e):
        return []
    paths = [d / burst_name(cam, k) for k in range(BURST_N)]
    return paths if all(p.is_file() for p in paths) else []


def has_cam(dirpath, cam) -> bool:
    return bool(cam_files(dirpath, cam))


def read_cam_verified(dirpath, cam) -> tuple:
    """(picture | None, status) in ONE pass — each JPEG is read and decoded once.

    status: 'legacy' | 'ok' | 'both' (a stray legacy file beside a good burst) | 'mismatch' (a
    file's bytes or the recomputed median differ from the rig's fingerprints — the picture is still
    returned, the caller decides) | 'missing' | 'unknown' (an entry this build does not read)."""
    d = Path(dirpath)
    e = entry(d, cam)
    if e is None:
        p = _legacy_path(d, cam)
        return (cv2.imread(str(p)), "legacy") if p else (None, "missing")
    if not _known(e):
        return None, "unknown"
    paths = cam_files(d, cam)
    if not paths:
        return None, "missing"
    raws = [p.read_bytes() for p in paths]
    frames = [cv2.imdecode(np.frombuffer(r, np.uint8), cv2.IMREAD_COLOR) for r in raws]
    if any(f is None for f in frames):
        return None, "mismatch"
    img = median_burst(frames)
    shas = e.get("jpeg_sha256") or []
    ok = (len(shas) == len(raws)                      # a short or missing list is not a pass
          and all(hashlib.sha256(r).hexdigest() == s for r, s in zip(raws, shas))
          and hashlib.sha256(img.tobytes()).hexdigest() == e.get("median_sha256"))
    if not ok:
        return img, "mismatch"
    return img, ("both" if _legacy_path(d, cam) else "ok")


def read_cam(dirpath, cam):
    """The camera's picture as BGR uint8, or None. Decoded and averaged exactly as the rig does.
    Does not judge the fingerprints — use read_cam_verified where that matters (training)."""
    return read_cam_verified(dirpath, cam)[0]


def verify(dirpath, cam) -> str:
    """The status alone (see read_cam_verified) — the canary for a JPEG decoder that changed."""
    return read_cam_verified(dirpath, cam)[1]


# ── the decoder canary ───────────────────────────────────────────────────────────────────────
# With only JPEGs stored, the JPEG decoder is part of the data: a library update that changed
# decoding by one grey level would make EVERY burst fail its fingerprint at once. trainer/jpeg_canary/
# holds synthetic board JPEGs whose SOF0, 4:2:2 sampling, quantisation tables, Huffman tables and
# restart interval match the cameras' MJPEG, and, in expected.json, the sha256 of each file and of
# the pixels it must decode to. Checked in CI, at trainer start (logged, never blocking) and before
# every cache build. The folder is NOT under tests/: the deb build deletes every tests/ folder, and
# the rig runs this.
CANARY_DIR = Path(__file__).resolve().parent / "jpeg_canary"


def decoder_identity() -> str:
    """Which decoder this process uses: OpenCV's version and its JPEG library line."""
    jpeg = next((ln.strip() for ln in cv2.getBuildInformation().splitlines()
                 if ln.strip().startswith("JPEG:")), "JPEG: unknown")
    return "OpenCV %s, %s" % (cv2.__version__, " ".join(jpeg.split()))


def decoder_ok() -> tuple:
    """(True, 'n frames …') when this machine decodes the canary JPEGs to the recorded pixels;
    (False, why) otherwise — naming the decoder, so the message says what changed."""
    try:
        want = json.loads((CANARY_DIR / "expected.json").read_text())["frames"]
    except (OSError, ValueError, KeyError) as e:
        return False, "the decoder canary is missing or unreadable (%s)" % e
    off = []
    for name, w in sorted(want.items()):
        try:
            raw = (CANARY_DIR / name).read_bytes()
        except OSError:
            return False, "canary file missing: %s" % name
        if hashlib.sha256(raw).hexdigest() != w["file_sha256"]:
            return False, "canary file changed on disk: %s — the canary itself is damaged, not the decoder" % name
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if img is None or hashlib.sha256(img.tobytes()).hexdigest() != w["pixels_sha256"]:
            off.append(name)
    if off:
        return False, ("%d of %d canary JPEGs decode differently on this machine (%s) — every stored "
                       "camera burst would fail its fingerprint. Decoder: %s"
                       % (len(off), len(want), ", ".join(off), decoder_identity()))
    return True, "%d canary JPEGs decode as recorded (%s)" % (len(want), decoder_identity())


def log_canary(say=print) -> bool:
    """One line at trainer start. Never raises and never blocks the board: a rig with a changed
    decoder still plays — its JPEG-stored throws would be caught at the training build."""
    try:
        ok, detail = decoder_ok()
    except Exception as e:  # noqa: BLE001 — a start-up check must not stop the board
        ok, detail = False, "check failed: %s" % e
    say("[frames] decoder canary %s: %s" % ("ok" if ok else "FAILED", detail))
    return ok


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["canary"]:
        _ok, _detail = decoder_ok()
        print(("ok: " if _ok else "FAILED: ") + _detail)
        sys.exit(0 if _ok else 1)
    if sys.argv[1:] == ["canary", "--record"]:           # once, when the fixture is made
        _frames = {}
        for _p in sorted(CANARY_DIR.glob("*.jpg")):
            _raw = _p.read_bytes()
            _img = cv2.imdecode(np.frombuffer(_raw, np.uint8), cv2.IMREAD_COLOR)
            if _img is None:
                raise SystemExit("canary %s does not decode" % _p)
            _frames[_p.name] = {"file_sha256": hashlib.sha256(_raw).hexdigest(),
                                "pixels_sha256": hashlib.sha256(_img.tobytes()).hexdigest(),
                                "shape": list(_img.shape)}
        (CANARY_DIR / "expected.json").write_text(json.dumps(
            {"about": "Synthetic board JPEGs with the cameras' SOF0, 4:2:2 sampling, quantisation "
                      "tables, Huffman tables and no restart interval, and the pixels they must "
                      "decode to. Recorded with: " + decoder_identity(), "frames": _frames}, indent=1) + "\n")
        print("recorded %d frames" % len(_frames))
        sys.exit(0)
    print("usage: python3 -m trainer.frames_io canary")
    sys.exit(2)
