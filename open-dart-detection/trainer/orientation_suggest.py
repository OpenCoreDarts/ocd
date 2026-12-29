"""Where is the 20 after a calibration? The board's own suggestion, before the player confirms it. No internet needed.

Two things say so, and they know nothing of each other: the numbers printed around the board
(calibration.number_ring), and the last calibration a player confirmed, for a camera that still hangs where it hung
then. When they agree there is little left to check. When they differ, the numbers count, because they are what the
camera sees now, and the page says that something changed. A camera neither knows about gets no suggestion.
"""
from __future__ import annotations

import json
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from trainer.calib_attempt import cal_path


def _confirmed_root(cal_root) -> str:
    return str(cal_root).rstrip("/") + ".confirmed"


def _read(root, cam: int) -> Optional[dict]:
    try:
        with open(cal_path(root, cam)) as f:
            cal = json.load(f)
    except (OSError, ValueError):
        return None
    return cal if isinstance(cal, dict) else None


def keep_confirmed(cal_root, cams) -> None:
    """Before a new calibration takes its place: put aside what the player confirmed. Two calibrations in a row leave
    it as it was, the one in between was never confirmed."""
    for cam in cams:
        cal = _read(cal_root, cam)
        if cal is None or (cal.get("orientation") or {}).get("source") != "confirmed":
            continue
        path = cal_path(_confirmed_root(cal_root), cam)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        shutil.copyfile(cal_path(cal_root, cam), path)


def suggest(frames: dict, cal_root, cams) -> dict:
    """{camera: {"k", "from": "both" | "numbers" | "before", "sure"}}, plus "before" (its k) where the two differ."""
    def one(cam):
        now = _read(cal_root, cam)
        return cam, _suggest_one(frames.get(cam), now, _read(_confirmed_root(cal_root), cam)) if now else None
    with ThreadPoolExecutor(max(1, len(cams))) as pool:
        return {cam: s for cam, s in pool.map(one, cams) if s}


def _suggest_one(frame, now: dict, earlier: Optional[dict]) -> Optional[dict]:
    from calibration.frames import undistort_spec
    from calibration.number_ring import read_turn
    from calibration.orientation import turn_as_before
    from calibration.undistort import undistort_image
    before = turn_as_before(earlier, now)
    read = None
    if frame is not None:
        read = read_turn(undistort_image(frame, undistort_spec(now, 0)), now["homography"])
    if read is not None and read.k == before:
        return {"k": read.k, "from": "both", "sure": True}
    if read is not None and read.sure:
        if before is None:
            return {"k": read.k, "from": "numbers", "sure": True}
        return {"k": read.k, "from": "numbers", "sure": False, "before": before}
    return None if before is None else {"k": before, "from": "before", "sure": False}
