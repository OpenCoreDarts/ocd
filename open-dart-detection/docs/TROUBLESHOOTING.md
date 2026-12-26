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

**Cause:** the trainer and autodarts both want exclusive access to the 3 USB cameras, so they cannot run at
once. Starting `ocd-core.service` stops autodarts, and stopping it starts autodarts again.

It does that through a helper, `autodarts-ctl`, which knows both a v1 system unit and a v2 user unit.
`systemctl` on its own misses v2.

**Fix:** run one of the two. Start the trainer, and it takes the cameras; stop it, and autodarts gets them back:

```bash
sudo systemctl start ocd-core
sudo systemctl stop ocd-core
```

Autodarts didn't come back after you stopped the trainer:

```bash
sudo /usr/lib/ocd-core/autodarts-ctl start
```

The cameras stay busy after a crash. See who holds them, clear it, and start the trainer again:

```bash
sudo fuser /dev/video0
sudo /usr/lib/ocd-core/autodarts-ctl stop
sudo systemctl start ocd-core
```

`--no-autodarts-control` is for running from a checkout. Under systemd the service owns the hand-off.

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

**USB autosuspend, or a usbfs buffer that is too small.** These settings suit cameras that are connected
directly:

| setting | value |
|---|---|
| `usbcore.autosuspend` | `-1` |
| `usbcore.usbfs_memory_mb` | `256` |
| `uvcvideo` `quirks` | `128` |

This prints the three values in the same order:

```bash
cat /sys/module/usbcore/parameters/autosuspend
cat /sys/module/usbcore/parameters/usbfs_memory_mb
cat /sys/module/uvcvideo/parameters/quirks
```

**A hot or throttled Pi.** Encoding and uploading already run at the lowest priority (`nice 19`), so they can't
starve the capture, but a hot Pi still drops frames:

```bash
vcgencmd measure_temp
```

**Cameras on a hub.** Connect the 3 cameras directly to the Pi's USB ports. `quirks=128` is for directly
connected cameras only.

**One camera at half rate.** The trainer's own half-rate mode is in [`PERFORMANCE_PI.md`](PERFORMANCE_PI.md).
The closed app's drop from 30 to 10 (the driver still reports 30) is a separate matter on the same hardware.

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

**Fix:** pull all darts and press **Calibrate** in the app (or `POST /calibrate`). With darts in the board it
refuses (HTTP 409 "board not empty").

What it does:

1. It takes several pictures of the empty board and averages them.
2. It works out how each camera sees the board, and writes that camera's `calibration.json`.
3. The scoring reloads the new files at once. No restart is needed.

Good to know:

- The answer names `reproj_mm` for each camera. A large value means the board or its wires weren't seen cleanly:
  fix the light or whatever covers the view, and run it again.
- Calibration is your board's own and is not in the Debian package. It lives in the data directory
  (`trainer-data/calibration/` or `/var/lib/ocd-core/calibration/`) and survives upgrades.

## The model isn't loading (it falls back to manual tap)

**Symptom:** the UI shows manual-tap mode / `has_model: false` even though you set `--model-weights`;
log says "no model file yet — manual-tap mode".

This is **graceful degradation**, not a crash — play continues with the tap. Common causes:

**No model file yet.** The official Debian packages bring the scoring models (`tipnet.onnx`,
`wire_refiner.onnx`, `percam_tipnet.onnx`). A source checkout does not: download them into `data/`
(see [`INSTALL.md`](../INSTALL.md)) or pass `--model-weights`.

With `--central-url` set, the board also looks for a newer model every `DT_MODEL_POLL_S` seconds (default 900)
and swaps it in.

**The scoring library is missing.** The board package includes it. Reinstall both packages and restart:

```bash
sudo apt install --reinstall ocd-core ocd-core-deps
sudo systemctl restart ocd-core
```

A source checkout follows README "Build from source". Tapping works without the library.

**Calibration missing.** The model needs all 3 `calibration.json` files. Open the UI on an empty board, press
**Calibrate**, and confirm the board orientation (or restore a board backup).

**Permissions.** A new model is written to the data directory, not to `/opt`. If the board's user can't write
there, fix the ownership:

```bash
sudo chown -R opendarts:opendarts /var/lib/ocd-core
```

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

**Check the server side** if it never drains. This shows whether it answers and takes the token:

```bash
curl -H "Authorization: Bearer <read-token>" "https://<host>/dataset/v1/leaderboard?mode=count_up"
```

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

**`Address already in use` on 8788:** another instance is running, or something else uses the port. Restart the
trainer, or change `DT_PORT` in `/etc/ocd-core/config.env`:

```bash
sudo systemctl restart ocd-core
```

**Can't reach `http://<board-ip>:8788`:** check that the service is up, and which address the board has. The
`ocd-core` launcher prints the exact address too.

```bash
systemctl status ocd-core
hostname -I
```

The tablet must be in the same network, and a firewall must let the port through.

## pydantic / fastapi import errors at start

**Symptom:** the service crashes on boot importing pydantic/fastapi.

**Cause:** the board package includes the libraries the trainer imports. A board does not
install them with pip.

**Fix:** on a board, reinstall both packages and restart:

```bash
sudo apt install --reinstall ocd-core ocd-core-deps
sudo systemctl restart ocd-core
```

A source checkout follows README "Build from source".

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

**Do not edit `/lib/systemd/system/ocd-core.service`.** An upgrade silently puts the packaged file back. To
change something, write an override. It lives in `/etc` and survives:

```bash
sudo systemctl edit ocd-core
```

## Where the board writes

**What must last** lives in `/var/lib/ocd-core`: calibration, highscores, the outbox of throws not yet uploaded,
and the auto-updated model.

Its mode is `2750`, group `opendarts`. Your login user joins that group at install, so `ls` and `rsync` over SSH
work. The group can't write there, so a login user cannot replace a private file.

**What is disposable** goes to a ramdisk, `/dev/shm/ocd-core`: camera frames, calibration debug overlays, and
the event log that is shipped to central. microSD cards wear out, and none of that needs to survive a reboot.

If central can't be reached, frames that were not uploaded move to `/var/lib/ocd-core`, so a reboot cannot lose
them.

## "✓ feedback sent" but nothing arrives

The 💬 button ships your report through the outbox to the central server. A board with **no central configured**
has no outbox, and says so plainly.

If you see that message, set `DT_CENTRAL_URL` and `DT_CENTRAL_TOKEN` in `/etc/ocd-core/config.env`. Never pass
the token on the command line or in `DT_EXTRA`.

## A household pass cannot be removed from this screen

**Symptom:** Remove on a household member is refused, and the board has no PIN.

**Cause:** the key for that pass lives only in the browser that added the member. Another tablet, the same tablet opened by IP instead of the board name, or cleared site data does not have it.

**Fix:** end the pass from the member's phone, or set a PIN and remove them as an admin. A pass made before the board kept that key, or restored without it, can still be ended from any device on a board with no PIN.

## The first hello call creates the board key

`GET /api/control/v1/hello` is open on the network. On a board that has no key yet, that call creates the board key and writes the resident passes for people who live here.
