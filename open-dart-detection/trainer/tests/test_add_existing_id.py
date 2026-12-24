"""Players → Type my 12 words (one step).

A player whose ID already exists (their 12 words) puts it on the board from Players in one step: the
board binds the typed words to the typed name and makes NO board-made key first. Before this, the only
way was Add (which mints a board-made ID) → Back up ID → More → Use a different ID — a throwaway
key set aside on every second board at home.

The route is today's `/identity/import` for a name with no row yet; every refusal is today's: a name
bound to another ID, wrong words, a resident's tap where someone lives. The one addition: a name the
roster would drop (under 3 letters, "player") is refused instead of leaving a key with no row.
"""
import os

import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.server import create_app
from trainer.tests.test_guest_roster import _Sub
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

WORDS = ("abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon "
         "abandon about")



def _npub(out, name) -> str:
    ident = identity.load(str(out), name)
    assert ident is not None, name
    return ident.npub

def _app(tmp_path):
    return create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=_Sub(),
                      telemetry_start=False, rig_id="seat-n1")


@pytest.fixture
def board(tmp_path):
    return TestClient(_app(tmp_path)), tmp_path


def _retired(out) -> list:
    d = os.path.join(str(out), "identities", "retired")
    return sorted(os.listdir(d)) if os.path.isdir(d) else []


def _names(c) -> list:
    return [p["name"] for p in c.get("/roster").json()["players"]]


def test_the_words_go_on_under_the_typed_name_and_no_key_is_made_first(board):
    c, out = board
    r = c.post("/identity/import", json={"player": "Ilse", "words": WORDS})
    assert r.status_code == 200, r.text
    assert r.json()["player"] == "Ilse"
    assert _npub(out, "Ilse") == identity.from_mnemonic(WORDS).npub
    assert identity.load_words(str(out), "Ilse") is None                # no board-made words, ever
    assert not os.path.exists(identity.words_path(str(out), "Ilse"))
    assert _retired(out) == []                                          # no throwaway key set aside
    st = c.get("/identity/status?player=Ilse").json()
    assert st["claimed"] is True and not st.get("made_here")
    assert "Ilse" in _names(c)                                          # the row comes with the key


def test_the_old_way_left_a_throwaway_key_the_new_one_leaves_none(board):
    """The control: Add first (mints), then the words — the board-made key is set aside."""
    c, out = board
    c.post("/roster", json={"player": "Olaf"})
    assert identity.load_words(str(out), "Olaf") is not None            # Add made a key and its words
    assert c.post("/identity/import", json={"player": "Olaf", "words": WORDS}).status_code == 200
    assert _retired(out) != []                                          # ...which is now set aside


def test_where_someone_lives_a_resident_taps_first_and_nothing_is_made_meanwhile(board):
    c, out = board
    words, _ = identity.generate()
    assert c.post("/identity/import", json={"player": "Alex", "words": WORDS}).status_code == 200
    r = c.post("/identity/import", json={"player": "Marge", "words": words})
    assert r.status_code == 409 and r.json()["code"] == "resident_approval"
    assert identity.load(str(out), "Marge") is None                     # parked: no key, no row
    assert "Marge" not in _names(c)
    alex = identity.from_mnemonic(WORDS).npub
    ok = c.post("/identity/approve", json={"pending_id": r.json()["pending_id"], "approver": alex})
    assert ok.status_code == 200, ok.text
    assert _npub(out, "Marge") == identity.from_mnemonic(words).npub
    assert identity.load_words(str(out), "Marge") is None
    assert "Marge" in _names(c)


def test_a_name_bound_to_another_id_is_refused_as_today(board):
    c, out = board
    assert c.post("/identity/import", json={"player": "Bart", "words": WORDS}).status_code == 200
    words, _ = identity.generate()
    r = c.post("/identity/import", json={"player": "Bart", "words": words})
    assert r.status_code == 409 and r.json()["code"] == "name_bound"
    assert r.json()["detail"] == "This name belongs to another Player ID on this board."
    assert _npub(out, "Bart") == identity.from_mnemonic(WORDS).npub


def test_words_of_an_id_already_here_go_to_its_own_name(board):
    """A typed new name with words the board knows: the ID's bound name, no row for the typed one."""
    c, out = board
    assert c.post("/identity/import", json={"player": "Lisa", "words": WORDS}).status_code == 200
    r = c.post("/identity/import", json={"player": "Lizzy", "words": WORDS})
    assert r.status_code == 200 and r.json()["player"] == "Lisa"
    assert identity.load(str(out), "Lizzy") is None
    assert "lizzy" not in _names(c)


def test_wrong_words_are_refused_and_leave_nothing(board):
    c, out = board
    r = c.post("/identity/import", json={"player": "Moe", "words": "not twelve real words"})
    assert r.status_code == 409 and r.json()["detail"] == "invalid player ID words"
    assert identity.load(str(out), "Moe") is None and "moe" not in _names(c)


@pytest.mark.parametrize("name", ["ab", "player", "  "])
def test_a_name_the_roster_would_drop_gets_no_key(board, name):
    c, out = board
    r = c.post("/identity/import", json={"player": name, "words": WORDS})
    assert r.status_code == 422 and r.json()["code"] == "bad_name", r.text
    assert r.json()["detail"] == 'names need 3+ letters ("player" is reserved)'
    assert not os.path.isdir(os.path.join(str(out), "identities"))
