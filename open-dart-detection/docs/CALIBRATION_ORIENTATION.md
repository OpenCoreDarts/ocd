# Calibration orientation

Which of the 20 rotations puts the 20 sector at the top. A wrong rotation scores every dart a
sector off, and nothing else looks broken: the rings and the wires are the same, only the numbers
moved.

## Calibrate replaces a confirmed orientation until you confirm again

The solver overwrites `calibration.json` with an **auto-detected** orientation and no
`source: "confirmed"`, so `composed()` falls back to the stale global `OFF` table. A fresh solve
can sit a whole sector (18°) or two (36°) off the confirmed frame. The rings and the wires still
match, so nothing else looks broken.

**Rotate the board, then Calibrate, then Confirm orientation.** A rotated board is the case
autodetect cannot save: the geometry is identical (same plane, same rings, same wires — only the
numbers moved), so the drift check correctly reads about 0°. Only a person can say which spoke
is the 20.

The board shows this until you confirm: `/status.calibration.orientation_confirmed`, a `next` hint
and a journal line on the `/calibrate` response, and a persistent red
**"confirm orientation — scoring is a sector off!"** in the UI.
`trainer/tests/test_orientation_guard.py` covers it.

**Do not confuse the two frame metrics** (`calibration/frames.py`):
`relative_rotation_deg` is the composed frame (it includes the 18° steps of orientation) — what
the warp uses. `drift_deg` is the raw geometry, folded into the ±9° sector residual — whether a
camera has physically moved. Orientation is a discrete confirmed label. Geometry is what drifts.
Comparing composed frames to detect a moved camera reports 18° or 36° on a board whose cameras
have not moved.

## How a rotation is chosen

The single-colour sectors alternate black and white, so colour alone narrows twenty rotations to
ten. It does not pick one.

When the board is connected, an optional service can suggest a rotation from the camera pictures.
The suggestion is a pre-fill. A person confirms it: each camera shows the board, and the picture
turns until the physical 20 sits under the 20. Confirm writes that rotation and the board reloads
it. Offline, or when there is no suggestion, confirm the rotation by hand.

`POST /calibrate/orientation/autodetect` asks for the suggestion.
`GET /calibrate/orientation/preview` shows each camera's board at a chosen rotation.
`POST /calibrate/orientation` stores the confirmed rotation.
