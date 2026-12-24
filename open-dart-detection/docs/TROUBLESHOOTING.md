# Troubleshooting

Common problems on an Open Core Darts board and the central service, with fixes. For how things are
wired see [`ARCHITECTURE.md`](ARCHITECTURE.md). First stop for
anything is the log:

```bash
journalctl -u ocd-core -f              # the board software
journalctl -u autodarts -f             # autodarts v1, a system unit (it should come back when the trainer stops)
# autodarts v2 is a user unit: `systemctl autodarts` cannot see it. Ask the helper instead:
sudo /usr/lib/ocd-core/autodarts-ctl is-active
```

---

## Camera contention with autodarts

**Symptom:** the trainer shows no/black frames, FPS is 0, or autodarts errors after you start the
trainer.

**Cause:** the trainer and autodarts both want exclusive access to the 3 USB cameras. They cannot
run at once. By design, `ocd-core.service` stops autodarts through `autodarts-ctl` in
`ExecStartPre` and starts it again in `ExecStopPost`. That helper covers both a v1 system unit
and a v2 user unit; plain `systemctl stop autodarts` misses v2.

**Fix:**
- Don't run both. Start the trainer with `ocd-core` (or `sudo systemctl start ocd-core`) and
  let it own the cameras; `sudo systemctl stop ocd-core` hands them back to autodarts.
- If autodarts didn't restart after you stopped the trainer:
  `sudo /usr/lib/ocd-core/autodarts-ctl start`.
- If cameras stay busy after a crash, find the holder and clear it:
  `sudo fuser /dev/video0` / `sudo /usr/lib/ocd-core/autodarts-ctl stop` then start the trainer fresh.
- Don't add `--no-autodarts-control` *and* expect the service to manage autodarts — under systemd
  the service owns the hand-off; the flag is for running from a checkout.

## Wrong camera device paths

**Symptom:** "no frames", only some cameras show, or the wrong views.

**Cause:** `DT_DEVICES` doesn't match the board's actual nodes (USB cameras usually enumerate on
**even** `/dev/videoN`: 0, 2, 4).

**Fix:** list them and update `/etc/ocd-core/config.env`:

```bash
v4l2-ctl --list-devices
# set e.g. DT_DEVICES=0:/dev/video0,1:/dev/video2,2:/dev/video4
sudo systemctl restart ocd-core
```

By-id paths (`/dev/v4l/by-id/...usb-0c45:1915...`) are fine — the parser splits on the first colon.

## Low / dropping FPS

**Symptom:** sluggish motion detection, FPS well under 30 in `/poll` (visible via the debug view).

**Causes & fixes:**
- **USB autosuspend / undersized usbfs buffer.** Set `usbcore.autosuspend=-1`,
  `usbcore.usbfs_memory_mb=256`, and `uvcvideo` `quirks=128` (direct-connected
  cameras). Verify:
  `cat /sys/module/usbcore/parameters/autosuspend` (`-1`),
  `cat /sys/module/usbcore/parameters/usbfs_memory_mb` (`256`),
  `cat /sys/module/uvcvideo/parameters/quirks` (`128`).
- **The closed app's 30→10 drop** (the driver still reports 30) is separate from the trainer and
  the same hardware. The trainer's own half-rate mode is in `docs/PERFORMANCE_PI.md`.
- **Thermals / CPU.** `vcgencmd measure_temp`; the encode/upload work is already pinned to the lowest
  priority (`nice 19`) so it can't starve capture, but a hot or throttled Pi still drops frames.
- **Cameras on a hub.** Connect the 3 cameras directly to the Pi's USB ports (no hub); `quirks=128`
  is for direct-connected cameras only.

## False takeouts / motion misfires (hands-free)

**Symptom:** a hand passing the board starts a new visit, or real darts aren't detected.

**Cause:** the motion thresholds in `trainer/params.py` and `trainer/monitor.py` don't suit this
board's lighting. The defaults (`_EMPTY_THRESH=30`, `_THROW_THRESH=35`, monitor `motion_thresh=40`) were chosen
on one board.

**Fix:**
- Use **solid** idle LED colors, not breathing/pulsing effects — pulsing light reads as motion (a
  long-standing autodarts gotcha too).
- Watch the live motion view at `http://<board-ip>:8788/debug` (changed pixels in red, with the count)
  and read the `[monitor] motion start / THROW event (peak N px)` log lines to pick thresholds.
- Re-reference is self-healing: a takeout re-captures the empty board, and a "visit full + stale ref"
  forces a re-reference, so a one-off misfire recovers on the next pull.
- As a fallback, start the trainer with `--no-monitor` and use the manual **Detect** button.

## Calibration drift

**Symptom:** scores are systematically off (e.g. consistently one ring/sector out) after the board
or a camera was bumped, or after re-mounting.

**Cause:** the per-camera board-plane homography no longer matches reality. The model warps frames to
board-space using `calibration.json`; if the board moved, the warp is wrong.

**Fix:** use the in-app **Calibrate** button (or `POST /calibrate`). On an **empty** board it
re-grabs + averages empty-board frames, re-derives each camera's homography, writes the new
`calibration.json` into the writable `trainer-data/calibration/`, and the `ModelThrowSource` reloads
it live (no restart). Notes:
- It refuses mid-visit (HTTP 409 "board not empty") — pull all darts first.
- Calibration is per-board and is NOT bundled in the Debian package. Running **Calibrate** writes
  your board's `calibration.json` files into the writable data directory (`trainer-data/calibration/`
  or `/var/lib/ocd-core/calibration/`), so calibration never touches read-only `/opt` and
  survives package upgrades.
- Watch the response `reproj_mm` per camera — a large reprojection error means the board/wires
  weren't cleanly detected (lighting, occlusion); fix the view and re-run.

## The model isn't loading (it falls back to manual tap)

**Symptom:** the UI shows manual-tap mode / `has_model: false` even though you set `--model-weights`;
log says "no model file yet — manual-tap mode".

This is **graceful degradation**, not a crash — play continues with the tap. Common causes:
- **No model file yet.** Official Debian packages bundle the scoring models (`tipnet.onnx`,
  `wire_refiner.onnx`, `percam_tipnet.onnx`). A source checkout does not include `.onnx` files in
  git — download them into `data/` (see `INSTALL.md`) or pass `--model-weights`. If `--central-url`
  is set, the OTA poller can also download updates within `DT_MODEL_POLL_S` (default 900 s) and
  hot-swap them in.
- **The scoring library is missing.** The board package includes it. Reinstall
  `ocd-core` and `ocd-core-deps`, then restart the service. A source checkout
  follows README "Build from source". Manual-tap works without the library.
- **Calibration missing.** `ModelThrowSource` needs the 3 `calibration.json` files; without them it
  can't warp to board-space. Open the UI on an empty board, press **Calibrate**, and confirm the
  board orientation (or restore a board backup).
- **Permissions.** OTA writes the model to the writable `--out-dir`, not `/opt` (root-owned). If the
  service user can't write `trainer-data/`, fix ownership:
  `sudo chown -R opendarts:opendarts /var/lib/ocd-core`.

## Central server offline / leaderboard empty / pending grows

**Symptom:** `outbox_pending` in `/status` keeps climbing; leaderboard looks stale; the central
dashboard isn't updating.

This is expected and safe — the trainer is **local-first and offline-tolerant**:
- Every highscore/throw/elo is written to the durable on-disk `Outbox` (`trainer-data/outbox/`) first
  and uploaded by a background worker; the game loop never blocks on the network.
- When the server comes back, the outbox **drains automatically** (the worker retries on wake / every
  5 s). Uploads are idempotent on `capture_id`, so retries can't duplicate or corrupt data.
- The leaderboard falls back to the last cached central value, then to the file-backed
  `LocalLeaderboard` — so the board always shows a leaderboard.

**Check the server side** if it never drains:
- Reachability + auth: `curl -H "Authorization: Bearer <read-token>" https://<host>/dataset/v1/leaderboard?mode=count_up`.
- If the stats server is out of disk, uploads fail until space is freed on that server. The board
  keeps the throws in its outbox until they go through.
- Token mismatch shows as 401/403 in the trainer log. The board token in the config file
  (`/etc/ocd-core/config.env`) must be the service's **write** token. Never pass the token
  on the command line.
- The first enroll of a chosen id is the one that sticks. Leave `DT_RIG_ID` at the default the
  installer derives. A stored `.rig-id` is kept across upgrades. Changing the id after enroll
  makes uploads fail with 403.

Ramdisk-staged frames for un-sent throws are spilled to durable SD (`trainer-data/spill/`) before the
worker gives up, so an offline reboot can't lose them.

## Port already in use / can't reach the UI

- **`Address already in use` on 8788:** another instance is running, or autodarts/UI uses the port.
  `sudo systemctl restart ocd-core`, or change `DT_PORT` in `/etc/ocd-core/config.env`.
- **Can't reach `http://<board-ip>:8788`:** confirm the service is up (`systemctl status ocd-core`),
  the IP (`hostname -I`), and that the tablet is on the same LAN / firewall allows the port. The
  `ocd-core` launcher prints the exact URL.

## pydantic / fastapi import errors at start

**Symptom:** the service crashes on boot importing pydantic/fastapi.

**Cause:** the board package includes the libraries the trainer imports. A board does not
install them with pip.

**Fix:** on a board, reinstall `ocd-core` and `ocd-core-deps`, then
`sudo systemctl restart ocd-core`. A source checkout follows README "Build from source".

## Running from a checkout doesn't behave like the Pi

Use the dev flags so it doesn't fight for cameras or autodarts:

```bash
cd open-dart-detection
python3 -m trainer --no-autodarts-control --no-monitor   # UI at :8788, manual-tap, no cameras
python3 -m pytest trainer/tests -q
python3 -m pytest trainer/games/tests -q
python3 -m pytest trainer/stats/tests -q
python3 -m pytest ocd_dartswitch/tests -q
python3 -m pytest calibration/tests -q
```

The whole flow is dependency-injected (`trainer.server.create_app(...)` takes capture/model/submitter
as args), so tests and the examples in `examples/` run with nothing but the repo on the path.

## Which user does the board run as?

`opendarts` — its own system user, created by the package, identical on every board. **Your Pi
username does not matter and there is nothing to configure.**

It is deliberately least-privileged: it is in the `video` group (all `/dev/video*` needs — they are
`root:video 0660`). Root is limited to the commands in the two sudoers files. Nothing else.

`/etc/sudoers.d/ocd-core`:

- `/usr/lib/ocd-core/autodarts-ctl start`
- `/usr/lib/ocd-core/autodarts-ctl stop`
- `/usr/bin/systemctl start autodarts`
- `/usr/bin/systemctl stop autodarts`
- `/usr/bin/systemctl restart autodarts`
- `/usr/bin/systemctl reset-failed autodarts`
- `/usr/lib/ocd-core/caller-user enable *`
- `/usr/lib/ocd-core/caller-user disable *`

`/etc/sudoers.d/ocd-dartswitch`:

- `/usr/lib/ocd-dartswitch/autodarts-ctl start`
- `/usr/lib/ocd-dartswitch/autodarts-ctl stop`
- `/usr/lib/ocd-dartswitch/autodarts-ctl is-active`
- `/usr/lib/ocd-dartswitch/autodarts-ctl which`
- `/usr/bin/systemctl start ocd-core`
- `/usr/bin/systemctl stop ocd-core`
- `/usr/bin/systemctl poweroff`
- `/usr/bin/systemctl reboot`

**Do not edit `/lib/systemd/system/ocd-core.service`.** It is not a conffile: `apt upgrade`
silently reverts anything you change there. Use `sudo systemctl edit ocd-core` if you must
override something — that lives in `/etc` and survives.

## Where the board writes

Durable data lives in `/var/lib/ocd-core` (`2750`, group `opendarts`; your login user is added
to that group at install, so `ls`/`rsync` over SSH still work). The directory is not group-writable,
so a login user cannot replace a private file there. It holds calibration, highscores, the outbox
of throws not yet uploaded, and the auto-updated model.

Everything disposable — camera frames, calibration debug overlays, the event log that gets shipped
to central — stages on a **ramdisk** (`/dev/shm/ocd-core`). microSD cards wear out and none of
that needs to survive a reboot. If central is unreachable, un-uploaded frames spill to
`/var/lib/ocd-core` so a reboot cannot lose them.

## "✓ feedback sent" but nothing arrives

The 💬 button (also on the Calibrate and Confirm-orientation screens) ships your report through
the outbox to the central server. A board with **no central configured** has no outbox, and says
so plainly. If you see that message, set `DT_CENTRAL_URL` and `DT_CENTRAL_TOKEN` in the config file
(`/etc/ocd-core/config.env`). Never pass the token on the command line (or in `DT_EXTRA`).

## A household pass cannot be removed from this screen

**Symptom:** Remove on a household member is refused, and the board has no PIN.

**Cause:** the key for that pass lives only in the browser that added the member. Another tablet, the same tablet opened by IP instead of the board name, or cleared site data does not have it.

**Fix:** end the pass from the member's phone, or set a PIN and remove them as an admin. A pass made before the board kept that key, or restored without it, can still be ended from any device on a board with no PIN.

## The first hello call creates the board key

`GET /api/control/v1/hello` is open on the network. On a board that has no key yet, that call creates the board key and writes the resident passes for people who live here.
