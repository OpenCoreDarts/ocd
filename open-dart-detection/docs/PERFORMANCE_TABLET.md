# Performance — the tablet

Jank and input latency in the browser. The camera computer is
[`PERFORMANCE_PI.md`](PERFORMANCE_PI.md).

Reference device: **Samsung SM-T510**. It is the slowest tablet these numbers were taken on,
and the one the budget is set against.

`GET /perf` on the board cannot see the tablet. Client numbers are collected from the page
itself.

## How to collect

1. Set `DT_PERF=1` in `/etc/ocd-core/config.env` and restart the trainer.
2. Reload the tablet page. The client reads `perf` from `/status` at page load. A tab opened
   before the restart stays dark for the whole session and posts nothing.
3. Play. Drags and long tasks are captured as they happen.
4. `GET /perf` → `drags` and `client`. Check `drags.n > 0` early.

`trainer/ui/src/lib/perf.ts` batches to `POST /perf/client` every 15 s, capped at 200
buffered samples. When `DT_PERF` is off the cost is one boolean check.

## Baseline (trainer 0.7.9)

Drag of the crosshair, three drags, 453 frames, 9 janked frames, 2.0% jank, worst frame
117 ms, median worst frame 0 ms. Most drags had no stalled frame. All nine janks came from
one drag. An earlier hand measurement of the same gesture, before the UI was split into
modules, was 11 frames, 7 janked, worst 113 ms. Three drags can refute a regression that
large. They cannot resolve a small one. Treat 2.0% as "no regression detected". Only the
crosshair driver was sampled. There is no glide-versus-crosshair comparison.

| kind | n | p50 | p95 | worst |
|---|---:|---:|---:|---:|
| `longtask` | 13 | 81 ms | 103 ms | 103 ms |
| `inp` | 0 | — | — | — |
| `layout-shift` | 0 | — | — | — |

Zero INP entries means no interaction crossed the 100 ms `durationThreshold`. Zero layout
shift means the bust line does not reflow the board. Thirteen main-thread blocks at p50
81 ms, in a session of about 38 darts, is the remaining cost.

`PerformanceObserver` attribution names the frame, not the function. Same-document script
is routinely `name: "unknown"`. A named span has to be added around a suspect
(`renderView`, the board redraw, poll processing) before a long task can be blamed.

## The long tasks were the dart-slot fit (trainer 0.11.91)

Same tablet, raster board, one 501 game of 33 darts, `DT_PERF=1`:

| kind | n | p50 | p95 | worst |
|---|---:|---:|---:|---:|
| `longtask` | 125 | 85 ms | 137 ms | 959 ms |
| span `renderView` | 123 | 82 ms | 97 ms | 101 ms |

About four long tasks per dart, lined up with `renderView`. The two worst (959 ms and
828 ms) are consistent with a feedback capture freezing the main thread. They are not
labelled as that.

A design-harness profile (same settings, Chrome CPU throttled 6×, 40 calls) put **89%** of
`renderView` in `sizeSlotText`, the fit of the three dart slots. It ran up to three times
a repaint, and each fit alternated writes and reads: two forced layouts per slot, then up
to six check passes. Half the samples were `getBoundingClientRect`.

The fit in `trainer/ui/src/app/visit.ts` remembers what it depends on (every value's markup
and note, every slot's size, `document.fonts.status`) and returns the same size without
measuring. A real fit batches its reads and writes. At 6×, `renderView` p50 went from
48 ms to 10 ms when the slots were unchanged, and from 42 ms to 18 ms when every call
changed a slot. Test: `trainer/tests/ui/test_slot_fit_memo.py`.

On the tablet (its WebView, a CPU profile over 150 s of play, per dart) `renderView` went
from 78 ms to 41 ms and the slot fit from 74 ms to 29 ms. The harness had hidden a cost:
the memo's own size check (`clientWidth`) was the first read after `renderSlots` rebuilt
the slots, and it forced a page layout (1.1 s of 1.9 s in that profile). Unchanged slots
are kept (a signature in a `WeakMap`, not a DOM attribute — an attribute's separators broke
the screen capture's XML) and a `ResizeObserver` replaces the size read. `contain: strict`
on the slot row measured 43 ms and was reverted. The same profile showed a 1.9 s raster
bake (`toBlob`) once per page load, deferred to idle, not once per game.

## What the samples can and cannot say

| claim | what the samples support |
|---|---|
| splitting the UI into modules did not regress crosshair drags | 2.0% jank, median drag clean, against a 64% hand measurement |
| input latency on the SM-T510 | no INP over 100 ms in the 0.7.9 sample |
| layout after the bust-message change | no layout-shift entries in that sample |
| glide versus crosshair | no sample; the pan mode has to be switched during a session |
| which function caused the 13 long tasks in the 0.7.9 sample | not known from the observer; the later named span puts the 0.11.91 tasks on `renderView` |
