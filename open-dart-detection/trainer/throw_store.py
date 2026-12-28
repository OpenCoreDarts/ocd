"""Filesystem writer for the round-grouped throw tree the trainer (and the labeling tool) records
into. Moved here from labeling/storage.py."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

import cv2

from calibration.board_geometry import score_parts
from trainer import burst_ledger, frames_io, params

# PNG level 3 — lossless, like the WebP it replaced, but 8.7x cheaper to encode on the Pi
# (82ms vs 711ms per 720p frame, measured). Legal ONLY because central re-encodes
# every upload to lossless WebP (dataset app/ingest.py sniffs bytes, ignores extension), so the
# stored dataset stays byte-for-byte what it was; the rig just stops paying 1.9s of CPU per
# throw for compression that central redoes anyway. If this ever goes lossy, it is a TRAINING
# DATA change and needs the denoise/lossy A/B machinery, not an edit here.
_IMG_EXT = ".png"
_IMG_PARAMS = [cv2.IMWRITE_PNG_COMPRESSION, 3]


class StageWriteError(RuntimeError):
    """A frame could not be written. cv2.imwrite only returns False, so the message carries what it
    cannot: how full the target filesystem is — a full ramdisk read as "could not start (camera?)"
    on the tablet (500 queued throws' frames filled /dev/shm)."""


def _imwrite(path: Path, img) -> None:
    # cv2.imwrite returns False (does NOT raise) on failure — surface it so a
    # bad write can't silently produce a corrupt dataset entry on the Pi.
    if cv2.imwrite(str(path), img, _IMG_PARAMS):
        return
    try:
        du = shutil.disk_usage(path.parent)
        room = "%.0f MB free of %.0f MB" % (du.free / 1e6, du.total / 1e6)
    except OSError:
        room = "free space unknown"
    raise StageWriteError("could not save a camera frame to %s (%s) — the rig's frame storage is "
                          "probably full" % (path.parent, room))


def _burst_of(img):
    """The three original camera JPEGs (bytes, oldest first) this exact picture was made from, or
    None: a camera that hands over pixels, a burst of another size, a copy, a test frame."""
    e = burst_ledger.lookup(img)
    if e is None:
        return None
    _cam, used, _extra, raw = e
    if not raw or len(used) != frames_io.BURST_N:
        return None
    try:
        return [f.tobytes() if hasattr(f, "tobytes") else bytes(f) for f in used]
    except Exception:  # noqa: BLE001
        return None


def _write_cams(dest: Path, frames: dict) -> dict:
    """Write every camera's picture. Returns the `frames` entries of the cameras stored as their
    JPEG burst ({} on a "picture" rig) — the caller puts them in the folder's metadata, and until it
    does the burst files are not a picture (trainer.frames_io: the entry decides).

    Decided PER CAMERA, per picture (DT_FRAME_STORE=jpeg3): the camera's own three JPEGs when this
    exact array came from them, otherwise the picture as always. Fail closed toward the old form."""
    dest.mkdir(parents=True, exist_ok=True)
    led = burst_ledger.LEDGER                    # test-kit capture (DT_BURST_KEEP), None = off
    jpeg3 = params.FRAME_STORE == "jpeg3"
    entries = {}
    for cam, img in frames.items():
        burst = _burst_of(img) if jpeg3 else None
        if burst is not None:
            for k, data in enumerate(burst):
                _write_bytes(dest / frames_io.burst_name(cam, k), data)
            entries["cam%s" % cam] = {
                "form": frames_io.FORM, "agg": frames_io.AGG,
                "jpeg_sha256": [hashlib.sha256(b).hexdigest() for b in burst],
                "median_sha256": hashlib.sha256(img.tobytes()).hexdigest()}
        else:
            _imwrite(dest / frames_io.legacy_name(cam, _IMG_EXT.lstrip(".")), img)
        if led is not None:
            led.on_saved(dest, cam, img)
    return entries


def _write_bytes(path: Path, data: bytes) -> None:
    try:
        path.write_bytes(data)
    except OSError as e:
        raise StageWriteError("could not save a camera frame to %s (%s) — the rig's frame storage is "
                              "probably full" % (path.parent, e)) from e


def new_session(out_dir: str, ts: str) -> Path:
    sess = Path(out_dir) / f"session-{ts}"
    sess.mkdir(parents=True, exist_ok=True)
    (sess / "session.json").write_text(json.dumps(
        {"session_ts": ts, "started_ts": ts, "rounds": 0, "throws": 0}, indent=2))
    return sess


def new_round(session_dir: Path, round_idx: int, frames: dict) -> Path:
    rd = session_dir / f"round-{round_idx:04d}"
    ref = rd / "reference"
    entries = _write_cams(ref, frames)
    if entries:
        # A reference has no label.json and counts as saved the moment it is queued, so its entry
        # must be complete — and atomic — before this returns.
        tmp = ref / "frames.json.tmp"
        tmp.write_text(json.dumps({"frames": entries}, indent=1))
        os.replace(tmp, ref / "frames.json")
    # The moved-camera check (0.11.45): every round-opening path comes through here, so the round's
    # empty-board reference reaches the checker once. It only enqueues — the work is low priority.
    from trainer import camera_fit
    camera_fit.on_round(rd, frames)
    return rd


def retake_reference(round_dir: Path, frames: dict) -> Path:
    """Replace a round's stored reference with `frames` (trainer/pipeline/round_ref.py: the board read
    empty after a round opened on frames that did not). The first reference is KEPT as
    `reference.first` (never uploaded: only `reference` is). The new one is written complete,
    frames.json included, before it takes the name."""
    rd = Path(round_dir)
    new, ref, first = rd / "reference.retake", rd / "reference", rd / "reference.first"
    from trainer.photo_pref import kept_here, pictures_left
    # A marked round keeps a reference a queued job still names, and writes no new pictures.
    if kept_here(rd) and pictures_left(ref):
        return ref
    if new.exists():
        shutil.rmtree(new)
    if kept_here(rd):
        new.mkdir(parents=True, exist_ok=True)
        entries = {}
    else:
        entries = _write_cams(new, frames)
    if entries:
        (new / "frames.json").write_text(json.dumps({"frames": entries}, indent=1))
    if ref.exists():
        if first.exists():
            shutil.rmtree(ref)            # a second retake: the FIRST reference is the one kept
        else:
            ref.rename(first)
    new.rename(ref)
    return ref


def open_round(session_dir: Path, round_idx: int, frames: dict, relieve=None) -> Path:
    """new_round for a round opened MID-GAME: it always returns round `round_idx`'s own folder.

    When the reference could not be written (a full ramdisk), callers used to stay on the PREVIOUS
    round's folder while round_idx moved on, so the next visit's darts overwrote that round's frames
    under new capture ids — central got one dart's picture with another dart's label.
    Now: free space (`relieve`) and retry once; if the reference still cannot be saved,
    the round opens without one (its upload is set aside as frames_gone) and a half-written
    reference is renamed reference.partial — kept, never uploaded as a baseline."""
    try:
        return new_round(session_dir, round_idx, frames)
    except StageWriteError:
        if relieve is not None:
            relieve()
    try:
        return new_round(session_dir, round_idx, frames)
    except StageWriteError as e:
        rd = session_dir / f"round-{round_idx:04d}"
        ref = rd / "reference"
        if ref.exists():
            ref.rename(rd / "reference.partial")
        rd.mkdir(parents=True, exist_ok=True)
        print("[trainer] ⚠ round %d opened WITHOUT its empty-board reference: %s" % (round_idx, e),
              flush=True)
        return rd


def save_throw(round_dir: Path, throw_idx: int, frames: dict, contact_mm: dict | None,
               dart_index: int, prev_frame: str, ts: str,
               overflow: bool = False, extra: dict | None = None,
               pictures: bool = True) -> tuple[Path, dict]:
    td = round_dir / f"throw-{throw_idx:02d}"
    td.mkdir(parents=True, exist_ok=True)
    if pictures:
        entries = _write_cams(td, frames)
    else:
        # A queued job may still own the bursts of an earlier save here. Without their entry in the
        # label the uploader does not see them as pictures.
        kept = {c: frames_io.entry(td, c) for c in sorted(frames) if frames_io.cam_files(td, c)}
        entries = {f"cam{c}": e for c, e in kept.items() if e}
    if contact_mm is None:      # bounce: a real dart with NO resting position (extra carries bounce)
        score, sector, ring = "MISS", None, "miss"
    else:
        score, sector, ring = score_parts(contact_mm["x"], contact_mm["y"])
    h, w = next(iter(frames.values())).shape[:2]
    label = {
        "contact_mm": contact_mm,
        "score": score, "sector": sector, "ring": ring,
        "round": int(round_dir.name.split("-")[1]),
        "dart_index": dart_index,
        "prev_frame": prev_frame,
        "cameras": [f"cam{c}" for c in sorted(frames)],
        "resolution": f"{w}x{h}",
        "captured_ts": str(ts),
        "overflow": overflow,
    }
    if extra:
        label.update(extra)
    if entries:
        label["frames"] = entries          # which cameras are stored as their JPEG burst (frames_io)
    # Written LAST and atomically: label.json existing is the uploader's "fully saved" signal, and a
    # half-written one would read as "no frames entry" — the burst taken for a legacy picture.
    tmp = td / "label.json.tmp"
    tmp.write_text(json.dumps(label, indent=2))
    os.replace(tmp, td / "label.json")
    if burst_ledger.LEDGER is not None:
        burst_ledger.LEDGER.on_label(td, label)
    return td, label


def save_flight(throw_dir: Path, frames: dict) -> None:
    """In-flight frames snapped at the motion PEAK just before settle — collected now so a
    future model can use a temporal/motion channel. Training's globs read
    only cam{N}.webp, so these are inert until explicitly used."""
    throw_dir.mkdir(parents=True, exist_ok=True)
    for cam, img in frames.items():
        if img is None:
            continue
        _imwrite(throw_dir / frames_io.flight_name(cam), img)
