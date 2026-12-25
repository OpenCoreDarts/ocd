# Open Core Darts (OCD)

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/img/wordmark-dark.svg"><img src="docs/img/wordmark-light.svg" width="280" alt="OCDarts — Open Core Darts"></picture></p>

<p align="center"><img src="docs/img/match-180.webp" width="360" alt="The board's tablet screen in an online 501: the 3-camera photo of a 180 in the treble 20, a player checking darts at 240 left, another player on 412"></p>

Automatic dart scoring from three USB cameras, on a **Raspberry Pi 5** or a **Linux PC** — and
everything you play on it, offline. OCD watches the board, scores every dart with its own tip
model and multi-camera geometry, and runs the games on a tablet or phone in the browser.

- **Offline first.** Scoring, games, stats and the tablet UI run on the board itself, with no
  account and no internet needed to play (see [Virtual Pub Rooms (optional)](#virtual-pub-rooms-optional)).
- **Millimetre accuracy & training diagnosis.** Every detected dart is localized in millimetres on
  the board plane — powering scatter/grouping measurements (`Group Builder`, `Pin Sniper`),
  per-target miss bias, weakness diagnosis, trend tracking and checkout guidance.
- **Runs on existing 3-camera rigs.** Works on a DIY Raspberry Pi 5 (Bookworm or Trixie) or Linux
  PC, including existing 3-camera Autodarts hardware with no hardware changes (switchable
  side-by-side via the Dart Switcher, package `ocd-dartswitch`).
- **Three views on one board:** **Trainer** (solo practice and drills), **Play** (a lineup of
  players, the game shelf, teams and party games) and **Tournaments** (brackets on one board).
  25 game modes, from X01 and Cricket to Shanghai, Bob's 27, Group Builder, Closest to the Pin and party games.
- **Your data, your call.** Throws, stats and highscores live in the board's data folder, and a
  fresh install runs **100% offline by default** (`DT_CENTRAL_URL` and `DT_HUB_URL` are commented
  out in `/etc/ocd-core/config.env`, uploading nothing). When `DT_CENTRAL_URL` is set, each player is
  asked once whether their games may be sent. Without a yes, their games and pictures stay on the
  board. In the result of an opponent who said yes, their darts appear without a name. The Global
  board and ranked matches are a second question, off until the player says yes.
  For players who said yes, the board sends throws, pictures and scores. For the board itself it
  sends its calibration at every start and after a new one (the board's id and how its cameras see
  the board, as numbers: no pictures, no names), a 10-minute health heartbeat (temperatures, disk,
  and the camera layout) and the decision log, which names only players who said yes.
  `DT_TELEMETRY=0` turns that heartbeat and the decision-log upload off, not the calibration. **Board orientation** sends one picture of the empty board per camera:
  the server has a vision service read the numbers and does not store the pictures. Using the
  in-app **Feedback** button sends a screenshot (you can untick it; it shows the names on the
  screen), UI and game state, board health, the last 60 decision-log events, your note, and any
  attached voice recording (including board microphone clips) whenever `DT_CENTRAL_URL` is set,
  even with `DT_TELEMETRY=0`. Outside the screenshot, the note and the recording it names only
  players who said yes. Leave `DT_CENTRAL_URL` unset to send nothing. During a field A/B the
  board shows "A/B" instead of the model version. The `ocdarts.com/ocd/install.sh`
  installer asks interactively whether you want to connect to `ocdarts.com` for Global leaderboards,
  OTA model updates, online play, and contributing throws to train the shared model; you can opt in
  or out at any time. A board on the beta package channel may, while connected, download an
  alternate model and swap it in only when the board is idle. A stable install leaves that off.
  `DT_FIELDAB=0` or a manual model pin stops it, and `DT_FIELDAB=1` turns it on. An optional
  motion-cadence experiment (`DT_SAMPLING_AB=1`) is also off by default.
- **Player IDs, no account.** A player can keep their games under a Player ID: 12 words that
  make a Nostr key pair (NIP-06), with no email or password. A visitor plays on another person's board
  as themselves with a **guest pass**: their phone signs it (with a signer app such as Amber, or
  a browser extension), their key stays on the phone, and the host taps Add. Without an ID a
  player is a plain local name, and everything still works. On a board with no PIN, any device on
  the home network can do what the board screen can, including showing the 12 words, showing the
  archive key, recording from the microphone on an open board, and unlinking a controller. With a
  PIN, those admin actions need it. [`SECURITY.md`](../SECURITY.md) states the same trust model.
- **Open APIs.** A read-only event stream lets other apps follow a board, and the control API
  (phase 1: discovery and linking) is where driving one starts:
  [`docs/EVENTS_API.md`](docs/EVENTS_API.md), [`docs/CONTROL_API.md`](docs/CONTROL_API.md),
  [`docs/BOARD_API.md`](docs/BOARD_API.md).
- **OCD Board** — an Android app for a wall tablet (`android/`): finds the board on the network,
  keeps the screen on and opens the UI full screen. The browser does everything it does.
  Build notes: [`android/README.md`](android/README.md).

Licensed **MIT OR Apache-2.0**, at your option ([`LICENSE-MIT`](LICENSE-MIT),
[`LICENSE-APACHE`](LICENSE-APACHE)); names and marks: [`LICENSING.md`](../LICENSING.md).
The flagship model weights are free for household DIY, contributors and research, and for an
amateur club or free-play venue on up to two boards with no fee for automated scoring. A
commercial venue with three or more boards, a kit preinstall, or pay-to-play needs an agreement
([`MODEL_LICENSE.md`](../MODEL_LICENSE.md)).

## Install on a board

A 3-camera rig with a dartboard, on **Raspberry Pi OS** (Bookworm or Trixie, arm64) or
**Ubuntu 24.04 LTS** (amd64) — cameras, light and tablets in [`HARDWARE.md`](HARDWARE.md):

```bash
curl -sSL https://ocdarts.com/ocd/install.sh | sudo bash   # adds the APT repo + installs
sudo nano /etc/ocd-core/config.env                         # cameras, player, board name
ocd-core                                                   # start
```

The installer is [`install.sh`](install.sh). To add the repository by hand:

```bash
KEY_TMP=$(mktemp)
curl -fsSL https://ocdarts.com/apt/gpg.key -o "$KEY_TMP"
gpg --show-keys --with-colons "$KEY_TMP"
sudo gpg --batch --yes --dearmor -o /usr/share/keyrings/ocdarts.gpg "$KEY_TMP"
rm -f "$KEY_TMP"
echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/ocdarts.gpg] https://ocdarts.com/apt $(. /etc/os-release; echo $VERSION_CODENAME) main" | sudo tee /etc/apt/sources.list.d/ocdarts.list
sudo apt update && sudo apt install ocd-core ocd-dartswitch
```

Signing-key fingerprint of `https://ocdarts.com/apt/gpg.key`:
`49E8 C5B6 9E66 A954 5B66  2DB6 6EA1 6D4F 8E30 2BCE`. The file must show exactly one `pub` record, and that key's fingerprint must match.

Then open `http://<board-ip>:8788` on a tablet or phone and calibrate from the setup screen.
Everything installs from Debian packages, with the model included; nothing is fetched with pip.
Details and troubleshooting: [`INSTALL.md`](INSTALL.md), [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md).

### A second screen, or a stream

`http://<board-ip>:8788/?viewer=1` follows the board on its own: the live game, then its result,
then the next game. It takes no input and changes nothing, so it suits a TV on the wall or a
browser source in OBS (1920×1080). It has no sound. Add `&ext=mascot=1` for the mascot.

## Build from source

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
pip install onnxruntime==1.31.1     # the model runtime. Public CI and a source checkout use PyPI's wheel of this version; the packaged board uses our build with telemetry off.

python3 -m pytest trainer/tests -q
python3 -m pytest trainer/games/tests -q
python3 -m pytest trainer/stats/tests -q
python3 -m pytest ocd_dartswitch/tests -q
python3 -m pytest calibration/tests -q
python3 -m pytest ocd-wled/tests -q
python3 -m pytest ocd-sfx/tests -q
node ocd-sfx/tests/cues_test.mjs
node ocd-sfx/tests/widget_test.mjs
cd trainer/ui && npm ci && npm run check && npm test && npm run build && cd ../..      # the tablet UI. `npm run build:hub` builds the hosted page and is not needed for the board.

python3 -m trainer --no-autodarts-control --no-monitor   # the UI at http://127.0.0.1:8788, tap to score
```

A source run listens on 127.0.0.1. Pass `--host 0.0.0.0` to serve the local network. The packaged board already binds 0.0.0.0.

The UI is a built file (`trainer/static/index.html`): change `trainer/ui/src`, then rebuild.
The game rules (`trainer/games/`) are pure Python with no I/O, so their tests run in seconds.
`pytest.ini` leaves out the tests that need a browser or files that are not in this repository.

### The models

The trained model files are not in the repository. The same three files the official packages
ship are published under `https://ocdarts.com/ocd/models/` (the list:
[`MODEL.json`](https://ocdarts.com/ocd/models/MODEL.json)), under
[`MODEL_LICENSE.md`](../MODEL_LICENSE.md). Household DIY, contributors and research are free.
An amateur club or free-play venue may run up to two boards, with no fee for automated scoring.
A commercial venue with three or more boards, a kit preinstall, or pay-to-play needs an agreement.

```bash
mkdir -p data && cd data                      # in open-dart-detection/
for f in tipnet.onnx wire_refiner.onnx percam_tipnet.onnx MODEL.json MODEL_LICENSE.md SHA256SUMS; do
    curl -fsSLO https://ocdarts.com/ocd/models/$f
done
sha256sum -c SHA256SUMS && cd ..

python3 -m trainer --no-autodarts-control --model-weights data/tipnet.onnx   # scores with the cameras
```

`tipnet.onnx` finds the tip on the board plane. The board picks up `wire_refiner.onnx` (the
field next to a wire) and `percam_tipnet.onnx` (the tip in each camera's own picture) from
`data/` by itself; if one is missing, that stage switches itself off and says so in one line.
With all three in place a board built from source uses the same code and the same model files
as one installed from the packages (`SHA256SUMS` matches the packages' copies). The wire
refiner defaults to shadow on both: its answer is recorded beside each dart and does not
change the served score unless `DT_WIRE_REFINER=serve`. Without
`--model-weights` the board runs every game and you tap the darts. More in
[`INSTALL.md`](INSTALL.md).

## How it works

Three cameras see the board from different sides. When a dart lands, each camera's picture is
compared with the empty board, a learned model (TipNet) finds the tip on the board plane, and the
cameras' lines through the dart settle the segment where they disagree. A takeout is detected the
same way, so a visit flows without touching the screen.

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — how the parts fit together
- [`docs/DETECTION.md`](docs/DETECTION.md) — how a throw becomes a score
- [`docs/flows.html`](docs/flows.html) — the flows on one page
- [`docs/README.md`](docs/README.md) — every document, by topic

## Repository layout

- `trainer/` — the board app: FastAPI server, camera monitor, scoring pipeline, game modes
  (`trainer/games/`), stats, tournaments, the control and events APIs, and the tablet UI
  (`trainer/ui/` → `trainer/static/`).
- `model/` — the serving side of the models: what a board imports to score a dart with the
  published `.onnx` files. Training and its data are not part of this repository.
- `calibration/` — per-camera board calibration (wires, rings, orientation, lens).
- `android/` — the OCD Board tablet app.
- `ocd_dartswitch/` — the always-on mode switch on `:8090`.
- `ocd-wled/` — the LED bridge from board events to a WLED device.
- `ocd-sfx/` — tablet sounds.
- `packaging/` — the Debian packages (`ocd-core`, `ocd-dartswitch`, and the pinned Python libraries in `ocd-core-deps`). Build them with [`packaging/README.md`](packaging/README.md).
- `scripts/` — the public build helpers (`release_notes.py`, `ort_wheel.py`).
- `design/` — the UI design harness; `examples/` — small client examples.

## Virtual Pub Rooms (optional)

Open Core Darts board software is open source (MIT OR Apache-2.0) and runs free and offline on your own rig, with optional online rooms, free during the test phase, on `ocdarts.com`.

**[ocdarts.com](https://ocdarts.com)** is the optional hosted service named above.
A board connects only when you link it;
nothing in OCD needs it. Official signed builds of the optional Android wrapper check
`ocdarts.com/app/ocd-board-version.json` for app updates; source builds leave that URL blank.

## Help and contributing

- Questions, DIY builds, cameras, lighting: [GitHub Discussions](https://github.com/opencoredarts/ocd/discussions).
- Bugs on a supported setup: [GitHub Issues](https://github.com/opencoredarts/ocd/issues) — what to
  include is in [`SUPPORT.md`](SUPPORT.md).
- Pull requests are welcome: [`CONTRIBUTING.md`](CONTRIBUTING.md).
