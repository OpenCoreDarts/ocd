"""A daily backup is a copy of stats.db, so a signed event survives export and import."""
import json

import pytest

from trainer import backup
from trainer.ocd_verify import event_id, set_schnorr_verifier
from trainer.stats.store import StatsStore

PK = "ab" * 32
SIG = "ef" * 64
GID = "r-" + "56" * 12


@pytest.fixture(autouse=True)
def _hook():
    set_schnorr_verifier(lambda _pk, _msg, sig: sig == SIG)
    yield
    set_schnorr_verifier(None)


def _evt() -> dict:
    content = json.dumps({"rules": "ocd-unpinned-0", "v": 1}, sort_keys=True,
                         separators=(",", ":"))
    evt: dict = {
        "pubkey": PK, "created_at": 1700000001, "kind": 1701,
        "tags": [["run", GID], ["m", "cricket"]], "content": content,
        "sig": SIG, "id": "",
    }
    evt["id"] = event_id(evt)
    return evt


def test_export_import_round_trips_a_signed_event(tmp_path) -> None:
    out = tmp_path / "data"
    dest = tmp_path / "backups"
    out.mkdir()
    dest.mkdir()
    store = StatsStore(str(out))
    try:
        store.new_game("pub-pi-session-1", "x01", {}, "ann", "rig", 1.0)
        evt = _evt()
        assert store.add_signed_event(evt, received_ts=3.0) is True
        info = backup.export_archive(str(out), str(dest))
        store.new_game("r-" + "99" * 12, "x01", {}, "bea", "rig", 2.0)
        later = dict(evt)
        later["created_at"] = 1700000099
        later["id"] = event_id(later)
        assert store.add_signed_event(later, received_ts=4.0) is True
        backup.import_archive(str(out), str(dest), info["name"], store)
        ids = [e["id"] for e in store.signed_events_for_gid(GID)]
        assert ids == [evt["id"]]
        games = [g["run_id"] for g in store.games()]
        assert games == ["pub-pi-session-1"]
    finally:
        store.close()
