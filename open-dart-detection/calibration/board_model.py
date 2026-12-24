"""Deterministic dartboard geometry + scoring.
Convention: board-mm, x right, y up, 20 at +90deg, clockwise SECTOR_ORDER."""
import math

INNER_BULL_MM = 6.35
OUTER_BULL_MM = 15.9
TRIPLE_INNER_MM = 99.0
TRIPLE_OUTER_MM = 107.0
DOUBLE_INNER_MM = 162.0
DOUBLE_OUTER_MM = 170.0
SECTOR_ORDER = [20, 1, 18, 4, 13, 6, 10, 15, 2, 17, 3, 19, 7, 16, 8, 11, 14, 9, 12, 5]


def sector_at(x_mm: float, y_mm: float) -> int:
    ang = math.degrees(math.atan2(y_mm, x_mm))
    idx = round((90.0 - ang) / 18.0) % 20
    return SECTOR_ORDER[idx]


def score_at(x_mm: float, y_mm: float) -> str:
    r = math.hypot(x_mm, y_mm)
    if r <= INNER_BULL_MM:
        return "BULL"
    if r <= OUTER_BULL_MM:
        return "25"
    sector = sector_at(x_mm, y_mm)
    if r <= TRIPLE_INNER_MM:
        return f"S{sector}"
    if r <= TRIPLE_OUTER_MM:
        return f"T{sector}"
    if r <= DOUBLE_INNER_MM:
        return f"S{sector}"
    if r <= DOUBLE_OUTER_MM:
        return f"D{sector}"
    return "MISS"


def bed_at(x_mm: float, y_mm: float) -> str:
    """The physical BED a point sits in — finer than the scoring ring: the two single areas are
    different beds. Score is a lossy projection of position (D1 and S2 both score 2; inner- and
    outer-single-20 share score, sector AND ring), so bed is the honest unit of "was the model
    right". Stats/eval/correction-category view ONLY — games never branch on bed."""
    r = math.hypot(x_mm, y_mm)
    if r <= INNER_BULL_MM:
        return "bull"
    if r <= OUTER_BULL_MM:
        return "25"
    if r <= TRIPLE_INNER_MM:
        return "single_inner"
    if r <= TRIPLE_OUTER_MM:
        return "triple"
    if r <= DOUBLE_INNER_MM:
        return "single_outer"
    if r <= DOUBLE_OUTER_MM:
        return "double"
    return "miss"


def bed_identity(x_mm: float, y_mm: float) -> tuple:
    """(bed, sector). sector_at is pure angle so it names EVERY dart's wedge — misses included
    (MISS·3). The bull has no angular identity: sector is None there, so a prediction that lands
    anywhere in the bull matches the bull exactly."""
    bed = bed_at(x_mm, y_mm)
    if bed in ("bull", "25"):
        return (bed, None)
    return (bed, sector_at(x_mm, y_mm))
