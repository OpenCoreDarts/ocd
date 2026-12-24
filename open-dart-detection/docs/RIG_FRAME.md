# The rig frame — one model, boards with different camera layouts

A model trained on board-plane images still cares which camera is which. This note says what
the rig frame measures, what the numbers mean, and how a board applies the stamp.

## Why channel order is geometry

Calibration aligns the board, not the dart. The homography is exact for points in the board
plane, so the warped board looks the same from all three cameras. A dart stands about 30 mm
out of that plane. The homography projects that point to the wrong place, displaced radially
away from the camera that saw it.

| channel group | what differs per camera |
|---|---|
| diffs (0–2) | the dart blob is smeared away from that camera's azimuth — the depth signal |
| shaft lines (3–5) | three lines that meet at the tip because they come from three directions |
| coverage (6–8) | each camera sees and clips a different part of the board |

The channel index is the viewpoint: "this is the view from over there." Put channel 1's
parallax in channel 0's slot and the dart leans the wrong way.

On one frozen set of 129 throws, the same model scored **80.6%** exact with the cameras in
the trained order and **62.0%** with the channels permuted: **18.6 points**. The direction
is certain. The size is one draw on a set whose error bar is several points, so do not use
18.6 as a budget for anything smaller. State which frame each model was trained in before
comparing two models. `frame` is written into `tipnet_metrics.json`.

## Two ways to be portable

**Train the order away.** A cyclic shift of the camera channels makes the model invariant to
which camera is first. That gives up the prior "channel 1 sits a known angle from channel 0".
The accuracy cost of that invariance has not been re-measured across seeds.

**Derive the order.** `calibration.frames.rig_frame(cal)` returns `(order, φ)`:

1. **Sort the cameras counter-clockwise by azimuth.** Azimuth comes from the homography, with
   no intrinsics: `G = H⁻¹` maps board to pixel, its third row is the projective depth, and
   the gradient `(g31, g32)` points away from the camera, so the azimuth is
   `atan2(-g32, -g31)`.
2. **Start the cycle at the camera that opens the smallest angular gap.** The rule uses only
   the gaps between cameras, so rotating the whole ring does not change it.
3. **Rotate the board frame by −φ**, where φ is the azimuth of channel 0, so channel 0 always
   looks in from 0°. The rotation is baked into the homographies
   (`Hc[n] = R(−φ) · composed(cal, n)`). Warps, coverage masks and shaft lines land in that
   frame. Labels follow (`to_rig_mm`); predictions come back (`to_board_mm`) because scoring
   uses board millimetres.

A symmetric ring (120° / 120° / 120°) ties the smallest-gap rule. It needs no tie-break:
every cyclic start lands on the same azimuths (0° / 120° / 240°) after step 3. The rule
only has to be decisive when the ring is lopsided. An example of a lopsided ring is gaps
of about 96° / 132° / 132°, where the smallest gap wins by a wide margin.
`calibration` tests cover the symmetric tie.

USB re-enumeration and a ring mounted at any rotation then present the same geometry, with
no channel-permutation augmentation.

The frame does not remove real differences: camera spacing, elevation, distance, optics, or
lens distortion. Those change the parallax itself. Only throws from those layouts teach them.

## What training in the rig frame measured

Four cold seeds per frame, paired on seed, same recipe, same corrected cache, same 129-throw
set. Exact score is the best epoch. Robust exact is the mean of the last five evaluations.

| frame | exact (best epoch) | exact (robust) | median |
|---|---|---|---|
| board (`usb`) | 78.5% ± 1.5 (77.5 – 80.6) | 76.8% ± 1.0 | 10.9 ± 0.8 mm |
| rig (`rig_frame_v1`) | 78.1% ± 3.4 (75.2 – 83.0) | 74.5% ± 1.3 | 10.4 ± 0.2 mm |

Paired gap (board − rig), per seed:

```
exact :  [+5.4, +0.8, +0.8, -5.4]   mean +0.4  sd 4.5  t = 0.2
robust:  [+4.0, +3.0, +1.0, +1.0]   mean +2.3  sd 1.5  t = 3.0
```

On exact score the two frames are not distinguishable: the paired gap is +0.4 against a
spread of 4.5. A single earlier run that looked like a 6-point cost was the top of the
board-frame range against the bottom of the rig-frame range. Robust exact is about 2 points
lower for the rig frame, and all four seeds have the same sign. Four pairs is a thin sample.
Two candidates, neither settled: the rig-frame runs are noisier (sd 3.4 against 1.5), so a
mean of the last five evaluations penalises a run that has not settled; or the constant
rotation meets something in the pipeline that is not rotation-symmetric (a mask, a crop, a
padding edge).

A separate single-run comparison (four seeds, paired, EMA weights) agreed on exact score
(73.62% board, 73.65% rig; paired gap −0.02) and moved the localisation tails: median
11.25 mm against 10.54 mm, p90 23.52 mm against 27.32 mm. Exact score is the metric that
decides a game.

Near-wire weighting must measure distance to the wire in the same frame as the labels. An
earlier run measured it in board millimetres against rig-frame labels and mined the wrong
throws. The distance now uses the label frame.

## How a board applies it

The export stamps `channel_order: rig_frame_v1` into the ONNX from the cache the weights
were trained on. `trainer/throw_source.py` reads that stamp, builds geometry to match, and
rotates predictions back to board millimetres. A cache built in one frame is not reused for
the other: the labels are rotated, and nothing downstream would notice a mismatch.

A board has to understand the stamp before a `rig_frame_v1` model is published to it.
Software that ignores the metadata feeds cameras in USB order — the silent channel-order
failure above.
