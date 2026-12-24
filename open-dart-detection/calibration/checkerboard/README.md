# Checkerboard Intrinsic Calibration

Captures per-camera checkerboard frames on the Pi and computes real intrinsics
(K + distortion). Those values matter for triangulation and other metric uses.
They do not change the production warp, and they are not a scoring fix: see
[`docs/LENS_DISTORTION_SCOPE.md`](../../docs/LENS_DISTORTION_SCOPE.md).

## What you need

- A printed copy of `checkerboard_9x6.png` (9×6 inner corners, any print
  size — A4/Letter works fine).  Glue or tape it flat onto a rigid backing
  (cardboard, thin wood, acrylic).  A flat board is critical; a warped print
  will corrupt the calibration.
- The Pi online. The packaged board runs as `opendarts` (see
  `packaging/ocd-core/ocd-core.service`); log in as the board
  administrator and run the capture as that user, or from a source checkout
  as the user who owns the tree.
- OpenCV: a packaged board uses `python3-opencv`; a source checkout uses
  `opencv-contrib-python-headless` from `requirements.txt`.

## Device → camera index mapping

| V4L2 device  | cam index |
|--------------|-----------|
| `/dev/video0`| `cam0`    |
| `/dev/video2`| `cam1`    |
| `/dev/video4`| `cam2`    |

`/dev/videoN` follows USB port order at boot. If the cameras are not in that
order, check the picture: the board's orientation in the frame is the camera
index, not the device number. Prefer `/dev/v4l/by-path/` so a reboot cannot
renumber them. See [PERFORMANCE_PI.md](../../docs/PERFORMANCE_PI.md).

## Step-by-step

### 1. Print and prepare the checkerboard

Print `calibration/checkerboard/checkerboard_9x6.png` at maximum size on a
flat, rigid surface.  Ensure the white border is visible.

### 2. SSH to the Pi

```bash
ssh <admin>@<board-ip>
# packaged board: sudo -u opendarts -H bash
cd /opt/ocd-core          # packaged board; a source checkout uses its own path
```

### 3. Capture frames — one camera at a time

Stop the board software before capturing, and start it again at the end. A packaged
board keeps the `ocd-core` unit disabled and changes mode through the Dart Switcher:

```bash
curl -sS -H 'Content-Type: application/json' -d '{"mode":"off"}' http://127.0.0.1:8090/api/mode
```

A source checkout, or a board whose `ocd-core` unit is enabled, uses the service:

```bash
sudo systemctl stop ocd-core
```

The capture script stops `autodarts.service` automatically and restarts it on
exit (even on Ctrl-C).

```bash
python3 calibration/checkerboard/capture_pi.py \
    --device /dev/video0 --out /tmp/calib/frames/cam0 --count 25 --pattern 9x6

python3 calibration/checkerboard/capture_pi.py \
    --device /dev/video2 --out /tmp/calib/frames/cam1 --count 25 --pattern 9x6

python3 calibration/checkerboard/capture_pi.py \
    --device /dev/video4 --out /tmp/calib/frames/cam2 --count 25 --pattern 9x6
```

**What to do while the capture is running**  
Move the checkerboard slowly through the camera field of view:
- Fill the corners and centre of the frame.
- Vary the distance (closer and farther from the camera).
- Tilt the board left/right and up/down; rotate it ~30° each way.
- Hold the board steady for a moment — the script skips blurry frames.
- Aim for varied poses, not repeated positions.

The script only saves frames when the board is detected, the image is sharp,
and the pose is sufficiently different from the previous saved frame (≥40 px
mean corner displacement).  Console output shows progress.

Target: **20–30 usable frames** per camera with diverse poses.

### 4. Copy frames to your development machine (optional)

If you want to run calibration off-Pi:

```bash
scp -r <admin>@<board-ip>:/tmp/calib/frames /tmp/calib/
```

### 5. Run calibration — one camera at a time

Can run on the Pi or any machine with OpenCV. From open-dart-detection/:

```bash
python3 -m calibration.checkerboard.calibrate_intrinsics \
    --frames /tmp/calib/frames/cam0 --cam 0 --pattern 9x6 --out-dir ~/cb-intrinsics

python3 -m calibration.checkerboard.calibrate_intrinsics \
    --frames /tmp/calib/frames/cam1 --cam 1 --pattern 9x6 --out-dir ~/cb-intrinsics

python3 -m calibration.checkerboard.calibrate_intrinsics \
    --frames /tmp/calib/frames/cam2 --cam 2 --pattern 9x6 --out-dir ~/cb-intrinsics
```

Each run writes `~/cb-intrinsics/cam{N}.json`. The directory is created on use.
On a packaged board `/opt/ocd-core` is read-only, so `--out-dir` is required.
From a writable source checkout, omit `--out-dir` to write `calibration/intrinsics/`,
which is also created on use. The script prints:

```
RMS = 0.43 px
fx=951.23  fy=949.87  cx=637.41  cy=358.92
dist = [-0.082  0.041  0.001 -0.002  0.000]
```

**Target: RMS < 1.0 px.**  If the RMS is higher, recapture with more varied
poses or check that the board is truly flat.

### 6. Put the files where the board reads them

Copy `~/cb-intrinsics/cam0.json`, `cam1.json` and `cam2.json` to the board's
writable data folder. A packaged board reads
`/var/lib/ocd-core/intrinsics/cam{N}.json` (or `$DT_DATA_DIR/intrinsics/`
when that is set). A source checkout can also keep them in
`calibration/intrinsics/`. The packaged path needs root to create the folder:

```bash
sudo mkdir -p /var/lib/ocd-core/intrinsics
sudo cp ~/cb-intrinsics/cam0.json ~/cb-intrinsics/cam1.json ~/cb-intrinsics/cam2.json \
    /var/lib/ocd-core/intrinsics/
sudo chown -R opendarts:opendarts /var/lib/ocd-core/intrinsics
```

Start the board software again after the copy. On a packaged board:

```bash
curl -sS -H 'Content-Type: application/json' -d '{"mode":"trainer"}' http://127.0.0.1:8090/api/mode
```

Otherwise `sudo systemctl start ocd-core`. Do not commit a board's own
intrinsics unless that is the checkout's calibration anchor.

## Quality targets

| Metric | Target |
|--------|--------|
| Frames captured per camera | 20–30 |
| RMS reprojection error | < 1.0 px (ideal < 0.5 px) |
| fx range (OV9732 at 1280×720) | ~900–1000 px |
| Distortion k1 (barrel) | typically −0.05 to −0.15 |

## Troubleshooting

- **"No board detected"** — ensure the full 9×6 inner corner grid is visible
  and well-lit; check that the printed corners are sharp.
- **High RMS (>2 px)** — the board may be warped, or too few varied poses
  were captured.  Re-print on a rigid backing and recapture.
- **Camera won't open** — confirm the V4L2 device path with
  `v4l2-ctl --list-devices` on the Pi.
- **Camera won't open, and the board software is still running** — stop it first
  (the mode switch on a packaged board, or `sudo systemctl stop ocd-core`).
- **autodarts not restarting after capture** — run
  `sudo systemctl start autodarts` manually.
- **The board software still stopped after the copy** — start it again, as above.
