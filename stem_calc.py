#!/usr/bin/env python3
"""Deterministic math + unit-conversion helpers for Zivo.

Pure stdlib and side-effect free so they can be used by:
  - the Pi tool extension (``zivo-research.ts`` via ``runHelper``),
  - the server's worked-solution / short-answer checks,
  - unit tests.

No eval/exec: arithmetic is parsed with ``ast`` and only whitelisted nodes,
names and functions are allowed.
"""
from __future__ import annotations

import ast
import math
import operator
import random
import re
from typing import Any, Dict, List, Optional, Tuple

MAX_EXPRESSION_LEN = 500
MAX_EXPONENT = 1000
MAX_FACTORIAL = 170
MAX_INT_DIGITS = 500

_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015\u2212]")

_CONSTANTS = {
    "pi": math.pi, "π": math.pi, "e": math.e, "tau": math.tau, "τ": math.tau,
    "inf": math.inf, "infinity": math.inf,
}

_FUNCTIONS = {
    "sqrt": math.sqrt, "cbrt": lambda x: math.copysign(abs(x) ** (1.0 / 3.0), x),
    "abs": abs, "round": round, "floor": math.floor, "ceil": math.ceil,
    "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "asin": math.asin, "acos": math.acos, "atan": math.atan, "atan2": math.atan2,
    "sinh": math.sinh, "cosh": math.cosh, "tanh": math.tanh,
    "log": math.log10, "log10": math.log10, "log2": math.log2, "ln": math.log, "exp": math.exp,
    "degrees": math.degrees, "radians": math.radians, "hypot": math.hypot,
    "min": min, "max": max, "gcd": math.gcd, "lcm": math.lcm,
    "comb": math.comb, "perm": math.perm, "factorial": math.factorial,
}

_BIN_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod, ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}

# Unit tables: category -> canonical unit -> factor to base unit (or affine for temperature).
_UNITS: Dict[str, Dict[str, Tuple[str, float]]] = {
    "length": {
        "m": ("m", 1.0), "meter": ("m", 1.0), "meters": ("m", 1.0), "metre": ("m", 1.0), "metres": ("m", 1.0),
        "km": ("m", 1000.0), "kilometer": ("m", 1000.0), "kilometers": ("m", 1000.0), "kilometre": ("m", 1000.0), "kilometres": ("m", 1000.0),
        "cm": ("m", 0.01), "centimeter": ("m", 0.01), "centimeters": ("m", 0.01), "centimetre": ("m", 0.01), "centimetres": ("m", 0.01),
        "mm": ("m", 0.001), "millimeter": ("m", 0.001), "millimeters": ("m", 0.001),
        "um": ("m", 1e-6), "micrometer": ("m", 1e-6), "micron": ("m", 1e-6),
        "nm": ("m", 1e-9), "nanometer": ("m", 1e-9),
        "mi": ("m", 1609.344), "mile": ("m", 1609.344), "miles": ("m", 1609.344),
        "yd": ("m", 0.9144), "yard": ("m", 0.9144), "yards": ("m", 0.9144),
        "ft": ("m", 0.3048), "foot": ("m", 0.3048), "feet": ("m", 0.3048),
        "in": ("m", 0.0254), "inch": ("m", 0.0254), "inches": ("m", 0.0254),
        "nmi": ("m", 1852.0), "nauticalmile": ("m", 1852.0), "nauticalmiles": ("m", 1852.0),
    },
    "mass": {
        "kg": ("kg", 1.0), "kilogram": ("kg", 1.0), "kilograms": ("kg", 1.0),
        "g": ("kg", 0.001), "gram": ("kg", 0.001), "grams": ("kg", 0.001),
        "mg": ("kg", 1e-6), "milligram": ("kg", 1e-6), "milligrams": ("kg", 1e-6),
        "t": ("kg", 1000.0), "tonne": ("kg", 1000.0), "tonnes": ("kg", 1000.0), "metricton": ("kg", 1000.0),
        "lb": ("kg", 0.45359237), "lbs": ("kg", 0.45359237), "pound": ("kg", 0.45359237), "pounds": ("kg", 0.45359237),
        "oz": ("kg", 0.028349523125), "ounce": ("kg", 0.028349523125), "ounces": ("kg", 0.028349523125),
        "stone": ("kg", 6.35029318), "st": ("kg", 6.35029318),
    },
    "volume": {
        "l": ("l", 1.0), "liter": ("l", 1.0), "liters": ("l", 1.0), "litre": ("l", 1.0), "litres": ("l", 1.0),
        "ml": ("l", 0.001), "milliliter": ("l", 0.001), "milliliters": ("l", 0.001), "millilitre": ("l", 0.001), "millilitres": ("l", 0.001),
        "m3": ("l", 1000.0), "cubicmeter": ("l", 1000.0), "cubicmeters": ("l", 1000.0),
        "cm3": ("l", 0.001), "cc": ("l", 0.001),
        "gal": ("l", 3.785411784), "gallon": ("l", 3.785411784), "gallons": ("l", 3.785411784),
        "qt": ("l", 0.946352946), "quart": ("l", 0.946352946), "quarts": ("l", 0.946352946),
        "pt": ("l", 0.473176473), "pint": ("l", 0.473176473), "pints": ("l", 0.473176473),
        "cup": ("l", 0.2365882365), "cups": ("l", 0.2365882365),
        "floz": ("l", 0.0295735295625), "fluidounce": ("l", 0.0295735295625), "fluidounces": ("l", 0.0295735295625),
        "tbsp": ("l", 0.01478676478125), "tablespoon": ("l", 0.01478676478125),
        "tsp": ("l", 0.00492892159375), "teaspoon": ("l", 0.00492892159375),
    },
    "time": {
        "s": ("s", 1.0), "sec": ("s", 1.0), "second": ("s", 1.0), "seconds": ("s", 1.0),
        "ms": ("s", 0.001), "millisecond": ("s", 0.001), "milliseconds": ("s", 0.001),
        "min": ("s", 60.0), "minute": ("s", 60.0), "minutes": ("s", 60.0),
        "h": ("s", 3600.0), "hr": ("s", 3600.0), "hour": ("s", 3600.0), "hours": ("s", 3600.0),
        "day": ("s", 86400.0), "days": ("s", 86400.0),
        "week": ("s", 604800.0), "weeks": ("s", 604800.0),
        "year": ("s", 31557600.0), "years": ("s", 31557600.0),
    },
    "data": {
        "b": ("b", 1.0), "byte": ("b", 1.0), "bytes": ("b", 1.0),
        "kb": ("b", 1000.0), "mb": ("b", 1e6), "gb": ("b", 1e9), "tb": ("b", 1e12),
        "kib": ("b", 1024.0), "mib": ("b", 1048576.0), "gib": ("b", 1073741824.0), "tib": ("b", 1099511627776.0),
        "kbit": ("b", 125.0), "mbit": ("b", 125000.0), "gbit": ("b", 125000000.0),
        "bit": ("b", 0.125), "bits": ("b", 0.125),
    },
    "speed": {
        "m/s": ("m/s", 1.0), "mps": ("m/s", 1.0), "meterspersecond": ("m/s", 1.0),
        "km/h": ("m/s", 1.0 / 3.6), "kmh": ("m/s", 1.0 / 3.6), "kph": ("m/s", 1.0 / 3.6), "km/hr": ("m/s", 1.0 / 3.6), "kmph": ("m/s", 1.0 / 3.6),
        "mph": ("m/s", 0.44704), "mi/h": ("m/s", 0.44704), "mi/hr": ("m/s", 0.44704),
        "ft/s": ("m/s", 0.3048), "fps": ("m/s", 0.3048), "ft/sec": ("m/s", 0.3048),
        "m/s": ("m/s", 1.0), "mps": ("m/s", 1.0), "m/sec": ("m/s", 1.0), "meterspersecond": ("m/s", 1.0),
        "knot": ("m/s", 0.5144444444444445), "knots": ("m/s", 0.5144444444444445), "kn": ("m/s", 0.5144444444444445),
    },
    "area": {
        "m2": ("m2", 1.0), "sqm": ("m2", 1.0), "squaremeter": ("m2", 1.0), "squaremeters": ("m2", 1.0),
        "km2": ("m2", 1e6), "sqkm": ("m2", 1e6),
        "cm2": ("m2", 1e-4), "sqcm": ("m2", 1e-4),
        "ft2": ("m2", 0.09290304), "sqft": ("m2", 0.09290304),
        "in2": ("m2", 0.00064516), "sqin": ("m2", 0.00064516),
        "acre": ("m2", 4046.8564224), "acres": ("m2", 4046.8564224),
        "ha": ("m2", 10000.0), "hectare": ("m2", 10000.0), "hectares": ("m2", 10000.0),
    },
    "temperature": {
        "c": ("c", 1.0), "°c": ("c", 1.0), "celsius": ("c", 1.0), "centigrade": ("c", 1.0),
        "f": ("f", 1.0), "°f": ("f", 1.0), "fahrenheit": ("f", 1.0),
        "k": ("k", 1.0), "kelvin": ("k", 1.0),
    },
}


class CalcError(ValueError):
    """Invalid or unsafe calculation input."""


def _clean_expr(expr: Any) -> str:
    if not isinstance(expr, str):
        raise CalcError("expression must be a string")
    text = _LONG_DASH_RE.sub("-", expr).strip()
    if not text:
        raise CalcError("expression is required")
    if len(text) > MAX_EXPRESSION_LEN:
        raise CalcError("expression is too long (max %d characters)" % MAX_EXPRESSION_LEN)
    # Friendly math notation: unicode operators, ^ exponent, implicit percent handling left to user.
    text = (text.replace("×", "*").replace("÷", "/").replace("−", "-")
                .replace("^", "**").replace("√", "sqrt"))
    # Light LaTeX cleanup: \frac{a}{b} -> ((a)/(b)), \sqrt{x} -> sqrt(x), \pi -> pi, \cdot -> *
    text = re.sub(r"\\frac\s*\{([^{}]+)\}\s*\{([^{}]+)\}", r"((\1)/(\2))", text)
    text = re.sub(r"\\sqrt\s*\{([^{}]+)\}", r"sqrt(\1)", text)
    text = re.sub(r"\\pi\b", "pi", text)
    text = text.replace("\\cdot", "*").replace("\\times", "*").replace("\\left", "").replace("\\right", "")
    text = text.replace("{", "(").replace("}", ")")
    # Allow trailing "= ?" or "=?" from learner questions.
    text = re.sub(r"=\s*\??\s*$", "", text).strip()
    # Allow thousand separators like 1,000.5 (only when between digits).
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
    # Allow "x = <expr>"? no: reject equals signs inside expressions.
    return text


_VAR_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,7}$")
_ASCII_CONSTANTS = frozenset(k.lower() for k in _CONSTANTS if str(k).isascii())
_SYMBOLIC_FUNCTIONS = frozenset(k.lower() for k in _FUNCTIONS) | frozenset({"pow", "root"})
_RESERVED_VARIABLE_NAMES = frozenset(_ASCII_CONSTANTS | _SYMBOLIC_FUNCTIONS | {
    "and", "or", "not", "if", "else", "for", "in", "lambda", "true", "false",
    "none", "nan", "is", "while", "def", "class", "return", "import", "from",
    "as", "with", "yield", "await", "async", "inf", "infinity",
})


def validate_variables(variables: Any) -> list:
    """Validate a bounded list of symbolic variable names (up to 4)."""
    if variables is None:
        return []
    if isinstance(variables, str) or not isinstance(variables, (list, tuple)):
        raise CalcError("variables must be a list of names")
    out = []
    seen = set()
    for raw in variables:
        if not isinstance(raw, str):
            raise CalcError("variable names must be strings")
        name = raw.strip()
        if not _VAR_NAME_RE.fullmatch(name):
            raise CalcError("invalid variable name")
        low = name.lower()
        if low in _RESERVED_VARIABLE_NAMES:
            raise CalcError("variable name %s is reserved" % name[:20])
        if low in seen:
            raise CalcError("duplicate variable name")
        seen.add(low)
        out.append(name)
        if len(out) > 4:
            raise CalcError("at most 4 variables are supported")
    return out


def _latex_clean_symbolic(text: str) -> str:
    text = _LONG_DASH_RE.sub("-", text)
    text = (text.replace("\u00d7", "*").replace("\u00b7", "*")
                .replace("\u22c5", "*").replace("\u2217", "*")
                .replace("\u00f7", "/").replace("$", ""))
    text = text.replace("\u03c0", " pi ").replace("\u03c4", " tau ")
    text = re.sub(r"\u221a\s*(\([^()]*\)|[A-Za-z0-9_.]+)", r"sqrt(\1)", text).replace("\u221a", "sqrt")
    text = re.sub(r"\\(?:left|right|,|;|!|:)", " ", text)
    text = re.sub(r"\\operatorname\s*\{([^{}]+)\}", r"\1", text)
    text = re.sub(r"\\(?:mathrm|text|mathit|mathbf)\s*\{([^{}]*)\}", r"\1", text)
    for _ in range(20):
        new = re.sub(r"\\(?:d|t)?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r"((\1)/(\2))", text)
        if new == text:
            break
        text = new
    for _ in range(20):
        new = re.sub(r"\\sqrt\s*\[([^\]]+)\]\s*\{([^{}]*)\}", r"root(\2,\1)", text)
        new = re.sub(r"\\sqrt\s*\{([^{}]*)\}", r"sqrt(\1)", new)
        if new == text:
            break
        text = new
    text = re.sub(r"\\sqrt\s+([A-Za-z0-9_.]+)", r"sqrt(\1)", text)
    text = text.replace("\\cdot", "*").replace("\\times", "*").replace("\\div", "/")
    text = re.sub(r"\\pi\b", "pi", text)
    text = re.sub(r"\\([A-Za-z]+)", r"\1", text)
    text = text.replace("{", "(").replace("}", ")")
    text = re.sub(r"^\s*(?:[yY]|[fFgGhH]\s*\(\s*[A-Za-z][A-Za-z0-9_]{0,7}\s*\))\s*=\s*", "", text, count=1)
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
    return text.replace("^", "**").strip()


def _tokenize_symbolic(text: str):
    tokens = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch.isdigit() or (ch == "." and i + 1 < n and text[i + 1].isdigit()):
            m = re.match(r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", text[i:])
            if not m:
                raise CalcError("could not parse the expression")
            tokens.append(("num", m.group(0)))
            i += len(m.group(0))
            continue
        if ch.isalpha() or ch == "_":
            m = re.match(r"[A-Za-z_][A-Za-z0-9_]*", text[i:])
            if not m:
                raise CalcError("could not parse the expression")
            tokens.append(("id", m.group(0)))
            i += len(m.group(0))
            continue
        if text.startswith("**", i):
            tokens.append(("op", "**"))
            i += 2
            continue
        if ch in "+-*/%(),":
            tokens.append(("op", ch))
            i += 1
            continue
        raise CalcError("unexpected character in expression")
    if not tokens:
        raise CalcError("expression is required")
    return tokens


def _split_symbolic_identifier(token: str, variables: List[str]) -> Optional[List[str]]:
    names = sorted(set(variables) | set(_ASCII_CONSTANTS), key=len, reverse=True)
    mapping = {v.lower(): v for v in variables}
    for c in _ASCII_CONSTANTS:
        mapping.setdefault(c, c)
    low = token.lower()
    if low in mapping:
        return [mapping[low]]
    pieces = []
    pos = 0
    while pos < len(low):
        found = None
        for name in names:
            nl = name.lower()
            if nl and low.startswith(nl, pos):
                found = nl
                break
        if not found:
            return None
        pieces.append(mapping[found])
        pos += len(found)
    return pieces if len(pieces) > 1 else None


def normalize_symbolic(expr: Any, variables: Any = None) -> str:
    """Normalize a symbolic math expression for safe comparison.

    Handles LaTeX fractions/square roots/pi, braces, unicode operators, implicit
    multiplication and leading y= or f(x)= prefixes. Raises CalcError on invalid input.
    """
    if not isinstance(expr, str):
        raise CalcError("expression must be a string")
    if len(expr) > MAX_EXPRESSION_LEN:
        raise CalcError("expression is too long (max %d characters)" % MAX_EXPRESSION_LEN)
    names = validate_variables(variables)
    text = _latex_clean_symbolic(expr)
    if not text:
        raise CalcError("expression is required")
    if len(text) > MAX_EXPRESSION_LEN:
        raise CalcError("expression is too long (max %d characters)" % MAX_EXPRESSION_LEN)
    raw_tokens = _tokenize_symbolic(text)
    tokens = []
    variable_exact = set(names)
    for kind, value in raw_tokens:
        if kind == "id" and value not in variable_exact:
            low = value.lower()
            if low not in _SYMBOLIC_FUNCTIONS and low not in _ASCII_CONSTANTS:
                split = _split_symbolic_identifier(value, names)
                if split:
                    for piece in split:
                        tokens.append(("id", piece))
                    continue
        tokens.append((kind, value))
    out = []
    for idx, tok in enumerate(tokens):
        if idx > 0 and out:
            prev_kind, prev_val = tokens[idx - 1]
            cur_kind, cur_val = tok
            insert_mul = False
            prev_end = prev_kind in ("num", "id") or (prev_kind == "op" and prev_val == ")")
            cur_start = cur_kind in ("num", "id") or (cur_kind == "op" and cur_val == "(")
            if prev_end and cur_start:
                if prev_kind == "num" and cur_kind == "num":
                    insert_mul = False
                elif prev_kind == "id" and cur_kind == "op" and cur_val == "(":
                    insert_mul = prev_val.lower() not in _SYMBOLIC_FUNCTIONS
                else:
                    insert_mul = True
            if insert_mul:
                out.append("*")
        out.append(tok[1])
    result = "".join(out)
    try:
        ast.parse(result, mode="eval")
    except SyntaxError:
        raise CalcError("could not parse the expression")
    return result


def evaluate_symbolic(expression: Any, env: Any = None) -> Any:
    """Safely evaluate a symbolic expression with bounded bound variables only."""
    if env is None:
        env = {}
    if not isinstance(env, dict):
        raise CalcError("environment must be a mapping")
    names = validate_variables(list(env.keys()))
    clean_env = {}
    for name in names:
        val = env[name]
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise CalcError("variable values must be numbers")
        if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
            raise CalcError("variable values must be finite")
        clean_env[name] = val
    normalized = normalize_symbolic(expression, names)
    try:
        tree = ast.parse(normalized, mode="eval")
    except SyntaxError:
        raise CalcError("could not parse the expression")
    result = _eval_node(tree, clean_env)
    if isinstance(result, bool) or not isinstance(result, (int, float)):
        raise CalcError("result is not a number")
    if isinstance(result, float):
        if math.isnan(result):
            raise CalcError("result is not a number")
        if math.isinf(result):
            raise CalcError("result is too large")
    return result


def _sample_envs(names: List[str], count: int, seed: int):
    rng = random.Random(seed)
    for _ in range(count):
        env = {}
        for name in names:
            r = rng.random()
            if r < 0.55:
                val = rng.uniform(-2.0, 2.0)
            elif r < 0.85:
                val = rng.uniform(-6.0, 6.0)
            else:
                val = rng.uniform(-12.0, 12.0)
            env[name] = val
        yield env


def _symbolic_close(a: Any, b: Any, tolerance: float) -> bool:
    try:
        fa = float(a)
        fb = float(b)
    except (TypeError, ValueError, OverflowError):
        return False
    if not (math.isfinite(fa) and math.isfinite(fb)):
        return False
    if abs(fa) > 1e9 or abs(fb) > 1e9:
        return False
    return abs(fa - fb) <= tolerance * max(1.0, abs(fa), abs(fb))


def expressions_equivalent(a: Any, b: Any, variables: Any = None,
                           tolerance: float = 1e-9, samples: int = 24) -> bool:
    """Return True when two symbolic expressions match on deterministic samples.

    Fail closed: invalid input, domains with fewer than 8 valid points, non-finite
    values or huge values all return False.
    """
    try:
        if not isinstance(a, str) or not isinstance(b, str):
            return False
        names = validate_variables(variables if variables is not None else [])
        if isinstance(samples, bool) or not isinstance(samples, int) or samples < 8:
            return False
        if isinstance(tolerance, bool):
            return False
        tol = float(tolerance)
        if not math.isfinite(tol) or tol < 0:
            return False
        expr_a = normalize_symbolic(a, names)
        expr_b = normalize_symbolic(b, names)
        tree_a = ast.parse(expr_a, mode="eval")
        tree_b = ast.parse(expr_b, mode="eval")
        if not names:
            va = _eval_node(tree_a, {})
            vb = _eval_node(tree_b, {})
            return _symbolic_close(va, vb, tol)
        valid = 0
        seeds = (0x5EED5A17 ^ (len(names) * 1009), 0x0C0FFEE2 ^ (len(names) * 7919))
        for seed in seeds:
            for env in _sample_envs(names, samples, seed):
                try:
                    va = _eval_node(tree_a, env)
                    vb = _eval_node(tree_b, env)
                except (CalcError, ValueError, TypeError, OverflowError, ZeroDivisionError, RecursionError):
                    continue
                if isinstance(va, bool) or isinstance(vb, bool):
                    continue
                if not isinstance(va, (int, float)) or not isinstance(vb, (int, float)):
                    continue
                try:
                    fa = float(va); fb = float(vb)
                except (OverflowError, ValueError):
                    continue
                if not (math.isfinite(fa) and math.isfinite(fb)):
                    continue
                if abs(fa) > 1e9 or abs(fb) > 1e9:
                    continue
                valid += 1
                if not _symbolic_close(fa, fb, tol):
                    return False
        return valid >= 8
    except Exception:
        return False


def _safe_pow(base: Any, exponent: Any) -> Any:
    if isinstance(exponent, (int, float)) and abs(exponent) > MAX_EXPONENT and abs(base) > 1:
        raise CalcError("exponent is too large")
    if isinstance(base, int) and isinstance(exponent, int) and exponent > 0 and abs(base) > 1:
        if exponent * math.log10(abs(base)) > MAX_INT_DIGITS:
            raise CalcError("result is too large")
    result = base ** exponent
    if isinstance(result, complex):
        raise CalcError("result is not a real number")
    return result


def _eval_node(node: ast.AST, env: Optional[Dict[str, Any]] = None) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, env)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise CalcError("only numeric literals are allowed")
        return node.value
    if isinstance(node, ast.Name):
        if env is not None and node.id in env:
            return env[node.id]
        key = node.id.lower()
        if key in _CONSTANTS:
            return _CONSTANTS[key]
        raise CalcError("unknown name: %s" % node.id[:40])
    if isinstance(node, ast.UnaryOp):
        op = _UNARY_OPS.get(type(node.op))
        if op is None:
            raise CalcError("unsupported unary operator")
        return op(_eval_node(node.operand, env))
    if isinstance(node, ast.BinOp):
        left = _eval_node(node.left, env); right = _eval_node(node.right, env)
        if isinstance(node.op, ast.Pow):
            return _safe_pow(left, right)
        op = _BIN_OPS.get(type(node.op))
        if op is None:
            raise CalcError("unsupported operator")
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
            raise CalcError("division by zero")
        result = op(left, right)
        if isinstance(result, complex):
            raise CalcError("result is not a real number")
        return result
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name):
            raise CalcError("only direct function calls are allowed")
        fname = node.func.id.lower()
        if fname in ("sqrt",) and len(node.args) == 1 and not node.keywords:
            arg = _eval_node(node.args[0], env)
            if arg < 0:
                raise CalcError("square root of a negative number")
            return math.sqrt(arg)
        if fname in ("factorial",) and len(node.args) == 1 and not node.keywords:
            arg = _eval_node(node.args[0], env)
            if isinstance(arg, bool) or not isinstance(arg, (int, float)) or arg != int(arg) or arg < 0:
                raise CalcError("factorial needs a non-negative integer")
            if arg > MAX_FACTORIAL:
                raise CalcError("factorial input is too large")
            return math.factorial(int(arg))
        if fname == "pow" and len(node.args) == 2 and not node.keywords:
            base, exponent = _eval_node(node.args[0], env), _eval_node(node.args[1], env)
            return _safe_pow(base, exponent)
        if fname == "root" and len(node.args) == 2 and not node.keywords:
            value, degree = _eval_node(node.args[0], env), _eval_node(node.args[1], env)
            if degree == 0:
                raise CalcError("root degree cannot be zero")
            return math.copysign(abs(value) ** (1.0 / degree), value) if value < 0 and int(degree) % 2 == 1 else value ** (1.0 / degree)
        fn = _FUNCTIONS.get(fname)
        if fn is None:
            raise CalcError("unknown function: %s" % node.func.id[:40])
        if len(node.args) > 4:
            raise CalcError("too many arguments")
        if fname in ("comb", "perm") and len(node.args) == 2:
            n, k = _eval_node(node.args[0], env), _eval_node(node.args[1], env)
            if isinstance(n, bool) or isinstance(k, bool) or n != int(n) or k != int(k) or n < 0 or k < 0:
                raise CalcError("%s needs non-negative integers" % fname)
            if n > 10000:
                raise CalcError("input is too large")
            result = fn(int(n), int(k))
            if isinstance(result, int) and result.bit_length() > 13000:
                raise CalcError("result is too large")
            return result
        args = [_eval_node(a, env) for a in node.args]
        kwargs: Dict[str, Any] = {}
        for kw in node.keywords:
            if kw.arg is None:
                raise CalcError("**kwargs are not allowed")
            kwargs[kw.arg] = _eval_node(kw.value, env)
        if fname == "log" and len(args) == 2:
            return math.log(args[0], args[1])
        if fname == "ln" and len(args) == 2:
            return math.log(args[0], args[1])
        if fname == "round" and kwargs:
            raise CalcError("round keyword arguments are not supported")
        for a in args:
            if isinstance(a, (int, float)) and abs(a) > 1e308:
                raise CalcError("number is too large")
        try:
            result = fn(*args, **kwargs) if kwargs else fn(*args)
        except CalcError:
            raise
        except (ValueError, TypeError, OverflowError, ZeroDivisionError) as exc:
            raise CalcError(str(exc)[:160] or "math error")
        if isinstance(result, complex):
            raise CalcError("result is not a real number")
        if isinstance(result, float) and (math.isnan(result) or math.isinf(result)):
            if math.isnan(result):
                raise CalcError("result is not a number")
        return result
    raise CalcError("unsupported expression syntax")


def format_number(value: Any, precision: int = 10) -> str:
    """Human-friendly number string without trailing noise."""
    try:
        v = float(value)
    except (TypeError, ValueError, OverflowError):
        try:
            return str(value)
        except (ValueError, OverflowError):
            return "number is too large to display"
    if math.isnan(v):
        return "NaN"
    if math.isinf(v):
        return "infinity" if v > 0 else "-infinity"
    if v == 0:
        return "0"
    if abs(v - round(v)) < 1e-12 and abs(v) < 1e15:
        return str(int(round(v)))
    s = ("%.*g" % (max(2, min(int(precision or 10), 15)), v))
    if "e" in s:
        # Use plain decimal for moderate magnitudes.
        if 1e-6 <= abs(v) < 1e15:
            s = ("%.*f" % (max(0, 10 - int(math.floor(math.log10(abs(v)))) - 1), v)).rstrip("0").rstrip(".")
    else:
        s = s.rstrip("0").rstrip(".") if "." in s else s
    return s


def calculate(expression: Any, precision: int = 10) -> Dict[str, Any]:
    """Safely evaluate an arithmetic expression.

    Returns {"ok": True, "expression": cleaned, "value": number, "display": "..."}
    or {"ok": False, "error": "..."}.
    """
    try:
        cleaned = _clean_expr(expression)
        tree = ast.parse(cleaned, mode="eval")
        value = _eval_node(tree)
        if isinstance(value, complex):
            raise CalcError("result is not a real number")
        if isinstance(value, float):
            if math.isnan(value):
                raise CalcError("result is not a number")
            if math.isinf(value):
                raise CalcError("result is too large")
            if value == 0:
                value = 0.0
        return {"ok": True, "expression": cleaned, "value": value, "display": format_number(value, precision)}
    except CalcError as exc:
        return {"ok": False, "error": str(exc)[:300]}
    except SyntaxError:
        return {"ok": False, "error": "could not parse the expression"}
    except RecursionError:
        return {"ok": False, "error": "expression is too deeply nested"}
    except Exception as exc:
        return {"ok": False, "error": (str(exc)[:200] or "could not calculate that")}


def _norm_unit(unit: Any) -> str:
    raw = str(unit or "").strip().lower()
    raw = raw.replace(" ", "").replace("_", "").replace("-", "")
    raw = raw.replace("degreesc", "c").replace("degreec", "c").replace("degc", "c")
    raw = raw.replace("degreesf", "f").replace("degreef", "f").replace("degf", "f")
    raw = raw.replace("º", "°").replace("℃", "°c").replace("℉", "°f")
    if raw in ("°c", "celsius"):
        return "c"
    if raw in ("°f", "fahrenheit"):
        return "f"
    if raw in ("kelvins",):
        return "k"
    return raw


def _temperature_to_c(value: float, unit: str) -> float:
    if unit == "c":
        return value
    if unit == "f":
        return (value - 32.0) * 5.0 / 9.0
    if unit == "k":
        return value - 273.15
    raise CalcError("unknown temperature unit")


def _temperature_from_c(value: float, unit: str) -> float:
    if unit == "c":
        return value
    if unit == "f":
        return value * 9.0 / 5.0 + 32.0
    if unit == "k":
        return value + 273.15
    raise CalcError("unknown temperature unit")


def convert_units(value: Any, from_unit: Any, to_unit: Any) -> Dict[str, Any]:
    """Convert a numeric value between compatible units.

    Returns {"ok": True, "value": float, "display": "...", "from": {...}, "to": {...}}
    or {"ok": False, "error": "..."}.
    """
    try:
        if isinstance(value, bool):
            raise CalcError("value must be a number")
        try:
            num = float(value)
        except (TypeError, ValueError):
            raise CalcError("value must be a number")
        if math.isnan(num) or math.isinf(num):
            raise CalcError("value must be a finite number")
        src = _norm_unit(from_unit); dst = _norm_unit(to_unit)
        src_raw = str(from_unit or "").strip()
        dst_raw = str(to_unit or "").strip()

        def lookup(unit: str):
            for cat, table in _UNITS.items():
                if unit in table:
                    return cat, table[unit]
            return None, None

        # Common temperature symbols (before stripping spaces).
        if src_raw.lower() in ("°c", "℃", "celsius", "degree celsius", "degrees celsius"):
            src = "c"
        if src_raw.lower() in ("°f", "℉", "fahrenheit", "degree fahrenheit", "degrees fahrenheit"):
            src = "f"
        if dst_raw.lower() in ("°c", "℃", "celsius", "degree celsius", "degrees celsius"):
            dst = "c"
        if dst_raw.lower() in ("°f", "℉", "fahrenheit", "degree fahrenheit", "degrees fahrenheit"):
            dst = "f"

        # If the direct normalized lookup misses (e.g. m/s), try raw lower stripped of spaces only.
        if src in ("c", "f", "k") and dst in ("c", "f", "k"):
            try:
                celsius = _temperature_to_c(num, src)
                converted = _temperature_from_c(celsius, dst)
                return {"ok": True, "value": converted, "display": format_number(converted) + " " + dst_raw,
                        "from": {"value": num, "unit": src_raw}, "to": {"value": converted, "unit": dst_raw}}
            except CalcError:
                raise
        cat_s, def_s = lookup(src)
        if def_s is None:
            # handle m/s, km/h style aliases
            compact = str(from_unit or "").strip().lower().replace(" ", "")
            for cat, table in _UNITS.items():
                if compact in table:
                    cat_s, def_s = cat, table[compact]; src = compact; break
        cat_d, def_d = lookup(dst)
        if def_d is None:
            compact = str(to_unit or "").strip().lower().replace(" ", "")
            for cat, table in _UNITS.items():
                if compact in table:
                    cat_d, def_d = cat, table[compact]; dst = compact; break
        if def_s is None:
            raise CalcError("unknown unit: %s" % src_raw[:40])
        if def_d is None:
            raise CalcError("unknown unit: %s" % dst_raw[:40])
        if cat_s != cat_d:
            raise CalcError("cannot convert %s (%s) to %s (%s)" % (src_raw[:25], cat_s, dst_raw[:25], cat_d))
        if cat_s == "temperature":
            celsius = _temperature_to_c(num, def_s[0])
            converted = _temperature_from_c(celsius, def_d[0])
        else:
            base = num * def_s[1]
            converted = base / def_d[1]
        return {"ok": True, "value": converted, "display": format_number(converted) + " " + dst_raw,
                "from": {"value": num, "unit": src_raw}, "to": {"value": converted, "unit": dst_raw}}
    except CalcError as exc:
        return {"ok": False, "error": str(exc)[:300]}
    except Exception as exc:
        return {"ok": False, "error": (str(exc)[:200] or "could not convert those units")}


def units_for(category: str) -> list:
    """Return canonical unit names in a category (useful for tool descriptions/tests)."""
    table = _UNITS.get(str(category or "").strip().lower())
    if not table:
        return []
    seen = []
    for _alias, (canon, _factor) in table.items():
        if canon not in seen:
            seen.append(canon)
    return seen


def numeric_match(actual: Any, expected: Any, tolerance: float = 0.0, rel_tolerance: float = 0.0) -> bool:
    """Compare a learner's numeric answer with an expected numeric answer."""
    try:
        a = float(actual); e = float(expected)
    except (TypeError, ValueError):
        return False
    if math.isnan(a) or math.isnan(e) or not math.isfinite(a) or not math.isfinite(e):
        return False
    diff = abs(a - e)
    if diff <= max(0.0, float(tolerance or 0.0)):
        return True
    rel = max(0.0, float(rel_tolerance or 0.0))
    if rel <= 0 or e == 0:
        return False
    return diff <= abs(e) * rel


def parse_numeric_answer(text: Any) -> Optional[float]:
    """Extract a numeric value from a short answer like '5 m', '1,200', '3/4', '2.5e3'."""
    s = _LONG_DASH_RE.sub("-", str(text or "")).strip()
    if not s:
        return None
    s = s.replace(",", "")
    fm = re.match(r"^\s*([-+]?\d+)\s*/\s*(\d+)", s)
    if fm:
        if int(fm.group(2)) == 0:
            return None
        return int(fm.group(1)) / int(fm.group(2))
    m = re.search(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", s)
    if m:
        try:
            return float(m.group(0))
        except ValueError:
            return None
    return None


def handle_request(request: Any) -> Dict[str, Any]:
    """JSON request entry used by the Pi tool extension (zivo-research.ts runHelper)."""
    if not isinstance(request, dict):
        return {"ok": False, "error": "request must be a JSON object"}
    tool = str(request.get("tool") or request.get("action") or "calculate").strip().lower()
    if tool in ("calculate", "calc", "math"):
        return calculate(request.get("expression") or request.get("expr") or "", precision=request.get("precision") or 10)
    if tool in ("convert_units", "convert", "units"):
        return convert_units(
            request.get("value"),
            request.get("from") if request.get("from") is not None else request.get("from_unit"),
            request.get("to") if request.get("to") is not None else request.get("to_unit"),
        )
    return {"ok": False, "error": "unknown tool: %s" % tool[:40]}


if __name__ == "__main__":  # CLI: python3 stem_calc.py "2+2" | convert 10 km mi | JSON request | --serve-json
    import json
    import sys
    args = sys.argv[1:]
    if not args:
        print("usage: stem_calc.py <expression> | convert <value> <from> <to>")
        raise SystemExit(2)
    if len(args) == 1 and args[0].lstrip().startswith("{"):
        try:
            request = json.loads(args[0])
        except ValueError as exc:
            print(json.dumps({"ok": False, "error": "invalid JSON request: %s" % str(exc)[:120]}))
            raise SystemExit(1)
        res = handle_request(request)
        print(json.dumps(res, ensure_ascii=False))
        raise SystemExit(0 if res.get("ok") else 1)
    if args[0] == "convert" and len(args) == 4:
        res = convert_units(args[1], args[2], args[3])
    else:
        res = calculate(" ".join(args))
    print(json.dumps(res, ensure_ascii=False) if "--json" in args else (res.get("display") if res.get("ok") else res.get("error")))
    raise SystemExit(0 if res.get("ok") else 1)
