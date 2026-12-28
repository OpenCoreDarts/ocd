# The board software (`ocd-core`)

A tablet-friendly dart **training game** (501, Cricket, Count-Up, Around the Clock, Bob's 27,
Shanghai and more — `games/registry.py` lists them). Uploading scores, signed results and,
while sending dart photos is on, the throw pictures, happens only when `DT_CENTRAL_URL` is set;
the board is offline by default.

Three-camera V4L2 capture and a portrait full-width board, with a
scoring reference beside the model. The tip-contact model scores each dart (`ModelThrowSource`) and a tap is the
**correction**; a board without the model falls back to a manual tap — `throw_source.py` is the
seam, nothing downstream changes.

## Run (dev, no cameras/central)

    cd open-dart-detection
    python3 -m pytest trainer/tests trainer/games/tests trainer/stats/tests ocd_dartswitch/tests calibration/tests -q   # no hardware/model

## Run (on a Pi)

    python3 -m trainer --out-dir ~/trainer-data --port 8788 --host 0.0.0.0 \
        --player ann --rig-id mypi

If another scoring service is holding the cameras, stop it first. This process takes the
cameras and can hand them back when it exits. Open `http://<board-ip>:8788` on the tablet.
To upload scores, signed results and, while sending dart photos is on, the throw pictures, set `DT_CENTRAL_URL` in `/etc/ocd-core/config.env`
(or the env file the process reads). If you hand-provision a token, put it in
`DT_CENTRAL_TOKEN` in that same file. Do not pass `--central-token` on the command
line: argv is readable in `ps`. The URL is optional; without it the board plays locally
and queues nothing.
Submission is offline-tolerant: every throw is saved locally first and submitted
best-effort; the durable outbox drains on reconnect. See [`../INSTALL.md`](../INSTALL.md).

## Layout

- `games/` — pure game engine (one module per mode + `registry.py`), no I/O.
- `pipeline/` — the throw/visit pipeline, one module per stage (`core.py` wires them; the package
  docstring lists the stages).
- `routes/` — the HTTP surface, one module per domain (`status.py`, `game.py`, `review.py`, …).
- `stats/` — local stats store, recaps, per-mode stat packs.
- `server.py` — composition root: builds the `TrainerContext` (`context.py`) and `Pipeline`,
  mounts `routes/`, loads plugins.
- `throw_source.py` — the model / manual-tap detection seam; `monitor.py` (+ `monitor_port.py`,
  its declared interface) the camera monitor.

How the modules fit together: [`../docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md). The UI
source is `ui/`; `static/index.html` is its built artifact.

When a central service is configured, the board calls `POST /v1/highscores`,
`GET /v1/leaderboard` and `POST /v1/throws`. That service is not in this repository.
Models are published at `https://ocdarts.com/ocd/models/`.
