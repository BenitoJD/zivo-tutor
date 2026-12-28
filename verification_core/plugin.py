#!/usr/bin/env python3
"""Plugin protocol and registry for Zivo's generic verification engine."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol, Tuple


@dataclass(frozen=True)
class DeterministicCheck:
    """Result from a non-LLM oracle (AST, SQLite, SymPy, citation matcher, etc.)."""

    ok: Optional[bool]  # True = verified, False = defect/mismatch confirmed, None = inconclusive
    method: str
    reason: str = ""
    evidence: Dict[str, Any] = field(default_factory=dict)


class VerificationPlugin(Protocol):
    domain: str
    label: str
    unit_label: str
    defect_families: Tuple[str, ...]

    def list_curated(self, *, difficulty: Optional[str] = None, verdict: Optional[str] = None) -> List[Dict[str, Any]]:
        ...

    def normalize_card(self, raw: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        ...

    def deterministic_verify(self, card: Dict[str, Any]) -> DeterministicCheck:
        ...

    def match_repair(self, card: Dict[str, Any], repair_input: str) -> Tuple[Optional[bool], str]:
        ...


_REGISTRY: Dict[str, VerificationPlugin] = {}


def register_plugin(plugin: VerificationPlugin) -> VerificationPlugin:
    _REGISTRY[str(plugin.domain).strip().lower()] = plugin
    return plugin


def get_plugin(domain: str) -> Optional[VerificationPlugin]:
    return _REGISTRY.get(str(domain or "").strip().lower())


def list_domains() -> List[str]:
    return sorted(_REGISTRY.keys())


def schema_snapshot() -> Dict[str, Any]:
    """Single source of truth for UI and MCP clients describing verification domains."""
    domains: List[Dict[str, Any]] = []
    for name in sorted(_REGISTRY.keys()):
        p = _REGISTRY[name]
        domains.append({
            "domain": p.domain,
            "label": p.label,
            "unit_label": p.unit_label,
            "defect_families": list(p.defect_families),
            "curated_count": len(p.list_curated()),
        })
    return {
        "schema": "zivo.verify.v2",
        "verdicts": ["sound", "flawed"],
        "confidence": ["sure", "unsure", "guess"],
        "stages": ["judge", "repair", "done"],
        "domains": domains,
    }
