"""Board judge: empty = nearest of many confirmed-empty references, counted
only inside the playing area (r <= 175 mm through each camera's calibration)."""
import cv2
import numpy as np

from trainer import params

# full-res pixel (x, y) -> board mm ((x - 640) / 2, (y - 360) / 2): the 175 mm disc is a 350 px circle at the centre
H = np.array([[0.5, 0.0, -320.0], [0.0, 0.5, -180.0], [0.0, 0.0, 1.0]])


def _geom():
    return {0: H, 1: H, 2: H}, None, 0.0


def _board(v=120):
    f = np.full((720, 1280, 3), v, np.uint8)
    return {c: f.copy() for c in (0, 1, 2)}


def _with(frames, rect, v=250):
    out = {c: f.copy() for c, f in frames.items()}
    for c in out:
        cv2.rectangle(out[c], rect[:2], rect[2:], (v, v, v), -1)
    return out


INSIDE = (600, 300, 680, 420)          # a dart-sized change at the board centre
OUTSIDE = (0, 0, 220, 720)             # a big change at the left edge: the surround / number ring


def _judge(**kw):
    from trainer.board_judge import BoardJudge
    return BoardJudge(level=1, geometry_fn=_geom, **kw)


def test_masks_cover_the_disc_and_nothing_outside():
    j = _judge()
    m = j.masks(_board())
    assert m[0][90, 160] == 1 and m[0][0, 0] == 0 and m[0][90, 5] == 0


def test_the_playing_area_is_the_same_for_every_picture_size():
    from trainer.board_judge import BoardJudge, play_mask
    full = play_mask(H)
    for w, h in ((640, 360), (1920, 1080)):
        k = 1280 / w
        smaller = H @ np.diag([k, k, 1.0])                 # the same camera, calibrated on that picture
        judge = BoardJudge(level=1, geometry_fn=lambda hm=smaller: ({0: hm}, None, 0.0))
        assert (judge.masks({0: np.zeros((h, w, 3), np.uint8)})[0] == full).all(), (w, h)


def test_a_change_outside_the_playing_area_is_still_empty():
    from trainer.monitor import board_change
    j = _judge()
    j.add_empty(_board(), "game_new")
    lit = _with(_board(), OUTSIDE)
    assert board_change(lit, _board()) >= params._EMPTY_THRESH        # today's judge: "not empty"
    assert j.empty_change(lit) < params._EMPTY_THRESH


def test_a_dart_inside_the_playing_area_is_not_empty():
    j = _judge()
    j.add_empty(_board(), "game_new")
    assert j.empty_change(_with(_board(), INSIDE)) >= params._EMPTY_THRESH


def test_the_nearest_reference_wins():
    j = _judge()
    j.add_empty(_board(120), "game_new")
    j.add_empty(_board(180), "confirmed_refresh")                    # the lights went up
    assert j.empty_change(_board(180)) == 0
    assert j.empty_change(_board(120)) == 0


def test_no_bank_or_no_geometry_means_no_answer():
    from trainer.board_judge import BoardJudge
    assert _judge().empty_change(_board()) is None
    j = BoardJudge(level=1, geometry_fn=lambda: None)
    j.add_empty(_board(), "game_new")
    assert j.empty_change(_board()) is None


def test_bank_keeps_the_newest_k_and_clears_on_a_new_calibration():
    j = _judge(k=3)
    j.set_cal("c1")
    for v in (100, 110, 120, 130):
        j.add_empty(_board(v), "confirmed_refresh")
    assert len(j.bank) == 3
    j.set_cal("c2")
    assert len(j.bank) == 0


def test_an_untrusted_feed_must_itself_read_empty():
    """The post-takeout recheck feeds the bank only when the judge reads it empty; anchor writes are trusted (their
    own gates already ran)."""
    j = _judge()
    j.add_empty(_board(), "game_new")
    assert j.add_empty(_with(_board(), INSIDE), "recheck") is False
    assert len(j.bank) == 1
    assert j.add_empty(_with(_board(), OUTSIDE), "recheck") is True


def test_cams_measure_before_and_after_against_the_same_reference():
    j = _judge()
    j.add_empty(_board(120), "game_new")
    j.add_empty(_board(180), "confirmed_refresh")
    prev = _with(_board(180), INSIDE)                                  # a dart on the brighter board
    ev = _board(180)                                                   # pulled
    empty_cams, before_cams = j.cams(ev, prev)
    assert max(empty_cams.values()) == 0
    assert min(before_cams.values()) >= params._EMPTY_THRESH


def test_level_zero_is_inert():
    from trainer.board_judge import BoardJudge
    j = BoardJudge(level=0, geometry_fn=_geom)
    assert j.add_empty(_board(), "game_new") is False and j.empty_change(_board()) is None


# --- through the real decide path ------------------------------------------------------------------------------------

def _scene(dart=False, outside=False):
    f = _board(200)
    if dart:
        f = _with(f, INSIDE, 20)
    if outside:
        f = _with(f, OUTSIDE, 250)
    return f


def _app(tmp_path, monkeypatch, level):
    import trainer.params as p
    from fastapi.testclient import TestClient
    from trainer.server import create_app
    from trainer.tests.test_geom_shadow import _GeomModel
    from trainer.tests.test_speculative import _SpecMonitor
    monkeypatch.setattr(p, "BOARD_JUDGE", level, raising=False)
    monkeypatch.setattr(p, "GEOM_SHADOW", 0, raising=False)

    class _Src(_GeomModel):
        def geometry_for_shadow(self):
            return _geom()

    mon = _SpecMonitor()
    app = create_app(str(tmp_path), capture_fn=lambda: _scene(), ts_fn=lambda: "1",
                     throw_source=_Src(), monitor=mon, batch_review=True)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    return cl, cl.app.state.test_hooks["pipe"], mon


def _settle(pipe, mon, frames, key):
    mon.bundle = {"frames": frames, "flight": None, "peak": 500, "landed_at": key}
    return pipe.decide_once()


def _rows(tmp_path, kind):
    from trainer.tests.test_geom_shadow import _rows as r
    return r(tmp_path, kind)


def test_shadow_logs_a_pull_that_today_misreads_and_changes_nothing(tmp_path, monkeypatch):
    """A dart, then the player pulls it while the surround lights up (number ring knocked / lamp): today's whole-image
    count against the single anchor does not call that a takeout; the judge, inside the playing area, does."""
    cl, pipe, mon = _app(tmp_path, monkeypatch, 1)
    assert _settle(pipe, mon, _scene(dart=True), 1.0).get("event") is True       # the dart
    out = _settle(pipe, mon, _scene(outside=True), 2.0)                           # the pull, surround changed
    assert not out.get("takeout")                                                 # level 1 decides nothing
    rows = _rows(tmp_path, "board_judge")
    assert rows and rows[-1]["judge"] == "takeout" and rows[-1]["today"] != "takeout"
    st = cl.get("/status").json()["board_judge"]
    assert st["level"] == 1 and st["disagree"] >= 1 and st["bank"] >= 1


def test_level_two_decides_with_the_judge(tmp_path, monkeypatch):
    # the pull comes milliseconds after the hold on the real clock: the too-early pull guard
    # (test_occlusion.py) is not what this test is about
    monkeypatch.setattr(params, "_TAKEOUT_MIN_AFTER_HOLD_S", 0.0)
    cl, pipe, mon = _app(tmp_path, monkeypatch, 2)
    _settle(pipe, mon, _scene(dart=True), 1.0)
    out = _settle(pipe, mon, _scene(outside=True), 2.0)
    assert out.get("takeout") is True



def test_level_two_never_turns_a_miss_outside_the_playing_area_into_a_bounce(tmp_path, monkeypatch):
    """at level 2 the bounce check read the judge's masked content; a dart stuck in the number ring
    adds nothing inside the playing area, so 'something hit, nothing stuck' -> every miss auto-bounced."""
    cl, pipe, mon = _app(tmp_path, monkeypatch, 2)
    ring_dart = _with(_scene(), (40, 300, 120, 420), 20)              # a dart-sized change OUTSIDE the disc
    out = _settle(pipe, mon, ring_dart, 1.0)
    assert out.get("event") is True and not out.get("auto_bounce")
    assert _rows(tmp_path, "auto_bounce") == []


def test_game_start_clean_check_asks_the_judge(tmp_path, monkeypatch):
    """failsafe: the game-start capture is judged against the known-empty pictures (nearest,
    playing area only). Today's knocked-ring start read 65 against the single anchor and retried into the
    double-start; a change outside the playing area must read clean."""
    from types import SimpleNamespace
    from trainer.pipeline.anchor import capture_clean_board
    j = _judge()
    j.add_empty(_board(), "game_new")
    st = SimpleNamespace(empty_anchor=_board(), board_judge=j)
    lit = _with(_board(), OUTSIDE)
    rows = []
    frames, clean, residual, hist = capture_clean_board(st, lit, tries=2, wait_s=0.0, who="game_new_clean",
                                                        capture_fn=lambda: lit,
                                                        elog=lambda t, **k: rows.append({"type": t, **k}))
    assert clean is True and residual < params._EMPTY_THRESH
    assert rows[-1]["ok"] is True and rows[-1]["residual_anchor"] >= params._EMPTY_THRESH
    darted = _with(_board(), INSIDE)
    frames, clean, residual, hist = capture_clean_board(st, darted, tries=2, wait_s=0.0, who="game_new_clean",
                                                        capture_fn=lambda: darted)
    assert clean is False
