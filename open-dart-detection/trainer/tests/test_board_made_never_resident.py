"""A board-made ID never makes its player a resident, backed up or not.

The board made the key itself when the player was added; nobody chose to give this board permanent
permission to act for them. So it approves nothing — not before the 12 words are written down, and not
after: backing up changes where the words are, not who lives here.
"""
import pytest
from fastapi.testclient import TestClient

from trainer import identity
from trainer.server import create_app
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity import other_words
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

WORDS = ("abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon "
         "abandon about")


@pytest.fixture
def board(tmp_path):
    c = TestClient(create_app(str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1", submitter=_ClaimSub(),
                              telemetry_start=False, rig_id="seat-n1"))
    return c, tmp_path


def test_a_backed_up_board_made_id_is_still_not_a_resident(board):
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    ctx = c.app.state.ctx
    npub = _npub_of(str(out), "Carla")
    ctx.bindings.mark_backed_up(npub)
    assert ctx.bindings.backed_up(npub)
    assert ctx.residents() == []
    s = c.get("/identity/status", params={"player": "Carla"}).json()
    assert s["backed_up"] is True and s["resident"] is False
    # a board with only board-made IDs is still a board nobody lives at: the 12 words go on directly
    r = c.post("/identity/import", json={"player": "Alex", "words": WORDS})
    assert r.status_code == 200, r.text
    assert [x["name"].lower() for x in ctx.residents()] == ["alex"]


def test_a_backed_up_board_made_id_cannot_approve_or_free(board):
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    ctx = c.app.state.ctx
    carla = _npub_of(str(out), "Carla")
    ctx.bindings.mark_backed_up(carla)
    c.post("/identity/import", json={"player": "Alex", "words": WORDS})   # a resident now
    c.post("/identity/forget", json={"player": "Alex"})                   # ... and gone: nobody lives here
    c.post("/identity/import", json={"player": "Ida", "words": other_words()})
    c.post("/roster", json={"player": "Dan"})
    dan = _npub_of(str(out), "Dan")
    c.post("/identity/forget", json={"player": "Dan"})
    assert ctx.player_state("Dan") == "closed"
    r = c.post("/identity/free", json={"player": "Dan", "approver": carla})
    assert r.status_code == 403 and r.json()["code"] == "not_a_resident"
    assert ctx.bindings.npub_of("Dan") == dan


def test_owning_the_board_makes_nobody_a_resident(board):
    """A board-made ID claimed as the owner is still not a resident (ownership is its own
    record, admins.json), and a second board-made key is never an admin by itself."""
    c, out = board
    c.post("/roster", json={"player": "Carla"})
    ctx = c.app.state.ctx
    carla = _npub_of(str(out), "Carla")
    r = c.post("/api/admin/v1/claim", json={"npub": carla})
    assert r.status_code == 200, r.text
    assert ctx.admins.owner()["npub"] == carla
    assert ctx.residents() == []
    c.post("/roster", json={"player": "Dan"})
    assert not ctx.admins.is_admin(_npub_of(str(out), "Dan"))
    assert [a["npub"] for a in ctx.admins.admins()] == [carla]
