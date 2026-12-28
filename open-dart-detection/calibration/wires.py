"""Stage 2: find the 20 sector-boundary wires and their endpoints on the outer-double ellipse.

Strategy:
  Sample pixel brightness along rays from the bull centre, restricted to the triple-ring band
  (between the triple-ring outer boundary and the bull), where coloured red/green sectors
  alternate with dark metal wires. The 20 wires appear as abrupt angular transitions
  (large |d(brightness)/d(angle)|). We find the 20 gradient-magnitude peaks, which
  correspond to the 20 sector boundaries = wire positions.

  Using the triple-ring band (rather than the full radial range) gives sharper, more
  consistent contrast because the coloured sectors (high saturation, high brightness) are
  separated by the thin dark metal wires, making the gradient much cleaner than against
  the outer board surround or the inner bull area.
"""
import cv2
import numpy as np
from scipy.signal import find_peaks

from calibration.io_util import save_overlay

# Expected number of sector-boundary wires on a dartboard.
_N_WIRES = 20


def _ellipse_radius_at(ellipse: dict, ang_rad: float) -> float:
    """Distance from ellipse centre to its boundary at image angle ang_rad."""
    a = ellipse["axes"][0] / 2.0
    b = ellipse["axes"][1] / 2.0
    phi = np.deg2rad(ellipse["angle"])
    ca, sa = np.cos(ang_rad - phi), np.sin(ang_rad - phi)
    denom = (ca / a) ** 2 + (sa / b) ** 2
    return 1.0 / np.sqrt(denom)


def _endpoint_on_ellipse(ellipse: dict, cx: float, cy: float, deg: float):
    """Pixel on `ellipse` along the ray from (cx,cy) at image angle `deg`."""
    a = np.deg2rad(deg)
    r = _ellipse_radius_at(ellipse, a)
    return (float(cx + r * np.cos(a)), float(cy + r * np.sin(a)))


def _thin_to_n(angles: list[float], strengths: list[float], n: int,
               min_gap_deg: float = 9.0) -> tuple[list[float], list[float]]:
    """Keep the strongest `n` peaks that remain ≥ min_gap_deg apart (cyclic)."""
    ranked = sorted(zip(strengths, angles), reverse=True)  # strongest first
    kept_ang: list[float] = []
    kept_str: list[float] = []
    for s, a in ranked:
        if len(kept_ang) >= n:
            break
        ok = True
        for ka in kept_ang:
            d = abs(a - ka) % 360.0
            if min(d, 360.0 - d) < min_gap_deg:
                ok = False
                break
        if ok:
            kept_ang.append(a)
            kept_str.append(s)
    # If gap constraint left us short, fill with next-strongest regardless.
    if len(kept_ang) < n:
        for s, a in ranked:
            if a in kept_ang:
                continue
            kept_ang.append(a)
            kept_str.append(s)
            if len(kept_ang) >= n:
                break
    order = np.argsort(kept_ang)
    return [kept_ang[i] for i in order], [kept_str[i] for i in order]


def _trim_pairs(merged_pairs: list[tuple[float, bool]], n: int) -> None:
    """Trim sorted (angle, interpolated) pairs to `n`, in place, by repeatedly dropping one
    end of the tightest adjacent gap. The GENUINE end goes: interpolated angles were placed
    to fill real gaps, so a genuine peak crowding one is the duplicate. When both ends are
    the same kind, the first of the pair goes."""
    while len(merged_pairs) > n:
        angs = [t[0] for t in merged_pairs]
        cyclic = angs + [angs[0] + 360.0]
        gaps = [cyclic[i + 1] - cyclic[i] for i in range(len(angs))]
        i0 = int(np.argmin(gaps))
        i1 = (i0 + 1) % len(merged_pairs)
        merged_pairs.pop(i1 if merged_pairs[i0][1] and not merged_pairs[i1][1] else i0)


def _fill_gaps(
    detected_angles: list[float],
    double_ellipse: dict,
    cx: float,
    cy: float,
) -> tuple[list[float], list[tuple[float, float]], int, int]:
    """Fill angular gaps to guarantee exactly _N_WIRES endpoints.

    Parameters
    ----------
    detected_angles: image-space angles (degrees, [0, 360)) of genuine peaks.
    double_ellipse: ellipse dict used to project angles to pixel coords.
    cx, cy: bull centre pixel coordinates.

    Returns
    -------
    (all_angles, all_endpoints, n_detected, n_interpolated)
      all_angles: exactly _N_WIRES float angles in [0, 360), ordered (none if none was detected).
      all_endpoints: corresponding (x, y) pixel tuples on the double ellipse.
      n_detected: number of genuine peaks used.
      n_interpolated: number of angles synthesised by gap-filling.
    """
    n_genuine = len(detected_angles)
    if not n_genuine:
        return [], [], 0, 0         # no wire at all: there is nothing to fill in between

    # If we already have more than _N_WIRES genuine peaks, keep the
    # _N_WIRES that are most evenly distributed (min-distance selection).
    if n_genuine >= _N_WIRES:
        # Sort and thin down to _N_WIRES by iteratively removing the peak
        # whose removal reduces the worst spacing the least (greedy).
        # A simpler approach: keep every n-th and then pick the best subset;
        # for small over-counts (1–3 extra) just remove the weakest peaks by
        # taking the first _N_WIRES from an evenly-spaced pass.
        # We use the straightforward "remove smallest spacing" strategy.
        angs = sorted(detected_angles)
        while len(angs) > _N_WIRES:
            # Find adjacent pair with the smallest gap and drop one of them
            # (prefer to drop the one whose removal leaves the most even result).
            cyclic = angs + [angs[0] + 360.0]
            gaps = [cyclic[i + 1] - cyclic[i] for i in range(len(angs))]
            min_gap_idx = int(np.argmin(gaps))
            # Remove the element at the smaller-gap boundary
            angs.pop(min_gap_idx)
        all_angles = angs
        n_interpolated = 0
        n_detected = _N_WIRES
    else:
        # Gap-filling: use local median spacing to find gaps.
        angs = sorted(detected_angles)

        cyclic_angs = angs + [angs[0] + 360.0]
        spacings = [cyclic_angs[i + 1] - cyclic_angs[i] for i in range(len(angs))]
        median_sp = float(np.median(spacings))

        # A gap is a spacing that is suspiciously large — more than 1.5× the
        # median.  The number of missed wires in a gap of size G is
        # round(G / median_sp) - 1, clamped to ≥1.
        extra_angles: list[float] = []
        for i, sp in enumerate(spacings):
            if sp < 1.5 * median_sp:
                continue
            # How many wires are missing in this gap?
            n_miss = max(1, round(sp / median_sp) - 1)
            start_ang = angs[i % len(angs)]
            end_ang = cyclic_angs[(i + 1) % len(cyclic_angs)]
            if end_ang <= start_ang:
                end_ang += 360.0
            # Insert n_miss evenly-spaced interpolated angles inside the gap.
            for k in range(1, n_miss + 1):
                interp_ang = (start_ang + k * sp / (n_miss + 1)) % 360.0
                extra_angles.append(interp_ang)

        # Merge genuine + interpolated and track which are interpolated.
        # Use a parallel bool list: True = interpolated.
        merged_pairs = sorted(
            [(a, False) for a in angs] + [(a, True) for a in extra_angles],
            key=lambda t: t[0],
        )

        # Safety: clamp to exactly _N_WIRES — if gap arithmetic produced the
        # wrong count (rare edge cases), trim or pad uniformly.
        # When trimming, prefer to remove genuine angles at tight-spacing positions
        # (interpolated angles were placed to fill real gaps — keep them).
        _trim_pairs(merged_pairs, _N_WIRES)

        while len(merged_pairs) < _N_WIRES:
            merged_angs = [t[0] for t in merged_pairs]
            cyclic_m = merged_angs + [merged_angs[0] + 360.0]
            gaps_m = [cyclic_m[i + 1] - cyclic_m[i] for i in range(len(merged_angs))]
            max_idx = int(np.argmax(gaps_m))
            mid = (merged_angs[max_idx] + cyclic_m[max_idx + 1]) / 2.0 % 360.0
            merged_pairs.insert(max_idx + 1, (mid, True))

        all_angles = [t[0] for t in merged_pairs]
        n_detected = n_genuine
        # n_interpolated = 20 - n_detected per spec, clamped ≥0.
        # (gap arithmetic may displace a genuine endpoint during trimming, so the
        # actual count of non-genuine angles in the output can be slightly higher;
        # this the logical minimum — how many peaks were missing.)
        n_interpolated = max(0, _N_WIRES - n_genuine)

    # Project all angles to pixel endpoints on the double-ring ellipse.
    all_endpoints: list[tuple[float, float]] = []
    for deg in all_angles:
        a = np.deg2rad(deg)
        r = _ellipse_radius_at(double_ellipse, a)
        all_endpoints.append((float(cx + r * np.cos(a)), float(cy + r * np.sin(a))))

    return all_angles, all_endpoints, n_detected, n_interpolated


def detect_spokes(
    img_rgb: np.ndarray,
    bull_center,
    double_ellipse: dict,
    cam: int,
    *,
    triple_ellipse: dict | None = None,
    overlay_root=None,
) -> dict:
    """Detect the 20 sector-boundary wires and return their endpoints on the double ring.

    Parameters
    ----------
    img_rgb: uint8 RGB image.
    bull_center: (cx, cy) centre of the bull, from detect_rings().
    double_ellipse: outer-double ellipse dict from detect_rings().
    cam: camera index (used for overlay save only).
    triple_ellipse: if provided, use the triple-ring band for wire detection (better).
    overlay_root: dir to write the debug overlay under (default: CALIB_OUT).

    Returns
    -------
    dict with keys:
      'detected_angles_deg': measured peak angles (image deg), ordered; fit inputs.
      'detected_endpoints': same peaks projected onto the double ring (fit inputs).
      'detected_strengths': gradient magnitude at each peak.
      'n_detected': len(detected_*); genuine peaks kept for the solve.
      'n_interpolated': always 0 for the fit path — the solver never invents wires.
                              (Missing peaks ≠ fabricated correspondences.)
      'endpoints' / 'angles_deg' / 'genuine': always-20 display slots (fill for overlay only).
    Also saves {overlay_root or CALIB_OUT}/cam{cam}/overlays/stage2_wires.png
    (default: data/calibration_out/, gitignored — never the pinned data/calibration/).
    Magenta = measured peak, cyan = display-only fill.
    """
    gray = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    cx, cy = float(bull_center[0]), float(bull_center[1])
    H, W = gray.shape

    N = 360  # one sample per degree

    # Build angular brightness profile in the scoring band.
    # When the triple ellipse is available, sample only the triple-ring
    # band where coloured sectors are vivid; otherwise fall back to the
    # full radial range.
    prof = np.zeros(N)
    for deg in range(N):
        a = np.deg2rad(deg)
        rmax = _ellipse_radius_at(double_ellipse, a)
        if triple_ellipse is not None:
            r_inner = _ellipse_radius_at(triple_ellipse, a) * 0.70
            r_outer = rmax * 0.97
        else:
            r_inner = rmax * 0.08
            r_outer = rmax * 0.95
        if r_outer <= r_inner:
            prof[deg] = 255.0
            continue
        rs = np.linspace(r_inner, r_outer, 20)
        xs = (cx + rs * np.cos(a)).astype(int)
        ys = (cy + rs * np.sin(a)).astype(int)
        ok = (xs >= 0) & (xs < W) & (ys >= 0) & (ys < H)
        prof[deg] = gray[ys[ok], xs[ok]].mean() if ok.any() else 255.0

    # Angular gradient  |d(brightness)/d(angle)|  highlights wires.
    # Metal wires produce a rapid brightness transition between adjacent
    # coloured sectors, so each wire creates a peak in the gradient.
    grad = np.zeros(N)
    for d in range(N):
        grad[d] = abs(prof[(d + 1) % N] - prof[(d - 1) % N]) / 2.0

    # Smooth gradient over 3 degrees to reduce single-pixel noise.
    k = np.ones(3) / 3.0
    sm_grad = np.convolve(np.r_[grad[-2:], grad, grad[:2]], k, mode="same")[2:-2]

    # Find peaks: require ≥9° separation (absolute floor) so we cannot
    # pick two peaks from the same wire, and a prominence threshold to
    # reject tiny noise.
    peaks, props = find_peaks(sm_grad, height=15, distance=9, prominence=10)
    # Sort by angle; strengths travel with them (used to thin over-detections).
    order = np.argsort(peaks)
    peaks = peaks[order]
    strengths = sm_grad[peaks].astype(float)
    genuine_angles = [float(p) for p in peaks]
    genuine_strengths = [float(s) for s in strengths]

    # If the gradient found more than 20 peaks, keep the strongest 20 that still
    # cover the circle (greedy by strength with a min angular gap). The solver
    # accepts at most 20 measured rays.
    if len(genuine_angles) > _N_WIRES:
        genuine_angles, genuine_strengths = _thin_to_n(
            genuine_angles, genuine_strengths, _N_WIRES
        )

    # Fit inputs = measured peaks only. Gap-fill is for the overlay (and any
    # legacy caller that still wants 20 slots); it must NOT feed the homography.
    # Inventing one filler into a 19/20 set triples reprojection
    # because the filled ordering breaks correspondence with the model wires.
    measured_endpoints = [
        _endpoint_on_ellipse(double_ellipse, cx, cy, deg) for deg in genuine_angles
    ]

    all_angles, endpoints, n_detected, n_interpolated = _fill_gaps(
        list(genuine_angles), double_ellipse, cx, cy
    )
    # n_detected is the count of measured peaks we keep for the solve — not
    # whatever survived fill_gaps' trim (which can drop real peaks).
    n_detected = len(genuine_angles)
    # Interpolated means "invented into the fit". The solve no longer invents, so
    # this is 0 even when peaks are missing. Missing ≠ fabricated correspondence.
    n_interpolated = 0

    # Overlay: yellow rays, magenta = measured peak, cyan = fill (display only).
    genuine_set = set(genuine_angles)
    vis = img_rgb.copy()
    for deg, (ex, ey) in zip(all_angles, endpoints):
        cv2.line(vis, (int(cx), int(cy)), (int(ex), int(ey)), (255, 255, 0), 1)
        color = (255, 0, 255) if deg in genuine_set else (0, 255, 255)
        cv2.circle(vis, (int(ex), int(ey)), 4, color, -1)
    save_overlay(cam, "stage2_wires", vis, root=overlay_root)
    genuine_mask = [bool(deg in genuine_set) for deg in all_angles]

    return {
        # Display / legacy: always 20 slots (measured + fill).
        "endpoints": endpoints,
        "angles_deg": [float(d) for d in all_angles],
        "genuine": genuine_mask,
        # Fit inputs: measured peaks only, ordered by image angle.
        "detected_angles_deg": [float(d) for d in genuine_angles],
        "detected_endpoints": measured_endpoints,
        "detected_strengths": genuine_strengths,
        "n_detected": n_detected,
        "n_interpolated": n_interpolated,
    }
