# trainer/tests/test_plugins.py
import types
import sys
from typing import Any
from trainer import plugins


def _fake_pipe():
    return object()


def test_no_plugins_means_empty(monkeypatch, tmp_path):
    monkeypatch.delenv("DT_PLUGINS", raising=False)
    monkeypatch.setattr(plugins, "_entry_points", lambda: [])
    ctx = types.SimpleNamespace(match_port=None)
    assert plugins.load(object(), ctx, _fake_pipe()) == {}
    assert ctx.match_port is None


def test_env_plugin_is_called_with_app_ctx_pipe(monkeypatch):
    seen = {}
    mod: Any = types.ModuleType("fake_plugin")
    def register(app, ctx, pipe):
        seen.update(app=app, ctx=ctx, pipe=pipe)
        ctx.match_port = "port"
    mod.register = register
    monkeypatch.setitem(sys.modules, "fake_plugin", mod)
    monkeypatch.setenv("DT_PLUGINS", "fake_plugin:register")
    monkeypatch.setattr(plugins, "_entry_points", lambda: [])
    ctx = types.SimpleNamespace(match_port=None)
    out = plugins.load("APP", ctx, "PIPE")
    assert out == {"fake_plugin": True} and seen == {"app": "APP", "ctx": ctx, "pipe": "PIPE"}
    assert ctx.match_port == "port"


def test_kill_switch_skips_plugin(monkeypatch):
    mod: Any = types.ModuleType("fake_plugin2")
    mod.register = lambda a, c, p: (_ for _ in ()).throw(AssertionError)
    monkeypatch.setitem(sys.modules, "fake_plugin2", mod)
    monkeypatch.setenv("DT_PLUGINS", "fake_plugin2:register")
    monkeypatch.setenv("DT_PLUGIN_FAKE_PLUGIN2", "0")
    monkeypatch.setattr(plugins, "_entry_points", lambda: [])
    assert plugins.load(None, types.SimpleNamespace(match_port=None), None) == {"fake_plugin2": False}


def test_crashing_plugin_never_stops_boot(monkeypatch, capsys):
    mod: Any = types.ModuleType("fake_plugin3")
    def register(a, c, p): raise RuntimeError("boom")
    mod.register = register
    monkeypatch.setitem(sys.modules, "fake_plugin3", mod)
    monkeypatch.setenv("DT_PLUGINS", "fake_plugin3:register")
    monkeypatch.setattr(plugins, "_entry_points", lambda: [])
    assert plugins.load(None, types.SimpleNamespace(match_port=None), None) == {"fake_plugin3": False}
    assert "boom" in capsys.readouterr().out


def test_entry_point_plugin(monkeypatch):
    class EP:
        name = "extplug"
        def load(self):
            def register(a, c, p): c.match_port = "ep"
            return register
    monkeypatch.delenv("DT_PLUGINS", raising=False)
    monkeypatch.setattr(plugins, "_entry_points", lambda: [EP()])
    ctx = types.SimpleNamespace(match_port=None)
    assert plugins.load(None, ctx, None) == {"extplug": True} and ctx.match_port == "ep"


def test_env_plugin_named_prefix(monkeypatch):
    seen = {}
    mod: Any = types.ModuleType("fake_named")
    def register(app, ctx, pipe): seen["ok"] = True
    mod.register = register
    monkeypatch.setitem(sys.modules, "fake_named", mod)
    monkeypatch.setenv("DT_PLUGINS", "myplug=fake_named:register")
    monkeypatch.setattr(plugins, "_entry_points", lambda: [])
    ctx = types.SimpleNamespace(match_port=None)
    assert plugins.load(None, ctx, None) == {"myplug": True} and seen == {"ok": True}


def test_register_false_means_not_loaded(monkeypatch, capsys):
    mod: Any = types.ModuleType("fake_off")
    mod.register = lambda a, c, p: False
    monkeypatch.setitem(sys.modules, "fake_off", mod)
    monkeypatch.setenv("DT_PLUGINS", "fake_off:register")
    monkeypatch.setattr(plugins, "_entry_points", lambda: [])
    assert plugins.load(None, types.SimpleNamespace(match_port=None), None) == {"fake_off": False}
    assert "loaded" not in capsys.readouterr().out


def test_core_app_has_no_online_routes_without_plugin(monkeypatch, mk_client):
    """Settings must not 404-banner: those /online/* routes live only on the online plugin."""
    monkeypatch.delenv("DT_PLUGINS", raising=False)
    monkeypatch.setattr(plugins, "_entry_points", lambda: [])
    c = mk_client()
    assert c.get("/online/status").status_code == 404
    assert c.get("/online/pair/status").status_code == 404

