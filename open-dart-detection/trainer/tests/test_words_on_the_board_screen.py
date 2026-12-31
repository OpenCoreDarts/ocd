"""A board-made ID's 12 words: shown once on the screen that asked, then gone from the board.

POST /identity/backup used to answer the words to any client on the local network, as often as it
was asked. Now:

- Asking (`/identity/backup`) never answers the words. Where someone lives, one of them taps their
  name first (the resident's tap, as for every resident action); where nobody lives, the player's own
  tap on the screen asks. The answer is a display token: random, in memory only, never logged,
  short-lived (DISPLAY_TTL_S) and good for ONE showing.
- Showing (`/identity/backup/show`) redeems the token once: a replayed request gets nothing.
- "I wrote them down" (`/identity/backup/done`) needs the secret `screen` that show returned to
  this screen, with the redeemed token. On a PIN board it also needs an admin's approval. No other
  client can end the backup, because it deletes the board's copy of the words (the one exception to
  "never delete": the words are a secret copy, not data). The key file stays, and the opt-in key backup still
  carries the key, so the ID keeps working; the board then says plainly it no longer keeps the words.
- At start, a backed-up ID's words file (an older key backup restored it) is removed again.
"""
import json
import os
import re
import tarfile

import pytest
from fastapi.testclient import TestClient

from trainer import backup, identity
from trainer.server import create_app
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

RIG = "seat-n1"
WORDS = ("abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon "
         "abandon about")


def _app(out):
    return create_app(str(out), capture_fn=_frames, ts_fn=lambda: "1", submitter=_ClaimSub(),
                      telemetry_start=False, rig_id=RIG)


@pytest.fixture
def board(tmp_path):
    c = TestClient(_app(tmp_path))
    c.post("/roster", json={"player": "Carla"})
    return c, tmp_path


def _elog_text(c):
    try:
        return open(c.app.state.ctx.elog_path).read()
    except OSError:
        return ""


def _token(c, player="Carla", **extra):
    r = c.post("/identity/backup", json={"player": player, **extra})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _show_screen(c, token):
    r = c.post("/identity/backup/show", json={"token": token})
    assert r.status_code == 200, r.text
    return r.json()["screen"]


def test_asking_never_answers_the_words(board):
    c, out = board
    r = c.post("/identity/backup", json={"player": "Carla"})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"token", "expires_s"} and 0 < body["expires_s"] <= 120
    assert re.fullmatch("[0-9a-f]{64}", body["token"])
    words = identity.load_words(str(out), "Carla")
    assert words is not None and words not in r.text


def test_a_token_shows_the_words_once(board):
    c, out = board
    t = _token(c)
    r = c.post("/identity/backup/show", json={"token": t})
    assert r.status_code == 200, r.text
    assert identity.from_mnemonic(r.json()["words"]).npub == _npub_of(str(out), "Carla")
    assert r.json()["player"] == "Carla"
    again = c.post("/identity/backup/show", json={"token": t})               # a replay gets nothing
    assert again.status_code == 410 and "words" not in again.json()
    assert c.post("/identity/backup/show", json={"token": "0" * 64}).status_code == 410


def test_a_token_runs_out(board, monkeypatch):
    c, _ = board
    from trainer.routes import identity as routes
    t = _token(c)
    real = routes.time.time
    monkeypatch.setattr(routes.time, "time", lambda: real() + routes.DISPLAY_TTL_S + 1)
    assert c.post("/identity/backup/show", json={"token": t}).status_code == 410


def test_where_someone_lives_a_resident_taps_first(board):
    c, _ = board
    alex = c.post("/identity/import", json={"player": "Alex", "words": WORDS}).json()["npub"]
    r = c.post("/identity/backup", json={"player": "Carla"})
    assert r.status_code == 403 and r.json()["code"] == "not_a_resident"
    assert [x["npub"] for x in r.json()["residents"]] == [alex] and "token" not in r.json()
    assert c.post("/identity/backup", json={"player": "Carla", "approver": "npub1nobody"}).status_code == 403
    t = _token(c, approver=alex)
    assert c.post("/identity/backup/show", json={"token": t}).status_code == 200


def test_i_wrote_them_down_needs_the_shown_token_and_then_the_words_leave_the_board(board):
    c, out = board
    words_file = identity.words_path(str(out), "Carla")
    npub = _npub_of(str(out), "Carla")
    # nobody else can end the backup: no token, a foreign one, or one never shown
    assert c.post("/identity/backup/done", json={"player": "Carla"}).status_code == 403
    assert c.post("/identity/backup/done", json={"player": "Carla", "token": "f" * 64}).status_code == 403
    unshown = _token(c)
    assert c.post("/identity/backup/done", json={"player": "Carla", "token": unshown}).status_code == 403
    assert os.path.isfile(words_file) and not c.app.state.ctx.bindings.backed_up(npub)
    t = _token(c)
    screen = _show_screen(c, t)
    assert c.post("/identity/backup/done", json={"player": "Other", "token": t, "screen": screen}).status_code == 403
    r = c.post("/identity/backup/done", json={"player": "Carla", "token": t, "screen": screen})
    assert r.status_code == 200, r.text
    assert not os.path.exists(words_file)                                    # the secret copy is gone
    assert _npub_of(str(out), "Carla") == npub                     # the key stays
    s = c.get("/identity/status", params={"player": "Carla"}).json()
    assert s["backed_up"] is True and s["words_here"] is False and s["claimed"] is True
    ev = [json.loads(x)["type"] for x in _elog_text(c).splitlines()]
    assert "identity_backed_up" in ev and "identity_words_removed" in ev
    assert c.post("/identity/backup/done", json={"player": "Carla", "token": t}).status_code == 403


def test_after_the_backup_the_board_says_plainly_it_no_longer_keeps_the_words(board):
    c, _ = board
    t = _token(c)
    screen = _show_screen(c, t)
    c.post("/identity/backup/done", json={"player": "Carla", "token": t, "screen": screen})
    r = c.post("/identity/backup", json={"player": "Carla"})
    assert r.status_code == 409 and r.json()["code"] == "backed_up"
    assert r.json()["detail"] == "This board no longer keeps Carla's 12 words. They are on the paper they were written on."


def test_the_words_are_never_logged_and_each_showing_is(board):
    c, out = board
    words = identity.load_words(str(out), "Carla")
    assert words is not None
    t = _token(c)
    c.post("/identity/backup/show", json={"token": t})
    text = _elog_text(c)
    assert not any(w in text for w in [words, " ".join(words.split()[:3])])
    assert t not in text                                                     # nor the token
    shown = [json.loads(x) for x in text.splitlines() if json.loads(x)["type"] == "identity_backup_shown"]
    assert len(shown) == 1 and shown[0]["player"] == "carla" and "client" in shown[0]


def test_a_token_is_for_one_player(board):
    c, out = board
    c.post("/roster", json={"player": "Cora"})
    t = _token(c, player="Cora")
    r = c.post("/identity/backup/show", json={"token": t})
    assert r.json()["player"] == "Cora"
    assert identity.from_mnemonic(r.json()["words"]).npub == _npub_of(str(out), "Cora")


def test_the_key_backup_restores_a_working_id_without_its_words(board, tmp_path_factory):
    c, out = board
    npub = _npub_of(str(out), "Carla")
    t = _token(c)
    screen = _show_screen(c, t)
    c.post("/identity/backup/done", json={"player": "Carla", "token": t, "screen": screen})
    dest = str(tmp_path_factory.mktemp("bk"))
    keyed = backup.export_archive(str(out), dest, keys_rig_id=RIG)
    with tarfile.open(os.path.join(dest, keyed["name"])) as tar:
        assert not any(n.endswith(".words") for n in tar.getnames())
    fresh = tmp_path_factory.mktemp("fresh")
    f = TestClient(_app(fresh))
    assert f.post("/backup", json={"dir": dest, "daily": False}).status_code == 200
    assert f.post("/backup/import", json={"name": keyed["name"]}).status_code == 200
    f = TestClient(_app(fresh))                                              # keys are read at start
    ctx = f.app.state.ctx
    assert ctx.player_state("Carla") == "key" and ctx.player_npub("Carla") == npub
    s = f.get("/identity/status", params={"player": "Carla"}).json()
    assert s["claimed"] and s["made_here"] and s["backed_up"] and not s["words_here"]
    assert f.post("/identity/backup", json={"player": "Carla"}).json()["code"] == "backed_up"
    r = f.post("/game/new", json={"mode": "count_up", "player": "Carla"})
    assert r.status_code == 200 and ctx.play_npub("Carla") == npub          # it plays as that ID


def test_at_start_a_backed_up_ids_words_are_removed_again(board):
    """An older key backup restored the words file of an ID that is backed up since: the next start
    removes it (idempotent), and the key stays."""
    c, out = board
    words = identity.load_words(str(out), "Carla")
    assert words is not None
    t = _token(c)
    screen = _show_screen(c, t)
    c.post("/identity/backup/done", json={"player": "Carla", "token": t, "screen": screen})
    identity.save_words(str(out), "Carla", words)                           # as an old archive would
    again = TestClient(_app(out))
    assert not os.path.exists(identity.words_path(str(out), "Carla"))
    assert identity.load(str(out), "Carla") is not None
    assert "identity_words_removed" in _elog_text(again)
    TestClient(_app(out))                                                    # nothing left to do
