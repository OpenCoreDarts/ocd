"""A guest's games at central. A pass is a delegation, and proof is fixed at play time: a guest's results carry their own npub and the pass they signed; a ranked game
with a guest still counts on this board only (co-signing is not built), never posted to central's
rating."""
import json
import types

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.central_client import Submitter
from trainer.outbox import Outbox
from trainer.server import create_app
from trainer.stats.recap import match_report
from trainer.tests.test_guest_endpoints import _parent
from trainer.tests.test_guest_roster import _Sub, guest
from trainer.tests.test_identity_endpoints import _frames
from trainer.tests.test_identity_keyed_uploads import _Client

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")
RIG = "seat-n1"


class _EloSub(_Sub):
    def __init__(self):
        super().__init__()
        self.elo = []

    def post_elo(self, payload):
        self.elo.append(payload)


def _board(tmp_path, sub):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=sub,
                     telemetry_start=False, rig_id=RIG)
    return TestClient(app)


def _finish_ranked(c, winner, loser, run_id="rig-s-9"):
    """A ranked match that just ended, handed to record_highscore as the pipeline does."""
    st = c.app.state.test_hooks["st"]
    st.run_id = run_id
    c.app.state.ctx.stats.new_game(run_id=run_id, mode="match501", config={"ranked": True},
                                   player=winner, rig_id=RIG, started_ts=1.0)     # opened at the start
    st.game = types.SimpleNamespace(name="match501", per_player_stats=False, metric=2.0,
                                    metric_kind="higher_better", state=lambda: {}, result=(winner, loser),
                                    ranked=True, legs_to_win=2, legs=[0, 1], games=[])
    c.app.state.test_hooks["pipe"].record_highscore()
    return run_id


def test_a_guests_uploads_carry_their_npub_and_their_signed_pass(tmp_path):
    """A pass is a delegation; proof is fixed at play time: the upload names
    the guest's own npub and carries the pass they signed; never the board's stand-in key."""
    client = _Client()
    sub = Submitter(client, Outbox(str(tmp_path)), auto_flush=False)
    c = _board(tmp_path, sub)
    guest(c)
    c.app.state.ctx.post_board({"player": "Jöhn", "game_mode": "count_up", "metric": 5.0, "rig_id": RIG})
    sub.flush()
    (hs,) = [p for k, p in client.sent if k == "highscore"]
    assert hs["player"] == "Jöhn" and hs["player_npub"] == _parent().npub
    assert hs["player_pass"]["kind"] == 31210 and identity.verify_event(hs["player_pass"])
    body = json.dumps(hs)
    assert "guest_sk" not in body and "nsec1" not in body


def test_a_ranked_game_with_a_guest_is_not_posted_to_central(tmp_path):
    sub = _EloSub()
    c = _board(tmp_path, sub)
    assert c.post("/identity/new", json={"player": "Alex"}).status_code == 200
    guest(c)
    run = _finish_ranked(c, "Alex", "Jöhn")
    assert sub.elo == []
    smry = next(g for g in c.app.state.ctx.stats.games() if g["run_id"] == run).get("summary") or {}
    assert smry.get("elo_status") == "local"


def test_a_ranked_game_between_residents_is_still_posted(tmp_path):
    sub = _EloSub()
    c = _board(tmp_path, sub)
    from trainer.tests.test_identity_endpoints import tapped
    for p in ("Alex", "Carla"):
        assert tapped(c, c.post("/identity/new", json={"player": p})).status_code == 200
    _finish_ranked(c, "Alex", "Carla")
    assert len(sub.elo) == 1


def test_the_result_says_ranked_on_this_board():
    out = match_report(["Alex", "Jöhn"], {}, {"ranked": True, "legs": [0, 1], "players": ["Alex", "Jöhn"],
                                               "elo_status": "local"})
    assert out["elo_status"] == "local" and out["elo"] is None


def test_central_down_all_evening_changes_nothing_for_a_guest(tmp_path):
    """Review Focus 5: nothing about the pass needs central; the guest's games wait and go later."""
    client = _Client(fail={"prove": 503})
    client.up = False

    def down(*a, **k):
        raise RuntimeError("offline")
    sub = Submitter(client, Outbox(str(tmp_path)), auto_flush=False)
    real_post = client.post_highscore
    client.post_highscore = down
    c = _board(tmp_path, sub)
    assert guest(c).status_code == 200                                  # no central call needed
    c.app.state.ctx.post_board({"player": "Jöhn", "game_mode": "count_up", "metric": 5.0, "rig_id": RIG})
    assert sub.flush() == 0 and sub.outbox.count() >= 1                 # waits, nothing lost
    client.post_highscore = real_post
    sub.flush()
    assert [p["player"] for k, p in client.sent if k == "highscore"] == ["Jöhn"]
