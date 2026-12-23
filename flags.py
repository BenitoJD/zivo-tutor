"""Central environment feature-flag helpers for Zivo.

Boolean flags accept 1/true/yes/on and 0/false/no/off (case-insensitive); an unset or empty
value returns the provided default, which keeps flag behavior explicit.
"""
from __future__ import annotations

import os
from typing import Any

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def raw(name: str, default: str = "") -> str:
    val = os.environ.get(str(name))
    if val is None:
        return str(default)
    val = str(val).strip()
    return val if val != "" else str(default)


def flag(name: str, default: bool = False) -> bool:
    val = raw(name, "")
    if not val:
        return bool(default)
    low = val.lower()
    if low in _TRUE:
        return True
    if low in _FALSE:
        return False
    return bool(default)


# Alias kept for callers that prefer enabled("ZIVO_...").
enabled = flag


def number(name: str, default: int, *, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        n = int(str(raw(name, "") or default).strip())
    except (TypeError, ValueError):
        n = int(default)
    if minimum is not None:
        n = max(int(minimum), n)
    if maximum is not None:
        n = min(int(maximum), n)
    return n


def text(name: str, default: str = "") -> str:
    return raw(name, default)
