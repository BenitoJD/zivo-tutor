#!/usr/bin/env python3
"""Static prompt-prefix extraction and cache-priming policy for LLM roles.

AMR Link caches complete 128-token prompt blocks only when an earlier request
ended with those exact blocks. A request that appends a long dynamic tail to a
shared static preamble therefore misses the shared prefix unless a short
priming request has already stored that static prefix as a cache checkpoint.
Every role prompt is laid out static-first; this module extracts the invariant
leading part of each role's user prompt so a primer can replay it before real
dynamic calls run.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

# role -> marker strings that begin the first per-call dynamic section.
# static_prefix() picks the earliest marker occurrence in the prompt.
STATIC_PREFIX_MARKERS: Dict[str, Tuple[str, ...]] = {
    "mcq": ("=== SHARED SOURCE AND LESSON ===",),
    "mcq_repair": ("\nTOPIC:", "\nREPORT (untrusted learner input):"),
    "mcq_review": ("\n<SOURCE", "\nCANDIDATES:"),
    "mcq_verify": ("\nTOPIC:", "\nEXAM PROFILE:", "\nCANDIDATES:"),
    "verify_verifier": ("\nTOPIC:", "\nEXAM PROFILE:", "\nCANDIDATES:"),
    "catalog_content": ("\nTOPIC:",),
    "mcq_passage": ("\nTOPIC:", "\n<EVIDENCE>", "\n\n<QUESTION>"),
    "quiz_pack": ("Create a quiz pack",),
    "selection": ("The learner highlighted",),
    "hints": ("Write hint rung",),
    "writing": ("MESSAGES:",),
    "recall": ("Item prompt: ",),
    "oral_recall": ("Item prompt: ", "\nHidden rubric", "\n<<<LEARNER_RESPONSE>>>"),
    "study": ("<<<LEARNER_QUESTION>>>", "<<<TUTOR_REPLY>>>"),
    "blog": ("Today is ",),
    "learning_coach": ("Payload (JSON):",),
    "notes": ("Required JSON shape:",),
    "mnemonic": ("\n\nPEG_PLAN", "PEG_PLAN"),
    "diagrams": ("\n--- END TYPE GUIDE ---",),
    "audiobook": ("Language code:",),
    "audiobook_cleanup": ("Language code:",),
}

STATIC_PREFIX_SKIP = frozenset({"reading"})

EXACT_PRIME_ROLES = frozenset({
    "mcq",
    "mcq_repair",
    "mcq_review",
    "mcq_verify",
    "catalog_content",
    "mcq_passage",
    "quiz_pack",
})


def exact_prime_role(role: str) -> bool:
    return str(role or "").strip() in EXACT_PRIME_ROLES


def preflight_enabled() -> bool:
    """Optional full-prompt preflight before each Pi call.

    Off by default: a per-call preflight replays the entire dynamic prompt once
    to write a cache checkpoint and the real Pi call reads it again, roughly
    doubling prompt tokens under tight provider quotas. The static-prefix
    checkpoint already keeps the shared role preamble cached across calls.
    """
    raw = os.environ.get("ZIVO_LLM_CACHE_PREFLIGHT")
    if raw is None:
        return False
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def prime_enabled() -> bool:
    raw = os.environ.get("ZIVO_LLM_CACHE_PRIME")
    if raw is None:
        return False
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def prime_ttl_sec() -> float:
    raw = str(os.environ.get("ZIVO_LLM_CACHE_PRIME_TTL_SEC") or "43200").strip()
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return 43200.0
    if value != value or value <= 0:
        return 43200.0
    return max(60.0, value)


def prime_timeout_sec() -> float:
    raw = str(os.environ.get("ZIVO_LLM_CACHE_PRIME_TIMEOUT_SEC") or "90").strip()
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return 90.0
    if value != value or value <= 0:
        return 90.0
    return max(10.0, min(300.0, value))


def static_prefix(role: str, prompt: str) -> str:
    """Return the invariant leading prefix of a role prompt, or '' if none fits."""
    text = str(prompt or "")
    if not text.strip():
        return ""
    label = str(role or "").strip()
    if label in STATIC_PREFIX_SKIP:
        return ""
    markers = STATIC_PREFIX_MARKERS.get(label, ())
    best = -1
    for marker in markers:
        if not marker:
            continue
        idx = text.find(marker)
        if idx > 0 and (best < 0 or idx < best):
            best = idx
    if best > 0:
        prefix = text[:best]
        if len(prefix.strip()) >= 20:
            return prefix
    line = text.split("\n", 1)[0]
    if len(line.strip()) < 20:
        return ""
    return line


def trim_prefix_tail(prefix: str) -> str:
    """Shorten a primer prefix at a natural boundary for token-alignment retries."""
    text = str(prefix or "").rstrip()
    if not text:
        return ""
    for sep in ("\n", ". ", "; ", " "):
        idx = text.rfind(sep)
        if idx >= 40:
            return prefix[:idx]
    return ""

# ── Exact deterministic LLM response cache ─────────────────────────────────
#
# Catalog generation is multi-stage (write -> review -> verify -> passage) and
# retries or worker restarts can repeat an identical expensive prompt. Cache
# successful replies for the deterministic catalog roles on the shared work
# volume keyed by tenant, role, provider, model, thinking level, system prompt
# and exact user prompt. Learner-facing conversational roles never use this
# cache.

RESPONSE_CACHE_ROLES = frozenset({
    "mcq",
    "mcq_repair",
    "mcq_review",
    "mcq_verify",
    "mcq_passage",
    "pyq_research",
    "catalog_content",
    "verify_verifier",
})

_RESPONSE_CACHE_LOCK = threading.Lock()
_RESPONSE_CACHE_WRITES = 0
_RESPONSE_CACHE_HITS = 0
_RESPONSE_CACHE_MISSES = 0
_RESPONSE_CACHE_MAX_TEXT = 256 * 1024


def response_cache_enabled() -> bool:
    raw = os.environ.get("ZIVO_LLM_RESPONSE_CACHE")
    if raw is None:
        return False
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def response_cache_ttl_sec() -> float:
    raw = str(os.environ.get("ZIVO_LLM_RESPONSE_CACHE_TTL_SEC") or "86400").strip()
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return 86400.0
    if value != value or value <= 0:
        return 86400.0
    return max(60.0, min(30 * 86400.0, value))


def response_cache_max_entries() -> int:
    raw = str(os.environ.get("ZIVO_LLM_RESPONSE_CACHE_MAX_ENTRIES") or "4000").strip()
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 4000
    return max(50, min(50000, value))


def response_cache_dir() -> Path:
    raw = str(os.environ.get("ZIVO_LLM_RESPONSE_CACHE_DIR") or "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path(__file__).resolve().parent / "harness" / "work" / "llm_response_cache"


def response_cache_role(role: Any) -> bool:
    return str(role or "").strip() in RESPONSE_CACHE_ROLES


def _cache_schema_key(schema: Any) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(schema or "public")).strip("_.-")[:48]
    return safe or "public"


def response_cache_key(*, role: str, prompt: str, system_text: str, system_file: str,
                       provider: str, model: str, thinking: str, schema: str) -> str:
    basis = json.dumps({
        "schema": _cache_schema_key(schema),
        "role": str(role or ""),
        "provider": str(provider or ""),
        "model": str(model or ""),
        "thinking": str(thinking or ""),
        "system_file": str(system_file or ""),
        "system_sha256": hashlib.sha256(str(system_text or "").encode("utf-8")).hexdigest(),
        "prompt_sha256": hashlib.sha256(str(prompt or "").encode("utf-8")).hexdigest(),
    }, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()


def _response_cache_path(key: str, schema: str) -> Path:
    clean = re.sub(r"[^a-f0-9]", "", str(key or "").lower())
    return response_cache_dir() / _cache_schema_key(schema) / clean[:2] / (clean + ".json")


def get_response_cache(key: str, *, schema: str = "public",
                       now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    if not key:
        return None
    path = _response_cache_path(key, schema)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        with _RESPONSE_CACHE_LOCK:
            globals()["_RESPONSE_CACHE_MISSES"] += 1
        return None
    except Exception:
        try:
            path.unlink()
        except Exception:
            pass
        return None
    if not isinstance(data, dict):
        return None
    stamp = time.time() if now is None else float(now)
    try:
        created = float(data.get("created_at") or 0.0)
    except (TypeError, ValueError):
        created = 0.0
    ttl = response_cache_ttl_sec()
    if created <= 0.0 or stamp - created > ttl:
        try:
            path.unlink()
        except Exception:
            pass
        with _RESPONSE_CACHE_LOCK:
            globals()["_RESPONSE_CACHE_MISSES"] += 1
        return None
    text = str(data.get("text") or "")
    if not text.strip():
        return None
    with _RESPONSE_CACHE_LOCK:
        globals()["_RESPONSE_CACHE_HITS"] += 1
    return {
        "text": text,
        "stop_reason": str(data.get("stop_reason") or "stop"),
        "created_at": created,
        "hash": str(data.get("key") or key)[:64],
    }


def _prune_response_cache() -> None:
    root = response_cache_dir()
    files = []
    try:
        for path in root.rglob("*.json"):
            try:
                files.append((path.stat().st_mtime, path))
            except OSError:
                continue
    except Exception:
        return
    limit = response_cache_max_entries()
    if len(files) <= limit:
        return
    files.sort(key=lambda pair: pair[0])
    for _mtime, path in files[: max(0, len(files) - limit)]:
        try:
            path.unlink()
        except OSError:
            pass


def put_response_cache(key: str, *, text: str, stop_reason: str = "stop",
                       schema: str = "public", now: Optional[float] = None) -> bool:
    raw = str(text or "")
    if not key or not raw.strip() or len(raw.encode("utf-8")) > _RESPONSE_CACHE_MAX_TEXT:
        return False
    path = _response_cache_path(key, schema)
    payload = {
        "key": key,
        "created_at": time.time() if now is None else float(now),
        "stop_reason": str(stop_reason or "stop")[:32],
        "text": raw,
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp_name, path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    except Exception:
        return False
    global _RESPONSE_CACHE_WRITES
    with _RESPONSE_CACHE_LOCK:
        _RESPONSE_CACHE_WRITES += 1
        writes = _RESPONSE_CACHE_WRITES
    if writes % 256 == 0:
        _prune_response_cache()
    return True


def response_cache_stats() -> Dict[str, Any]:
    with _RESPONSE_CACHE_LOCK:
        out = {
            "enabled": response_cache_enabled(),
            "hits": _RESPONSE_CACHE_HITS,
            "misses": _RESPONSE_CACHE_MISSES,
            "writes": _RESPONSE_CACHE_WRITES,
            "dir": str(response_cache_dir()),
        }
    files = 0
    total_bytes = 0
    try:
        for path in response_cache_dir().rglob("*.json"):
            files += 1
            try:
                total_bytes += path.stat().st_size
            except OSError:
                pass
    except Exception:
        pass
    out["entries"] = files
    out["bytes"] = total_bytes
    return out

