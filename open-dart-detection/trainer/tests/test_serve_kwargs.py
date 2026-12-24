"""The board must start on whatever uvicorn is installed.

    uvicorn.Config(app, ..., timeout_graceful_shutdown=2)

caps a graceful drain that never ends while a client holds GET /events open. But
`timeout_graceful_shutdown` is a LATER uvicorn parameter. On an older uvicorn that call is
a TypeError at STARTUP, the process dies, and ocd-core.service's ExecStopPost hands the
cameras back, which is what the user sees as "it switches back to autodarts".

The rule: a SHUTDOWN nicety must never be able to stop the board from STARTING.
"""
import inspect

import pytest

from trainer.__main__ import serve_kwargs


class NewUvicornConfig:
    def __init__(self, app, host="127.0.0.1", port=8000,
                 timeout_graceful_shutdown=None, proxy_headers=True, **kw):
        pass


class OldUvicornConfig:
    """A uvicorn from before the parameter existed."""

    def __init__(self, app, host="127.0.0.1", port=8000, **kw):
        pass


class UnreadableConfig:
    """Some builds expose a signature inspect cannot read (C accelerators, wrappers)."""

    __signature__ = "not a signature"


def test_new_uvicorn_gets_the_drain_cap():
    kw = serve_kwargs(NewUvicornConfig, 8788)
    assert kw["timeout_graceful_shutdown"] == 2
    assert kw["proxy_headers"] is False
    assert kw["host"] == "127.0.0.1" and kw["port"] == 8788


def test_old_uvicorn_starts_instead_of_crashing():
    kw = serve_kwargs(OldUvicornConfig, 8788)
    assert "timeout_graceful_shutdown" not in kw
    OldUvicornConfig(object(), **kw)          # the call that used to raise TypeError


def test_an_unreadable_signature_degrades_rather_than_raises():
    kw = serve_kwargs(UnreadableConfig, 8788)
    assert kw == {"host": "127.0.0.1", "port": 8788}


def test_an_explicit_host_is_passed_through():
    kw = serve_kwargs(NewUvicornConfig, 8788, host="0.0.0.0")
    assert kw["host"] == "0.0.0.0"


def test_the_packaged_unit_binds_every_interface():
    from pathlib import Path
    unit = Path(__file__).resolve().parents[2] / "packaging" / "ocd-core" / "ocd-core.service"
    text = unit.read_text()
    assert "--host 0.0.0.0" in text


def test_the_kwargs_are_accepted_by_the_uvicorn_actually_installed():
    """Belt: whatever this environment has, the call we build must be valid for it."""
    uvicorn = pytest.importorskip("uvicorn")
    kw = serve_kwargs(uvicorn.Config, 8788)
    inspect.signature(uvicorn.Config).bind(object(), **kw)   # raises if we got it wrong
