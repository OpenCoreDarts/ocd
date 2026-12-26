# ocd-sfx

Sound effects for the big moments on an OCD board's tablet: a 180, a 140, a ton, a bull, a bust, a checkout, a leg won, a game won, and the game starting.

An ordinary dart in a point game is silent. A target game ticks each dart.

```bash
sudo apt install ocd-sfx
```

- The add-on is **off** until a player turns it on (Settings → Add-ons).
- It stays silent until the first tap on the page, which is what lets a browser play audio.
- It runs on the tablet only: it listens to the page's shared event stream and does not open its own.

It needs ocd-core 26.12.2 or newer. The board scores the same without this package.

To have it on for a board unless a player turns it off, set `DT_SFX_DEFAULT=1` (also `true`, `yes`, or `on`). Any other value, including a typo, leaves it off.

Two tablets on the same board both play. There is no "primary tablet" signal in v1; that is accepted.

## What plays

| Moment | Sound | sync.at | Why |
| --- | --- | --- | --- |
| 180 | `celebration-popper` | 0.010 | A party popper. The kit's sound for celebrating a win. Busy over a voice, so it still steps down while the caller speaks. |
| 140–179 | `notification-success-fanfare` | 0 | A short marimba ta-da, a step under the 180. |
| 100–139 | `notification-success-chime` | 0 | Two bells a fifth apart. A ton, not a celebration. |
| Inner bull (50) | `tone-ding-high` | 0 | A high bell (E). |
| Outer bull (25) | `tone-ding-mid` | 0 | The same bell, middle C. 25 is its own smaller cue. |
| Bust | `notification-failure-deflate` | 0.002 | A balloon letting go. |
| Checkout | `notification-success-flourish` | 0 | A short "achieved" run. The visit band does not also play. |
| Leg won (not the match) | `celebration-applause-small` | 0 | A few people applauding. |
| Game won | `celebration-fireworks` | 0.989 | The finale. sync.at is the boom; the whistle before it is skipped. |
| Game start | `digital-power-up` | 0 | A device coming on. |
| Target hit | `impact-light-hard` | 0.010 | A light, crisp tick, 87 ms. The kit's impact tier, under every big-moment cue. |
| Target miss | `impact-light-soft` | 0.012 | A muffled landing, 166 ms. A miss, a bounce, or a dart that hit the board and missed the target. |

The bands are the same cut as the overlay: 180, then 140 or more, then 100 or more, and only when the visit is complete. A bull does not cancel the band. A bust cancels both the bull and the band on that dart.

A checkout plays once. The preview and the committed throw are the same dart, and the game-won sound is separate, so a finish does not cheer three times.

If the landing preview already says the game is over, the leg-applause cue stays quiet and the fireworks carry it. A commit that never sent that preview can play the applause and then the fireworks.

Sounds are placed with `start = moment − sync.at`, and the start is never in the past: the sync point meets now, and a positive `sync.at` is an offset into the file.

### While the caller speaks

While a call whose sinks include `tablet` is being spoken, a cue is lowered by that sound's `under_voiceover_db`. A call for the Pi alone does not duck the tablet.

The call has no duration. This package estimates **0.55 seconds per clip** (one short caller word) and restarts that window when the next tablet call arrives, including a call that carries `replaces`.

The hit and miss ticks duck on that same window. Their kit step is −2 dB, because they are already quiet.

### How loud

- The playback gain comes from `ocd_sfx/levels.json`. One kit gain keeps the kit's own relative tiers, and a typical cue (the median file) plays 3 LU under the caller.
- A cue whose true peak would pass −1 dBTP is capped and records how far it sits below its tier.
- The vendored manifest still carries the kit's `under_voiceover_db`; its `gain` is not used.

## Target games

A dart plays a tick when its event carries a target. X01 and the other point games leave `target` null, and those darts stay silent, including a miss and a bounce.

`hit_target` plays `impact-light-hard`. `scored`, `miss`, and `bounce` play `impact-light-soft`. Both sit on the kit's impact tier, under the big-moment cues. `scored` here means the dart hit the board and missed the target. A bust still replaces the tick, the bull, and the band.

The tick plays on the first of `dart_landed` and `throw` for that dart:

- The outcome in `dart_landed` is a preview, and the preview is what plays. It can differ from the committed throw: a direct commit cannot preview a bust, and a correction can change the dart before the pull.
- The throw of a dart already heard stays silent, and a correction (`visit_edited`) never re-plays a tick.
- A dart that never sent `dart_landed` plays from the committed throw.

### Bob's 27

Bob's 27 charges the visit when all three darts miss. After that third throw the board emits `round_complete` with a negative `delta` (the points lost), and that plays the bust cue once, on top of the three miss ticks.

- The `bust` event fires only when the score then goes below zero. If both arrive, the bust cue still plays once.
- A visit with a hit has a positive `delta` and plays no bust.
- Another target game's three misses do not play it. Shanghai's `round_complete` carries the round and the score, and the cue is refused unless `mode` is `bobs_27`.
- `score_update` is not on the event bus.

## Where a remote 180 plays

`turn` with `remote: true` means the next darts are thrown on the other board and this board waits.

- **The other board's tablet** plays that visit's 180, band, bull, bust, checkout, or target-game tick. This one does not.
- **Both rooms** hear a leg won and a game won.

The next local turn, or a new game, clears that.

A correction (`visit_edited`) never cheers. It does not replay a celebration for the visit it replaced, and taking a score off the card does not play one either.

## The sounds

[SFX Kit](https://github.com/wyzowl/sfx-kit) by Wyzowl, version 1.0.0, commit `92780e7ab0cdfb557497a988089c47f46e8c7412`, CC0 1.0. The subset and its checksums are in `ocd_sfx/vendor/sfx-kit/`. `scripts/import_sfxkit.py --check` fails if a vendored file was edited or an extra file appeared.

Playback levels are measured with the kit's own scale: the loudest 150 ms, K-weighted, in LUFS. Clips shorter than 400 ms are padded with silence to 400 ms for that measure.

After a re-import, measure again and check the result (needs ffmpeg, numpy and scipy):

```bash
python3 scripts/level_cues.py
python3 scripts/level_cues.py --check
```

The package tests do not decode audio.

## Build your own add-on

This package is a worked example of the public contract. A board add-on is a Python package that registers on the `ocd_core.plugins` entry-point group:

```python
def register(app, ctx, pipe) -> bool:
    @app.get("/plugins/mine/widget.js")
    def widget():
        ...
    ctx.ui_extensions.append({
        "id": "mine",
        "label": "Mine",
        "script": "/plugins/mine/widget.js",
        "default_enabled": False,
    })
    return True
```

The page loads that script when the add-on is on. The script path has to sit under `/plugins/`.

Subscribe with `window.__OCD_EXT__.onEvent`. The page already holds the board's event stream, and a second one spends one of the board's eight subscribers. If `__OCD_EXT__` is missing, do nothing on a hosted page.

Browsers will not play audio until the player has tapped the page. Resume an `AudioContext` (and prime an `<audio>` element) on the first capture-phase `pointerdown`, and stay silent before that.

- The envelopes: `docs/EVENTS_API.md`.
- What a plugin is allowed to do: `docs/BOARD_API.md`.

Cue decisions in this package read the fields those docs publish instead of scoring the darts again: `outcome`, `visit_busted`, `preview_success`, `closes_visit`, `ring`, and `visit_band` when the board sends it (`visit_total` / `remaining_after` when an older board does not).
