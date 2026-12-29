"""Named board landmarks + calibration verify.

Calibrate already finds bull and wire∩ring anchors, then throws the pixels away
after fitting H. This module:

1. **Persists** those image points on write (`anchors` in calibration.json).
2. **Scores** detections (or saved anchors) through the composed H against the
   rigid board model — bull at (0,0), double-outer wires at r=170 on BOUNDARY_DEG.
3. **Cross-camera**: same named model point mapped from each cam's detections
   (matched by angle) should agree in board mm.

This is stronger than "overlay looks fine" and cheaper than a stuck-dart battery.
It is still not external physics truth (re-detect can share the solve's failure
mode) — it is multi-cam consistency + holdout re-detect vs the shipped H.

Board frame: x-right y-up, 20 at +90°, wires on BOUNDARY_DEG (between sectors).
"""
from __future__ import annotations

import math
import os
from typing import Any

import numpy as np

from calibration.board_model import (
    DOUBLE_OUTER_MM,
    SECTOR_ORDER,
    TRIPLE_OUTER_MM,
)
from calibration.homography import BOUNDARY_DEG

ANCHORS_SCHEMA = 1

# Verdict thresholds (board mm). Soft on purpose — OV9732 + board-only H is not
# sub-mm; sector-scale (~30 mm at treble) is the failure we must catch.
BULL_OK_MM = 5.0
RADIAL_OK_MM = 6.0          # |r - ring_radius|
CROSS_CAM_OK_MM = 8.0       # spread of one landmark across cams
ANGULAR_OK_DEG = 4.0        # wire angle vs nearest BOUNDARY after H


def named_landmarks() -> list[dict[str, Any]]:
    """Canonical board-mm points we can name once orientation is fixed.

    Wire i (BOUNDARY_DEG[i]) sits between SECTOR_ORDER[i] and SECTOR_ORDER[(i+1)%20].
    """
    out: list[dict[str, Any]] = [
        {"name": "bull", "x_mm": 0.0, "y_mm": 0.0, "kind": "bull", "r_mm": 0.0},
    ]
    for i, deg in enumerate(BOUNDARY_DEG):
        a = math.radians(deg)
        left, right = SECTOR_ORDER[i], SECTOR_ORDER[(i + 1) % 20]
        # Double-outer wire junction (the classic "T20 meets S1" family of points).
        out.append({
            "name": "D-wire %s/%s" % (left, right),
            "x_mm": DOUBLE_OUTER_MM * math.cos(a),
            "y_mm": DOUBLE_OUTER_MM * math.sin(a),
            "kind": "double_wire",
            "r_mm": DOUBLE_OUTER_MM,
            "boundary_deg": float(deg),
            "sectors": [left, right],
            "wire_index": i,
        })
        out.append({
            "name": "T-wire %s/%s" % (left, right),
            "x_mm": TRIPLE_OUTER_MM * math.cos(a),
            "y_mm": TRIPLE_OUTER_MM * math.sin(a),
            "kind": "triple_wire",
            "r_mm": TRIPLE_OUTER_MM,
            "boundary_deg": float(deg),
            "sectors": [left, right],
            "wire_index": i,
        })
    return out


def pixel_to_board(H: np.ndarray, u: float, v: float) -> tuple[float, float]:
    """H is pixel→board-mm (composed)."""
    p = np.asarray(H, float).reshape(3, 3) @ np.array([float(u), float(v), 1.0])
    return float(p[0] / p[2]), float(p[1] / p[2])


def board_to_pixel(H: np.ndarray, x: float, y: float) -> tuple[float, float]:
    G = np.linalg.inv(np.asarray(H, float).reshape(3, 3))
    p = G @ np.array([float(x), float(y), 1.0])
    return float(p[0] / p[2]), float(p[1] / p[2])


def _jsonable_pt(pt) -> list[float]:
    return [round(float(pt[0]), 3), round(float(pt[1]), 3)]


def anchors_from_blueprint(bp: dict[str, Any]) -> dict[str, Any] | None:
    """Build the serialisable anchors block from an align_blueprint() result."""
    if not bp or not bp.get("ok"):
        return None
    bull = bp.get("bull")
    if bull is None:
        return None
    # Rebuild double/triple pixels from the same path the solve used when present
    # on the return dict; else leave empty (older callers).
    dbl = bp.get("double_px")
    tri = bp.get("triple_px")
    wire_angles = bp.get("wire_angles_rad")
    if dbl is None and bp.get("double_ellipse") is not None and wire_angles:
        from calibration.align_blueprint import _anchors_from_wires_and_ellipses
        te = bp.get("triple_ellipse")
        de = bp.get("double_ellipse")
        if te is not None and de is not None:
            tri_a, dbl_a = _anchors_from_wires_and_ellipses(bull, wire_angles, te, de)
            tri, dbl = tri_a, dbl_a
    rec: dict[str, Any] = {
        "schema": ANCHORS_SCHEMA,
        "bull_px": _jsonable_pt(bull),
        "phase_deg": float(bp.get("phase_deg") or 0.0),
        "n_junctions": int(bp.get("n_junctions") or 0),
        "junction_residual_mean": (
            None if bp.get("junction_residual_mean") is None
            else float(bp["junction_residual_mean"])
        ),
        "double_source": bp.get("double_source"),
        "method": bp.get("method"),
    }
    if wire_angles is not None:
        rec["wire_angles_rad"] = [round(float(a), 6) for a in wire_angles]
    if dbl is not None and len(dbl):
        rec["double_px"] = [_jsonable_pt(p) for p in np.asarray(dbl, float)]
    if tri is not None and len(tri):
        rec["triple_px"] = [_jsonable_pt(p) for p in np.asarray(tri, float)]
    return rec


def score_points_through_H(
    H: np.ndarray,
    *,
    bull_px: list[float] | tuple[float, float] | None,
    double_px: list | np.ndarray | None = None,
    triple_px: list | np.ndarray | None = None,
) -> dict[str, Any]:
    """Map detections through H and score against the board model.

    Returns bull error, per-wire radial/angular residuals, and summary stats.
    """
    H = np.asarray(H, float).reshape(3, 3)
    out: dict[str, Any] = {"ok": True}

    if bull_px is not None:
        bx, by = pixel_to_board(H, bull_px[0], bull_px[1])
        bull_err = math.hypot(bx, by)
        out["bull"] = {
            "board_mm": [round(bx, 2), round(by, 2)],
            "err_mm": round(bull_err, 2),
            "ok": bull_err <= BULL_OK_MM,
        }
    else:
        out["bull"] = None

    def _ring(points, r_expect: float, kind: str) -> dict[str, Any]:
        if points is None or len(points) == 0:
            return {"n": 0, "points": []}
        rows = []
        r_errs, a_errs = [], []
        for p in np.asarray(points, float):
            x, y = pixel_to_board(H, p[0], p[1])
            r = math.hypot(x, y)
            ang = math.degrees(math.atan2(y, x)) % 360.0
            # nearest BOUNDARY_DEG (normalised to [0,360))
            bounds = [(d % 360.0) for d in BOUNDARY_DEG]
            d_ang = [min(abs(ang - b), 360.0 - abs(ang - b)) for b in bounds]
            j = int(np.argmin(d_ang))
            r_err = r - r_expect
            a_err = d_ang[j]
            r_errs.append(abs(r_err))
            a_errs.append(a_err)
            left, right = SECTOR_ORDER[j], SECTOR_ORDER[(j + 1) % 20]
            rows.append({
                "px": _jsonable_pt(p),
                "board_mm": [round(x, 2), round(y, 2)],
                "r_mm": round(r, 2),
                "r_err_mm": round(r_err, 2),
                "ang_deg": round(ang, 2),
                "ang_err_deg": round(a_err, 2),
                "nearest_wire": "%s/%s" % (left, right),
                "ok": abs(r_err) <= RADIAL_OK_MM and a_err <= ANGULAR_OK_DEG,
            })
        return {
            "n": len(rows),
            "kind": kind,
            "r_expect_mm": r_expect,
            "median_abs_r_err_mm": round(float(np.median(r_errs)), 2) if r_errs else None,
            "p90_abs_r_err_mm": round(float(np.percentile(r_errs, 90)), 2) if r_errs else None,
            "median_ang_err_deg": round(float(np.median(a_errs)), 2) if a_errs else None,
            "n_ok": sum(1 for r in rows if r["ok"]),
            "points": rows,
        }

    out["double"] = _ring(double_px, DOUBLE_OUTER_MM, "double_wire")
    out["triple"] = _ring(triple_px, TRIPLE_OUTER_MM, "triple_wire")
    return out


def _cam_verdict(score: dict[str, Any]) -> str:
    if not score or not score.get("ok"):
        return "fail"
    bull = score.get("bull") or {}
    dbl = score.get("double") or {}
    if bull and not bull.get("ok"):
        return "fail"
    n = int(dbl.get("n") or 0)
    n_ok = int(dbl.get("n_ok") or 0)
    if n == 0:
        return "inconclusive"
    if n_ok >= max(12, int(0.7 * n)) and (dbl.get("median_abs_r_err_mm") or 99) <= RADIAL_OK_MM:
        return "ok"
    if n_ok >= max(8, int(0.5 * n)):
        return "warn"
    return "fail"


def cross_cam_agreement(per_cam_scores: dict[int, dict[str, Any]]) -> dict[str, Any]:
    """For each nearest-wire name, collect board positions from every cam that saw it.

    Uses the matched `nearest_wire` label from each double detection (after H).
    """
    by_wire: dict[str, list[tuple[int, float, float]]] = {}
    for cam, sc in per_cam_scores.items():
        if not sc:
            continue
        for pt in (sc.get("double") or {}).get("points") or []:
            name = pt.get("nearest_wire")
            if not name:
                continue
            x, y = pt["board_mm"]
            by_wire.setdefault(name, []).append((int(cam), float(x), float(y)))

    # bull
    bulls = []
    for cam, sc in per_cam_scores.items():
        b = (sc or {}).get("bull")
        if b and "board_mm" in b:
            bulls.append((int(cam), float(b["board_mm"][0]), float(b["board_mm"][1])))

    landmarks = []
    if len(bulls) >= 2:
        # max pairwise spread
        max_pair = 0.0
        for i in range(len(bulls)):
            for j in range(i + 1, len(bulls)):
                max_pair = max(max_pair, math.hypot(bulls[i][1] - bulls[j][1],
                                                      bulls[i][2] - bulls[j][2]))
        landmarks.append({
            "name": "bull",
            "n_cams": len(bulls),
            "cams": {str(c): [round(x, 2), round(y, 2)] for c, x, y in bulls},
            "max_pair_mm": round(max_pair, 2),
            "ok": max_pair <= CROSS_CAM_OK_MM,
        })

    for name, pts in sorted(by_wire.items()):
        if len(pts) < 2:
            continue
        max_pair = 0.0
        for i in range(len(pts)):
            for j in range(i + 1, len(pts)):
                max_pair = max(max_pair, math.hypot(pts[i][1] - pts[j][1],
                                                      pts[i][2] - pts[j][2]))
        landmarks.append({
            "name": "D-wire %s" % name,
            "n_cams": len(pts),
            "cams": {str(c): [round(x, 2), round(y, 2)] for c, x, y in pts},
            "max_pair_mm": round(max_pair, 2),
            "ok": max_pair <= CROSS_CAM_OK_MM,
        })

    n = len(landmarks)
    n_ok = sum(1 for L in landmarks if L["ok"])
    return {
        "n_landmarks": n,
        "n_ok": n_ok,
        "ok": n >= 1 and n_ok >= max(1, int(0.7 * n)),
        "landmarks": landmarks,
    }


def score_saved_anchors(cal: str | os.PathLike | dict, cam: int) -> dict[str, Any] | None:
    """Score anchors stored in calibration.json through composed H (fit-time points)."""
    from calibration.frames import composed, _cal_dict

    cdict = _cal_dict(cal, cam)
    anc = cdict.get("anchors")
    if not isinstance(anc, dict) or not anc.get("bull_px"):
        return None
    H = composed(cal, cam)
    return score_points_through_H(
        H,
        bull_px=anc["bull_px"],
        double_px=anc.get("double_px"),
        triple_px=anc.get("triple_px"),
    )


def detect_and_score_frame(
    img_rgb: np.ndarray,
    cam: int,
    cal: str | os.PathLike | dict,
    *,
    overlay_root=None,
) -> dict[str, Any]:
    """Re-run blueprint detection on a live empty-board frame; score through shipped H."""
    from calibration.align_blueprint import align_blueprint
    from calibration.frames import composed
    from calibration.undistort import prepare_board_image

    if isinstance(cal, dict):
        cdict = cal
    else:
        from calibration.frames import _cal_dict
        cdict = _cal_dict(cal, cam)

    use_ud = (cdict.get("pixel_space") == "undistorted")
    work, pixel_space, _ud, _gate = prepare_board_image(
        img_rgb, cam, use_undistort=use_ud,
    )
    bp = align_blueprint(
        work, cam=cam, try_pnp=False, phase_refine=True,
        overlay_root=overlay_root, already_prepared=True, pixel_space=pixel_space,
    )
    if not bp.get("ok"):
        return {"ok": False, "why": bp.get("why") or "detection failed", "cam": cam}

    H = composed(cal, cam)
    score = score_points_through_H(
        H,
        bull_px=bp.get("bull"),
        double_px=bp.get("double_px"),
        triple_px=bp.get("triple_px"),
    )
    score["cam"] = cam
    score["detection"] = {
        "n_wires": bp.get("n_wires"),
        "n_anchors": bp.get("n_anchors"),
        "n_junctions": bp.get("n_junctions"),
        "reproj_mm_self": bp.get("reproj_mm"),  # fit to THIS frame's points (not the shipped H)
        "double_source": bp.get("double_source"),
        "pixel_space": pixel_space,
    }
    score["verdict"] = _cam_verdict(score)
    score["anchors_fresh"] = anchors_from_blueprint(bp)
    return score


def verify_calibration(
    cal_root: str | os.PathLike,
    frames: dict[int, np.ndarray],
    *,
    cams: tuple[int, ...] = (0, 1, 2),
    overlay_root=None,
) -> dict[str, Any]:
    """Full multi-cam verify: re-detect each frame, score through shipped H, cross-cam.

    `frames` values are BGR (OpenCV capture) or RGB — we accept both via shape-only use
    after convert. Callers should pass RGB if they already converted (calibrate path).
    """
    import cv2
    from calibration.frames import calibration_id

    cal_root = str(cal_root)
    per_cam: dict[str, Any] = {}
    scores_for_cross: dict[int, dict] = {}

    for cam in cams:
        p = os.path.join(cal_root, "cam%d" % cam, "calibration.json")
        if not os.path.exists(p):
            per_cam[str(cam)] = {"ok": False, "why": "no calibration.json"}
            continue
        f = frames.get(cam)
        if f is None:
            per_cam[str(cam)] = {"ok": False, "why": "no frame"}
            continue
        img = f
        if img.ndim == 3 and img.shape[2] == 3:
            # Heuristic: trainer capture is BGR; if already RGB, re-detect still works
            # for geometry (colour-ish paths prefer RGB). Prefer converting BGR→RGB.
            img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        else:
            per_cam[str(cam)] = {"ok": False, "why": "bad frame"}
            continue
        sc: dict[str, Any]
        try:
            sc = detect_and_score_frame(
                img_rgb, cam, cal_root, overlay_root=overlay_root,
            )
        except Exception as e:
            sc = {"ok": False, "why": "detect failed: %s" % e, "cam": cam}
        # Fit-time anchors (if stamped) scored through current H — works even when
        # live re-detect fails (black frames, darts in board).
        saved = score_saved_anchors(cal_root, cam)
        if saved is not None:
            sc["saved_anchors"] = {
                "bull_err_mm": (saved.get("bull") or {}).get("err_mm"),
                "double_median_abs_r_err_mm": (saved.get("double") or {}).get("median_abs_r_err_mm"),
                "double_n_ok": (saved.get("double") or {}).get("n_ok"),
                "double_n": (saved.get("double") or {}).get("n"),
            }
        per_cam[str(cam)] = sc
        if sc.get("bull") is not None:
            scores_for_cross[cam] = sc

    cross = cross_cam_agreement(scores_for_cross)
    verdicts = [per_cam[str(c)].get("verdict") for c in cams
                if isinstance(per_cam.get(str(c)), dict) and per_cam[str(c)].get("verdict")]
    if not verdicts:
        overall = "fail"
    elif any(v == "fail" for v in verdicts):
        overall = "fail"
    elif any(v == "warn" for v in verdicts) or not cross.get("ok"):
        overall = "warn"
    else:
        overall = "ok"

    try:
        cid = calibration_id(cal_root, cams)
    except Exception:
        cid = None

    return {
        "ok": overall != "fail",
        "verdict": overall,
        "calibration_id": cid,
        "thresholds_mm": {
            "bull": BULL_OK_MM,
            "radial": RADIAL_OK_MM,
            "cross_cam": CROSS_CAM_OK_MM,
            "angular_deg": ANGULAR_OK_DEG,
        },
        "per_cam": per_cam,
        "cross_cam": cross,
        "summary": _human_summary(overall, per_cam, cross),
    }


def _human_summary(overall: str, per_cam: dict, cross: dict) -> str:
    bits = ["verdict=%s" % overall]
    for cam, sc in sorted(per_cam.items()):
        if not isinstance(sc, dict):
            continue
        if sc.get("why"):
            bits.append("cam%s: %s" % (cam, sc["why"]))
            continue
        b = (sc.get("bull") or {}).get("err_mm")
        d = (sc.get("double") or {}).get("median_abs_r_err_mm")
        v = sc.get("verdict")
        bits.append("cam%s %s bull=%smm D-ring med|r|=%smm" % (
            cam, v, b, d))
    if cross.get("n_landmarks"):
        bits.append("cross-cam %d/%d landmarks agree" % (
            cross.get("n_ok", 0), cross.get("n_landmarks", 0)))
    return "; ".join(bits)
