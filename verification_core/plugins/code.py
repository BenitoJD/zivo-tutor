#!/usr/bin/env python3
"""Code verification plugin wrapping code_verify.py + deterministic AST/SQL oracles."""
from __future__ import annotations

import ast
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

import code_verify
import learning_blocks as lb
from verification_core.plugin import DeterministicCheck, register_plugin


class CodeVerificationPlugin:
    domain = "code"
    label = "Code review"
    unit_label = "line"
    defect_families = tuple(lb.CODE_FAMILIES) if hasattr(lb, "CODE_FAMILIES") else (
        "boundary", "control_logic", "null_type", "data_state",
        "runtime_env", "numeric_text", "api_contract", "security", "none",
    )

    def list_curated(self, *, difficulty: Optional[str] = None, verdict: Optional[str] = None) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for entry in code_verify.load_deck():
            blk = entry.get("block") if isinstance(entry, dict) else None
            if not isinstance(blk, dict):
                continue
            if difficulty and str(blk.get("difficulty") or "") != difficulty:
                continue
            if verdict:
                want = "buggy" if verdict in ("buggy", "flawed") else "sound"
                if str(blk.get("verdict") or "") != want:
                    continue
            lines = str(blk.get("code") or "").splitlines()
            units = [{"id": i + 1, "text": ln} for i, ln in enumerate(lines)]
            targets: List[int] = []
            if blk.get("verdict") == "buggy" and blk.get("line"):
                start = int(blk["line"])
                end = int(blk.get("line_end") or start)
                targets = list(range(start, end + 1))
            out.append({
                "domain": self.domain,
                "task": "repair" if blk.get("task") == "fix" else "check",
                "difficulty": str(blk.get("difficulty") or "core"),
                "title": str(blk.get("title") or ""),
                "prompt": str(blk.get("prompt") or ""),
                "source_context": {"language": str(blk.get("language") or "")},
                "units": units,
                "verdict": "flawed" if blk.get("verdict") == "buggy" else "sound",
                "target_units": targets,
                "explanation": str(blk.get("explanation") or ""),
                "key_points": list(blk.get("key_points") or []),
                "hint": str(blk.get("hint") or ""),
                "defect_family": str(blk.get("bug_family") or "none"),
                "repair_canonical": str(blk.get("fix") or ""),
                "check_meta": dict(blk.get("check_meta") or {"source": "curated", "method": "static"}),
            })
        return out

    def normalize_card(self, raw: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        blk, err = lb.normalize_study_block(raw)
        if err or blk is None:
            return None, err or "invalid code block"
        return blk, None

    def deterministic_verify(self, card: Dict[str, Any]) -> DeterministicCheck:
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
