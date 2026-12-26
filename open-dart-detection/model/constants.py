"""Shared constants with no heavy dependencies — importable without torch/cv2.

Kept separate so the Pi inference path (trainer.throw_source) and the training/flywheel scripts can
share a single source of truth without pulling torch in just to read a number. What only training
reads stays in the training tree.
"""

NORM_MM = 170.0     # board radius (mm); tip-contact labels are normalised by this

# Where a dart goes when the model's outside-mass says it left the board but the point readout does
# not (trainer.throw_source.propose). The DIRECTION is kept — the point's angle names the right
# wedge 87.3% of the time on flagged misses, which is what MISS·13 needs — and only the radius is
# replaced, because the radius is the part the soft-argmax provably gets wrong (it is the MEAN of
# the heatmap, so rim mass drags it inward: 69% of human-tapped misses were scored as board hits,
# median 12.9mm short, measured on the rig).
# 180mm is the measured median radius of a real miss (179.4mm over 229 human-tapped misses on the
# rig; 178.3mm on the holdout), i.e. just past the 170mm double wire — a miss usually only just
# leaves the board. It is a NOMINAL stand-in, not a measurement of the individual dart: the position
# of a gated miss is honest about direction and admittedly a guess about distance. That is already
# how the schema treats it — an accepted miss carries has_pos False, so it teaches the wedge and not
# the millimetres (the segment loss).
MISS_NOMINAL_MM = 180.0

# How the model's 9 input channels map to physical cameras. Stamped into every published .onnx
# (the export step) and read back by the rig at load time (trainer/throw_source), so a
# model and a rig can never silently disagree — feeding the wrong camera into a channel costs 18.6
# points of exact score with no error anywhere.
#   "usb"             — physical camera index order (/dev/video enumeration). Models published
#                       without a frame stamp carry no metadata and mean this.
#   "azimuth_ccw_v1"  — cameras sorted counter-clockwise by their azimuth around the board
#                       (calibration.frames.canonical_camera_order). Portable across rigs: another board's rotated layout lands in the same channel semantics as the reference.
#   "rig_frame_v1"    — azimuth-sorted AND rotation-canonicalised: the cyclic start is anchored to
#                       the rig's own geometry (smallest camera gap) and the board frame is rotated
#                       so channel 0's camera sits at azimuth 0°. See calibration.frames.rig_frame.
#                       Portable WITHOUT --cam-perm-aug, which is the point: forcing permutation
#                       invariance cost 7 points of exact score (80.6% -> 73.6%),
#                       because the model can no longer use each channel's parallax
#                       direction as a prior. Predictions come back in the rig frame and are rotated
#                       to board mm by the caller (model.infer.to_board_mm).
CHANNEL_ORDER = "azimuth_ccw_v1"
CHANNEL_ORDER_RIG = "rig_frame_v1"
CHANNEL_ORDER_LEGACY = "usb"

# Solver trust bar (mm reproj). The wire/ring solver is BIMODAL: every clean fit on record lands at
# 7.96-8.69mm (20 genuine wires, 0 interpolated) and every bad-mode fit at 15.26-15.78mm (19 wires +
# 1 interpolated, geometry rotated 6.5°) — nothing in between, ever (survey: 16 good
# solves, 3 bad-mode sightings). 12.0 splits the band. Shared by:
#   - trainer /calibrate accept   (a fit above this must not go live),
#   - trainer /calibrate/drift    (a fit above this cannot judge drift — inconclusive, not an alarm),
#   - model.frame_audit           (a re-solve above this cannot judge a session).
# One constant so "trusted to go live" and "trusted to judge" can never drift apart. The pre-incident
# /calibrate limit was 20.0, which let the bad mode go live.
CAL_TRUST_REPROJ_MM = 12.0

# Production ring gate (must match trainer/params.py — shared so Phase-A reclassify cannot
# drift from live /calibrate). A ring ON the metal separates two colours at ≥ this many of
# 20 wire crossings; a saturated same-colour crossing means the ring clipped into a bed.
CAL_MIN_RING_FLIPS = 15
CAL_MAX_COLORED_SAME = 1
CAL_MIN_WIRES = 18
# A camera with fewer wires, down to this many, counts only when both rings and the colour change across the wires
# agree at CAL_CONFIRM_FLIPS of 20 or better (calibration.wire_color_check.enough_wires). Measured by hiding wires in
# real pictures: what passes that way is at most 2.8 mm off anywhere on the board.
CAL_MIN_WIRES_CONFIRMED = 16
CAL_CONFIRM_FLIPS = 19
CAL_MAX_INTERP = 0
