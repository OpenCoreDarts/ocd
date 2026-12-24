# Checkerboard capture runbook

Goal: produce real per-camera intrinsics (`calibration/intrinsics/cam{0,1,2}.json` = focal length +
lens distortion) for the board. This is the one manual step on the board; the solve after it is code.

The solver recovers a known camera to better than 0.2%, and the printed pattern detects.
`/dev/video0`, `/dev/video2` and `/dev/video4` are cam0, cam1 and cam2 only when the cameras
were enumerated in that order. Check the picture if they were not.

---

## What you need
- The printed checkerboard: print **`calibration/checkerboard/checkerboard_9x6_A4.pdf`** on A4,
  **matte** paper (no glossy glare), **at 100 % / Actual Size (not Fit-to-Page)** so the squares stay
  square — verify with a ruler: 4 squares = 100 mm (each square = 25 mm). Tape it **flat** to rigid
  backing (clipboard / stiff cardboard). Flatness matters most.
- **Can't print? Use a tablet** — display `checkerboard_9x6_tablet_2560x1600.png` full-screen (gallery
  app, **max brightness, lock to landscape, disable auto-dim/screen-timeout**). A screen is flatter than
  any print, but it's glossy: **dim the room and angle the tablet so no light/window reflects into the
  camera** (glare is the only real downside). If you see shimmer (moiré) in the camera, change distance
  slightly. The PNG is pixel-square, so as long as it's shown un-stretched the squares stay square.
  (Sized for a 2560×1600 screen; any tablet works — just don't stretch the image.)
- Good, even lighting on the board. No strong glare.

---

## Step 1 — free the cameras (both services)
The board software (`ocd-core`) is holding the cameras, and the capture script only stops `autodarts`. So:
```bash
ssh pi@<board-ip>          # or pi@board.local
sudo systemctl stop ocd-core
```
(The capture script stops/restarts `autodarts` itself. `ocd-core` stays stopped — start it again at
the end if you want to play.)

## Step 2 — capture, one camera at a time (~25 frames each)
Run from the install dir; frames go to your home dir. **Stand in front of the camera you're capturing**
and move the board (see Tips). It's headless (no preview) — just watch the printed `captured N/25`.
```bash
cd /opt/ocd-core
python3 calibration/checkerboard/capture_pi.py --device /dev/video0 --out ~/cb-frames/cam0 --count 25
python3 calibration/checkerboard/capture_pi.py --device /dev/video2 --out ~/cb-frames/cam1 --count 25
python3 calibration/checkerboard/capture_pi.py --device /dev/video4 --out ~/cb-frames/cam2 --count 25
```
It only saves **sharp + pose-diverse** frames, so 25 saved = 25 good poses. `Ctrl-C` stops early
(≥15 is usually fine, ≥10 is the minimum). It restarts `autodarts` automatically when each run exits.

## Step 3 — solve the intrinsics
```bash
cd /opt/ocd-core
python3 calibration/checkerboard/calibrate_intrinsics.py --frames ~/cb-frames/cam0 --cam 0 --out-dir ~/cb-intrinsics
python3 calibration/checkerboard/calibrate_intrinsics.py --frames ~/cb-frames/cam1 --cam 1 --out-dir ~/cb-intrinsics
python3 calibration/checkerboard/calibrate_intrinsics.py --frames ~/cb-frames/cam2 --cam 2 --out-dir ~/cb-intrinsics
```
Each writes `~/cb-intrinsics/cam{N}.json` and prints a summary (because `/opt/ocd-core` is
root-owned and read-only on packaged boards; from a writable source checkout you may omit
`--out-dir` to write into `calibration/intrinsics/`).

**Accept if:** `RMS < ~0.5 px` (it warns above 1.0), `k1` is **negative** (barrel), and the principal
point sits near the image centre. Focal length comes out of the varied poses. Do not expect the
940 fallback in `calibration/intrinsics.py`. Measured range and why these files do not change the
board warp: [`LENS_DISTORTION_SCOPE.md`](../../docs/LENS_DISTORTION_SCOPE.md). If RMS is high or
it says "need ≥ 10 frames" → recapture that camera with **more pose variety** (Step 2) and re-solve.

## Step 4 — copy the files, then play again
The three `cam{N}.json` files are that board's intrinsics. A packaged board
reads `/var/lib/ocd-core/intrinsics/cam{N}.json` (or
`$DT_DATA_DIR/intrinsics/` when that is set). Copy them there, then start
the trainer:
```bash
sudo mkdir -p /var/lib/ocd-core/intrinsics
sudo cp ~/cb-intrinsics/cam0.json ~/cb-intrinsics/cam1.json ~/cb-intrinsics/cam2.json \
    /var/lib/ocd-core/intrinsics/
sudo chown -R opendarts:opendarts /var/lib/ocd-core/intrinsics
sudo systemctl start ocd-core
```
A source checkout can also keep the files in `calibration/intrinsics/`.

---

## Tips — pose variety is the whole game
The reason this needs a checkerboard (not the dartboard) is that focal length can only be recovered from
**varied, non-flat poses**. So as you move the board for each camera:
- **Tilt it** — lean the board left/right and top/bottom, ~20–45°. This is the most important part.
- **Vary distance** — some close, some far.
- **Cover the frame** — corners *and* centre, not just the middle.
- Keep the whole 9×6 grid visible, hold steady ~1 s (avoid motion blur).
- Don't just hold it flat and centred — that's the degenerate case that fails.

## Troubleshooting
- `(no board detected)` → whole board must be in view, flatter, better lit, not too far/oblique.
- `blurry (… skipping)` → hold steadier / add light.
- `Could not open camera` → something still holds it: `sudo systemctl stop ocd-core autodarts`, re-run.
- Solve says too few frames / high RMS → recapture with more tilt + depth variety.
- If one camera's picture still looks wrong after the copy, the device-to-camera
  mapping for that unit may be swapped. Swap that camera's intrinsics file and solve again.
