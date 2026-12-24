"""Pass games stay off Global until a pass is checked.

A guest's or a household member's highscores and darts are tagged `noglobal`, as a name-only
player's are: central keeps them off the Global lists until it checks passes. The upload still
names the player by their npub and carries their signed pass (`player_pass`), so nothing is lost for
the day central counts them; Board and Group lists keep them now.
"""
import pytest

from trainer import identity
from trainer.stats.store import StatsStore
from trainer.tests.test_guest_endpoints import _parent
from trainer.tests.test_guest_roster import guest
from trainer.tests.test_backup_forward import (
    CONSENT, GRANT_A, _db_bytes, _dump, _manifest, _record, _tar_name, _write_tar,
)
from trainer.tests.test_household import _member
from trainer.tests.test_play_time_uploads import RIG, _board, _hs, _real, _sent

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")


def test_a_guests_run_stays_off_global_and_keeps_its_pass(tmp_path):
    c, sub, client = _real(tmp_path)
    assert guest(c, name="Jöhn").status_code == 200
    c.post("/game/new", json={"mode": "count_up", "player": "Jöhn", "config": {}})
    c.app.state.ctx.post_board(_hs("Jöhn"))
    sub.flush()
    (hs,) = _sent(client, "highscore")
    assert "noglobal" in hs["tags"] and "board:%s" % RIG in hs["tags"]
    assert hs["player_npub"] == _parent().npub and hs["player_pass"]["kind"] == 31210


def test_a_guests_darts_say_noglobal_and_keep_their_npub(tmp_path):
    c = _board(tmp_path)
    assert guest(c, name="Jöhn").status_code == 200
    c.post("/game/new", json={"mode": "count_up", "player": "Jöhn", "config": {}})
    c.post("/throw", json={"confirmed_mm": {"x": 0.0, "y": 100.0}})
    st = StatsStore(str(tmp_path))
    t = st.throws(st.games()[-1]["run_id"])[-1]
    assert t["context"].get("noglobal") is True and t["context"]["thrower_npub"] == _parent().npub


def test_a_household_members_run_stays_off_global(tmp_path):
    c, sub, client = _real(tmp_path)
    assert c.post("/identity/new", json={"player": "Alex"}).status_code == 200
    _member(c)
    c.post("/game/new", json={"mode": "count_up", "player": "Bea", "config": {}})
    c.app.state.ctx.post_board(_hs("Bea"))
    sub.flush()
    hs = [h for h in _sent(client, "highscore") if h["player"] == "Bea"]
    assert hs and "noglobal" in hs[0]["tags"] and hs[0]["player_pass"]["kind"] == 31210


def test_a_restored_consent_members_run_stays_off_global(tmp_path):
    """A consent-content pass restored from a backup plays off Global, as a household member does."""
    c, sub, client = _real(tmp_path)
    dest = tmp_path / "backups"
    dest.mkdir()
    ctx = c.app.state.ctx
    rec = _record(grant=GRANT_A, content=CONSENT, rig=ctx.rig_id, name="Bea")
    path = dest / _tar_name(74)
    _write_tar(path, [
        ("file", "stats.db", _db_bytes(tmp_path, "off")),
        ("file", "manifest.json", _manifest()),
        ("file", "household/%s.json" % GRANT_A, _dump(rec)),
    ])
    assert c.post("/backup", json={"dir": str(dest), "daily": False}).status_code == 200
    brought = c.post("/backup/import", json={"name": path.name})
    assert brought.status_code == 200, brought.text
    started = c.post("/game/new", json={"mode": "count_up", "player": "Bea", "config": {}})
    assert started.status_code == 200, started.text
    c.app.state.ctx.post_board(_hs("Bea"))
    sub.flush()
    hs = [h for h in _sent(client, "highscore") if h["player"] == "Bea"]
    assert hs and "noglobal" in hs[0]["tags"] and hs[0]["player_pass"]["kind"] == 31210


def test_a_key_holders_run_still_reaches_global(tmp_path):
    c, sub, client = _real(tmp_path)
    c.post("/identity/new", json={"player": "Ann"})
    c.post("/game/new", json={"mode": "count_up", "player": "Ann", "config": {}})
    c.app.state.ctx.post_board(_hs("Ann"))
    sub.flush()
    (hs,) = _sent(client, "highscore")
    assert "noglobal" not in hs["tags"]


def test_a_board_made_ids_run_reaches_global_like_any_key(tmp_path):
    c, sub, client = _real(tmp_path)
    c.post("/roster", json={"player": "Carla"})
    c.post("/game/new", json={"mode": "count_up", "player": "Carla", "config": {}})
    c.app.state.ctx.post_board(_hs("Carla"))
    sub.flush()
    hs = _sent(client, "highscore")[-1]
    assert hs["player_npub"].startswith("npub1") and "noglobal" not in hs["tags"]
