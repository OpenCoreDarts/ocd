# Support

OCD is maintained by a very small team. Pointing your question at the right place gets it answered
sooner.

## Where to ask

- **Questions, DIY builds, cameras, lighting, "is this normal?"** →
  [GitHub Discussions](https://github.com/opencoredarts/ocd/discussions). Other builders answer there
  too, and the answers stay findable for the next person.
- **A bug you can reproduce on a supported setup** →
  [GitHub Issues](https://github.com/opencoredarts/ocd/issues/new/choose), using the bug report form.
- **Security problems** → do not open a public issue; use
  [a private security advisory](https://github.com/opencoredarts/ocd/security/advisories/new)
  or email `hello@z3nlabs.net`.

## What a good bug report has

1. **The version:** the `server` version at the bottom of the app's Settings, or on the board:

   ```bash
   dpkg-query -W ocd-core
   ```
2. **The board:** Raspberry Pi 5 or PC, and the OS with its codename and architecture:

   ```bash
   . /etc/os-release; echo "$VERSION_CODENAME $(dpkg --print-architecture)"
   ```
3. **The cameras:** model, how they are connected, and the frame rate each one delivers.
4. **What you did, what you expected, what happened** — step by step, so someone else can repeat it.
5. **The board's status**, from the board itself:

   ```bash
   curl -s http://localhost:8788/status
   ```

   It holds the camera frame rates, the calibration and the model version, and no passwords or
   tokens. It does include player names: remove any you would rather not post.
6. **The log**, if the board would not start or crashed:

   ```bash
   sudo journalctl -u ocd-core -n 80 --no-pager | grep -v 'GET /poll'
   ```

### Or press Feedback

The in-app **💬 Feedback** button sends most of this for you when `DT_CENTRAL_URL` is configured, even with
`DT_TELEMETRY=0` (which turns background heartbeats and log uploads off). The maintainers get:

- your text, and a voice recording if you attach one (including a board microphone clip)
- a screenshot. You can untick it; it shows the names on the screen
- UI and game state, board health, and the last 60 decision-log events

Outside the screenshot, your text and the recording it names only players who said yes.

## What is supported

- **Supported:** the official packages (installed with the install script or from the APT
  repository) on the setups in [`HARDWARE.md`](open-dart-detection/HARDWARE.md): Raspberry Pi 5 on Raspberry Pi OS
  Bookworm or Trixie (arm64), or a PC on Ubuntu 24.04 (amd64).
- **Best effort:** running from source on another Linux, other cameras, other boards. Discussions is
  the place; fixes that make OCD work in more places are welcome as pull requests
  ([`CONTRIBUTING.md`](CONTRIBUTING.md)).
- **Not supported here:** commercial hardware kits and preinstalled boards sold by third parties.
  Whoever sold the kit supports its buyers.
- **ocdarts.com** (online play, rooms, voice) is a separate service, not part of this repository.
  Issues here cover the board software.
