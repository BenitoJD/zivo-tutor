#!/usr/bin/env python3
"""Deterministic speakable-text cleanup before cloud TTS.

Turns formulas, LaTeX, symbols, units and common acronyms into words a TTS voice
reads naturally. Plain prose is returned byte-identical so speech timing stays
exact for normal replies; callers skip word timing when the text changed.
"""
from __future__ import annotations

import re
from typing import Any

LONG_DASHES = "\u2012\u2013\u2014\u2015"

_GREEK = {
    "alpha": "alpha", "beta": "beta", "gamma": "gamma", "delta": "delta", "epsilon": "epsilon",
    "theta": "theta", "lambda": "lambda", "mu": "mu", "pi": "pi", "rho": "rho", "sigma": "sigma",
    "tau": "tau", "phi": "phi", "omega": "omega", "Delta": "delta", "Sigma": "sigma", "Omega": "omega",
}
_COMMANDS = {
    "times": "times", "cdot": "times", "div": "divided by", "pm": "plus or minus", "mp": "minus or plus",
    "le": "less than or equal to", "leq": "less than or equal to", "ge": "greater than or equal to",
    "geq": "greater than or equal to", "ne": "not equal to", "neq": "not equal to", "approx": "approximately",
    "equiv": "equivalent to", "infty": "infinity", "sum": "sum of", "prod": "product of", "int": "integral of",
    "lim": "limit", "to": "to", "rightarrow": "leads to", "leftarrow": "comes from", "Rightarrow": "implies",
    "sin": "sine", "cos": "cosine", "tan": "tangent", "log": "log", "ln": "natural log", "exp": "exponential",
    "max": "maximum", "min": "minimum", "deg": "degrees", "circ": "degrees", "ldots": "dot dot dot",
    "dots": "dot dot dot", "cdots": "dot dot dot", "quad": " ", "qquad": " ", "left": "", "right": "",
    "displaystyle": "", "textstyle": "", "mathrm": "", "mathbf": "", "mathit": "", "operatorname": "",
}
_ACRONYMS = {
    "SQL": "sequel", "JSON": "jason", "NASA": "nasa", "UNESCO": "unesco", "RAM": "ram", "ROM": "rom",
    "OK": "okay", "AI": "A I", "API": "A P I", "CPU": "C P U", "GPU": "G P U", "HTML": "H T M L",
    "HTTP": "H T T P", "HTTPS": "H T T P S", "URL": "U R L", "CSS": "C S S", "PDF": "P D F", "OCR": "O C R",
    "CSV": "C S V", "DNA": "D N A", "RNA": "R N A", "ATP": "A T P", "ML": "M L", "LLM": "L L M",
    "MCP": "M C P", "IDE": "I D E", "FAQ": "F A Q", "CEO": "C E O", "GDP": "G D P", "USA": "U S A",
    "UK": "U K", "UN": "U N",
}
_UNICODE_SYMBOL_REPLACEMENTS = (
    ("°C", " degrees Celsius"), ("°F", " degrees Fahrenheit"), ("°", " degrees "),
    ("×", " times "), ("÷", " divided by "), ("±", " plus or minus "), ("≤", " less than or equal to "),
    ("≥", " greater than or equal to "), ("≠", " not equal to "), ("≈", " approximately "),
    ("∞", " infinity "), ("√", " square root of "), ("²", " squared "), ("³", " cubed "),
    ("→", " leads to "), ("←", " comes from "), ("⇒", " implies "), ("∴", " therefore "),
    ("π", " pi "), ("∑", " sum of "), ("∫", " integral of "), ("−", " minus "), ("\u2013", " to "),
)
_UNIT_PATTERNS = [
    (re.compile(r"(?<=\d)\s*km/h\b", re.I), " kilometers per hour"),
    (re.compile(r"(?<=\d)\s*m/s\b", re.I), " meters per second"),
    (re.compile(r"(?<=\d)\s*kg\b"), " kilograms"),
    (re.compile(r"(?<=\d)\s*mg\b"), " milligrams"),
    (re.compile(r"(?<=\d)\s*km\b"), " kilometers"),
    (re.compile(r"(?<=\d)\s*cm\b"), " centimeters"),
    (re.compile(r"(?<=\d)\s*mm\b"), " millimeters"),
    (re.compile(r"(?<=\d)\s*mL\b"), " milliliters"),
    (re.compile(r"(?<=\d)\s*ml\b"), " milliliters"),
    (re.compile(r"(?<=\d)\s*kJ\b"), " kilojoules"),
    (re.compile(r"(?<=\d)\s*kPa\b"), " kilopascals"),
]
_CURRENCY_PATTERNS = [
    (re.compile(r"\$(\d(?:[\d,]*\d)?(?:\.\d+)?)(?![\w])"), r"\1 dollars"),
    (re.compile(r"€(\d(?:[\d,]*\d)?(?:\.\d+)?)"), r"\1 euros"),
    (re.compile(r"£(\d(?:[\d,]*\d)?(?:\.\d+)?)"), r"\1 pounds"),
    (re.compile(r"₹(\d(?:[\d,]*\d)?(?:\.\d+)?)"), r"\1 rupees"),
]
_BARE_MATH_RE = re.compile(
    r"(?<![\w/.-])((?:-?\d+(?:\.\d+)?[A-Za-z]?|[A-Za-z]\w*)(?:\s*[+\-*/=^]\s*(?:-?\d+(?:\.\d+)?[A-Za-z]?|[A-Za-z]\w*)){1,})(?![\w])"
)
_ACRONYM_RE = re.compile(r"\b[A-Z]{2,7}\b")
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def _sqrt_repl(m: re.Match) -> str:
    inner = str(m.group(2) or "").strip()
    label = inner if re.fullmatch(r"[A-Za-z0-9.]+", inner) else "(%s)" % inner
    if m.group(1):
        return " %s root of %s " % (m.group(1), label)
    return " square root of %s " % label


def _is_currency_prose(inner: str) -> bool:
    s = str(inner or "").strip()
    if not s:
        return False
    if re.fullmatch(r"\d[\d,]*(?:\.\d+)?(?:\s*(?:[-\u2013,]|and|or|to)\s*)?", s, re.I):
        return True
    if re.fullmatch(r"[\d.,\s-]+", s):
        return True
    return False


def _looks_like_math_inner(inner: str) -> bool:
    s = str(inner or "").strip()
    if not s or _is_currency_prose(s):
        return False
    if re.fullmatch(r"[A-Z]{2,}", s):
        return False
    return bool(re.search(r"[A-Za-z\\^_{}=<>+\-*/()\[\]|]", s))


def _convert_inline_dollars(text: str) -> str:
    """Turn balanced $...$ pairs with math content into spoken words before currency."""
    out = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n and text[i + 1] == "$":
            out.append("$")
            i += 2
            continue
        if ch == "$":
            j = i + 1
            while j < n and text[j] != "$" and text[j] != "\n":
                j += 1
            if j < n and text[j] == "$":
                inner = text[i + 1:j]
                if _looks_like_math_inner(inner):
                    out.append(" " + _speak_math(inner) + " ")
                else:
                    out.append(text[i:j + 1])
                i = j + 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _speak_math(expr: str) -> str:
    s = str(expr or "").strip()
    if not s:
        return ""
    s = re.sub(r"\\(?:begin|end)\s*\{[^{}]*\}", " ", s)
    s = re.sub(r"\\(?:xrightarrow|xleftarrow)\s*\{([^{}]*)\}", lambda m: " leads to " + str(m.group(1) or "") + " ", s)
    # Brace commands: \frac{a}{b}, \sqrt{x}, \text{...}, \mathbf{...}, \ce{...}.
    for _ in range(4):
        s2 = re.sub(r"\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", lambda m: "(%s) over (%s)" % (m.group(1), m.group(2)), s)
        s2 = re.sub(r"\\sqrt\s*(?:\[([^\]]*)\])?\s*\{([^{}]*)\}", _sqrt_repl, s2)
        s2 = re.sub(r"\\(?:text|mathrm|mathbf|mathit|operatorname|mbox|ce|pu|vec|overline|underline|bar|hat|tilde|dot|ddot|widehat|widetilde)\s*\{([^{}]*)\}", r"\1", s2)
        if s2 == s:
            break
        s = s2
    # Superscripts and subscripts: x^{2}, a_{n}, x^2.
    s = re.sub(r"\^\s*(?:\{\s*2\s*\}|2(?!\d))", " squared", s)
    s = re.sub(r"\^\s*(?:\{\s*3\s*\}|3(?!\d))", " cubed", s)
    def _pow(m: re.Match) -> str:
        inner = (m.group(1) if m.group(1) is not None else m.group(2) or "").strip()
        return " to the power of " + inner
    s = re.sub(r"\^\s*\{([^{}]+)\}", _pow, s)
    s = re.sub(r"\^\s*([A-Za-z0-9]+)", _pow, s)
    s = re.sub(r"_\s*\{([^{}]+)\}", lambda m: " sub " + m.group(1).strip(), s)
    s = re.sub(r"_\s*([A-Za-z0-9]+)", lambda m: " sub " + m.group(1), s)
    # Backslash commands: longest first.
    for name in sorted(_COMMANDS, key=len, reverse=True):
        s = s.replace("\\" + name, " %s " % _COMMANDS[name])
    for name in sorted(_GREEK, key=len, reverse=True):
        s = s.replace("\\" + name, " %s " % _GREEK[name])
    s = re.sub(r"\\[A-Za-z]+", " ", s)
    s = s.replace("{", " ").replace("}", " ").replace("\\", " ")
    s = s.replace("&", " and ").replace("%", " percent ").replace("_", " ").replace("$", " ")
    # Operator words.
    s = re.sub(r"(?<=\d)(?=[A-Za-z]\b)", " ", s)
    s = s.replace("<=", " less than or equal to ").replace(">=", " greater than or equal to ")
    s = s.replace("!=", " not equal to ").replace("->", " leads to ")
    s = s.replace("=", " equals ").replace("+", " plus ").replace("*", " times ")
    s = re.sub(r"\s*/\s*", " divided by ", s)
    s = re.sub(r"(?<=\S)-(?=\S|\s)", " minus ", s)
    s = re.sub(r"(?<![\w)])-(?=\s*\d)", " negative ", s)
    s = s.replace("<", " less than ").replace(">", " greater than ")
    return re.sub(r"\s+", " ", s).strip()


def _speak_bare_math(m: re.Match) -> str:
    expr = m.group(1)
    if not re.search(r"[0-9=^*/+]", expr):
        return expr
    if not re.search(r"[0-9]", expr) and "=" not in expr:
        return expr
    return _speak_math(expr)


def to_spoken_text(text: Any, *, prose_friendly: bool = False, lang: str = "") -> str:
    """Convert math/LaTeX/symbols/units/acronyms into speakable words (plain prose unchanged).

    ``prose_friendly=True`` is used for long-form audiobook narration: it keeps
    ordinary all-caps words and book titles intact, leaves acronyms for the TTS
    voice to read naturally, and turns numeric ranges such as 3-5 into "3 to 5".
    """
    raw = str(text if text is not None else "")
    if not raw:
        return ""
    s = raw
    # Math delimiters first (display then inline). Inline $...$ with math content is
    # converted before currency so a leading number like $6CO_2 stays math; currency
    # pairs like "$5 and $10" are left to the currency pass.
    def _dollar_math(m: re.Match) -> str:
        inner = m.group(1)
        if _is_currency_prose(inner):
            return m.group(0)
        return " " + _speak_math(inner) + " "
    s = re.sub(r"\$\$(.+?)\$\$", lambda m: " " + _speak_math(m.group(1)) + " ", s, flags=re.S)
    s = re.sub(r"\\\[(.+?)\\\]", lambda m: " " + _speak_math(m.group(1)) + " ", s, flags=re.S)
    s = re.sub(r"\\\((.+?)\\\)", lambda m: " " + _speak_math(m.group(1)) + " ", s, flags=re.S)
    s = _convert_inline_dollars(s)
    # Markdown structure and emphasis/code markers (for the ear, not the eye).
    s = re.sub(r"(?m)^\s{0,3}(?:```|~~~)[^\n]*$", "", s)
    s = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", s)
    s = re.sub(r"(?m)^\s{0,3}>\s?", "", s)
    s = re.sub(r"(?m)^\s{0,3}[-*+]\s+", "", s)
    s = re.sub(r"\[([^\]\n]+)\]\((?:https?://)[^)\s]+\)", r"\1", s)
    s = re.sub(r"`([^`]+)`", r"\1", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
    s = re.sub(r"__([^_]+)__", r"\1", s)
    s = re.sub(r"~~([^~]+)~~", r"\1", s)
    # Unicode symbols and units.
    for sym, words in _UNICODE_SYMBOL_REPLACEMENTS:
        s = s.replace(sym, words)
    for pat, repl in _UNIT_PATTERNS:
        s = pat.sub(repl, s)
    for pat, repl in _CURRENCY_PATTERNS:
        s = pat.sub(repl, s)
    s = s.replace("%", " percent ")
    if prose_friendly:
        # Numeric ranges and hyphenated names read better as words than as subtraction.
        s = re.sub(r"(?<=\d)\s*[-]\s*(?=\d)", " to ", s)
        s = re.sub(r"(?<=[A-Za-z])-(?=\d)", " ", s)
    # Bare inline formulas with numbers/operators.
    s = _BARE_MATH_RE.sub(_speak_bare_math, s)
    # snake_case then camelCase identifiers.
    s = re.sub(r"\b([A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+)\b", lambda m: m.group(1).replace("_", " "), s)
    s = _CAMEL_RE.sub(" ", s)
    # Acronyms.
    en_lang = (not lang) or str(lang).lower().startswith("en")
    _COMMON_CAPS = {
        "THE", "ALL", "AND", "OF", "IN", "TO", "IS", "IT", "ON", "OR", "AS", "AT", "BY", "BE", "WE",
        "HE", "NO", "SO", "UP", "DO", "IF", "MY", "ME", "US", "AN", "GO", "YOU", "ARE", "FOR", "NOT",
        "BUT", "HIS", "HER", "HAS", "HAD", "WAS", "ONE", "OUT", "NOW", "HOW", "WHO", "WHY", "DAY", "NEW",
    }

    def _acronym(m: re.Match) -> str:
        tok = m.group(0)
        if tok in ("I", "A"):
            return tok
        if tok in ("AM", "PM"):
            return " ".join(tok)
        if prose_friendly:
            if tok in _COMMON_CAPS:
                return tok
            if not en_lang:
                return tok
            # Keep normal all-caps words, titles and known acronyms for the voice.
            if tok in _ACRONYMS or (len(tok) >= 4 and re.search(r"[AEIOU]", tok)):
                return tok
            return " ".join(tok)
        if tok in _ACRONYMS:
            return _ACRONYMS[tok]
        return " ".join(tok)

    s = _ACRONYM_RE.sub(_acronym, s)
    s = s.replace("$", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s
