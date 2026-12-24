"""Validate calibration on the held-out certified anchors: tip pixel -> homography -> score,
per-camera and fused, vs the certified label. Reports score / ring / sector accuracy."""
import json
from pathlib import Path

import numpy as np

from calibration.fusion import fuse
from calibration.io_util import LEGACY_ANCHOR_DIR


def _apply_h(h9, px, py, undistort_spec=None):
    from calibration.undistort import map_pixel_to_board
    H = np.array(h9, dtype=np.float64).reshape(3, 3)
    return map_pixel_to_board(H, px, py, undistort_spec)


def _ring(label):  # 'S'/'T'/'D'/'BULL'/'25'/'MISS'
    if label in ("BULL", "25", "MISS"):
        return label
    return label[0]


def _sector(label):
    if label in ("BULL", "25", "MISS"):
        return label
    return label[1:]


def score_anchor(entry: dict, calibs: dict) -> dict:
    per_cam_mm = []
    for cam in range(3):
        tip = entry["tips"][cam]
        if tip is None or cam not in calibs:
            per_cam_mm.append(None)
        else:
            ud = (calibs[cam].get("undistort")
                  if (calibs[cam].get("pixel_space") or "raw") == "undistorted" else None)
            per_cam_mm.append(_apply_h(calibs[cam]["homography"], tip[0], tip[1], ud))
    fusion = fuse(per_cam_mm)
    expected = entry["score"]
    fused = fusion["fused_average"]
    return {
        "id": entry.get("id"),
        "expected": expected,
        "per_camera_mm": per_cam_mm,
        "fusion": fusion,
        "fused_correct": fused == expected,
        "ring_correct": fused is not None and _ring(fused) == _ring(expected),
        "sector_correct": fused is not None and _sector(fused) == _sector(expected),
    }


def load_calibrations() -> dict:
    calibs = {}
    for cam in range(3):
        p = Path(LEGACY_ANCHOR_DIR) / f"cam{cam}" / "calibration.json"
        if p.exists():
            calibs[cam] = json.loads(p.read_text())
    return calibs


def run() -> dict:
    calibs = load_calibrations()
    tips = json.loads((Path(LEGACY_ANCHOR_DIR) / "validation_tips.json").read_text())
    rows = [score_anchor(e, calibs) for e in tips]
    n = len(rows) or 1
    summary = {
        "n_anchors": len(rows),
        "calib_reproj_mm": {c: calibs[c]["reproj_error_mm"] for c in calibs},
        "orientation_resolved": {c: calibs[c]["orientation"]["resolved"] for c in calibs},
        "fused_score_acc": sum(r["fused_correct"] for r in rows) / n,
        "fused_ring_acc": sum(r["ring_correct"] for r in rows) / n,
        "fused_sector_acc": sum(r["sector_correct"] for r in rows) / n,
        "rows": rows,
    }
    return summary


if __name__ == "__main__":
    s = run()
    print(json.dumps({k: v for k, v in s.items() if k != "rows"}, indent=2))
    for r in s["rows"]:
        print(f"  {r['id']:>12} exp={r['expected']:<5} "
              f"fused={r['fusion']['fused_average']} ok={r['fused_correct']}")
