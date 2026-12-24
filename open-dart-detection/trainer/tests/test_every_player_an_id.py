"""Every player gets a Player ID.

Adding a player on the board — Players' Add, a new name typed into game setup, a tournament entrant —
makes a board-held key for them at once, quietly: the same files and permissions as Create a new ID,
and the name is the ID's label. The board keeps that key's 12 words too (0600, beside the key), so
"Back up your ID" can show them later; the player does nothing until then. Placeholders ("Player 1",
"player", names under 3 letters, anything the roster refuses) get no key. A board-made key is not a
resident: it approves nothing, and the board keeps every resident rule it had.
"""
import json
import os
import stat
import tarfile
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from trainer import backup, identity
from trainer.server import create_app
from trainer.tests.test_guest_roster import _Sub
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")


def _npub_of(out, name) -> str:
    ident = identity.load(str(out), name)
    assert ident is not None, name
    return ident.npub


def _words_of(out, name) -> str:
    words = identity.load_words(str(out), name)
    assert words is not None, name
    return words

RIG = "seat-n1"
WORDS = ("abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon "
         "abandon about")


class _ClaimSub(_Sub):
    def __init__(self):
        super().__init__()
        self.claims = []

    def post_identity_claim(self, player_id):
        self.claims.append(player_id)


def _app(tmp_path, sub=None):
    return create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=sub or _ClaimSub(),
                      telemetry_start=False, rig_id=RIG)


@pytest.fixture
def board(tmp_path):
    sub = _ClaimSub()
    return TestClient(_app(tmp_path, sub)), tmp_path, sub


def _ctx(c):
    return c.app.state.ctx


def _elog(c):
    try:
        return [json.loads(line) for line in open(_ctx(c).elog_path).read().splitlines()]
    except OSError:
        return []


def _mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


# ── minted on add ────────────────────────────────────────────────────────────────────────────

def test_adding_a_player_makes_their_id_quietly(board):
    c, out, sub = board
    r = c.post("/roster", json={"player": "Carla"})
    assert r.status_code == 200
    assert "words" not in r.text and "nsec" not in r.text          # quietly: nothing secret answers
    ctx = _ctx(c)
    ident = identity.load(str(out), "Carla")
    assert ident is not None and ctx.player_state("Carla") == "key"
    # the same files and permissions as Create a new ID, plus the words beside the key
    assert _mode(identity.key_path(str(out), "Carla")) == 0o600
    assert _mode(identity.words_path(str(out), "Carla")) == 0o600
    assert identity.from_mnemonic(_words_of(out, "Carla")).npub == ident.npub
    assert ctx.bindings.npub_of("Carla") == ident.npub and ctx.bindings.made_here(ident.npub)
    row = next(p for p in c.get("/roster").json()["players"] if p["name"] == "Carla")
    assert row["npub"] == ident.npub
    assert sub.claims == ["carla"]                                  # central learns name <-> npub
    minted = [e for e in _elog(c) if e["type"] == "identity_minted"]
    assert minted == [{**minted[0], "player": "carla", "npub": ident.npub, "why": "add"}]
    words = _words_of(out, "Carla")
    assert not any(w in open(ctx.elog_path).read().split('"') for w in [words])


def test_adding_the_same_player_again_makes_no_second_key(board):
    c, out, sub = board
    c.post("/roster", json={"player": "Carla"})
    npub = _npub_of(out, "Carla")
    c.post("/roster", json={"player": "carla"})
    assert _npub_of(out, "Carla") == npub and sub.claims == ["carla"]


@pytest.mark.parametrize("name", ["Player 1", "player 2", "Player3", "player", "ab", "anon", "Unattributed", "P1"])
def test_a_placeholder_gets_no_key(board, name):
    c, out, sub = board
    c.post("/roster", json={"player": name})
    assert identity.load(str(out), name) is None and sub.claims == []
    assert c.post("/game/new", json={"mode": "count_up", "player": name}).status_code == 200
    assert identity.load(str(out), name) is None


def test_a_name_typed_into_setup_gets_its_id_before_the_game_is_recorded(board):
    c, out, _ = board
    r = c.post("/game/new", json={"mode": "x01", "player": "Cora",
                                  "config": {"players": ["Cora", "Player 2"], "start": 301}})
    assert r.status_code == 200, r.text
    npub = _npub_of(out, "Cora")
    assert identity.load(str(out), "Player 2") is None
    ctx = _ctx(c)
    assert ctx.play_npub("Cora") == npub                           # the game was started with it
    (cfg,), = ctx.stats._db.execute("SELECT config FROM games ORDER BY rowid DESC LIMIT 1").fetchall()
    assert json.loads(cfg)["player_npubs"] == {"cora": npub}


def test_the_roster_switches_make_an_id_for_a_new_name_too(board):
    c, out, _ = board
    assert c.post("/roster/color", json={"player": "Ema", "color": "#112233"}).status_code == 200
    assert identity.load(str(out), "Ema") is not None


def test_a_board_made_key_is_not_a_resident(board):
    """It approves nothing: a new ID or words on this board still go on directly, as before."""
    c, out, _ = board
    c.post("/roster", json={"player": "Carla"})
    assert _ctx(c).residents() == []
    r = c.post("/identity/import", json={"player": "Alex", "words": WORDS})
    assert r.status_code == 200, r.text                            # no resident's tap asked
    assert [x["name"].lower() for x in _ctx(c).residents()] == ["alex"]


def test_a_closed_name_gets_no_new_key(board):
    c, out, _ = board
    c.post("/identity/import", json={"player": "Alex", "words": WORDS})
    c.post("/identity/forget", json={"player": "Alex"})
    c.post("/roster", json={"player": "Alex"})
    assert identity.load(str(out), "Alex") is None and _ctx(c).player_state("Alex") == "closed"


def test_without_the_crypto_libraries_adding_still_works(tmp_path, monkeypatch):
    import trainer.server as server
    monkeypatch.setattr(server, "identity", None)
    c = TestClient(_app(tmp_path))
    assert c.post("/roster", json={"player": "Carla"}).status_code == 200
    assert [p["name"] for p in c.get("/roster").json()["players"]] == ["Carla"]
    assert not os.path.isdir(os.path.join(str(tmp_path), "identities"))


# ── back up your ID ──────────────────────────────────────────────────────────────────────────

def test_the_status_says_the_id_was_made_here_and_is_not_backed_up(board):
    c, out, _ = board
    c.post("/roster", json={"player": "Carla"})
    s = c.get("/identity/status", params={"player": "Carla"}).json()
    assert s["claimed"] is True and s["made_here"] is True and s["backed_up"] is False
    assert s["resident"] is False                     # approves nothing (the screens ask this flag)
    assert "words" not in s


def _show(c, player):
    """Back up ID on the board's screen: a one-time display token, redeemed once."""
    t = c.post("/identity/backup", json={"player": player}).json()["token"]
    r = c.post("/identity/backup/show", json={"token": t})
    assert r.status_code == 200, r.text
    return r.json(), t


def test_back_up_shows_the_words_until_the_player_says_they_wrote_them_down(board):
    c, out, _ = board
    c.post("/roster", json={"player": "Carla"})
    npub = _npub_of(out, "Carla")
    body, t = _show(c, "Carla")
    assert identity.from_mnemonic(body["words"]).npub == npub and body["npub"] == npub
    assert c.post("/identity/backup/done",
                   json={"player": "Carla", "token": t, "screen": body["screen"]}).status_code == 200
    s = c.get("/identity/status", params={"player": "Carla"}).json()
    assert s["backed_up"] is True and s["words_checked"] is True
    again = c.post("/identity/backup", json={"player": "Carla"})
    assert again.status_code == 409 and again.json()["code"] == "backed_up"
    # once the words are written down, the board's copy goes
    assert identity.load_words(str(out), "Carla") is None and _npub_of(str(out), "Carla") == npub
    ev = [e["type"] for e in _elog(c)]
    assert "identity_backup_shown" in ev and "identity_backed_up" in ev


def test_back_up_is_only_for_a_key_the_board_made(board):
    c, out, _ = board
    c.post("/identity/import", json={"player": "Alex", "words": WORDS})
    r = c.post("/identity/backup", json={"player": "Alex"})
    assert r.status_code == 409 and r.json()["code"] == "no_words_here"
    assert c.get("/identity/status", params={"player": "Alex"}).json()["made_here"] is False
    assert c.post("/identity/backup", json={"player": "Nobody"}).status_code == 409


def test_remove_my_id_takes_the_kept_words_too(board):
    c, out, _ = board
    c.post("/roster", json={"player": "Carla"})
    assert c.post("/identity/forget", json={"player": "Carla"}).status_code == 200
    assert not os.path.exists(identity.words_path(str(out), "Carla"))


def test_renaming_moves_the_kept_words_with_the_key(board):
    c, out, _ = board
    c.post("/roster", json={"player": "Carla"})
    npub = _npub_of(out, "Carla")
    assert c.post("/identity/rename", json={"player": "Carla", "new_name": "Carlotta"}).status_code == 200
    assert identity.from_mnemonic(_words_of(out, "Carlotta")).npub == npub
    assert not os.path.exists(identity.words_path(str(out), "Carla"))


# ── backups: board-made keys follow today's rule ─────────────────────────────────────────────

def test_a_board_made_key_is_only_in_the_opt_in_key_backup(board, tmp_path_factory):
    c, out, _ = board
    c.post("/roster", json={"player": "Carla"})
    dest = str(tmp_path_factory.mktemp("bk"))
    plain = backup.export_archive(str(out), dest)
    with tarfile.open(os.path.join(dest, plain["name"])) as t:
        names = t.getnames()
    assert not any("identities" in n or n.endswith((".nsec", ".words")) for n in names)
    keyed = backup.export_archive(
        str(out), dest, keys_rig_id=RIG,
        now=datetime.now(timezone.utc) + timedelta(seconds=61))
    with tarfile.open(os.path.join(dest, keyed["name"])) as t:
        names = t.getnames()
    stem = os.path.basename(identity.key_path(str(out), "Carla"))[:-len(".nsec")]
    assert "keys/identities/%s.nsec" % stem in names and "keys/identities/%s.words" % stem in names


def test_a_key_backup_brings_the_kept_words_back_0600(board, tmp_path_factory):
    c, out, _ = board
    c.post("/roster", json={"player": "Carla"})
    words = _words_of(out, "Carla")
    dest = str(tmp_path_factory.mktemp("bk"))
    keyed = backup.export_archive(str(out), dest, keys_rig_id=RIG)
    fresh = str(tmp_path_factory.mktemp("fresh"))
    info = backup._extract(os.path.join(dest, keyed["name"]), fresh)
    stem = os.path.basename(identity.key_path(str(out), "Carla"))[:-len(".nsec")]
    assert "keys/identities/%s.words" % stem in info["keys"]
    p = os.path.join(fresh, "keys", "identities", stem + ".words")
    assert open(p).read() == words and _mode(p) == 0o600


def _export_import(tmp_path_factory, out, keys):
    dest = str(tmp_path_factory.mktemp("bk"))
    c = TestClient(_app(out))
    assert c.post("/backup", json={"dir": dest, "daily": False}).status_code == 200
    arc = c.post("/backup/export", json={"keys": keys}).json()
    fresh = tmp_path_factory.mktemp("fresh")
    f = TestClient(_app(fresh))
    assert f.post("/backup", json={"dir": dest, "daily": False}).status_code == 200
    r = f.post("/backup/import", json={"name": arc["name"]})
    assert r.status_code == 200, r.text
    return TestClient(_app(fresh)), fresh                 # keys are read at start: a restart


def test_a_key_backup_restores_a_board_made_id_with_its_words(board, tmp_path_factory):
    c, out, _ = board
    c.post("/roster", json={"player": "Carla"})
    npub = _npub_of(out, "Carla")
    f, fresh = _export_import(tmp_path_factory, out, keys=True)
    assert _mode(identity.words_path(str(fresh), "Carla")) == 0o600
    s = f.get("/identity/status", params={"player": "Carla"}).json()
    assert s["npub"] == npub and s["made_here"] is True and s["backed_up"] is False
    assert identity.from_mnemonic(_show(f, "Carla")[0]["words"]).npub == npub


def test_a_plain_backup_closes_board_made_ids_that_left_and_free_works_with_nobody_living_there(board, tmp_path_factory):
    """A plain backup closes only a board-made ID that LEFT the board
    (here: its words were shown); one that never left is continued (test_never_left_board.py)."""
    c, out, _ = board
    c.post("/roster", json={"player": "Carla"})
    npub = _npub_of(out, "Carla")
    _show(c, "Carla")
    f, fresh = _export_import(tmp_path_factory, out, keys=False)
    assert _ctx(f).player_state("Carla") == "closed" and identity.load(str(fresh), "Carla") is None
    r = f.post("/identity/free", json={"player": "Carla"})
    assert r.status_code == 200 and r.json()["npub"] != npub


def test_a_words_member_that_is_not_words_is_refused(tmp_path):
    os.makedirs(tmp_path / "keys" / "identities")
    (tmp_path / "manifest.json").write_text(json.dumps({"rig_id": RIG}))
    (tmp_path / "keys" / "identities" / "x.words").write_text("nsec1notwords")
    with pytest.raises(backup.BackupError):
        backup._check_keys(str(tmp_path), ["keys/identities/x.words"])
    (tmp_path / "keys" / "identities" / "x.words").write_text(WORDS)
    assert backup._check_keys(str(tmp_path), ["keys/identities/x.words"]) == RIG


def test_a_name_central_refuses_drops_its_claim_and_still_uploads_by_npub(tmp_path):
    """Every typed name is claimed now, and a common one may be taken at central (409): the claim is
    dropped (never retried, never walling off the queue) and the player's runs still go up under the
    npub, which is what central files Global by."""
    from trainer.central_client import Submitter
    from trainer.outbox import Outbox
    from trainer.tests.test_identity_keyed_uploads import _Client

    class _Taken(_Client):
        def post_identity_claim(self, payload):
            e = RuntimeError("central refused")
            setattr(e, "response", type("R", (), {"status_code": 409})())
            raise e

    client = _Taken()
    sub = Submitter(client, Outbox(str(tmp_path)), auto_flush=False)
    c = TestClient(_app(tmp_path, sub))
    c.post("/roster", json={"player": "Carla"})
    npub = _npub_of(tmp_path, "Carla")
    c.post("/game/new", json={"mode": "count_up", "player": "Carla", "config": {}})
    _ctx(c).post_board({"player": "Carla", "game_mode": "count_up", "metric": 5.0, "rig_id": RIG})
    sub.flush()
    sub.flush()
    hs = [p for k, p in client.sent if k == "highscore"]
    assert hs and hs[-1]["player_npub"] == npub
    assert not [p for p in sub.outbox.pending() if sub.outbox.load(p)["kind"] == "identity_claim"]
