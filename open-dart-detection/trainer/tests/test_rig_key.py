"""The board key K: created once, domain-separated, and only in a keys backup."""
import io
import json
import os
import tarfile
from datetime import datetime, timedelta, timezone

import pytest

from trainer import backup, guest, identity, m13_send, rig_key
from trainer.backup import BackupError
from trainer.ocd_verify import check_event
from trainer.stats.store import StatsStore

_crypto = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

RIG = "seat-n1"
OTHER = "seat-n2"
_HOUSE = "household/" + "aa" * 16 + ".json"
_BIND_URL = "https://idx.example/v1/rigs/key"


def _mode(path) -> int:
    return os.stat(path).st_mode & 0o777


def _board(tmp_path, name="board"):
    out = tmp_path / name
    out.mkdir()
    store = StatsStore(str(out))
    store.new_game("B", "501", {}, "bea", RIG, 2.0)
    return out, store


def _db(tmp_path, run="A") -> bytes:
    src = tmp_path / ("src-" + run)
    src.mkdir()
    store = StatsStore(str(src))
    try:
        store.new_game(run, "501", {}, "ada", RIG, 1.0)
    finally:
        store.close()
    return (src / "stats.db").read_bytes()


def _manifest(rig_id: str) -> bytes:
    return json.dumps({
        "created_ts": "2026-12-14T00:00:00Z", "games": 1, "throws": 0, "version": 1,
        "rig_id": rig_id, "keys": "plain", "key_files": 1,
    }).encode()


def _tar(path, members: list[tuple[str, bytes]]) -> None:
    with tarfile.open(path, "w:") as tar:
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


def _keys_tar(tmp_path, rig_id: str, nsec: bytes, household: bytes | None = None) -> tuple[object, str]:
    dest = tmp_path / "backups"
    dest.mkdir(exist_ok=True)
    name = "trainer-backup-20261214-000001-keys.tar"
    members = [
        ("stats.db", _db(tmp_path)),
        ("manifest.json", _manifest(rig_id)),
        ("keys/rig.nsec", nsec),
    ]
    if household is not None:
        members.append((_HOUSE, household))
    _tar(dest / name, members)
    return dest, name


def _secret(out) -> str:
    return (out / ".rig-key").read_text(encoding="utf-8").strip()


def _signed(store, key) -> None:
    """One real signature, so a later import can tell this key has been used."""
    evt = key.sign(1703, [["e", "ab" * 32], ["venue", RIG]], "", 1_700_000_000)
    assert store.add_signed_event(evt, received_ts=1.0) is True


@_crypto
def test_a_key_is_created_once_and_reused(tmp_path, capsys):
    first = rig_key.load_or_create(str(tmp_path))
    assert first is not None
    secret = _secret(tmp_path)
    assert secret.startswith("nsec1")
    assert len(first.pubkey) == 64 and first.pubkey == first.pubkey.lower()
    assert identity.from_nsec(secret).pubkey_xonly.hex() == first.pubkey
    logged = capsys.readouterr()
    assert "board key created" in logged.out
    assert secret not in logged.out and secret not in logged.err
    assert first.pubkey not in logged.out
    again = rig_key.load_or_create(str(tmp_path))
    assert again is not None and again.pubkey == first.pubkey
    assert _secret(tmp_path) == secret
    assert "board key" not in capsys.readouterr().out
    other = tmp_path / "other"
    other.mkdir()
    second = rig_key.load_or_create(str(other))
    assert second is not None and second.pubkey != first.pubkey


@_crypto
def test_the_key_file_is_created_at_0600(tmp_path):
    assert rig_key.load_or_create(str(tmp_path)) is not None
    assert _mode(tmp_path / ".rig-key") == 0o600


@_crypto
def test_an_existing_key_is_never_overwritten(tmp_path, capsys):
    ident = identity.generate()[1]
    path = tmp_path / ".rig-key"
    path.write_text(ident.nsec + "\n", encoding="utf-8")
    os.chmod(path, 0o640)
    before = path.read_bytes()
    mode = path.stat().st_mode
    loaded = rig_key.load_or_create(str(tmp_path))
    assert loaded is not None
    assert loaded.pubkey == ident.pubkey_xonly.hex()
    assert path.read_bytes() == before
    assert path.stat().st_mode == mode
    logged = capsys.readouterr()
    assert ident.nsec not in logged.out and ident.nsec not in logged.err


@_crypto
def test_a_damaged_key_file_is_refused_and_not_replaced(tmp_path, capsys):
    path = tmp_path / ".rig-key"
    bogus = "nsec1" + "q" * 58 + "\n"
    path.write_text(bogus, encoding="utf-8")
    os.chmod(path, 0o600)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="damaged"):
        rig_key.load_or_create(str(tmp_path))
    assert path.read_bytes() == before
    logged = capsys.readouterr()
    blob = logged.out + logged.err
    assert "damaged" in blob and "not replaced" in blob
    assert bogus.strip() not in blob
    assert blob.strip().count("\n") == 0


def test_missing_crypto_returns_none_and_writes_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(identity, "AVAILABLE", False)
    assert rig_key.load_or_create(str(tmp_path)) is None
    assert not (tmp_path / ".rig-key").exists()
    logged = capsys.readouterr()
    blob = logged.out + logged.err
    assert blob.strip().count("\n") == 0
    assert "crypto" in blob
    assert "nsec" not in blob


@_crypto
def test_the_key_is_not_in_logs_or_status(tmp_path, mk_client, capsys):
    key = rig_key.load_or_create(str(tmp_path))
    assert key is not None
    secret = _secret(tmp_path)
    capsys.readouterr()
    client = mk_client()
    status = client.get("/status")
    assert status.status_code == 200
    hello = client.get("/api/control/v1/hello")
    assert hello.status_code == 200
    # The public key is advertised. The secret is not, and /status stays free of both.
    assert hello.json()["rig_pk"] == key.pubkey and "k" not in hello.json()
    assert key.pubkey not in status.text and secret not in status.text
    opened = client.post("/guest/open")
    assert opened.status_code == 200, opened.text
    challenge = client.get("/api/guest/v1/challenge/%s" % opened.json()["nonce"])
    assert challenge.status_code == 200, challenge.text
    body = challenge.json()
    assert body["rig_pk"] == key.pubkey and "k" not in body
    assert ("k=" + key.pubkey) in opened.text
    shown = "\n".join((status.text, hello.text, opened.text, challenge.text))
    assert secret not in shown
    logged = capsys.readouterr()
    assert secret not in logged.out and secret not in logged.err
    assert key.pubkey not in logged.out
    for path in tmp_path.rglob("*"):
        if not path.is_file() or path.name == ".rig-key":
            continue
        blob = path.read_bytes()
        assert secret.encode() not in blob
        # The advertise record is the public key plus the time. It is not a secret.
        if path.name == ".rig-key-advertised":
            continue
        assert key.pubkey.encode() not in blob


@_crypto
@pytest.mark.parametrize("kind", [1701, 1706, 1703, 1716])
def test_sign_accepts_a_board_event_and_it_verifies(tmp_path, kind):
    key = rig_key.load_or_create(str(tmp_path))
    assert key is not None
    tags = [["venue", RIG], ["n", "Jöhn"]]
    evt = key.sign(kind, tags, "Jöhn", 1_700_000_000)
    checked = check_event(evt)
    assert checked["kind"] == kind
    assert checked["pubkey"] == key.pubkey
    assert checked["content"] == "Jöhn"
    assert checked["tags"] == tags
    assert set(evt) == {"id", "pubkey", "created_at", "kind", "tags", "content", "sig"}


@_crypto
def test_sign_accepts_the_key_binding_proof(tmp_path):
    key = rig_key.load_or_create(str(tmp_path))
    assert key is not None
    tags = [["u", _BIND_URL], ["method", "POST"], ["rig", RIG]]
    evt = key.sign(27235, tags, "", 1_700_000_000)
    checked = check_event(evt)
    assert checked["kind"] == 27235
    assert checked["pubkey"] == key.pubkey
    assert checked["tags"] == tags


@_crypto
@pytest.mark.parametrize("kind,tags", [
    (31210, []),
    (1, []),
    (1707, []),
    (27235, [["u", "https://idx.example/v1/other"], ["method", "POST"], ["rig", RIG]]),
    (27235, [["u", "https://idx.example/v1/rigs/key"], ["method", "GET"], ["rig", RIG]]),
    (27235, [["u", _BIND_URL], ["method", "POST"]]),
    (27235, [["u", _BIND_URL], ["method", "POST"], ["rig", RIG], ["x", "1"]]),
    (27235, [["method", "POST"], ["u", _BIND_URL], ["rig", RIG]]),
    (27235, [["u", _BIND_URL], ["method", "POST"], ["rig", ""]]),
    (27235, [["u", _BIND_URL + "?x=1"], ["method", "POST"], ["rig", RIG]]),
    (27235, [["u", _BIND_URL + "/"], ["method", "POST"], ["rig", RIG]]),
])
def test_sign_refuses_every_other_shape(tmp_path, kind, tags):
    key = rig_key.load_or_create(str(tmp_path))
    assert key is not None
    with pytest.raises(ValueError, match="will not sign"):
        key.sign(kind, tags, "", 1_700_000_000)


@_crypto
def test_sign_is_the_only_signing_method():
    assert {n for n in dir(rig_key.RigKey) if not n.startswith("_")} == {"pubkey", "sign"}


@_crypto
def test_a_keys_export_holds_the_rig_key_and_a_daily_export_does_not(tmp_path):
    out, store = _board(tmp_path)
    dest = tmp_path / "backups"
    dest.mkdir()
    key = rig_key.load_or_create(str(out))
    assert key is not None
    secret = (out / ".rig-key").read_bytes()
    try:
        daily = backup.export_archive(str(out), str(dest))
        keys = backup.export_archive(
            str(out), str(dest), keys_rig_id=RIG,
            now=datetime.now(timezone.utc) + timedelta(seconds=61))
    finally:
        store.close()
    with tarfile.open(dest / daily["name"]) as tar:
        names = tar.getnames()
    assert "keys/rig.nsec" not in names and ".rig-key" not in names
    assert secret not in (dest / daily["name"]).read_bytes()
    with tarfile.open(dest / keys["name"]) as tar:
        member = tar.extractfile("keys/rig.nsec")
        assert member is not None
        assert member.read() == secret
    assert keys["name"].endswith("-keys.tar")


@_crypto
def test_advertise_records_the_pubkey_and_the_time_once(tmp_path):
    shown = rig_key.advertise(str(tmp_path))
    assert shown is not None
    rec = rig_key.read_advertised(str(tmp_path))
    assert rec is not None and rec[0] == shown and rec[1] > 0
    assert rig_key.current_advertised_at(str(tmp_path)) == rec[1]
    path = tmp_path / ".rig-key-advertised"
    assert _mode(path) == 0o644
    path.write_text("%s\n5\n" % shown, encoding="utf-8")
    assert rig_key.advertise(str(tmp_path)) == shown
    assert rig_key.read_advertised(str(tmp_path)) == (shown, 5)
    path.write_text("%s\n5\n" % ("ab" * 32), encoding="utf-8")
    assert rig_key.current_advertised_at(str(tmp_path)) is None
    again = rig_key.advertise(str(tmp_path))
    assert again == shown
    rewritten = rig_key.read_advertised(str(tmp_path))
    assert rewritten is not None and rewritten[0] == shown and rewritten[1] != 5


@_crypto
def test_a_keys_export_carries_the_advertise_record_and_a_daily_export_does_not(tmp_path):
    out, store = _board(tmp_path)
    dest = tmp_path / "backups"
    dest.mkdir()
    shown = rig_key.advertise(str(out))
    assert shown is not None
    record = (out / ".rig-key-advertised").read_bytes()
    secret = (out / ".rig-key").read_bytes()
    try:
        daily = backup.export_archive(str(out), str(dest))
        keys = backup.export_archive(
            str(out), str(dest), keys_rig_id=RIG,
            now=datetime.now(timezone.utc) + timedelta(seconds=61))
    finally:
        store.close()
    with tarfile.open(dest / daily["name"]) as tar:
        daily_names = tar.getnames()
    assert "keys/rig.nsec" not in daily_names
    assert "keys/rig-advertised" not in daily_names and ".rig-key-advertised" not in daily_names
    assert secret not in (dest / daily["name"]).read_bytes()
    with tarfile.open(dest / keys["name"]) as tar:
        nsec = tar.extractfile("keys/rig.nsec")
        member = tar.extractfile("keys/rig-advertised")
        assert nsec is not None and nsec.read() == secret
        assert member is not None and member.read() == record


@_crypto
def test_import_restores_the_rig_key_before_household_checks(tmp_path, monkeypatch):
    side = tmp_path / "side"
    side.mkdir()
    made = rig_key.load_or_create(str(side))
    assert made is not None
    secret = (side / ".rig-key").read_bytes()
    out, store = _board(tmp_path)
    dest, name = _keys_tar(tmp_path, RIG, secret, household=b"{}")
    seen: dict[str, bytes] = {}

    def spy(root, skipped):
        seen["key"] = (out / ".rig-key").read_bytes()

    monkeypatch.setattr(backup, "_check_household", spy)
    try:
        got = backup.import_archive(str(out), str(dest), name, store, rig_id=RIG, rig_id_auto=False)
    finally:
        store.close()
    assert seen["key"] == secret
    assert (out / ".rig-key").read_bytes() == secret
    assert _mode(out / ".rig-key") == 0o600
    assert got["keys"]["action"] == "same"
    assert got["keys"]["rig_key"] == "installed"
    restored = rig_key.load_or_create(str(out))
    assert restored is not None and restored.pubkey == made.pubkey


@_crypto
def test_a_failed_household_check_puts_the_new_rig_key_back(tmp_path, monkeypatch):
    side = tmp_path / "side"
    side.mkdir()
    assert rig_key.load_or_create(str(side)) is not None
    secret = (side / ".rig-key").read_bytes()
    out, store = _board(tmp_path)
    dest, name = _keys_tar(tmp_path, RIG, secret, household=b"{}")

    def spy(root, skipped):
        assert (out / ".rig-key").read_bytes() == secret
        raise BackupError("a household pass in the backup is damaged")

    monkeypatch.setattr(backup, "_check_household", spy)
    try:
        with pytest.raises(BackupError, match="damaged"):
            backup.import_archive(str(out), str(dest), name, store, rig_id=RIG, rig_id_auto=False)
    finally:
        store.close()
    assert not (out / ".rig-key").exists()


@_crypto
def test_set_config_does_not_install_the_rig_key(tmp_path):
    out, store = _board(tmp_path)
    ident = identity.generate()[1]
    (out / ".rig-key").write_text(ident.nsec + "\n", encoding="utf-8")
    os.chmod(out / ".rig-key", 0o600)
    before = (out / ".rig-key").read_bytes()
    side = tmp_path / "side"
    side.mkdir()
    assert rig_key.load_or_create(str(side)) is not None
    incoming = (side / ".rig-key").read_bytes()
    assert incoming != before
    dest, name = _keys_tar(tmp_path, OTHER, incoming)
    try:
        got = backup.import_archive(
            str(out), str(dest), name, store, rig_id=RIG, rig_id_auto=False)
    finally:
        store.close()
    assert got["keys"]["action"] == "set_config"
    assert got["keys"]["rig_key"] == "not_installed"
    assert got["keys"]["board_key"] is False
    assert (out / ".rig-key").read_bytes() == before


@_crypto
def test_a_different_signed_key_is_replaced_and_the_old_one_kept_aside(tmp_path, capsys):
    """A key that has signed is installed too. The previous file is kept, never logged."""
    out, store = _board(tmp_path)
    here = rig_key.load_or_create(str(out))
    assert here is not None
    _signed(store, here)
    previous = (out / ".rig-key").read_bytes()
    side = tmp_path / "side"
    side.mkdir()
    other = rig_key.load_or_create(str(side))
    assert other is not None and other.pubkey != here.pubkey
    incoming = (side / ".rig-key").read_bytes()
    dest, name = _keys_tar(tmp_path, RIG, incoming)
    capsys.readouterr()
    try:
        got = backup.import_archive(str(out), str(dest), name, store, rig_id=RIG, rig_id_auto=False)
    finally:
        store.close()
    assert (out / ".rig-key").read_bytes() == incoming
    assert got["keys"]["action"] == "same"
    assert got["keys"]["rig_key"] == "installed"
    aside = list(out.glob("replaced-*"))
    assert len(aside) == 1
    old = aside[0] / ".rig-key"
    assert old.read_bytes() == previous and _mode(old) == 0o600
    logged = capsys.readouterr().out
    assert "kept" not in logged
    assert previous.decode() not in logged and incoming.decode() not in logged
    loaded = rig_key.load(str(out))
    assert loaded is not None and loaded.pubkey == other.pubkey


@_crypto
def test_restore_installs_the_rig_key_when_the_board_has_none(tmp_path):
    side = tmp_path / "side"
    side.mkdir()
    made = rig_key.load_or_create(str(side))
    assert made is not None
    secret = (side / ".rig-key").read_bytes()
    out, store = _board(tmp_path, "fresh")
    dest, name = _keys_tar(tmp_path, OTHER, secret)
    try:
        got = backup.import_archive(
            str(out), str(dest), name, store, rig_id=RIG, rig_id_auto=True)
    finally:
        store.close()
    assert got["keys"]["action"] == "restore"
    assert got["keys"]["rig_key"] == "installed"
    assert (out / ".rig-key").read_bytes() == secret
    assert _mode(out / ".rig-key") == 0o600


@_crypto
def test_restore_installs_a_different_key_and_keeps_the_old_one_aside(tmp_path, capsys):
    out, store = _board(tmp_path)
    here = rig_key.load_or_create(str(out))
    assert here is not None
    _signed(store, here)
    previous = (out / ".rig-key").read_bytes()
    side = tmp_path / "side"
    side.mkdir()
    other = rig_key.load_or_create(str(side))
    assert other is not None
    incoming = (side / ".rig-key").read_bytes()
    assert incoming != previous
    dest, name = _keys_tar(tmp_path, OTHER, incoming)
    capsys.readouterr()
    try:
        got = backup.import_archive(
            str(out), str(dest), name, store, rig_id=RIG, rig_id_auto=True)
    finally:
        store.close()
    assert got["keys"]["action"] == "restore"
    assert got["keys"]["rig_key"] == "installed"
    assert (out / ".rig-key").read_bytes() == incoming
    aside = list(out.glob("replaced-*"))
    assert len(aside) == 1 and (aside[0] / ".rig-key").read_bytes() == previous
    logged = capsys.readouterr().out
    assert previous.decode() not in logged and incoming.decode() not in logged
    loaded = rig_key.load(str(out))
    assert loaded is not None and loaded.pubkey == other.pubkey


@_crypto
def test_a_failed_import_puts_the_previous_key_and_its_staged_replacement_back(
        tmp_path, monkeypatch):
    """The key is placed before the household check. A later failure puts both files back."""
    out, store = _board(tmp_path)
    here = rig_key.load_or_create(str(out))
    assert here is not None
    _signed(store, here)
    previous = (out / ".rig-key").read_bytes()
    staged = rig_key.stage_next(str(out))
    nxt = (out / ".rig-key-next").read_bytes()
    assert staged.pubkey != here.pubkey and _mode(out / ".rig-key-next") == 0o600
    side = tmp_path / "side"
    side.mkdir()
    assert rig_key.load_or_create(str(side)) is not None
    incoming = (side / ".rig-key").read_bytes()
    assert incoming != previous
    dest, name = _keys_tar(tmp_path, RIG, incoming, household=b"{}")

    def spy(root, skipped):
        assert (out / ".rig-key").read_bytes() == incoming
        assert not (out / ".rig-key-next").exists()
        raise BackupError("a household pass in the backup is damaged")

    monkeypatch.setattr(backup, "_check_household", spy)
    try:
        with pytest.raises(BackupError, match="damaged"):
            backup.import_archive(
                str(out), str(dest), name, store, rig_id=RIG, rig_id_auto=False)
    finally:
        store.close()
    assert (out / ".rig-key").read_bytes() == previous
    assert _mode(out / ".rig-key") == 0o600
    assert (out / ".rig-key-next").read_bytes() == nxt
    assert _mode(out / ".rig-key-next") == 0o600
    assert list(out.glob("replaced-*")) == []
    still = rig_key.load(str(out))
    assert still is not None and still.pubkey == here.pubkey


@_crypto
def test_a_staged_replacement_of_the_displaced_key_cannot_retire_the_restored_one(
        tmp_path, capsys):
    out, store = _board(tmp_path)
    here = rig_key.load_or_create(str(out))
    assert here is not None
    previous = (out / ".rig-key").read_bytes()
    staged = rig_key.stage_next(str(out))
    nxt = (out / ".rig-key-next").read_bytes()
    side = tmp_path / "side"
    side.mkdir()
    other = rig_key.load_or_create(str(side))
    assert other is not None and other.pubkey != here.pubkey
    incoming = (side / ".rig-key").read_bytes()
    dest, name = _keys_tar(tmp_path, RIG, incoming)
    capsys.readouterr()
    try:
        got = backup.import_archive(
            str(out), str(dest), name, store, rig_id=RIG, rig_id_auto=False)
    finally:
        store.close()
    assert got["keys"]["rig_key"] == "installed"
    assert "rig_key_note" not in got["keys"]
    assert (out / ".rig-key").read_bytes() == incoming
    assert not (out / ".rig-key-next").exists()
    aside = list(out.glob("replaced-*"))
    assert len(aside) == 1
    old_key = aside[0] / ".rig-key"
    old_next = aside[0] / ".rig-key-next"
    assert old_key.read_bytes() == previous and _mode(old_key) == 0o600
    assert old_next.read_bytes() == nxt and _mode(old_next) == 0o600
    logged = capsys.readouterr().out
    assert previous.decode() not in logged and incoming.decode() not in logged
    assert nxt.decode() not in logged
    with pytest.raises(ValueError, match="damaged"):
        rig_key.adopt_next(str(out), staged.pubkey)
    loaded = rig_key.load(str(out))
    assert loaded is not None and loaded.pubkey == other.pubkey
    assert not (out / "rig-keys-aside").exists()


@_crypto
def test_the_same_secret_leaves_a_staged_replacement_in_place(tmp_path):
    out, store = _board(tmp_path)
    here = rig_key.load_or_create(str(out))
    assert here is not None
    staged = rig_key.stage_next(str(out))
    nxt = (out / ".rig-key-next").read_bytes()
    # A trailing newline is the same secret. It must not park the staged replacement.
    text = (out / ".rig-key").read_text(encoding="utf-8").strip()
    incoming = (text + "\n\n").encode()
    dest, name = _keys_tar(tmp_path, RIG, incoming)
    try:
        got = backup.import_archive(
            str(out), str(dest), name, store, rig_id=RIG, rig_id_auto=False)
    finally:
        store.close()
    assert got["keys"]["rig_key"] == "installed"
    assert (out / ".rig-key-next").read_bytes() == nxt
    rig_key.adopt_next(str(out), staged.pubkey)
    loaded = rig_key.load(str(out))
    assert loaded is not None and loaded.pubkey == staged.pubkey


@_crypto
def test_a_confirmed_bind_for_the_old_key_does_not_count_for_the_restored_one(tmp_path):
    out, store = _board(tmp_path)
    here = rig_key.load_or_create(str(out))
    assert here is not None
    m13_send.write_confirmed(str(out), here.pubkey)
    side = tmp_path / "side"
    side.mkdir()
    other = rig_key.load_or_create(str(side))
    assert other is not None and other.pubkey != here.pubkey
    dest, name = _keys_tar(tmp_path, RIG, (side / ".rig-key").read_bytes())
    try:
        backup.import_archive(str(out), str(dest), name, store, rig_id=RIG, rig_id_auto=False)
    finally:
        store.close()
    assert m13_send.read_confirmed(str(out)) == here.pubkey
    loaded = rig_key.load(str(out))
    assert loaded is not None and loaded.pubkey == other.pubkey
    assert m13_send.read_confirmed(str(out)) != loaded.pubkey


@_crypto
def test_an_archive_key_this_board_already_retired_is_installed_and_noted(tmp_path, capsys):
    out, store = _board(tmp_path)
    here = rig_key.load_or_create(str(out))
    assert here is not None
    previous = (out / ".rig-key").read_bytes()
    side = tmp_path / "side"
    side.mkdir()
    other = rig_key.load_or_create(str(side))
    assert other is not None
    incoming = (side / ".rig-key").read_bytes()
    aside = out / "rig-keys-aside"
    aside.mkdir()
    retired = aside / (other.pubkey + ".nsec")
    retired.write_bytes(incoming)
    os.chmod(retired, 0o600)
    dest, name = _keys_tar(tmp_path, RIG, incoming)
    lines: list[tuple] = []

    def elog(kind, **kw):
        lines.append((kind, kw))

    capsys.readouterr()
    try:
        got = backup.import_archive(
            str(out), str(dest), name, store, rig_id=RIG, rig_id_auto=False, elog=elog)
    finally:
        store.close()
    assert got["keys"]["rig_key"] == "installed"
    assert got["keys"]["rig_key_note"] == "retired_here"
    assert (out / ".rig-key").read_bytes() == incoming
    assert retired.is_file() and retired.read_bytes() == incoming
    logged = capsys.readouterr().out
    assert "retired" in logged
    assert previous.decode() not in logged and incoming.decode() not in logged
    assert ("rig_key_restored", {"note": "retired_here"}) in lines


@_crypto
def test_an_open_guest_slot_for_the_old_key_is_dropped(tmp_path):
    out, store = _board(tmp_path)
    here = rig_key.load_or_create(str(out))
    assert here is not None
    guests = guest.GuestStore(str(out), RIG)
    slot = guests.open_challenge(1_700_000_000.0)
    assert slot.rig_pk == here.pubkey
    assert guests.waiting_nonce(1_700_000_000.0) == slot.nonce
    side = tmp_path / "side"
    side.mkdir()
    other = rig_key.load_or_create(str(side))
    assert other is not None and other.pubkey != here.pubkey
    dest, name = _keys_tar(tmp_path, RIG, (side / ".rig-key").read_bytes())
    lines: list[tuple] = []

    def elog(kind, **kw):
        lines.append((kind, kw))

    try:
        backup.import_archive(
            str(out), str(dest), name, store, rig_id=RIG, rig_id_auto=False,
            guests=guests, elog=elog)
    finally:
        store.close()
    assert guests.waiting_nonce(1_700_000_000.0) is None
    again = guests.open_challenge(1_700_000_001.0)
    assert again.rig_pk == other.pubkey
    assert ("guest_slot_dropped", {"reason": "rig_key_restored"}) in lines


@_crypto
def test_a_queued_outbox_job_survives_the_import(tmp_path):
    """A job signed by the displaced key stays. Central refuses it; the board sets it aside then."""
    out, store = _board(tmp_path)
    assert rig_key.load_or_create(str(out)) is not None
    box = out / "outbox"
    box.mkdir()
    job = box / "run-result.json"
    body = b'{"kind":"run_result","payload":{"gid":"B","signed_by":"displaced"}}\n'
    job.write_bytes(body)
    side = tmp_path / "side"
    side.mkdir()
    assert rig_key.load_or_create(str(side)) is not None
    dest, name = _keys_tar(tmp_path, RIG, (side / ".rig-key").read_bytes())
    try:
        backup.import_archive(str(out), str(dest), name, store, rig_id=RIG, rig_id_auto=False)
    finally:
        store.close()
    assert job.read_bytes() == body


@_crypto
def test_a_damaged_rig_key_in_a_backup_refuses_the_import(tmp_path):
    out, store = _board(tmp_path)
    dest, name = _keys_tar(tmp_path, RIG, b"nsec1" + b"q" * 58)
    try:
        with pytest.raises(BackupError, match="rig key"):
            backup.import_archive(str(out), str(dest), name, store, rig_id=RIG)
        assert [g["run_id"] for g in store.games()] == ["B"]
    finally:
        store.close()
    assert not (out / ".rig-key").exists()


@_crypto
def test_a_key_file_created_by_someone_else_before_the_exclusive_open_is_refused(tmp_path, monkeypatch):
    """The file is absent, so the load after FileExistsError returns None. That raise is the refusal."""
    out = tmp_path / "race"
    out.mkdir()
    real_open = os.open

    def clash(path, flags, mode=0o777):
        if flags & os.O_EXCL:
            raise FileExistsError(path)
        return real_open(path, flags, mode)

    monkeypatch.setattr(rig_key.os, "open", clash)
    with pytest.raises(ValueError, match="rig key file is damaged"):
        rig_key.load_or_create(str(out))
    assert not (out / ".rig-key").exists()


@_crypto
def test_load_without_crypto_reads_an_existing_file_as_absent(tmp_path, monkeypatch):
    assert rig_key.load(str(tmp_path)) is None
    made = rig_key.load_or_create(str(tmp_path))
    assert made is not None and (tmp_path / ".rig-key").is_file()
    monkeypatch.setattr(identity, "AVAILABLE", False)
    assert rig_key.load(str(tmp_path)) is None
    assert (tmp_path / ".rig-key").is_file()


def test_stage_next_without_crypto_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(identity, "AVAILABLE", False)
    with pytest.raises(ValueError, match="damaged"):
        rig_key.stage_next(str(tmp_path))
    assert not (tmp_path / ".rig-key-next").exists()


@_crypto
def test_stage_next_reuses_a_staged_key(tmp_path):
    first = rig_key.stage_next(str(tmp_path))
    secret = (tmp_path / ".rig-key-next").read_bytes()
    again = rig_key.stage_next(str(tmp_path))
    assert again.pubkey == first.pubkey
    assert (tmp_path / ".rig-key-next").read_bytes() == secret
    assert not (tmp_path / ".rig-key").exists()


@_crypto
def test_stage_next_refuses_a_staged_file_that_does_not_load(tmp_path, monkeypatch):
    path = tmp_path / ".rig-key-next"
    path.write_text("present\n", encoding="utf-8")
    monkeypatch.setattr(rig_key, "_load", lambda _path: None)
    with pytest.raises(ValueError, match="damaged"):
        rig_key.stage_next(str(tmp_path))
    assert path.read_text(encoding="utf-8") == "present\n"


@_crypto
def test_adopt_next_leaves_a_key_that_is_already_the_new_one(tmp_path):
    key = rig_key.load_or_create(str(tmp_path))
    assert key is not None
    before = (tmp_path / ".rig-key").read_bytes()
    rig_key.adopt_next(str(tmp_path), key.pubkey)
    assert (tmp_path / ".rig-key").read_bytes() == before
    assert not (tmp_path / ".rig-key-next").exists()
    assert not (tmp_path / "rig-keys-aside").exists()


@_crypto
def test_adopt_next_without_a_live_key_is_refused(tmp_path):
    nxt = rig_key.stage_next(str(tmp_path))
    staged = (tmp_path / ".rig-key-next").read_bytes()
    with pytest.raises(ValueError, match="damaged"):
        rig_key.adopt_next(str(tmp_path), nxt.pubkey)
    assert not (tmp_path / ".rig-key").exists()
    assert (tmp_path / ".rig-key-next").read_bytes() == staged
    assert not (tmp_path / "rig-keys-aside").exists()


@_crypto
def test_adopt_next_refuses_a_staged_key_that_is_not_the_named_one(tmp_path):
    live = rig_key.load_or_create(str(tmp_path))
    assert live is not None
    before = (tmp_path / ".rig-key").read_bytes()
    rig_key.stage_next(str(tmp_path))
    with pytest.raises(ValueError, match="damaged"):
        rig_key.adopt_next(str(tmp_path), "ab" * 32)
    assert (tmp_path / ".rig-key").read_bytes() == before
    assert (tmp_path / ".rig-key-next").is_file()
    assert not (tmp_path / "rig-keys-aside").exists()


def test_copy_tags_keeps_only_lists_of_strings():
    assert rig_key._copy_tags([["e", "ab" * 32]]) == [["e", "ab" * 32]]
    assert rig_key._copy_tags(5) is None
    assert rig_key._copy_tags(["e"]) is None
    assert rig_key._copy_tags([["e", 1]]) is None
