"""The board says its OWN name everywhere, from one source, never the Pi's hostname.

"autodarts" is the Pi's hostname — and another product's name. The board's name is DT_BOARD_NAME when it is set,
else its rig id; never the hostname. `hello.board_name` read `ctx.board_name` (never set) while the
guest challenge and the QR fragment read DT_BOARD_NAME: one source now (`trainer.board_name`).
"""
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from trainer import board_name as bn
from trainer.server import create_app


def _client(tmp_path, rig_id="rig-0123456789ab"):
    return TestClient(create_app(str(tmp_path), capture_fn=lambda: [], ts_fn=lambda: "1",
                                 telemetry_start=False, rig_id=rig_id))


def _everywhere(c):
    """Every place the board reports its name: hello, the challenge, the QR fragment, the guest page."""
    hello = c.get("/api/control/v1/hello").json()["board_name"]
    o = c.post("/guest/open").json()
    ch = c.get("/api/guest/v1/challenge/%s" % o["nonce"]).json()["board_name"]
    frag = parse_qs(urlsplit(o["routes"]["code_url"]).fragment)["n"][0]
    return {"hello": hello, "challenge": ch, "fragment": frag}


@pytest.fixture(autouse=True)
def _hostname_is_autodarts(monkeypatch):
    """The image's hostname, as on a board and most rigs."""
    import socket
    monkeypatch.setattr(socket, "gethostname", lambda: "autodarts")


def test_a_configured_name_is_the_name_everywhere(tmp_path, monkeypatch):
    monkeypatch.setenv("DT_BOARD_NAME", "seat-n1")
    assert set(_everywhere(_client(tmp_path)).values()) == {"seat-n1"}


def test_without_a_configured_name_the_rig_id_is_the_name_everywhere(tmp_path, monkeypatch):
    monkeypatch.delenv("DT_BOARD_NAME", raising=False)
    names = _everywhere(_client(tmp_path, rig_id="rig-0123456789ab"))
    assert set(names.values()) == {"rig-0123456789ab"}, names


def test_never_the_hostname(tmp_path, monkeypatch):
    monkeypatch.delenv("DT_BOARD_NAME", raising=False)
    names = _everywhere(_client(tmp_path))
    assert "autodarts" not in " ".join(names.values()).lower(), names
    # a configured name that IS the hostname is passed over: the rig id says it instead
    monkeypatch.setenv("DT_BOARD_NAME", "AutoDarts.local")
    names = _everywhere(_client(tmp_path / "b", rig_id="rig-0123456789ab"))
    assert set(names.values()) == {"rig-0123456789ab"}, names
    # and a rig id that is the hostname too: the generic name, never the hostname
    monkeypatch.setenv("DT_BOARD_NAME", "autodarts")
    names = _everywhere(_client(tmp_path / "c", rig_id="autodarts"))
    assert set(names.values()) == {bn.FALLBACK}, names


def test_a_blank_configured_name_falls_back_to_the_rig_id(tmp_path, monkeypatch):
    monkeypatch.setenv("DT_BOARD_NAME", "   ")
    assert set(_everywhere(_client(tmp_path, rig_id="seat-n2")).values()) == {"seat-n2"}


def test_the_one_source(monkeypatch):
    monkeypatch.setenv("DT_BOARD_NAME", " Kitchen board ")
    assert bn.board_name("rig-x") == "Kitchen board"
    monkeypatch.delenv("DT_BOARD_NAME")
    assert bn.board_name("rig-x") == "rig-x"
    assert bn.board_name("") == bn.FALLBACK
    assert "autodarts" not in bn.FALLBACK.lower()


def test_the_lan_announcement_uses_the_same_name(monkeypatch):
    """__main__ announces the board on the LAN under the one name too (not its own env read)."""
    import inspect

    from trainer import __main__ as main
    src = inspect.getsource(main.main)
    assert "Announcer(args.port, board_name(rig_id))" in src
