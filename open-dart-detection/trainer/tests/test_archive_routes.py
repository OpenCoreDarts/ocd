"""POST /identity/archive/export and /identity/archive/import.

The client is the one the identity route tests use. Secrets in this file are the
BIP-39 test mnemonic only, plus passphrases the log assertions look for.
"""
from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Awaitable
from pathlib import Path
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
import uvicorn
from fastapi.testclient import TestClient

from trainer import guest_pass as gp
from trainer import identity, result_event, rig_key
from trainer.archive_envelope import (
    archive_sk_from_mnemonic,
    encode_ocdak,
    open_archive,
    seal,
)
from trainer.central_client import NullCentral
from trainer.games.x01 import X01
from trainer.identity import from_mnemonic, save
from trainer.server import create_app
from trainer.stats.export_events import export_archive
from trainer.stats.restore_events import RestoreReport
from trainer.stats.store import StatsStore
from trainer.tests.test_server_boards import _mm

pytestmark = pytest.mark.skipif(not identity.AVAILABLE, reason="crypto libraries not installed")

WORDS = " ".join(["abandon"] * 11 + ["about"])
PASSPHRASE = "passphrase-ok"
SECRET_PASS = "tape-safe-pass"
RIG = "seat-n1"
PLAYED = 1790000600
ENDED = 1790001500
PASS_AT = 1790000400
SIGN_AT = 1790001500
CREATED = 1790002000
GID = "r-" + "ab" * 12
ADMIN = "/api/admin/v1"
PIN = "2580"


def _frames():
    frame = np.zeros((720, 1280, 3), np.uint8)
    return {0: frame, 1: frame.copy(), 2: frame.copy()}


class _CentralStub(NullCentral):
    configured = True

    def post_identity_claim(self, player_id):
        return None

    def submit_throw(self, *a, **k):
        return None

    def post_highscore(self, *a, **k):
        return None

    def post_elo(self, *a, **k):
        return None

    def post_events(self, *a, **k):
        return None

    def post_feedback(self, *a, **k):
        return None

    def post_calibration(self, *a, **k):
        return None

    def pending(self):
        return 0


def _app(tmp_path):
    client = TestClient(create_app(
        str(tmp_path), capture_fn=_frames, ts_fn=lambda: "1",
        submitter=_CentralStub(), telemetry_start=False))
    return client


def _counts(store) -> tuple[int, int]:
    games = store._db.execute("SELECT COUNT(*) FROM games").fetchone()[0]
    events = store._db.execute("SELECT COUNT(*) FROM signed_events").fetchone()[0]
    return int(games), int(events)


def _status(store, run_id: str) -> str | None:
    row = store._db.execute(
        "SELECT status FROM games WHERE run_id=?", (run_id,)).fetchone()
    if row is None:
        return None
    return str(row[0])


def _identity_names(tmp_path: Path) -> list[str]:
    root = tmp_path / "identities"
    if not root.exists():
        return []
    return sorted(str(path.relative_to(root)) for path in root.rglob("*") if path.is_file())


def _elog(client: TestClient) -> str:
    path = getattr(client.app.state.ctx, "elog_path", "")
    try:
        return Path(path).read_text()
    except OSError:
        return ""


def _holder(ident: identity.Identity) -> str:
    return ident.pubkey_xonly.hex()


def _manifest(holder: str, legacy: int = 0) -> dict[str, object]:
    return {
        "counts": {"events": 0, "legacy": legacy, "mm": 0},
        "created_ts": CREATED,
        "holder_pk": holder,
        "source_rig": RIG,
        "type": "manifest",
        "v": 1,
    }


def _legacy_line() -> dict[str, object]:
    return {
        "type": "legacy",
        "game": {
            "run_id": "r-legacy-archive-1",
            "mode": "x01",
            "config": {"start": 501, "double_out": True},
            "player": "ada",
            "started_ts": 1780000000.0,
            "ended_ts": 1780001000.0,
            "status": "finished",
            "metric": 18.0,
            "metric_kind": "lower_better",
        },
        "throws": [],
    }


def _plain(holder: str, *, legacy: bool) -> bytes:
    lines = [json.dumps(_manifest(holder, 1 if legacy else 0), sort_keys=True, separators=(",", ":"))]
    if legacy:
        lines.append(json.dumps(_legacy_line(), separators=(",", ":")))
    return ("\n".join(lines) + "\n").encode()


def _seal(holder: str, key: bytes | str, mode: int, *, legacy: bool) -> bytes:
    return seal(_plain(holder, legacy=legacy), mode, key, created_ts=CREATED)


def _import(client: TestClient | httpx.Client, blob: bytes, headers: dict[str, str]):
    sent = {"Content-Type": "application/octet-stream", **headers}
    return client.post("/identity/archive/import", content=blob, headers=sent)


def _protect(client: TestClient) -> None:
    created = client.post("/identity/new", json={"player": "owner"})
    assert created.status_code == 200, created.text
    pinned = client.post(ADMIN + "/pin", json={"npub": created.json()["npub"], "pin": PIN})
    assert pinned.status_code == 200, pinned.text


def _event(value: object) -> dict[str, object]:
    if type(value) is not dict:
        raise AssertionError("event")
    return {str(key): item for key, item in value.items()}


def _phone(signer: identity.Identity, rig_pubkey: str) -> dict[str, object]:
    tags = gp.build_tags("d" * 16, "ab" * 32, RIG, PASS_AT + 36000, "Ada", "n" * 16)
    return _event(identity.sign_event(signer, {
        "kind": gp.KIND_PASS, "created_at": PASS_AT,
        "content": "ocd-consent:v1:" + rig_pubkey, "tags": tags,
    }))


def _nine() -> list[dict[str, object]]:
    scores = ["T20", "T20", "T20", "T20", "T20", "T20", "T20", "T19", "D12"]
    rows: list[dict[str, object]] = [{
        "id": 0, "score": "T1", "ring": None, "bounce": 0, "voided": 1,
        "context": {"thrower": "Ada", "leg": 1}, "round_idx": 0,
    }]
    for n, score in enumerate(scores, start=1):
        rows.append({
            "id": n, "score": score, "ring": None, "bounce": 0, "voided": 0,
            "context": {"thrower": "Ada", "leg": 1}, "round_idx": (n - 1) // 3,
        })
    return rows


def _signed_fixture(tmp_path: Path, ident: identity.Identity) -> tuple[bytes, str]:
    """One finished 1701 for ``ident``, sealed with that identity's archive key."""
    out = tmp_path / "fixture"
    out.mkdir()
    store = StatsStore(str(out))
    key = rig_key.load_or_create(str(out))
    if key is None:
        raise AssertionError("board key")
    seat = _phone(ident, key.pubkey)
    holder = _holder(ident)
    try:
        store.new_game(GID, "x01", {"start": 501, "double_out": True}, "ada", RIG, float(PLAYED))
        evt = result_event.sign_or_amend(
            store, X01(501, True),
            [{"run_id": GID, "config": {"start": 501, "double_out": True}}],
            _nine(), [seat], rig_id=RIG, rig_key=key,
            played_ts=float(PLAYED), ended_ts=float(ENDED), outcome="finished",
            clock_synced_at_start=True, clock_synced_now=True,
            created_at=SIGN_AT, received_ts=float(SIGN_AT))
        if evt is None or type(evt.get("id")) is not str:
            raise AssertionError("sign")
        dest = out / "holder.ocd-archive"
        export_archive(
            store, str(dest), holder, archive_sk_from_mnemonic(WORDS),
            created_ts=CREATED, source_rig=RIG)
        return dest.read_bytes(), str(evt["id"])
    finally:
        store.close()


def test_export_409_while_a_game_is_on_screen(tmp_path: Path, monkeypatch) -> None:
    client = _app(tmp_path)
    store = client.app.state.ctx.stats
    before = _counts(store)
    files = sorted(path.name for path in tmp_path.iterdir())
    client.app.state.ctx.st.game = SimpleNamespace(is_over=False)

    def boom(*_a, **_k):
        raise AssertionError("export ran during a live game")

    monkeypatch.setattr("trainer.stats.export_events.export_archive", boom)
    response = client.post("/identity/archive/export", json={"player": "ada"})
    assert response.status_code == 409
    assert response.json()["code"] == "game_in_progress"
    assert _counts(store) == before
    assert sorted(path.name for path in tmp_path.iterdir()) == files


def test_import_409_when_a_family_is_resumable_and_does_not_finish_it(tmp_path: Path) -> None:
    """A not-over family is offered. An already-over active family stays active."""
    client = _app(tmp_path)
    store = client.app.state.ctx.stats
    live = "r-live-resumable"
    done = "r-over-resumable"
    with store._lock, store._db:
        store._db.execute(
            "INSERT INTO games (run_id, mode, config, player, rig_id, started_ts, status, tracked)"
            " VALUES (?,?,?,?,?,?,'active',1)",
            (live, "x01", json.dumps({"start": 501, "double_out": True}), "ada", RIG, 100.0))
        store._db.execute(
            "INSERT INTO games (run_id, mode, config, player, rig_id, started_ts, status, tracked)"
            " VALUES (?,?,?,?,?,?,'active',1)",
            (done, "x01", json.dumps({"start": 40, "double_out": True}), "ada", RIG, 200.0))
    store.add_throw(
        live, 1, 1, 110.0, "T20", 20, "triple", 1.0, 1.0, None, "model", False, False, {})
    store.add_throw(
        done, 1, 1, 210.0, "D20", 20, "double", 1.0, 1.0, None, "model", False, False, {})
    ident = from_mnemonic(WORDS)
    blob = _seal(_holder(ident), archive_sk_from_mnemonic(WORDS), 1, legacy=True)
    response = _import(client, blob, {"X-OCD-Player": "ada", "X-OCD-Words": WORDS})
    assert response.status_code == 409
    assert response.json()["code"] == "resumable_game_pending"
    assert _status(store, live) == "active"
    assert _status(store, done) == "active"


def test_import_words_do_not_create_an_nsec_file(tmp_path: Path) -> None:
    client = _app(tmp_path)
    ident = from_mnemonic(WORDS)
    before = _identity_names(tmp_path)
    blob = _seal(_holder(ident), archive_sk_from_mnemonic(WORDS), 1, legacy=True)
    response = _import(client, blob, {"X-OCD-Player": "ada", "X-OCD-Words": WORDS})
    assert response.status_code == 200, response.text
    assert response.json()["legacy_inserted"] == 1
    assert _identity_names(tmp_path) == before
    log = _elog(client) + response.text
    assert WORDS not in log
    assert ident.nsec not in log
    assert "nsec1" not in log


def test_import_wrong_key_is_400_and_writes_nothing(tmp_path: Path) -> None:
    client = _app(tmp_path)
    store = client.app.state.ctx.stats
    before = _counts(store)
    ident = from_mnemonic(WORDS)
    blob = _seal(_holder(ident), archive_sk_from_mnemonic(WORDS), 1, legacy=False)
    wrong = encode_ocdak(bytes(range(32)))
    response = _import(client, blob, {
        "X-OCD-Player": "ada",
        "X-OCD-Archive-Key": wrong,
        "X-OCD-Npub": ident.npub,
    })
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_key_or_corrupt_archive"
    assert _counts(store) == before
    assert wrong not in response.text
    assert wrong not in _elog(client)


def test_passphrase_import_requires_backup_restore(tmp_path: Path, monkeypatch) -> None:
    client = _app(tmp_path)
    _protect(client)
    store = client.app.state.ctx.stats
    before = _counts(store)
    ident = from_mnemonic(WORDS)
    blob = _seal(_holder(ident), PASSPHRASE, 2, legacy=True)

    def boom(*_a, **_k):
        raise AssertionError("import ran without backup_restore")

    monkeypatch.setattr("trainer.stats.restore_events.restore_archive", boom)
    response = _import(client, blob, {
        "X-OCD-Player": "ada",
        "X-OCD-Passphrase": PASSPHRASE,
        "X-OCD-Npub": ident.npub,
    })
    assert response.status_code in (401, 403, 409)
    assert response.json()["code"] in ("admin_pin", "at_board", "admin_required")
    assert _counts(store) == before
    assert PASSPHRASE not in response.text
    assert PASSPHRASE not in _elog(client)


def test_import_then_export_roundtrip(tmp_path: Path) -> None:
    ident = from_mnemonic(WORDS)
    blob, event_id = _signed_fixture(tmp_path, ident)
    board = tmp_path / "board"
    board.mkdir()
    save(str(board), "ada", ident)
    client = _app(board)
    imported = _import(client, blob, {"X-OCD-Player": "ada"})
    assert imported.status_code == 200, imported.text
    assert imported.json()["events_stored"] >= 1
    exported = client.post("/identity/archive/export", json={"player": "ada"})
    assert exported.status_code == 200, exported.text
    opened = open_archive(exported.content, archive_sk_from_mnemonic(WORDS))
    plain = "".join(opened)
    assert event_id in plain
    assert ident.nsec not in plain
    assert "nsec1" not in plain


def _x01_line(run_id: str, start: int, double_out: bool, darts: int, **over: object) -> dict[str, object]:
    """One finished x01 as an archive carries it, with the state the game ended in."""
    config = {"start": start, "double_out": double_out}
    summary = {**X01(start, double_out).state(), "won": True, "is_over": True, "score": 0,
               "finish": 40, "darts": darts}
    line = _legacy_line()
    game = _event(line["game"])
    game.update({"run_id": run_id, "config": config, "metric": float(darts), "summary": summary, **over})
    return {**line, "game": game}


def _lists(client: TestClient) -> dict[str, list[tuple[object, object, object]]]:
    rows = client.app.state.ctx.local_lb._data
    return {mode: [(r["run_id"], r["metric"], r["ts"]) for r in entries] for mode, entries in rows.items()}


def test_restored_games_go_to_the_list_of_their_own_rules(tmp_path: Path) -> None:
    """A 301 needs fewer darts than any 501: on that list it would lead for good."""
    ident = from_mnemonic(WORDS)
    lines = [_manifest(_holder(ident), 4), _x01_line("r-long", 501, True, 24), _x01_line("r-short", 301, True, 12),
             _x01_line("r-open", 501, False, 18), _x01_line("r-lost", 501, True, 9, summary={
                 **X01(501, True).state(), "is_over": True, "score": 321, "darts": 9})]
    blob = seal(("\n".join(json.dumps(one, sort_keys=True, separators=(",", ":")) for one in lines) + "\n").encode(),
                1, archive_sk_from_mnemonic(WORDS), created_ts=CREATED)
    client = _app(tmp_path)
    for _again in range(2):                      # the same archive a second time adds nothing
        done = _import(client, blob, {"X-OCD-Player": "ada", "X-OCD-Words": WORDS})
        assert done.status_code == 200, done.text
        lists = _lists(client)
        assert lists == {
            "x01": [("r-long", 24.0, "1780001000")], "x01_301": [("r-short", 12.0, "1780001000")],
            "x01_501_so": [("r-open", 18.0, "1780001000")],
            "x01_finish": [("r-long-fin", 40.0, "1780001000"), ("r-short-fin", 40.0, "1780001000")]}


def test_one_damaged_game_does_not_cost_the_others_their_scores(tmp_path: Path) -> None:
    ident = from_mnemonic(WORDS)
    lines = [_manifest(_holder(ident), 2),
             _x01_line("r-bad", 501, True, 24, started_ts=1779000000.0,
                       summary={"won": True, "is_over": True, "out": "double", "start": "?"}),
             _x01_line("r-good", 301, True, 12)]
    blob = seal(("\n".join(json.dumps(one, sort_keys=True, separators=(",", ":")) for one in lines) + "\n").encode(),
                1, archive_sk_from_mnemonic(WORDS), created_ts=CREATED)
    client = _app(tmp_path)
    done = _import(client, blob, {"X-OCD-Player": "ada", "X-OCD-Words": WORDS})
    assert done.status_code == 200 and done.json()["legacy_inserted"] == 2, done.text
    assert set(_lists(client)) == {"x01_301", "x01_finish"}


def test_a_signed_game_comes_back_with_its_averages_and_its_day(tmp_path: Path) -> None:
    ident = from_mnemonic(WORDS)
    blob, _event_id = _signed_fixture(tmp_path, ident)
    board = tmp_path / "board"
    board.mkdir()
    client = _app(board)
    done = _import(client, blob, {"X-OCD-Player": "ada", "X-OCD-Words": WORDS})
    assert done.status_code == 200, done.text
    assert _lists(client) == {"x01": [(GID, 9.0, str(ENDED))], "x01_finish": [(GID + "-fin", 141.0, str(ENDED))]}
    row = client.get("/leaderboard", params={"mode": "x01"}).json()["entries"][0]
    assert row["player"] == "ada" and row["details"]["avg"] == 167.0


def test_a_restored_match_brings_back_the_legs_its_player_won(tmp_path: Path) -> None:
    ident = from_mnemonic(WORDS)
    old = tmp_path / "old"
    old.mkdir()
    save(str(old), "ada", ident)
    client = _app(old)
    started = client.post("/game/new", json={"mode": "match501", "player": "ada", "config": {
        "players": ["ada", "bob"], "legs": 2, "starter_mode": "off", "start": 40}})
    assert started.status_code == 200, started.text
    # ada takes leg 1, bob leg 2 and ada the last one
    for score in ("D20", "D20", "S20", "D10"):
        done = client.post("/throw", json={"confirmed_mm": _mm(score)}).json()
    assert done["is_over"], done
    filed = [r["run_id"] for rows in client.app.state.ctx.local_lb._data.values() for r in rows if r["player"] == "ada"]
    assert client.post("/visit/new", json={}).status_code == 200
    exported = client.post("/identity/archive/export", json={"player": "ada"})
    assert exported.status_code == 200, exported.text
    new = tmp_path / "new"
    new.mkdir()
    board = _app(new)
    done = _import(board, exported.content, {"X-OCD-Player": "ada", "X-OCD-Words": WORDS})
    assert done.status_code == 200, done.text
    back = [r for rows in board.app.state.ctx.local_lb._data.values() for r in rows]
    assert filed and sorted(r["run_id"] for r in back) == sorted(filed)
    assert {r["player"] for r in back} == {"ada"}


def test_a_restore_leaves_the_games_already_on_the_board_alone(tmp_path: Path) -> None:
    """Their scores were filed when they were played, or left out for a reason."""
    ident = from_mnemonic(WORDS)
    client = _app(tmp_path)
    ctx = client.app.state.ctx
    ctx.stats.new_game("r-here", "x01", {"start": 501, "double_out": True}, "bob", RIG, 1.0)
    ctx.stats.finish_game("r-here", 2.0, 15.0, "lower_better", {
        **X01(501, True).state(), "won": True, "is_over": True, "score": 0, "finish": 40, "darts": 15})
    blob = _seal(_holder(ident), archive_sk_from_mnemonic(WORDS), 1, legacy=True)
    done = _import(client, blob, {"X-OCD-Player": "ada", "X-OCD-Words": WORDS})
    assert done.status_code == 200, done.text
    assert "r-here" not in json.dumps(_lists(client))


def test_export_headers_carry_the_report_counts(tmp_path: Path) -> None:
    board = tmp_path / "board"
    board.mkdir()
    ident = from_mnemonic(WORDS)
    save(str(board), "ada", ident)
    client = _app(board)
    store = client.app.state.ctx.stats
    store.new_game("r-unbound-legacy", "x01", {"start": 501}, "someone", RIG, 100.0)
    store.finish_game("r-unbound-legacy", 200.0, 18.0, "lower_better", {})
    response = client.post("/identity/archive/export", json={"player": "ada"})
    assert response.status_code == 200, response.text
    assert response.headers["X-OCD-Archive-Events"] == "0"
    assert response.headers["X-OCD-Archive-Legacy"] == "0"
    assert response.headers["X-OCD-Archive-Legacy-Unowned"] == "1"
    assert response.headers["content-type"].startswith("application/octet-stream")


def test_import_feeds_the_opened_archive_not_joined_bytes(tmp_path: Path, monkeypatch) -> None:
    ident = from_mnemonic(WORDS)
    blob = _seal(_holder(ident), archive_sk_from_mnemonic(WORDS), 1, legacy=False)
    seen: list[object] = []

    def spy(_store, raw, **_kw):
        seen.append(raw)
        assert type(raw).__name__ == "OpenedArchive"
        assert not isinstance(raw, (bytes, bytearray))
        assert any(line.startswith('{"counts"') or '"type":"manifest"' in line for line in raw)
        return RestoreReport()

    monkeypatch.setattr("trainer.stats.restore_events.restore_archive", spy)
    client = _app(tmp_path)
    response = _import(client, blob, {"X-OCD-Player": "ada", "X-OCD-Words": WORDS})
    assert response.status_code == 200, response.text
    assert len(seen) == 1


def test_import_413_when_content_length_exceeds_the_cap(tmp_path: Path, monkeypatch) -> None:
    from trainer.archive_envelope import MAX_ARCHIVE_BYTES
    from trainer.routes import identity as routes

    assert routes._ARCHIVE_CAP == MAX_ARCHIVE_BYTES
    monkeypatch.setattr(routes, "_ARCHIVE_CAP", 32)

    def boom(*_a, **_k):
        raise AssertionError("decrypted a body over the cap")

    monkeypatch.setattr("trainer.archive_envelope.open_archive", boom)
    client = _app(tmp_path)
    response = _import(client, b"x" * 33, {"X-OCD-Player": "ada", "X-OCD-Words": WORDS})
    assert response.status_code == 413
    assert response.json()["code"] == "archive_too_large"


def _run_coro(coro: Awaitable[object]) -> object:
    """Run one coroutine on a fresh loop in a fresh thread.

    CI's trainer-full runs this file on the same xdist worker as the Playwright
    tests. That worker already has a running loop, so asyncio.run (and a new
    loop's run_until_complete on this thread) raises. A new thread has no loop.
    """
    import asyncio
    import threading

    box: dict[str, object] = {}

    def go() -> None:
        loop = asyncio.new_event_loop()
        try:
            box["value"] = loop.run_until_complete(coro)
        except BaseException as exc:
            box["error"] = exc
        finally:
            loop.close()

    thread = threading.Thread(target=go)
    thread.start()
    thread.join()
    error = box.get("error")
    if isinstance(error, BaseException):
        raise error
    return box.get("value")


def test_archive_body_refuses_a_lying_length_and_stops_early() -> None:
    from trainer.routes import identity as routes

    class _Lying:
        headers = {"content-length": "33"}

        async def stream(self):
            raise AssertionError("read a body whose length was already over the cap")
            yield b""

    assert _run_coro(routes._archive_body(_Lying(), 32)) is None

    seen: list[int] = []

    class _Long:
        headers: dict[str, str] = {}

        async def stream(self):
            for _ in range(6):
                seen.append(1)
                yield b"x" * 20

    assert _run_coro(routes._archive_body(_Long(), 32)) is None
    assert len(seen) == 2


def test_import_does_not_hold_the_store_lock_across_restore(tmp_path: Path, monkeypatch) -> None:
    ident = from_mnemonic(WORDS)
    blob = _seal(_holder(ident), archive_sk_from_mnemonic(WORDS), 1, legacy=False)
    client = _app(tmp_path)
    store = client.app.state.ctx.stats

    def spy(_store, raw, **_kw):
        assert not store._lock.locked()
        list(raw)
        return RestoreReport()

    monkeypatch.setattr("trainer.stats.restore_events.restore_archive", spy)
    response = _import(client, blob, {"X-OCD-Player": "ada", "X-OCD-Words": WORDS})
    assert response.status_code == 200, response.text


def test_a_forced_exception_after_derivation_logs_no_secret(tmp_path: Path, monkeypatch) -> None:
    ident = from_mnemonic(WORDS)
    nsec = ident.nsec
    ocdak = encode_ocdak(archive_sk_from_mnemonic(WORDS))
    blob = _seal(_holder(ident), archive_sk_from_mnemonic(WORDS), 1, legacy=False)
    phrase_blob = _seal(_holder(ident), SECRET_PASS, 2, legacy=False)
    client = _app(tmp_path)

    def boom(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr("trainer.archive_envelope.open_archive", boom)
    words = _import(client, blob, {"X-OCD-Player": "ada", "X-OCD-Words": WORDS})
    key = _import(client, blob, {
        "X-OCD-Player": "ada", "X-OCD-Archive-Key": ocdak, "X-OCD-Npub": ident.npub,
    })
    phrase = _import(client, phrase_blob, {
        "X-OCD-Player": "ada", "X-OCD-Passphrase": SECRET_PASS, "X-OCD-Npub": ident.npub,
    })
    monkeypatch.setattr("trainer.stats.export_events.export_archive", boom)
    save(str(tmp_path), "ada", ident)
    exported = client.post(
        "/identity/archive/export",
        json={"player": "ada", "passphrase": SECRET_PASS, "approver": ident.npub})
    text = words.text + key.text + phrase.text + exported.text + _elog(client)
    for response in (words, key, phrase, exported):
        assert response.status_code == 500
    for secret in (WORDS, ocdak, SECRET_PASS, nsec):
        assert secret not in text
    assert "nsec1" not in text


def test_words_on_a_pin_board_need_approval(tmp_path: Path, monkeypatch) -> None:
    client = _app(tmp_path)
    _protect(client)
    before_names = _identity_names(tmp_path)
    store = client.app.state.ctx.stats
    before = _counts(store)
    ident = from_mnemonic(WORDS)

    def boom(*_a, **_k):
        raise AssertionError("words were derived before approval")

    monkeypatch.setattr("trainer.identity.from_mnemonic", boom)
    monkeypatch.setattr("trainer.archive_envelope.archive_sk_from_mnemonic", boom)
    blob = _seal(_holder(ident), b"\x11" * 32, 1, legacy=True)
    response = _import(client, blob, {"X-OCD-Player": "ada", "X-OCD-Words": WORDS})
    assert response.status_code == 409
    assert response.json()["code"] == "admin_pin"
    assert _counts(store) == before
    assert _identity_names(tmp_path) == before_names
    assert WORDS not in response.text
    assert WORDS not in _elog(client)


def test_passphrase_export_requires_backup_restore(tmp_path: Path, monkeypatch) -> None:
    client = _app(tmp_path)
    _protect(client)
    save(str(tmp_path), "ada", from_mnemonic(WORDS))

    def boom(*_a, **_k):
        raise AssertionError("export ran without backup_restore")

    monkeypatch.setattr("trainer.stats.export_events.export_archive", boom)
    response = client.post(
        "/identity/archive/export", json={"player": "ada", "passphrase": PASSPHRASE})
    assert response.status_code in (401, 403, 409)
    assert response.json()["code"] in ("admin_pin", "at_board", "admin_required")
    assert PASSPHRASE not in response.text


def test_two_credentials_are_invalid_archive(tmp_path: Path, monkeypatch) -> None:
    def boom(*_a, **_k):
        raise AssertionError("decrypted a request with two credentials")

    monkeypatch.setattr("trainer.archive_envelope.open_archive", boom)
    client = _app(tmp_path)
    ident = from_mnemonic(WORDS)
    blob = _seal(_holder(ident), archive_sk_from_mnemonic(WORDS), 1, legacy=False)
    response = _import(client, blob, {
        "X-OCD-Player": "ada",
        "X-OCD-Words": WORDS,
        "X-OCD-Passphrase": PASSPHRASE,
    })
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_archive"
    assert WORDS not in response.text
    assert PASSPHRASE not in response.text


def test_archive_routes_refuse_when_player_ids_are_unavailable(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(identity, "AVAILABLE", False)
    client = _app(tmp_path)
    exported = client.post("/identity/archive/export", json={"player": "ada"})
    imported = _import(client, b"OCDA", {"X-OCD-Player": "ada"})
    assert exported.status_code == 501
    assert imported.status_code == 501


def test_import_of_a_bad_manifest_is_invalid_archive(tmp_path: Path) -> None:
    plain = b'{"type":"nope"}\n'
    blob = seal(plain, 1, archive_sk_from_mnemonic(WORDS), created_ts=CREATED)
    client = _app(tmp_path)
    response = _import(client, blob, {"X-OCD-Player": "ada", "X-OCD-Words": WORDS})
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_archive"
    assert WORDS not in response.text


def test_archive_key_and_held_key_import_require_admin_pin_on_pin_board(
    tmp_path: Path, monkeypatch
) -> None:
    client = _app(tmp_path)
    _protect(client)
    ident = from_mnemonic(WORDS)
    save(str(tmp_path), "ada", ident)
    ocdak = encode_ocdak(archive_sk_from_mnemonic(WORDS))
    blob = _seal(_holder(ident), archive_sk_from_mnemonic(WORDS), 1, legacy=True)
    store = client.app.state.ctx.stats
    before = _counts(store)

    def boom(*_a, **_k):
        raise AssertionError("import ran without admin PIN")

    monkeypatch.setattr("trainer.stats.restore_events.restore_archive", boom)
    by_key = _import(client, blob, {
        "X-OCD-Player": "ada", "X-OCD-Archive-Key": ocdak, "X-OCD-Npub": ident.npub,
    })
    by_held = _import(client, blob, {"X-OCD-Player": "ada"})
    for response in (by_key, by_held):
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "admin_pin"
    assert _counts(store) == before
    assert ocdak not in by_key.text
    assert ocdak not in _elog(client)


def test_archive_import_refuses_binding_a_different_identity_to_an_existing_local_name(
    tmp_path: Path,
) -> None:
    """Even on an open board, an archive held by key B cannot restore into a local name
    already bound to key A."""
    from trainer.tests.test_identity import other_words

    client = _app(tmp_path)
    victim = from_mnemonic(WORDS)
    save(str(tmp_path), "ada", victim)
    attacker_words = other_words()
    attacker = from_mnemonic(attacker_words)
    attacker_sk = archive_sk_from_mnemonic(attacker_words)
    blob = _seal(_holder(attacker), attacker_sk, 1, legacy=True)
    store = client.app.state.ctx.stats
    before = _counts(store)

    for hdrs in (
        {"X-OCD-Player": "ada", "X-OCD-Archive-Key": encode_ocdak(attacker_sk), "X-OCD-Npub": attacker.npub},
        {"X-OCD-Player": "ada", "X-OCD-Words": attacker_words},
    ):
        response = _import(client, blob, hdrs)
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "name_bound"
    assert _counts(store) == before


def _guest_on(client: TestClient, name: str, parent) -> None:
    from trainer.tests.test_guest_endpoints import phone

    opened = client.post("/guest/open").json()
    challenge = client.get("/api/guest/v1/challenge/%s" % opened["nonce"]).json()
    accepted = client.post("/api/guest/v1/accept", json={
        "nonce": opened["nonce"],
        "event": phone(challenge, name=name, parent=parent),
    })
    assert accepted.status_code == 200, accepted.text
    confirmed = client.post("/guest/confirm", json={
        "nonce": opened["nonce"], "host_key": opened["host_key"],
    })
    assert confirmed.status_code == 200, confirmed.text


def test_archive_import_for_a_live_guest_of_the_same_identity(tmp_path: Path) -> None:
    """A live guest pass binds the display name to the parent identity. Importing that
    identity's archive under the guest name must succeed, not answer 500."""
    client = _app(tmp_path)
    ident = from_mnemonic(WORDS)
    _guest_on(client, "Ann", ident)
    blob = _seal(_holder(ident), archive_sk_from_mnemonic(WORDS), 1, legacy=True)
    response = _import(client, blob, {"X-OCD-Player": "Ann", "X-OCD-Words": WORDS})
    assert response.status_code == 200, response.text
    assert response.json()["legacy_inserted"] == 1


def test_archive_import_refuses_another_identity_on_a_live_guest_name(tmp_path: Path) -> None:
    from trainer.tests.test_identity import other_words

    client = _app(tmp_path)
    ident = from_mnemonic(WORDS)
    _guest_on(client, "Ann", ident)
    attacker_words = other_words()
    attacker = from_mnemonic(attacker_words)
    blob = _seal(_holder(attacker), archive_sk_from_mnemonic(attacker_words), 1, legacy=True)
    store = client.app.state.ctx.stats
    before = _counts(store)
    response = _import(client, blob, {"X-OCD-Player": "Ann", "X-OCD-Words": attacker_words})
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "name_bound"
    assert _counts(store) == before


def test_import_does_not_block_another_request(tmp_path: Path, monkeypatch) -> None:
    """Key derivation and open_archive run off the event loop, so another request answers."""
    ident = from_mnemonic(WORDS)
    blob, _event_id = _signed_fixture(tmp_path, ident)
    board = tmp_path / "board"
    board.mkdir()
    save(str(board), "ada", ident)
    app = create_app(
        str(board), capture_fn=_frames, ts_fn=lambda: "1",
        submitter=_CentralStub(), telemetry_start=False)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    else:
        raise RuntimeError("uvicorn did not start")
    started = threading.Event()
    release = threading.Event()
    real = open_archive

    def slow(body, key):
        started.set()
        assert release.wait(5)
        return real(body, key)

    monkeypatch.setattr("trainer.archive_envelope.open_archive", slow)
    imported: dict[str, object] = {}
    try:
        with httpx.Client(base_url="http://127.0.0.1:%d" % port, timeout=10.0) as client:
            def do_import() -> None:
                imported["r"] = _import(client, blob, {"X-OCD-Player": "ada"})

            worker = threading.Thread(target=do_import)
            worker.start()
            assert started.wait(5)
            t0 = time.monotonic()
            status = client.get("/status")
            elapsed = time.monotonic() - t0
            release.set()
            worker.join(5)
    finally:
        release.set()
        server.should_exit = True
        thread.join(timeout=5)
    assert elapsed < 1.0, "another request waited %.1fs while the archive was opened" % elapsed
    assert status.status_code == 200
    result = imported.get("r")
    assert isinstance(result, httpx.Response)
    assert result.status_code == 200, result.text
