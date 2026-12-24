# Radial bias — a per-calibration correction of geometry

The geometry estimator (`model/geometry_tip.estimate_arbiter`: shaft lines from the three
cameras, intersected on the board plane) places a dart at `(x, y)` in board millimetres.
Each calibration has a small systematic radial error. The bias `b` (mm) moves every
geometry-served point along its own radius:

```
r' = r - b
```

`b < 0` means geometry reads inward, so the point moves out. `b > 0` moves it in. A radial
shift never changes the sector, only the ring.

Code: `trainer/pipeline/geom_arbiter.py` (`segment_bias`, `_radial_shift`,
`GeomArbiter.bias_status`, `GeomArbiter.learn_bias`). The sample threshold is
`GEOM_ARB_BIAS_MIN_N` in `trainer/params.py`. Tests: `trainer/tests/test_geom_arbiter.py`.

## Where the shift is applied

`_radial_shift(pt, b)` leaves a point unchanged when:

- `b == 0`, or `r <= 0`;
- the point is in or within the outer bull (`r <= OUTER_BULL_MM`) — on tapped darts the
  shift was wrong all 22 times at the bull;
- the shift would carry a point that is on the board (`r <= DOUBLE_OUTER_MM`) off it — it
  was right 10 times and wrong 78 at the outer double wire.

The shift applies to the geometry answer when geometry serves the dart, and to the
per-camera tip ends that arm draws on. It does not apply to a TipNet point, or to the
head's label when those serve the dart.

## What a sample is

One sample per committed dart that geometry answered (`reason == "answered"`, or a holdback
game's `would_answer`): `[geom_x, geom_y, final_x, final_y]`. That is the raw geometry
point, before any shift, and the dart's final point, accepted or corrected.

an accepted dart is the right segment. Players correct a wrong score.
It is not a millimetre-exact position. The estimator only asks whether the ring is right,
which is what an accepted dart guarantees.

For an accepted dart, `final` is the point the board served — the raw geometry point already
shifted by the bias in force at that moment.

Samples are kept per calibration (`cals[calibration_id]`, newest `BIAS_KEEP = 2000`). An
older file's board-wide list is dropped on load. They persist in `<data>/geom_bias.json`
(saved every 10th sample and around the threshold). Each sample is filed under the
calibration the dart was thrown under, not the one current at commit.

## The estimator

`segment_fit(geom, true)` searches `BIAS_GRID` = −6.0 … +3.0 mm in 0.1 mm steps. For each
candidate `b` it counts darts whose ring at the radius the board would serve equals the
ring of their final point, with the sector agreeing (or a final ring with no sector). The
served radius is `r − b`, except the bull is never moved and an on-board point is never
carried off the board — the same rule `_radial_shift` uses.

The answer is the `b` with the highest count. Ties: `0` if `0` is among the best, otherwise
the middle of the best values. Clamped to `BIAS_CLAMP = (−6.0, +3.0)` mm.

Informative darts are those whose ring is right for some candidates and wrong for others.
Mid-bed darts are right for every candidate and carry no evidence about `b`. Results are
cached on the sample list's contents (length, first sample, last sample).

## Which bias a calibration gets

`N = bias_min_n` (200, `DT_GEOM_ARB_BIAS_MIN_N`). `n` is the calibration's own samples,
`n_eff` its informative ones, `full = min(60, N)`, `own_min = min(20, N // 2)`.

| case | bias | `source` |
|---|---|---|
| calibration unknown (`None`) | 0, and nothing is learned | `unknown` |
| `n >= N` and `n_eff >= full` | its own estimate | `calibration` |
| otherwise | `start + w · (own − start)`, `w = min(1, n_eff / full)`, own counted from `n >= own_min` | `settling`; `none` only when the start is 0 and `n < own_min` |

The start comes from earlier calibrations' own estimates: the newest 3 that finished
(`n >= N`), never the current one, never the unknown bucket.

- They agree (2 or more, spread ≤ `BIAS_AGREE_MM` = 1.0 mm, and every one a clean fit: at
  most `BIAS_CLEAN_FIT` = 10% of its informative darts still in the wrong ring at its best
  shift): `start` is the median. The whole correction carries over.
- One of them, they disagree, or any of them is not a clean fit: `start` is `0.5 ×` the
  median. The correction being replaced may be the error the recalibration fixes. The
  clean-fit condition stops a repeated compromise from counting as settled: an error that
  sits mostly on one side of the board averages into one number that still leaves many
  darts wrong, and two such calibrations agree with each other.
- None: `start` is 0.

The hand-over is weighted by informative darts, not by darts. A run of mid-bed darts does
not drain the start to 0. A calibration that sees real ring evidence takes over within
about 60 such darts.

`bias_shape(calibration_id)` is a report, not a gate. The best shift is fitted separately
on opposite halves of the board (top/bottom, left/right, by the dart's final position).
`spread_mm` is the largest gap between opposite halves. `lopsided` means that spread is at
least 1.25 mm once each half has 50 informative darts. It is on the arbiter's report
(`stats["bias"]["shape"]`) and on `/status`. It is never on the scoring screen, and it does
not change the bias. A half-board gate that blocked full carry-over was removed: session-level
permutation tests of half-board gaps on real play were not distinguishable from chance
(every such test p ≥ 0.12, and most calibrations never reach 50 informative darts per half).
Dart-level tests overstated the same gaps because darts cluster by visit. Carry-over is
decided by agreement and the clean fit only. A clean fit that leans to one side hands its
compromise over in full; its own darts take over within about 60 informative darts.

## Closed-loop check

The board serves what `bias_status` says. A right ring is accepted. A wrong ring is tapped.
Three seeds, 400 darts. Two harnesses (a review script and the committed `test_loop_*`
tests) disagree on counts; the ranges cover both.

| case | taps before → now | within 0.35 mm of the truth by |
|---|---|---|
| new error −0.5 mm, one earlier calibration at −2.8 mm | 7–11 → 1–5 | dart ~30–100 (was 200) |
| error −2.0 mm, two earlier calibrations at −2.0 mm | 9–13 → 0–2 | dart 0 |
| error −2.0 mm, no history | 22–24 → 3–10 | dart ~60–100 (was 200) |
| mid-bed play | the start used to drain to 0; it is held, 0 taps | — |

Per-dart change of the served shift on the loop: p95 0.00–0.03 mm, worst single step
0.31–0.56 mm. A per-dart movement limit is not built. An angular term is not built.
Old calibrations' samples are not pruned from `geom_bias.json`.

## The previous rule

At and before trainer 0.10.26: `n >= N` used the calibration's own estimate; otherwise a
board-wide list (newest 2000 samples of every calibration, including the current one) at
`n >= N` applied that whole prior; otherwise the bias was 0. A hard switch at `N`. The
estimate was cached on list length, so a full list froze until the next restart. A
calibration already settled under that rule keeps its own estimate; the guarded fit moves
stored values once on the update.
