#!/usr/bin/env python3
"""Domain-agnostic 'Check the AI' verification engine for Zivo.

Provides a unified verdict-first -> localize -> explain -> repair contract
with deterministic plugin oracles and spoiler-safe projection across domains:
code, factual claims/citations, and math derivations (extensible to charts,
contracts, and agent outputs).
"""
from verification_core.grading import evaluate_card, project_card
from verification_core.ingest import audit_artifact
from verification_core.plugin import (
    DeterministicCheck,
    VerificationPlugin,
    get_plugin,
    list_domains,
    register_plugin,
    schema_snapshot,
)

# Auto-register built-in plugins on package import.
from verification_core.plugins import agent_output as _agent_plugin  # noqa: F401
from verification_core.plugins import chart_data as _chart_plugin  # noqa: F401
from verification_core.plugins import claim_citation as _claim_plugin  # noqa: F401
from verification_core.plugins import code as _code_plugin  # noqa: F401
from verification_core.plugins import contract_policy as _contract_plugin  # noqa: F401
from verification_core.plugins import math_derivation as _math_plugin  # noqa: F401

__all__ = [
    "DeterministicCheck",
    "VerificationPlugin",
    "audit_artifact",
    "evaluate_card",
    "get_plugin",
    "list_domains",
    "project_card",
    "register_plugin",
    "schema_snapshot",
]
