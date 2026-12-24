# WLED shim reference

The `ocd-wled-shim` service answers the WLED HTTP, websocket, and DDP APIs and
drives a WS2812 strip on the Pi SPI (GPIO10). Use it when the strip is wired to
the Pi and there is no separate WLED controller.

## Config

`/etc/ocd-wled-shim.conf`. The unit reads this file on start.

| Variable | Default | Meaning |
|----------|---------|---------|
| `WLED_LED_COUNT` | 158 | Strip length. `python3 -m ocd_wled.shim.find_led_count` measures it. |
| `WLED_BRIGHTNESS` | 0.5 | Boot brightness as a 0.0–1.0 fraction, not WLED's 0–255 `bri`. |
| `WLED_PORT` | 80 | HTTP port. |
| `WLED_BIND` | 127.0.0.1 | Address HTTP and DDP listen on. |
| `WLED_SEGMENTS` | (unset) | Zone count. Leave unset to keep the value in presets.json. |

The shim listens on loopback by default. The LED bridge and darts-wled reach it
on localhost. To open it to the LAN for a real WLED app, set `WLED_BIND=0.0.0.0`
and restart `ocd-wled-shim`.

LED count cannot be auto-detected: the strip is one-way data. Count the LEDs or
run the finder. The finder can measure at most 200 LEDs.

After editing the config:

```bash
sudo systemctl restart ocd-wled-shim
```

## Presets

Presets live in `/var/lib/ocd-wled-shim/presets.json`. A reserved `config` block
holds zones and brightness. Numeric keys are presets.

```json
{
  "config": {
    "brightness": 0.4,
    "segments": 2,
    "status_segment": {"index": 1, "color": [0, 0, 255], "effect": 0},
    "player_segment": 0
  },
  "1": {"n": "Player 1", "player_color": [255, 82, 0]},
  "20": {"n": "Takeout", "seg": [{"fx": 0, "col": [[255, 140, 0]]}]}
}
```

| Field | Meaning |
|-------|---------|
| `brightness` | 0.0–1.0 fraction. Overrides the env value. |
| `segments` | How many even slices to divide the strip into. |
| `status_segment` | The always-on status zone: index, colour, effect. |
| `player_segment` | Which slice shows the player colour. |
| `player_color` | `[R, G, B]` shorthand. The shim builds the zones from config. |
| `seg` | Full WLED segment list for a one-shot look. |

`status_segment` is also read as `idle_segment` when a file still uses the older
key. If both are present, `status_segment` wins. `/json/cfg` `zones` echoes the
entry under both names.

A player preset builds the zones from `player_color`. A `seg` preset applies that
segment list as written.

Save, load, and delete with the JSON state:

```json
{"psave": 1, "n": "My Preset"}
{"ps": 1}
{"pdel": 1}
```

- `psave` stores the state after applying any other keys sent with it.
- A bulk `POST /presets.json` writes only numeric ids. The `config` block cannot
  be replaced over HTTP.
- At most 250 presets. A name is at most 64 characters.
- A malformed preset (`player_color` that is not an RGB list, `seg` that is not
  a list of objects) is refused at save and merge. A stored bad preset is
  skipped; `/json` and `/ws` keep answering.
- If `presets.json` cannot be parsed at startup, the shim moves it aside to
  `presets.json.corrupt-<timestamp>` and starts with no presets.

To edit the file by hand, restart the unit afterwards.

## Segments

A `seg` array with more than one entry divides the strip evenly. Each entry has
its own effect (`fx`), colours (`col`), speed (`sx`), and intensity (`ix`).

```bash
curl -X POST http://127.0.0.1/json/state -H "Content-Type: application/json" \
  -d '{"seg":[{"fx":9},{"fx":28,"col":[[255,0,0],[0,0,255]]}]}'
```

| Segments | Split of a 158-LED strip |
|----------|--------------------------|
| 1 | 0–158 |
| 2 | 0–79, 79–158 |
| 4 | 0–39, 39–78, 78–117, 117–158 |

A one-entry `seg` list keeps the current zone layout and updates the main
segment only.

## JSON API

Every request needs a local `Host` header. An `Origin` header on POST, PUT,
PATCH, DELETE, or a websocket handshake must match `Host`. Bodies are capped at
256 KiB.

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/json` | GET/POST/PUT | Full state, info, and effects |
| `/json/state` | GET/POST | LED state (`on`, `bri`, `seg`) |
| `/json/info` | GET | Device information |
| `/json/eff` | GET | Effect list (index = id) |
| `/json/pal` | GET | Palette list |
| `/json/si` | GET | Combined state and info |
| `/json/fxdata` | GET | Effect slider metadata |
| `/json/cfg` | GET | Device configuration, including `zones` |
| `/json/live` | GET/POST | Current LED values, or a live frame |
| `/json/net` | GET | Network information |
| `/json/nodes` | GET | Node discovery |
| `/json/palettes` | GET | Alias for `/json/pal` |
| `/presets.json` | GET/POST | Preset storage |
| `/win` | GET | Legacy HTTP API. GET changes state, as WLED does. The Host check still applies. Acts on the main segment; other zones are kept. |
| `/ws` | WebSocket | JSON state updates |

## DDP

DDP realtime frames arrive on UDP port 4048, on the same bind address as HTTP.
RGB and RGBW packets are accepted; the W channel is ignored on an RGB strip.

## Effects

All 102 WLED effects (ids 0–101) are implemented. `/json/eff` returns the names
at those indexes.

| ID | Name | ID | Name | ID | Name |
|----|------|----|------|----|------|
| 0 | solid | 34 | colorful | 68 | bpm |
| 1 | blink | 35 | traffic light | 69 | fill noise |
| 2 | breathe | 36 | sweep random | 70 | noise 1 |
| 3 | wipe | 37 | running 2 | 71 | noise 2 |
| 4 | wipe random* | 38 | aurora | 72 | noise 3 |
| 5 | random colors* | 39 | stream | 73 | noise 4 |
| 6 | sweep | 40 | scanner | 74 | colortwinkles |
| 7 | dynamic | 41 | lighthouse | 75 | lake |
| 8 | colorloop | 42 | fireworks | 76 | meteor |
| 9 | rainbow | 43 | rain | 77 | meteor smooth |
| 10 | scan | 44 | merry christmas | 78 | railway |
| 11 | scan dual | 45 | fire flicker | 79 | ripple |
| 12 | fade | 46 | gradient | 80 | twinklefox |
| 13 | theater | 47 | loading | 81 | twinklecat |
| 14 | theater rainbow | 48 | police | 82 | halloween eyes |
| 15 | running | 49 | police all | 83 | solid pattern |
| 16 | saw | 50 | two dots | 84 | solid pattern tri |
| 17 | twinkle | 51 | two areas | 85 | spots |
| 18 | dissolve | 52 | circus | 86 | spots fade |
| 19 | dissolve rnd | 53 | halloween | 87 | glitter |
| 20 | sparkle | 54 | tri chase | 88 | candle |
| 21 | sparkle dark | 55 | tri wipe | 89 | fireworks starburst |
| 22 | sparkle+ | 56 | tri fade | 90 | fireworks 1d |
| 23 | strobe | 57 | lightning | 91 | bouncing balls |
| 24 | strobe rainbow | 58 | icu | 92 | sinelon |
| 25 | strobe mega | 59 | multi comet | 93 | sinelon dual |
| 26 | blink rainbow | 60 | scanner dual | 94 | sinelon rainbow |
| 27 | android | 61 | stream 2 | 95 | popcorn |
| 28 | chase | 62 | oscillate | 96 | drip |
| 29 | chase random | 63 | pride 2015 | 97 | plasma |
| 30 | chase rainbow | 64 | juggle | 98 | percent |
| 31 | chase flash | 65 | palette | 99 | ripple rainbow |
| 32 | chase flash rnd | 66 | fire 2012 | 100 | heartbeat |
| 33 | rainbow runner | 67 | colorwaves | 101 | pacifica |

\*Effects 4 and 5 display rainbow so a client that sends `fx:4` for a win still
gets a rainbow.

## Files

| What | Path |
|------|------|
| Service | `ocd-wled-shim.service` (`python3 -m ocd_wled.shim`) |
| Config | `/etc/ocd-wled-shim.conf` |
| Presets | `/var/lib/ocd-wled-shim/presets.json` |
| Code | `/opt/ocd-wled` |
