"""The after-game card counts a dart the board missed, through the real pipeline.

The darts here are made the way a board makes them: detected by a model, added with ➕, a 💥 on
an empty card, an auto bounce-out. stats.db then holds what the board wrote, and the card reads it."""
from fastapi.testclient import TestClient

from trainer.server import create_app
from trainer.stats import recap
from trainer.stats.store import StatsStore
from trainer.tests.test_bounce import Model, _frames
from trainer.throw_source import ManualThrowSource


def _cl(tmp_path, source):
    stats = StatsStore(str(tmp_path / "stats"))
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", throw_source=source,
                     batch_review=True, stats_store=stats)
    cl = TestClient(app)
    assert cl.post("/game/new", json={"mode": "count_up", "player": "ann",
                                      "config": {"rounds": 1}}).status_code == 200
    return cl, stats


def _card(cl, stats):
    run = cl.get("/status").json()["run_id"]
    return recap.build_recap(stats, run)["by_player"]["ann"]["model"]


def test_a_dart_added_by_hand_lowers_the_card(tmp_path):
    cl, stats = _cl(tmp_path, Model())
    assert cl.post("/detect").status_code == 200
    assert cl.post("/detect").status_code == 200
    assert cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 103.0}}).status_code == 200
    assert cl.post("/visit/commit").status_code == 200
    m = _card(cl, stats)
    for card in (m["this_game"], m["usual"]):
        assert (card["darts"], card["missed"], card["right"]) == (3, 1, 2), card
        assert card["right_first_time"] < 1.0
        assert card["acceptance"] == 1.0          # the old figure: the board's own darts only


def test_a_bounce_on_an_empty_card_is_missed_and_an_auto_bounce_is_not(tmp_path):
    cl, stats = _cl(tmp_path, Model())
    assert cl.post("/detect").status_code == 200
    from trainer.pipeline.decide import _hold_auto_bounce
    _hold_auto_bounce(cl.app.state.pipe, 300, {}, "test bounce", frames=_frames())
    assert cl.post("/review/bounce", json={"idx": None}).status_code == 200
    assert cl.post("/visit/commit").status_code == 200
    tg = _card(cl, stats)["this_game"]
    assert (tg["darts"], tg["missed"], tg["right"]) == (3, 1, 2), tg


def test_a_detected_dart_the_player_turned_into_a_bounce_is_not_right_first_time(tmp_path):
    """💥 on a dart the board placed (review_bounce idx 2, trigger step3) commits as
    MISS with corrected=false — the board put a dart where none stayed. It is not right first
    time. The card does not count it among the darts the player changed. It is the
    motion detection's miss, not a correction of a placed dart — "a bounce it did not see" (`bounce_missed`),
    never "to another field", and no model figure counts it."""
    cl, stats = _cl(tmp_path, Model())
    assert cl.post("/detect").status_code == 200
    assert cl.post("/detect").status_code == 200
    assert cl.post("/review/bounce", json={"idx": 1}).status_code == 200
    assert cl.post("/visit/commit").status_code == 200
    tg = _card(cl, stats)["this_game"]
    assert (tg["darts"], tg["missed"], tg["right"]) == (2, 0, 1), tg
    assert (tg["moved"], tg["moved_field"], tg["bounce_missed"]) == (0, 0, 1), tg
    assert (tg["throws"], tg["accepted"]) == (1, 1), tg


def test_a_board_without_a_model_has_no_missed_darts(tmp_path):
    """No model, so nothing the board placed: the typed darts of that game are not misses."""
    cl, stats = _cl(tmp_path, ManualThrowSource())
    for _ in range(3):
        assert cl.post("/review/add", json={"contact_mm": {"x": 0.0, "y": 103.0}}).status_code == 200
    assert cl.post("/visit/commit").status_code == 200
    tg = _card(cl, stats)["this_game"]
    assert (tg["darts"], tg["missed"], tg["right_first_time"]) == (0, 0, None), tg
