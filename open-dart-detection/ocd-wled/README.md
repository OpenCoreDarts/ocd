# ocd-wled

Bridge from **ocd-core** SSE events to a **WLED** endpoint (a local
WLED-compatible service on the board, or any real WLED / GLEDOPTO device).

Subscribes to `GET {TRAINER_URL}/events`, maps throws and lifecycle events to
solid flashes / rainbow celebrate / idle, and POSTs WLED `/json/state`.

Event shapes and bus rules: [`../docs/EVENTS_API.md`](../docs/EVENTS_API.md).

## Install

From the same apt repository as the board:

```bash
sudo apt install ocd-wled
```

What it installs:

- the module under `/opt/ocd-wled/ocd_wled/`
- the service `ocd-wled.service`
- `/etc/ocd-wled.conf`, from the example, if that file is not already there

Installing or updating starts the bridge only while the board's trainer is running; otherwise it waits for the
trainer. The board scores the same without this package.

Logs:

```bash
journalctl -u ocd-wled -f
```

## Config

`/etc/ocd-wled.conf`. All keys optional:

| Variable          | Default                 | Meaning                                      |
|-------------------|-------------------------|----------------------------------------------|
| `TRAINER_URL`     | `http://localhost:8788` | ocd-core base URL                            |
| `WLED_URL`        | `http://localhost`      | WLED or a local WLED-compatible service      |
| `BRIGHTNESS`      | `128`                   | WLED brightness 0–255                        |
| `IDLE_COLOR`      | `255,140,0`             | Idle solid RGB                               |
| `IDLE_OFF_MIN`    | `10`                    | Dark after this many minutes without a game; `0` = never, less than 1 counts as 1 |
| `SEGMENTS`        | (unset)                 | Real-WLED zone count (all three required)    |
| `PLAYER_SEGMENT`  | (unset)                 | Real-WLED player-zone index                  |
| `STATUS_SEGMENT`  | (unset)                 | Real-WLED status-zone index                  |
| `DT_LED_FLASH_S`  | `1.5`                   | Verdict flash length, s (shared with ocd-core: same key in its config.env) |
| `DT_LED_CELEBRATE_S` | `2.5`                | Win rainbow length, s (shared with ocd-core, as above) |

`BRIGHTNESS` is WLED's 0–255 `bri` (what gets POSTed). A local WLED-compatible
service may use a 0.0–1.0 boot fraction under another name — a different setting
on a different scale.

A WLED device on another host uses a documentation address, for example
`WLED_URL=http://192.0.2.10`.

After editing:

```bash
sudo systemctl restart ocd-wled
```

## Between games

After a game the strip shows the idle colour. It goes dark after `IDLE_OFF_MIN` minutes, and at
once when the board is switched off between games.

It comes back on with the next game or calibration. The board says so just before it takes its
picture of the empty board (`board_wake` on the event stream), so the picture has its light.

The strip stays lit while a game is open, also when nobody throws. Light is part of what the
cameras see, and a change in the middle of a game could cost a dart. End the game to let it rest.

After a restart, for example an update at night, a dark strip stays dark until somebody plays.

## WLED shim

Use this when the strip is wired to the Pi's GPIO (SPI, GPIO10) and there is no
separate WLED or GLEDOPTO controller. The unit ships disabled:

```bash
sudo systemctl enable --now ocd-wled-shim
```

Its settings are in `/etc/ocd-wled-shim.conf`: the LED count, a 0.0–1.0 brightness, the HTTP port and the bind
address. Presets are in `/var/lib/ocd-wled-shim/presets.json`.

**Who can reach it.** It listens on `127.0.0.1`, where the bridge (`WLED_URL=http://localhost`, the default) and
darts-wled find it. To open it to the LAN for a real WLED app, set this and restart the unit:

```
WLED_BIND=0.0.0.0
```

**In Autodarts mode too.** The unit does not follow ocd-core, so the lights stay up when the board is not in
trainer mode.

Count the strip from the install directory:

```bash
cd /opt/ocd-wled
sudo python3 -m ocd_wled.shim.find_led_count
```

Effect ids, presets and the JSON API: `docs/wled-shim-reference.md`.

## Coexistence with darts-wled / autodarts

- Trainer **down** is normal (ocd-dartswitch flips autodarts ↔ trainer). The bridge
  retries quietly and **cancels pending revert timers** on every disconnect so a
  leftover celebration never fights `darts-wled` after a mode switch.
- Only one light owner should drive WLED at a time for a given mode. Run this
  unit when the board is in trainer mode; leave `darts-wled` for autodarts mode.
- Stale SSE replay after reconnect (events older than ~3 s) is bookkept for
  throw dedup but does **not** trigger a light show.
- With a local WLED-compatible service, the zone layout is read from its
  `/json/cfg` automatically; the env keys exist for real WLED devices.

## Dev / tests

```bash
cd open-dart-detection/ocd-wled
python3 -m pytest tests -q
# smoke (trainer likely down → connect, fail, retry; timeout kills it):
timeout 5 python3 -m ocd_wled.main
```
