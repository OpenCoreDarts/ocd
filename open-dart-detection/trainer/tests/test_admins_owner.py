"""Who owns the board.

At the first start of v1 the board writes admins.json once: the owner is the resident whose npub is
earliest (the minimum `since` over every name of that npub in bindings.json; ties to the lower npub),
or nobody. While there is no owner, the first Player ID added through Players is the owner at once.
Never a name minted at game start. The rule never runs again."""
import json
import os

import pytest
from fastapi.testclient import TestClient

from trainer import admins as adm
from trainer import identity
from trainer.server import create_app
from trainer.tests.test_every_player_an_id import _ClaimSub, _npub_of
from trainer.tests.test_identity_endpoints import _frames

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

WORDS = ("abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon "
         "abandon about")


def _app(out):
    return create_app(str(out), capture_fn=_frames, ts_fn=lambda: "1", submitter=_ClaimSub(),
                      telemetry_start=False, rig_id="seat-n1")


def _file(out):
    return json.loads((out / "admins.json").read_text())


def _approve(c, r):
    if r.status_code == 409 and r.json().get("code") == "resident_approval":
        b = r.json()
        r = c.post("/identity/approve", json={"pending_id": b["pending_id"], "approver": b["residents"][0]["npub"]})
    assert r.status_code == 200, r.text
    return r


def _pre_v1(out, names):
    """A board as v1 finds it: these players hold key files, and no admins.json exists yet."""
    c = TestClient(_app(out))
    for n in names:
        _approve(c, c.post("/identity/new", json={"player": n}))
    os.unlink(out / "admins.json")
    return c


def _restamp(out, stamps):
    """bindings.json `since` per normalised name (as a key file's mtime would set it)."""
    p = out / "bindings.json"
    b = json.loads(p.read_text())
    for k, t in stamps.items():
        b["names"][k]["since"] = t
    p.write_text(json.dumps(b))


def test_a_fresh_board_has_no_owner_and_says_so_in_the_file(tmp_path):
    TestClient(_app(tmp_path))
    f = _file(tmp_path)
    assert f["owner"] is None and f["admins"] == []


def test_a_board_that_updates_picks_the_earliest_resident(tmp_path):
    _pre_v1(tmp_path, ["alpha", "bravo"])
    _restamp(tmp_path, {"alpha": 2000.0, "bravo": 1000.0})
    c = TestClient(_app(tmp_path))
    f = _file(tmp_path)
    assert f["owner"]["npub"] == _npub_of(tmp_path, "bravo")
    assert f["owner"]["how"] == "update"
    assert [a["npub"] for a in f["admins"]] == [_npub_of(tmp_path, "bravo")]
    assert c.app.state.ctx.admins.admins()[0]["name"] == "bravo"


def test_an_old_name_keeps_its_older_stamp(tmp_path):
    c = _pre_v1(tmp_path, ["alpha", "bravo"])
    r = c.post("/identity/rename", json={"player": "bravo", "new_name": "charlie"})
    assert r.status_code == 200, r.text
    _restamp(tmp_path, {"alpha": 2000.0, "bravo": 500.0, "charlie": 3000.0})
    TestClient(_app(tmp_path))
    assert _file(tmp_path)["owner"]["npub"] == _npub_of(tmp_path, "charlie")


def test_a_tie_goes_to_the_lower_npub(tmp_path):
    _pre_v1(tmp_path, ["alpha", "bravo"])
    _restamp(tmp_path, {"alpha": 1000.0, "bravo": 1000.0})
    TestClient(_app(tmp_path))
    want = min(_npub_of(tmp_path, "alpha"), _npub_of(tmp_path, "bravo"))
    assert _file(tmp_path)["owner"]["npub"] == want


def test_board_made_ids_alone_give_no_owner(tmp_path):
    c = TestClient(_app(tmp_path))
    c.post("/roster", json={"player": "kiddo"})
    assert identity.load(str(tmp_path), "kiddo") is not None        # a board-made ID
    os.unlink(tmp_path / "admins.json")
    TestClient(_app(tmp_path))
    assert _file(tmp_path)["owner"] is None


def test_the_rule_does_not_run_again_at_the_next_start(tmp_path):
    c = TestClient(_app(tmp_path))
    c.post("/roster", json={"player": "kiddo"})                        # no owner from a game name
    assert _file(tmp_path)["owner"] is None
    # a key file arrives by hand (no route): the next start does not pick an owner from it
    identity.save(str(tmp_path), "alpha", identity.generate()[1])
    TestClient(_app(tmp_path))
    assert _file(tmp_path)["owner"] is None


def test_the_first_new_id_is_the_owner_at_once(tmp_path):
    c = TestClient(_app(tmp_path))
    r = c.post("/identity/new", json={"player": "tester"})
    assert r.status_code == 200, r.text
    f = _file(tmp_path)
    assert f["owner"]["npub"] == r.json()["npub"] and f["owner"]["how"] == "first_id"
    # the second one does not change it
    _approve(c, c.post("/identity/new", json={"player": "tester2"}))
    assert _file(tmp_path)["owner"]["npub"] == r.json()["npub"]


def test_a_board_that_played_games_then_adds_a_real_id(tmp_path):
    """Names typed for games get board-made IDs (never owners); the first real one is the owner."""
    c = TestClient(_app(tmp_path))
    for n in ("kiddo", "uncle"):
        c.post("/roster", json={"player": n})
    r = c.post("/game/new", json={"mode": "x01", "player": "aunty",
                                  "config": {"players": ["aunty", "kiddo"], "start": 301}})
    assert r.status_code == 200, r.text
    assert _file(tmp_path)["owner"] is None
    r = c.post("/identity/import", json={"player": "tester", "words": WORDS})
    assert r.status_code == 200, r.text
    f = _file(tmp_path)
    assert f["owner"]["npub"] == _npub_of(tmp_path, "tester") and f["owner"]["how"] == "first_id"


@pytest.mark.parametrize("route", ["import", "scan-text"])
def test_words_or_a_scanned_code_make_the_first_owner_too(tmp_path, route):
    c = TestClient(_app(tmp_path))
    body = {"player": "tester", "words": WORDS} if route == "import" else {"player": "tester", "text": WORDS}
    r = c.post("/identity/%s" % route, json=body)
    assert r.status_code == 200, r.text
    assert _file(tmp_path)["owner"]["npub"] == _npub_of(tmp_path, "tester")


def test_the_dry_run_names_the_pick_and_writes_nothing(tmp_path):
    c = _pre_v1(tmp_path, ["alpha", "bravo"])
    _restamp(tmp_path, {"alpha": 1000.0, "bravo": 2000.0})
    c.app.state.ctx.bindings.load()
    pick = adm.pick_owner(c.app.state.ctx)
    assert pick == (_npub_of(tmp_path, "alpha"), "alpha")
    assert not (tmp_path / "admins.json").exists()


def test_a_restore_onto_a_new_card_picks_the_owner_like_an_update(tmp_path):
    """The new card's first start found nobody; the restore brings the residents back."""
    c = TestClient(_app(tmp_path))
    assert _file(tmp_path)["owner"] is None
    identity.save(str(tmp_path), "alpha", identity.generate()[1])
    ctx = c.app.state.ctx
    ident = identity.load(str(tmp_path), "alpha")
    assert ident is not None
    ctx.bindings.bind("alpha", ident.npub, "key")
    adm.settle_after_restore(ctx)
    f = _file(tmp_path)
    assert f["owner"]["npub"] == _npub_of(tmp_path, "alpha") and f["owner"]["how"] == "update"


def test_a_restore_over_a_board_with_admins_leaves_them(tmp_path):
    c = TestClient(_app(tmp_path))
    r = c.post("/identity/new", json={"player": "tester"})
    before = (tmp_path / "admins.json").read_text()
    _approve(c, c.post("/identity/new", json={"player": "tester2"}))
    adm.settle_after_restore(c.app.state.ctx)
    assert (tmp_path / "admins.json").read_text() == before
    assert r.status_code == 200
