"""POST /identity/archive/key — the archive key this board already holds.

The string is the existing ocdak derivation (archive_envelope), shown to the
Personal archive step on the player's own board. It is not a new key. The
approval is the same gate as Show my 12 words. Nothing on the success path is
logged, and every answer is Cache-Control: no-store.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from trainer import identity
from trainer.archive_envelope import (
    archive_sk_from_nsec,
    decode_ocdak,
    encode_ocdak,
    open_archive,
)
from trainer.tests.test_archive_routes import _app, _elog, _import, _protect

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

WORDS = " ".join(["abandon"] * 11 + ["about"])
PIN = "2580"
ADMIN = "/api/admin/v1"
NO_KEY = "This board does not keep an archive key for this player."
HOSTED = {"x-dt-source": "hosted"}


def _nostore(response) -> None:
    assert response.headers.get("cache-control") == "no-store"


def _board_made(client, player: str = "ada") -> str:
    """A key this board made for a player it added. That player is not a resident."""
    added = client.post("/roster", json={"player": player})
    assert added.status_code == 200, added.text
    status = client.get("/identity/status", params={"player": player})
    assert status.status_code == 200, status.text
    npub = status.json().get("npub")
    assert isinstance(npub, str) and npub.startswith("npub1")
    return npub


def _expected(tmp: Path, player: str) -> str:
    ident = identity.load(str(tmp), player)
    assert ident is not None
    nsec = ident.nsec
    try:
        return encode_ocdak(archive_sk_from_nsec(identity.bech32_decode("nsec", nsec)))
    finally:
        del nsec


def _quiet(text: str, secret: str) -> None:
    assert secret not in text
    assert "nsec1" not in text


def test_the_key_this_board_holds_opens_an_archive_it_exported(tmp_path: Path, capfd) -> None:
    """Round trip through S1: the shown key is the one that sealed the export."""
    home = tmp_path / "home"
    home.mkdir()
    client = _app(home)
    npub = _board_made(client)
    exported = client.post("/identity/archive/export", json={"player": "ada"})
    assert exported.status_code == 200, exported.text
    before = _elog(client)
    shown = client.post("/identity/archive/key", json={"player": "ada"})
    assert shown.status_code == 200, shown.text
    _nostore(shown)
    body = shown.json()
    assert set(body) == {"key", "qr_png", "qr_svg"}
    key = body["key"]
    assert key == _expected(home, "ada")
    assert key.startswith("ocdak1")
    assert isinstance(body["qr_png"], str) and body["qr_png"].startswith("data:image/png")
    opened = open_archive(exported.content, decode_ocdak(key))
    assert opened.kdf_mode == 1
    manifest = json.loads(next(iter(opened)))
    assert manifest["type"] == "manifest"
    holder = identity.load(str(home), "ada")
    assert holder is not None
    assert manifest["holder_pk"] == holder.pubkey_xonly.hex()
    other = tmp_path / "other"
    other.mkdir()
    restored = _import(_app(other), exported.content, {
        "X-OCD-Player": "ada",
        "X-OCD-Archive-Key": key,
        "X-OCD-Npub": npub,
    })
    assert restored.status_code == 200, restored.text
    added = _elog(client)[len(before):]
    assert added == ""
    assert "nsec1" not in shown.text
    _quiet(_elog(client), key)
    captured = capfd.readouterr()
    _quiet(captured.out, key)
    _quiet(captured.err, key)


def test_a_player_with_no_key_file_is_refused(tmp_path: Path) -> None:
    client = _app(tmp_path)
    _board_made(client)
    response = client.post("/identity/archive/key", json={"player": "nobody"})
    assert response.status_code == 409
    assert response.json()["code"] == "no_key_here"
    assert response.json()["detail"] == NO_KEY
    _nostore(response)
    assert "ocdak" not in response.text
    assert "key" not in response.json()


def test_bad_json_is_refused(tmp_path: Path) -> None:
    client = _app(tmp_path)
    response = client.post(
        "/identity/archive/key", content=b"not-json", headers={"Content-Type": "application/json"})
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_archive"
    _nostore(response)


def test_a_body_without_a_player_is_refused(tmp_path: Path) -> None:
    client = _app(tmp_path)
    response = client.post("/identity/archive/key", json={"passphrase": "long-enough"})
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_archive"
    _nostore(response)
    assert "long-enough" not in _elog(client)


def test_the_hosted_page_is_refused_on_an_open_board(tmp_path: Path) -> None:
    client = _app(tmp_path)
    _board_made(client)
    response = client.post("/identity/archive/key", json={"player": "ada"}, headers=HOSTED)
    assert response.status_code == 403
    assert response.json() == {"code": "at_board", "detail": "Change this at the board."}
    _nostore(response)
    assert "ocdak" not in response.text


def test_a_pin_board_asks_before_it_derives(tmp_path: Path, monkeypatch) -> None:
    client = _app(tmp_path)
    _protect(client)

    def boom(_sk):
        raise AssertionError("derived before approval")

    monkeypatch.setattr("trainer.archive_envelope.encode_ocdak", boom)
    refused = client.post("/identity/archive/key", json={"player": "owner"})
    assert refused.status_code == 409
    assert refused.json()["code"] == "admin_pin"
    assert refused.json()["action"] == "identity_archive_key"
    _nostore(refused)
    assert "ocdak" not in refused.text
    owner = refused.json()["admins"][0]["npub"]
    token = client.post(ADMIN + "/unlock", json={"npub": owner, "pin": PIN}).json()["token"]
    monkeypatch.undo()
    shown = client.post(
        "/identity/archive/key",
        json={"player": "owner"},
        headers={"X-OCD-Admin": token},
    )
    assert shown.status_code == 200, shown.text
    assert shown.json()["key"] == _expected(tmp_path, "owner")
    _nostore(shown)
    assert shown.json()["key"] not in _elog(client)


def test_the_hosted_page_is_refused_on_a_pin_board_even_with_a_token(tmp_path: Path) -> None:
    client = _app(tmp_path)
    _protect(client)
    asked = client.post("/identity/archive/key", json={"player": "owner"})
    owner = asked.json()["admins"][0]["npub"]
    token = client.post(ADMIN + "/unlock", json={"npub": owner, "pin": PIN}).json()["token"]
    response = client.post(
        "/identity/archive/key",
        json={"player": "owner"},
        headers={"X-OCD-Admin": token, **HOSTED},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "at_board"
    _nostore(response)
    assert "ocdak" not in response.text


def test_where_someone_lives_a_resident_taps_first(tmp_path: Path) -> None:
    client = _app(tmp_path)
    _board_made(client, "Carla")
    imported = client.post("/identity/import", json={"player": "Alex", "words": WORDS})
    assert imported.status_code == 200, imported.text
    alex = imported.json()["npub"]
    refused = client.post("/identity/archive/key", json={"player": "Carla"})
    assert refused.status_code == 403
    assert refused.json()["code"] == "not_a_resident"
    assert alex in [row["npub"] for row in refused.json()["residents"]]
    _nostore(refused)
    assert "ocdak" not in refused.text
    shown = client.post("/identity/archive/key", json={"player": "Carla", "approver": alex})
    assert shown.status_code == 200, shown.text
    assert shown.json()["key"] == _expected(tmp_path, "Carla")
    assert shown.json()["key"] not in _elog(client)


def test_a_key_put_on_the_board_needs_that_residents_tap(tmp_path: Path) -> None:
    """identity/new stores a key and the player lives here, so the tap is their own name."""
    client = _app(tmp_path)
    created = client.post("/identity/new", json={"player": "ada"})
    assert created.status_code == 200, created.text
    npub = created.json()["npub"]
    refused = client.post("/identity/archive/key", json={"player": "ada"})
    assert refused.status_code == 403
    assert refused.json()["code"] == "not_a_resident"
    assert npub in [row["npub"] for row in refused.json()["residents"]]
    shown = client.post("/identity/archive/key", json={"player": "ada", "approver": npub})
    assert shown.status_code == 200, shown.text
    assert shown.json()["key"] == _expected(tmp_path, "ada")
    _nostore(shown)


def test_a_game_in_progress_still_shows_the_key(tmp_path: Path, monkeypatch) -> None:
    """Showing the key changes nothing on the board, so the archive idle gate does not apply."""
    client = _app(tmp_path)
    _board_made(client)
    monkeypatch.setattr(client.app.state.ctx, "idle_boundary", lambda: False)
    shown = client.post("/identity/archive/key", json={"player": "ada"})
    assert shown.status_code == 200, shown.text
    assert shown.json()["key"].startswith("ocdak1")


def test_the_key_remains_after_the_words_are_written_down(tmp_path: Path) -> None:
    client = _app(tmp_path)
    client.post("/roster", json={"player": "Carla"})
    asked = client.post("/identity/backup", json={"player": "Carla"})
    assert asked.status_code == 200, asked.text
    token = asked.json()["token"]
    words = client.post("/identity/backup/show", json={"token": token})
    assert words.status_code == 200, words.text
    done = client.post("/identity/backup/done",
                       json={"player": "Carla", "token": token, "screen": words.json()["screen"]})
    assert done.status_code == 200, done.text
    shown = client.post("/identity/archive/key", json={"player": "Carla"})
    assert shown.status_code == 200, shown.text
    assert shown.json()["key"].startswith("ocdak1")
    assert words.json()["words"] not in shown.text
    _nostore(shown)


def test_player_ids_unavailable_refuses_before_a_key(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(identity, "AVAILABLE", False)
    client = _app(tmp_path)
    response = client.post("/identity/archive/key", json={"player": "ada"})
    assert response.status_code == 501
    assert response.json()["code"] == "player_ids_unavailable"
    _nostore(response)
    assert "ocdak" not in response.text


def test_a_missing_cryptography_library_is_501_and_logs_the_type_only(
    tmp_path: Path, monkeypatch, capfd,
) -> None:
    def blocked():
        raise ImportError("cryptography")

    monkeypatch.setattr("trainer.routes.identity._archive_modules", blocked)
    client = _app(tmp_path)
    before = _elog(client)
    response = client.post("/identity/archive/key", json={"player": "ada"})
    assert response.status_code == 501
    assert response.json()["code"] == "player_ids_unavailable"
    _nostore(response)
    added = _elog(client)[len(before):]
    assert "ImportError" in added
    assert "Traceback" not in added
    assert added.count("\n") == 1
    captured = capfd.readouterr()
    assert "Traceback" not in captured.err
    assert "Traceback" not in captured.out


def test_a_derivation_failure_logs_the_type_only(tmp_path: Path, monkeypatch, capfd) -> None:
    client = _app(tmp_path)
    _board_made(client)

    def boom(_sk):
        raise RuntimeError("ocdak1secret-in-the-message")

    monkeypatch.setattr("trainer.archive_envelope.encode_ocdak", boom)
    before = _elog(client)
    response = client.post("/identity/archive/key", json={"player": "ada"})
    assert response.status_code == 500
    assert response.json()["code"] == "archive_failed"
    _nostore(response)
    assert "ocdak1" not in response.text
    added = _elog(client)[len(before):]
    assert "RuntimeError" in added
    assert "ocdak1" not in added
    assert "Traceback" not in added
    captured = capfd.readouterr()
    assert "ocdak1" not in captured.err
    assert "Traceback" not in captured.err
