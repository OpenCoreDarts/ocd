"""A guest on the board: a guest is a guest in the roster and never turns
into a local player; one "signed in" rule decides the ranked gate in setup and in tournaments; and
a guest's public key is recorded with their games — in the board's own stats only (the pass
and the guest's identity never reach central)."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.server import create_app
from trainer.stats.store import StatsStore
from trainer.tests.test_guest_endpoints import _parent, phone
from trainer.tests.test_identity_endpoints import _CentralStub, _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")
RIG = "seat-n1"


class _Sub(_CentralStub):
    def __init__(self):
        super().__init__()
        self.throws, self.highscores = [], []

    def submit_throw(self, meta, throw_dir):
        self.throws.append(meta)

    def post_highscore(self, payload):
        self.highscores.append(payload)


@pytest.fixture
def board(tmp_path):
    sub = _Sub()
    app = create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=sub,
                     telemetry_start=False, rig_id=RIG)
    return TestClient(app), tmp_path, sub


def guest(c, name="Jöhn", display=None, seed="visitor", hours=3):
    o = c.post("/guest/open").json()
    ch = c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()
    assert c.post("/api/guest/v1/accept", json={"nonce": o["nonce"],
                                                "event": phone(ch, name=name, parent=_parent(seed), hours=hours)}).status_code == 200
    body = {"nonce": o["nonce"], "host_key": o["host_key"]}
    if display:
        body["display_name"] = display
    return c.post("/guest/confirm", json=body)


def _facts_with_npub(npub):
    from trainer.pipeline.score import DartFacts
    return DartFacts(tiv=1, label={"score": "S20", "sector": 20, "ring": "single"},
                     confirmed={"x": 0.0, "y": 100.0}, proposed=None, source="manual", player_id="Jöhn",
                     late_add=False, target=None, context={"round": 1}, captured_ts=1.0, run_id="r1",
                     bounce=False, model_version=None, confidence=None, thrower_npub=npub)


def _row(c, name):
    return next(r for r in c.get("/roster").json()["players"] if r["name"].lower() == name.lower())


# ── the roster ───────────────────────────────────────────────────────────────────────────────

def test_a_guest_row_is_marked_and_stays_marked(board):
    c, out, _ = board
    assert guest(c).status_code == 200
    r = _row(c, "jöhn")
    assert r["guest"] is True and r["locked"] is False             # the view: marked, nothing more
    stored = next(x for x in json.loads((out / "players.json").read_text()) if x["name"] == "jöhn")
    assert stored["npub"] == _parent().npub and stored["grant_id"]  # kept on the board
    c.app.state.ctx.roster.remember("Jöhn")
    assert _row(c, "jöhn")["guest"] is True


def test_a_local_row_has_exactly_three_keys(board):
    c, out, _ = board
    c.post("/roster", json={"player": "Carla"})
    rows = json.loads((out / "players.json").read_text())
    stored = next(r for r in rows if r["name"] == "carla")
    assert stored["display"] == "Carla"
    assert set(stored) == {"name", "npub", "last_seen", "display"}


def test_an_ended_guest_is_locked_not_local(board):
    c, _, _ = board
    g = guest(c).json()
    c.post("/guest/end", json={"grant_id": g["grant_id"]})
    r = _row(c, "jöhn")
    assert r["locked"] is True and r["guest"] is True


def test_a_guest_row_without_its_pass_file_is_locked(board):
    c, out, _ = board
    (out / "players.json").write_text(json.dumps([{"name": "jöhn", "npub": "npub1x", "guest": True,
                                                   "grant_id": "ab" * 16, "exp": time.time() + 3600,
                                                   "last_seen": time.time()}]))
    c.app.state.ctx.roster.reload()
    assert _row(c, "jöhn")["locked"] is True


def test_a_colliding_display_name_is_refused(board):
    c, out, _ = board
    assert c.post("/identity/new", json={"player": "Alex"}).status_code == 200
    key = next((out / "identities").iterdir())
    before = key.read_bytes()
    r = guest(c, name="Alex")
    assert r.status_code == 409 and r.json()["code"] == "name_in_use"
    pending = c.get("/guest/pending").json()
    assert pending["state"] == "arrived" and pending["collides"] is True
    ch = c.app.state.ctx.guests._challenge
    assert c.post("/guest/confirm", json={"nonce": ch.nonce, "host_key": ch.host_key,
                                          "display_name": "Alex B"}).status_code == 200
    assert key.read_bytes() == before


# ── who played, recorded locally ─────────────────────────────────────────────────────────────

def test_a_guests_game_records_their_public_key_on_this_board_only(board):
    c, out, sub = board
    guest(c)
    c.post("/roster", json={"player": "Carla"})
    assert c.post("/game/new", json={"mode": "count_up", "player": "Jöhn", "config": {}}).status_code == 200
    for _ in range(3):                                      # a whole visit: darts upload when it ends
        c.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 100.0}})
    st = StatsStore(str(out))
    game = st.games()[-1]
    assert game["config"]["player_npubs"] == {"jöhn": _parent().npub}
    throws = st.throws(game["run_id"])
    assert len(throws) == 3 and all(t["context"]["thrower_npub"] == _parent().npub for t in throws)
    # The guest's identity does go to central: a pass is a
    # delegation and proof is fixed at play time, so the upload names the dart's play-time npub and the
    # guest's own signed name; the stats-only `thrower_npub` field itself stays on the board
    from trainer.pipeline.score import throw_meta
    st_ = c.app.state.test_hooks["st"]
    facts = _facts_with_npub(_parent().npub)
    meta = throw_meta(st_, c.app.state.ctx, RIG, facts)
    assert meta["player_npub"] == _parent().npub and meta["player_name"] == "Jöhn"
    assert "thrower_npub" not in json.dumps(meta)


def test_a_resident_without_a_key_records_no_public_key(board):
    """Every named player gets an ID; a seat placeholder stays without one."""
    c, out, _ = board
    assert c.post("/game/new", json={"mode": "count_up", "player": "Player 1", "config": {}}).status_code == 200
    c.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 100.0}})
    st = StatsStore(str(out))
    game = st.games()[-1]
    assert "player_npubs" not in game["config"]
    assert all("thrower_npub" not in t["context"] for t in st.throws(game["run_id"]))


# ── one "signed in" rule ─────────────────────────────────────────────────────────────────────

def _ranked(c, players):
    return c.post("/game/new", json={"mode": "match501", "player": players[0],
                                      "config": {"players": players, "legs": 2, "ranked": True}})


def test_ranked_accepts_a_live_guest(board):
    c, _, _ = board
    assert c.post("/identity/new", json={"player": "Alex"}).status_code == 200
    guest(c)
    assert _ranked(c, ["Alex", "Jöhn"]).status_code == 200


def test_ranked_refuses_an_ended_guest(board):
    c, _, _ = board
    assert c.post("/identity/new", json={"player": "Alex"}).status_code == 200
    g = guest(c).json()
    c.post("/guest/end", json={"grant_id": g["grant_id"]})
    assert _ranked(c, ["Alex", "Jöhn"]).status_code in (400, 409)


def test_the_context_knows_a_guest(board):
    c, _, _ = board
    guest(c)
    ctx = c.app.state.ctx
    assert ctx.player_signed_in("jöhn") is True and ctx.player_npub("Jöhn") == _parent().npub
    assert ctx.player_is_guest("Jöhn") is True and ctx.player_is_guest("Carla") is False
    assert ctx.player_signed_in("Carla") is False and ctx.player_npub("Carla") is None


def test_a_tournament_entrant_who_is_a_guest_has_their_npub(board):
    c, _, _ = board
    guest(c)
    runner = c.app.state.ctx.tournaments
    tid = runner.create("cup", "single_elim", 2)["tournament_id"]
    runner.add_entrant(tid, "Jöhn")
    ent = list(runner.tournament(tid).entrants.values())
    assert ent[0]["npub"] == _parent().npub


# ── identity routes refuse a guest's name ────────────────────────────────────────────────────

def test_identity_routes_refuse_a_guest_name(board):
    c, _, _ = board
    guest(c)
    for path, body in (("/identity/new", {"player": "Jöhn"}),
                       ("/identity/import", {"player": "Jöhn", "words": identity.generate()[0]}),
                       ("/identity/restore", {"player": "Jöhn"}),
                       ("/identity/forget", {"player": "Jöhn"})):
        r = c.post(path, json=body)
        assert r.status_code == 409 and r.json().get("code") == "guest_name", (path, r.text)


def test_status_for_a_guest_and_for_everyone_else(board):
    c, _, _ = board
    guest(c)
    s = c.get("/identity/status", params={"player": "Jöhn"}).json()
    assert s["guest"] is True and s["locked"] is False and s["npub"] == _parent().npub and s["exp"]
    assert c.get("/identity/status", params={"player": "Carla"}).json() == {
        "claimed": False, "npub": None, "nudge_snoozed": False, "words_checked": False,
        "made_here": False, "backed_up": False, "words_here": False, "resident": False,
        "settings": {}, "central": True, "sharing": "yes", "sending": {"host": "", "photos": True}}


def test_identity_status_names_the_pass_so_the_screen_can_end_it(tmp_path):
    from fastapi.testclient import TestClient
    from trainer.server import create_app
    from trainer.tests.test_identity_endpoints import _frames
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=_Sub(),
                              telemetry_start=False, rig_id="seat-n1"))
    g = guest(c).json()
    s = c.get("/identity/status", params={"player": "Jöhn"}).json()
    assert s["guest"] is True and s["grant_id"] == g["grant_id"] and s["locked"] is False


def test_a_resident_known_only_from_history_still_collides(tmp_path):
    """A resident removed from quick-pick (or past the roster's cap) with no key was not
    'local' — a visitor signing that name got the resident's history."""
    from fastapi.testclient import TestClient
    from trainer.server import create_app
    from trainer.stats.store import StatsStore
    from trainer.tests.test_identity_endpoints import _frames
    StatsStore(str(tmp_path)).new_game(run_id="old-1", mode="count_up", config={}, player="carla",
                                       rig_id="seat-n1", started_ts=1.0)
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=_Sub(),
                              telemetry_start=False, rig_id="seat-n1"))
    o = c.post("/guest/open").json()
    ch = c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()
    c.post("/api/guest/v1/accept", json={"nonce": o["nonce"], "event": phone(ch, name="Carla")})
    assert c.get("/guest/pending").json()["collides"] is True


def test_the_roster_carries_no_pass_data(board):
    """/roster is allowed through the hosted tunnel — a guest row there named the
    visitor's npub, the grant and the pass's end. It says `guest` and `locked` only."""
    c, _out, _ = board
    g = guest(c).json()
    (row,) = [r for r in c.get("/roster").json()["players"] if r.get("guest")]
    assert row["locked"] is False
    for k in ("npub", "grant_id", "exp"):
        assert k not in row, k
    assert g["grant_id"] not in json.dumps(c.get("/roster").json())
