"""Board-space dart-contact solver (Phase 0, Approach A, Component 3).

Recovers the in-plane dart contact in board-mm WITHOUT metric intrinsics.
Each camera supplies a pixel->board-mm homography H (from
calibration.homography.solve_from_detected_wires) and a 2D shaft line in pixels.
A homography maps a line to a line, so we map each shaft line into board-mm
and intersect the board-space lines; the intersection is the contact. This
replaces the metric-3D plane intersection in calibration.triangulate for the
in-plane contact (the tip is at z=0, so the board plane is all we need).

Convention: board-mm, x right, y up (matches calibration.board_model).
"""
from __future__ import annotations

from typing import Optional

import numpy as np


def backproject_line_to_board(H: np.ndarray, line_pt, line_dir):
    """Map a pixel-space line (point + direction) into board-mm via H.

    H maps pixel [u, v, 1] -> board [x, y, w]. Returns (p0, p1): two distinct
    board-mm points (each shape (2)) on the mapped line.
    """
    H = np.asarray(H, dtype=np.float64)
    pt = np.asarray(line_pt, dtype=np.float64).reshape(2)
    d = np.asarray(line_dir, dtype=np.float64).reshape(2)
    norm = np.linalg.norm(d)
    if norm > 1e-12:
        d = d / norm
    # 100-unit offset keeps the two mapped board points well separated for a
    # numerically stable line (mirrors back_project_line in triangulate.py).

    def _map(p):
        q = H @ np.array([p[0], p[1], 1.0])
        return q[:2] / q[2]

    return _map(pt), _map(pt + 100.0 * d)


def _line_abc(p0, p1):
    """Return ((a, b, c), unit_dir) for the line a*x + b*y + c = 0 through
    p0, p1, with (a, b) a unit normal."""
    p0 = np.asarray(p0, dtype=np.float64)
    p1 = np.asarray(p1, dtype=np.float64)
    d = p1 - p0
    norm = np.linalg.norm(d)
    if norm < 1e-12:
        raise ValueError("degenerate line: coincident points")
    d = d / norm
    n = np.array([-d[1], d[0]], dtype=np.float64)   # unit normal
    c = -float(n @ p0)
    return (float(n[0]), float(n[1]), c), d


def intersect_board_lines(lines, min_angle_deg: float = 10.0):
    """Pairwise intersection of >= 2 board-space lines.

    Parity with triangulate.triangulate_dart_line: contact = mean of per-pair
    intersections, with ill-conditioned (near-parallel) pairs excluded
    *individually* — so one bad line cannot pull a global fit. Pairwise (not a
    single lstsq over all lines) for exactly this reason.

    lines: list of (p0, p1) board-mm point pairs. A pair contributes one
    intersection when its direction separation is >= min_angle_deg.

    Returns (contact (2), spread_mm, n_pairs), or None if fewer than two lines
    or no pair clears the gate. spread_mm = max distance of a per-pair
    intersection from their mean (0.0 for a single pair).
    """
    if len(lines) < 2:
        return None
    params = [_line_abc(p0, p1) for p0, p1 in lines]
    pts = []
    for i in range(len(params)):
        for j in range(i + 1, len(params)):
            (a1, b1, c1), di = params[i]
            (a2, b2, c2), dj = params[j]
            cos = abs(float(np.clip(di @ dj, -1.0, 1.0)))
            ang = np.degrees(np.arccos(cos))      # 0 = parallel, 90 = orthogonal
            if ang < min_angle_deg:
                continue                          # ill-conditioned pair, skip
            A = np.array([[a1, b1], [a2, b2]], dtype=np.float64)
            rhs = np.array([-c1, -c2], dtype=np.float64)
            try:
                pts.append(np.linalg.solve(A, rhs))
            except np.linalg.LinAlgError:
                continue
    if not pts:
        return None
    pts = np.array(pts)
    contact = pts.mean(axis=0)
    spread = float(np.max(np.linalg.norm(pts - contact, axis=1))) if len(pts) > 1 else 0.0
    return contact, spread, len(pts)


_CONF_MIN = 0.2


def solve_contact(views, min_angle_deg: float = 10.0) -> Optional[dict]:
    """Recover the board-mm contact from a variable set of per-camera views.

    views: list (one slot per camera; None to skip) of dicts:
        {"H":    (3,3) pixel->board-mm homography,
         "line": {"point":[u,v], "dir":[dx,dy], "confidence":float} or None,
         "tip":  [u,v] pixel or None}     # single-view fallback contact pixel

    A view contributes a board-space line if its line confidence >= 0.2.
    Resolution: >=2 board lines -> pairwise intersection; else mean of mapped
    tips; else None. NOTE: a single confident line with no tip is
    under-determined (a line alone does not fix the point) and yields None;
    supply a tip for the single-view fallback.

    Returns {"contact":[x,y], "n_lines":int, "n_pairs":int, "spread_mm":float,
    "method":"lines"|"tip"} or None. spread_mm/n_pairs mirror
    triangulate_dart_line so the real-capture integration + auto-label gate
    can use them unchanged.
    """
    board_lines = []
    tip_points = []
    for v in views:
        if v is None:
            continue
        H = np.asarray(v["H"], dtype=np.float64)
        line = v.get("line")
        if line is not None and float(line.get("confidence", 0.0)) >= _CONF_MIN:
            board_lines.append(
                backproject_line_to_board(H, line["point"], line["dir"])
            )
        tip = v.get("tip")
        if tip is not None:
            q = H @ np.array([float(tip[0]), float(tip[1]), 1.0])
            tip_points.append(q[:2] / q[2])

    if len(board_lines) >= 2:
        res = intersect_board_lines(board_lines, min_angle_deg=min_angle_deg)
        if res is not None:
            contact, spread, n_pairs = res
            return {"contact": [float(contact[0]), float(contact[1])],
                    "n_lines": len(board_lines), "n_pairs": int(n_pairs),
                    "spread_mm": float(spread), "method": "lines"}

    if tip_points:
        pts = np.array(tip_points)
        m = pts.mean(axis=0)
        spread = float(np.max(np.linalg.norm(pts - m, axis=1))) if len(pts) > 1 else 0.0
        return {"contact": [float(m[0]), float(m[1])],
                "n_lines": len(board_lines), "n_pairs": 0,
                "spread_mm": spread, "method": "tip"}

    return None
