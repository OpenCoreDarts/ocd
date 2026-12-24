# Hardware

What OCD runs on, and what has been tested. If your setup differs, it may well work — but the
setups below are the ones this project can help with (see [`SUPPORT.md`](SUPPORT.md)).

## The board computer

| | Supported | Notes |
|---|---|---|
| **Raspberry Pi 5** (4 GB or more) | Raspberry Pi OS **Bookworm** or **Trixie**, 64-bit (arm64) | The tested computer. Use the official 5 V / 5 A USB-C supply: three cameras draw real current. |
| **Linux PC or mini-PC** (amd64) | **Ubuntu 24.04 LTS** | Same packages, same features. |

Older Raspberry Pi models, 32-bit images and other distributions are not supported.

The installer ([`install.sh`](install.sh), also `curl -sSL https://ocdarts.com/ocd/install.sh | sudo bash`) detects the OS and
architecture and installs the matching Debian packages, including the scoring model.
The manual APT line is `deb [arch=arm64 signed-by=/usr/share/keyrings/ocdarts.gpg] https://ocdarts.com/apt bookworm main` (use `trixie` or `noble`, and `amd64` on a PC).
Signing-key fingerprint of `https://ocdarts.com/apt/gpg.key`:
`49E8 C5B6 9E66 A954 5B66  2DB6 6EA1 6D4F 8E30 2BCE`. Fetch to a temp file (`KEY_TMP=$(mktemp)`), then `gpg --show-keys --with-colons "$KEY_TMP"`: exactly one `pub` record, and that fingerprint.

OCD can share
a board with Autodarts: it pauses Autodarts while it uses the cameras and hands them back when it stops.

## Cameras

- **Three USB cameras**, 1280×720 MJPEG at 30 fps, spread around the board on a camera ring so that
  each sees it from a different side.
- **Tested:** OV9732 sensor cameras with a Sonix controller (USB ID `0c45:1915`), the kind sold for
  Autodarts rings. Other UVC cameras that deliver 720p MJPEG at 30 fps may work, but are untested.
- **Plug each camera straight into the computer**, one USB port each: that is how every tested board is
  built.
- **Check the delivered frame rate, not the advertised one.** The board's `/status` shows the fps each
  camera really delivers; all three should read about 30. A camera stuck near 15 usually recovers with
  a restart of `ocd-core` — see [`docs/PERFORMANCE_PI.md`](docs/PERFORMANCE_PI.md).
- Name the cameras by their USB path (`/dev/v4l/by-path/…`), not `/dev/videoN`: the numbers can change
  between boots. [`docs/PERFORMANCE_PI.md`](docs/PERFORMANCE_PI.md) shows how.

## Light

- **Even, steady light** around the board — an LED ring is ideal. Detection compares each picture with
  the empty board, so light that changes between pictures looks like a dart.
- **No breathing, pulsing or chasing light effects** while you play. Use a solid colour; animated
  effects cause false takeouts.
- After moving a camera or the light, calibrate again from the setup screen.
- Optional: `sudo apt install ocd-wled` drives a WLED ring (a local WLED-compatible
  service or any WLED device) from the board's events. See [`ocd-wled/README.md`](ocd-wled/README.md).

## The scoreboard: tablet, phone or browser

- **Any browser** on the same network: open `http://<board-ip>:8788`. A wall tablet, a phone or a
  laptop all work, and several can be open at once.
- **OCD Board** (Android, `android/` in this repository) is a small wrapper for a wall tablet: it finds
  the board on the network, keeps the screen on and opens the scoreboard full screen. It adds no
  features the browser lacks. Official signed releases check
  `https://ocdarts.com/app/ocd-board-version.json` on launch for app updates; builds from source
  leave the update URL blank and make no external network calls.

## Optional: an AI accelerator

An AI accelerator (such as the Hailo-8 AI HAT+ for the Raspberry Pi 5) is **not
needed**: the scoring model runs on the Pi 5's CPU, and no accelerator is used by the scoring path today.
