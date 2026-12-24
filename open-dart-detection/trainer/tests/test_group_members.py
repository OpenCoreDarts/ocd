"""Groups travel with the player: a membership belongs to an
npub; a game counts for a group for the seats whose player is a member, plus every seat for the board's own
group(s) (groups.json, an admin setting). Players join and leave on their Player ID screen, open, no PIN.
The passphrase fingerprint stays the group's identity (trainer/boards.py group_hash) and is never stored
with its passphrase."""
import json

import pytest
from fastapi.testclient import TestClient

from trainer import boards, identity
from trainer.server import create_app
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

PASS = "seven bright darts under the old moon"
H = boards.group_hash(PASS)
CLUB = "the club's own long passphrase here"
HC = boards.group_hash(CLUB)


def _app(out):
    return TestClient(create_app(str(out), capture_fn=_frames, ts_fn=lambda: "1", submitter=_ClaimSub(),
                                 telemetry_start=False, rig_id="seat-n1"))


def _approve(c, r):
    if r.status_code == 409 and r.json().get("code") == "resident_approval":
        b = r.json()
        r = c.post("/identity/approve", json={"pending_id": b["pending_id"], "approver": b["residents"][0]["npub"]})
    assert r.status_code == 200, r.text
    return r


def _post(c, player):
    """One board row for `player`, through the one exit every game uses (ctx.post_board)."""
    ctx = c.app.state.ctx
    sub = ctx.submitter
    n = len(sub.highscores)
    ctx.post_board({"player": player, "rig_id": "seat-n1", "run_id": "r-%s-%d" % (player, n),
                    "game_mode": "count_up", "metric": 100, "metric_kind": "higher_better"})
    return sub.highscores[-1]["tags"]


def _groups(tags):
    return sorted(t for t in tags if t.startswith("group:"))


@pytest.fixture
def board(tmp_path):
    c = _app(tmp_path)
    for n in ("ann", "bob"):
        _approve(c, c.post("/roster", json={"player": n}))
    return c, tmp_path


def test_a_player_joins_and_leaves_on_their_own_row_open_without_a_pin(board):
    c, out = board
    r = c.post("/roster/groups", json={"player": "ann", "passphrase": PASS, "name": "Friday"})
    assert r.status_code == 200, r.text
    assert r.json()["groups"] == [{"hash": H, "name": "Friday"}]
    assert c.get("/identity/status", params={"player": "ann"}).json()["settings"]["groups"] == [
        {"hash": H, "name": "Friday"}]
    assert "groups" not in c.get("/identity/status", params={"player": "bob"}).json()["settings"]
    # the passphrase is never stored, only its fingerprint
    assert PASS not in (out / "players.json").read_text()
    assert boards.Groups(str(out)).list() == [], "a player's group is not the board's"
    r = c.post("/roster/groups/remove", json={"player": "ann", "hash": H})
    assert r.status_code == 200 and r.json()["groups"] == []


def test_a_game_counts_for_a_group_for_member_seats_only(board):
    c, _ = board
    c.post("/roster/groups", json={"player": "ann", "passphrase": PASS, "name": "Friday"})
    assert _groups(_post(c, "ann")) == ["group:" + H]
    assert _groups(_post(c, "bob")) == []
    assert "board:seat-n1" in _post(c, "bob")


def test_the_board_group_counts_every_seat(board):
    c, _ = board
    assert c.post("/settings/groups", json={"passphrase": CLUB, "name": "Club"}).status_code == 200
    c.post("/roster/groups", json={"player": "ann", "passphrase": PASS, "name": "Friday"})
    assert _groups(_post(c, "ann")) == sorted(["group:" + HC, "group:" + H])
    assert _groups(_post(c, "bob")) == ["group:" + HC]


def test_a_membership_belongs_to_the_npub_not_the_name(board):
    """A name that now belongs to another ID (Free this name, a different key) does not inherit the old
    player's groups: the membership names the npub it was made for."""
    c, _ = board
    ctx = c.app.state.ctx
    ctx.roster.join_group("ann", "npub1someoneelse", H, "Friday")
    assert _groups(_post(c, "ann")) == []
    assert "groups" not in c.get("/identity/status", params={"player": "ann"}).json()["settings"]


def test_a_name_without_a_player_id_can_not_join(tmp_path):
    c = _app(tmp_path)
    r = c.post("/roster/groups", json={"player": "nobody", "passphrase": PASS, "name": ""})
    assert r.status_code == 409 and r.json()["code"] == "needs_id"


def test_joining_stays_open_on_a_pin_protected_board(tmp_path):
    c = _app(tmp_path)
    _approve(c, c.post("/identity/new", json={"player": "tester"}))
    owner = _npub_of(tmp_path, "tester")
    assert c.post("/api/admin/v1/pin", json={"npub": owner, "pin": "2580"}).status_code == 200
    r = c.post("/roster/groups", json={"player": "tester", "passphrase": PASS, "name": "Friday"})
    assert r.status_code == 200, r.text
    # ...while the board's own group still asks for an admin
    assert c.post("/settings/groups", json={"passphrase": CLUB, "name": "Club"}).json()["code"] == "admin_pin"


def test_the_leaderboard_lists_the_selected_players_groups_the_board_group_and_the_game_players(board):
    c, _ = board
    c.post("/settings/groups", json={"passphrase": CLUB, "name": "Club"})
    c.post("/roster/groups", json={"player": "ann", "passphrase": PASS, "name": "Friday"})
    other = "cat's own group passphrase"
    c.post("/roster/groups", json={"player": "bob", "passphrase": other, "name": "Cat's"})
    d = c.get("/leaderboard/groups", params={"player": "ann", "players": "ann,bob"}).json()
    assert [g["hash"] for g in d["groups"]] == [H, HC, boards.group_hash(other)]
    assert [g["board"] for g in d["groups"]] == [False, True, False]
    assert d["default"] == H, "the selected player's first group"
    d = c.get("/leaderboard/groups", params={"player": "carl"}).json()
    assert [g["hash"] for g in d["groups"]] == [HC] and d["default"] == HC


def test_on_a_pin_protected_board_only_the_selected_players_groups_are_listed(tmp_path):
    c = _app(tmp_path)
    for n in ("tester", "bob"):
        _approve(c, c.post("/identity/new", json={"player": n}))
    c.post("/roster/groups", json={"player": "tester", "passphrase": PASS, "name": "Friday"})
    c.post("/roster/groups", json={"player": "bob", "passphrase": CLUB, "name": "Cat's"})
    owner = _npub_of(tmp_path, "tester")
    assert c.post("/api/admin/v1/pin", json={"npub": owner, "pin": "2580"}).status_code == 200
    d = c.get("/leaderboard/groups", params={"player": "tester", "players": "tester,bob"}).json()
    assert [g["hash"] for g in d["groups"]] == [H]


def test_a_new_group_offers_six_words():
    from mnemonic import Mnemonic
    words = set(Mnemonic("english").wordlist)
    c = _app_tmp()
    w = c.get("/groups/passphrase").json()["words"].split()
    assert len(w) == 6 and all(x in words for x in w)


def _app_tmp():
    import tempfile
    return _app(__import__("pathlib").Path(tempfile.mkdtemp()))


# --- the migration on update -------------------------------------------------------------------------

def _pre_10b(out, residents, plain=()):
    """A board as 10b finds it: residents hold key files, the board joined a group, no marker yet."""
    c = _app(out)
    for n in residents:
        _approve(c, c.post("/identity/new", json={"player": n}))
    for n in plain:
        _approve(c, c.post("/roster", json={"player": n}))
    assert c.post("/settings/groups", json={"passphrase": CLUB, "name": "Club"}).status_code == 200
    (out / boards.MEMBERS_MIGRATED).unlink()
    return c


def test_the_update_makes_the_board_groups_memberships_of_its_residents(tmp_path):
    _pre_10b(tmp_path, ["alpha", "beta"], plain=["kid"])
    c = _app(tmp_path)                                    # the first start of 10b
    for n in ("alpha", "beta"):
        assert c.get("/identity/status", params={"player": n}).json()["settings"]["groups"] == [
            {"hash": HC, "name": "Club"}]
    # a board-made ID (Add makes one) is a member too: its groups travel with it
    assert c.get("/identity/status", params={"player": "kid"}).json()["settings"]["groups"] == [
        {"hash": HC, "name": "Club"}]
    # ...and the group stays the board's: nothing visible changes
    assert c.get("/settings/groups").json()["groups"] == [{"hash": HC, "name": "Club"}]
    assert _groups(_post(c, "kid")) == ["group:" + HC]
    log = [json.loads(x) for x in open(c.app.state.ctx.elog_path).read().splitlines()]
    ev = [e for e in log if e["type"] == "group_members_migrated"]
    assert ev and ev[-1]["groups"] == 1 and ev[-1]["members"] == 3


def test_the_migration_runs_once(tmp_path):
    _pre_10b(tmp_path, ["alpha"])
    c = _app(tmp_path)
    c.post("/roster/groups/remove", json={"player": "alpha", "hash": HC})
    c = _app(tmp_path)                                    # the next start
    assert "groups" not in c.get("/identity/status", params={"player": "alpha"}).json()["settings"]


def test_a_board_with_no_residents_keeps_its_group_as_today(tmp_path):
    _pre_10b(tmp_path, [], plain=["kid"])
    c = _app(tmp_path)
    assert _groups(_post(c, "kid")) == ["group:" + HC]
    d = c.get("/leaderboard/groups", params={"player": "kid"}).json()
    assert [g["hash"] for g in d["groups"]] == [HC] and d["default"] == HC


def test_the_players_list_does_not_carry_a_players_groups(board):
    """/roster reaches the hosted page: a group's fingerprint stays off it (the Player ID screen reads it
    from /identity/status, which the hosted page never reaches)."""
    c, _ = board
    c.post("/roster/groups", json={"player": "ann", "passphrase": PASS, "name": "Friday"})
    assert all("groups" not in p for p in c.get("/roster").json()["players"])
    assert H not in c.get("/roster").text


def test_remove_from_the_players_list_keeps_the_memberships(board):
    """✕ in the Players list is one casual tap: it hides the row, and the player's groups come back with
    the name (a row is only dropped when it holds nothing that would be lost)."""
    c, _ = board
    c.post("/roster/groups", json={"player": "ann", "passphrase": PASS, "name": "Friday"})
    assert c.post("/roster/remove", json={"player": "ann"}).json()["removed"] is True
    assert all(p["name"] != "ann" for p in c.get("/roster").json()["players"])
    c.post("/roster", json={"player": "ann"})
    assert _groups(_post(c, "ann")) == ["group:" + H]


# --- the darts carry their seat's groups  ----------

class _DartSub(_ClaimSub):
    """Keeps every dart's upload: central counts a group's 180s and 140+ visits from the darts themselves, so a
    dart names the groups its thrower counts for, as that seat's score row would."""
    def __init__(self):
        super().__init__()
        self.darts = []

    def submit_throw(self, meta, *a, **k):
        if "score" in meta and meta.get("ring") != "reference":
            self.darts.append(meta)


def _dart_board(out):
    sub = _DartSub()
    c = TestClient(create_app(str(out), capture_fn=_frames, ts_fn=lambda: "1", submitter=sub,
                              telemetry_start=False, rig_id="seat-n1"))
    return c, sub


def _x01_visits(c, players, visits=1):
    """A two-seat 501 match: each seat throws `visits` visits of three darts (T20 T20 T20 — 180, no checkout)."""
    from trainer.tests.test_server_boards import _mm
    r = c.post("/game/new", json={"mode": "match501", "player": players[0], "config": {"players": players}})
    assert r.status_code == 200, r.text
    for _ in range(visits * len(players)):
        for _ in range(3):
            assert c.post("/throw", json={"confirmed_mm": _mm("T20")}).status_code == 200
        c.post("/visit/commit")                      # the visit goes to central; the next seat throws


def _by_player(c, sub):
    """player -> the contexts of the darts that go to central: sent, or still in the visit's buffer."""
    buf = [t["meta"] for t in c.app.state.test_hooks["st"].visit_buf]
    out: dict = {}
    for d in sub.darts + [m for m in buf if "score" in m and m.get("ring") != "reference"]:
        out.setdefault(str(d.get("player_id") or "").lower(), []).append(d["context"])
    return out


def test_a_members_darts_carry_their_groups_and_a_non_members_carry_none(tmp_path):
    c, sub = _dart_board(tmp_path)
    for n in ("ann", "bob"):
        _approve(c, c.post("/identity/new", json={"player": n}))
    c.post("/roster/groups", json={"player": "ann", "passphrase": PASS, "name": "Friday"})
    _x01_visits(c, ["ann", "bob"])
    seen = _by_player(c, sub)
    assert len(seen["ann"]) == 3 and len(seen["bob"]) == 3
    assert all(ctx["groups"] == [H] for ctx in seen["ann"])
    # stamped as EMPTY, not left out: central tells "no groups" from a board too old to say
    assert all(ctx["groups"] == [] for ctx in seen["bob"])


def test_the_board_group_is_on_every_seats_darts(tmp_path):
    c, sub = _dart_board(tmp_path)
    for n in ("ann", "bob"):
        _approve(c, c.post("/identity/new", json={"player": n}))
    assert c.post("/settings/groups", json={"passphrase": CLUB, "name": "Club"}).status_code == 200
    c.post("/roster/groups", json={"player": "ann", "passphrase": PASS, "name": "Friday"})
    _x01_visits(c, ["ann", "bob"])
    seen = _by_player(c, sub)
    assert all(sorted(ctx["groups"]) == sorted([HC, H]) for ctx in seen["ann"])
    assert all(ctx["groups"] == [HC] for ctx in seen["bob"])


def test_a_dart_names_the_same_groups_as_its_seats_score_row(tmp_path):
    """One set, two carriers: the dart's `groups` is the seat's row's `group:` tags (ctx.tags)."""
    c, sub = _dart_board(tmp_path)
    for n in ("ann", "bob"):
        _approve(c, c.post("/identity/new", json={"player": n}))
    c.post("/settings/groups", json={"passphrase": CLUB, "name": "Club"})
    c.post("/roster/groups", json={"player": "ann", "passphrase": PASS, "name": "Friday"})
    _x01_visits(c, ["ann", "bob"])
    seen = _by_player(c, sub)
    for n in ("ann", "bob"):
        row = ["group:" + h for h in seen[n][0]["groups"]]
        assert sorted(row) == _groups(_post(c, n))


def test_a_seat_without_a_player_id_gets_only_the_boards_groups(tmp_path):
    """No npub (a seat placeholder is name-only): the board's own groups, nothing else."""
    c, sub = _dart_board(tmp_path)
    _approve(c, c.post("/identity/new", json={"player": "ann"}))
    c.post("/settings/groups", json={"passphrase": CLUB, "name": "Club"})
    c.post("/roster/groups", json={"player": "ann", "passphrase": PASS, "name": "Friday"})
    _x01_visits(c, ["ann", "Player 2"])
    assert c.app.state.ctx.play_npub("Player 2") == ""
    seen = _by_player(c, sub)
    assert seen["player 2"] and all(ctx["groups"] == [HC] for ctx in seen["player 2"])
    assert all(sorted(ctx["groups"]) == sorted([HC, H]) for ctx in seen["ann"])


def test_a_membership_made_for_another_key_is_not_on_the_darts(tmp_path):
    c, sub = _dart_board(tmp_path)
    c.post("/settings/groups", json={"passphrase": CLUB, "name": "Club"})
    c.app.state.ctx.roster.join_group("ann", "npub1someoneelse", H, "Friday")
    _x01_visits(c, ["ann", "zed"])
    seen = _by_player(c, sub)
    for n in ("ann", "zed"):
        assert seen[n] and all(ctx["groups"] == [HC] for ctx in seen[n]), (n, seen[n])


def test_a_corrected_darts_repost_keeps_its_groups(tmp_path):
    """Central replaces a throw's context with a correction's (app/throw_pipeline.relabel_throw): the repost
    must still name the groups, or the dart would fall back to the rule for boards without the stamp."""
    from trainer.tests.test_corrected_flag import FakeSub
    sub = FakeSub()
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=sub,
                              default_player="z", batch_review=False))
    c.post("/settings/groups", json={"passphrase": CLUB, "name": "Club"})
    c.post("/game/new", json={"mode": "count_up", "config": {"rounds": 1}})    # 3 darts: the game ends, flushed
    for _ in range(3):
        c.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 110.0}, "proposed_mm": {"x": 0.0, "y": 110.0},
                               "source": "model"})
    first = sub.throws[-1][0]
    assert first["context"]["groups"] == [HC]
    assert c.post("/correct", json={"contact_mm": {"x": 0.0, "y": 105.0}}).status_code == 200
    upd = sub.throws[-1][0]
    assert upd["update"] is True and upd["score"] == "T20"
    assert upd["context"]["groups"] == [HC]
