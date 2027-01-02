#!/usr/bin/env python3
"""Deterministic quality evaluation for catalog MCQs.

This module turns MCQ item-writing research into an inspectable rubric. It is
pure and shared by the offline evaluation runner, tests and the authoring
pipeline. The rubric measures six dimensions: validity, clarity, distractor
quality, explanation quality, passage support and presentation style.

It is deliberately deterministic: an LLM judge still handles factual accuracy,
while these checks catch structural and item-writing flaws consistently on
every item without another model call.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import mcq_formats
import mcq_standalone

_WS_RE = re.compile(r"\s+")
_WORD_RE = re.compile(r"[a-z0-9]+")
_MARKUP_RE = re.compile(r"<[a-zA-Z/][^>]*>|```|`")
_LONG_DASH_RE = re.compile(r"[\u2012\u2013\u2014\u2015]")
_SMART_QUOTE_RE = re.compile(r"[\u2018\u2019\u201c\u201d]")
_NEGATIVE_STEM_RE = re.compile(r"\b(?:which of the following is|which is)\s+(not|except)\b", re.I)
_UNFOCUSED_STEM_RE = re.compile(
    r"^(?:(?:which|what)(?:\s+of\s+the\s+following)?"
    r"(?:\s+(?:statement|statements|option|options|choice|choices))?"
    r"\s+(?:is|are)(?:\s*/\s*are)?\s+(?:true|false|correct|incorrect)"
    r"|choose\s+the\s+(?:correct|right|best)\s+(?:option|statement|answer)"
    r"|select\s+the\s+(?:correct|right|best)\s+(?:option|statement|answer))\s*[?.!]*$",
    re.I,
)
_OPTION_LABEL_RE = re.compile(r"\boptions?\s+(?:[A-E]|[0-9])\b", re.I)
_ABSOLUTE_TERM_RE = re.compile(
    r"\b(?:always|never|every|all|none|completely|entirely|must|impossible)\b",
    re.I,
)
_REFUTATION_RE = re.compile(
    r"\b(?:incorrect|wrong|not|false|rather|instead|while|whereas|fails?|cannot|"
    r"does not|do not|unlike|contrast|misconception|confus|error|trap|distractor|"
    r"eliminat)\b",
    re.I,
)
_GENERIC_EXPLANATION_RE = re.compile(
    r"(?:the correct answer is\b[^.]{0,300}\bthe other options do not match"
    r"|\bremember the key fact behind the correct answer\b"
    r"|\bthis option is the (?:accurate|correct) answer\b"
    r"|\bthis option does not match the established fact\b"
    r"|\bother options do not match the fact asked\b"
    r"|\bamong the given choices\b[^.]{0,300}\b(?:is|are) the accepted answer\b"
    r"|\bdo not answer the question as asked\b"
    r"|\bdoes not answer the question as asked\b)",
    re.I | re.S,
)
_GENERIC_NOTE_RE = re.compile(
    r"^\s*(?:correct|incorrect|wrong|not supported)\s*-?\s*[-\u2012\u2013\u2014\u2015:]?\s*"
    r"(?:this option is the (?:accurate|correct) answer|"
    r"this option does not match the established fact|"
    r"the other options do not match[^.]*|"
    r"this option does not answer the question as asked)"
    r"[.!]?\s*$",
    re.I | re.S,
)
_NOTE_LABEL_RE = re.compile(
    r"^\s*(correct|incorrect|wrong|not supported)\s*[-\u2012\u2013\u2014\u2015:]\s*(.*)$",
    re.I | re.S,
)
_NOTE_FRAGMENT_RE = re.compile(
    r"^(?:and|but|or|while|whereas|yet|so|as|which|who|whom|whose|where|when|"
    r"that|because|if|unless|although|though|after|before|during|until|since|"
    r"nor|then|than|divided|given|based|called|known|considered|used|taken|"
    r"formed|written|derived|obtained|calculated|multiplied|subtracted|added|"
    r"giving|making|leaving|showing|meaning|using|allowing|resulting|requiring|"
    r"including|placing|putting|subtracting|multiplying|dividing|covering|"
    r"assigning|representing|depending|stating|assuming|in|on|at|by|from|for|"
    r"with|without|through|under|over|per)\b",
    re.I,
)
_NOTE_OPERATOR_START_RE = re.compile(r"^\s*(?:[=+*/<>]|[-+]\s*\d)")
_NOTE_EQUATION_RE = re.compile(
    r"\d\s*(?:[+\-*/x×÷^]|equals?)\s*\d|\d\s*=\s*[-+]?\d|=\s*[-+]?\d"
)
_NOTE_FINITE_VERB_RE = re.compile(
    r"\b(?:am|is|are|was|were|be|been|being|has|have|had|do|does|did|"
    r"can|could|may|might|must|shall|should|will|would|"
    r"mean|means|equal|equals|refer|refers|show|shows|give|gives|occur|occurs|"
    r"require|requires|represent|represents|indicate|indicates|measure|measures|"
    r"result|results|lead|leads|leave|leaves|make|makes|take|takes|took|"
    r"come|comes|came|go|goes|went|follow|follows|match|matches|contain|contains|"
    r"include|includes|exclude|excludes|describe|describes|name|names|list|lists|"
    r"state|states|use|uses|work|works|fail|fails|count|counts|add|adds|"
    r"subtract|subtracts|multiply|multiplies|divide|divides|produce|produces|"
    r"build|builds|form|forms|host|hosts|reject|rejects|keep|keeps|hold|holds|"
    r"remove|removes|store|stores|return|returns|print|prints|set|sets|get|gets|"
    r"call|calls|create|creates|allow|allows|prevent|prevents|stop|stops|"
    r"start|starts|run|runs|ran|move|moves|change|changes|increase|increases|"
    r"decrease|decreases|reduce|reduces|depend|depends|matter|matters|explain|"
    r"explains|teach|teaches|prove|proves|support|supports|fit|fits|belong|"
    r"belongs|apply|applies|arise|arises|cause|causes|avoid|avoids|protect|"
    r"protects|prohibit|prohibits|guarantee|guarantees|abolish|abolishes|"
    r"establish|establishes|announce|announces|declare|declares|ask|asks|"
    r"answer|answers|carry|carries|begin|begins|began|end|ends|put|puts|"
    r"say|says|tell|tells|know|knows|think|thinks|see|sees|look|looks|feel|feels|"
    r"need|needs|want|wants|live|lives|die|dies|remain|remains|seem|seems|"
    r"become|becomes|help|helps|play|plays|stay|stays|try|tries|write|writes|"
    r"wrote|find|finds|found|keep|keeps|kept|left|meant|made|gave|built)\b",
    re.I,
)
_NOTE_LOWER_VERB_RE = re.compile(r"\b[a-z]{2,}(?:s|ed)\b")
_LEADING_PARTICIPLE_RE = re.compile(
    r"^(?:divided|given|based|called|known|considered|used|taken|formed|"
    r"written|derived|obtained|calculated|multiplied|subtracted|added|giving|"
    r"making|leaving|showing|meaning|using|allowing|resulting|requiring|"
    r"including|placing|putting|multiplying|dividing|covering|assigning|"
    r"representing|depending|stating|assuming)\b",
    re.I,
)
_NOTE_TRAILING_INITIAL_RE = re.compile(
    r"(?:^|\s)(?:[A-Za-z]\.){2,}\s*$|\b(?:Dr|Mr|Mrs|Ms|Prof|Sr|Jr)\.?\s+[A-Za-z]\.\s*$"
)
_GARBLED_CONNECTOR_RE = re.compile(
    r"\b(?:and|or|but|the|is|are|was|were)\s*[.,;:]?$",
    re.I,
)
_NEXT_QUESTION_RE = re.compile(
    r"\bOr\s+(?:_{2,}|(?:what|which|who|when|where|how|why)\b)", re.I,
)
_REASONING_RE = re.compile(
    r"\b(?:because|since|therefore|means|requires|occurs?|represents?|indicates?|"
    r"shows?|measures?|equals?|gives?|results?|leads?|due to|so|thus|when|if)\b",
    re.I,
)
_STOPWORDS = frozenset((
    "the", "and", "for", "with", "from", "that", "this", "into", "are", "was",
    "were", "which", "what", "when", "where", "how", "who", "following", "above",
    "below", "correct", "answer", "option", "options", "statement", "statements",
    "question", "also", "than", "then", "they", "them", "their", "there", "these",
    "those", "have", "has", "had", "will", "would", "could", "should", "does",
    "did", "can", "may", "might", "been", "being", "about", "after", "before",
    "between", "during", "under", "over", "only", "very", "more", "most", "some",
    "such", "each", "both", "either", "neither", "other", "others", "same",
))

_FIXED_ORDER_FORMATS = frozenset((
    "assertion_reason", "statement_based", "match_list", "sequence_order",
    "error_spotting", "sentence_rearrangement",
))
_OPTIONAL_PASSAGE_WEIGHT = 10
_BLOCKING_ISSUES = frozenset((
    "validation_error", "scoring_artifact", "exam_metadata_artifact", "embedded_options",
    "misplaced_rearrangement_parts", "source_reference", "missing_context",
    "missing_statements", "missing_data", "missing_scenario", "dangling_stem",
    "negative_stem", "unfocused_stem", "answer_length_cue",
    "overlapping_options", "weak_explanation", "explanation_missing_answer",
    "explanation_missing_distractor_analysis", "generic_explanation",
    "garbled_item", "multi_question_bleed",
    "missing_option_notes", "weak_option_notes", "duplicate_option_notes",
    "fragmented_option_notes", "option_note_mismatch",
    "option_label_reference", "markup_or_long_dash", "smart_quotes",
    "passage_missing",
))
BLOCKING_ISSUES = _BLOCKING_ISSUES
FIXED_ORDER_FORMATS = _FIXED_ORDER_FORMATS


def _clean(value: Any, limit: int = 2400) -> str:
    return _WS_RE.sub(" ", str(value if value is not None else "")).strip()[:limit]


def item_format(item: Dict[str, Any]) -> str:
    return str(item.get("question_format") or item.get("format") or "single_best").strip().lower() or "single_best"


def item_question(item: Dict[str, Any]) -> str:
    return str(item.get("question") or item.get("stem") or item.get("prompt") or "")


def item_options(item: Dict[str, Any]) -> List[str]:
    raw = item.get("options")
    if not isinstance(raw, (list, tuple)):
        return []
    return [str(o) for o in raw]


def item_answer(item: Dict[str, Any]) -> Any:
    if "answer" in item:
        return item.get("answer")
    return item.get("answer_idx")


def explanation_core(item: Dict[str, Any]) -> str:
    explanation = item.get("explanation")
    if isinstance(explanation, dict):
        core = str(explanation.get("core") or "").strip()
        if core:
            return core
        return str(explanation.get("takeaway") or "").strip()
    return str(explanation if explanation is not None else "").strip()


def explanation_parts(item: Dict[str, Any]) -> List[str]:
    explanation = item.get("explanation")
    if isinstance(explanation, dict):
        parts = [str(explanation.get("core") or ""), str(explanation.get("takeaway") or "")]
        notes = explanation.get("option_notes")
        if isinstance(notes, list):
            parts.extend(str(note or "") for note in notes)
        return [part for part in parts if part.strip()]
    text = str(explanation if explanation is not None else "")
    return [text] if text.strip() else []


def explanation_text(item: Dict[str, Any]) -> str:
    return " ".join(explanation_parts(item)).strip()


def explanation_option_notes(item: Dict[str, Any]) -> List[str]:
    explanation = item.get("explanation")
    if isinstance(explanation, dict):
        notes = explanation.get("option_notes")
        if isinstance(notes, list):
            return [str(note or "") for note in notes]
    return []


def passage_text(item: Dict[str, Any]) -> str:
    direct = item.get("passage")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    payload = item.get("payload")
    if isinstance(payload, dict):
        stored = payload.get("passage")
        if isinstance(stored, str) and stored.strip():
            return stored.strip()
    return ""


def content_tokens(text: Any, *, min_len: int = 3) -> set:
    words = _WORD_RE.findall(str(text or "").casefold())
    out = set()
    for word in words:
        if len(word) < min_len or word.isdigit() or word in _STOPWORDS:
            continue
        if len(word) > 4 and word.endswith("ies"):
            word = word[:-3] + "y"
        elif len(word) > 4 and word.endswith(("ses", "xes", "zes", "ches", "shes")):
            word = word[:-2]
        elif len(word) > 4 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
            word = word[:-1]
        out.add(word)
    return out


def _token_set_list(options: Sequence[str]) -> List[set]:
    return [content_tokens(option) for option in options]


def _validation_error(item: Dict[str, Any], fmt: str, options: Sequence[str],
                      answer: Any, full_explanation: str) -> Optional[str]:
    kind = mcq_formats.answer_kind(fmt)
    raw: Dict[str, Any] = {
        "question": item_question(item),
        "options": [] if kind == "numeric" else list(options),
        "answer": answer,
        "explanation": full_explanation,
    }
    if kind == "numeric":
        raw["tolerance"] = item.get("tolerance", 0)
    if kind == "numeric":
        option_count = int(item.get("options_count") or 4)
    elif item.get("options_count"):
        option_count = int(item.get("options_count"))
    elif len(options) in (4, 5):
        option_count = len(options)
    else:
        option_count = 4
    try:
        clean, err = mcq_formats.validate_item(raw, fmt, option_count=option_count)
    except Exception:
        return "validation_error"
    if clean is None:
        return str(err or "validation_error")
    return None


def _answer_length_cue(fmt: str, options: Sequence[str], answer: Any) -> bool:
    if fmt in _FIXED_ORDER_FORMATS or mcq_formats.answer_kind(fmt) != "single":
        return False
    indices = mcq_formats.answer_indices(answer)
    if len(indices) != 1 or not 0 <= indices[0] < len(options) or len(options) < 2:
        return False
    key = options[indices[0]].strip()
    others = [options[i].strip() for i in range(len(options)) if i != indices[0]]
    if not key or not others:
        return False
    key_chars = len(key)
    max_other_chars = max(len(o) for o in others)
    key_words = len(key.split())
    max_other_words = max(len(o.split()) for o in others)
    if key_chars > max_other_chars * 1.35 and key_chars - max_other_chars >= 12:
        return True
    if key_words > max_other_words + 4 and key_words >= 6:
        return True
    return False


_OPTION_TOKEN_RE = re.compile(r"[A-Za-z0-9]+|[<>]=?|!=|[=+*/^%-]")
_SUBSET_STOPWORDS = frozenset((
    "the", "and", "for", "with", "from", "that", "this", "into", "are", "was",
    "were", "which", "what", "when", "where", "how", "who", "a", "an", "of", "to",
    "in", "on", "at", "by", "as", "is", "be", "or", "it", "its", "than", "then",
))
_QUALIFIER_WORDS = frozenset(("only", "just", "merely", "simply", "also", "too", "even", "exactly"))


def _overlapping_options(fmt: str, options: Sequence[str]) -> bool:
    """High-precision overlap check for options that repeat or subsume one another.

    Options built from the same terms in a different order (permutations),
    swapped term pairs, and contrast options such as must/need not or true/false
    are distinct claims, not overlaps. Only exact normalized duplicates and
    phrase containment are flagged deterministically; semantic overlap and
    synonym pairs are handled by the LLM reviewer.
    """
    if fmt in _FIXED_ORDER_FORMATS or len(options) < 2:
        return False
    normalized: List[Tuple[List[str], str]] = []
    for option in options:
        words = _OPTION_TOKEN_RE.findall(_clean(option, 800))
        normalized.append((words, " ".join(words)))
    for i in range(len(normalized)):
        words_i, text_i = normalized[i]
        if not text_i:
            continue
        core_i = [w for w in words_i if w.lower() not in _SUBSET_STOPWORDS
                  and w.lower() not in _QUALIFIER_WORDS]
        if not core_i:
            continue
        for j in range(i + 1, len(normalized)):
            words_j, text_j = normalized[j]
            if not text_j:
                continue
            if text_i == text_j:
                return True
            # Same terms in a different order are parallel contrast options, not overlaps.
            if sorted(words_i) == sorted(words_j):
                continue
            core_j = [w for w in words_j if w.lower() not in _SUBSET_STOPWORDS
                      and w.lower() not in _QUALIFIER_WORDS]
            # Options become identical once a hedge such as "only" is ignored
            # (ATP and NADPH / ATP and NADPH only): both can be true together.
            if sorted(core_i) == sorted(core_j):
                return True
    return False


_DOT_SENTINEL = "\u0001"
_ABBREV_DOT_RE = re.compile(
    r"\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|vs|etc|No|Fig|Figs|Rs|approx|Inc|"
    r"Ltd|Co|Govt|Vol|Vols|Pg|pp|Ed|Eds|al|cf|Dept|Dist|Univ|Assoc|Est|"
    r"Min|Max|Misc|Viz)\.",
    re.I,
)
_DOTTED_CHAIN_RE = re.compile(r"(?<![A-Za-z0-9])(?:[A-Za-z]{1,2}\.){2,}")
_INITIAL_BEFORE_NAME_RE = re.compile(
    r"(?<![A-Za-z0-9])([A-Z])\.(?=\s+(?:[A-Z]\.(?:\s+|$)|[A-Z][a-z]))"
)
_DECIMAL_DOT_RE = re.compile(r"(?<=\d)\.(?=\d)")
_ELLIPSIS_DOT_RE = re.compile(r"\.{2,}")
_SENTENCE_BOUNDARY_SPLIT_RE = re.compile(
    r"(?:(?<=[.!?])|(?<=[.!?][\"')\]]))\s+(?=[A-Z0-9\"'(])"
)


def _mask_periods(text: str) -> str:
    def mask(match: "re.Match[str]") -> str:
        return match.group(0).replace(".", _DOT_SENTINEL)

    out = str(text or "")
    for pattern in (
        _DECIMAL_DOT_RE, _ELLIPSIS_DOT_RE, _DOTTED_CHAIN_RE,
        _ABBREV_DOT_RE, _INITIAL_BEFORE_NAME_RE,
    ):
        out = pattern.sub(mask, out)
    return out


def split_sentences(text: Any) -> List[str]:
    """Split prose into complete sentences without breaking initials or abbreviations."""
    masked = _mask_periods(str(text or ""))
    parts: List[str] = []
    for chunk in _SENTENCE_BOUNDARY_SPLIT_RE.split(masked):
        restored = chunk.replace(_DOT_SENTINEL, ".").strip()
        if restored:
            parts.append(restored)
    return parts


def note_complete(body: Any) -> bool:
    """True when a note body reads as a complete statement rather than a fragment."""
    raw = str(body or "").strip()
    if not raw:
        return False
    if _NOTE_OPERATOR_START_RE.match(raw):
        return False
    if _NOTE_TRAILING_INITIAL_RE.search(raw):
        return False
    words = re.findall(r"[A-Za-z0-9]+", raw)
    if len(words) < 3:
        return False
    if _NOTE_EQUATION_RE.search(raw):
        return True
    return bool(_NOTE_FINITE_VERB_RE.search(raw) or _NOTE_LOWER_VERB_RE.search(raw))


def _note_label_and_body(note: Any) -> Tuple[str, str]:
    raw = str(note or "").strip()
    match = _NOTE_LABEL_RE.match(raw)
    if not match:
        return "", raw
    return match.group(1).lower(), match.group(2).strip()


def note_body(note: Any) -> str:
    """Return the learner-facing body of an option note without its label."""
    return _note_label_and_body(note)[1]


_HARD_NOTE_FRAGMENT_WORDS = frozenset((
    "and", "but", "or", "nor", "yet", "so", "as", "which", "who", "whom",
    "whose", "then", "than",
))


def _starts_with_fragment(body: str) -> bool:
    raw = str(body or "").strip()
    if not raw:
        return True
    if _NOTE_OPERATOR_START_RE.match(raw):
        return True
    if _LEADING_PARTICIPLE_RE.match(raw):
        return not bool(_NOTE_FINITE_VERB_RE.search(raw) or _NOTE_LOWER_VERB_RE.search(raw))
    first = raw.split()[0]
    # Preserve all-caps SQL/concept keywords such as WHERE or ORDER.
    if first.isupper() and len(first) > 1:
        return False
    if not _NOTE_FRAGMENT_RE.match(raw):
        return False
    word = re.sub(r"[^a-z]", "", first.casefold())
    if word in _HARD_NOTE_FRAGMENT_WORDS:
        return True
    # A subordinate clause with its own comma-separated main clause is complete.
    return "," not in raw


def _note_substantive(note: str, option: str) -> bool:
    raw = str(note or "").strip()
    if not raw:
        return False
    if _GENERIC_NOTE_RE.match(raw) or _GENERIC_EXPLANATION_RE.search(raw):
        return False
    body = note_body(raw)
    if not body or _starts_with_fragment(body) or not note_complete(body):
        return False
    option_words = re.findall(r"[a-z0-9]+", str(option or "").casefold())
    body_words = re.findall(r"[a-z0-9]+", body.casefold())
    if not body_words or body_words == option_words:
        return False
    extra = [w for w in body_words if w not in _SUBSET_STOPWORDS and w not in option_words]
    extra_content = content_tokens(body) - content_tokens(option)
    reason_cue = bool(
        _REASONING_RE.search(body)
        or _REFUTATION_RE.search(body)
        or re.search(r"\b(?:because|since|refers?|describes?|instead|rather|unlike|but|while|whereas)\b", body, re.I)
    )
    return bool(extra_content or (extra and len(extra) >= 2)) or reason_cue


def option_note_issue(note: Any, option: Any, *, correct: Optional[bool] = None) -> Optional[str]:
    """Return one blocking code for a structured option note, or None when clean."""
    raw = str(note or "").strip()
    if not raw:
        return "missing_option_notes"
    label, body = _note_label_and_body(raw)
    if not label:
        return "weak_option_notes"
    if correct is not None and (label == "correct") != bool(correct):
        return "option_note_mismatch"
    if not body:
        return "weak_option_notes"
    if _GENERIC_NOTE_RE.match(raw) or _GENERIC_EXPLANATION_RE.search(raw):
        return "weak_option_notes"
    if _starts_with_fragment(body):
        return "fragmented_option_notes"
    if not _note_substantive(raw, str(option or "")):
        return "weak_option_notes"
    return None


def _option_note_findings(fmt: str, options: Sequence[str], answer: Any,
                          notes: Sequence[str], *, required: bool = False) -> Dict[str, Any]:
    issues: List[str] = []
    if not options or mcq_formats.answer_kind(fmt) == "numeric":
        return {"issues": [], "bodies": []}
    if not notes:
        if required:
            issues.append("missing_option_notes")
        return {"issues": issues, "bodies": []}
    if len(notes) != len(options):
        issues.append("missing_option_notes")
    correct = set(mcq_formats.answer_indices(answer))
    bodies: List[str] = []
    for idx, option in enumerate(options):
        raw = str(notes[idx] if idx < len(notes) else "").strip()
        if not raw:
            issues.append("missing_option_notes")
            continue
        issue = option_note_issue(raw, option, correct=idx in correct)
        if issue:
            issues.append(issue)
        body = note_body(raw)
        normalized = re.sub(r"[^a-z0-9]+", " ", body.casefold()).strip()
        if normalized:
            bodies.append(normalized)
    if bodies and len(set(bodies)) < len(bodies):
        issues.append("duplicate_option_notes")
    return {"issues": list(dict.fromkeys(issues)), "bodies": bodies}


def _garbled_issues(question: str, options: Sequence[str]) -> List[str]:
    issues: List[str] = []
    q = str(question or "")
    texts = [q] + [str(o or "") for o in options]
    for text in texts:
        if re.search(r"\b(\w+)\s+\1\b", text, re.I) and not re.search(r"\b(?:had had|that that)\b", text, re.I):
            issues.append("garbled_item")
            break
        if re.search(r"\b(?:current\s+)?session\b\s*(?:i\.?e\.?)?\s*20\d{2}\b", text, re.I):
            issues.append("garbled_item")
            break
    for option in options:
        if _GARBLED_CONNECTOR_RE.search(str(option or "").strip()):
            issues.append("garbled_item")
            break
    stripped_q = q.strip()
    if re.search(r"(?:[.?:]|_{2,}|[A-Za-z)])\s+1$", stripped_q) and not re.search(r"[=<>+\-*/^]\s*1$", stripped_q):
        issues.append("garbled_item")
    if _NEXT_QUESTION_RE.search(q) or any("?" in str(o or "") for o in options):
        issues.append("multi_question_bleed")
    elif any(_NEXT_QUESTION_RE.search(str(o or "")) for o in options):
        issues.append("multi_question_bleed")
    elif q.count("?") >= 2:
        issues.append("multi_question_bleed")
    return list(dict.fromkeys(issues))


def option_quality_issues(question: Any, options: Any, answer: Any = None,
                          fmt: str = "single_best") -> List[str]:
    """Public helper for parsers that need deterministic option/stem issue codes."""
    opts = [str(o) for o in options] if isinstance(options, (list, tuple)) else []
    issues = _garbled_issues(str(question or ""), opts)
    if _overlapping_options(str(fmt or "single_best").strip().lower(), opts):
        issues.append("overlapping_options")
    if answer is not None and _answer_length_cue(str(fmt or "single_best").strip().lower(), opts, answer):
        issues.append("answer_length_cue")
    return list(dict.fromkeys(issues))


_NUMBER_WORDS = {
    0: "zero", 1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six",
    7: "seven", 8: "eight", 9: "nine", 10: "ten", 11: "eleven", 12: "twelve",
    13: "thirteen", 14: "fourteen", 15: "fifteen", 16: "sixteen",
    17: "seventeen", 18: "eighteen", 19: "nineteen", 20: "twenty",
    30: "thirty", 40: "forty", 50: "fifty", 60: "sixty", 70: "seventy",
    80: "eighty", 90: "ninety", 100: "hundred",
}


def _number_words(value: Any) -> str:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return ""
    if abs(num - round(num)) > 1e-9:
        return ""
    n = int(round(num))
    if n in _NUMBER_WORDS:
        return _NUMBER_WORDS[n]
    if 20 < n < 100:
        tens, ones = divmod(n, 10)
        if ones and tens in _NUMBER_WORDS and ones in _NUMBER_WORDS:
            return _NUMBER_WORDS[tens] + "-" + _NUMBER_WORDS[ones]
    return ""


def _absolute_term_options(fmt: str, options: Sequence[str]) -> List[int]:
    if fmt in _FIXED_ORDER_FORMATS:
        return []
    return [idx for idx, option in enumerate(options) if _ABSOLUTE_TERM_RE.search(option)]


def _explanation_findings(fmt: str, options: Sequence[str], answer: Any,
                          core: str, full_text: str = "",
                          option_notes: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    issues: List[str] = []
    words = _WORD_RE.findall(core.casefold())
    core_words = len(words)
    full_text = str(full_text or core)
    notes = [str(n or "").strip() for n in (option_notes or [])]
    full_tokens = content_tokens(full_text)
    exp_tokens = content_tokens(core)
    label_reference = bool(_OPTION_LABEL_RE.search(full_text))
    if label_reference:
        issues.append("option_label_reference")
    refutation = bool(_REFUTATION_RE.search(full_text))
    reasoning = bool(_REASONING_RE.search(full_text))
    missing_answer = False
    missing_distractors = False
    distractor_mentions = 0
    kind = mcq_formats.answer_kind(fmt)
    generic = bool(
        _GENERIC_EXPLANATION_RE.search(core)
        or _GENERIC_EXPLANATION_RE.search(full_text)
        or any(_GENERIC_NOTE_RE.match(note) for note in notes if note)
    )
    if not core or core_words < 8:
        issues.append("weak_explanation")
    elif kind == "numeric":
        pair = mcq_formats.numeric_answer(answer)
        value_text = mcq_formats.format_numeric(pair[0]) if pair is not None else ""
        spellings = {value_text, _number_words(pair[0])} if pair is not None else {value_text}
        spellings = {s for s in spellings if s}
        if not re.search(r"\d", core) and not any(s.casefold() in core.casefold() for s in spellings):
            missing_answer = True
            issues.append("explanation_missing_answer")
        elif value_text and value_text not in core and not any(
            re.search(r"\b%s\b" % re.escape(s), core, re.I) for s in spellings
        ):
            missing_answer = True
            issues.append("explanation_missing_answer")
    else:
        indices = mcq_formats.answer_indices(answer)
        valid = [i for i in indices if 0 <= i < len(options)]
        valid_set = set(valid)
        correct_tokens = set()
        for i in valid:
            correct_tokens |= content_tokens(options[i])
        if correct_tokens and not (correct_tokens & full_tokens):
            missing_answer = True
            issues.append("explanation_missing_answer")
        distractor_indices = [i for i in range(len(options)) if i not in valid_set]
        for i in distractor_indices:
            tokens = content_tokens(options[i])
            note = notes[i] if i < len(notes) else ""
            if tokens & full_tokens or (note and _note_substantive(note, options[i])):
                distractor_mentions += 1
        if notes:
            distractor_notes = [notes[i] for i in distractor_indices if i < len(notes) and notes[i]]
            if distractor_indices and distractor_notes and all(
                not _note_substantive(notes[i], options[i])
                for i in distractor_indices if i < len(notes)
            ):
                generic = True
        if len(distractor_indices) >= 2 and distractor_mentions == 0 and not refutation:
            missing_distractors = True
            issues.append("explanation_missing_distractor_analysis")
        elif len(distractor_indices) >= 2 and distractor_mentions == 0 and core_words < 18:
            missing_distractors = True
            issues.append("explanation_missing_distractor_analysis")
    if not refutation and not reasoning and core_words >= 8 and "weak_explanation" not in issues and not generic:
        if kind == "numeric" or len(options) >= 2:
            issues.append("explanation_missing_distractor_analysis")
            missing_distractors = True
    if generic:
        issues.append("generic_explanation")
    return {
        "issues": list(dict.fromkeys(issues)),
        "words": core_words,
        "refutation": refutation,
        "reasoning": reasoning,
        "missing_answer": missing_answer,
        "missing_distractors": missing_distractors,
        "distractor_mentions": distractor_mentions,
        "generic": generic,
    }


def _dimension_score(base: int, deductions: Iterable[int]) -> int:
    for amount in deductions:
        base -= int(amount)
    return max(0, min(100, int(base)))


def evaluate_item(item: Any, *, require_passage: bool = False,
                  explanation_min_words: int = 8) -> Dict[str, Any]:
    """Evaluate one item and return issue codes, dimension scores and readiness."""
    if not isinstance(item, dict):
        return {
            "ok": False, "ready": False, "score": 0, "grade": "F",
            "issues": ["item_not_object"], "blocking_issues": ["item_not_object"],
            "dimensions": {"validity": 0, "clarity": 0, "distractors": 0,
                           "explanation": 0, "passage": 0, "style": 0},
            "format": "single_best", "explanation_words": 0,
            "passage_words": 0, "answer_count": 0,
        }
    fmt = item_format(item)
    question = item_question(item)
    options = item_options(item)
    answer = item_answer(item)
    core = explanation_core(item)
    full_explanation = explanation_text(item)
    passage = passage_text(item)
    issues: List[str] = []

    validation_error = _validation_error(item, fmt, options, answer, full_explanation)
    if validation_error:
        issues.append("validation_error")
        if validation_error not in ("validation_error", "invalid_item"):
            issues.append(validation_error)
    artifact = mcq_standalone.item_artifact_issue(item)
    if artifact:
        artifact_code = artifact.split(":")[-1]
        if artifact_code not in issues:
            issues.append(artifact_code)
    for code in _garbled_issues(question, options):
        if code not in issues:
            issues.append(code)
    if not validation_error:
        stem_issue = mcq_standalone.standalone_issue(question, role="stem", format_id=fmt)
        if stem_issue and stem_issue not in issues:
            issues.append(stem_issue)
        for option in options:
            option_issue = mcq_standalone.standalone_issue(option, role="option", format_id=fmt)
            if option_issue and option_issue not in issues:
                issues.append(option_issue)
        for part in explanation_parts(item):
            part_issue = mcq_standalone.standalone_issue(part, role="explanation", format_id=fmt)
            if part_issue and part_issue not in issues:
                issues.append(part_issue)
    structure_issue = mcq_standalone.item_structure_issue({
        "stem": question, "options": options,
    })
    if structure_issue and structure_issue not in issues:
        issues.append(structure_issue)

    negative_stem = bool(fmt != "exception_negative" and _NEGATIVE_STEM_RE.search(question))
    if negative_stem:
        issues.append("negative_stem")
    unfocused_stem = bool(
        fmt in ("single_best", "exception_negative", "fill_blank")
        and _UNFOCUSED_STEM_RE.match(_clean(question))
    )
    if unfocused_stem:
        issues.append("unfocused_stem")
    takeaway_text = ""
    if isinstance(item.get("explanation"), dict):
        takeaway_text = str(item.get("explanation", {}).get("takeaway") or "")
    style_parts = [
        question, *options, core, takeaway_text,
        *explanation_option_notes(item), passage,
    ]
    if any(_MARKUP_RE.search(part) or _LONG_DASH_RE.search(part) for part in style_parts if part):
        issues.append("markup_or_long_dash")
    if any(_SMART_QUOTE_RE.search(part) for part in style_parts if part):
        issues.append("smart_quotes")

    length_cue = _answer_length_cue(fmt, options, answer)
    if length_cue:
        issues.append("answer_length_cue")
    overlapping = _overlapping_options(fmt, options)
    if overlapping:
        issues.append("overlapping_options")
    absolute_indices = _absolute_term_options(fmt, options)
    if absolute_indices:
        issues.append("absolute_terms")

    explanation_findings = _explanation_findings(
        fmt, options, answer, core, full_explanation, explanation_option_notes(item),
    )
    for code in explanation_findings["issues"]:
        if code not in issues:
            issues.append(code)
    if explanation_findings["words"] < explanation_min_words:
        if "weak_explanation" not in issues:
            issues.append("weak_explanation")
    option_note_findings = _option_note_findings(
        fmt, options, answer, explanation_option_notes(item),
        required=isinstance(item.get("explanation"), dict),
    )
    for code in option_note_findings["issues"]:
        if code not in issues:
            issues.append(code)

    passage_words = len(_WORD_RE.findall(passage.casefold())) if passage else 0
    passage_issue = None
    if passage:
        try:
            import item_content

            passage_issue = item_content.passage_issue(passage, stem=question, options=options)
        except Exception:
            passage_issue = None
        if passage_issue:
            issues.append("passage_" + str(passage_issue))
    elif require_passage:
        issues.append("passage_missing")

    validity_deductions: List[int] = []
    if validation_error:
        validity_deductions.append(85)
    if mcq_standalone.item_artifact_issue(item):
        validity_deductions.append(65)
    if mcq_standalone.standalone_issue(question, role="stem", format_id=fmt):
        validity_deductions.append(55)
    if any(mcq_standalone.standalone_issue(option, role="option", format_id=fmt) for option in options):
        validity_deductions.append(45)
    if any(mcq_standalone.standalone_issue(part, role="explanation", format_id=fmt)
           for part in explanation_parts(item)):
        validity_deductions.append(40)
    if any(code in issues for code in ("garbled_item", "multi_question_bleed")):
        validity_deductions.append(60)
    validity = _dimension_score(100, validity_deductions)

    clarity_deductions: List[int] = []
    if negative_stem:
        clarity_deductions.append(25)
    if unfocused_stem:
        clarity_deductions.append(20)
    if _MARKUP_RE.search(question):
        clarity_deductions.append(20)
    if len(question.split()) > 140 and fmt in ("single_best", "fill_blank", "exception_negative"):
        clarity_deductions.append(10)
    clarity = _dimension_score(100, clarity_deductions)

    distractor_deductions: List[int] = []
    if length_cue:
        distractor_deductions.append(22)
    if overlapping:
        distractor_deductions.append(28)
    if absolute_indices:
        distractor_deductions.append(min(12, 4 * len(absolute_indices)))
    distractors = _dimension_score(100, distractor_deductions)

    explanation_deductions: List[int] = []
    if explanation_findings["words"] < 8:
        explanation_deductions.append(50)
    elif explanation_findings["words"] < explanation_min_words:
        explanation_deductions.append(22)
    if "option_label_reference" in issues:
        explanation_deductions.append(30)
    if explanation_findings["missing_answer"]:
        explanation_deductions.append(35)
    if explanation_findings["missing_distractors"]:
        explanation_deductions.append(20)
    if explanation_findings.get("generic"):
        explanation_deductions.append(65)
    if option_note_findings["issues"]:
        explanation_deductions.append(25)
    if not explanation_findings["refutation"] and not explanation_findings["reasoning"]:
        explanation_deductions.append(10)
    explanation_dim = _dimension_score(100, explanation_deductions)

    passage_dim = 100
    if passage_issue:
        passage_dim = 45
    elif require_passage and not passage:
        passage_dim = 35

    style_deductions: List[int] = []
    if "markup_or_long_dash" in issues:
        style_deductions.append(25)
    if "smart_quotes" in issues:
        style_deductions.append(15)
    style = _dimension_score(100, style_deductions)

    dimensions = {
        "validity": validity,
        "clarity": clarity,
        "distractors": distractors,
        "explanation": explanation_dim,
        "passage": passage_dim,
        "style": style,
    }
    weights = {
        "validity": 30.0,
        "clarity": 15.0,
        "distractors": 20.0,
        "explanation": 15.0,
        "passage": 10.0,
        "style": 10.0,
    }
    if not passage and not require_passage:
        weights.pop("passage")
    total_weight = sum(weights.values())
    overall = int(round(sum(dimensions[k] * w for k, w in weights.items()) / total_weight))
    if validation_error:
        overall = min(overall, 25)
    blocking = [i for i in issues if i in _BLOCKING_ISSUES or i.startswith("validation_") or
                i.startswith("missing_") or i.startswith("passage_")]
    blocking = list(dict.fromkeys(blocking))
    ready = overall >= 70 and not blocking and not validation_error
    if overall >= 85 and ready:
        grade = "A"
    elif overall >= 70 and ready:
        grade = "B"
    elif overall >= 50:
        grade = "C"
    else:
        grade = "D"
    answer_kind = mcq_formats.answer_kind(fmt)
    answer_count = 0 if answer_kind == "numeric" else len(mcq_formats.answer_indices(answer))
    return {
        "ok": validation_error is None,
        "ready": bool(ready),
        "score": int(overall),
        "grade": grade,
        "issues": list(dict.fromkeys(issues)),
        "blocking_issues": blocking,
        "dimensions": dimensions,
        "format": fmt,
        "validation_error": validation_error,
        "explanation_words": explanation_findings["words"],
        "passage_words": passage_words,
        "answer_count": answer_count,
        "answer_kind": answer_kind,
        "answer_length_cue": length_cue,
        "overlapping_options": overlapping,
        "distractor_mentions": explanation_findings["distractor_mentions"],
        "option_note_issues": option_note_findings["issues"],
    }


def _answer_balance(items: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    counts: Dict[str, int] = {}
    total = 0
    max_option_count = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        fmt = item_format(item)
        if mcq_formats.answer_kind(fmt) != "single" or fmt in _FIXED_ORDER_FORMATS:
            continue
        options = item_options(item)
        indices = mcq_formats.answer_indices(item_answer(item))
        if len(indices) != 1 or not 0 <= indices[0] < max(1, len(options)):
            continue
        counts[str(indices[0])] = counts.get(str(indices[0]), 0) + 1
        total += 1
        max_option_count = max(max_option_count, len(options))
    max_share = 0.0
    if total:
        max_share = max(counts.values()) / float(total)
    positions = max(1, max_option_count or 4)
    expected = total / float(positions) if total else 0.0
    balanced = True
    if total >= 8:
        if max_share > 0.45:
            balanced = False
        if any(counts.get(str(i), 0) == 0 for i in range(positions)):
            balanced = False
    return {
        "counts": counts,
        "total": total,
        "max_share": round(max_share, 3),
        "expected_per_position": round(expected, 2) if expected else 0.0,
        "balanced": balanced,
    }


def evaluate_items(items: Sequence[Any], *, require_passage: bool = False,
                   explanation_min_words: int = 8) -> Dict[str, Any]:
    """Evaluate a batch of items and aggregate rubric metrics."""
    results: List[Dict[str, Any]] = []
    issue_counts: Dict[str, int] = {}
    blocking_counts: Dict[str, int] = {}
    grade_counts: Dict[str, int] = {"A": 0, "B": 0, "C": 0, "D": 0}
    format_counts: Dict[str, int] = {}
    format_stats: Dict[str, Dict[str, Any]] = {}
    dimension_totals: Dict[str, float] = {}
    dimension_counts: Dict[str, int] = {}
    valid_items: List[Dict[str, Any]] = []
    score_total = 0
    ready_count = 0
    for item in items or []:
        result = evaluate_item(item, require_passage=require_passage,
                               explanation_min_words=explanation_min_words)
        results.append(result)
        if isinstance(item, dict):
            valid_items.append(item)
        score_total += int(result["score"])
        if result["ready"]:
            ready_count += 1
        grade = str(result["grade"])
        grade_counts[grade] = grade_counts.get(grade, 0) + 1
        fmt = str(result["format"])
        format_counts[fmt] = format_counts.get(fmt, 0) + 1
        fstats = format_stats.setdefault(fmt, {
            "count": 0, "ready": 0, "score_total": 0, "min_score": 100,
            "blocking_issues": {},
        })
        fstats["count"] += 1
        fstats["ready"] += int(bool(result["ready"]))
        fstats["score_total"] += int(result["score"])
        fstats["min_score"] = min(int(fstats["min_score"]), int(result["score"]))
        for code in result["blocking_issues"]:
            fstats["blocking_issues"][code] = fstats["blocking_issues"].get(code, 0) + 1
        for code in result["issues"]:
            issue_counts[code] = issue_counts.get(code, 0) + 1
        for code in result["blocking_issues"]:
            blocking_counts[code] = blocking_counts.get(code, 0) + 1
        for key, value in (result.get("dimensions") or {}).items():
            dimension_totals[key] = dimension_totals.get(key, 0.0) + float(value)
            dimension_counts[key] = dimension_counts.get(key, 0) + 1
    count = len(results)
    average_score = round(score_total / float(count), 1) if count else 0.0
    dimensions = {
        key: round(dimension_totals[key] / float(dimension_counts[key]), 1)
        for key in sorted(dimension_totals) if dimension_counts.get(key)
    }
    by_format = {
        fmt: {
            "count": int(stats["count"]),
            "ready": int(stats["ready"]),
            "ready_rate": round(stats["ready"] / float(stats["count"]), 3) if stats["count"] else 0.0,
            "average_score": round(stats["score_total"] / float(stats["count"]), 1) if stats["count"] else 0.0,
            "min_score": int(stats["min_score"]) if stats["count"] else 0,
            "blocking_issues": stats["blocking_issues"],
        }
        for fmt, stats in sorted(format_stats.items())
    }
    return {
        "ok": True,
        "count": count,
        "ready": ready_count,
        "ready_rate": round(ready_count / float(count), 3) if count else 0.0,
        "average_score": average_score,
        "grades": grade_counts,
        "issues": issue_counts,
        "blocking_issues": blocking_counts,
        "dimensions": dimensions,
        "formats": format_counts,
        "by_format": by_format,
        "answer_balance": _answer_balance(valid_items),
        "items": results,
    }


def fixture_case_result(case: Dict[str, Any]) -> Dict[str, Any]:
    """Evaluate one golden fixture case and verify its expectations."""
    item = case.get("item") if isinstance(case.get("item"), dict) else {}
    require_passage = bool(case.get("require_passage"))
    explanation_min_words = int(case.get("explanation_min_words") or 12)
    result = evaluate_item(item, require_passage=require_passage,
                           explanation_min_words=explanation_min_words)
    expect = case.get("expect") if isinstance(case.get("expect"), dict) else {}
    mismatches: List[str] = []
    if "ready" in expect and bool(result["ready"]) != bool(expect["ready"]):
        mismatches.append("ready expected %s got %s" % (expect["ready"], result["ready"]))
    if "min_score" in expect and int(result["score"]) < int(expect["min_score"]):
        mismatches.append("score %s below min %s" % (result["score"], expect["min_score"]))
    if "max_score" in expect and int(result["score"]) > int(expect["max_score"]):
        mismatches.append("score %s above max %s" % (result["score"], expect["max_score"]))
    include = expect.get("issues_include") if isinstance(expect.get("issues_include"), list) else []
    missing = [code for code in include if code not in result["issues"]]
    if missing:
        mismatches.append("missing expected issues: " + ", ".join(str(m) for m in missing))
    exclude = expect.get("issues_exclude") if isinstance(expect.get("issues_exclude"), list) else []
    unexpected = [code for code in exclude if code in result["issues"]]
    if unexpected:
        mismatches.append("unexpected issues: " + ", ".join(str(u) for u in unexpected))
    return {
        "id": str(case.get("id") or ""),
        "description": str(case.get("description") or ""),
        "passed": not mismatches,
        "mismatches": mismatches,
        "result": result,
    }


def run_fixture(cases: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Run golden fixture cases; return pass/fail details and aggregate metrics."""
    evaluated = [fixture_case_result(case) for case in cases if isinstance(case, dict)]
    items = [case.get("item") for case in cases if isinstance(case, dict) and isinstance(case.get("item"), dict)]
    summary = evaluate_items(items)
    if evaluated:
        summary["ready"] = sum(1 for entry in evaluated if entry["result"]["ready"])
        summary["ready_rate"] = round(summary["ready"] / float(len(evaluated)), 3)
        summary["average_score"] = round(
            sum(float(entry["result"]["score"]) for entry in evaluated) / float(len(evaluated)), 1
        )
    passed = sum(1 for entry in evaluated if entry["passed"])
    return {
        "ok": bool(evaluated) and passed == len(evaluated),
        "cases": evaluated,
        "passed": passed,
        "failed": len(evaluated) - passed,
        "summary": {k: summary[k] for k in (
            "count", "ready", "ready_rate", "average_score", "grades", "issues",
            "blocking_issues", "dimensions", "formats", "answer_balance",
        )},
    }
