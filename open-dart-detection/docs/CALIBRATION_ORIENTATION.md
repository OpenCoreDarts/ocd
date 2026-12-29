# Calibration orientation

Which of the 20 rotations puts the 20 sector at the top. A wrong rotation scores every dart a
sector off, and nothing else looks broken: the rings and the wires are the same, only the numbers
moved.

## Calibrate replaces a confirmed orientation until you confirm again

The solver overwrites `calibration.json` with an **auto-detected** orientation and no
`source: "confirmed"`, so `composed()` falls back to the stale global `OFF` table. A fresh solve
can sit a whole sector (18°) or two (36°) off the confirmed frame. The rings and the wires still
match, so nothing else looks broken.

**Rotate the board, then Calibrate, then Find the 20.** On a rotated board the geometry is
identical (same plane, same rings, same wires, only the numbers moved), so the drift check correctly
reads about 0°. The printed numbers are the only thing that tells it apart, and a person confirms them.

The board shows this until you confirm: `/status.calibration.orientation_confirmed`, a `next` hint
and a journal line on the `/calibrate` response, and a persistent red
**"find the 20: until then every score can be a field off"** in the UI.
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

The board suggests the rotation itself, without the internet, from two things that know nothing of
each other (`trainer/orientation_suggest.py`):

- **The numbers.** `calibration/number_ring.py` unrolls the ring around the board into a strip and
  compares it with the twenty possible strips, all numbers at once. A number it cannot make out costs
  little, because its neighbours are known.
- **The last confirmed calibration.** A camera that still hangs where it hung has the same rotation as
  then (`calibration/orientation.py::turn_as_before`). It cannot notice a board that was turned by whole
  fields.

When they agree, the page says so. When they differ, the numbers count, and the page says that something
changed. A person always confirms: each camera shows the board with its whole number ring, a tap on the
printed 20 brings it to the top, and Confirm writes that rotation and the board reloads it.

`POST /calibrate/orientation/autodetect` answers `{"proposed": {camera: {"k", "from", "sure"}}}`, where
`from` is `both`, `numbers` or `before`. Where the two differ, `before` holds the rotation of last time.
`GET /calibrate/orientation/preview` shows each camera's board at a chosen rotation.
`POST /calibrate/orientation` stores the confirmed rotation.
