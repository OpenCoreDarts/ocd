"""One press on Calibrate: what is wrong with a picture, which cameras are done already, and how a good result goes live.

An attempt is solved into a private folder. Only an accepted one reaches the live calibration, whole: every file is
written beside its place first, then all of them are put in place.

A camera that passed in an attempt another camera failed is remembered (in memory, until a calibration is accepted). On
the next press every camera is solved again and a fresh good result always wins. Where the fresh one does not pass, the
earlier result counts if the picture shows the camera and the board are still where they were.
"""
from __future__ import annotations

import json
import os
from typing import NamedTuple, Optional

import numpy as np

from trainer import params


# ---- the picture ------------------------------------------------------------------------------------

def grey(bgr) -> np.ndarray:
    import cv2
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)


def picture_facts(bgr) -> dict:
    """Brightness and sharpness of the middle of the picture, where the board is."""
    import cv2
    g = grey(bgr)
    h, w = g.shape
    c = g[h // 8:h * 7 // 8, w // 6:w * 5 // 6].astype(np.float32)

    def edges(img):
        return np.hypot(cv2.Sobel(img, cv2.CV_32F, 1, 0), cv2.Sobel(img, cv2.CV_32F, 0, 1))
    m = edges(c)
    strongest = m >= np.percentile(m, 98)
    total = float(m[strongest].sum())
    # Blurring once more takes most of a sharp edge away and little of a blurred one.
    left = float(edges(cv2.GaussianBlur(c, (0, 0), 2.0))[strongest].sum()) / total if total else 0.0
    return {"bright": round(float(np.percentile(c, 95)), 1),
            "washed_out_pct": round(float((c >= 250).mean() * 100), 1),
            "blur": round(left, 3)}


def picture_hint(facts: dict) -> Optional[str]:
    """"dark", "bright" or "blurred" when the picture clearly is, else None: a guess would send the player to the
    wrong screw. Read for a camera that failed only; a camera that fits needs no advice."""
    if facts["bright"] < params.CAL_HINT_DARK:
        return "dark"
    if facts["washed_out_pct"] > params.CAL_HINT_WASHED_OUT_PCT:
        return "bright"
    if facts["blur"] > params.CAL_HINT_BLUR:
        return "blurred"
    return None


def unmoved(before, now, H) -> bool:
    """Do two grey pictures of one camera show the board in the same place, to a pixel? H: picture -> board mm.

    Compared in five windows (the bull and four places on the treble ring), so a turn or a tilt shows as well as a
    shift; on edges, so a change of light does not. Anything that cannot be compared has moved."""
    import cv2
    size = 192
    if before is None or now is None or before.shape != now.shape or min(before.shape) < size:
        return False
    h, w = before.shape
    at = np.array([[0, 0, 1], [107, 0, 1], [-107, 0, 1], [0, 107, 1], [0, -107, 1]], float)
    try:
        px = at @ np.linalg.inv(np.asarray(H, float).reshape(3, 3)).T
    except np.linalg.LinAlgError:
        return False
    px = px[:, :2] / px[:, 2:]
    if not np.isfinite(px).all():
        return False

    def edges(g):
        g = cv2.GaussianBlur(g.astype(np.float32), (0, 0), 1.5)
        return cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1))
    window = cv2.createHanningWindow((size, size), cv2.CV_32F)
    for x, y in px:
        x0 = int(np.clip(x - size / 2, 0, w - size))
        y0 = int(np.clip(y - size / 2, 0, h - size))
        cut = np.s_[y0:y0 + size, x0:x0 + size]
        (dx, dy), match = cv2.phaseCorrelate(edges(before[cut]), edges(now[cut]), window)
        if not np.hypot(dx, dy) < params.CAL_KEEP_MOVED_PX or not match > params.CAL_KEEP_MATCH:
            return False
    return True


# ---- cameras that are done --------------------------------------------------------------------------

class Done(NamedTuple):
    """A camera's result that passed every check, with the picture it was measured in."""
    calibration: str        # the text of its calibration.json
    report: dict
    picture: np.ndarray     # grey

    @property
    def H(self) -> np.ndarray:
        return np.asarray(json.loads(self.calibration)["homography"], float).reshape(3, 3)


def cal_path(root, cam: int) -> str:
    return os.path.join(root, "cam%d" % cam, "calibration.json")


def remember(work: str, cam: int, report: dict, frame) -> Optional[Done]:
    """This attempt's result of a camera that passed, for the next press."""
    try:
        with open(cal_path(work, cam)) as f:
            done = Done(f.read(), dict(report), grey(frame))
        done.H                       # a result without a usable homography cannot be compared later
        return done
    except (OSError, ValueError, KeyError, TypeError):
        return None


# ---- going live -------------------------------------------------------------------------------------

def write_beside(path: str, data: str) -> str:
    """Write `data` to a hidden file next to `path`, on the disk for good. Returns its name for os.replace. An
    existing file's mode is kept. Leaves nothing behind when it fails."""
    tmp = os.path.join(os.path.dirname(path), ".%s.%d.tmp" % (os.path.basename(path), os.getpid()))
    try:
        mode = os.stat(path).st_mode & 0o777
    except FileNotFoundError:
        mode = None
    try:
        with open(tmp, "w") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if mode is not None:
            os.chmod(tmp, mode)
    except BaseException:
        _remove(tmp)
        raise
    return tmp


def install(work: str, root: str, cams) -> None:
    """Put an accepted attempt in place: all cameras, or none of them. A camera without a result raises."""
    ready = []
    try:
        for cam in cams:
            with open(cal_path(work, cam)) as f:
                data = f.read()
            path = cal_path(root, cam)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            ready.append((write_beside(path, data), path))
        for tmp, path in ready:
            os.replace(tmp, path)
    except BaseException:
        for tmp, _ in ready:
            _remove(tmp)
        raise


def _remove(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass
