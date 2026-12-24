"""Read the SEGMENT from the model's heatmap, on the rig, with numpy only.

The exported model's fourth output is its G x G heatmap in the frame the pictures are in (the rig
frame for `rig_frame_v1` models). One matrix per calibration, built from that calibration's rotation
phi, says what share of each cell's area lies in each of the 83 board fields (0 bull, 1 25, 2+s inner
single, 22+s treble, 42+s outer single, 62+s double, 82 MISS; s = sector number - 1, the same
vocabulary as the board fields, pinned by trainer/tests/test_field_mass.py). The field with the most
mass is the head's answer; the served dot is snapped into it (trainer/pipeline/geom_arbiter.py, arm c)
so every label downstream, which is always derived from the point, agrees with the head.

Why on the rig and not in the graph: phi differs per rig and per calibration, and the ONNX graph takes
one input, so the rotation cannot be baked in.
"""
from __future__ import annotations

import math

import numpy as np

N_FIELDS = 83
MISS_FIELD = 82
FIELD_NAMES = (["BULL", "25"] + ["SI%d" % s for s in range(1, 21)] + ["T%d" % s for s in range(1, 21)]
               + ["SO%d" % s for s in range(1, 21)] + ["D%d" % s for s in range(1, 21)] + ["MISS"])
_INSIDE_MM = 0.5            # a snapped point stops this far inside the wire
_HALF_WEDGE_DEG = 9.0 - 0.5


def _radii():
    from calibration.board_model import (DOUBLE_INNER_MM, DOUBLE_OUTER_MM, INNER_BULL_MM, OUTER_BULL_MM,
                                         TRIPLE_INNER_MM, TRIPLE_OUTER_MM)
    return (INNER_BULL_MM, OUTER_BULL_MM, TRIPLE_INNER_MM, TRIPLE_OUTER_MM, DOUBLE_INNER_MM, DOUBLE_OUTER_MM)


def _field_ids(x, y) -> np.ndarray:
    """Vectorised board-mm -> field id, the same <= boundaries as calibration.board_model.bed_at."""
    from calibration.board_model import SECTOR_ORDER
    ib, ob, ti, to, di, do = _radii()
    x, y = np.asarray(x, np.float64), np.asarray(y, np.float64)
    r = np.hypot(x, y)
    ang = np.degrees(np.arctan2(y, x))
    sec0 = np.asarray(SECTOR_ORDER)[np.round((90.0 - ang) / 18.0).astype(int) % 20] - 1
    ids = np.full(r.shape, MISS_FIELD, dtype=np.int64)
    ids = np.where(r <= do, 62 + sec0, ids)
    ids = np.where(r <= di, 42 + sec0, ids)
    ids = np.where(r <= to, 22 + sec0, ids)
    ids = np.where(r <= ti, 2 + sec0, ids)
    ids = np.where(r <= ob, 1, ids)
    ids = np.where(r <= ib, 0, ids)
    return ids


def field_of(x_mm: float, y_mm: float) -> int:
    return int(_field_ids(np.array([x_mm]), np.array([y_mm]))[0])


def build_field_matrix(grid: int, extent_mm: float, phi_deg: float, k: int = 8) -> np.ndarray:
    """(grid*grid, 83): the share of each heatmap cell's area in each board field, with the cells in
    a picture frame that is `phi_deg` away from the board (calibration.frames.rotate_points takes
    rig to board). Cell centres as model.net._cell_centres: x left to right from -E+E/G, y top to
    bottom from +E-E/G. k x k subsamples per cell."""
    from calibration.frames import rotate_points
    G, E = int(grid), float(extent_mm)
    cell = 2 * E / G
    xs = np.linspace(-E + E / G, E - E / G, G)
    ys = np.linspace(E - E / G, -E + E / G, G)
    off = ((np.arange(k) + 0.5) / k - 0.5) * cell
    px = (xs[:, None] + off[None, :]).reshape(-1)
    py = (ys[:, None] + off[None, :]).reshape(-1)
    Yg, Xg = np.meshgrid(py, px, indexing="ij")
    pts = rotate_points(np.stack([Xg.ravel(), Yg.ravel()], 1), phi_deg)
    ids = _field_ids(pts[:, 0], pts[:, 1]).reshape(G, k, G, k).transpose(0, 2, 1, 3).reshape(G * G, k * k)
    M = np.zeros((G * G, N_FIELDS), np.float64)
    rows = np.repeat(np.arange(G * G), k * k)
    np.add.at(M, (rows, ids.ravel()), 1.0 / (k * k))
    return M.astype(np.float32)


def read_fields(heatmap: np.ndarray, M: np.ndarray) -> dict:
    """The two fields with the most mass. `heatmap` is (G,G) or (1,G,G), rows of M the grid in
    row-major order."""
    p = np.asarray(heatmap, np.float32).reshape(-1)
    s = float(p.sum())
    q = (p / s) @ M if s > 0 else np.zeros(N_FIELDS, np.float32)
    order = np.argsort(-q)
    a, b = int(order[0]), int(order[1])
    return {"field": a, "name": FIELD_NAMES[a], "mass": float(q[a]),
            "second": b, "second_mass": float(q[b]), "q83": np.asarray(q, np.float32)}


def snap_into_field(pt: dict, field: int) -> dict:
    """The smallest move of `pt` (board mm) into `field`: the radius clamped into the ring half a
    millimetre inside its wires (MISS: at least 170.5, a point already beyond stays), the angle
    clamped into the wedge for sector fields. A point already inside comes back unchanged."""
    x, y = float(pt["x"]), float(pt["y"])
    field = int(field)
    if field_of(x, y) == field:
        return {"x": x, "y": y}
    from calibration.board_model import SECTOR_ORDER
    ib, ob, ti, to, di, do = _radii()
    rings = {0: (0.0, ib), 1: (ib, ob)}
    if field == MISS_FIELD:
        lo, hi, sec = do, math.inf, 0
    elif field in rings:
        lo, hi = rings[field]
        sec = 0
    else:
        base = (field - 2) // 20
        lo, hi = ((ob, ti), (ti, to), (to, di), (di, do))[base]
        sec = (field - 2) % 20 + 1
    r = math.hypot(x, y)
    r_new = min(max(r, lo + _INSIDE_MM), hi - _INSIDE_MM if math.isfinite(hi) else math.inf)
    if field == 0 and r == 0:
        return {"x": 0.0, "y": 0.0}
    ang = math.degrees(math.atan2(y, x)) if r > 0 else 90.0
    if sec:
        centre = 90.0 - 18.0 * list(SECTOR_ORDER).index(sec)
        d = (ang - centre + 180.0) % 360.0 - 180.0
        ang = centre + min(max(d, -_HALF_WEDGE_DEG), _HALF_WEDGE_DEG)
    a = math.radians(ang)
    return {"x": r_new * math.cos(a), "y": r_new * math.sin(a)}
