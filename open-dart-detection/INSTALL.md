# Install

Two audiences: **players** (install the ocd-core package on a board) and **developers/contributors**
(run + hack the code). The central dataset/model service is **optional** — the trainer plays fine
local-only.

## Players — install the trainer on a board

You need:

- a dartboard with a **ring of 3 USB cameras** (an existing Autodarts camera ring works as is)
- a **Raspberry Pi 5** (4 GB or more) with Raspberry Pi OS Bookworm or Trixie, 64-bit
- or an **amd64 PC or mini-PC** with **Ubuntu 24.04 LTS**

Then:

```bash
curl -sSL https://ocdarts.com/ocd/install.sh | sudo bash   # adds the APT repo + installs
sudo nano /etc/ocd-core/config.env                         # set DT_DEVICES and DT_PLAYER, leave DT_RIG_ID as it is
ocd-core                                                   # start (pauses autodarts to use the cameras)
```

The installer is [`install.sh`](install.sh). Manual repository line:

```bash
deb [arch=arm64 signed-by=/usr/share/keyrings/ocdarts.gpg] https://ocdarts.com/apt bookworm main
```

Use `trixie` or `noble`, and `amd64` on a PC. Fetch the key first, check its fingerprint, then install:

```bash
KEY_TMP=$(mktemp)
curl -fsSL https://ocdarts.com/apt/gpg.key -o "$KEY_TMP"
gpg --show-keys --with-colons "$KEY_TMP"
sudo gpg --batch --yes --dearmor -o /usr/share/keyrings/ocdarts.gpg "$KEY_TMP"
rm -f "$KEY_TMP"
```

Signing-key fingerprint of `https://ocdarts.com/apt/gpg.key`:
`49E8 C5B6 9E66 A954 5B66  2DB6 6EA1 6D4F 8E30 2BCE`. The file must show exactly one `pub` record, and that key's fingerprint must match.

Then:

```bash
echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/ocdarts.gpg] https://ocdarts.com/apt $(. /etc/os-release; echo $VERSION_CODENAME) main" | sudo tee /etc/apt/sources.list.d/ocdarts.list
sudo apt update && sudo apt install ocd-core ocd-dartswitch
```

Then open the board on a tablet or phone:

```
http://<your-board-ip>:8788
```

- The full guide, with the calibrate button explained: <https://ocdarts.com/ocd/>.
- Fresh packages are **offline by default**. `install.sh` asks if you want to connect to `ocdarts.com`.
- To score by tapping instead of with the model, leave `DT_EXTRA` empty.

Two optional packages come from the same repository. The board scores the same without them.

```bash
sudo apt install ocd-sfx      # tablet sounds
sudo apt install ocd-wled     # an LED ring, driven by the board's events
```

To install and update from your own copy of the packages, or from a USB stick:
[`docs/WITHOUT_OCDARTS.md`](docs/WITHOUT_OCDARTS.md).

## Developers — run from source

Requirements: **Python 3.11+** and the Python deps in `requirements.txt` (that file installs OpenCV as `opencv-contrib-python-headless`). The tablet UI needs **Node.js `>=22.12.0`** (CI uses 22).

```bash
# system packages (Debian/Ubuntu)
sudo apt install -y python3 python3-pip python3-venv

git clone https://github.com/opencoredarts/ocd && cd ocd/open-dart-detection
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt          # trainer + test deps (see also trainer/requirements.txt)
pip install onnxruntime==1.31.1          # the model runtime

python3 -m pytest trainer/tests -q
python3 -m pytest trainer/games/tests -q
python3 -m pytest trainer/stats/tests -q
python3 -m pytest ocd_dartswitch/tests -q
python3 -m pytest calibration/tests -q
python3 -m pytest ocd-wled/tests -q
python3 -m pytest ocd-sfx/tests -q
node ocd-sfx/tests/cues_test.mjs
node ocd-sfx/tests/widget_test.mjs
python3 -m trainer --no-autodarts-control --no-monitor   # the UI at http://127.0.0.1:8788, tap to score, no cameras
```

Pass `--host 0.0.0.0` to serve the local network.

**Which tests run.** `pytest.ini` leaves out the tests that need a browser or files that are not in this
repository (the hosted service, real board photos, the model files).

Calibration tests that need the certified empty-board photos or the pinned `data/calibration` frames skip with
a reason when those files are absent.

**Faster tests.** With `pytest-xdist` installed they run in parallel:

```bash
python3 -m pytest trainer/tests -q -n auto
```

The game engine (`trainer/games/`) is pure Python with no I/O, so its rules tests take seconds:

```bash
python3 -m pytest trainer/games/ -q
```

**The model runtime.** Public CI and a source checkout use PyPI's wheel (`onnxruntime==1.31.1`). The packaged
board uses our build of the same version, with telemetry off:

- the wheels: <https://ocdarts.com/ocd/wheels/> (six from the lock file, and one for development on cp314)
- their sha256: `packaging/pydeps/trainer.lock.json` and `scripts/ort_wheel.dev.json`
- the recipe: [`packaging/pydeps/README.md`](packaging/pydeps/README.md)

## The models

A board scores with three trained model files. They are not in the repository. The official packages include
them, and the same files are published for source builds:

- the files: `https://ocdarts.com/ocd/models/`, listed in
  [`MODEL.json`](https://ocdarts.com/ocd/models/MODEL.json)
- the licence: [`MODEL_LICENSE.md`](MODEL_LICENSE.md)

Household DIY, contributors and research are free. So is an amateur club or free-play venue with up to two
boards, with no fee for automated scoring.

A commercial venue with three or more boards, a kit preinstall, or pay-to-play needs an agreement.

```bash
mkdir -p data && cd data
for f in tipnet.onnx wire_refiner.onnx percam_tipnet.onnx MODEL.json MODEL_LICENSE.md SHA256SUMS; do
    curl -fsSLO https://ocdarts.com/ocd/models/$f
done
sha256sum -c SHA256SUMS      # every listed file must be present and say OK
cd ..

python3 -m trainer --no-autodarts-control --model-weights data/tipnet.onnx \
    --devices 0:/dev/video0,1:/dev/video2,2:/dev/video4      # your three cameras
```

| File | What it does | How the board finds it |
|---|---|---|
| `tipnet.onnx` | finds the dart's tip on the board plane | `--model-weights` (the packages set it in `DT_EXTRA`) |
| `wire_refiner.onnx` | re-reads the field next to a wire from the camera pictures | `data/wire_refiner.onnx`, or `DT_WIRE_REFINER_MODEL` |
| `percam_tipnet.onnx` | finds the tip in each camera's own picture (`DT_STEP3`, on by default) | `data/percam_tipnet.onnx`, or `DT_STEP3_MODEL` |

`MODEL.json` names the version and checksum of each file. With all three in `data/`, a board built from source
uses the same code and the same model files as a freshly installed package.

The wire refiner defaults to shadow on both: its answer is recorded beside each dart and does not change the
served score unless `DT_WIRE_REFINER=serve`.

A missing `wire_refiner.onnx` or `percam_tipnet.onnx` does not stop the board. That stage switches itself off
and prints one line.

### The first start

The models read the board through your cameras' calibration. On the first start there is none, so the board
comes up with tap scoring and says so.

1. Open the UI and calibrate from the setup screen.
2. Find the 20: check that it is at the top, and confirm.
3. Start the board again. From then on it scores by itself.

## Optional: a central service

The trainer plays fully offline by default. Neither building from source nor installing the Debian package
uploads throws or pictures.

An optional **central service** adds shared leaderboards, model updates over the air, and a way to contribute a
board's throws to the shared model. `ocdarts.com` runs one; it is not part of this repository.

The `ocdarts.com/ocd/install.sh` installer asks whether you want to connect. You can change it at any time:

```bash
# /etc/ocd-core/config.env
DT_CENTRAL_URL=https://ocdarts.com/dataset   # comment out or leave empty: no throws or pictures are uploaded
#DT_SEND_PHOTOS=1   # 0/false/no/off stops dart photos; unset keeps the board's own choice, on by default
```

When enabled, the board enrolls itself on first start and keeps its own board token in its data folder. It
never needs, and never holds, an admin credential.

The first enroll of a chosen id is the one that sticks, so leave `DT_RIG_ID` at the default the installer
derives.

### What the board sends

With `DT_CENTRAL_URL` unset or empty the board sends nothing. With it set, **each player is asked once**
whether their games may be sent:

- **without a yes,** their games and pictures stay on the board
- **with a yes,** the board sends their throws, pictures and scores

For the board itself it sends:

- its calibration, at every start and after a new one: the board's id and how its cameras see the board, as
  numbers. No pictures, no names
- a 10-minute health heartbeat: temperatures, disk, and the camera layout
- the decision log, which names only players who said yes

`DT_TELEMETRY=0` turns the heartbeat and the decision-log upload off. The calibration and the games of players
who said yes still go out.

### Dart pictures

The switch **Help improve detection (send dart photos)** in Settings is on by default. With it off:

- no dart pictures leave the board, and no throw records, which carry them. Scores and signed results still go
- games count for the player's stats and for the Board and Group lists
- on Global they count without pictures once the board is approved. Until then Global needs the pictures

A picture leaves only when the switch was on for the whole visit, up to the pull. Pictures already on their
way when you switch it off are still sent.

The switch appears as soon as the stats server can list a score without pictures. `DT_SEND_PHOTOS=0` or
`DT_SEND_PHOTOS=1` in the settings file fixes it.

### What the Feedback button sends

It works whenever `DT_CENTRAL_URL` is set, even with `DT_TELEMETRY=0`, and sends:

- your note, and a voice recording if you attach one (including board microphone clips)
- a screenshot. You can untick it; it shows the names on the screen
- UI and game state, board health, and the last 60 decision-log events

Outside the screenshot, the note and the recording it names only players who said yes.

## Training

The models are trained on the project's labelled throw archive. The training code and the archive
are not part of this repository.

The serving code is: `model/` holds everything a board imports to run the published files, and it accepts any `.onnx` with the same inputs and outputs.
