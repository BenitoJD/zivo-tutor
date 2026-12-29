#!/usr/bin/env python3
"""Shared helpers for bulk MCQ Studio generation.

Bulk generation runs as native ETA DAGs (``eta/workflows/mcq_group.py``) across
IO workers with checkpoint state stored in the tenant database.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Optional

import tutor_harness

HANDLER_KIND = "mcq_generate"
CHUNK_TIMEOUT_DEFAULT = 180.0


def ensure_handlers() -> bool:
    """Keep the native ETA IO handlers registered for MCQ submissions."""
    try:
        import eta.handlers.io  # noqa: F401
    except Exception:
        pass
    return True


def _chunk_timeout() -> float:
    raw = str(os.environ.get("ZIVO_MCQ_CHUNK_TIMEOUT") or "").strip()
    try:
        val = float(raw) if raw else CHUNK_TIMEOUT_DEFAULT
    except (TypeError, ValueError):
        val = CHUNK_TIMEOUT_DEFAULT
    if val != val or val <= 0:
        val = CHUNK_TIMEOUT_DEFAULT
    return max(5.0, min(val, 600.0))


def _run_seq_from_key(dedupe_key: Any, pack_id: int) -> Optional[int]:
    m = re.fullmatch(r"mcq:%d:r(\d{1,6})" % int(pack_id), str(dedupe_key or "").strip())
    if not m:
        return None
    n = int(m.group(1))
    return n if n >= 1 else None


def _usage_summary(raw: Any) -> Dict[str, Any]:
    out = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0,
           "cache_write_tokens": 0, "reasoning_tokens": 0, "total_tokens": 0,
           "cost_usd": 0.0}
    if isinstance(raw, dict):
        try:
            fn = getattr(tutor_harness, "summarize_pi_usage", None)
            s = fn(raw) if callable(fn) else None
            if isinstance(s, dict):
                for k in out:
                    if k in s:
                        out[k] = s[k]
                return out
        except Exception:
            pass
        inp = int(raw.get("input") or raw.get("input_tokens") or 0)
        out_t = int(raw.get("output") or raw.get("output_tokens") or 0)
        cr = int(raw.get("cacheRead") or raw.get("cache_read_tokens") or 0)
        cw = int(raw.get("cacheWrite") or raw.get("cache_write_tokens") or 0)
        rea = int(raw.get("reasoning") or raw.get("reasoning_tokens") or 0)
        cost = raw.get("cost")
        cost_v = 0.0
        if isinstance(cost, dict):
            try:
                cost_v = float(cost.get("total") or 0.0)
            except (TypeError, ValueError):
                cost_v = 0.0
        out.update({"input_tokens": inp, "output_tokens": out_t, "cache_read_tokens": cr,
                    "cache_write_tokens": cw, "reasoning_tokens": rea,
                    "total_tokens": int(raw.get("totalTokens") or inp + out_t + cr + cw + rea),
                    "cost_usd": round(cost_v, 8)})
    return out


def _add_usage(acc: Dict[str, Any], part: Dict[str, Any]) -> None:
    for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens",
              "reasoning_tokens", "total_tokens"):
        try:
            acc[k] = int(acc.get(k) or 0) + int(part.get(k) or 0)
        except (TypeError, ValueError):
            acc[k] = int(acc.get(k) or 0)
    try:
        acc["cost_usd"] = round(float(acc.get("cost_usd") or 0.0) + float(part.get("cost_usd") or 0.0), 8)
    except (TypeError, ValueError):
        pass


def _state(meta: Dict[str, Any], **updates: Any) -> Dict[str, Any]:
    base = dict(meta.get("mcq") if isinstance(meta.get("mcq"), dict) else {})
    base.update(updates)
    return base
