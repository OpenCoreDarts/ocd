"""rig-id is unique-by-default (machine UUID) so every rig is cleanly attributable in the central dataset."""
import hashlib
import hmac

from trainer.__main__ import _resolve_rig_id


def _keyed(mid: str) -> str:
    digest = hmac.new(b"open-core-darts/rig-id", mid.encode("utf-8"), hashlib.sha256).hexdigest()
    return "rig-" + digest[:12]


def test_explicit_name_wins():
    assert _resolve_rig_id("alice-livingroom") == "alice-livingroom"


def test_auto_derives_unique_and_stable(tmp_path):
    a = _resolve_rig_id("auto", str(tmp_path))
    b = _resolve_rig_id("", str(tmp_path))
    assert a.startswith("rig-") and len(a) > 4
    assert a == b                       # stable: same machine-id (or same persisted uuid)


def test_retires_shared_defaults(tmp_path):
    assert _resolve_rig_id("autodarts-pi", str(tmp_path)).startswith("rig-")
    assert _resolve_rig_id("rig", str(tmp_path)).startswith("rig-")


# The fallback path (no machine-id): a uuid persisted in out-dir. Pointing machine_id_path at a
# file that does not exist makes these run the same on any host.

def test_no_machine_id_persists_and_reuses_the_uuid(tmp_path):
    out = tmp_path / "out"
    a = _resolve_rig_id("auto", str(out), machine_id_path=str(tmp_path / "nope"))
    assert (out / ".rig-id").read_text() == a
    assert _resolve_rig_id("auto", str(out), machine_id_path=str(tmp_path / "nope")) == a


def test_an_empty_machine_id_falls_through(tmp_path):
    mid = tmp_path / "machine-id"
    mid.write_text("\n")
    a = _resolve_rig_id("auto", str(tmp_path), machine_id_path=str(mid))
    assert a.startswith("rig-") and len(a) > 4


def test_an_empty_rig_id_file_is_treated_as_missing(tmp_path):
    """It used to be returned verbatim: rig_id "" for every upload."""
    (tmp_path / ".rig-id").write_text("  \n")
    a = _resolve_rig_id("auto", str(tmp_path), machine_id_path=str(tmp_path / "nope"))
    assert a.startswith("rig-") and len(a) > 4
    assert (tmp_path / ".rig-id").read_text() == a          # and the minted id is now persisted
    assert _resolve_rig_id("auto", str(tmp_path), machine_id_path=str(tmp_path / "nope")) == a


def test_a_new_rig_derives_a_keyed_hash_of_the_machine_id(tmp_path):
    mid = tmp_path / "machine-id"
    raw = "7d7d7d7d7d7d00000000000000000000"
    mid.write_text(raw + "\n")
    got = _resolve_rig_id("auto", str(tmp_path), machine_id_path=str(mid))
    assert got == _keyed(raw)
    assert got != "rig-" + raw[:12]
    assert (tmp_path / ".rig-id").read_text().strip() == got
    assert _resolve_rig_id("auto", str(tmp_path), machine_id_path=str(mid)) == got


def test_a_stored_rig_id_is_kept_unchanged(tmp_path):
    mid = tmp_path / "machine-id"
    mid.write_text("7d7d7d7d7d7d00000000000000000000\n")
    (tmp_path / ".rig-id").write_text("rig-0123456789ab\n")
    assert _resolve_rig_id("auto", str(tmp_path), machine_id_path=str(mid)) == "rig-0123456789ab"


def test_an_existing_board_keeps_the_id_its_token_is_bound_to(tmp_path):
    """A board that already ran derived rig-<machine-id[:12]>. Changing that id
    would 403 every upload. Keep it, and store it so the next start does not re-derive."""
    mid = tmp_path / "machine-id"
    raw = "7d7d7d7d7d7d00000000000000000000"
    mid.write_text(raw + "\n")
    (tmp_path / "stats.db").write_bytes(b"")
    got = _resolve_rig_id("auto", str(tmp_path), machine_id_path=str(mid))
    assert got == "rig-" + raw[:12]
    assert (tmp_path / ".rig-id").read_text().strip() == got


def test_a_persist_failure_is_loud(tmp_path, capsys):
    """Silently minting a new id every boot makes an enrolled rig's uploads 403 with no sign."""
    blocker = tmp_path / "out"
    blocker.write_text("a file where the out-dir should be")
    a = _resolve_rig_id("auto", str(blocker), machine_id_path=str(tmp_path / "nope"))
    assert a.startswith("rig-")
    out = capsys.readouterr().out
    assert "could not save the new rig id" in out and a in out
    assert "CHANGE" in out and "403" in out
