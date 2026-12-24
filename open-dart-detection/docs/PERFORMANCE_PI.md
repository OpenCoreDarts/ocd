# Performance — the board computer

Where the milliseconds go on the computer that runs the cameras. The browser half is
[`PERFORMANCE_TABLET.md`](PERFORMANCE_TABLET.md).

## How to measure

Set `DT_PERF=1` in `/etc/ocd-core/config.env` and restart, then `GET /perf`. `stages` is a
per-stage p50/p95/share profile of the capture loop. `GET /status` reports live per-camera
delivered frames per second.

Turn it off when the measurement is done. It is a diagnostic, not a permanent setting.

Wait about 30 seconds after the cameras open before reading a rate. Immediately after a
restart all three can sit near 15 fps while auto-exposure settles, and then hold 30.
`trainer/__main__.py` notes that window. A reading inside it is not a measurement.

## A camera can open at half rate and stay there

One camera can deliver about 15 fps for the life of the process while the other two deliver
30. `v4l2-ctl --get-parm` still reports the negotiated 30 fps, and the camera offers no 15 fps
mode at 720p. A variance-free half rate (p95 almost equal to p50, about 65 ms) looks
configured. It is a USB isochronous configuration latched at open. Reopening the devices
clears it: the same camera went from p50 65.21 ms (14.9 fps) to 31.97 ms (29.9 fps) with no
cable moved. Check `/status` before treating a stable half rate as a bad cable.

The same latch parks a camera near 20 fps, which a cut at 0.6 of the peer rate (18 fps) never
sees, and a flap between 16 and 23 fps resets a long persistence timer. The watchdog now
enters at 0.85 of the peers (about 25.5 fps), leaves at 0.90 (about 27 fps), and persists for
10 seconds (one tick). 20 fps against 30 is low, then half rate. A flap between 16 and 26 fps
does not reset the timer. 27 fps from a healthy camera stays ok. `DT_CAM_HALFRATE_FRAC`,
`DT_CAM_HALFRATE_RECOVER_FRAC` and `DT_CAM_HALFRATE_PERSIST_S` override the three numbers.
A reopen still happens only while the board is quiet, at most three tries.

## Healthy capture

Measured with the trainer idle, three cameras, 1280×720:

| stage | p50 | p95 |
|---|---:|---:|
| `read.cam0` | 31.91 ms | 35.93 ms |
| `read.cam1` | 31.97 ms | 36.00 ms |
| `read.cam2` | 31.92 ms | 35.94 ms |
| `warp.camN` | ~1.5–1.7 ms | ~1.8–2.6 ms |
| `persist` | ~657 ms | ~794 ms |

Reads are frame-bound (about 33 ms is one frame at 30 fps). `persist` runs once per committed
throw, off the detection path.

## Bind cameras by USB path

`DT_DEVICES` maps channel to device. Use `/dev/v4l/by-path/...`, not `/dev/videoN`.
`/dev/videoN` is assigned in bus order at boot, so moving one camera renumbers the others and
channel 0 silently receives a different camera. Wrong channel order is a large, silent drop
in exact score; see [`RIG_FRAME.md`](RIG_FRAME.md).

`by-id` cannot tell these cameras apart: all three report serial `SN0001`. `by-path` binds
the socket. Moving a camera then fails loudly (device not found) instead of scoring through
the wrong eye. The parser splits on the first colon (`split(":", 1)`), so a path that
contains colons is one device.

Example, one line in the config file:

```
DT_DEVICES=0:/dev/v4l/by-path/platform-xhci-hcd.0-usb-0:1:1.0-video-index0,1:/dev/v4l/by-path/platform-xhci-hcd.0-usb-0:2:1.0-video-index0,2:/dev/v4l/by-path/platform-xhci-hcd.1-usb-0:1:1.0-video-index0
```

On a Pi 5 the three cameras can sit on two USB 2 root hubs, so one hub always hosts two.
That sharing was checked against the half-rate latch and was not the cause. Moving a camera
changes which pair shares a hub. It does not remove the need for a path binding.

## Raw JPEG capture — `DT_RAW_CAPTURE`

Default on since trainer 0.11.16. `DT_RAW_CAPTURE=0` opts out.

Each camera's `cap.read()` otherwise decodes every 720p frame to BGR (about 5.4 ms) at 30 fps.
The continuous consumer is a 320×180 motion plane at 20 Hz, so most of that decode is unused.
With the flag, `cap.read()` returns the camera's JPEG
(`CAP_PROP_FORMAT=-1`, then `CAP_PROP_CONVERT_RGB=0` — the order matters; without
`FORMAT=-1` this build ignores the property and delivers nothing at full CPU). The motion
path decodes a quarter-scale gray (about 1.63 ms, libjpeg's DCT-domain scale, which lands on
the motion plane). Full BGR is decoded on demand (events, flight, calibration, `latest()`).

Camera-JPEG storage (`DT_FRAME_STORE=jpeg3`, default since 0.11.15) needs those bytes. Without
them every camera falls back to the lossless picture.

Measured with the full `CameraMonitor`, three cameras, idle board, 40-second windows:

| mode | CPU (one core) | fps |
|---|---:|---:|
| decoded every frame | 45.7% | 30/30/30 |
| raw passthrough | 9.3% | 30/30/30 |

Each camera is probed at open. A backend that ignores the property stays on decoded frames.
One that breaks delivery is re-opened in decoded mode. A corrupt JPEG is skipped. Motion
counts stay in the same range as the old resize (idle noise floor 0 on both; a dart-sized
blob within 4% on the frames that were compared). Thresholds are still per board.

Stopping `ocd-core` can restart another scoring service that was configured to take the
cameras back (`ExecStopPost`). Stop that service too, or the next open is busy and delivers
0 fps. `fuser` on the video devices confirms they are free.

## Moved-camera check

The per-round check in [`DETECTION.md`](DETECTION.md) is cheap beside capture. On a Pi 5,
trainer idle, `nice 19`, three stored frames: ring score 13.2 ms for three cameras, dark
guard 5.6 ms, registration against the previous reference (`cv2.phaseCorrelate`, the board
box) 55.9 ms. About 75 ms a round on the `camera-fit` worker (per-thread `nice 19`, idle
exit after 30 s), about 0.1% of one core at a round a minute. The best-shift search that
reports how far a camera moved (300 ms) runs once, when the alarm fires. The previous
reference is written as a gray JPEG at most every `DT_CAMFIT_SAVE_S` (300 s). Off:
`DT_CAMFIT=0`. Its own p50 is in `pipe.camera_fit.stats`, and each `camera_fit` decision-log
row carries `ms`.

## Tip-contact inference

`propose` (ONNX, CPUExecutionProvider) costs about 51 ms at 1 thread and about 27 ms at 4
threads on a Pi 5, once per throw, so under 1% of a core at playing speed. An int8 build
reached 19 ms and moved tips by sector-sized amounts on ambiguous throws (max 158 mm). That
is a model change. It is not shipped.
