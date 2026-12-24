"""When a pass ends: a game running at that moment may finish with the
guest still recorded as themselves; no new game starts for them; an old game is not resumed long
after; and the board asks again about a ranked game whose rating was still pending at central."""
import time

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.central_client import NullCentral, Submitter
from trainer.guest import GuestStore
from trainer.outbox import Outbox
from trainer.server import create_app
from trainer.stats.store import StatsStore
from trainer.tests.test_guest_endpoints import _parent, phone
from trainer.tests.test_guest_roster import _Sub, guest
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")
RIG = "seat-n1"


def _board(tmp_path, sub=None):
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=sub or _Sub(),
                     telemetry_start=False, rig_id=RIG)
    return TestClient(app)


# ── a running game outlives the pass ─────────────────────────────────────────────────────────

def test_the_store_grants_grace_to_a_game_started_before_the_end(tmp_path):
    s = GuestStore(str(tmp_path), RIG)
    ch = s.open_challenge(1_790_000_000.0)
    s.offer(ch.nonce, phone(ch.public(), now=1_790_000_000, hours=1), 1_790_000_000.0)
    g = s.confirm(ch.nonce, None, 1_790_000_000.0)
    assert g.exp is not None                                                 # a guest pass ends
    after = g.exp + 600
    assert s.active("Jöhn", after) is None                                  # the pass is over
    assert s.active("Jöhn", after, started_ts=g.exp - 60) is not None      # the game it was in is not
    assert s.active("Jöhn", after, started_ts=g.exp + 1) is None           # a game started after it is


def test_a_running_game_keeps_the_guest_after_the_host_ends_the_pass(tmp_path):
    c = _board(tmp_path)
    g = guest(c).json()
    assert c.post("/game/new", json={"mode": "count_up", "player": "Jöhn", "config": {}}).status_code == 200
    c.post("/guest/end", json={"grant_id": g["grant_id"]})                   # mid-game
    c.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 100.0}})
    st = StatsStore(str(tmp_path))
    run = st.games()[-1]["run_id"]
    assert st.throws(run)[-1]["context"]["thrower_npub"] == _parent().npub


def test_no_new_game_after_the_pass_ended(tmp_path):
    c = _board(tmp_path)
    g = guest(c).json()
    c.post("/guest/end", json={"grant_id": g["grant_id"]})
    r = c.post("/game/new", json={"mode": "count_up", "player": "Jöhn", "config": {}})
    assert r.status_code == 409 and r.json()["code"] == "guest_pass_ended" and "Jöhn" in r.json()["detail"]
    r = c.post("/game/new", json={"mode": "x01", "player": "Carla", "config": {"players": ["Carla", "Jöhn"]}})
    assert r.status_code == 409 and r.json()["code"] == "guest_pass_ended"


def test_a_new_game_never_borrows_the_last_games_grace(tmp_path):
    """The previous game started while the pass was live; a NEW game after the end is still refused."""
    c = _board(tmp_path)
    g = guest(c).json()
    assert c.post("/game/new", json={"mode": "count_up", "player": "Jöhn", "config": {}}).status_code == 200
    c.post("/guest/end", json={"grant_id": g["grant_id"]})
    assert c.post("/game/new", json={"mode": "count_up", "player": "Jöhn", "config": {}}).status_code == 409


def test_a_guest_game_cannot_be_resumed_six_hours_after_the_pass(tmp_path):
    c = _board(tmp_path)
    g = guest(c).json()
    ctx = c.app.state.ctx
    ended = time.time()
    ctx.guests.end(g["grant_id"], ended)
    assert ctx.guest_pass_ended_long_ago("Jöhn", now=ended + 5 * 3600) is False
    assert ctx.guest_pass_ended_long_ago("Jöhn", now=ended + 7 * 3600) is True
    assert ctx.guest_pass_ended_long_ago("Carla", now=ended + 7 * 3600) is False


def test_the_start_time_is_kept_and_survives_a_resume(tmp_path):
    c = _board(tmp_path)
    before = time.time()
    assert c.post("/game/new", json={"mode": "count_up", "player": "Carla", "config": {}}).status_code == 200
    st = c.app.state.test_hooks["st"]
    started = st.game_started_ts
    assert started is not None and started >= before - 1
    c.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 100.0}})
    st.game, st.game_started_ts = None, None                                  # as after a restart
    assert c.post("/game/resume", json={}).status_code == 200
    assert abs(st.game_started_ts - started) < 1.0


# ── the rating read-back ─────────────────────────────────────────────────────────────────────

class _EloClient:
    def __init__(self, first, later=None):
        self.first, self.later, self.asked = first, later or [], 0

    def post_elo(self, payload):
        return self.first

    def get_elo_match(self, run_id):
        self.asked += 1
        return self.later.pop(0) if self.later else {"status": "pending", "reason": "darts_on_record"}


def _store(tmp_path, run_id="m1"):
    st = StatsStore(str(tmp_path))
    st.new_game(run_id=run_id, mode="match501", config={"ranked": True}, player="alex", rig_id=RIG, started_ts=1.0)
    return st


def _summary(st, run_id="m1"):
    return next(g for g in st.games() if g["run_id"] == run_id).get("summary") or {}


PENDING = {"status": "pending", "reason": "darts_on_record", "run_id": "m1",
           "winner": {"player": "alex"}, "loser": {"player": "bob"}}
COUNTED = {"status": "counted", "reason": None, "run_id": "m1",
           "winner": {"player": "alex", "rating": 1516.0, "delta": 16.0},
           "loser": {"player": "bob", "rating": 1484.0, "delta": -16.0}}


def _sub(tmp_path, client):
    s = Submitter(client, Outbox(str(tmp_path)), auto_flush=False)
    s.attach_stats(_store(tmp_path))
    return s


def test_the_first_pending_reply_is_written_at_once(tmp_path):
    s = _sub(tmp_path, _EloClient(PENDING))
    s.post_elo({"winner": "alex", "loser": "bob", "run_id": "m1"})
    s.flush()
    sm = _summary(s._stats)
    assert sm["elo_status"] == "pending" and sm["elo_reason"] == "darts_on_record"


def test_pending_rating_is_asked_again_and_written_when_counted(tmp_path):
    client = _EloClient(PENDING, later=[COUNTED])
    s = _sub(tmp_path, client)
    s.post_elo({"winner": "alex", "loser": "bob", "run_id": "m1"})
    s.flush()
    assert any(s.outbox.load(p)["kind"] == "elo_status" for p in s.outbox.pending())
    s.flush(now=time.time() + 301)
    sm = _summary(s._stats)
    assert sm["elo_status"] == "counted" and sm["elo"]["alex"] == {"before": 1500.0, "after": 1516.0}
    assert s.outbox.count() == 0


def test_the_status_job_waits_five_minutes_between_tries(tmp_path):
    client = _EloClient(PENDING)
    s = _sub(tmp_path, client)
    s.post_elo({"winner": "alex", "loser": "bob", "run_id": "m1"})
    s.flush()
    s.flush()                                    # straight away: no second question yet
    assert client.asked == 0
    s.flush(now=time.time() + 301)
    assert client.asked == 1


def test_a_rejected_rating_says_why(tmp_path):
    rej = {"status": "rejected", "reason": "untrusted_rig", "run_id": "m1",
           "winner": {"player": "alex"}, "loser": {"player": "bob"}}
    s = _sub(tmp_path, _EloClient(rej))
    s.post_elo({"winner": "alex", "loser": "bob", "run_id": "m1"})
    s.flush()
    sm = _summary(s._stats)
    assert sm["elo_status"] == "rejected" and sm["elo_reason"] == "untrusted_rig"
    assert s.outbox.count() == 0                 # nothing to ask again


def test_the_status_job_gives_up_after_two_days(tmp_path):
    s = _sub(tmp_path, _EloClient(PENDING))
    s.post_elo({"winner": "alex", "loser": "bob", "run_id": "m1"})
    s.flush()
    s.flush(now=time.time() + 49 * 3600)
    assert _summary(s._stats)["elo_status"] == "unconfirmed" and s.outbox.count() == 0


def test_null_central_can_be_asked():
    assert NullCentral().get_elo_match("m1") is None


def test_a_resumed_game_does_not_carry_the_guests_npub_into_its_uploads(tmp_path):
    """The board's own games row keeps player_npubs; a resume must not make it the
    live config, which every highscore upload sends as game_config."""
    c = _board(tmp_path)
    guest(c)
    assert c.post("/identity/new", json={"player": "Carla"}).status_code == 200
    assert c.post("/game/new", json={"mode": "x01", "player": "Carla",
                                     "config": {"players": ["Carla", "Jöhn"]}}).status_code == 200
    st = c.app.state.test_hooks["st"]
    c.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 100.0}})
    row = StatsStore(str(tmp_path)).games()[-1]
    assert "player_npubs" in (row.get("config") or {})           # kept on the board
    st.game, st.game_started_ts = None, None                     # as after a restart
    assert c.post("/game/resume", json={}).status_code == 200
    assert "player_npubs" not in (st.config or {})


def test_removing_a_guest_from_the_players_list_ends_the_pass_and_keeps_them_a_guest(tmp_path):
    """Guest-ness lived only in the roster row, which ✕ deletes — a live guest then
    played ranked as a resident and the result went to central's rating."""
    c = _board(tmp_path)
    guest(c)
    assert c.post("/roster/remove", json={"player": "Jöhn"}).json()["removed"] is True
    ctx = c.app.state.ctx
    assert ctx.player_is_guest("Jöhn") is True
    assert ctx.player_guest_locked("Jöhn") is True and ctx.player_signed_in("Jöhn") is False
    r = c.post("/game/new", json={"mode": "count_up", "player": "Jöhn", "config": {}})
    assert r.status_code == 409 and r.json()["code"] == "guest_pass_ended"


def test_a_match_opened_by_a_bulloff_has_its_own_start_time(tmp_path):
    """Only _open_match stamped the start — a bull-off-started match kept None (no
    grace) or the previous game's start (a grace it never earned)."""
    from trainer.tests.test_bulloff_handover import _start_bulloff
    c = _board(tmp_path)
    st = c.app.state.test_hooks["st"]
    st.game_started_ts = 1.0                                     # an earlier game's start
    before = time.time()
    assert _start_bulloff(c).status_code == 200
    assert st.mode == "bulloff" and st.game_started_ts >= before - 1
