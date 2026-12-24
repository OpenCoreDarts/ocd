""""Did a dart land?" must not be decided by ONE camera.

Reported from the board (501 h2h): darts repeatedly missed "all around double 2" — and
pressing "Detect now" found them instantly, in about the right place. So the dart WAS there and the
model could see it. What failed was the question "did anything land?", which board_change answered by
looking at camera 0 alone:

    ga = resize(a[0]); gb = resize(b[0]) # a[0], b[0] — cam0 only

Double 2 sits at the far outer edge of the board, well away from cam0 and at a steep angle, so cam0
sees almost no change. `inc` came back 0, the throw was classified as a bounce-out, and discarded.
The real log line: motion=0 peak=540 inc=0 empty_change=299 bounce_candidate=True — a big impact,
and "no new dart on the board".

That is why it failed in a REGION rather than at random. Three cameras exist precisely so that a dart
invisible to one is visible to another; asking only one threw that away.
"""
import numpy as np

from trainer.monitor import board_change, board_change_per_cam

H, W = 180, 320


def blank():
    return np.zeros((H, W, 3), np.uint8)


def with_dart(cam_frames, cam, x, y, r=14):
    """Paint a bright blob — a dart, as ONE camera sees it."""
    f = cam_frames[cam].copy()
    f[max(0, y - r):y + r, max(0, x - r):x + r] = 255
    cam_frames = dict(cam_frames)
    cam_frames[cam] = f
    return cam_frames


def test_a_dart_only_ONE_camera_can_see_still_counts_as_landed():
    """THE bug. cam0 is blind to it (double 2), cam2 sees it plainly. It landed."""
    before = {0: blank(), 1: blank(), 2: blank()}
    after = with_dart(before, 2, 200, 90)          # only camera 2 changes

    per = board_change_per_cam(after, before)
    assert per[0] == 0 and per[1] == 0, "the test's own setup is wrong: cam0/cam1 should see nothing"
    assert per[2] > 100, "camera 2 should see the dart clearly"

    assert board_change(after, before) == per[2], \
        "board_change ignored the only camera that could see the dart — this is the double-2 bug"
    assert board_change(after, before) > 35, "a dart visible to ONE camera must clear _THROW_THRESH"


def test_a_CLEARED_board_still_reads_near_zero():
    """MAX must not break takeout detection. The board is clear only if EVERY camera agrees — which
    is exactly what max says when they all read ~0."""
    empty = {0: blank(), 1: blank(), 2: blank()}
    assert board_change(empty, empty) == 0
    assert board_change(empty, empty) < 30, "a cleared board must stay under _EMPTY_THRESH"


def test_a_board_with_darts_does_NOT_read_as_cleared():
    """And the other half of takeout: if ANY camera still sees darts, the board is not clear. Under
    the old cam0-only rule, darts that only cam2 could see made the board look empty."""
    empty = {0: blank(), 1: blank(), 2: blank()}
    board = with_dart(empty, 2, 200, 90)
    assert board_change(board, empty) > 30, \
        "a board that still has a dart in it read as CLEARED — a false takeout"


def test_it_degrades_gracefully_to_whatever_cameras_it_is_given():
    """The reconcile net hands it a single-camera cheap read. It must still work, and must not
    explode on an empty or mismatched frame set."""
    one = {0: blank()}
    assert board_change(one, one) == 0
    assert board_change({}, {}) == 0
    assert board_change({0: blank()}, {1: blank()}) == 0        # no camera in common
    assert board_change(with_dart({0: blank()}, 0, 160, 90), {0: blank()}) > 35
