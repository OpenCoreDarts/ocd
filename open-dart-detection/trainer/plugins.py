"""Generic plugin loader — the ONLY way optional plugin code reaches the core.

A plugin is a callable ``register(app, ctx, pipe)`` published under the entry-point group
``ocd_core.plugins`` (installed packages) or listed in ``DT_PLUGINS`` as
``name=module:callable`` or ``module:callable`` (comma-separated; dev tree, tests). A plugin
may set ``ctx.match_port``, attach its own ``ctx.<name>`` objects, mount routes on ``app``
and start threads. It may not stop the board from starting: every exception is caught and
printed as one line. ``register()`` returning ``False`` means the plugin self-disabled
(loaded=False); ``None`` / any other return is loaded=True.

Kill switch per plugin: ``DT_PLUGIN_<NAME>=0`` (NAME = entry-point name, explicit
``name=`` prefix, or the module's top-level name, upper-cased, ``.``/``-`` → ``_``).
"""
from __future__ import annotations

import importlib
import os

from trainer.params import env_flag

GROUP = "ocd_core.plugins"


def _entry_points():
    from importlib.metadata import entry_points
    try:
        return list(entry_points(group=GROUP))
    except TypeError:  # <3.10 API shape — not a supported floor, but never crash boot over it
        return list(entry_points().get(GROUP, []))


def _norm(name: str) -> str:
    return name.split(".")[0].replace("-", "_").replace(".", "_").upper()


def enabled(name: str) -> bool:
    return env_flag("DT_PLUGIN_%s" % _norm(name), True)


def _env_plugins():
    raw = os.environ.get("DT_PLUGINS", "").strip()
    out = []
    for spec in filter(None, (s.strip() for s in raw.split(","))):
        pre, _, post = spec.partition(":")
        if "=" in pre:
            name, _, mod = pre.partition("=")
            name, mod = name.strip(), mod.strip()
        else:
            name = mod = pre.strip()
        out.append((name, mod, (post or "register").strip()))
    return out


def load(app, ctx, pipe) -> dict:
    loaded: dict = {}
    candidates = [(ep.name, ep) for ep in _entry_points()]
    for name, mod, fn in _env_plugins():
        candidates.append((name, (mod, fn)))
    for name, ref in candidates:
        if not enabled(name):
            print("[trainer] plugin %s disabled by DT_PLUGIN_%s" % (name, _norm(name)), flush=True)
            loaded[name] = False
            continue
        try:
            register = ref.load() if hasattr(ref, "load") else getattr(importlib.import_module(ref[0]), ref[1])
            result = register(app, ctx, pipe)
            if result is False:
                loaded[name] = False
                print("[trainer] plugin %s off" % name, flush=True)
            else:
                loaded[name] = True
                print("[trainer] plugin %s loaded" % name, flush=True)
        except Exception as e:  # noqa: BLE001 — a plugin must never stop the board from STARTING
            print("[trainer] plugin %s failed (%s: %s) — continuing without it" % (name, type(e).__name__, e), flush=True)
            loaded[name] = False
    return loaded
