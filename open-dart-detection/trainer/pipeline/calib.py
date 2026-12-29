"""Calibration helpers: where this rig's calibration lives, the orientation guard, and
"do I need to recalibrate?" (drift) — pure functions of a cal root, live frames, and params.

Do not default `cal_root` to `model.data.CAL` — that is the repo pin / the
deb's read-only bundle. Writes go to `out_dir/calibration` or an explicit
`--calibrate-out-root`.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

from calibration.frames import DEFAULT_CAMS, has_calibration
from trainer import params


def cal_root(calibrate_out_root, out_dir) -> str:
    if calibrate_out_root:
        return str(calibrate_out_root)
    return os.path.join(out_dir, "calibration")


def has_live_calibration(root: str, cams=DEFAULT_CAMS) -> bool:
    return has_calibration(root, cams)


def orientation_unconfirmed(root: str, cams=DEFAULT_CAMS) -> list:
    """Cameras whose orientation is not human-confirmed.

    `/calibrate` re-solves and overwrites calibration.json with an AUTO-detected
    orientation (no `source`), so composed() silently falls back to the stale
    global OFF table — on this rig that is 1-2 whole sectors off. The autodetect
    cannot be trusted to read a rotated number ring; a human must confirm.
    """
    bad = []
    for n in cams:
        p = os.path.join(root, f"cam{n}/calibration.json")
        if not os.path.exists(p):
            continue
        try:
            with open(p) as f:
                ori = (json.load(f).get("orientation") or {})
            if ori.get("source") != "confirmed" or ori.get("k") is None:
                bad.append(n)
        except Exception:
            bad.append(n)
    return bad


def enough_wires(wires: int, rings_gate, wire_colors) -> bool:
    """The wire rule with this board's limits: for going live, for the live view and for judging drift."""
    from calibration.wire_color_check import enough_wires as rule
    return rule(wires, rings_gate, wire_colors, min_wires=params._CAL_MIN_WIRES,
                min_confirmed=params._CAL_MIN_WIRES_CONFIRMED, confirm_flips=params._CAL_CONFIRM_FLIPS)


def drift_from_frames(root: str, frames: dict, cams, calibration_id,
                      now: float | None = None) -> dict:
    """Compare a fresh throwaway solve against the live calibration.

    Never writes into `root`. A poor fit is INCONCLUSIVE, not drift.
    """
    from calibration.autocalibrate import calibrate_camera_from_image
    from calibration.frames import drift_deg
    import cv2

    if not has_live_calibration(root, cams):
        return {"ok": False, "reason": "no calibration on this rig yet — run /calibrate first"}
    per_cam, reproj = {}, {}
    with tempfile.TemporaryDirectory() as tmp:
        for cam in cams:
            f = frames.get(cam)
            if f is None:
                return {"ok": False, "reason": f"cam{cam}: no frames"}
            try:
                res = calibrate_camera_from_image(cv2.cvtColor(f, cv2.COLOR_BGR2RGB), cam,
                                                  out_root=Path(tmp))
            except Exception as e:
                return {"ok": False, "reason": f"cam{cam}: fit failed ({e}) — board not empty?"}
            if (not enough_wires(res["wires"]["n_detected"], res.get("rings_gate"), res.get("wire_colors"))
                    or res["wires"].get("n_interpolated", 0) > params._CAL_MAX_INTERP
                    or res["reproj_error_mm"] > params._CAL_MAX_REPROJ_MM):
                return {"ok": False, "reason": (
                    f"cam{cam}: fit too poor to judge (reproj {res['reproj_error_mm']:.1f}mm, "
                    f"{res['wires']['n_detected']} wires, "
                    f"{res['wires'].get('n_interpolated', 0)} interpolated) — "
                    "board not empty or bad light")}
            # drift_deg (raw geometry, sector-modulo) — NOT relative_rotation_deg: a
            # fresh solve's auto-detected orientation differs from the human-confirmed
            # one, so comparing composed frames reports a bogus 18°/36° on a healthy rig.
            per_cam[str(cam)] = round(drift_deg(tmp, root, cam), 2)
            reproj[str(cam)] = round(res["reproj_error_mm"], 1)

    max_deg = max(abs(v) for v in per_cam.values()) if per_cam else 0.0
    return {"ok": True, "checked_ts": time.time() if now is None else now,
            "calibration_id": calibration_id,
            "per_cam_deg": per_cam, "max_deg": round(max_deg, 2),
            "reproj_mm": reproj, "warn_deg": params._DRIFT_WARN_DEG,
            "needs_recalibration": max_deg > params._DRIFT_WARN_DEG}
