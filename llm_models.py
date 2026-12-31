#!/usr/bin/env python3
"""LLM provider/model catalog and active selection for Zivo.

All model calls go through Pi, but Pi can use different providers/models. The
catalog below is the selectable set exposed by the API and the Settings UI:

  * command-code  - Command Code plan, DeepSeek V4.1 Flash (latest)
  * opencode-go   - OpenCode Go plan, DeepSeek V4.1 Flash (existing)
  * amr-link      - AMR Link gateway, DeepSeek V4.1 Flash Eco 1214

Selection precedence:
  1. In-memory active selection (set from saved learner_profile.prefs at startup
     and when the user changes it in Settings or POST /api/llm/select).
  2. Environment defaults: ZIVO_LLM_PROVIDER / ZIVO_LLM_MODEL
     (falling back to the legacy ZIVO_PI_PROVIDER / ZIVO_PI_MODEL).
  3. OpenCode Go / deepseek-v4.1-flash (backwards-compatible default).

Provider credentials are read from the environment (never stored in the repo):
  * command-code -> CMD_API_KEY (or COMMANDCODE_API_KEY / ZIVO_CMD_API_KEY)
  * opencode-go  -> ~/.local/share/opencode/auth.json ("opencode-go".key) or
                    OPENCODE_API_KEY
  * amr-link     -> AMR_LINK_API_KEY (or AMR_API_KEY / ZIVO_AMR_API_KEY)
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import tenant as _tenant

AUTH_FILE = Path.home() / ".local" / "share" / "opencode" / "auth.json"

CATALOG: Tuple[Dict[str, Any], ...] = (
    {
        "id": "command-code|deepseek/deepseek-v4.1-flash",
        "provider": "command-code",
        "model": "deepseek/deepseek-v4.1-flash",
        "plan": "Command Code plan",
        "label": "DeepSeek V4.1 Flash",
        "title": "Command Code plan - DeepSeek V4.1 Flash",
        "note": "Latest DeepSeek V4.1 Flash through the Command Code Provider API plan.",
        "key_env": "CMD_API_KEY",
    },
    {
        "id": "opencode-go|deepseek-v4.1-flash",
        "provider": "opencode-go",
        "model": "deepseek-v4.1-flash",
        "plan": "OpenCode Go",
        "label": "DeepSeek V4.1 Flash",
        "title": "OpenCode Go - DeepSeek V4.1 Flash",
        "note": "The existing OpenCode Go plan Pi was configured with before.",
        "key_env": "OPENCODE_API_KEY",
    },
    {
        "id": "amr-link|deepseek-v4.1-flash-eco-1214",
        "provider": "amr-link",
        "model": "deepseek-v4.1-flash-eco-1214",
        "plan": "AMR Link",
        "label": "DeepSeek V4.1 Flash Eco 1214",
        "title": "AMR Link - DeepSeek V4.1 Flash Eco 1214",
        "note": "Low-cost DeepSeek V4.1 Flash Eco endpoint through the AMR Link gateway.",
        "key_env": "AMR_LINK_API_KEY",
    },
)

LEGACY_PROVIDER = "opencode-go"
LEGACY_MODEL = "deepseek-v4.1-flash"
_ACTIVE_BY_SCHEMA: Dict[str, Dict[str, Any]] = {}
_ACTIVE_LOCK = threading.Lock()
_PREFS_LOADER: Optional[Callable[[str], Any]] = None
_ACTIVE: Optional[Dict[str, Any]] = None  # legacy public-schema alias kept for compatibility

LLM_ENV_FILE = Path(
    os.environ.get("ZIVO_LLM_ENV_FILE") or (Path.home() / ".config" / "zivo" / "llm.env")
)


def load_env_file(path: Optional[Path] = None) -> int:
    """Load operator LLM config from ~/.config/zivo/llm.env without overriding env vars."""
    target = Path(path) if path is not None else LLM_ENV_FILE
    loaded = 0
    try:
        if not target.is_file():
            return 0
        for raw in target.read_text(encoding="utf-8").splitlines():
            line = str(raw or "").strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            key, value = line.split("=", 1)
            key = key.strip()
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                continue
            value = value.strip()
            if len(value) >= 2 and value[0] in ("'", '"') and value[-1] == value[0]:
                value = value[1:-1]
            if not str(os.environ.get(key) or "").strip():
                os.environ[key] = value
                loaded += 1
    except Exception:
        return loaded
    return loaded


LOADED_ENV_KEYS = load_env_file()


def _env(name: str) -> str:
    return str(os.environ.get(name) or "").strip()


def _entries_for(provider: str) -> List[Dict[str, Any]]:
    prov = str(provider or "").strip()
    return [dict(e) for e in CATALOG if e["provider"] == prov]


def normalize(provider: Any, model: Any = None) -> Optional[Tuple[str, str]]:
    """Validate a provider/model pair; if model is empty use the provider default."""
    prov = str(provider or "").strip()
    entries = _entries_for(prov)
    if not entries:
        return None
    mod = str(model or "").strip()
    if mod:
        for entry in entries:
            if entry["model"] == mod:
                return (prov, mod)
        return None
    return (prov, entries[0]["model"])


def _public(entry: Dict[str, Any]) -> Dict[str, Any]:
    out = {
        "id": entry["id"],
        "provider": entry["provider"],
        "model": entry["model"],
        "plan": entry["plan"],
        "label": entry["label"],
        "title": entry["title"],
        "note": entry["note"],
    }
    if "key_env" in entry:
        out["key_env"] = entry["key_env"]
    return out


def _entry_for(provider: str, model: str) -> Dict[str, Any]:
    for entry in CATALOG:
        if entry["provider"] == provider and entry["model"] == model:
            return dict(entry)
    raise ValueError("unsupported LLM selection: %s / %s" % (provider, model))


def selection_dict(provider: str, model: Optional[str] = None) -> Dict[str, Any]:
    norm = normalize(provider, model)
    if not norm:
        raise ValueError("unsupported LLM provider or model")
    return _public(_entry_for(norm[0], norm[1]))


def default_selection() -> Dict[str, Any]:
    provider = _env("ZIVO_LLM_PROVIDER") or _env("ZIVO_PI_PROVIDER") or LEGACY_PROVIDER
    model = _env("ZIVO_LLM_MODEL") or _env("ZIVO_PI_MODEL") or ""
    norm = normalize(provider, model)
    if not norm:
        # Unknown/legacy combination: keep the historical OpenCode Go default.
        norm = normalize(LEGACY_PROVIDER, LEGACY_MODEL) or (LEGACY_PROVIDER, LEGACY_MODEL)
    return _public(_entry_for(norm[0], norm[1]))


def set_prefs_loader(loader: Optional[Callable[[str], Any]]) -> None:
    """Register a callable that returns learner_profile.prefs for a tenant schema."""
    global _PREFS_LOADER
    _PREFS_LOADER = loader


def _schema_key(schema: Optional[str] = None) -> str:
    sc = str(schema or _tenant.current_schema() or "public")
    return sc if _tenant.valid_schema(sc) else "public"


def _selection_from_prefs(prefs: Any) -> Dict[str, Any]:
    if isinstance(prefs, dict):
        norm = normalize(prefs.get("llm_provider"), prefs.get("llm_model"))
        if norm:
            return _public(_entry_for(norm[0], norm[1]))
    return default_selection()


def active_selection(schema: Optional[str] = None) -> Dict[str, Any]:
    """Current LLM selection for the active tenant (per-schema override, prefs, env default)."""
    global _ACTIVE
    sc = _schema_key(schema)
    with _ACTIVE_LOCK:
        sel = _ACTIVE_BY_SCHEMA.get(sc)
    if sel is not None:
        return dict(sel)
    prefs = None
    loaded = _PREFS_LOADER is None
    if _PREFS_LOADER is not None:
        try:
            loaded_schema = sc
            loaded_prefs = _PREFS_LOADER(loaded_schema)
            if loaded_prefs is not None:
                prefs = loaded_prefs
                loaded = True
        except Exception:
            loaded = False
    sel = _selection_from_prefs(prefs)
    if loaded:
        with _ACTIVE_LOCK:
            _ACTIVE_BY_SCHEMA[sc] = dict(sel)
            if sc == "public":
                _ACTIVE = dict(sel)
    return dict(sel)


def set_active(provider: Any, model: Any = None, *, schema: Optional[str] = None) -> Dict[str, Any]:
    """Set and validate the active selection for one tenant schema; returns the public dict."""
    global _ACTIVE
    norm = normalize(provider, model)
    if not norm:
        raise ValueError("unsupported LLM provider or model; choose from /api/llm/options")
    sc = _schema_key(schema)
    sel = _public(_entry_for(norm[0], norm[1]))
    with _ACTIVE_LOCK:
        _ACTIVE_BY_SCHEMA[sc] = dict(sel)
        if sc == "public":
            _ACTIVE = dict(sel)
    return dict(sel)


def invalidate(schema: Optional[str] = None) -> None:
    global _ACTIVE
    with _ACTIVE_LOCK:
        if schema is None:
            _ACTIVE_BY_SCHEMA.clear()
            _ACTIVE = None
        else:
            _ACTIVE_BY_SCHEMA.pop(_schema_key(schema), None)
            if _schema_key(schema) == "public":
                _ACTIVE = None


def load_from_prefs(prefs: Any, *, schema: Optional[str] = None) -> Dict[str, Any]:
    """Load the active selection from saved learner_profile.prefs (or env default) for a schema."""
    global _ACTIVE
    sc = _schema_key(schema)
    sel = _selection_from_prefs(prefs)
    with _ACTIVE_LOCK:
        _ACTIVE_BY_SCHEMA[sc] = dict(sel)
        if sc == "public":
            _ACTIVE = dict(sel)
    return dict(sel)


def provider_key(provider: Any) -> str:
    """Resolve credentials for a provider from env/auth.json; never logs the key."""
    prov = str(provider or active_selection()["provider"]).strip()
    if prov == "command-code":
        return (_env("CMD_API_KEY") or _env("COMMANDCODE_API_KEY") or _env("ZIVO_CMD_API_KEY"))
    if prov == "opencode-go":
        try:
            with open(AUTH_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            key = (data.get("opencode-go") or {}).get("key") or ""
            if key:
                return str(key)
        except Exception:
            pass
        return _env("OPENCODE_API_KEY")
    if prov == "amr-link":
        return _env("AMR_LINK_API_KEY") or _env("AMR_API_KEY") or _env("ZIVO_AMR_API_KEY")
    # Extensible fallback for future providers can be added here.
    return ""


def api_key_for(provider: Any = None) -> str:
    prov = str(provider or active_selection()["provider"]).strip()
    key = provider_key(prov)
    if not key:
        if prov == "command-code":
            raise RuntimeError("command-code key missing; set CMD_API_KEY in ~/.config/zivo/llm.env")
        if prov == "opencode-go":
            raise RuntimeError("opencode-go key missing from ~/.local/share/opencode/auth.json")
        if prov == "amr-link":
            raise RuntimeError("amr-link key missing; set AMR_LINK_API_KEY in ~/.config/zivo/llm.env")
        raise RuntimeError("%s key missing" % prov)
    return key


def provider_available(provider: Any) -> bool:
    try:
        return bool(provider_key(provider))
    except Exception:
        return False


def cache_session_id(role: Any, *, provider: Any = "", model: Any = "", system: Any = "") -> str:
    """Stable, tenant-scoped session id for stateless role runs that share a prompt cache.

    The id is reused across calls for the same tenant, role, provider, model and
    system prompt file, so providers with session-affinity routing and prompt
    caching can reuse the same cached prefix. It is never used to resume a Pi
    transcript: isolated callers still create a fresh temporary session directory.
    """
    sc = _schema_key(None)
    label = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(role or "run")).strip("_.-")[:40] or "run"
    basis = "\n".join((sc, label, str(provider or ""), str(model or ""), str(system or "")))
    digest = hashlib.sha256(basis.encode("utf-8")).hexdigest()[:24]
    return label + "_" + digest


def provider_env(provider: Any, key: str) -> Dict[str, str]:
    """Child-process env vars that authenticate Pi for this provider.

    Command Code accepts prompt_cache_key and prompt_cache_retention (verified
    against the provider API), so ask Pi for the long 24h cache tier there.
    """
    prov = str(provider or "")
    if prov == "command-code":
        return {"CMD_API_KEY": key, "PI_CACHE_RETENTION": "long"}
    if prov == "amr-link":
        return {"AMR_LINK_API_KEY": key, "PI_CACHE_RETENTION": "long"}
    return {"OPENCODE_API_KEY": key}


def options() -> List[Dict[str, Any]]:
    active = active_selection()
    out = []
    for entry in CATALOG:
        item = _public(entry)
        item["available"] = bool(provider_key(entry["provider"]))
        item["active"] = bool(entry["provider"] == active["provider"] and entry["model"] == active["model"])
        out.append(item)
    return out


def catalog_public() -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    return active_selection(), options()
