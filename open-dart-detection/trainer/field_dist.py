"""Distance from a board-mm point to a scoring field.

The wire refiner names a field, not a point. The distance shadow asks how far the
already bias-shifted step-3 point sits from the nearest point of that field: inside
the field the distance is 0; inside the field's wedge it is the radial gap to the
ring; outside the wedge it is the Euclidean distance to the nearer of the two
sector wires that bound the field. Bull and 25 are a disc and an annulus (no
wedge). MISS is everything past the double ring (r > 170 mm).
"""
from __future__ import annotations

import math

from calibration.board_model import (
    DOUBLE_INNER_MM,
    DOUBLE_OUTER_MM,
    INNER_BULL_MM,
    OUTER_BULL_MM,
    SECTOR_ORDER,
    TRIPLE_INNER_MM,
    TRIPLE_OUTER_MM,
)
from trainer.field_mass import MISS_FIELD, field_of

_HALF_WEDGE_DEG = 9.0


def _ring_sec(field: int):
    """(kind, sector or None, inner radius mm, outer radius mm) for a field id."""
    field = int(field)
    if field == 0:
        return "bull", None, 0.0, INNER_BULL_MM
    if field == 1:
        return "25", None, INNER_BULL_MM, OUTER_BULL_MM
    if field == MISS_FIELD:
        return "miss", None, DOUBLE_OUTER_MM, math.inf
    k = (field - 2) // 20
    sector = (field - 2) % 20 + 1
    rings = ((OUTER_BULL_MM, TRIPLE_INNER_MM), (TRIPLE_INNER_MM, TRIPLE_OUTER_MM),
             (TRIPLE_OUTER_MM, DOUBLE_INNER_MM), (DOUBLE_INNER_MM, DOUBLE_OUTER_MM))
    r0, r1 = rings[k]
    return ("SI", "T", "SO", "D")[k], sector, r0, r1


def _seg_dist(px, py, ax, ay, bx, by) -> float:
    dx, dy = bx - ax, by - ay
    denom = dx * dx + dy * dy
    t = 0.0 if denom == 0.0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / denom))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def dist_to_field(x_mm: float, y_mm: float, field: int) -> float:
    """Exact Euclidean distance (mm) from (x_mm, y_mm) to the nearest point of `field`."""
    x, y = float(x_mm), float(y_mm)
    field = int(field)
    if field_of(x, y) == field:
        return 0.0
    _kind, sector, r0, r1 = _ring_sec(field)
    r = math.hypot(x, y)
    if sector is None:
        return max(0.0, r0 - r, r - r1)
    centre = 90.0 - 18.0 * SECTOR_ORDER.index(sector)
    ang = math.degrees(math.atan2(y, x))
    delta = (ang - centre + 180.0) % 360.0 - 180.0
    if abs(delta) <= _HALF_WEDGE_DEG:
        return max(0.0, r0 - r, r - r1)
    best = math.inf
    for edge in (centre - _HALF_WEDGE_DEG, centre + _HALF_WEDGE_DEG):
        a = math.radians(edge)
        best = min(best, _seg_dist(x, y, r0 * math.cos(a), r0 * math.sin(a),
                                   r1 * math.cos(a), r1 * math.sin(a)))
    return best


def shadow_stamp(x_mm: float, y_mm: float, target_field: int, p, base_field: int,
                 d_mm: float, min_p: float) -> dict:
    """What the distance rule would decide. Serving does not read this stamp.

    A field change is allowed only when the point is within `d_mm` of the target
    field and the refiner probability is at least `min_p`. No change is allow.
    """
    dist = dist_to_field(x_mm, y_mm, target_field)
    flip = int(target_field) != int(base_field)
    allow = (not flip) or (p is not None and float(p) >= float(min_p) and dist <= float(d_mm))
    return {"ref_dist_mm": round(float(dist), 2),
            "ref_dist_rule": "allow" if allow else "block",
            "ref_dist_d": float(d_mm)}


def safe_shadow_stamp(x_mm: float, y_mm: float, target_field: int, p, base_field: int,
                      d_mm: float, min_p: float) -> dict:
    """The shadow stamp, or only `ref_dist_rule` = error. A fault here must not
    reach the scorer: an exception in the live path falls back to the legacy
    detector, and in the refiner it marks the answer as an error."""
    try:
        if not (math.isfinite(float(x_mm)) and math.isfinite(float(y_mm))):
            return {"ref_dist_rule": "error"}
        stamp = shadow_stamp(x_mm, y_mm, target_field, p, base_field, d_mm, min_p)
        if not math.isfinite(float(stamp["ref_dist_mm"])):
            return {"ref_dist_rule": "error"}
        return stamp
    except Exception:  # noqa: BLE001 — a shadow fault must not change the served field
        return {"ref_dist_rule": "error"}
