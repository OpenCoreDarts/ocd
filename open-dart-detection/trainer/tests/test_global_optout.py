"""A player's answer about the GLOBAL board, once it is a no.

Per player, on the roster (the question itself: test_global_consent). It covers games played from
the no on: such a player's runs still go to central and keep their Board and Group places; they carry the
`noglobal` tag, which central leaves off Global. Scores already on Global are not touched."""
import json
import time

from fastapi.testclient import TestClient

from trainer.roster import Roster
from trainer.server import create_app
from trainer.tests.test_leaderboard_pending import _Central, _iso, _row
from trainer.tests.test_server_boards import _Sub, _frames


def _app(tmp_path, sub=None):
    sub = sub or _Sub()
    return TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                                 rig_id="rig-z", submitter=sub, telemetry_start=False)), sub


def _with_id(c, player):
    """Global needs an ID: a player who is to reach Global holds one here."""
    from trainer.tests.test_identity_endpoints import tapped
    if c.get("/identity/status", params={"player": player}).json().get("claimed"):
        return                                   # added earlier: the board made its ID
    assert tapped(c, c.post("/identity/new", json={"player": player})).status_code == 200


def _play_shanghai(c, player):
    from trainer.tests.test_server_boards import _mm
    c.post("/game/new", json={"mode": "shanghai", "player": player, "config": {"rounds": 7}})
    for s in ("S1", "D1", "T1"):
        r = c.post("/throw", json={"confirmed_mm": _mm(s)})
    assert r.json()["is_over"] is True


# --- roster ---

def _said(r, name):
    return (r.global_answer(name) or {}).get("ok")


def test_the_roster_has_no_answer_until_one_is_given_and_remembers_it(tmp_path):
    r = Roster(str(tmp_path))
    r.remember("Ann", ts=1.0)
    assert r.global_answer("ann") is None
    assert r.global_answer("never seen") is None
    assert r.set_global(" ANN ", False) is True
    assert _said(r, "Ann") is False
    assert _said(Roster(str(tmp_path)), "ann") is False          # persisted
    assert r.recent()[0]["no_global"] is True
    assert r.set_global("ann", True) is True
    assert _said(Roster(str(tmp_path)), "ann") is True
    assert "no_global" not in r.recent()[0]


def test_roster_set_global_refuses_a_non_name(tmp_path):
    r = Roster(str(tmp_path))
    assert r.set_global("player", False) is False
    assert r.set_global("ab", False) is False


def test_a_later_game_does_not_forget_the_opt_out(tmp_path):
    r = Roster(str(tmp_path))
    r.set_global("ann", False)
    r.remember("ann", ts=time.time())
    assert _said(r, "ann") is False


# --- route ---

def test_route_sets_and_clears_the_switch(tmp_path):
    c, _ = _app(tmp_path)
    r = c.post("/roster/global", json={"player": "Ann", "show": False})
    assert r.status_code == 200
    assert next(p for p in r.json()["players"] if p["name"] == "Ann")["no_global"] is True
    c.post("/roster/global", json={"player": "ann", "show": True})
    assert "no_global" not in next(p for p in c.get("/roster").json()["players"] if p["name"] == "Ann")


def test_route_refuses_a_reserved_name(tmp_path):
    c, _ = _app(tmp_path)
    assert c.post("/roster/global", json={"player": "player", "show": False}).status_code == 422


def test_the_switch_sends_nothing_to_central_past_scores_stay(tmp_path):
    """."""
    c, sub = _app(tmp_path)
    c.post("/roster/global", json={"player": "ann", "show": False})
    c.post("/roster/global", json={"player": "ann", "show": True})
    assert sub.highscores == [] and sub.elos == []


# --- the submitted rows ---

def test_an_opted_out_players_run_carries_noglobal_and_still_posts(tmp_path):
    c, sub = _app(tmp_path)
    c.post("/roster/global", json={"player": "ann", "show": False})
    _play_shanghai(c, "Ann")
    assert len(sub.highscores) == 1
    tags = sub.highscores[0]["tags"]
    assert "noglobal" in tags and "board:rig-z" in tags
    local = json.loads((tmp_path / "highscores.json").read_text())["shanghai_hit"]
    assert "noglobal" in local[0]["tags"]            # the local board row knows it too


def test_another_players_run_is_not_tagged(tmp_path):
    c, sub = _app(tmp_path)
    c.post("/roster/global", json={"player": "ann", "show": False})
    _with_id(c, "bob")
    _play_shanghai(c, "bob")
    assert "noglobal" not in sub.highscores[0]["tags"]


# --- this board's own Global view ---

def _lb_app(tmp_path, central, rows):
    (tmp_path / "highscores.json").write_text(json.dumps({"around_the_clock": rows}))
    return TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
                                 submitter=central, telemetry_start=False))


def test_a_fresh_noglobal_run_is_not_merged_into_global_but_is_into_group(tmp_path):
    now = time.time()
    central = _Central([{"player": "cy", "metric": 33.0, "ts": _iso(now - 9e5), "rig_id": "seat-n2"}])
    from trainer.boards import group_hash
    row = _row("ann", 30.0, now - 60)
    row["tags"] = ["variant:any", "noglobal", "group:%s" % group_hash("pub")]
    cl = _lb_app(tmp_path, central, [row])
    g = cl.get("/leaderboard?mode=around_the_clock&scope=global&tag=variant%3Aany").json()["entries"]
    assert [x["metric"] for x in g] == [33.0]
    cl.post("/settings/groups", json={"passphrase": "pub"})
    grp = cl.get("/leaderboard?mode=around_the_clock&scope=group&tag=variant%3Aany").json()["entries"]
    assert [x["metric"] for x in grp] == [30.0, 33.0]


def test_a_run_played_after_switching_back_on_is_not_tagged(tmp_path):
    c, sub = _app(tmp_path)
    c.post("/roster/global", json={"player": "ann", "show": False})
    c.post("/roster/global", json={"player": "ann", "show": True})
    _with_id(c, "ann")
    _play_shanghai(c, "ann")
    assert "noglobal" not in sub.highscores[0]["tags"]


# --- the darts (180s Group and Global) ---

class _DartSub(_Sub):
    """Keeps every dart's upload: central counts 180s from the darts themselves, so a dart thrown
    with Global off must say so, or it would reach a Global count the player switched off."""
    def __init__(self):
        super().__init__()
        self.darts = []

    def submit_throw(self, meta, *a, **k):
        if "score" in meta:                    # a dart; the board also sends empty-board pictures
            self.darts.append(meta)


def test_a_dart_thrown_with_global_off_says_so(tmp_path):
    c, sub = _app(tmp_path, _DartSub())
    c.post("/roster/global", json={"player": "ann", "show": False})
    _play_shanghai(c, "Ann")
    assert sub.darts and all(d["context"].get("noglobal") is True for d in sub.darts)


def test_a_dart_of_a_player_on_global_carries_no_mark(tmp_path):
    c, sub = _app(tmp_path, _DartSub())
    c.post("/roster/global", json={"player": "ann", "show": False})
    _with_id(c, "bob")
    _play_shanghai(c, "bob")
    assert sub.darts and not any("noglobal" in d["context"] for d in sub.darts)
