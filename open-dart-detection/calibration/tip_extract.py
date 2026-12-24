"""Automatic dart-tip extraction via background subtraction + PCA.

Algorithm:
1. Background-subtract the dart frame from the session's empty-board reference.
2. Threshold, morphological close (vertical then isotropic) to merge dart shaft.
3. Take the largest connected component as the dart blob.
4. Run PCA on blob pixels to find the principal axis.
5. Identify the two extremity ends along the axis.
6. Use the calibration ring's bull-eye pixel as a proximity reference: the end
   CLOSER to the bull-eye pixel is the board-contact (tip) end.
7. Return the extremity pixel on that end as the tip coordinate.

Debug overlays are written to data/tipdebug/ for inspection (kept OUT of the protected
data/calibration/ pinned legacy anchor).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from calibration.io_util import CALIB_OUT, CERTIFIED, LEGACY_ANCHOR_DIR, _load_rgb, load_anchors

# Where debug overlays land (not committed; NOT inside the pinned data/calibration/)
_DEBUG_DIR = CALIB_OUT.parent / "tipdebug"

# Threshold on absolute grayscale diff
_DIFF_THRESH = 20

# Morphological kernels
_KERNEL_V = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 15))   # vertical close to merge shaft
_KERNEL_H = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)) # isotropic close to fill gaps

# Fraction of blob length used for end-slice proximity check (not the returned tip)
_PCT_SELECT = 0.05


def _load_calib(cam: int) -> Optional[dict]:
    p = LEGACY_ANCHOR_DIR / f"cam{cam}" / "calibration.json"
    if not p.exists():
        return None
    return json.loads(p.read_text())


def _bull_center(cam: int) -> Optional[tuple[float, float]]:
    """Pixel coordinates of the bull-eye ring center from the fitted calibration."""
    calib = _load_calib(cam)
    if calib is None:
        return None
    c = calib.get("rings", {}).get("bull", {}).get("center")
    if c is None:
        return None
    return (float(c[0]), float(c[1]))


def dart_blob(
    anchor_dir: str, cam: int, session: str
) -> Optional[tuple[np.ndarray, np.ndarray]]:
    """Largest background-diff blob for one anchor frame.

    Shared by tip extraction (extremity pixel) and shaft-line fitting
    (calibration/dart_line.py) so the two can never drift.

    Returns
    -------
    (pts, dart_rgb) where pts is (N, 2) float32 rows of (x, y) pixel
    coordinates of the largest diff component (N >= 5), and dart_rgb is the
    anchor frame as uint8 RGB.  None if files are missing or no blob found.
    """
    anchor_path = Path(anchor_dir) / f"cam{cam}.webp"
    empty_path = CERTIFIED / session / "empty-board" / f"cam{cam}.webp"

    if not anchor_path.exists() or not empty_path.exists():
        return None

    dart_rgb = _load_rgb(anchor_path)
    empty_rgb = _load_rgb(empty_path)

    dart_gray = cv2.cvtColor(dart_rgb, cv2.COLOR_RGB2GRAY)
    empty_gray = cv2.cvtColor(empty_rgb, cv2.COLOR_RGB2GRAY)

    diff = cv2.absdiff(dart_gray, empty_gray)
    _, mask = cv2.threshold(diff, _DIFF_THRESH, 255, cv2.THRESH_BINARY)

    # Connect the dart shaft along its length first, then fill gaps
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, _KERNEL_V)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, _KERNEL_H)

    n_comp, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    if n_comp < 2:
        return None

    areas = sorted(
        [(stats[i, cv2.CC_STAT_AREA], i) for i in range(1, n_comp)],
        reverse=True,
    )
    best_i = areas[0][1]
    blob_pix = np.argwhere(labels == best_i)        # (N, 2) rows are (y, x)
    pts = blob_pix[:, ::-1].astype(np.float32)      # (N, 2) rows are (x, y)

    if len(pts) < 5:
        return None
    return pts, dart_rgb


def extract_tip(anchor_dir: str, cam: int, session: str) -> Optional[tuple[float, float]]:
    """Extract the board-contact (tip) pixel from a single anchor frame.

    Parameters
    ----------
    anchor_dir: str
        Path to the anchor capture directory (contains cam0/1/2.webp).
    cam: int
        Camera index (0, 1 or 2).
    session: str
        Session name (e.g. 'a capture').  Used to locate the matching
        empty-board reference.

    Returns
    -------
    (x, y) pixel or None if no blob was detected.
    """
    blob = dart_blob(anchor_dir, cam, session)
    if blob is None:
        return None
    pts, dart_rgb = blob
    blob_pix = pts[:, ::-1].astype(np.int64)  # (N, 2) rows are (y, x) for the overlay

    # PCA: principal axis of the blob
    # Empty mean asks OpenCV to compute it; the stubs reject mean=None.
    mean, eigvec = cv2.PCACompute(pts, np.empty((0, 0), dtype=np.float32))
    axis = eigvec[0]  # unit vector along principal axis

    # Scalar projections onto principal axis
    proj = (pts - mean) @ axis  # shape (N)
    p_min, p_max = float(proj.min()), float(proj.max())
    span = p_max - p_min

    # 5% slices at each end — used only for proximity check (more stable than extremity)
    end1_mask = proj < (p_min + span * _PCT_SELECT)
    end2_mask = proj > (p_max - span * _PCT_SELECT)
    end1_center = pts[end1_mask].mean(axis=0)  # (x, y)
    end2_center = pts[end2_mask].mean(axis=0)  # (x, y)

    # Use the calibration ring bull-center as a reference.
    # The tip is the end CLOSER to the board center.
    bc = _bull_center(cam)
    if bc is None:
        # Fallback: use narrow-end heuristic if no calibration available
        perp = eigvec[1]
        def _width(ep: np.ndarray) -> float:
            if len(ep) < 2:
                return 0.0
            pp = (ep - mean) @ perp
            return float(pp.max() - pp.min())
        w1 = _width(pts[end1_mask])
        w2 = _width(pts[end2_mask])
        tip_at_end1 = w1 < w2
    else:
        bc_arr = np.array(bc, dtype=np.float32)
        d1 = float(np.linalg.norm(end1_center - bc_arr))
        d2 = float(np.linalg.norm(end2_center - bc_arr))
        tip_at_end1 = d1 < d2

    # Return the actual extremity pixel of the chosen end
    if tip_at_end1:
        tip_idx = int(np.argmin(proj))
    else:
        tip_idx = int(np.argmax(proj))

    tip = (float(pts[tip_idx, 0]), float(pts[tip_idx, 1]))

    # --- Debug overlay ---
    _write_overlay(
        anchor_dir=anchor_dir,
        cam=cam,
        dart_rgb=dart_rgb,
        blob_pix=blob_pix,
        axis=axis,
        mean=mean[0],
        tip=tip,
        end1_center=end1_center,
        end2_center=end2_center,
    )

    return tip


def _write_overlay(
    anchor_dir: str,
    cam: int,
    dart_rgb: np.ndarray,
    blob_pix: np.ndarray,
    axis: np.ndarray,
    mean: np.ndarray,
    tip: tuple[float, float],
    end1_center: np.ndarray,
    end2_center: np.ndarray,
) -> None:
    _DEBUG_DIR.mkdir(parents=True, exist_ok=True)

    # BGRcopy of the dart frame
    vis = cv2.cvtColor(dart_rgb, cv2.COLOR_RGB2BGR)

    # Blob outline in green
    blob_mask = np.zeros(dart_rgb.shape[:2], dtype=np.uint8)
    blob_mask[blob_pix[:, 0], blob_pix[:, 1]] = 255
    contours, _ = cv2.findContours(blob_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(vis, contours, -1, (0, 255, 0), 1)

    # PCA axis line through mean, scaled to 150px each way
    mx, my = float(mean[0]), float(mean[1])
    scale = 150.0
    p1 = (int(mx - axis[0] * scale), int(my - axis[1] * scale))
    p2 = (int(mx + axis[0] * scale), int(my + axis[1] * scale))
    cv2.line(vis, p1, p2, (255, 165, 0), 1)  # orange axis

    # End centers (cyan)
    for ec in (end1_center, end2_center):
        cv2.circle(vis, (int(ec[0]), int(ec[1])), 4, (255, 255, 0), -1)

    # Chosen tip: big red dot + label
    cv2.circle(vis, (int(tip[0]), int(tip[1])), 6, (0, 0, 255), -1)
    cv2.putText(
        vis,
        f"tip ({tip[0]:.0f},{tip[1]:.0f})",
        (int(tip[0]) + 8, int(tip[1]) - 4),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.45,
        (0, 0, 255),
        1,
        cv2.LINE_AA,
    )

    anchor_name = Path(anchor_dir).name
    out_path = _DEBUG_DIR / f"{anchor_name}_cam{cam}.png"
    cv2.imwrite(str(out_path), vis)


def build_validation_tips() -> list[dict]:
    """Build per-anchor tip + shaft-line entries for all single-dart anchors."""
    from calibration.dart_line import extract_line  # local import: avoids circular import

    entries = []
    for a in load_anchors():
        if a["multi"]:
            continue
        tips: list[Optional[list[float]]] = []
        lines: list[Optional[dict]] = []
        for cam in range(3):
            pt = extract_tip(a["dir"], cam, a["session"])
            tips.append(list(pt) if pt is not None else None)
            lines.append(extract_line(a["dir"], cam, a["session"]))
        entries.append(
            {
                "id": a["id"],
                "session": a["session"],
                "score": a["score"],
                "dir": a["dir"],
                "tips": tips,
                "lines": lines,
                "source": "auto_tip",
            }
        )
    return entries


def _apply_h(h9: list[float], px: float, py: float, undistort_spec=None) -> Optional[tuple[float, float]]:
    from calibration.undistort import map_pixel_to_board
    H = np.array(h9, dtype=np.float64).reshape(3, 3)
    return map_pixel_to_board(H, px, py, undistort_spec)


def _radius_diagnostic(entries: list[dict]) -> None:
    """Print a table of per-anchor/cam extracted tip -> radius_mm."""
    from calibration.board_model import score_at

    calibs: dict[int, dict] = {}
    for cam in range(3):
        p = LEGACY_ANCHOR_DIR / f"cam{cam}" / "calibration.json"
        if p.exists():
            calibs[cam] = json.loads(p.read_text())

    # Expected radii
    expected_radii = {"BULL": "0-6", "T20": "99-107", "D19": "162-170", "T12": "99-107"}

    print(f"\n{'Anchor':<14} {'Exp':>5}  {'Cam':>3}  {'r_mm':>7}  {'Score':<8}  {'ExpR'}")
    print("-" * 60)
    for e in entries:
        exp = e["score"]
        exp_r = expected_radii.get(exp, "?")
        for cam in range(3):
            tip = e["tips"][cam]
            if tip is None or cam not in calibs:
                print(f"{e['id']:<14} {exp:>5}  cam{cam}  {'None':>7}  {'—':<8}  {exp_r}")
                continue
            ud = (calibs[cam].get("undistort")
                  if (calibs[cam].get("pixel_space") or "raw") == "undistorted" else None)
            mm = _apply_h(calibs[cam]["homography"], tip[0], tip[1], ud)
            if mm is None:
                print(f"{e['id']:<14} {exp:>5}  cam{cam}  {'err':>7}  {'—':<8}  {exp_r}")
                continue
            r = float(np.hypot(mm[0], mm[1]))
            sc = score_at(mm[0], mm[1])
            print(f"{e['id']:<14} {exp:>5}  cam{cam}  {r:>7.1f}  {sc:<8}  {exp_r}")


if __name__ == "__main__":

    print("Extracting tips for all single-dart anchors …")
    entries = build_validation_tips()

    # Regeneration lands in SCRATCH. Promoting new tips into the pinned anchor is an
    # explicit copy, never a side effect of this script.
    out_path = CALIB_OUT / "validation_tips.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(entries, indent=2))
    print(f"Wrote {len(entries)} entries to {out_path} (scratch — promote by explicit copy)")

    _radius_diagnostic(entries)

    print(f"\nDebug overlays written to {_DEBUG_DIR}/")
