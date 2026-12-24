"""The Player ID nudges' memory on the board.

"Not now" on the result screen's Save-your-ID card counts for a week per player, and the "Do you
still have your 12 words on paper?" check is asked once per player. Both live on the board's roster
(players.json), not in one tablet's storage: a board is played from several tablets."""
import time

import pytest
from fastapi.testclient import TestClient

from trainer.roster import Roster
from trainer.routes import identity as identity_routes
from trainer.server import create_app
from trainer.tests.test_server_boards import _Sub, _frames


def _client(tmp_path):
    return TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                                 rig_id="rig-z", submitter=_Sub(), telemetry_start=False))


def _status(c, name):
    r = c.get("/identity/status", params={"player": name})
    if r.status_code == 501:          # a board without the crypto libraries: no IDs, no nudges
        pytest.skip("player IDs unavailable on this machine")
    assert r.status_code == 200
    return r.json()


def test_not_now_counts_for_a_week_on_the_boards_clock(tmp_path, monkeypatch):
    c = _client(tmp_path)
    now = [1_000_000.0]
    monkeypatch.setattr(identity_routes.time, "time", lambda: now[0])
    assert _status(c, "Ann")["nudge_snoozed"] is False
    r = c.post("/identity/nudge", json={"player": "Ann", "answer": "not_now"})
    assert r.status_code == 200
    assert r.json()["until"] == now[0] + 7 * 24 * 3600
    assert _status(c, "ann")["nudge_snoozed"] is True
    now[0] += 7 * 24 * 3600 - 60
    assert _status(c, "ann")["nudge_snoozed"] is True
    now[0] += 120
    assert _status(c, "ann")["nudge_snoozed"] is False


def test_not_now_is_kept_on_the_board_for_every_tablet(tmp_path):
    c = _client(tmp_path)
    c.post("/identity/nudge", json={"player": "Ann", "answer": "not_now"})
    until = Roster(str(tmp_path)).id_nudges("ann")["until"]          # read back from players.json
    assert until is not None and until > time.time() + 6 * 24 * 3600


def test_the_words_check_is_remembered_once_answered_either_way(tmp_path):
    c = _client(tmp_path)
    assert _status(c, "Bob")["words_checked"] is False
    assert c.post("/identity/nudge", json={"player": "Bob", "answer": "words_yes"}).json()["words_checked"]
    assert c.post("/identity/nudge", json={"player": "Cat", "answer": "words_help"}).json()["words_checked"]
    r = Roster(str(tmp_path))
    assert r.id_nudges("bob")["words_checked"] and r.id_nudges("cat")["words_checked"]
    assert not r.id_nudges("dan")["words_checked"]
    assert _status(c, "Bob")["words_checked"] is True


def test_an_unknown_answer_or_a_non_name_is_refused(tmp_path):
    c = _client(tmp_path)
    assert c.post("/identity/nudge", json={"player": "Ann", "answer": "later"}).status_code == 422
    assert c.post("/identity/nudge", json={"player": "player", "answer": "not_now"}).status_code == 422
