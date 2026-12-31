#!/usr/bin/env python3
"""Code verification plugin: curated Code Sense option cards plus static AST/SQL oracles."""
from __future__ import annotations

import ast
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

import learning_blocks as lb
from verification_core import drill
from verification_core.plugin import DeterministicCheck, register_plugin


class CodeVerificationPlugin:
    domain = "code"
    label = "Code Sense"
    unit_label = "line"
    defect_families = tuple(lb.CODE_FAMILIES) if hasattr(lb, "CODE_FAMILIES") else (
        "boundary", "control_logic", "null_type", "data_state",
        "runtime_env", "numeric_text", "api_contract", "security", "none",
    )

    def list_curated(self, *, difficulty: Optional[str] = None, verdict: Optional[str] = None) -> List[Dict[str, Any]]:
        return drill.list_cards(difficulty=difficulty, verdict=verdict)

    def normalize_card(self, raw: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        if isinstance(raw, dict) and raw.get("options"):
            return None, "option cards are graded from the curated deck only"
        blk, err = lb.normalize_study_block(raw)
        if err or blk is None:
            return None, err or "invalid code block"
        return blk, None

    def deterministic_verify(self, card: Dict[str, Any]) -> DeterministicCheck:
        if isinstance(card.get("options"), list) and card.get("options"):
            return DeterministicCheck(
                None, "curated",
                "Curated option card graded by its vetted answer key; code is not executed.",
            )
        lang = str(((card.get("source_context") or {}).get("language") or card.get("language") or "")).strip().lower()
        code = str(card.get("code") or "")
        if not code and isinstance(card.get("units"), list):
            code = "\n".join(str(u.get("text") or "") for u in card["units"] if isinstance(u, dict))
        if lang == "python":
            try:
                ast.parse(code)
            except SyntaxError as exc:
                return DeterministicCheck(False, "python_ast", "SyntaxError at line %s: %s" % (exc.lineno, exc.msg),
                                          {"line": exc.lineno})
            return DeterministicCheck(True, "python_ast", "valid Python syntax")
        if lang == "sql":
            cleaned = code.strip().rstrip(";")
            if ";" in cleaned:
                return DeterministicCheck(False, "sqlite_explain", "single SQL statement only")
            conn = sqlite3.connect(":memory:")
            allowed_actions = {
                sqlite3.SQLITE_SELECT,
                sqlite3.SQLITE_READ,
                sqlite3.SQLITE_FUNCTION,
                sqlite3.SQLITE_RECURSIVE,
            }
            if hasattr(sqlite3, "SQLITE_EXPLAIN"):
                allowed_actions.add(sqlite3.SQLITE_EXPLAIN)
            conn.set_authorizer(lambda action, *_a: sqlite3.SQLITE_OK if action in allowed_actions else sqlite3.SQLITE_DENY)
            try:
                conn.execute("EXPLAIN " + cleaned)
                return DeterministicCheck(True, "sqlite_explain", "valid SQL syntax")
            except sqlite3.DatabaseError as exc:
                msg = str(exc).lower()
                if "not authorized" in msg:
                    return DeterministicCheck(False, "sqlite_explain", "non-read-only SQL statement rejected")
                if "no such table" in msg or "no such column" in msg:
                    return DeterministicCheck(None, "sqlite_explain", "schema absent in memory check: " + str(exc))
                return DeterministicCheck(False, "sqlite_explain", str(exc))
            finally:
                conn.close()
        return DeterministicCheck(None, "static_only", "no deterministic oracle for " + (lang or "unknown"))

    def match_repair(self, card: Dict[str, Any], repair_input: str) -> Tuple[Optional[bool], str]:
        canonical = str(card.get("repair_canonical") or card.get("fix") or "").strip()
        if not canonical:
            return None, "no_canonical_fix"
        got = " ".join(str(repair_input or "").strip().split())
        want = " ".join(canonical.split())
        if got == want:
            return True, "exact"
        return False, "mismatch"


PLUGIN = register_plugin(CodeVerificationPlugin())
