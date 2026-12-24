"""Uploads name the player as they were at play time.

  7. Every upload carries the npub recorded when the game was played — a dart's `thrower_npub`, a
     game's ids recorded at its start — never a name -> npub lookup at send time: a later key, pass,
     rename or merge never changes whose an already-played game is.
  8. The global name comes only from the player: an ID'd upload carries the player's own signed pass
     name (never the host-typed board name) or the name of a board that holds their key, with
     `name_ts`, the time that name took effect. Global needs an ID: a name-only player's runs and
     darts stay off the GLOBAL lists (`noglobal`), and keep going to central for their Board / Group
     places and for training."""
import json

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.central_client import Submitter
from trainer.outbox import Outbox
from trainer.server import create_app
from trainer.stats.store import StatsStore
from trainer.tests.test_guest_endpoints import _parent
from trainer.tests.test_guest_roster import _Sub, guest
from trainer.tests.test_identity_endpoints import _frames
from trainer.tests.test_identity_keyed_uploads import _Client

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")
RIG = "seat-n1"


def _board(tmp_path, sub=None):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=sub or _Sub(),
                     telemetry_start=False, rig_id=RIG)
    return TestClient(app)


def _real(tmp_path):
    client = _Client()
    sub = Submitter(client, Outbox(str(tmp_path)), auto_flush=False)
    return _board(tmp_path, sub), sub, client


def _sent(client, kind):
    return [p for k, p in client.sent if k == kind]


def _hs(name, metric=5.0):
    return {"player": name, "game_mode": "count_up", "metric": metric, "rig_id": RIG}


# ── 7. the play-time npub ──────────────────────────────────────────────────────────────────

def test_a_key_removed_after_the_game_started_does_not_change_whose_game_it_was(tmp_path):
    c, sub, client = _real(tmp_path)
    npub = c.post("/identity/new", json={"player": "Ann"}).json()["npub"]
    assert c.post("/game/new", json={"mode": "count_up", "player": "Ann", "config": {}}).status_code == 200
    assert c.post("/identity/forget", json={"player": "Ann"}).status_code == 200      # mid-game
    c.app.state.ctx.post_board(_hs("Ann"))
    sub.flush()
    (hs,) = _sent(client, "highscore")
    assert hs["player_npub"] == npub and "noglobal" not in hs["tags"]


def test_a_dart_uploads_with_the_npub_it_was_thrown_with(tmp_path):
    c, sub, _ = _real(tmp_path)
    npub = c.post("/identity/new", json={"player": "Ann"}).json()["npub"]
    c.post("/game/new", json={"mode": "count_up", "player": "Ann", "config": {}})
    c.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 100.0}})
    st = c.app.state.test_hooks["st"]
    queued = [sub.outbox.load(p) for p in sub.outbox.pending()]
    metas = [t["meta"] for t in st.visit_buf] + [j["payload"]["meta"] for j in queued if j["kind"] == "throw"]
    darts = [m for m in metas if m.get("ring") != "reference"]
    assert darts and all(m["player_npub"] == npub and m["player_name"] == "Ann" for m in darts)


def test_a_queued_upload_is_not_reassigned_when_the_key_goes(tmp_path):
    """"Remove my ID" waits behind the games played with the key: central must not hear "this board no
    longer holds that key" before it has filed them."""
    c, sub, client = _real(tmp_path)
    npub = c.post("/identity/new", json={"player": "Ann"}).json()["npub"]
    c.app.state.ctx.post_board(_hs("Ann"))
    c.post("/identity/forget", json={"player": "Ann"})
    sub.flush()
    kinds = [k for k, _ in client.sent if k in ("highscore", "unprove")]
    assert kinds == ["highscore", "unprove"]
    assert _sent(client, "highscore")[0]["player_npub"] == npub


def test_elo_carries_the_play_time_npubs(tmp_path):
    from trainer.tests.test_guest_uploads import _EloSub, _finish_ranked
    from trainer.tests.test_identity_endpoints import tapped
    sub = _EloSub()
    c = _board(tmp_path, sub)
    npubs = {p: tapped(c, c.post("/identity/new", json={"player": p})).json()["npub"] for p in ("Alex", "Carla")}
    _finish_ranked(c, "Alex", "Carla")
    (e,) = sub.elo
    assert (e["winner_npub"], e["loser_npub"]) == (npubs["Alex"], npubs["Carla"])


# ── 8. the name comes from the player; Global needs an ID ─────────────────────────────────────

def test_a_guests_upload_carries_their_signed_name_never_the_host_typed_one(tmp_path):
    c, sub, client = _real(tmp_path)
    assert guest(c, name="Jöhn", display="Gast").status_code == 200     # the host typed "Gast"
    c.post("/game/new", json={"mode": "count_up", "player": "Gast", "config": {}})
    c.app.state.ctx.post_board(_hs("Gast"))
    sub.flush()
    (hs,) = _sent(client, "highscore")
    assert hs["player"] == "Jöhn" and hs["player_npub"] == _parent().npub
    p = hs["player_pass"]
    assert p["kind"] == 31210 and identity.verify_event(p)               # the player's own signed pass
    assert hs["name_ts"] == p["created_at"]
    assert "guest_sk" not in json.dumps(hs) and "nsec1" not in json.dumps(hs)
    local = json.loads((tmp_path / "highscores.json").read_text())["count_up"]
    assert local[0]["player"] == "Gast"                                  # the board's own list keeps its name


def test_a_key_holders_upload_carries_the_board_name_and_when_it_took_effect(tmp_path):
    c, sub, client = _real(tmp_path)
    c.post("/identity/new", json={"player": "Ann"})
    since = c.app.state.ctx.bindings.since("Ann")
    c.post("/game/new", json={"mode": "count_up", "player": "Ann", "config": {}})
    c.app.state.ctx.post_board(_hs("ann"))
    sub.flush()
    (hs,) = _sent(client, "highscore")
    assert hs["player"] == "Ann" and hs["name_ts"] == int(since) and "player_pass" not in hs


def test_a_name_only_players_run_stays_off_global_and_still_posts(tmp_path):
    # every named player now gets an ID — a seat placeholder is name-only
    c, sub, client = _real(tmp_path)
    c.post("/game/new", json={"mode": "count_up", "player": "Player 1", "config": {}})
    c.app.state.ctx.post_board(_hs("Player 1"))
    sub.flush()
    (hs,) = _sent(client, "highscore")
    assert hs["player_npub"] == "" and "noglobal" in hs["tags"] and "board:%s" % RIG in hs["tags"]
    assert "name_ts" not in hs and "player_pass" not in hs
    local = json.loads((tmp_path / "highscores.json").read_text())["count_up"]
    assert "noglobal" in local[0]["tags"]


def test_a_name_only_players_darts_still_go_for_training_but_not_to_global(tmp_path):
    c = _board(tmp_path)
    c.post("/game/new", json={"mode": "count_up", "player": "Player 1", "config": {}})
    c.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 100.0}})
    st = StatsStore(str(tmp_path))
    t = st.throws(st.games()[-1]["run_id"])[-1]
    assert t["context"].get("noglobal") is True and not t["context"].get("thrower_npub")
