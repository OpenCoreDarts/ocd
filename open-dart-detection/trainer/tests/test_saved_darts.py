"""The view carries the darts already saved in the running visit when nothing holds them back.

With the visit review on, a dart is held first and the page draws it from `held`. Without it a dart
counts at once, `held` stays empty, and the page needs another source for its three dart fields."""
import pytest
from fastapi.testclient import TestClient

from trainer.server import create_app

T20 = {"x": 0, "y": 103}
BULL = {"x": 0, "y": 0}


@pytest.fixture
def board(tmp_path):
    def make(batch):
        return TestClient(create_app(str(tmp_path / str(batch)), capture_fn=dict, ts_fn=lambda: "1",
                                     monitor=None, telemetry_start=False, batch_review=batch))
    return make


def _post(c, url, **body):
    r = c.post(url, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _scores(view):
    return [d["score"] for d in view["saved"]]


def test_each_saved_dart_is_in_the_view_until_the_next_visit(board):
    c = board(False)
    assert _scores(_post(c, "/game/new", mode="x01", player="Ann")) == []
    first = _post(c, "/throw", confirmed_mm=T20)["saved"][0]
    assert (first["score"], first["ring"], first["sector"]) == ("T20", "triple", 20)
    assert first["confirmed_mm"] == T20 and first["bounce"] is False
    assert _scores(_post(c, "/throw", confirmed_mm=BULL)) == ["T20", "BULL"]
    assert _scores(c.get("/status").json()) == ["T20", "BULL"]
    assert _scores(_post(c, "/visit/new")) == []


def test_a_corrected_and_an_undone_dart_follow(board):
    c = board(False)
    _post(c, "/game/new", mode="x01", player="Ann")
    _post(c, "/throw", confirmed_mm=T20)
    _post(c, "/throw", confirmed_mm=T20)
    assert _scores(_post(c, "/correct", contact_mm=BULL)) == ["T20", "BULL"]
    assert _scores(_post(c, "/undo")) == ["T20"]


def test_the_winning_visit_stays_in_view(board):
    """The last dart ends the game and sends the visit off; its darts still stand in the board."""
    c = board(False)
    _post(c, "/game/new", mode="x01", player="Ann", config={"start": 170})
    _post(c, "/throw", confirmed_mm=T20)
    _post(c, "/throw", confirmed_mm=T20)
    won = _post(c, "/throw", confirmed_mm=BULL)
    assert won["state"]["is_over"] is True
    assert _scores(won) == ["T20", "T20", "BULL"]


def test_with_the_review_on_the_list_is_empty(board):
    c = board(True)
    _post(c, "/game/new", mode="x01", player="Ann")
    view = _post(c, "/review/add", contact_mm=T20)
    assert [d["score"] for d in view["held"]] == ["T20"] and view["saved"] == []
    assert _post(c, "/visit/commit")["saved"] == []
