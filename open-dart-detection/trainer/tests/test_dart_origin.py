"""Every committed dart says who made it.

`acceptance` (corrected = false) counted a dart the player typed in, an auto bounce-out the player
moved onto the board and a detected dart the player turned into a bounce as detection SUCCESSES.
The throw now carries `dart_origin` + two review facts, so central can compute an honest
detection_acceptance. Nothing here may change how a dart scores."""
from fastapi.testclient import TestClient

from trainer.pipeline.origin import origin_facts
from trainer.server import create_app
from trainer.tests.conftest import StubMonitor
from trainer.tests.test_bounce import Model, RecordingSubmitter, _frames


def test_origin_facts_table():
    assert origin_facts("model", False, True) == {
        "dart_origin": "detected", "bounced_by_player": False, "auto_bounce_overturned": False}
    assert origin_facts("step3", False, True)["dart_origin"] == "detected"
    # a detected dart the player marked 💥 Bounce: the detector's dart is not on the board
    assert origin_facts("model", True, False)["bounced_by_player"] is True
    assert origin_facts("auto-bounce", True, False) == {
        "dart_origin": "auto_bounce", "bounced_by_player": False, "auto_bounce_overturned": False}
    # overturned is keyed on the final POSITION, not on the bounce flag: a parked out-of-turn
    # bounce is re-held without the flag and still has no position
    assert origin_facts("auto-bounce", False, True)["auto_bounce_overturned"] is True
    assert origin_facts("out-of-turn", False, False)["auto_bounce_overturned"] is False
    assert origin_facts("out-of-turn", False, False)["dart_origin"] == "auto_bounce"
    assert origin_facts("manual-add", False, True)["dart_origin"] == "added_by_player"
    assert origin_facts("manual", False, True)["dart_origin"] == "added_by_player"
    assert origin_facts("manual-add", True, False)["dart_origin"] == "bounce_by_player"


def test_unknown_source_fails_closed_to_unknown():
    f = origin_facts("something-new", False, True)
    assert f["dart_origin"] == "unknown"
    assert f["bounced_by_player"] is False and f["auto_bounce_overturned"] is False


def _cl(tmp_path):
    sub = RecordingSubmitter()
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", throw_source=Model(),
                     batch_review=True, submitter=sub)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    return cl, sub


def _darts(sub):
    return [m for m in sub.throws if m.get("dart_index")]


def _flush(cl):
    assert cl.post("/visit/commit").status_code == 200
    cl.post("/visit/new")


def test_every_review_path_stamps_its_origin(tmp_path):
    cl, sub = _cl(tmp_path)
    assert cl.post("/detect").status_code == 200                                # detected, left alone
    assert cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 0.0}}).status_code == 200
    assert cl.post("/review/bounce", json={"idx": None}).status_code == 200    # typed-in bounce-out
    _flush(cl)
    got = [(m["dart_origin"], m["context"]["dart_origin"]) for m in _darts(sub)]
    assert got == [("detected", "detected"), ("added_by_player", "added_by_player"),
                   ("bounce_by_player", "bounce_by_player")], got
    # acceptance itself is unchanged: all three still read corrected=false
    assert [m["corrected"] for m in _darts(sub)] == [False, False, False]
    # and nothing changed the score: S20 + BULL + MISS
    assert cl.get("/status").json()["state"]["score"] == 70


def test_a_dart_added_while_the_cameras_are_out_is_still_one_the_detection_missed(tmp_path):
    """Only a board without detection has nothing that could have missed it."""
    sub = RecordingSubmitter()
    app = create_app(str(tmp_path), capture_fn=dict, ts_fn=lambda: "1", throw_source=Model(),
                     monitor=StubMonitor(), batch_review=True, submitter=sub, telemetry_start=False)
    cl = TestClient(app)
    cl.post("/game/new", json={"mode": "count_up", "config": {"rounds": 3}})
    assert cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 0.0}}).status_code == 200
    _flush(cl)
    rows = app.state.ctx.stats.throws(app.state.ctx.st.run_id)
    assert [r["context"]["dart_origin"] for r in rows] == ["added_by_player"]


def test_a_detected_dart_the_player_bounced_is_stamped(tmp_path):
    cl, sub = _cl(tmp_path)
    cl.post("/detect")
    assert cl.post("/review/bounce", json={"idx": 0}).status_code == 200
    _flush(cl)
    (m,) = _darts(sub)
    assert m["context"]["dart_origin"] == "detected"
    assert m["context"]["bounced_by_player"] is True
    assert m["corrected"] is False                 # the old meter is left exactly as it was


def _auto_bounce(cl):
    from trainer.pipeline.decide import _hold_auto_bounce
    pipe = cl.app.state.pipe
    _hold_auto_bounce(pipe, 300, {}, "test bounce", frames=_frames())


def test_an_auto_bounce_that_stands_is_not_overturned(tmp_path):
    cl, sub = _cl(tmp_path)
    _auto_bounce(cl)
    _flush(cl)
    (m,) = _darts(sub)
    assert m["context"]["dart_origin"] == "auto_bounce"
    assert m["context"]["auto_bounce_overturned"] is False


def test_an_auto_bounce_the_player_placed_is_overturned(tmp_path):
    cl, sub = _cl(tmp_path)
    _auto_bounce(cl)
    assert cl.post("/review/correct", json={"idx": 0, "contact_mm": {"x": 0.0, "y": 100.0}}).status_code == 200
    _flush(cl)
    (m,) = _darts(sub)
    assert m["context"]["dart_origin"] == "auto_bounce"
    assert m["context"]["auto_bounce_overturned"] is True
    assert m["score"] == "T20"


def test_a_post_commit_correction_of_an_auto_bounce_restamps_it(tmp_path):
    """/correct after the visit committed (the one-dart fix) can turn a bounce into a placed dart:
    the central copy must say so, or the overturned bounce reads as a detection success again."""
    cl, sub = _cl(tmp_path)
    _auto_bounce(cl)
    assert cl.post("/visit/commit").status_code == 200
    r = cl.post("/correct", json={"contact_mm": {"x": 0.0, "y": 100.0}})
    assert r.status_code == 200, r.text
    cl.post("/visit/new")
    (m,) = _darts(sub)
    assert m["context"]["auto_bounce_overturned"] is True
    assert m["dart_origin"] == "auto_bounce"


def test_the_stamp_reaches_the_boards_own_stats(tmp_path):
    cl, _sub = _cl(tmp_path)
    cl.post("/detect")
    _flush(cl)
    rows = cl.app.state.ctx.stats.throws(cl.app.state.ctx.st.run_id)
    assert rows and rows[0]["context"]["dart_origin"] == "detected"


def test_the_boards_own_stats_carry_the_calibration_central_gets(tmp_path):
    """Coach stats.db stores the calibration a dart was read under — the same
    value as its central record's `calibration_id` (throw_meta), unknown stays NULL."""
    cl, sub = _cl(tmp_path)
    st = cl.app.state.ctx.st
    st.calibration_id = "cal-test-1"
    cl.post("/detect")
    _flush(cl)
    rows = cl.app.state.ctx.stats.throws(st.run_id)
    (m,) = _darts(sub)
    assert rows and rows[0]["calibration_id"] == "cal-test-1" == m["calibration_id"]
