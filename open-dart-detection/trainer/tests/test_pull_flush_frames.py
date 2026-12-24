"""A pull files a dart held without frames (➕ add, 💥 bounce) under the pull's own photograph.

The flush used to photograph the board once per such dart (~0.5 s each on the Pi) before begin_visit armed the
post-pull suppress, so every hand-added dart stretched the next visit's blind window. Through the
real Pipeline: the late-add throw is stored, from the pull's frames, and the next round's reference
is written intact from the same object."""
import cv2

from trainer.monitor import board_change
from trainer import params
from trainer.tests.test_turn_flip_baseline import _Mon, _app, _board


def _marked():
    """The board capture_fn returns, plus a speck far below any threshold: tells the two apart."""
    out = _board()
    for c in out:
        out[c][300:306, 600:606] = 0
    return out


def _speck(path) -> bool:
    im = cv2.imread(str(path))
    assert im is not None, path
    return int(im[302, 602].max()) < 50 and int(im[100, 100].min()) > 150


def _cam0(d):
    pics = sorted(p for p in d.iterdir() if p.name.startswith("cam0"))
    assert pics, list(d.iterdir())
    return pics[0]


def test_auto_pull_stores_the_hand_added_dart_from_the_pull_frames(tmp_path):
    pull = _marked()
    assert board_change(pull, _board()) < params._EMPTY_THRESH, "fixture: the pull reads empty"
    mon = _Mon(_board())
    cl, pipe = _app(tmp_path, mon)           # capture_fn returns the plain board
    r = cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 50.0}})
    assert r.status_code == 200, r.text
    pipe.do_takeout(pull, "test_pull", {"empty_change": 0})

    throws = sorted(tmp_path.glob("**/round-0001/throw-01"))
    assert throws, "the hand-added dart must be stored"
    assert _speck(_cam0(throws[0])), "filed under the pull's frames, not a fresh capture"

    refs = sorted(tmp_path.glob("**/round-0002/reference"))
    assert refs, "the next round must open"
    assert _speck(_cam0(refs[0])), "the next round's reference is the pull's frames, intact"
