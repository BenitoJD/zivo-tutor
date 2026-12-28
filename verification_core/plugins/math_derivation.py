#!/usr/bin/env python3
"""Non-code verification plugin: step-by-step math derivations with SymPy oracle."""
from __future__ import annotations

import ast
from typing import Any, Dict, List, Optional, Tuple

from verification_core.plugin import DeterministicCheck, register_plugin

_MAX_EXPR_LEN = 160
_MAX_AST_NODES = 64
_MAX_EXPONENT = 12
_ALLOWED_VARS = ("x", "y", "z", "t", "n")
_ALLOWED_FUNCS = ("sqrt", "sin", "cos", "exp", "log")


def _safe_sympy_eval(expr_text: str, sp: Any) -> Any:
    """Parse and build a SymPy expression purely via AST whitelist (no eval/sympify)."""
    text = str(expr_text or "").strip().replace("^", "**")
    if not text or len(text) > _MAX_EXPR_LEN:
        raise ValueError("expression length out of bounds")
    tree = ast.parse(text, mode="eval")
    nodes = list(ast.walk(tree))
    if len(nodes) > _MAX_AST_NODES:
        raise ValueError("expression too complex")
    symbols = {v: sp.Symbol(v) for v in _ALLOWED_VARS}
    funcs = {
        "sqrt": sp.sqrt, "sin": sp.sin, "cos": sp.cos, "exp": sp.exp, "log": sp.log,
    }

    def _eval(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            if abs(float(node.value)) > 1e9:
                raise ValueError("constant out of bounds")
            return sp.Integer(node.value) if isinstance(node.value, int) else sp.Float(node.value)
        if isinstance(node, ast.Name) and node.id in symbols:
            return symbols[node.id]
        if isinstance(node, ast.UnaryOp):
            operand = _eval(node.operand)
            if isinstance(node.op, ast.UAdd):
                return operand
            if isinstance(node.op, ast.USub):
                return -operand
            raise ValueError("disallowed unary operator")
        if isinstance(node, ast.BinOp):
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                return left / right
            if isinstance(node.op, ast.Pow):
                if right.is_number:
                    try:
                        exp_val = float(right)
                    except Exception:
                        raise ValueError("invalid exponent")
                    if abs(exp_val) > _MAX_EXPONENT:
                        raise ValueError("exponent out of bounds")
                else:
                    raise ValueError("symbolic exponent disallowed")
                return left ** right
            raise ValueError("disallowed binary operator")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in funcs:
            if node.keywords or len(node.args) != 1:
                raise ValueError("function expects 1 positional argument")
            return funcs[node.func.id](_eval(node.args[0]))
        raise ValueError("disallowed expression syntax: %s" % type(node).__name__)

    return _eval(tree)

_CURATED_MATH: List[Dict[str, Any]] = [
    {
        "domain": "math_derivation",
        "task": "check",
        "difficulty": "intro",
        "title": "Check this algebra derivation",
        "prompt": "Check every step from start to finish. Is the derivation valid? If not, mark the first step where equivalence breaks and explain why.",
        "source_context": {"expression_start": "2*(x - 3) + 4"},
        "units": [
            {"id": 1, "text": "2*(x - 3) + 4", "expr": "2*(x - 3) + 4"},
            {"id": 2, "text": "2*x - 3 + 4", "expr": "2*x - 3 + 4"},
            {"id": 3, "text": "2*x + 1", "expr": "2*x + 1"},
        ],
        "verdict": "flawed",
        "target_units": [2],
        "defect_family": "illegal_op",
        "explanation": "Distributing 2 over (x - 3) multiplies both terms, giving 2*x - 6, not 2*x - 3. The final simplified result should be 2*x - 2.",
        "key_points": [
            "distributing 2 must multiply the -3 to give -6",
            "step 2 dropped the factor of 2 on the constant term",
        ],
        "hint": "Check what happens to every term inside parentheses when you distribute 2.",
        "repair_canonical": "2*x - 6 + 4",
        "check_meta": {"source": "curated", "method": "sympy"},
    },
    {
        "domain": "math_derivation",
        "task": "check",
        "difficulty": "intro",
        "title": "Check this quadratic expansion",
        "prompt": "Does every step stay algebraically equivalent to the expression above it? Mark any broken step or confirm it is valid.",
        "source_context": {"expression_start": "(x + 3)**2 - 9"},
        "units": [
            {"id": 1, "text": "(x + 3)**2 - 9", "expr": "(x + 3)**2 - 9"},
            {"id": 2, "text": "x**2 + 6*x + 9 - 9", "expr": "x**2 + 6*x + 9 - 9"},
            {"id": 3, "text": "x*(x + 6)", "expr": "x*(x + 6)"},
        ],
        "verdict": "sound",
        "target_units": [],
        "defect_family": "none",
        "explanation": "Each step is symbolically identical to (x + 3)**2 - 9: expanding yields x**2 + 6*x + 9, subtracting 9 cancels the constant, and factoring out x gives x*(x + 6).",
        "key_points": [
            "every step is algebraically equivalent",
            "the +9 and -9 cancel leaving x^2 + 6x which factors to x(x + 6)",
        ],
        "hint": "Compare the expanded middle term and the constant terms across all three steps.",
        "repair_canonical": "",
        "check_meta": {"source": "curated", "method": "sympy"},
    },
    {
        "domain": "math_derivation",
        "task": "check",
        "difficulty": "core",
        "title": "Check this sign simplification",
        "prompt": "Check whether every step stays algebraically equivalent. Mark the first broken step and explain why.",
        "source_context": {"expression_start": "5 - (x - 2)"},
        "units": [
            {"id": 1, "text": "5 - (x - 2)", "expr": "5 - (x - 2)"},
            {"id": 2, "text": "5 - x - 2", "expr": "5 - x - 2"},
            {"id": 3, "text": "3 - x", "expr": "3 - x"},
        ],
        "verdict": "flawed",
        "target_units": [2],
        "defect_family": "algebra_sign",
        "explanation": "Subtracting (x - 2) flips both signs inside the parentheses: 5 - x + 2 = 7 - x, not 5 - x - 2 = 3 - x.",
        "key_points": [
            "subtracting a negative turns -2 into +2",
            "step 2 failed to distribute the minus sign to the -2",
        ],
        "hint": "Apply the minus sign in front of the parentheses to both terms inside.",
        "repair_canonical": "5 - x + 2",
        "check_meta": {"source": "curated", "method": "sympy"},
    },
    {
        "domain": "math_derivation",
        "task": "check",
        "difficulty": "core",
        "title": "Check this difference of squares",
        "prompt": "Check whether every step preserves exact algebraic equivalence.",
        "source_context": {"expression_start": "(x - 4)*(x + 4)"},
        "units": [
            {"id": 1, "text": "(x - 4)*(x + 4)", "expr": "(x - 4)*(x + 4)"},
            {"id": 2, "text": "x**2 + 4*x - 4*x - 16", "expr": "x**2 + 4*x - 4*x - 16"},
            {"id": 3, "text": "x**2 - 16", "expr": "x**2 - 16"},
        ],
        "verdict": "sound",
        "target_units": [],
        "defect_family": "none",
        "explanation": "The cross terms +4*x and -4*x cancel, leaving x**2 - 16 identically.",
        "key_points": [
            "every step is algebraically equivalent and the middle terms cancel",
        ],
        "hint": "Check the signs of all four products in the expansion.",
        "repair_canonical": "",
        "check_meta": {"source": "curated", "method": "sympy"},
    },
]


def _sympy_check_steps(units: List[Dict[str, Any]]) -> DeterministicCheck:
    try:
        import sympy as sp
    except Exception:
        return DeterministicCheck(None, "sympy", "sympy not installed")
    expr_items: List[Tuple[int, str]] = []
    for u in units:
        if isinstance(u, dict) and str(u.get("expr") or "").strip():
            expr_items.append((int(u.get("id") or 0), str(u.get("expr")).strip()))
    if len(expr_items) < 2:
        return DeterministicCheck(None, "sympy", "need at least 2 expr steps for symbolic diff")
    try:
        parsed = [(uid, _safe_sympy_eval(expr, sp)) for uid, expr in expr_items]
    except Exception as exc:
        return DeterministicCheck(None, "sympy", "could not parse step expression: %s" % exc)
    broken_steps: List[int] = []
    for idx in range(1, len(parsed)):
        prev_id, prev_expr = parsed[idx - 1]
        cur_id, cur_expr = parsed[idx]
        try:
            diff = sp.simplify(cur_expr - prev_expr)
            if diff != 0:
                broken_steps.append(cur_id)
        except Exception as exc:
            return DeterministicCheck(None, "sympy", "simplify inconclusive at step %d: %s" % (cur_id, exc))
    if broken_steps:
        return DeterministicCheck(
            False, "sympy",
            "algebraic equivalence breaks at step(s) %s" % broken_steps,
            {"broken_steps": broken_steps},
        )
    return DeterministicCheck(True, "sympy", "all consecutive steps are symbolically equivalent")


class MathDerivationPlugin:
    domain = "math_derivation"
    label = "Math derivation check"
    unit_label = "step"
    defect_families = (
        "algebra_sign", "illegal_op", "domain_drop", "quantifier_flip",
        "bound_error", "unit_error", "logic_gap", "none",
    )

    def list_curated(self, *, difficulty: Optional[str] = None, verdict: Optional[str] = None) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for card in _CURATED_MATH:
            if difficulty and card["difficulty"] != difficulty:
                continue
            if verdict and card["verdict"] != verdict:
                continue
            out.append(dict(card))
        return out

    def normalize_card(self, raw: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        if not isinstance(raw, dict):
            return None, "card must be an object"
        units = raw.get("units")
        if not isinstance(units, list) or len(units) < 2:
            return None, "math derivation requires at least 2 steps"
        verdict = str(raw.get("verdict") or "").strip().lower()
        if verdict not in ("sound", "flawed"):
            return None, "verdict must be sound or flawed"
        targets = [int(t) for t in (raw.get("target_units") or []) if isinstance(t, int) and not isinstance(t, bool)]
        if verdict == "flawed" and not targets:
            return None, "flawed math derivation requires target_units"
        if verdict == "sound" and targets:
            return None, "sound math derivation must have empty target_units"
        card = dict(raw)
        card["domain"] = self.domain
        card["target_units"] = sorted(set(targets))
        return card, None

    def deterministic_verify(self, card: Dict[str, Any]) -> DeterministicCheck:
        return _sympy_check_steps(list(card.get("units") or []))

    def match_repair(self, card: Dict[str, Any], repair_input: str) -> Tuple[Optional[bool], str]:
        canonical = str(card.get("repair_canonical") or "").strip()
        if not canonical:
            return None, "no_canonical_repair"
        try:
            import sympy as sp
            a = _safe_sympy_eval(str(repair_input or "").strip(), sp)
            b = _safe_sympy_eval(canonical, sp)
            if sp.simplify(a - b) == 0:
                return True, "symbolic_equivalent"
            return False, "not_equivalent"
        except Exception:
            got = " ".join(str(repair_input or "").strip().split())
            want = " ".join(canonical.split())
            return (got == want), "exact" if got == want else "mismatch"


PLUGIN = register_plugin(MathDerivationPlugin())
