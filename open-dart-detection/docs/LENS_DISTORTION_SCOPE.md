# Lens distortion — measured, and not the scoring error

Lens distortion on the cameras in use (fixed-focus GXIVISION OV9732) is too small to explain
homography reprojection or scoring error. The residual is tip perception and parallax: the
dart stands off the board plane. Undistorting the board points does not meaningfully tighten
the homography.

## What was measured

A checkerboard at many non-coplanar poses (Zhang's method), 25 frames per camera:

| | result |
|---|---|
| checkerboard RMS | 0.31 / 0.45 / 0.58 px |
| focal length | fx ≈ 718–754, not the assumed 940 (principal point also off 640, 360) |
| distortion inside the board region | 3.5–4.9 px, about 2–3 mm |
| homography reprojection after undistort | cam0 8.17 → 8.01 mm, cam1 15.45 → 15.26 mm, cam2 30.44 → 30.29 mm |

The homography already absorbs focal length, so these intrinsics do not change the
production warp. They matter for triangulation and other metric uses. High-order distortion
terms extrapolate past the image corners, where the checkerboard has no coverage. Do not
undistort a full frame with them unclamped.

The same conclusion shows up without a checkerboard. A homography preserves straight lines,
so leftover curvature of a wire is distortion:

- sweeping radial coefficients and re-fitting the homography moved reprojection by about
  half a millimetre (cam0 8.2 → 7.7 mm, cam2 30.4 → 29.2 mm);
- raw wire curvature dropped by a fraction of a pixel, and the best coefficient ran to the
  edge of the sweep — a fit to edge noise, not a radial signal;
- the ring radii already fit to about 1 mm, while the three cameras still disagree on where
  a tip is.

Intrinsics cannot be solved from the planar board alone. Coplanar points are degenerate
(`cv2.calibrateCamera` returned a nonsense focal length). The estimated `fx ≈ 940` and zero
distortion in `calibration/intrinsics.py` are that fallback. The warp is a homography only.

Per-number crops do not pick the board's rotation. A person confirms it. See
[`CALIBRATION_ORIENTATION.md`](CALIBRATION_ORIENTATION.md).

## How to reproduce

The tooling is `calibration/checkerboard/`:

- `capture_pi.py` keeps frames that are sharp and at least 40 px of pose change apart;
- `calibrate_intrinsics.py` runs `findChessboardCorners`, `cornerSubPix` and
  `cv2.calibrateCamera`, and writes a local `calibration/intrinsics/cam{N}.json`
  (`intrinsic_matrix`, `distortion_coef`, `rms_reproj_px`, `image_size`);
- the printed pattern is `checkerboard_9x6.png`;
- the steps are in [`../calibration/checkerboard/RUNBOOK.md`](../calibration/checkerboard/RUNBOOK.md)
  and [`../calibration/checkerboard/README.md`](../calibration/checkerboard/README.md).

A synthetic check of the solver recovers a known camera to better than 0.2%. Accept a real
solve when `rms_reproj_px` is under about 0.5 px and `fx`, `cx`, `cy` are in a plausible
range for this sensor.

Calibrate each camera. Manufacturing variation is per unit. A profile from one camera can
start another of the same model; it is not a substitute for that unit's own solve.

`load_for_camera` reads a local solve when one is present, and otherwise uses the
generic OV9732 estimate. The homography path does not undistort, and the measurement
above is why it stays that way.
