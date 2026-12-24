"""A board with no stats server.

Detached is NullCentral (`configured` is False): no new setting. An attached stand-in has
`configured` True and keeps today's answers — pending rows, no offline key, restore reaches
the server, a ranked result is posted.
"""
import json
import time
import types

import pytest
from fastapi.testclient import TestClient

from trainer.boards import group_hash
from trainer.central_client import NullCentral
from trainer.server import create_app
from trainer.tests.test_identity_endpoints import _frames
from trainer.tests.test_server_boards import _Sub

SENTENCE = "This board has no stats server."


def _client(tmp_path, sub):
    tmp_path.mkdir(parents=True, exist_ok=True)
    return TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                                 submitter=sub, telemetry_start=False))


def _row(player, metric, t, tags):
    return {"player": player, "metric": metric, "ts": str(int(t)), "metric_kind": "lower_better",
            "tags": tags, "run_id": "r-%d" % int(t)}


def _with_local(tmp_path, sub, rows):
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "highscores.json").write_text(json.dumps({"around_the_clock": rows}))
    return _client(tmp_path, sub)


class _Lists(_Sub):
    """Attached central that answers with the lists it was given."""

    def __init__(self, entries=None, profile=None, elo_rows=None):
        super().__init__()
        self._entries = list(entries or [])
        self._profile = profile
        self._elo_rows = list(elo_rows or [])
        self.restored = []

    def get_leaderboard(self, mode: str, limit: int = 20, tag: str | list[str] | None = None,
                        scope: str | None = None, since: float | None = None) -> list:
        return list(self._entries)

    def get_profile(self, player):
        return self._profile

    def get_elo(self, limit=20):
        return list(self._elo_rows)

    def restore_identity(self, identity):
        self.restored.append(identity)
        raise RuntimeError("central unreachable")


class _Detached(NullCentral):
    """NullCentral that records the calls a detached board must not make."""

    def __init__(self):
        self.elo = []
        self.restored = []
        self.profiles = []

    def post_elo(self, payload):
        self.elo.append(payload)

    def restore_identity(self, identity):
        self.restored.append(identity)
        return {"player_id": "ann", "games": []}

    def get_profile(self, player):
        self.profiles.append(player)
        return {"xp": 1, "level": 1}


def _finish_ranked(c, winner="Ada", loser="Bea", run_id="rig-s-9"):
    st = c.app.state.test_hooks["st"]
    st.run_id = run_id
    c.app.state.ctx.stats.new_game(run_id=run_id, mode="match501", config={"ranked": True},
                                   player=winner, rig_id="seat-n1", started_ts=1.0)
    st.game = types.SimpleNamespace(
        name="match501", per_player_stats=False, metric=2.0, metric_kind="higher_better",
        state=lambda: {}, result=(winner, loser), ranked=True, legs_to_win=2, legs=[0, 1],
        games=[])
    c.app.state.test_hooks["pipe"].record_highscore()
    return run_id


def _log(c):
    path = c.app.state.ctx.elog_path
    try:
        lines = open(path).read().splitlines()
    except OSError:
        return []
    return [json.loads(line) for line in lines if line.strip()]


def test_elo_says_offline_only_when_no_server_is_set(tmp_path):
    detached = _client(tmp_path, NullCentral())
    body = detached.get("/elo").json()
    assert body["offline"] is True and body["entries"] == []

    empty = _client(tmp_path / "empty", _Lists())
    body = empty.get("/elo").json()
    assert "offline" not in body and body["entries"] == []

    row = {"player": "ann", "rating": 1500}
    attached = _client(tmp_path / "rows", _Lists(elo_rows=[row]))
    body = attached.get("/elo").json()
    assert "offline" not in body and body["entries"] == [row]


def test_group_and_global_skip_pending_and_say_offline_only_when_detached(tmp_path):
    now = time.time()
    h = group_hash("pub")
    local = [_row("ann", 44.0, now - 30, ["variant:any", "group:%s" % h])]

    detached = _with_local(tmp_path / "off", NullCentral(), local)
    assert detached.post("/settings/groups", json={"passphrase": "pub"}).status_code == 200
    group = detached.get("/leaderboard", params={
        "mode": "around_the_clock", "scope": "group", "tag": "variant:any"}).json()
    assert group["offline"] is True and group["entries"] == []
    glob = detached.get("/leaderboard", params={
        "mode": "around_the_clock", "scope": "global", "tag": "variant:any"}).json()
    assert glob["offline"] is True and not any(e.get("pending") for e in glob["entries"])
    board = detached.get("/leaderboard", params={
        "mode": "around_the_clock", "scope": "board"}).json()
    assert "offline" not in board and [e["player"] for e in board["entries"]] == ["ann"]
    assert not any(e.get("pending") for e in board["entries"])

    bare = _client(tmp_path / "bare", NullCentral())
    missing = bare.get("/leaderboard", params={"mode": "around_the_clock", "scope": "group"})
    assert missing.status_code == 400 and missing.json()["detail"] == "no group joined on this board"

    attached = _with_local(tmp_path / "on", _Lists(), local)
    assert attached.post("/settings/groups", json={"passphrase": "pub"}).status_code == 200
    group = attached.get("/leaderboard", params={
        "mode": "around_the_clock", "scope": "group", "tag": "variant:any"}).json()
    assert "offline" not in group and [(e["player"], e.get("pending")) for e in group["entries"]] == [
        ("ann", True)]
    glob = attached.get("/leaderboard", params={
        "mode": "around_the_clock", "scope": "global", "tag": "variant:any"}).json()
    assert "offline" not in glob and any(e.get("pending") and e["player"] == "ann" for e in glob["entries"])

    none_central = _client(tmp_path / "none", _Sub())
    body = none_central.get("/leaderboard", params={"mode": "x01", "scope": "global"}).json()
    assert body["entries"] == [] and body["offline"] is False


def test_status_says_whether_a_stats_server_is_set(tmp_path):
    off = _client(tmp_path, NullCentral())
    assert off.get("/identity/status", params={"player": "Ann"}).json()["central"] is False
    on = _client(tmp_path / "on", _Sub())
    assert on.get("/identity/status", params={"player": "Ann"}).json()["central"] is True


def test_restore_on_a_detached_board_is_409_and_does_not_ask(tmp_path):
    pytest.importorskip("coincurve")
    pytest.importorskip("mnemonic")
    sub = _Detached()
    c = _client(tmp_path, sub)
    bare = c.post("/identity/restore", json={"player": "Ann"})
    assert bare.status_code == 409
    assert bare.json()["detail"] == "no player ID on this rig — import your 12 words first"
    assert sub.restored == []

    assert c.post("/identity/new", json={"player": "Ann"}).status_code == 200
    r = c.post("/identity/restore", json={"player": "Ann"})
    assert r.status_code == 409 and r.json()["detail"] == SENTENCE
    assert sub.restored == []

    down = _Lists()
    attached = _client(tmp_path / "on", down)
    assert attached.post("/identity/new", json={"player": "Ann"}).status_code == 200
    r = attached.post("/identity/restore", json={"player": "Ann"})
    assert r.status_code == 502 and "central restore failed" in r.json()["detail"]
    assert len(down.restored) == 1


def test_profile_is_offline_only_when_no_server_is_set(tmp_path):
    sub = _Detached()
    body = _client(tmp_path, sub).get("/profile", params={"player": "ann"}).json()
    assert body == {"offline": True} and sub.profiles == []

    empty = _client(tmp_path / "empty", _Sub()).get("/profile", params={"player": "ann"}).json()
    assert empty == {} and "offline" not in empty

    prof = {"xp": 3, "level": 1, "streak": 0}
    body = _client(tmp_path / "on", _Lists(profile=prof)).get("/profile", params={"player": "ann"}).json()
    assert body == prof and "offline" not in body


def test_a_detached_board_stamps_a_ranked_game_local_and_posts_nothing(tmp_path):
    sub = _Detached()
    c = _client(tmp_path, sub)
    run = _finish_ranked(c)
    assert sub.elo == []
    games = [g for g in c.app.state.ctx.stats.games() if g["run_id"] == run]
    assert games and (games[0].get("summary") or {}).get("elo_status") == "local"
    assert any(e.get("type") == "elo_local" and e.get("run_id") == run for e in _log(c))


def test_an_attached_ranked_game_is_still_posted(tmp_path):
    sub = _Sub()
    c = _client(tmp_path, sub)
    run = _finish_ranked(c, run_id="rig-s-attached")
    assert len(sub.elos) == 1 and sub.elos[0]["run_id"] == run
    assert not any(e.get("type") == "elo_local" for e in _log(c))
