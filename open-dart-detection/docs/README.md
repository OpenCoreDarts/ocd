# Docs index

New here? Read in this order:

1. [`../README.md`](../README.md) → [`../INSTALL.md`](../INSTALL.md) → [`../CONTRIBUTING.md`](../CONTRIBUTING.md)
   — what it is, how to run it, how to contribute.
2. **[`ARCHITECTURE.md`](ARCHITECTURE.md)** — how the parts fit together: capture → board space →
   the `ThrowSource` seam → scoring → games → storage, and the optional central service.
3. **[`DETECTION.md`](DETECTION.md)** — how a throw becomes a score.
4. [`../examples/`](../examples/) — small runnable examples without hardware: `play_game.py`
   (drive a Count-Up game through `trainer.games`) and `score_a_tap.py` (board millimetres → score).

## Running a board

- [`../HARDWARE.md`](../HARDWARE.md) — the computers, cameras, light and tablets it runs on.
- [`WITHOUT_OCDARTS.md`](WITHOUT_OCDARTS.md) — what a board does without any server, and how to
  install and update from your own copy of the packages.
- [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md) — common problems and their fixes: cameras busy, low
  frame rate, calibration drift, the model not loading, the central service away.
- [`tunables.html`](tunables.html) — the timing controls between darts, with pictures.
- [`CORRECTION_POLICY.md`](CORRECTION_POLICY.md) — what to correct on the board and what to leave.
- [`../SUPPORT.md`](../SUPPORT.md) — where to ask, and what a good bug report has.

## Detection and calibration

- [`flows.html`](flows.html) — the flows on one page: throw → verdict → model → gates → record,
  the radii that get confused, and which instrument can settle which question.
- [`RIG_FRAME.md`](RIG_FRAME.md) — how one model serves boards whose cameras sit differently.
- [`RADIAL_BIAS.md`](RADIAL_BIAS.md) — how a board corrects its own geometry, per calibration.
- [`CALIBRATION_ORIENTATION.md`](CALIBRATION_ORIENTATION.md) — how the board's rotation is found.
- [`LENS_DISTORTION_SCOPE.md`](LENS_DISTORTION_SCOPE.md) — lens distortion, measured and closed.

## The models

The trained model files are published at `https://ocdarts.com/ocd/models/` (the list:
[`MODEL.json`](https://ocdarts.com/ocd/models/MODEL.json)); their terms are
[`../../MODEL_LICENSE.md`](../../MODEL_LICENSE.md), and [`../INSTALL.md`](../INSTALL.md#the-models)
shows how a source build uses them. `../model/` is the serving code. Training and its data are
not part of this repository.

## APIs

- [`BUILD_ON_THE_BOARD.md`](BUILD_ON_THE_BOARD.md) — build an app or an add-on on a board you
  have: the event stream, what you may control, and a worked add-on.
- [`EVENTS_API.md`](EVENTS_API.md) — the read-only event stream another app follows a board with.
- [`CONTROL_API.md`](CONTROL_API.md) — how an outside app finds a board, is allowed to control it,
  and lets go.
- [`BOARD_API.md`](BOARD_API.md) — the HTTP and plugin contract the board exposes.
- [`SIGNER_CONTRACT.md`](SIGNER_CONTRACT.md) — the open contract a signer app implements to play on a
  board: the pass event, the board's code, check digits, refusal codes and test vectors.
- [`RESULT_FORMAT.md`](RESULT_FORMAT.md) — the signed result a board writes for a finished game: every
  field, how to check it with the program in this repository, corrections, and test vectors.
- [`ARCHIVE_FORMAT.md`](ARCHIVE_FORMAT.md) — the `.ocd-archive` file: envelope, keys, plain text,
  how a restore merges, and test vectors.
- [`INDEX_FORMAT.md`](INDEX_FORMAT.md) — leaderboards and averages anyone can build from signed
  results: the program, which results count, lists of trusted boards, and test vectors.

## Statistics and performance

- [`STATISTICS.md`](STATISTICS.md) — what the board measures about a player, and how.
- [`PERFORMANCE_PI.md`](PERFORMANCE_PI.md) — where the milliseconds go on the board computer.
- [`PERFORMANCE_TABLET.md`](PERFORMANCE_TABLET.md) — jank and input latency in the browser.
