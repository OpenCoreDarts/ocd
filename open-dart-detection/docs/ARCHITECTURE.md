# Architecture

How the pieces actually fit together today. The table at the end says which path holds what; how
a throw becomes a score is in [`DETECTION.md`](DETECTION.md). This document
describes the system that runs on a board: the `ocd-core` app and its
optional central backend, which together play games and collect every throw. Corrected throws
can train the next model. That training is not in this repository.

> **The live path.** The Python **trainer** (`trainer/`, `calibration/`,
> `model/`) is the part that is live: it runs the games, scores every dart with the published
> models, and harvests a labelled dataset from real play. This doc is about that live path.

## The shape of it

A throw flows from three cameras to a score to a game event, and (best-effort) to a central
corpus that can train the next model — which is then pulled back onto the board over the air.

```
                        ┌──────────────────────────────────────────────────┐
                        │  BOARD (Raspberry Pi 5 / mini-PC) ocd-core       │
                        │                                                    │
   3x USB cameras ─────▶│  trainer.capture / trainer.monitor                │
   (1280x720 MJPEG)     │    • 3-cam synchronized frames (median burst)     │
                        │    • CameraMonitor: changed-pixel motion FSM       │
                        │      on its own thread; a settled throw (hands-free)│
                        │                      │ frames {cam: BGR}           │
                        │                      ▼                             │
                        │  ThrowSource  (the seam — throw_source.py)         │
                        │    ManualThrowSource : propose nothing (tap)       │
                        │    ModelThrowSource  : board-space warp + tip      │
                        │      model → board-mm contact (x, y)               │
                        │                      │ contact_mm (x, y)           │
                        │                      ▼                             │
                        │  calibration.board_geometry.score_parts           │
                        │    (x,y mm) → (score, sector, ring)  e.g. "T20"    │
                        │                      │ Throw                       │
                        │                      ▼                             │
                        │  trainer.games  (pure engine)                      │
                        │    Count-Up / X01 / Bob's 27 / Shanghai / ...      │
                        │    apply_throw → [GameEvent] → state               │
                        │           │                       │                │
                        │           ▼                       ▼                │
                        │  trainer.throw_store       trainer.outbox (Outbox) │
                        │   frames + label.json       durable on-disk jobs   │
                        │   (ramdisk → SD)            (highscore/throw/elo)   │
                        └───────────┼───────────────────────┼───────────────┘
                                    │ tablet UI (HTTP/JSON)  │ best-effort, offline-tolerant
                                    ▼                        ▼
                            phone / tablet      ┌────────────────────────────────────┐
                            :8788 board UI      │  CENTRAL dataset/model service       │
                                                │  (FastAPI, not in this repository)   │
                                                │   POST /v1/throws   (frames+label)   │
                                                │   POST /v1/highscores, /v1/elo       │
                                                │   GET  /v1/leaderboard, /v1/profile  │
                                                │   model registry: /v1/models[/latest]│
                                                └───────────────┬──────────────────────┘
                                                                │ corrected throws
                                                                ▼
                                                ┌────────────────────────────────────┐
                                                │  GPU box: training (not in this repo)│
                                                │   pull → rebuild cache → train →     │
                                                │   export ONNX → POST /v1/models      │
                                                └───────────────┬──────────────────────┘
                                                                │ new version
                              OTA hot-swap  ◀───────────────────┘
                        trainer.model_sync polls /v1/models/latest,
                        downloads + sha-verifies, swaps ModelThrowSource
                        when idle (no restart, no apt)
```

## Data flow, step by step

1. **Capture (3 cameras).** `trainer.capture` grabs synchronized frames over V4L2 and reduces a
   short burst to a denoised median per camera. In hands-free mode `trainer.monitor.CameraMonitor`
   runs one reader thread per camera and a motion state machine on its own thread: it counts *changed pixels*
   (not frame-mean — a dart is a small localized cluster) and exposes a "throw settled" event with
   3-camera frames. It also detects takeouts (board returns to the empty reference) and re-references.

2. **Board-space + contact (the `ThrowSource` seam).** `trainer/throw_source.py` is the one place
   where "where did the dart land?" is answered, and it is deliberately swappable:
   - **`ManualThrowSource`** (the default with no model): proposes nothing; a player taps
     the board on the tablet and the tap *is* the contact.
   - **`ModelThrowSource`** (when a model is present): loads each camera's board-plane homography
     from `calibration.json`, warps the throw frames (and the empty-board reference) into a common
     **board-space** canonical image, runs the tip-contact model (ONNX on the Pi via onnxruntime,
     or a `.pt` file via torch where PyTorch is installed), and returns a board-mm `(x, y)`.

   Either way the output is the *same* `Proposal(contact_mm=(x,y))`, so nothing downstream changes
   when the model drops in — the manual tap simply becomes a **correction** of the model's guess.
   Each throw records *both* the model's proposal and the human's confirmed point: that delta is the
   training signal.

3. **Scoring (geometry, not ML).** `calibration.board_geometry.score_parts(x_mm, y_mm)` →
   `(score, sector, ring)` is pure deterministic geometry (radii + 18° wedges) re-exported from
   `calibration.board_model`. The server, the UI's tap handler, and the games all use this one
   function, so scoring never drifts at a ring boundary. Origin is the bull, x right, y up, 20 at
   +90°. See `examples/score_a_tap.py`.

4. **Game engine (`trainer/games/`).** A confirmed score becomes a `Throw(score, sector, ring, x, y)`
   handed to the active `Game`. Games are **pure** (no I/O, no cv2, no FastAPI): `apply_throw` returns
   a list of `GameEvent`s (`score_update`, `round_complete`, `bust`, `game_over`, …) and a serializable
   `state()`. Every mode implements the `Game` Protocol in `games/base.py` and registers in
   `games/registry.py` (25 playable modes plus opening phases); adding a mode is one file + one
   registry line. This is why the rules are fully unit-testable — see `examples/play_game.py`.

5. **Local storage (durable first).** `trainer.throw_store` writes each throw's frames + `label.json`
   under the session/round tree. On a Pi, frames stage on a ramdisk (`/dev/shm`, sparing the microSD
   on the hot path) and the slow WebP encode + SD write run on a low-priority background thread;
   highscores and the outbox live on the SD card. The board plays fully **local-only** — a
   `LocalLeaderboard` (file-backed) works with no central server at all.

6. **Optional central service.** `trainer/central_client.py` (`CentralClient` + `Submitter`) submits
   highscores, Elo, and whole throw-sets to the FastAPI **dataset/model service**
   (the maintainers run one; it is not part of this repository). It is **local-first and offline-tolerant**: every submit just
   enqueues to a durable on-disk `Outbox` (`trainer/outbox.py`) and a background worker uploads;
   the game loop never blocks on the network, and the outbox **drains on reconnect**. The service
   stores throws as `Capture` rows (the same corpus the detector trains on), serves aggregate
   leaderboards / Elo / player profiles + insights (CV-only stats: heatmaps, grouping mm), and hosts
   the **model registry**.

7. **The next model.** Corrected throws accumulate centrally. Training
   (not part of this repository) pulls the corpus, trains the tip-contact model, exports
   ONNX, and registers the file with provenance and held-out metrics (a check refuses to
   publish a model worse than the live one). Each board's `trainer.model_sync.ModelSync` polls
   `/v1/models/latest`, downloads + sha256-verifies the file, atomically replaces the local weights,
   and **hot-swaps the `ModelThrowSource` when idle** (between games) — no restart, no apt. Field
   correction-rate per model version is tracked at `/v1/models/page`. A board built from source
   gets the same files from `https://ocdarts.com/ocd/models/` ([`../INSTALL.md`](../INSTALL.md#the-models)).

## Why this shape

- **One seam for detection (`ThrowSource`).** Manual-today / model-tomorrow is a single interface,
  so the entire game/scoring/storage/submit pipeline was built, tested, and shipped *before* the
  model existed — and the model is now a drop-in, not a rewrite.
- **Scoring is geometry, shared everywhere.** No per-surface "normalized ratios"; one
  `score_parts`.
- **Pure game engine.** All rules logic is hardware-free and unit-tested (`trainer/games/tests/`),
  which is what makes the examples in `examples/` run with nothing but the repo on the path.
- **Local-first, central-optional.** A board is fully playable offline; the central service only adds
  shared leaderboards, a growing dataset, and OTA model updates. Losing the network degrades to
  local play and a draining outbox, never data loss.
- **The dataset is a by-product of play.** Every game throw is a labelled capture. Corrections
  are what a later model can learn from.

## Where to read the code

| Concern | Path |
|---|---|
| Capture / motion FSM | `trainer/capture.py`, `trainer/monitor.py` (interface: `trainer/monitor_port.py`), `trainer/motion_fsm.py` |
| Detection seam | `trainer/throw_source.py` |
| Scoring pipeline (decide → score → hold → takeout → visit) | `trainer/pipeline/` (`core.py` wires the stages) |
| Board-space geometry / scoring | `calibration/board_model.py`, `calibration/board_geometry.py` |
| Game engine + modes | `trainer/games/` (`base.py`, `registry.py`, one file per mode) |
| Composition root, process entry (OTA hand-off) | `trainer/server.py`, `trainer/__main__.py` |
| HTTP routes | `trainer/routes/` (one module per domain) |
| Session state | `trainer/session.py`, `trainer/context.py` |
| Local storage | `trainer/throw_store.py` |
| Central client + durable outbox | `trainer/central_client.py`, `trainer/outbox.py` |
| OTA model sync | `trainer/model_sync.py` |
| Model serving (ONNX) | `model/infer.py`, `model/geometry_tip.py`, `model/ring_fit.py`, `model/wire_crops.py` (constants: `model/constants.py`) |
| Central dataset/model service, training | not in this repository |
| Runnable examples | `examples/` |
