"""players.json eviction and privacy: a row whose Stats or Global switch is
off is never evicted and never dropped by Remove — a privacy switch must not turn itself back on. Then
rows without an npub go first, then guests not seen for 90 days, then the oldest; the cap is 200."""
import json
import time

from trainer import roster as roster_mod
from trainer.roster import Roster

DAY = 86400.0


def _names(r: Roster) -> set:
    return {row["name"] for row in json.loads(open(r.path).read())}


def _said(r, name):
    """What this player answered about Global."""
    return (r.global_answer(name) or {}).get("ok")


def test_the_cap_is_200(tmp_path):
    assert roster_mod._KEEP == 200
    r = Roster(str(tmp_path))
    for i in range(205):
        r.remember("player%03d" % i, npub="npub1x%03d" % i, ts=1000.0 + i)
    assert len(_names(r)) == 200
    assert "player000" not in _names(r) and "player204" in _names(r)


def test_a_row_with_a_privacy_switch_off_is_never_evicted(tmp_path):
    r = Roster(str(tmp_path))
    r.remember("quiet", npub="npub1quiet", ts=1.0)
    r.set_stats("quiet", False)
    r.remember("hidden", npub="npub1hidden", ts=2.0)
    r.set_global("hidden", False)
    # the switches stamp no time: both rows stay the oldest
    for row in r._rows:
        row["last_seen"] = 1.0
    for i in range(300):
        r.remember("player%03d" % i, npub="npub1x%03d" % i, ts=1000.0 + i)
    names = _names(r)
    assert "quiet" in names and "hidden" in names
    assert not r.records_stats("quiet") and _said(r, "hidden") is False


def test_rows_without_an_npub_go_first_then_old_guests_then_the_oldest(tmp_path):
    now = time.time()
    r = Roster(str(tmp_path))
    for i in range(198):
        r.remember("keyed%03d" % i, npub="npub1k%03d" % i, ts=now - 10 * DAY + i)
    # an old row WITH an npub, older than everything else
    r.remember("ancient", npub="npub1ancient", ts=now - 400 * DAY)
    r.remember("noid", ts=now)                       # newest of all, but no npub
    assert len(_names(r)) == 200
    r.remember("newcomer", npub="npub1new", ts=now)
    names = _names(r)
    assert "noid" not in names, "a row without an npub goes first, however recent"
    assert "ancient" in names
    # a guest unseen for 90 days goes before the oldest keyed row
    r._rows = [row for row in r._rows if row["name"] != "keyed000"]
    r._rows.append({"name": "oldguest", "npub": "npub1g", "guest": True, "last_seen": now - 91 * DAY})
    r.remember("another", npub="npub1another", ts=now)
    names = _names(r)
    assert "oldguest" not in names and "ancient" in names
    # nothing left but keyed rows: the oldest goes
    r.remember("third", npub="npub1third", ts=now)
    assert "ancient" not in _names(r)


def test_remove_keeps_a_privacy_row_but_hides_it(tmp_path):
    r = Roster(str(tmp_path))
    r.remember("quiet", npub="npub1quiet")
    r.set_global("quiet", False)
    r.remember("plain", npub="npub1plain")
    assert r.remove("quiet") is True
    assert r.remove("plain") is True
    assert "plain" not in _names(r)
    assert "quiet" in _names(r), "the switch must not turn itself back on"
    assert _said(r, "quiet") is False
    assert all(row["name"] != "quiet" for row in r.listed(50)), "a removed row is not offered"
    assert not r.is_local("quiet")
    # the name comes back: the row is offered again, its switch still off
    r.remember("quiet", npub="npub1quiet")
    assert any(row["name"] == "quiet" for row in r.listed(50))
    assert _said(r, "quiet") is False


def test_the_roster_route_hides_a_removed_privacy_row(tmp_path):
    import numpy as np
    from fastapi.testclient import TestClient

    from trainer.server import create_app
    f = np.zeros((720, 1280, 3), np.uint8)
    cl = TestClient(create_app(str(tmp_path), capture_fn=lambda: {0: f, 1: f.copy(), 2: f.copy()},
                               ts_fn=lambda: "1"))
    cl.post("/roster", json={"player": "Quiet"})
    cl.post("/roster/stats", json={"player": "Quiet", "enabled": False})
    assert cl.post("/roster/remove", json={"player": "Quiet"}).json()["removed"] is True
    assert all(p["name"] != "quiet" for p in cl.get("/roster").json()["players"])
    rows = json.loads((tmp_path / "players.json").read_text())
    assert next(r for r in rows if r["name"] == "quiet")["no_stats"] is True
