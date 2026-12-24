## What this changes, and why

<!-- One or two sentences. Link the issue or discussion if there is one. -->

## How it was tested

- [ ] `python3 -m pytest trainer/games/tests trainer/stats/tests ocd_dartswitch/tests calibration/tests ocd-wled/tests ocd-sfx/tests -q` (from `open-dart-detection/`)
- [ ] `python3 -m pytest trainer/tests -q` (from `open-dart-detection/`)
- [ ] `node ocd-sfx/tests/cues_test.mjs` and `node ocd-sfx/tests/widget_test.mjs` (from `open-dart-detection/`)
- [ ] If the tablet UI changed: `cd trainer/ui && npm run check && npm test && npm run build`, and the
      rebuilt `trainer/static/index.html` is committed
- [ ] On a real board (say which, and what you played)

- [ ] Commits are signed off with `git commit -s` (DCO `Signed-off-by:`)

By opening this pull request you certify under the Developer Certificate of Origin (DCO 1.1) that you
have the right to submit this work and irrevocably license your contribution under **MIT OR Apache-2.0**,
matching the rest of this repository (`LICENSING.md`).
