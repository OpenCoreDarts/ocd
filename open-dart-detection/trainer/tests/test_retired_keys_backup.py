"""Retired keys travel in the opt-in key backup, and stay retired.

A board-made key the same person replaced with their own ID ("Same person", or their own 12 words for
that name) is set aside in identities/retired/, never deleted. It is a secret like any key: it goes into
the opt-in key backup (`-keys.tar`, plain or sealed), comes back into identities/retired/ on a restore,
and never into the plain or daily backup. A restored retired key is never bound, proven or counted as a
player's key: it stays retired. ("Free this name" takes a name whose key is NOT on the board, so it sets
no key aside; only the same-person routes fill identities/retired/.)
"""
import os
import stat
import tarfile
from datetime import datetime, timedelta, timezone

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


def _retired_dir(out):
    return os.path.join(str(out), "identities", "retired")


@pytest.fixture
def board(tmp_path):
    """Carla's board-made key, set aside by her own 12 words typed for her name."""
    c = TestClient(_app(tmp_path))
    c.post("/roster", json={"player": "Carla"})
    old = _npub_of(str(tmp_path), "Carla")
    r = c.post("/identity/import", json={"player": "Carla", "words": WORDS})
    assert r.status_code == 200, r.text
    files = sorted(os.listdir(_retired_dir(tmp_path)))
    assert [f.rsplit(".", 1)[1] for f in files] == ["nsec", "words"]
    return c, tmp_path, old, files


def test_the_key_backup_carries_the_retired_keys_and_the_plain_one_does_not(board, tmp_path_factory):
    c, out, _old, files = board
    dest = str(tmp_path_factory.mktemp("bk"))
    plain = backup.export_archive(str(out), dest)
    with tarfile.open(os.path.join(dest, plain["name"])) as t:
        assert not any("identities" in n or n.endswith((".nsec", ".words")) for n in t.getnames())
    keyed = backup.export_archive(
        str(out), dest, keys_rig_id=RIG,
        now=datetime.now(timezone.utc) + timedelta(seconds=61))
    with tarfile.open(os.path.join(dest, keyed["name"])) as t:
        names = t.getnames()
    for f in files:
        assert "keys/identities/retired/%s" % f in names
    assert keyed["keys"]["players"] == 1               # Carla's own key; a retired one is nobody's


def _round_trip(out, tmp_path_factory, password=""):
    dest = str(tmp_path_factory.mktemp("bk"))
    c = TestClient(_app(out))
    assert c.post("/backup", json={"dir": dest, "daily": False}).status_code == 200
    body = {"keys": True}
    if password:
        body["password"] = password
    arc = c.post("/backup/export", json=body)
    assert arc.status_code == 200, arc.text
    fresh = tmp_path_factory.mktemp("fresh")
    f = TestClient(_app(fresh))
    assert f.post("/backup", json={"dir": dest, "daily": False}).status_code == 200
    imp = {"name": arc.json()["name"]}
    if password:
        imp["password"] = password
    r = f.post("/backup/import", json=imp)
    assert r.status_code == 200, r.text
    assert r.json()["keys"]["players"] == 1
    return TestClient(_app(fresh)), fresh            # keys are read at start: a restart


@pytest.mark.parametrize("password", ["", "correct horse"])
def test_a_key_restore_brings_the_retired_keys_back_and_they_stay_retired(board, tmp_path_factory, password):
    c, out, old, files = board
    f, fresh = _round_trip(out, tmp_path_factory, password)
    for name in files:
        p = os.path.join(_retired_dir(fresh), name)
        assert open(p).read() == open(os.path.join(_retired_dir(out), name)).read()
        assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    ctx = f.app.state.ctx
    mine = identity.from_mnemonic(WORDS).npub
    assert ctx.player_npub("Carla") == mine and ctx.bindings.npub_of("Carla") == mine
    # the retired key is nobody's: not bound, not a key file the board proves, not a resident
    assert ctx.bindings.name_of(old) is None and ctx.bindings.is_retired("Carla", old)
    assert all(os.path.dirname(p) == os.path.join(str(fresh), "identities")
               for p in identity.key_files(str(fresh)))
    assert old not in [getattr(identity.load_file(p), "npub", None) for p in identity.key_files(str(fresh))]
    assert old not in [r["npub"] for r in ctx.residents()]


def test_a_restore_keeps_retired_keys_the_archive_does_not_have(board, tmp_path_factory):
    c, out, _old, files = board
    dest = str(tmp_path_factory.mktemp("bk"))
    c.post("/backup", json={"dir": dest, "daily": False})
    arc = c.post("/backup/export", json={"keys": True}).json()["name"]
    # later another key is set aside on this board, after the archive was written
    extra = os.path.join(_retired_dir(out), "cora-123.nsec")
    with open(extra, "w") as fh:
        held = identity.load(str(out), "Carla")
        assert held is not None
        fh.write(held.nsec)
    assert c.post("/backup/import", json={"name": arc}).status_code == 200
    assert os.path.isfile(extra)                       # never dropped by a restore
    assert set(files) <= set(os.listdir(_retired_dir(out)))
