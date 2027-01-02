#!/usr/bin/env python3
"""Thread-safe multi-key pool with automatic failover and cooldown state.

Used by llm_gateway.py to route one upstream provider across one or more API
keys. A key is sent to cooldown when the upstream rejects it for rate limiting,
quota exhaustion, invalid authentication or a transient server error, and
becomes eligible again automatically when the cooldown expires. Raw keys are
never logged or included in snapshots.

Configuration (read by KeyPool.from_env):
  AMR_LINK_API_KEYS          comma/whitespace separated key list (primary pool)
  AMR_LINK_API_KEY           single-key alias (also AMR_API_KEY, ZIVO_AMR_API_KEY)
  ZIVO_LLM_KEYS_FILE         optional text file with one key per line
  ZIVO_LLM_KEY_STRATEGY      sticky (default) or round_robin
  ZIVO_LLM_KEY_RATE_LIMIT_COOLDOWN  seconds to cool a 429 key without Retry-After (45)
  ZIVO_LLM_KEY_QUOTA_COOLDOWN       seconds to cool a quota/402 key (3600)
  ZIVO_LLM_KEY_AUTH_COOLDOWN        seconds to cool a 401/403 key (1800)
  ZIVO_LLM_KEY_TRANSIENT_COOLDOWN   seconds to cool a 5xx key (10)
  ZIVO_LLM_KEY_MAX_COOLDOWN         upper bound for any cooldown (86400)
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

KEY_LIST_ENV = "AMR_LINK_API_KEYS"
KEY_ENV_ALIASES = ("AMR_LINK_API_KEY", "AMR_API_KEY", "ZIVO_AMR_API_KEY")
KEY_FILE_ENV = "ZIVO_LLM_KEYS_FILE"

DEFAULT_RATE_LIMIT_COOLDOWN = 45.0
DEFAULT_QUOTA_COOLDOWN = 3600.0
DEFAULT_AUTH_COOLDOWN = 1800.0
DEFAULT_TRANSIENT_COOLDOWN = 10.0
DEFAULT_MAX_COOLDOWN = 86400.0
VALID_STRATEGIES = ("sticky", "round_robin")

# Upstream status codes that indicate the current key (or upstream) should be
# bypassed in favour of the next key.
RETRYABLE_STATUSES = frozenset({401, 402, 403, 408, 429, 500, 502, 503, 504, 529})

_QUOTA_HINTS = (
    "insufficient_quota",
    "quota",
    "exceeded your current quota",
    "billing",
    "credit balance",
    "credits",
    "balance",
    "daily limit",
    "monthly limit",
    "usage limit",
    "limit exhausted",
    "limit reached",
    "limit exceeded",
    "exceeded your limit",
    "exceeded limit",
    "exhausted",
    "out of credits",
    "payment required",
    "plan limit",
)
_RATE_HINTS = ("rate limit", "rate_limit", "too many requests", "requests per", "tokens per", "rpm", "tpm")
_SEPARATORS = re.compile(r"[\s,;]+")
_PLACEHOLDER_PREFIXES = ("REPLACE", "YOUR_", "<", "${", "CHANGE_ME")
_MAX_BODY_CHARS = 4096
_DURATION_PART = re.compile(r"(\d+(?:\.\d+)?)(ms|s|m|h)")
_DURATION_SCALE = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}


def _parse_duration(raw: str) -> Optional[float]:
    """Parse '1s', '1m30s', '500ms' style resets; return seconds or None."""
    text = str(raw or "").strip().lower()
    if not text:
        return None
    try:
        return max(0.0, float(text))
    except (TypeError, ValueError):
        pass
    matches = _DURATION_PART.findall(text)
    if not matches or "".join(num + unit for num, unit in matches) != text.replace(" ", ""):
        return None
    return sum(float(num) * _DURATION_SCALE[unit] for num, unit in matches)


def parse_keys(raw: Any) -> List[str]:
    """Parse a key list from a string/list, dropping blanks, duplicates and placeholders."""
    if raw is None:
        return []
    if isinstance(raw, (list, tuple, set)):
        items = list(raw)
    else:
        items = _SEPARATORS.split(str(raw))
    out: List[str] = []
    seen: Set[str] = set()
    for item in items:
        key = str(item or "").strip().strip("'\"")
        if not key or len(key) < 4:
            continue
        upper = key.upper()
        if upper.startswith(_PLACEHOLDER_PREFIXES):
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out


def _read_key_file(path: Path) -> List[str]:
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        return []
    out: List[str] = []
    for raw in text.splitlines():
        line = str(raw or "").strip()
        if not line or line.startswith("#"):
            continue
        out.extend(parse_keys(line))
    return out


def load_keys_from_env(env: Optional[Mapping[str, str]] = None) -> List[str]:
    """Collect keys from the primary list, singular aliases and optional key file."""
    src: Mapping[str, str] = os.environ if env is None else env
    candidates: List[str] = []
    candidates.extend(parse_keys(src.get(KEY_LIST_ENV, "")))
    for name in KEY_ENV_ALIASES:
        candidates.extend(parse_keys(src.get(name, "")))
    file_name = str(src.get(KEY_FILE_ENV, "") or "").strip()
    if file_name:
        candidates.extend(_read_key_file(Path(file_name).expanduser()))
    return parse_keys(candidates)


def _fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]


def _env_float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = str(env.get(name, "") or "").strip()
    if not raw:
        return default
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return default
    return val if val > 0 else default


def _header_value(headers: Any, name: str) -> Optional[str]:
    if not headers:
        return None
    target = name.lower()
    try:
        items = headers.items()
    except Exception:
        return None
    for key, value in items:
        if str(key).lower() == target:
            text = str(value).strip()
            return text or None
    return None


def parse_retry_after(headers: Any, wall_now: Optional[float] = None) -> Optional[float]:
    """Seconds requested by Retry-After or common rate-limit reset headers."""
    if not headers:
        return None
    raw = _header_value(headers, "Retry-After")
    if raw:
        try:
            return max(0.0, float(raw))
        except (TypeError, ValueError):
            pass
        duration = _parse_duration(raw)
        if duration is not None:
            return duration
        try:
            dt = parsedate_to_datetime(raw)
            if dt is not None:
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                now = time.time() if wall_now is None else wall_now
                return max(0.0, dt.timestamp() - now)
        except Exception:
            pass
    now = time.time() if wall_now is None else wall_now
    # Common ratelimit-reset variants: relative seconds or unix epoch seconds.
    for name in (
        "x-ratelimit-reset-requests",
        "x-ratelimit-reset-tokens",
        "x-ratelimit-reset",
        "ratelimit-reset",
        "x-rate-limit-reset",
    ):
        raw = _header_value(headers, name)
        if not raw:
            continue
        parsed = _parse_duration(raw)
        if parsed is None:
            continue
        val = parsed
        if val > 10_000_000_000:  # epoch milliseconds
            val = val / 1000.0
        if val > 1_000_000_000:  # epoch seconds
            val = max(0.0, val - now)
        if val >= 0:
            return val
    return None


def _body_text(body: Any) -> str:
    if body is None:
        return ""
    if isinstance(body, (bytes, bytearray)):
        text = bytes(body[:_MAX_BODY_CHARS * 2]).decode("utf-8", "replace")
    else:
        text = str(body)
    return text[:_MAX_BODY_CHARS].lower()


def _failure_detail(body: Any) -> str:
    """Short sanitized provider error code/message for operational status."""
    if body is None:
        return ""
    try:
        if isinstance(body, (bytes, bytearray)):
            raw = bytes(body[:_MAX_BODY_CHARS * 2]).decode("utf-8", "replace")
        else:
            raw = str(body)
        data = json.loads(raw)
        chunks: List[str] = []
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict):
                chunks.extend([str(err.get("code") or ""), str(err.get("message") or "")])
            elif isinstance(err, str):
                chunks.append(err)
            chunks.extend([str(data.get("code") or ""), str(data.get("message") or "")])
        text = " ".join(c for c in chunks if c).strip()
    except Exception:
        text = str(body if not isinstance(body, (bytes, bytearray)) else "")
    text = re.sub(r"[^A-Za-z0-9_ .:-]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:100]


def _has_quota_hint(text: str) -> bool:
    return bool(text) and any(hint in text for hint in _QUOTA_HINTS)


def _has_rate_hint(text: str) -> bool:
    return bool(text) and any(hint in text for hint in _RATE_HINTS)


@dataclass
class KeyEntry:
    index: int
    key: str
    label: str
    cooldown_until: float = 0.0
    last_failure_kind: str = ""
    last_status: Optional[int] = None
    last_error: str = ""
    total_requests: int = 0
    total_successes: int = 0
    total_failures: int = 0
    consecutive_failures: int = 0
    rate_limited: int = 0
    quota_exhausted: int = 0
    auth_failed: int = 0
    transient_failures: int = 0
    last_used_at: Optional[float] = None
    last_failure_at: Optional[float] = None
    last_success_at: Optional[float] = None

    def cooling(self, now: float) -> bool:
        return self.cooldown_until > now


class KeyPool:
    """Ordered pool of API keys with cooldown state and failover selection."""

    def __init__(
        self,
        keys: Sequence[str],
        *,
        strategy: str = "sticky",
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        rate_limit_cooldown: float = DEFAULT_RATE_LIMIT_COOLDOWN,
        quota_cooldown: float = DEFAULT_QUOTA_COOLDOWN,
        auth_cooldown: float = DEFAULT_AUTH_COOLDOWN,
        transient_cooldown: float = DEFAULT_TRANSIENT_COOLDOWN,
        max_cooldown: float = DEFAULT_MAX_COOLDOWN,
    ) -> None:
        self._clock = clock
        self._wall_clock = wall_clock
        self._lock = threading.Lock()
        self._strategy = strategy if strategy in VALID_STRATEGIES else "sticky"
        self._rate_limit_cooldown = max(1.0, float(rate_limit_cooldown))
        self._quota_cooldown = max(1.0, float(quota_cooldown))
        self._auth_cooldown = max(1.0, float(auth_cooldown))
        self._transient_cooldown = max(1.0, float(transient_cooldown))
        self._max_cooldown = max(1.0, float(max_cooldown))
        self._cursor = 0
        self._entries: List[KeyEntry] = []
        for idx, key in enumerate(parse_keys(list(keys))):
            self._entries.append(KeyEntry(index=idx, key=key, label="key-%d-%s" % (idx + 1, _fingerprint(key))))

    @classmethod
    def from_env(
        cls,
        env: Optional[Mapping[str, str]] = None,
        *,
        keys: Optional[Sequence[str]] = None,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> "KeyPool":
        src: Mapping[str, str] = os.environ if env is None else env
        key_list = parse_keys(list(keys)) if keys is not None else load_keys_from_env(src)
        strategy = str(src.get("ZIVO_LLM_KEY_STRATEGY", "") or "sticky").strip().lower()
        return cls(
            key_list,
            strategy=strategy,
            clock=clock,
            wall_clock=wall_clock,
            rate_limit_cooldown=_env_float(src, "ZIVO_LLM_KEY_RATE_LIMIT_COOLDOWN", DEFAULT_RATE_LIMIT_COOLDOWN),
            quota_cooldown=_env_float(src, "ZIVO_LLM_KEY_QUOTA_COOLDOWN", DEFAULT_QUOTA_COOLDOWN),
            auth_cooldown=_env_float(src, "ZIVO_LLM_KEY_AUTH_COOLDOWN", DEFAULT_AUTH_COOLDOWN),
            transient_cooldown=_env_float(src, "ZIVO_LLM_KEY_TRANSIENT_COOLDOWN", DEFAULT_TRANSIENT_COOLDOWN),
            max_cooldown=_env_float(src, "ZIVO_LLM_KEY_MAX_COOLDOWN", DEFAULT_MAX_COOLDOWN),
        )

    def __len__(self) -> int:
        return len(self._entries)

    @property
    def strategy(self) -> str:
        return self._strategy

    def _entry(self, label: str) -> Optional[KeyEntry]:
        for entry in self._entries:
            if entry.label == label:
                return entry
        return None

    def acquire(self, exclude: Optional[Set[str]] = None, now: Optional[float] = None) -> Optional[KeyEntry]:
        """Return the next healthy key not in exclude, or None when all are cooling."""
        skip = exclude or set()
        with self._lock:
            t = self._clock() if now is None else float(now)
            n = len(self._entries)
            if n == 0:
                return None
            if self._strategy == "round_robin":
                order = [((self._cursor + i) % n) for i in range(n)]
            else:
                order = list(range(n))
            for idx in order:
                entry = self._entries[idx]
                if entry.label in skip:
                    continue
                if entry.cooldown_until <= t:
                    if self._strategy == "round_robin":
                        self._cursor = (idx + 1) % n
                    entry.total_requests += 1
                    entry.last_used_at = t
                    return entry
            return None

    def record_success(self, label: str, status: Optional[int] = None, now: Optional[float] = None) -> None:
        with self._lock:
            entry = self._entry(label)
            if entry is None:
                return
            t = self._clock() if now is None else float(now)
            entry.total_successes += 1
            entry.consecutive_failures = 0
            entry.cooldown_until = 0.0
            entry.last_failure_kind = ""
            entry.last_error = ""
            entry.last_success_at = t
            if status is not None:
                entry.last_status = int(status)

    def record_network_error(self, label: str, error: str = "", now: Optional[float] = None) -> None:
        """Record a transport failure without cooling the key (upstream may be down for all)."""
        with self._lock:
            entry = self._entry(label)
            if entry is None:
                return
            t = self._clock() if now is None else float(now)
            entry.total_failures += 1
            entry.consecutive_failures += 1
            entry.last_failure_kind = "network"
            entry.last_error = str(error or "network_error")[:120]
            entry.last_failure_at = t

    def record_failure(
        self,
        label: str,
        status: int,
        headers: Any = None,
        body: Any = "",
        now: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        """Classify an upstream error response and cool the key. Returns failure info."""
        try:
            code = int(status)
        except (TypeError, ValueError):
            return None
        if code not in RETRYABLE_STATUSES and code < 500:
            return None
        text = _body_text(body)
        retry_after = parse_retry_after(headers, self._wall_clock())
        quota_hint = _has_quota_hint(text)
        rate_hint = _has_rate_hint(text)
        if code == 401:
            kind, cooldown = "auth", retry_after if retry_after is not None else self._auth_cooldown
        elif code == 402:
            kind, cooldown = "quota", retry_after if retry_after is not None else self._quota_cooldown
        elif code == 403:
            if quota_hint and not rate_hint:
                kind, cooldown = "quota", retry_after if retry_after is not None else self._quota_cooldown
            else:
                kind, cooldown = "auth", retry_after if retry_after is not None else self._auth_cooldown
        elif code == 429:
            if retry_after is not None:
                kind, cooldown = "rate_limit", retry_after
            elif quota_hint and not rate_hint:
                kind, cooldown = "quota", self._quota_cooldown
            else:
                kind, cooldown = "rate_limit", self._rate_limit_cooldown
        elif code == 408:
            kind, cooldown = "transient", retry_after if retry_after is not None else self._transient_cooldown
        else:  # 5xx, 529
            kind, cooldown = "transient", retry_after if retry_after is not None else self._transient_cooldown
        cooldown = max(1.0, min(self._max_cooldown, float(cooldown)))
        with self._lock:
            entry = self._entry(label)
            if entry is None:
                return None
            t = self._clock() if now is None else float(now)
            entry.cooldown_until = max(entry.cooldown_until, t + cooldown)
            entry.last_failure_kind = kind
            entry.last_status = code
            detail = _failure_detail(body)
            entry.last_error = "HTTP %d %s%s" % (code, kind, (": " + detail) if detail else "")
            entry.total_failures += 1
            entry.consecutive_failures += 1
            entry.last_failure_at = t
            if kind == "rate_limit":
                entry.rate_limited += 1
            elif kind == "quota":
                entry.quota_exhausted += 1
            elif kind == "auth":
                entry.auth_failed += 1
            elif kind == "transient":
                entry.transient_failures += 1
            return {
                "id": entry.label,
                "index": entry.index,
                "kind": kind,
                "status": code,
                "cooldown_sec": round(cooldown, 3),
                "cooldown_remaining_sec": round(max(0.0, entry.cooldown_until - t), 3),
            }

    def next_available_in(self, now: Optional[float] = None) -> float:
        """Seconds until the earliest cooling key becomes eligible again (0 if any is healthy)."""
        with self._lock:
            t = self._clock() if now is None else float(now)
            if not self._entries:
                return 0.0
            remaining = [max(0.0, e.cooldown_until - t) for e in self._entries]
            return min(remaining) if remaining else 0.0

    def snapshot(self, now: Optional[float] = None) -> Dict[str, Any]:
        with self._lock:
            t = self._clock() if now is None else float(now)
            keys: List[Dict[str, Any]] = []
            available = 0
            for entry in self._entries:
                remaining = max(0.0, entry.cooldown_until - t)
                state = "cooldown" if remaining > 0 else "healthy"
                if state == "healthy":
                    available += 1
                keys.append({
                    "id": entry.label,
                    "index": entry.index,
                    "state": state,
                    "cooldown_remaining_sec": round(remaining, 1),
                    "reason": entry.last_failure_kind if remaining > 0 else "",
                    "requests": entry.total_requests,
                    "successes": entry.total_successes,
                    "failures": entry.total_failures,
                    "rate_limited": entry.rate_limited,
                    "quota_exhausted": entry.quota_exhausted,
                    "auth_failed": entry.auth_failed,
                    "transient_failures": entry.transient_failures,
                    "last_status": entry.last_status,
                    "last_error": entry.last_error,
                })
            return {
                "total": len(self._entries),
                "available": available,
                "cooling": len(self._entries) - available,
                "strategy": self._strategy,
                "keys": keys,
            }

    def reset_cooldowns(self, now: Optional[float] = None) -> int:
        """Clear all cooldown timers (used by operators after fixing a key account)."""
        with self._lock:
            cleared = 0
            for entry in self._entries:
                if entry.cooldown_until > 0:
                    cleared += 1
                entry.cooldown_until = 0.0
                entry.last_failure_kind = ""
                entry.last_error = ""
            return cleared
