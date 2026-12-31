#!/usr/bin/env python3
"""LLM provider/model catalog and active selection for Zivo.

Every LLM call in Zivo uses the Open Design / AMR Link DeepSeek Flash Eco model:

  * amr-link - AMR Link gateway, deepseek-v4.1-flash-eco-1214

The active selection is always AMR Link. Legacy environment values or saved
learner_profile prefs that still mention command-code/opencode-go are ignored
and resolve to AMR Link, so no path can drift to another LLM provider.

Provider credentials are read from the environment (never stored in the repo):
  * amr-link -> AMR_LINK_API_KEY (or AMR_API_KEY / ZIVO_AMR_API_KEY)
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import tenant as _tenant

AUTH_FILE = Path.home() / ".local" / "share" / "opencode" / "auth.json"

CATALOG: Tuple[Dict[str, Any], ...] = (
    {
        "id": "amr-link|deepseek-v4.1-flash-eco-1214",
        "provider": "amr-link",
        "model": "deepseek-v4.1-flash-eco-1214",
        "plan": "AMR Link",
        "label": "DeepSeek V4.1 Flash Eco 1214",
        "title": "AMR Link - DeepSeek V4.1 Flash Eco 1214",
        "note": "Open Design DeepSeek V4.1 Flash Eco endpoint through the AMR Link gateway.",
        "key_env": "AMR_LINK_API_KEY",
    },
)

DEFAULT_PROVIDER = "amr-link"
DEFAULT_MODEL = "deepseek-v4.1-flash-eco-1214"
LEGACY_PROVIDER = DEFAULT_PROVIDER
LEGACY_MODEL = DEFAULT_MODEL
AMR_LINK_BASE_URL = "https://amr-link.open-design.ai/v1"
GATEWAY_URL_ENV = "ZIVO_LLM_GATEWAY_URL"
GATEWAY_TOKEN_ENV = "ZIVO_LLM_GATEWAY_TOKEN"
GATEWAY_PLACEHOLDER_KEY = "zivo-llm-gateway"
_PI_AGENT_LOCK = threading.Lock()
_PI_AGENT_FALLBACKS: Dict[str, Path] = {}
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
    """Always resolve to AMR Link DeepSeek Flash Eco.

    Legacy provider values in env or saved prefs are intentionally ignored so
    every LLM path uses the Open Design model.
    """
    provider = _env("ZIVO_LLM_PROVIDER") or _env("ZIVO_PI_PROVIDER") or DEFAULT_PROVIDER
    model = _env("ZIVO_LLM_MODEL") or _env("ZIVO_PI_MODEL") or DEFAULT_MODEL
    norm = normalize(provider, model)
    if not norm:
        norm = normalize(DEFAULT_PROVIDER, DEFAULT_MODEL)
    if not norm:
        norm = (DEFAULT_PROVIDER, DEFAULT_MODEL)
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


def gateway_url() -> str:
    """Base URL of the local LLM key-failover gateway, or empty when running direct."""
    return _env(GATEWAY_URL_ENV).rstrip("/")


def gateway_token() -> str:
    """Optional shared token clients present to the LLM gateway."""
    return _env(GATEWAY_TOKEN_ENV)


def gateway_enabled() -> bool:
    return bool(gateway_url())


def provider_base_url(provider: Any = None) -> str:
    """Upstream base URL for a provider, routed through the gateway when configured."""
    prov = str(provider or active_selection()["provider"]).strip()
    if prov in ("amr-link", DEFAULT_PROVIDER):
        return gateway_url() or AMR_LINK_BASE_URL
    return ""


def provider_key(provider: Any) -> str:
    """Resolve credentials for AMR Link; never logs the key.

    When ZIVO_LLM_GATEWAY_URL is set, clients authenticate with the gateway
    token (or a placeholder) and the gateway injects the real pooled key.
    """
    prov = str(provider or active_selection()["provider"]).strip()
    if prov in ("amr-link", DEFAULT_PROVIDER):
        if gateway_url():
            return gateway_token() or GATEWAY_PLACEHOLDER_KEY
        return _env("AMR_LINK_API_KEY") or _env("AMR_API_KEY") or _env("ZIVO_AMR_API_KEY")
    return ""


def api_key_for(provider: Any = None) -> str:
    prov = str(provider or active_selection()["provider"]).strip()
    key = provider_key(prov)
    if not key:
        raise RuntimeError("amr-link key missing; set AMR_LINK_API_KEY in ~/.config/zivo/llm.env")
    return key


def provider_available(provider: Any) -> bool:
    try:
        return bool(provider_key(provider))
    except Exception:
        return False


def _agent_dir_uses_gateway(path: Path, gateway: str) -> bool:
    """True only when a prepared agent directory is readable and points every provider at the gateway."""
    try:
        data = json.loads((path / "models.json").read_text(encoding="utf-8"))
    except Exception:
        return False
    providers = data.get("providers") if isinstance(data, dict) else None
    if not isinstance(providers, dict) or not providers:
        return False
    wanted = str(gateway or "").rstrip("/")
    checked = 0
    for entry in providers.values():
        if not isinstance(entry, dict) or "baseUrl" not in entry:
            continue
        checked += 1
        if str(entry.get("baseUrl") or "").rstrip("/") != wanted:
            return False
    return checked > 0


def pi_agent_dir(base_dir: Any = None) -> Path:
    """Pi agent directory whose models.json points at the LLM gateway when configured.

    Keep harness/agent/models.json pointing at AMR Link directly for local
    development and tests. When ZIVO_LLM_GATEWAY_URL is set, materialize a
    small cached copy (settings/auth plus a rewritten models.json) under the
    system temp directory and hand that directory to Pi via --agent-dir.

    The gateway path never silently falls back to the direct provider URL:
    when the gateway is configured, a directory that points somewhere else
    would send the gateway placeholder key upstream and fail every call with
    401 invalid_api_key. If the shared cache location is unusable (for example
    owned by another uid or left corrupt), a private fallback cache is created.
    """
    base = Path(base_dir) if base_dir is not None else (Path(__file__).resolve().parent / "harness" / "agent")
    gw = gateway_url()
    models_src = base / "models.json"
    if not gw or not models_src.is_file():
        return base
    try:
        st = models_src.stat()
        basis = "%s|%s|%d|%d|%s" % (str(base), str(models_src.resolve()), st.st_mtime_ns, st.st_size, gw)
        key = hashlib.sha256(basis.encode("utf-8")).hexdigest()[:16]
        # Containers can be inspected by a different uid (for example a root
        # deploy verification step) before the unprivileged worker starts. Give
        # every uid its own cache directory with world-readable files so one
        # user's cache never blocks the real worker.
        target = Path(tempfile.gettempdir()) / ("zivo-pi-agent-%d-%s" % (os.getuid(), key))
        if _agent_dir_uses_gateway(target, gw):
            return target
        cached = _PI_AGENT_FALLBACKS.get(key)
        if cached is not None and _agent_dir_uses_gateway(cached, gw):
            return cached
        with _PI_AGENT_LOCK:
            if _agent_dir_uses_gateway(target, gw):
                return target
            cached = _PI_AGENT_FALLBACKS.get(key)
            if cached is not None and _agent_dir_uses_gateway(cached, gw):
                return cached
            data = json.loads(models_src.read_text(encoding="utf-8"))
            providers = data.get("providers") if isinstance(data, dict) else None
            if not isinstance(providers, dict) or not providers:
                raise RuntimeError("Pi agent models.json has no providers to route through the LLM gateway")
            for entry in providers.values():
                if isinstance(entry, dict) and "baseUrl" in entry:
                    entry["baseUrl"] = gw
            staging = Path(tempfile.mkdtemp(prefix="zivo-pi-agent-%d-" % os.getuid()))
            keep_staging = False
            try:
                for item in base.iterdir():
                    if item.name == "models.json" or not item.is_file():
                        continue
                    shutil.copy2(item, staging / item.name)
                (staging / "models.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
                try:
                    os.chmod(staging, 0o755)
                    for copy in staging.iterdir():
                        os.chmod(copy, 0o644)
                except OSError:
                    pass
                result = target
                try:
                    os.rename(staging, target)
                except OSError:
                    if _agent_dir_uses_gateway(target, gw):
                        result = target
                    else:
                        # Keep the private staging cache when the shared target
                        # is corrupt, unwritable, or owned by another uid.
                        keep_staging = True
                        _PI_AGENT_FALLBACKS[key] = staging
                        result = staging
                        print("[llm] pi agent cache %s is unusable; using %s" % (target, staging), flush=True)
                if not _agent_dir_uses_gateway(result, gw):
                    raise RuntimeError("Pi agent directory is not routed through the LLM gateway")
                return result
            finally:
                if not keep_staging:
                    shutil.rmtree(staging, ignore_errors=True)
    except Exception as exc:
        if isinstance(exc, RuntimeError) and "LLM gateway" in str(exc):
            raise
        raise RuntimeError("Pi agent directory for LLM gateway %s could not be prepared: %s" % (
            gw, str(exc)[:240])) from exc


def cache_session_id(role: Any, *, provider: Any = "", model: Any = "", system: Any = "") -> str:
    """Stable, tenant-scoped session id for stateless role runs that share a prompt cache.

    The id is reused across calls for the same tenant, role, provider, model and
    system prompt file, so providers with session-affinity routing and prompt
    caching can reuse the same cached prefix. It is never used to resume a Pi
    transcript: isolated callers still create a fresh temporary session directory.
    """
    sc = _schema_key(None)
    label = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(role or "run")).strip("_.-")[:39] or "run"
    basis = "\n".join((sc, label, str(provider or ""), str(model or ""), str(system or "")))
    digest = hashlib.sha256(basis.encode("utf-8")).hexdigest()[:24]
    return label + "_" + digest


def provider_env(provider: Any, key: str) -> Dict[str, str]:
    """Child-process env vars that authenticate Pi for AMR Link.

    AMR Link accepts prompt_cache_key and prompt_cache_retention (verified
    against the gateway), so ask Pi for the long 24h cache tier everywhere.
    """
    return {"AMR_LINK_API_KEY": key, "PI_CACHE_RETENTION": "long"}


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
