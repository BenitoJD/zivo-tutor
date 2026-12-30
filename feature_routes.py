"""Lightweight feature route hooks.

Feature modules named ``feature_*.py`` in the repository root may expose any of:

    handle_pre_auth_get(handler, path) -> bool
    handle_pre_auth_post(handler, path) -> bool
    handle_public_post(handler, path, data) -> bool
    handle_get(handler, path) -> bool
    handle_post_raw(handler, path) -> bool
    handle_post_json(handler, path, data) -> bool
    handle_patch(handler, path, data) -> bool
    handle_delete(handler, path) -> bool

Return True when the route was handled (including sending an error response). Modules are
imported lazily and sorted by optional PRIORITY (lower first), then filename. A failing
feature module never takes down the server; it is logged and skipped.
"""
from __future__ import annotations

import importlib
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
_MODULES = None
_LOADED = False


def reset_cache():
    global _MODULES, _LOADED
    _MODULES = None
    _LOADED = False


def _discover():
    global _MODULES, _LOADED
    if _LOADED:
        return _MODULES or []
    mods = []
    for fp in sorted(ROOT.glob("feature_*.py")):
        name = fp.stem
        if name == "feature_routes":
            continue
        try:
            mod = importlib.import_module(name)
        except Exception as exc:
            print("[features] import failed %s: %r" % (name, exc), flush=True)
            continue
        mods.append((int(getattr(mod, "PRIORITY", 100)), name, mod))
    mods.sort(key=lambda item: (item[0], item[1]))
    _MODULES = [m for _, _, m in mods]
    _LOADED = True
    return _MODULES


def _call(handler, fn_name, *args):
    for mod in _discover():
        fn = getattr(mod, fn_name, None)
        if not callable(fn):
            continue
        try:
            if fn(handler, *args):
                return True
        except ValueError as exc:
            try:
                handler._send(400, {"ok": False, "error": str(exc)[:300]})
            except Exception:
                pass
            return True
        except PermissionError as exc:
            try:
                handler._send(403, {"ok": False, "error": str(exc)[:300]})
            except Exception:
                pass
            return True
        except Exception:
            print("[features] %s.%s failed\n%s" % (
                getattr(mod, "__name__", "?"), fn_name, traceback.format_exc(limit=4)), flush=True)
            try:
                handler._send(500, {"ok": False, "error": "Internal error"})
            except Exception:
                pass
            return True
    return False


def dispatch_pre_auth_get(handler, path):
    return _call(handler, "handle_pre_auth_get", path)


def dispatch_pre_auth_post(handler, path):
    return _call(handler, "handle_pre_auth_post", path)


def dispatch_public_post(handler, path, data):
    return _call(handler, "handle_public_post", path, data)


def dispatch_get(handler, path):
    return _call(handler, "handle_get", path)


def dispatch_post_raw(handler, path):
    return _call(handler, "handle_post_raw", path)


def dispatch_post_json(handler, path, data):
    return _call(handler, "handle_post_json", path, data)


def dispatch_patch(handler, path, data):
    return _call(handler, "handle_patch", path, data)


def dispatch_delete(handler, path):
    return _call(handler, "handle_delete", path)
