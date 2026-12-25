# Install

Two audiences: **players** (install the ocd-core package on a board) and **developers/contributors**
(run + hack the code). The central dataset/model service is **optional** — the trainer plays fine
local-only.

## Players — install the trainer on a board

A 3-camera ring around a dartboard (an existing Autodarts camera ring works as is): a **Raspberry Pi 5** (4 GB+) or an **amd64 PC/mini-PC**, with 3 USB
cameras + a dartboard, on **Raspberry Pi OS** (Bookworm/Trixie, arm64) or **Ubuntu 24.04 LTS** (amd64).

```bash
curl -sSL https://ocdarts.com/ocd/install.sh | sudo bash   # adds the APT repo + installs
sudo nano /etc/ocd-core/config.env                         # set DT_DEVICES and DT_PLAYER; leave DT_RIG_ID at the installer's default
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

Then open `http://<your-board-ip>:8788` on a tablet/phone. Full guide + the per-board calibrate button:
<https://ocdarts.com/ocd/>. Fresh packages are **offline by default** (`install.sh` asks
interactively if you want to connect to `ocdarts.com`); to score by tapping instead of with the
model, leave `DT_EXTRA` empty.

Optional packages from the same repository: `sudo apt install ocd-sfx` (tablet sounds) and
`sudo apt install ocd-wled` (LED ring from the board's events). The board scores the same
without them.

## Developers — run from source

Requirements: **Python 3.11+** and the Python deps in `requirements.txt` (that file installs OpenCV as `opencv-contrib-python-headless`). The tablet UI needs **Node.js `>=22.12.0`** (CI uses 22).

```bash
# system packages (Debian/Ubuntu)
sudo apt install -y python3 python3-pip python3-venv

git clone https://github.com/opencoredarts/ocd && cd ocd/open-dart-detection
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt          # trainer + test deps (see also trainer/requirements.txt)
pip install onnxruntime==1.31.1            # the model runtime. The PyPI wheel works for development.

python3 -m pytest trainer/tests -q
python3 -m pytest trainer/games/tests -q
python3 -m pytest trainer/stats/tests -q
python3 -m pytest ocd_dartswitch/tests -q
python3 -m pytest calibration/tests -q
python3 -m pytest ocd-wled/tests -q
python3 -m pytest ocd-sfx/tests -q
node ocd-sfx/tests/cues_test.mjs
node ocd-sfx/tests/widget_test.mjs
python3 -m trainer --no-autodarts-control --no-monitor   # serve the UI at http://127.0.0.1:8788 (manual-tap, no cameras needed for the UI). Pass --host 0.0.0.0 to serve the local network.
```

`python3 -m pytest … -n auto` needs `pytest-xdist`.

`pytest.ini` leaves out the tests that need a browser or files that are not in this repository
(the hosted service, real board photos, the model files). Calibration tests that need the
certified empty-board photos or the pinned `data/calibration` frames skip with a reason when
those files are absent.

The packaged board uses our onnxruntime build with telemetry off. The six lock
wheels and the cp314 development wheel are at <https://ocdarts.com/ocd/wheels/> (sha256 in
`packaging/pydeps/trainer.lock.json` and `scripts/ort_wheel.dev.json`); the recipe is
[`packaging/pydeps/README.md`](packaging/pydeps/README.md). Public CI and a source checkout
use PyPI's wheel of the same version (`onnxruntime==1.31.1`).

The game engine (`trainer/games/`) is pure Python (no I/O) — `python3 -m pytest trainer/games/ -q`
runs the rules tests instantly.

## The models

A board scores with three trained model files. They are not in the repository; the official
packages include them, and the same files are published for source builds at
`https://ocdarts.com/ocd/models/` (the list: [`MODEL.json`](https://ocdarts.com/ocd/models/MODEL.json))
under [`MODEL_LICENSE.md`](MODEL_LICENSE.md). Household DIY, contributors and research
are free. An amateur club or free-play venue may run up to two boards, with no fee for
automated scoring. A commercial venue with three or more boards, a kit preinstall, or
pay-to-play needs an agreement.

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

`MODEL.json` names the version and checksum of each file. With all three in `data/` a board built
from source uses the same code and the same model files as a freshly installed package. The wire
refiner defaults to shadow on both: its answer is recorded beside each dart and does not change
the served score unless `DT_WIRE_REFINER=serve`. A missing
`wire_refiner.onnx` or `percam_tipnet.onnx` does not stop the board; that stage switches itself off
and prints one line.

The models read the board through your cameras' calibration. On the first start there is none, so
the board comes up with tap scoring and says so: open the UI, calibrate from the setup screen,
confirm the orientation, and start the board again. From then on it scores by itself.

## Optional: a central service

The trainer plays fully offline by default — neither building from source nor installing the
Debian package uploads throws or pictures. Shared leaderboards, contributing a board's throws to
train the shared model, and over-the-air model updates go through an optional **central service**;
`ocdarts.com` runs one, and it is not part of this repository. The `ocdarts.com/ocd/install.sh`
installer asks interactively whether you want to connect; you can also toggle it manually at any
time:

```bash
# /etc/ocd-core/config.env
DT_CENTRAL_URL=https://ocdarts.com/dataset   # comment out or leave empty: no throws or pictures are uploaded
```

When enabled, the board enrolls itself on first start and keeps its own board token in its data folder;
it never needs, and never holds, an admin credential. The first enroll of a chosen id is the one
that sticks, so leave `DT_RIG_ID` at the default the installer derives. With `DT_CENTRAL_URL` set,
each player is asked once whether their games may be sent; without a yes, their games and pictures
stay on the board. For players who said yes, the board sends throws, pictures and scores.

For the board itself it sends its calibration at every start and after a new one (the board's id and
how its cameras see the board, as numbers: no pictures, no names), a 10-minute health heartbeat
(temperatures, disk, and the camera layout) and the decision log, which names only players who said
yes. `DT_TELEMETRY=0` turns that heartbeat and the decision-log upload off; the calibration and the
games of players who said yes still go out.

The in-app **Feedback** button sends a screenshot (you can untick it; it shows the names on the
screen), UI and game state, board health, the last 60 decision-log events, your note, and any
attached voice recording (including board microphone clips) whenever `DT_CENTRAL_URL` is set, even
with `DT_TELEMETRY=0`. Outside the screenshot, the note and the recording it names only players who
said yes.
With `DT_CENTRAL_URL` unset or empty the board sends nothing.

## Training

The models are trained on the project's labelled throw archive. The training code and the archive
are not part of this repository. The serving code is: `model/` holds everything a board imports to
run the published files, and it accepts any `.onnx` with the same inputs and outputs.
