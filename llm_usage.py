#!/usr/bin/env python3
"""Canonical LLM token and prompt-cache usage normalization.

Every LLM path in Zivo (Pi tutor and isolated roles, diagrams, direct HTTP
adapters, catalog jobs and the key-failover gateway) reports usage through this
module so cache read and cache write tokens have one meaning everywhere.

Canonical buckets are mutually exclusive and additive:

    prompt_tokens = input_tokens + cache_read_tokens + cache_write_tokens
    total_tokens  = prompt_tokens + output_tokens (+ reasoning when reported
                    separately by a provider summary)

`input_tokens` counts uncached prompt tokens that were not written to the
prompt cache. `cache_read_tokens` counts prompt tokens served from the cache.
`cache_write_tokens` counts prompt tokens written into the cache.

Provider shapes handled:

* Pi raw usage: `{input, output, cacheRead, cacheWrite, reasoning, totalTokens,
  cost}` and Zivo's own summary shape (`input_tokens`, `cache_read_tokens`, ...).
* OpenAI Chat Completions / OpenDesign Router: inclusive `prompt_tokens` with
  `prompt_tokens_details.cached_tokens` (or `cached_read_tokens`,
  `cache_read_tokens`), optional `cache_write_tokens` / `cached_write_tokens`,
  DeepSeek `prompt_cache_hit_tokens` / `prompt_cache_miss_tokens`, and
  `completion_tokens_details.reasoning_tokens`.
* OpenAI Responses: inclusive `input_tokens` with `input_tokens_details`
  (`cached_tokens`, `cache_write_tokens`) and `output_tokens_details`.
* Anthropic / DeepSeek Messages: exclusive `input_tokens`,
  `cache_read_input_tokens`, `cache_creation_input_tokens`.
* Gemini `usageMetadata`.

AMR Link (DeepSeek V4.1 Flash Eco) uses implicit prefix caching and does not
report a separate cache-write counter. When `implicit_cache` is true and a
provider shape has cache-read accounting but no positive write count, uncached
prompt tokens that populate the cache are recorded as `cache_write_tokens`
(the additive Anthropic-style model) instead of disappearing into uncached
input. Explicit provider write counts always win when present.
"""
from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

SUMMARY_KEYS = (
    "input_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "output_tokens",
    "reasoning_tokens",
    "total_tokens",
    "cache_hit_rate",
    "cost_usd",
)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _int(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    try:
        return max(0, int(float(value)))
    except (TypeError, ValueError, OverflowError):
        return 0


def _float(value: Any) -> float:
    if isinstance(value, bool) or value is None:
        return 0.0
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if out != out or out in (float("inf"), float("-inf")):
        return 0.0
    return max(0.0, out)


def _first_int(sources: Any, keys: tuple) -> Optional[int]:
    for src in sources:
        if not isinstance(src, Mapping):
            continue
        for key in keys:
            if key in src and src.get(key) is not None:
                return _int(src.get(key))
    return None


def _cost_usd(data: Mapping[str, Any]) -> float:
    for key in ("cost_usd", "total_cost", "cost_total"):
        if key in data and data.get(key) is not None:
            return _float(data.get(key))
    cost = data.get("cost")
    if isinstance(cost, Mapping):
        for key in ("total", "usd", "cost"):
            if key in cost and cost.get(key) is not None:
                return _float(cost.get(key))
        parts = [_float(cost.get(key)) for key in ("input", "output", "cacheRead", "cacheWrite")]
        return sum(parts)
    if isinstance(cost, (int, float)) and not isinstance(cost, bool):
        return _float(cost)
    return 0.0


def _split_inclusive(
    total_prompt: int,
    cache_read: int,
    cache_write: Optional[int],
    implicit_cache: bool,
) -> tuple:
    """Split an inclusive prompt-token total into uncached input and cache write."""
    total_prompt = max(0, int(total_prompt))
    cache_read = max(0, min(int(cache_read), total_prompt))
    remaining = max(0, total_prompt - cache_read)
    if cache_write is None:
        if implicit_cache:
            return 0, remaining
        return remaining, 0
    cache_write = max(0, min(int(cache_write), remaining))
    uncached = max(0, remaining - cache_write)
    if implicit_cache and cache_write == 0 and uncached > 0:
        # Implicit prefix caches (DeepSeek / AMR Link) turn uncached prompt
        # tokens into the cache entry for the next turn.
        return 0, uncached
    return uncached, cache_write


def _summary(
    input_tokens: int,
    cache_read_tokens: int,
    cache_write_tokens: int,
    output_tokens: int,
    reasoning_tokens: int,
    total_tokens: int,
    cost_usd: float,
) -> Dict[str, Any]:
    inp = max(0, int(input_tokens))
    read = max(0, int(cache_read_tokens))
    write = max(0, int(cache_write_tokens))
    out = max(0, int(output_tokens))
    reasoning = max(0, int(reasoning_tokens))
    prompt = inp + read + write
    total = int(total_tokens) if total_tokens else prompt + out
    if total < prompt + out:
        total = prompt + out
    return {
        "input_tokens": inp,
        "cache_read_tokens": read,
        "cache_write_tokens": write,
        "output_tokens": out,
        "reasoning_tokens": reasoning,
        "total_tokens": total,
        "cache_hit_rate": round(100.0 * read / prompt, 1) if prompt else 0.0,
        "cost_usd": round(cost_usd, 8),
    }


def _gemini_usage(meta: Mapping[str, Any], implicit_cache: bool, data: Mapping[str, Any]) -> Dict[str, Any]:
    total_prompt = _int(meta.get("promptTokenCount") or meta.get("prompt_token_count"))
    read = _int(meta.get("cachedContentTokenCount") or meta.get("cached_content_token_count"))
    out = _int(meta.get("candidatesTokenCount") or meta.get("candidates_token_count"))
    reasoning = _int(meta.get("thoughtsTokenCount") or meta.get("thoughts_token_count"))
    inp, write = _split_inclusive(total_prompt, read, None, implicit_cache)
    total = _int(meta.get("totalTokenCount") or meta.get("total_token_count")) or (total_prompt + out)
    return _summary(inp, read, write, out, reasoning, total, _cost_usd(data))


def normalize_usage(raw: Any, *, implicit_cache: bool = True) -> Dict[str, Any]:
    """Return the canonical cache-aware summary for any supported usage payload."""
    data = _mapping(raw)
    if not data:
        return _summary(0, 0, 0, 0, 0, 0, 0.0)

    meta = data.get("usageMetadata")
    if isinstance(meta, Mapping):
        return _gemini_usage(meta, implicit_cache, data)

    prompt_details = _mapping(data.get("prompt_tokens_details"))
    input_details = _mapping(data.get("input_tokens_details"))
    completion_details = _mapping(data.get("completion_tokens_details"))
    output_details = _mapping(data.get("output_tokens_details"))

    # Anthropic / DeepSeek Messages exclusive schema.
    if any(k in data for k in ("cache_read_input_tokens", "cache_creation_input_tokens")):
        inp = _int(data.get("input_tokens"))
        read = _int(data.get("cache_read_input_tokens"))
        write = _int(data.get("cache_creation_input_tokens"))
        out = _int(data.get("output_tokens"))
        reasoning = _int(data.get("reasoning_tokens")) or _first_int(
            (output_details, completion_details), ("reasoning_tokens", "reasoning")
        ) or 0
        if implicit_cache and write == 0 and inp > 0:
            write, inp = inp, 0
        total = _int(data.get("total_tokens")) or (inp + read + write + out)
        return _summary(inp, read, write, out, reasoning, total, _cost_usd(data))

    # OpenAI Responses inclusive schema (input_tokens + input_tokens_details).
    if ("input_tokens_details" in data or "output_tokens_details" in data) and "input_tokens" in data and "prompt_tokens" not in data:
        total_prompt = _int(data.get("input_tokens"))
        read = _first_int(
            (input_details, data),
            ("cached_tokens", "cached_read_tokens", "cache_read_tokens", "cache_read_input_tokens"),
        ) or 0
        write_raw = _first_int(
            (input_details, data),
            ("cache_write_tokens", "cached_write_tokens", "cache_creation_input_tokens",
             "prompt_cache_write_tokens"),
        )
        inp, write = _split_inclusive(total_prompt, read, write_raw, implicit_cache)
        out = _int(data.get("output_tokens"))
        reasoning = _first_int(
            (output_details, completion_details, data),
            ("reasoning_tokens", "reasoning"),
        ) or 0
        total = _int(data.get("total_tokens")) or (total_prompt + out)
        return _summary(inp, read, write, out, reasoning, total, _cost_usd(data))

    # Pi raw usage schema.
    pi_raw = (
        ("cacheRead" in data or "cacheWrite" in data or "cache_read" in data or "cache_write" in data
         or ("input" in data and "output" in data and "prompt_tokens" not in data
             and "input_tokens" not in data))
    )
    if pi_raw:
        inp = _int(data.get("input"))
        read = _int(data.get("cacheRead") if "cacheRead" in data else data.get("cache_read"))
        write = _int(data.get("cacheWrite") if "cacheWrite" in data else data.get("cache_write"))
        out = _int(data.get("output"))
        reasoning = _int(data.get("reasoning"))
        if implicit_cache and write == 0 and inp > 0:
            write, inp = inp, 0
        total = _int(data.get("totalTokens") or data.get("total_tokens")) or (inp + read + write + out + reasoning)
        return _summary(inp, read, write, out, reasoning, total, _cost_usd(data))

    # OpenAI Chat Completions / OpenDesign Router inclusive schema.
    if any(k in data for k in (
        "prompt_tokens", "completion_tokens", "prompt_tokens_details", "completion_tokens_details",
        "prompt_cache_hit_tokens", "prompt_cache_miss_tokens",
    )):
        total_prompt = _int(data.get("prompt_tokens") or data.get("input_tokens"))
        read = _first_int(
            (prompt_details, data),
            ("cached_tokens", "cached_read_tokens", "cache_read_tokens", "cache_read_input_tokens",
             "prompt_cache_hit_tokens"),
        ) or 0
        write_raw = _first_int(
            (prompt_details, data),
            ("cache_write_tokens", "cached_write_tokens", "cache_creation_input_tokens",
             "prompt_cache_write_tokens"),
        )
        inp, write = _split_inclusive(total_prompt, read, write_raw, implicit_cache)
        out = _int(data.get("completion_tokens") or data.get("output_tokens"))
        reasoning = _first_int(
            (completion_details, output_details, data),
            ("reasoning_tokens", "reasoning"),
        ) or 0
        total = _int(data.get("total_tokens")) or (total_prompt + out)
        return _summary(inp, read, write, out, reasoning, total, _cost_usd(data))

    # Zivo / Pi compact summary schema (already exclusive and additive).
    inp = _int(data.get("input_tokens") if "input_tokens" in data else data.get("input"))
    read = _int(data.get("cache_read_tokens") if "cache_read_tokens" in data else data.get("cacheRead"))
    write = _int(data.get("cache_write_tokens") if "cache_write_tokens" in data else data.get("cacheWrite"))
    out = _int(data.get("output_tokens") if "output_tokens" in data else data.get("output"))
    reasoning = _int(data.get("reasoning_tokens") if "reasoning_tokens" in data else data.get("reasoning"))
    total = _int(data.get("total_tokens") or data.get("totalTokens")) or (inp + read + write + out + reasoning)
    return _summary(inp, read, write, out, reasoning, total, _cost_usd(data))


def cache_response(summary: Any) -> Dict[str, Any]:
    """Map one canonical usage summary onto Zivo's stable /api/chat cache shape."""
    s = normalize_usage(summary, implicit_cache=False) if summary else _summary(0, 0, 0, 0, 0, 0, 0.0)
    inp = int(s.get("input_tokens") or 0)
    read = int(s.get("cache_read_tokens") or 0)
    write = int(s.get("cache_write_tokens") or 0)
    prompt = inp + read + write
    return {
        "prompt_tokens": prompt,
        "cached_tokens": read,
        "uncached_tokens": prompt - read,
        "cache_hit_rate": s.get("cache_hit_rate", 0.0),
        "completion_tokens": int(s.get("output_tokens") or 0),
        "reasoning_tokens": int(s.get("reasoning_tokens") or 0),
        "input_tokens": inp,
        "cache_read_tokens": read,
        "cache_write_tokens": write,
        "cost_usd": s.get("cost_usd", 0.0),
    }


def raw_pi_usage(summary: Any) -> Dict[str, Any]:
    """Convert one canonical summary back to Pi's raw accounting shape."""
    s = normalize_usage(summary, implicit_cache=False) if summary else _summary(0, 0, 0, 0, 0, 0, 0.0)
    return {
        "input": int(s.get("input_tokens") or 0),
        "output": int(s.get("output_tokens") or 0),
        "cacheRead": int(s.get("cache_read_tokens") or 0),
        "cacheWrite": int(s.get("cache_write_tokens") or 0),
        "reasoning": int(s.get("reasoning_tokens") or 0),
        "totalTokens": int(s.get("total_tokens") or 0),
        "cost": {"total": round(float(s.get("cost_usd") or 0.0), 8)},
    }
