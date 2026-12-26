# Contributing

Thanks for your interest. Open Core Darts scores a real dartboard from three cameras and runs the
games on it; this repository is the board software. Quick orientation:

- **What it is:** [`README.md`](open-dart-detection/README.md), then [`docs/ARCHITECTURE.md`](open-dart-detection/docs/ARCHITECTURE.md) and
  [`docs/README.md`](open-dart-detection/docs/README.md) (the doc index).
- **Set up:** [`INSTALL.md`](open-dart-detection/INSTALL.md) (developer section).
- **Packages:** [`packaging/README.md`](open-dart-detection/packaging/README.md) (the maintainers' release build runs the same script; the public CI does not build packages).
- **Where to ask:** [`SUPPORT.md`](SUPPORT.md).

## Dev loop

```bash
[ -d trainer ] || cd open-dart-detection
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
pip install onnxruntime==1.31.1
pip install ruff==0.17.6

python3 -m pytest trainer/tests -q                                          # the board app
python3 -m pytest trainer/games/tests -q                                    # game rules
python3 -m pytest trainer/stats/tests -q                                    # stats
python3 -m pytest ocd_dartswitch/tests -q                                   # the mode switch
python3 -m pytest calibration/tests -q                                      # calibration
python3 -m pytest ocd-wled/tests -q                                         # the LED bridge
python3 -m pytest ocd-sfx/tests -q                                          # the sound kit
node ocd-sfx/tests/cues_test.mjs
node ocd-sfx/tests/widget_test.mjs
(cd trainer/ui && npm ci && npm run check && npm test && npm run build)     # the tablet UI
```

The lint that CI runs, from the repository root:

```bash
ruff check .
```

With `pytest-xdist` installed the tests run in parallel. Public CI installs it; without it, leave `-n auto` out:

```bash
python3 -m pytest trainer/tests -q -n auto
```

The Android unit tests and ktlint are run by the maintainers, not by public CI:

```bash
cd android && ./gradlew ktlintCheck testDebugUnitTest
```

**No hardware needed.** Everything that matters has tests that run without cameras, a GPU or the Pi.
`trainer.server.create_app(...)` takes its capture, model and submitter as arguments, so `TestClient` exercises
real flows with fakes.

`pytest.ini` leaves out the tests that need a browser or files that are not in this repository.

**The tablet UI is a built file.** After a change under `trainer/ui/src`, check the types, build, and commit
`trainer/static/index.html` with it. The build does not check the types.

```bash
npm run check
npm run build
```

A second target, `build:hub`, builds the hosted page. It needs `DT_RELAY_PROVIDER` and `DT_HUB_OUT_DIR`, and the
board does not need it.

## Conventions

- **Python:** PEP 8. From the repository root, `ruff check .` is the lint CI runs (`ruff.toml`). Type hints on public functions,
  `with open(...)` for files, prefer pure functions (the `games/` engine takes no I/O). Match the
  surrounding style — comments explain the *why*, not the *what*.
- **Tests first / alongside.** A bugfix should come with a regression test; a feature with coverage.
  Keep the suites green.
- **New game mode:** see the steps below.
- **Don't commit secrets** (tokens, keys) or machine-specific paths/IPs. Code that needs a token
  reads it from the environment.
- **Commits:** conventional-ish prefixes (`feat`/`fix`/`refactor`/`docs`/`test`), present tense,
  say *why*. Keep changes focused.

### Adding a game mode

1. Add `trainer/games/<mode>.py` with the `Game` protocol (`trainer/games/base.py`). If it has per-visit state,
   implement the optional `new_visit()` (idempotent); the protocol's notes explain it.
2. Register it in `trainer/games/registry.py`.
3. Add `trainer/games/tests/test_<mode>.py`.
4. Add a stats pack in `trainer/stats/packs/__init__.py` (`PACKS`) and a label in `trainer/stats/player.py`
   (`MODE_LABELS`). `trainer/stats/tests/test_packs_conformance.py` fails without them.
5. Count it in the README. `trainer/tests/test_readme_mode_count.py` compares that number with the picker.

## Submitting

1. Fork [`opencoredarts/ocd`](https://github.com/opencoredarts/ocd) and branch off `main`.
2. Make the change + tests; run the suites above.
3. Sign off each commit with the [Developer Certificate of Origin (DCO 1.1)](https://developercertificate.org/).
   This adds the line `Signed-off-by: Name <email>`:

   ```bash
   git commit -s
   ```
4. Open a pull request describing the change and the verification you ran.

### Contribution licence & how PRs land

Every contribution submitted to this repository is dual-licensed under **MIT OR Apache-2.0**
([`LICENSING.md`](LICENSING.md)), with no exceptions. By submitting a pull request with a DCO
`Signed-off-by:` line, you certify that you have the right to submit the work under both MIT and
Apache-2.0.

This repository is the public board software. Contributions land here as pull requests.

## Where to ask

Questions go to [GitHub Discussions](https://github.com/opencoredarts/ocd/discussions), bugs to
[GitHub Issues](https://github.com/opencoredarts/ocd/issues). For detection and calibration
questions, read [`docs/DETECTION.md`](open-dart-detection/docs/DETECTION.md) first.
