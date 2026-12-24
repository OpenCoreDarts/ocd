"""Combine per-camera board-mm estimates into per-camera / fused-average / majority-vote scores."""
from collections import Counter

from calibration.board_model import score_at


def fuse(per_cam_mm: list, weights: list | None = None) -> dict:
    """per_cam_mm: list of (x_mm,y_mm) or None per camera. Returns the three fusion outcomes."""
    per_camera = [score_at(p[0], p[1]) if p is not None else None for p in per_cam_mm]

    valid = [(i, p) for i, p in enumerate(per_cam_mm) if p is not None]
    fused_average = None
    if valid:
        if weights is None:
            ws = [1.0] * len(valid)
        else:
            ws = [weights[i] for i, _ in valid]
        sw = sum(ws) or 1.0
        ax = sum(w * p[0] for w, (_, p) in zip(ws, valid)) / sw
        ay = sum(w * p[1] for w, (_, p) in zip(ws, valid)) / sw
        fused_average = score_at(ax, ay)

    votes = [p for p in per_camera if p is not None]
    majority_vote = Counter(votes).most_common(1)[0][0] if votes else None

    return {"per_camera": per_camera, "fused_average": fused_average, "majority_vote": majority_vote}
