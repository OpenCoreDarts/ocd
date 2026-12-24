"""The median burst ERASES a dart that landed late in the buffer.

Reported from the board, twice, and still happening after board_change was fixed to read all three
cameras: "no throw detected... and it's always the lower-right, 2 / 17 around there". Pressing
"Detect now" then finds the dart, in the right place.

The decision log, on 0.3.80 (the first build that records per-camera board change):

    inc=0  inc_cams={'0': 0, '1': 0, '2': 0}  empty_change=861  peak=180  bounce=True

ALL THREE cameras report zero incremental change, while the board differs from the empty reference
by 861 px — a dart is plainly there. So this is NOT a blind spot; the frames handed to detection
genuinely do not contain the new dart.

Why: the event frame set is `median_burst(last 5 buffered frames)`. A median is a per-pixel MAJORITY
VOTE. Camera 1 runs at 7.5 fps (the known FPS-drop bug), so five frames span 0.67 s — reaching back
to before the dart landed. If the dart is present in only 2 of the 5, the median votes it away and
the "after" frames are pixel-identical to the "before" frames. inc = 0, on every camera at once.

And that is why it is POSITIONAL. The motion state machine that decides WHEN to grab the burst runs
on camera 0 alone. A dart in cam0's weak region (the lower-right — 2 / 17) makes a small, short
motion blip, so motion falls back under the threshold almost at once and the event fires settle_s
(0.25 s) later — while the buffer is still mostly pre-dart frames. A dart in front of cam0 produces
a long, loud burst, the event fires later, the buffer has filled with post-dart frames, and the
median keeps it. Same code, opposite outcome, decided by where the dart landed.

The fix: median only the frames captured AFTER the dart came to rest.
"""
import time

import numpy as np

from trainer.monitor import CameraMonitor, board_change

H, W = 180, 320
_THROW_THRESH = 35          # trainer/server.py: inc below this = "nothing landed"


def board(dart=False):
    f = np.full((H, W, 3), 60, np.uint8)
    if dart:
        f[70:96, 150:176] = 255          # a dart: a small bright cluster
    return f


def _monitor(fps_frames, landed_at):
    """A monitor whose buffers hold `fps_frames` — a list of (age_s, has_dart) per camera."""
    m = CameraMonitor(devices={0: "/dev/null", 1: "/dev/null", 2: "/dev/null"})
    now = time.time()
    for c in (0, 1, 2):
        m._caps[c] = object()                       # pretend the camera is open
        for age, has_dart in fps_frames:
            m._buf[c].append((now - age, board(dart=has_dart)))
    return m, now - landed_at


def test_the_median_ERASES_a_dart_that_landed_late_in_the_burst():
    """THE bug. cam at 7.5 fps -> the 5-frame buffer spans 0.67s. The dart landed 0.25s ago, so it
    is in the newest 2 frames only. 2 out of 5 is a minority: the median votes it away."""
    # newest first: ages 0.00 0.13 0.27 0.40 0.53  (7.5 fps)  — dart landed 0.25s ago
    frames = [(0.00, True), (0.13, True), (0.27, False), (0.40, False), (0.53, False)]
    m, landed_at = _monitor(frames, landed_at=0.25)

    stale = m._median_frames()                       # what the rig actually used
    assert board_change(stale, {c: board(dart=False) for c in (0, 1, 2)}) < _THROW_THRESH, \
        "test setup is wrong — the median was supposed to erase the dart"

    # ...and this is what detection saw: a board identical to the one before the throw.
    assert board_change(stale, {c: board(dart=False) for c in (0, 1, 2)}) == 0, \
        "inc would have been 0 on every camera — exactly what the rig logged"


def test_median_frames_survives_concurrent_buffer_appends():
    """iterating the live deque while a reader appends raised
    `RuntimeError: deque mutated during iteration`, killed motion-fsm, and left
    auto detection dead (manual /detect still worked). Snapshot must not iterate
    the live ring.
    """
    import threading
    m, _ = _monitor(
        [(0.00, False), (0.10, False), (0.20, False), (0.30, False), (0.40, False)],
        landed_at=0.05,
    )
    stop = threading.Event()

    def mutator():
        now = time.time()
        while not stop.is_set():
            for c in (0, 1, 2):
                m._buf[c].append((now, board(dart=False)))
            time.sleep(0)

    t = threading.Thread(target=mutator, daemon=True)
    t.start()
    try:
        for _ in range(200):
            out = m._median_frames()
            assert set(out) == {0, 1, 2}
    finally:
        stop.set()
        t.join(timeout=1.0)


def test_medianing_only_the_SETTLED_frames_keeps_the_dart():
    """The fix: a frame captured after the dart came to rest always contains the dart. Median those
    and nothing else, and the dart survives on every camera."""
    frames = [(0.00, True), (0.13, True), (0.27, False), (0.40, False), (0.53, False)]
    m, landed_at = _monitor(frames, landed_at=0.25)

    ev = m._settled_frames(landed_at, min_frames=2)
    assert ev is not None, "there were 2 post-landing frames — enough to emit"
    inc = board_change(ev, {c: board(dart=False) for c in (0, 1, 2)})
    assert inc > _THROW_THRESH, \
        "the dart is STILL being erased — inc %d would be ignored as 'nothing landed'" % inc


def test_it_WAITS_rather_than_emit_a_burst_that_would_erase_the_dart():
    """Right at settle there may be only ONE post-landing frame. Emitting then is what loses the
    dart, so _settled_frames must say 'not yet' and let the caller wait for the camera to catch up."""
    frames = [(0.00, True), (0.15, False), (0.30, False), (0.45, False), (0.60, False)]
    m, landed_at = _monitor(frames, landed_at=0.08)

    assert m._settled_frames(landed_at, min_frames=3) is None, \
        "emitted with only 1 post-landing frame — the median will erase the dart"
    assert m._settled_frames(landed_at, min_frames=1) is not None, \
        "at the deadline we must still emit SOMETHING rather than drop the throw"


def test_a_fast_camera_is_unaffected():
    """At 30 fps the 5-frame burst spans 0.17s, so a dart that landed 0.25s ago is in ALL of them.
    That is why this only ever bit the slow camera / the quiet corner of the board."""
    frames = [(0.00, True), (0.03, True), (0.07, True), (0.10, True), (0.13, True)]
    m, landed_at = _monitor(frames, landed_at=0.25)

    for ev in (m._median_frames(), m._settled_frames(landed_at, min_frames=3)):
        assert board_change(ev, {c: board(dart=False) for c in (0, 1, 2)}) > _THROW_THRESH


def test_an_empty_board_still_reads_as_cleared():
    """The fix must not invent a dart out of a takeout: post-settle frames of a cleared board must
    still diff to ~0 against the empty reference."""
    frames = [(a, False) for a in (0.00, 0.13, 0.27, 0.40, 0.53)]
    m, landed_at = _monitor(frames, landed_at=0.25)
    ev = m._settled_frames(landed_at, min_frames=2)
    assert board_change(ev, {c: board(dart=False) for c in (0, 1, 2)}) == 0
