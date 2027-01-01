#!/usr/bin/env python3
"""MCQ uniqueness engine: every generated question must be unique in fact or angle.

The engine gives every multiple-choice item a deterministic Question DNA made of:

* a normalised question fingerprint and content tokens;
* the tested fact / source point anchor and its content tokens;
* the correct answer and the option set;
* the perspective: question format plus question intent (what operation the stem
  asks for, such as location, cause, function, sequence, calculation or
  identification);
* a character n-gram signature for paraphrase detection.

Two items are duplicates when any of these holds:

* exact fingerprint or normalised stem equality;
* paraphrase-level question similarity (token, character n-gram, sequence and
  containment checks);
* the same option set asked with a different stem;
* the same tested fact with the same perspective (same format and intent),
  even when the wording is completely different;
* the same correct answer with the same question focus;
* more than the allowed number of distinct perspectives for one fact.

A different perspective on the same fact (for example a location single-best
item and an assertion-reason item grounded in the same source point) is allowed
when the wording is not a paraphrase, so simple topics can yield genuinely
different questions without producing rewrites of the same question.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import mcq_formats


DEFAULT_MAX_PER_FACT = 3

DEFAULT_CONFIG: Dict[str, Any] = {
    "stem_token_threshold": 0.72,
    "stem_char_threshold": 0.68,
    "stem_char_min_token": 0.42,
    "stem_sequence_threshold": 0.84,
    "stem_containment_threshold": 0.86,
    "options_threshold": 0.86,
    "options_question_min": 0.48,
    "question_token_gram_min": 0.55,
    "same_answer_focus_threshold": 0.78,
    "fact_token_threshold": 0.66,
    "fact_containment_threshold": 0.80,
    "fact_related_threshold": 0.70,
    "answer_relation_threshold": 0.62,
    "max_per_fact": DEFAULT_MAX_PER_FACT,
}

REASON_PRIORITY = (
    "exact_duplicate",
    "duplicate_options",
    "same_fact_same_perspective",
    "same_answer_focus",
    "near_duplicate_question",
    "near_duplicate_options",
    "fact_angle_limit",
)

_STOPWORDS = frozenset(
    """
    a an the and or but if then else of to in on at for with by from as is are was were
    be been being it its this that these those which what who whom whose when where why
    how do does did done has have had can could should would may might must will shall
    not no nor only than so such into over under about above below between among during
    before after while also very more most less least other another each every some any
    both either neither all none own same too much many few such via per vs versus
    """.split()
)

_FIXED_OPTION_FORMATS = frozenset(("assertion_reason", "statement_based"))

_QUESTION_NOISE = frozenset(
    """
    following statement statements given above according true false correct incorrect
    answer question option options select choose mark pick best suitable most
    appropriate regarding respect case passage table data summary figure diagram
    """.split()
)

_QUOTE_TRANSLATE = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
    "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2015": "-", "\u2212": "-",
    "\u00a0": " ",
})

_CJK_RANGES = (
    (0x3040, 0x30FF), (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xAC00, 0xD7AF),
    (0xF900, 0xFAFF), (0x20000, 0x2A6DF),
)

_WORD_RE = re.compile(r"[a-z0-9]+|[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]", re.UNICODE)

_INTENT_RULES: Tuple[Tuple[str, re.Pattern], ...] = (
    ("exception", re.compile(r"\b(?:not|except|incorrect|false|exception)\b")),
    ("calculation", re.compile(
        r"\b(?:calculate|compute|how (?:many|much)|value of|sum of|ratio of|difference of|"
        r"percentage|find the (?:value|sum|ratio|difference|product))\b")),
    ("sequence", re.compile(
        r"\b(?:first|next|last|before|after|order|sequence|chronological|steps?|stages?)\b")),
    ("comparison", re.compile(
        r"\b(?:compare|comparison|difference|differ|unlike|contrast|distinguish|similarit\w*)\b")),
    ("cause", re.compile(r"\b(?:why|reason|causes?|responsible for|because|due to|account for)\b")),
    ("effect", re.compile(r"\b(?:effect|consequence|outcome|results? in|leads? to|results? from)\b")),
    ("location", re.compile(
        r"\b(?:where|location|site|place|occurs?|takes? place|found in|present in|"
        r"(?:which|what) (?:part|place|site|organelle|membrane|organ|tissue|region|structure|layer|compartment))\b")),
    ("time", re.compile(r"\b(?:when|year|date|period|century|era|timeline)\b")),
    ("function", re.compile(r"\b(?:function|purpose|role|used for|use of|helps? (?:to|in)|serves? to)\b")),
    ("property", re.compile(
        r"\b(?:characteristic|feature|property|properties|trait|distinguish(?:es|ing)? .* from)\b")),
    ("example", re.compile(r"\b(?:example|illustrat(?:e|es|ion)|instance)\b")),
    ("definition", re.compile(
        r"\b(?:what is|what are|define|definition|meaning|stands for|known as|called)\b")),
    ("classification", re.compile(r"\b(?:belongs? to|classified|category|type of|kind of)\b")),
    ("identification", re.compile(r"\b(?:which|who|identify|name the|select the)\b")),
)


_GENERIC_STEM_PATTERNS: Tuple[re.Pattern, ...] = (
    re.compile(r"\b(?:arrange|rearrange|reorder|jumbled|scrambled)\b.*\b(?:sentences?|paragraph|parts?)\b"),
    re.compile(r"\bsentences?\b.*\b(?:jumbled|correct order|meaningful|coherent)\b"),
    re.compile(r"\bmatch\b.*\b(?:list|column)\b"),
    re.compile(r"\b(?:consider|given|read) the following (?:statements?|information|passage)\b"),
)


def normalize_text(value: Any) -> str:
    s = unicodedata.normalize("NFKC", str(value if value is not None else "")).translate(_QUOTE_TRANSLATE)
    s = s.lower()
    s = re.sub(r"[^\w\s]+", " ", s, flags=re.UNICODE)
    return re.sub(r"\s+", " ", s).strip()


def is_generic_stem(question: Any) -> bool:
    """True for shared instruction stems whose real content lives in the options."""
    norm = normalize_text(question)
    if not norm:
        return False
    return any(pattern.search(norm) for pattern in _GENERIC_STEM_PATTERNS)


def _is_cjk(ch: str) -> bool:
    cp = ord(ch)
    return any(lo <= cp <= hi for lo, hi in _CJK_RANGES)


def _light_stem(word: str) -> str:
    w = word
    if not w or w.isdigit() or len(w) <= 3 or not w.isalpha():
        return w
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith("ches") or w.endswith("shes") or w.endswith("xes") or w.endswith("zes"):
        return w[:-2]
    if w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    if w.endswith("ing") and len(w) > 5:
        return w[:-3]
    if w.endswith("ed") and len(w) > 4:
        return w[:-2]
    return w


def _raw_words(text: Any) -> List[str]:
    norm = normalize_text(text)
    words = _WORD_RE.findall(norm)
    out: List[str] = []
    for w in words:
        out.append(w)
    # Add CJK bigrams for similarity in Chinese/Japanese/Korean text.
    compact_cjk = "".join(ch for ch in norm if _is_cjk(ch) or ch.isspace()).replace(" ", "")
    if compact_cjk and any(_is_cjk(ch) for ch in compact_cjk):
        for i in range(max(0, len(compact_cjk) - 1)):
            out.append(compact_cjk[i:i + 2])
    return out


def content_tokens(text: Any, *, drop_question_noise: bool = False) -> Set[str]:
    extra = _QUESTION_NOISE if drop_question_noise else frozenset()
    out: Set[str] = set()
    for w in _raw_words(text):
        if w in _STOPWORDS or w in extra:
            continue
        if len(w) == 1 and not w.isdigit():
            continue
        out.add(_light_stem(w))
    return out


def char_ngrams(text: Any, n: int = 4) -> Set[str]:
    norm = normalize_text(text)
    compact = re.sub(r"[^\w]+", "", norm, flags=re.UNICODE)
    if not compact:
        return set()
    if len(compact) <= n:
        return {compact}
    return {compact[i:i + n] for i in range(len(compact) - n + 1)}


def _sha(value: Any, length: int = 24) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:length]


def _jaccard(a: Set[str], b: Set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / float(len(a | b))


def _overlap(a: Set[str], b: Set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / float(min(len(a), len(b)))


def _as_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _coverage_point_ids(item: Dict[str, Any]) -> List[int]:
    candidates: List[Any] = []
    for key in ("_coverage_point_ids", "coverage_point_ids"):
        val = item.get(key)
        if isinstance(val, (list, tuple)):
            candidates.extend(list(val))
    for source in (_as_dict(item.get("source_ref")), _as_dict(item.get("provenance"))):
        val = source.get("coverage_point_ids")
        if isinstance(val, (list, tuple)):
            candidates.extend(list(val))
    out: List[int] = []
    for raw in candidates:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        if value > 0 and value not in out:
            out.append(value)
    return sorted(out)


def _coverage_point_key(item: Dict[str, Any]) -> str:
    for holder in (item, _as_dict(item.get("source_ref")), _as_dict(item.get("provenance"))):
        for key in ("_coverage_point_key", "coverage_point_key", "point_key"):
            raw = holder.get(key)
            if raw:
                text = str(raw).strip()
                if text:
                    return text
    return ""


def _source_quote(item: Dict[str, Any]) -> str:
    for holder in (item, _as_dict(item.get("source_ref")), _as_dict(item.get("provenance"))):
        for key in ("source_quote", "quote"):
            raw = holder.get(key)
            if raw:
                text = str(raw).strip()
                if text:
                    return text
    return ""


def question_intent(question: Any, question_format: Any = "single_best", cognitive: Any = "") -> str:
    fmt = str(question_format or "single_best").strip().lower() or "single_best"
    if fmt != "single_best":
        return fmt
    q = normalize_text(question)
    for name, pattern in _INTENT_RULES:
        if pattern.search(q):
            return name
    return "identification"


def _answer_index(item: Dict[str, Any], option_count: int) -> Optional[int]:
    raw = item.get("answer")
    indices = mcq_formats.answer_indices(raw)
    if not indices:
        return None
    idx = indices[0]
    if 0 <= idx < option_count:
        return idx
    return None


def _answer_focus_text(item: Dict[str, Any], fmt: str, options: List[str]) -> str:
    raw = item.get("answer")
    if mcq_formats.answer_kind(fmt) == "numeric":
        pair = mcq_formats.numeric_answer(raw)
        if pair is None:
            return ""
        value, tolerance = pair
        text = mcq_formats.format_numeric(value)
        if tolerance > 0:
            text += " tol " + mcq_formats.format_numeric(tolerance)
        return text
    indices = mcq_formats.answer_indices(raw)
    texts = [options[i] for i in indices if 0 <= i < len(options)]
    if texts:
        return " | ".join(sorted(texts))
    return " | ".join(str(i) for i in indices)


def build_dna(item: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministic Question DNA for a generated or stored MCQ."""
    question = str(item.get("question") or item.get("prompt") or item.get("stem") or "")
    options_raw = item.get("options") if isinstance(item.get("options"), list) else []
    options = [str(o).strip() for o in options_raw if str(o or "").strip()]
    prov = _as_dict(item.get("provenance"))
    fmt = str(
        item.get("question_format") or item.get("format")
        or prov.get("question_format") or prov.get("format") or "single_best"
    ).strip().lower() or "single_best"
    kind = mcq_formats.answer_kind(fmt)
    ans_idx = _answer_index(item, len(options)) if kind == "single" else None
    answer_text = _answer_focus_text(item, fmt, options)
    if not answer_text and ans_idx is not None:
        answer_text = options[ans_idx]
    q_norm = normalize_text(question)
    cog = str(
        item.get("cognitive_level") or item.get("cognitive")
        or prov.get("cognitive_level") or prov.get("cognitive") or ""
    ).strip().lower()
    intent = question_intent(question, fmt, cog)
    q_tokens = content_tokens(question, drop_question_noise=False)
    focus_tokens = content_tokens(question, drop_question_noise=True)
    q_grams = char_ngrams(question, 4)
    option_tokens: Set[str] = set()
    for opt in options:
        option_tokens |= content_tokens(opt)
    options_norm = sorted(normalize_text(o) for o in options)
    options_key = "" if (kind == "numeric" or not options_norm) else _sha("|".join(options_norm))
    answer_norm = normalize_text(answer_text)
    answer_tokens = content_tokens(answer_text)
    answer_key = _sha(answer_norm)

    point_ids = _coverage_point_ids(item)
    point_key = _coverage_point_key(item)
    point_text = str(item.get("point_text") or "").strip()
    quote = _source_quote(item)
    fact_text = point_text or quote
    fact_tokens = content_tokens(fact_text)
    fact_norm = normalize_text(fact_text)
    if point_ids:
        fact_key = "point:" + ",".join(str(x) for x in point_ids)
    elif point_key:
        fact_key = "pointkey:" + point_key
    elif fact_norm:
        fact_key = "quote:" + _sha(fact_norm)
    else:
        basis = "|".join([answer_norm] + sorted(focus_tokens)[:12])
        fact_key = "qa:" + _sha(basis)
        fact_tokens = set(answer_tokens) | set(focus_tokens)
        fact_norm = answer_norm + " " + " ".join(sorted(focus_tokens)[:12])

    # A quote without an atomic source point can cover several facts in one
    # passage. The answer/focus relation is checked separately when matching
    # quote-level facts so distinct subfacts from one passage stay allowed.
    canonical_fact = bool(point_ids or point_key)
    if item.get("fingerprint"):
        fingerprint = str(item["fingerprint"])
    else:
        import quiz_packs
        fingerprint = quiz_packs.fingerprint({"question": question, "options": options})
    question_key = _sha(q_norm, 32)
    perspective_key = "%s:%s" % (fmt, intent)
    return {
        "fingerprint": fingerprint,
        "question_key": question_key,
        "generic_stem": is_generic_stem(question),
        "question_norm": q_norm[:600],
        "question_tokens": q_tokens,
        "focus_tokens": focus_tokens,
        "question_grams": q_grams,
        "options_key": options_key,
        "option_tokens": option_tokens,
        "answer_key": answer_key,
        "answer_norm": answer_norm[:240],
        "answer_tokens": answer_tokens,
        "fact_key": fact_key,
        "fact_norm": fact_norm[:1200],
        "fact_tokens": fact_tokens,
        "canonical_fact": canonical_fact,
        "point_ids": point_ids,
        "point_key": point_key,
        "question_format": fmt,
        "cognitive": cog,
        "intent": intent,
        "perspective_key": perspective_key,
    }


def dna_to_json(dna: Dict[str, Any]) -> Dict[str, Any]:
    """Convert a DNA dict into JSON-serialisable data for ledgers and task results."""
    out: Dict[str, Any] = {}
    for key, value in dna.items():
        if isinstance(value, (set, frozenset, tuple)):
            out[key] = sorted(str(v) for v in value)
        elif isinstance(value, list):
            out[key] = list(value)
        else:
            out[key] = value
    return out


def dna_from_json(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    out: Dict[str, Any] = dict(raw)
    for key in ("question_tokens", "focus_tokens", "question_grams", "option_tokens",
                "answer_tokens", "fact_tokens"):
        val = out.get(key)
        out[key] = set(str(x) for x in val) if isinstance(val, (list, tuple, set)) else set()
    return out


def _answers_related(a: Dict[str, Any], b: Dict[str, Any], cfg: Dict[str, Any]) -> bool:
    if a.get("answer_key") and a.get("answer_key") == b.get("answer_key"):
        return True
    at, bt = a.get("answer_tokens") or set(), b.get("answer_tokens") or set()
    if at and bt:
        if _jaccard(at, bt) >= float(cfg["answer_relation_threshold"]):
            return True
        if _overlap(at, bt) >= 0.75 and len(at & bt) >= max(1, min(len(at), len(bt)) - 1):
            return True
    return False


def _related_answers(a: Dict[str, Any], b: Dict[str, Any], cfg: Dict[str, Any]) -> bool:
    if _answers_related(a, b, cfg):
        return True
    ft, gt = a.get("focus_tokens") or set(), b.get("focus_tokens") or set()
    if ft and gt:
        if _jaccard(ft, gt) >= float(cfg["fact_related_threshold"]) or _overlap(ft, gt) >= 0.88:
            return True
    return False


def _fact_match(a: Dict[str, Any], b: Dict[str, Any], cfg: Dict[str, Any]) -> Tuple[bool, float]:
    if a.get("point_ids") and b.get("point_ids") and a["point_ids"] == b["point_ids"]:
        return True, 1.0
    if a.get("point_key") and a.get("point_key") == b.get("point_key"):
        return True, 1.0
    at = a.get("fact_tokens") or set()
    bt = b.get("fact_tokens") or set()
    sim = 0.0
    if at and bt:
        j = _jaccard(at, bt)
        oc = _overlap(at, bt)
        inter = len(at & bt)
        min_len = min(len(at), len(bt))
        if inter >= max(4, int(0.55 * min_len) + 1):
            if j >= float(cfg["fact_token_threshold"]) or (oc >= float(cfg["fact_containment_threshold"]) and inter >= 5):
                sim = max(j, oc)
    same_key = bool(a.get("fact_key") and a.get("fact_key") == b.get("fact_key"))
    canonical = bool(a.get("canonical_fact") and b.get("canonical_fact"))
    if same_key and canonical:
        return True, max(sim, 1.0)
    if same_key and sim <= 0 and at and bt:
        sim = max(_jaccard(at, bt), _overlap(at, bt))
    if not sim and same_key:
        sim = 1.0
    if sim <= 0:
        return False, 0.0
    if not _related_answers(a, b, cfg):
        return False, sim
    return True, sim


def _fact_identity_matches(a: Dict[str, Any], b: Dict[str, Any], *,
                           config: Optional[Dict[str, Any]] = None) -> bool:
    if a.get("point_ids") and b.get("point_ids") and a["point_ids"] == b["point_ids"]:
        return True
    if a.get("point_key") and a.get("point_key") == b.get("point_key"):
        return True
    if a.get("fact_key") and a.get("fact_key") == b.get("fact_key"):
        return True
    return _fact_match(a, b, config or DEFAULT_CONFIG)[0]


def compare_dna(a: Dict[str, Any], b: Dict[str, Any], *, config: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Return the strongest duplicate finding between two Question DNA dicts."""
    cfg = dict(DEFAULT_CONFIG)
    if isinstance(config, dict):
        cfg.update(config)
    if not isinstance(a, dict) or not isinstance(b, dict):
        return None
    same_options_key = bool(a.get("options_key") and a.get("options_key") == b.get("options_key"))
    generic_shared = bool(a.get("generic_stem") and b.get("generic_stem"))
    if a.get("fingerprint") == b.get("fingerprint") or (
        a.get("question_key") and a.get("question_key") == b.get("question_key")
        and (not generic_shared or same_options_key)
    ):
        return {"reason": "exact_duplicate", "score": 1.0,
                "fact_match": _fact_identity_matches(a, b, config=cfg)}

    qa, qb = a.get("question_tokens") or set(), b.get("question_tokens") or set()
    q_sim = _jaccard(qa, qb)
    q_contain = _overlap(qa, qb)
    char_sim = _jaccard(a.get("question_grams") or set(), b.get("question_grams") or set())
    fixed_both = (a.get("question_format") in _FIXED_OPTION_FORMATS
                  and b.get("question_format") in _FIXED_OPTION_FORMATS)
    opts_sim = _jaccard(a.get("option_tokens") or set(), b.get("option_tokens") or set())
    if generic_shared and not same_options_key and opts_sim < float(cfg["options_threshold"]):
        return None
    fact_match, fact_sim = _fact_match(a, b, cfg)

    ans_related = _answers_related(a, b, cfg)
    if not fixed_both and same_options_key and (
        fact_match or (ans_related and q_sim >= 0.30) or q_sim >= 0.82
    ):
        return {"reason": "duplicate_options", "score": 1.0, "fact_match": fact_match}
    if fact_match and a.get("perspective_key") == b.get("perspective_key"):
        return {"reason": "same_fact_same_perspective", "score": round(fact_sim, 3), "fact_match": True}

    ans_match = bool(a.get("answer_key") and a.get("answer_key") == b.get("answer_key"))
    if ans_match and a.get("answer_norm"):
        focus_sim = _jaccard(a.get("focus_tokens") or set(), b.get("focus_tokens") or set())
        focus_contain = _overlap(a.get("focus_tokens") or set(), b.get("focus_tokens") or set())
        if focus_sim >= float(cfg["same_answer_focus_threshold"]) and len(a.get("focus_tokens") or ()) >= 2:
            return {"reason": "same_answer_focus", "score": round(focus_sim, 3), "fact_match": fact_match}
        if focus_contain >= 0.90 and focus_sim >= 0.62 and len(a.get("answer_tokens") or ()) >= 2:
            return {"reason": "same_answer_focus", "score": round(focus_contain, 3), "fact_match": fact_match}

    seq_sim = 0.0
    if q_sim >= 0.30 or q_contain >= 0.42 or char_sim >= 0.42:
        seq_sim = difflib.SequenceMatcher(
            None, str(a.get("question_norm") or ""), str(b.get("question_norm") or ""), autojunk=False
        ).ratio()
    near_reason = ""
    near_score = 0.0
    related_signal = ans_related or fact_match
    perspective_diff = bool(fact_match and a.get("perspective_key") != b.get("perspective_key"))
    if not perspective_diff:
        if q_sim >= 0.88 or (seq_sim >= 0.94 and q_sim >= 0.70) or (
            q_contain >= 0.92 and min(len(qa), len(qb)) >= 5
        ):
            near_reason, near_score = "near_duplicate_question", max(q_sim, seq_sim)
        elif related_signal and q_sim >= 0.66:
            near_reason, near_score = "near_duplicate_question", q_sim
        elif related_signal and q_sim >= 0.52 and char_sim >= 0.66:
            near_reason, near_score = "near_duplicate_question", max(q_sim, char_sim)
        elif related_signal and seq_sim >= 0.84 and q_sim >= 0.45:
            near_reason, near_score = "near_duplicate_question", seq_sim
        elif related_signal and q_contain >= float(cfg["stem_containment_threshold"]) and min(len(qa), len(qb)) >= 4:
            short, long_ = (len(qa), len(qb)) if len(qa) <= len(qb) else (len(qb), len(qa))
            if short / float(max(1, long_)) >= 0.55:
                near_reason, near_score = "near_duplicate_question", q_contain
    if (not near_reason and not fixed_both and opts_sim >= float(cfg["options_threshold"])
            and ans_related and q_sim >= float(cfg["options_question_min"])):
        near_reason, near_score = "near_duplicate_options", opts_sim
    if near_reason:
        return {"reason": near_reason, "score": round(near_score, 3), "fact_match": fact_match}
    return None


def _reason_rank(reason: str) -> int:
    try:
        return REASON_PRIORITY.index(reason)
    except ValueError:
        return len(REASON_PRIORITY)


def evaluate_candidate(dna: Dict[str, Any], existing_dna: Sequence[Dict[str, Any]], *,
                       config: Optional[Dict[str, Any]] = None,
                       existing_records: Optional[Sequence[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Evaluate one candidate DNA against existing DNA and return the decision."""
    cfg = dict(DEFAULT_CONFIG)
    if isinstance(config, dict):
        cfg.update(config)
    max_per_fact = max(1, int(cfg.get("max_per_fact") or DEFAULT_MAX_PER_FACT))
    records = existing_records or existing_dna
    matches: List[Dict[str, Any]] = []
    fact_perspectives: Set[str] = set()
    fact_keys: Set[str] = set()
    for idx, prior in enumerate(existing_dna):
        if not isinstance(prior, dict):
            continue
        finding = compare_dna(dna, prior, config=cfg)
        if finding:
            rec = records[idx] if idx < len(records) and isinstance(records[idx], dict) else {}
            item = {
                "reason": finding["reason"],
                "score": finding["score"],
                "matched_item_id": rec.get("item_id"),
                "matched_topic_id": rec.get("topic_id"),
                "matched_question": str(rec.get("question") or prior.get("question_norm") or "")[:160],
                "fact_match": bool(finding.get("fact_match")),
            }
            matches.append(item)
        if _fact_identity_matches(dna, prior, config=cfg) or (finding and finding.get("fact_match")):
            if prior.get("perspective_key"):
                fact_perspectives.add(str(prior["perspective_key"]))
            if prior.get("fact_key"):
                fact_keys.add(str(prior["fact_key"]))
    if matches:
        matches.sort(key=lambda m: (_reason_rank(str(m.get("reason"))), -float(m.get("score") or 0.0)))
        reasons: List[str] = []
        for m in matches:
            if m["reason"] not in reasons:
                reasons.append(m["reason"])
        primary = matches[0]
        return {
            "unique": False,
            "primary_reason": primary["reason"],
            "reasons": reasons,
            "score": primary["score"],
            "matches": matches[:6],
            "relation": "duplicate",
            "matched_item_id": primary.get("matched_item_id"),
        }
    if dna.get("perspective_key") in fact_perspectives:
        return {
            "unique": False,
            "primary_reason": "same_fact_same_perspective",
            "reasons": ["same_fact_same_perspective"],
            "score": 1.0,
            "matches": [],
            "relation": "duplicate",
        }
    if fact_perspectives and len(fact_perspectives) >= max_per_fact:
        return {
            "unique": False,
            "primary_reason": "fact_angle_limit",
            "reasons": ["fact_angle_limit"],
            "score": float(len(fact_perspectives)),
            "matches": [{"reason": "fact_angle_limit", "score": float(len(fact_perspectives)),
                         "fact_perspectives": sorted(fact_perspectives)}],
            "relation": "duplicate",
        }
    relation = "perspective_variant" if fact_perspectives else "new"
    return {
        "unique": True,
        "primary_reason": "",
        "reasons": [],
        "score": 0.0,
        "matches": [],
        "relation": relation,
        "fact_perspectives": sorted(fact_perspectives),
    }


def annotate_item(item: Dict[str, Any], dna: Dict[str, Any], decision: Dict[str, Any]) -> Dict[str, Any]:
    """Attach compact uniqueness metadata to an accepted item."""
    out = dict(item)
    out["uniqueness"] = {
        "question_key": dna.get("question_key"),
        "fact_key": dna.get("fact_key"),
        "perspective_key": dna.get("perspective_key"),
        "intent": dna.get("intent"),
        "question_format": dna.get("question_format"),
        "relation": decision.get("relation") or "new",
        "fact_perspectives": list(decision.get("fact_perspectives") or []),
    }
    return out


def filter_candidates(candidates: Sequence[Dict[str, Any]],
                      existing_items: Optional[Iterable[Dict[str, Any]]] = None, *,
                      existing_dna: Optional[Sequence[Dict[str, Any]]] = None,
                      existing_records: Optional[Sequence[Dict[str, Any]]] = None,
                      config: Optional[Dict[str, Any]] = None,
                      annotate: bool = True) -> Dict[str, Any]:
    """Filter generated candidates through the uniqueness gate.

    Accepted items are returned with uniqueness metadata and are also added to
    the comparison pool so duplicates inside the same batch are rejected too.
    """
    cfg = dict(DEFAULT_CONFIG)
    if isinstance(config, dict):
        cfg.update(config)
    dna_pool: List[Dict[str, Any]] = []
    record_pool: List[Dict[str, Any]] = []
    if existing_dna:
        for idx, dna in enumerate(existing_dna):
            if not isinstance(dna, dict):
                continue
            dna_pool.append(dna)
            if existing_records and idx < len(existing_records) and isinstance(existing_records[idx], dict):
                record_pool.append(existing_records[idx])
            else:
                record_pool.append({"item_id": None, "topic_id": None, "question": ""})
    elif existing_items:
        for idx, prior in enumerate(existing_items):
            if not isinstance(prior, dict):
                continue
            prior_dna = build_dna(prior)
            dna_pool.append(prior_dna)
            record_pool.append({
                "item_id": prior.get("id") or prior.get("item_id"),
                "topic_id": prior.get("topic_id"),
                "question": str(prior.get("question") or prior.get("prompt") or prior.get("stem") or ""),
            })
    accepted: List[Dict[str, Any]] = []
    accepted_dna: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    by_reason: Dict[str, int] = {}
    perspective_variants = 0
    for idx, cand in enumerate(candidates or []):
        if not isinstance(cand, dict):
            continue
        dna = build_dna(cand)
        decision = evaluate_candidate(dna, dna_pool, config=cfg, existing_records=record_pool)
        if not decision.get("unique"):
            reasons = decision.get("reasons") or [decision.get("primary_reason") or "duplicate"]
            for reason in reasons:
                by_reason[reason] = int(by_reason.get(reason) or 0) + 1
            rejected.append({
                "index": idx,
                "reasons": reasons,
                "primary_reason": decision.get("primary_reason") or reasons[0],
                "score": decision.get("score"),
                "matches": decision.get("matches") or [],
                "question_key": dna.get("question_key"),
                "fact_key": dna.get("fact_key"),
                "question": str(cand.get("question") or cand.get("prompt") or cand.get("stem") or "")[:200],
            })
            continue
        if decision.get("relation") == "perspective_variant":
            perspective_variants += 1
        out_item = annotate_item(cand, dna, decision) if annotate else dict(cand)
        accepted.append(out_item)
        accepted_dna.append(dna)
        dna_pool.append(dna)
        record_pool.append({
            "item_id": cand.get("id") or cand.get("item_id"),
            "topic_id": cand.get("topic_id"),
            "question": str(cand.get("question") or cand.get("prompt") or cand.get("stem") or ""),
        })
    checked = len(accepted) + len(rejected)
    return {
        "accepted": accepted,
        "rejected": rejected,
        "accepted_dna": accepted_dna,
        "report": {
            "checked": checked,
            "accepted": len(accepted),
            "rejected": len(rejected),
            "perspective_variants": perspective_variants,
            "unique_facts": len({dna.get("fact_key") for dna in accepted_dna}),
            "by_reason": by_reason,
            "max_per_fact": int(cfg.get("max_per_fact") or DEFAULT_MAX_PER_FACT),
        },
    }


def config_from_env() -> Dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    raw = str(os.environ.get("ZIVO_MCQ_UNIQUE_MAX_PER_FACT") or "").strip()
    if raw:
        try:
            cfg["max_per_fact"] = max(1, min(int(raw), 8))
        except (TypeError, ValueError):
            pass
    return cfg


def is_unique_pair(a: Dict[str, Any], b: Dict[str, Any], *, config: Optional[Dict[str, Any]] = None) -> bool:
    """True when two items are acceptable as distinct MCQs."""
    finding = compare_dna(build_dna(a), build_dna(b), config=config)
    return finding is None


def _audit_candidate_indices(dna_items: Sequence[Tuple[Dict[str, Any], Dict[str, Any]]]) -> List[Set[int]]:
    """Inverted index over discriminating DNA dimensions for fast pair audits."""
    buckets: Dict[str, List[int]] = {}
    out: List[Set[int]] = [set() for _ in dna_items]
    for idx, (_item, dna) in enumerate(dna_items):
        keys: Set[str] = set()
        for field in ("question_tokens", "fact_tokens", "option_tokens", "answer_tokens", "focus_tokens"):
            for tok in dna.get(field) or ():
                if len(tok) >= 2:
                    keys.add("t:" + tok)
        for field in ("fingerprint", "question_key", "options_key", "fact_key", "answer_key"):
            val = dna.get(field)
            if val:
                keys.add("k:" + str(field) + ":" + str(val))
        for key in keys:
            bucket = buckets.setdefault(key, [])
            for prior in bucket:
                out[idx].add(prior)
                out[prior].add(idx)
            bucket.append(idx)
    for idx in range(len(dna_items)):
        for prior in range(idx):
            if any(
                dna_items[idx][1].get(f) and dna_items[idx][1].get(f) == dna_items[prior][1].get(f)
                for f in ("point_key", "fact_key")
            ):
                out[idx].add(prior)
                out[prior].add(idx)
    return out


def audit_items(items: Sequence[Dict[str, Any]], *, config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Audit a list of items for duplicates/near-duplicates and return findings.

    Used by admin/health surfaces and regression checks; it never mutates items.
    """
    cfg = dict(DEFAULT_CONFIG)
    if isinstance(config, dict):
        cfg.update(config)
    dna_items: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    for idx, item in enumerate(items or []):
        if not isinstance(item, dict):
            continue
        dna_items.append((item, build_dna(item)))
    neighbors = _audit_candidate_indices(dna_items)
    findings: List[Dict[str, Any]] = []
    reason_counts: Dict[str, int] = {}
    for i in range(len(dna_items)):
        item_i, dna_i = dna_items[i]
        for j in sorted(idx for idx in neighbors[i] if idx > i):
            item_j, dna_j = dna_items[j]
            finding = compare_dna(dna_i, dna_j, config=cfg)
            if finding:
                reason_counts[finding["reason"]] = reason_counts.get(finding["reason"], 0) + 1
                findings.append({
                    "left_index": i,
                    "right_index": j,
                    "left_id": item_i.get("id") or item_i.get("item_id"),
                    "right_id": item_j.get("id") or item_j.get("item_id"),
                    "reason": finding["reason"],
                    "score": finding["score"],
                    "left_question": str(item_i.get("question") or item_i.get("prompt") or item_i.get("stem") or "")[:160],
                    "right_question": str(item_j.get("question") or item_j.get("prompt") or item_j.get("stem") or "")[:160],
                })
    fact_groups: Dict[str, List[Dict[str, Any]]] = {}
    for item, dna in dna_items:
        fact_groups.setdefault(str(dna.get("fact_key")), []).append({"item": item, "dna": dna})
    perspective_variants = 0
    for fact_key, group in fact_groups.items():
        if len(group) <= 1:
            continue
        # Count items that share a canonical fact but use distinct perspectives.
        perspectives = {g["dna"].get("perspective_key") for g in group}
        if len(perspectives) > 1:
            perspective_variants += len(group) - len(perspectives)
    return {
        "items": len(dna_items),
        "unique_questions": len({d.get("question_key") for _, d in dna_items}),
        "unique_facts": len(fact_groups),
        "perspective_variants": perspective_variants,
        "duplicate_pairs": len(findings),
        "by_reason": reason_counts,
        "findings": findings[:50],
    }


def catalog_stats(items: Sequence[Dict[str, Any]], *, config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Compact uniqueness stats for stored catalog items (plus audit summary)."""
    audit = audit_items(items, config=config)
    return {
        "items": audit["items"],
        "unique_questions": audit["unique_questions"],
        "unique_facts": audit["unique_facts"],
        "perspective_variants": audit["perspective_variants"],
        "duplicate_pairs": audit["duplicate_pairs"],
        "by_reason": audit["by_reason"],
        "findings": audit["findings"],
    }


# -- Catalog integration helpers --------------------------------------------

_REASON_CODE_MAP = {
    "near_duplicate_question": "near_duplicate",
    "near_duplicate_options": "near_duplicate",
    "duplicate_options": "duplicate_options",
    "same_fact_same_perspective": "same_fact_same_perspective",
    "same_answer_focus": "same_answer_focus",
    "fact_angle_limit": "fact_angle_limit",
    "exact_duplicate": "near_duplicate",
}


def reason_code(primary_reason: Any) -> str:
    return _REASON_CODE_MAP.get(str(primary_reason or ""), str(primary_reason or "duplicate"))


def compact_report(report: Any) -> Dict[str, Any]:
    r = report if isinstance(report, dict) else {}
    return {
        "checked": int(r.get("checked") or 0),
        "accepted": int(r.get("accepted") or 0),
        "rejected": int(r.get("rejected") or 0),
        "perspective_variants": int(r.get("perspective_variants") or 0),
        "unique_facts": int(r.get("unique_facts") or 0),
        "by_reason": dict(r.get("by_reason") or {}),
        "max_per_fact": int(r.get("max_per_fact") or DEFAULT_MAX_PER_FACT),
    }


def catalog_items_for_uniqueness(conn: Any) -> List[Dict[str, Any]]:
    """Load every catalog item as an item-like dict for the uniqueness gate."""
    rows = conn.execute(
        "SELECT id, topic_id, fingerprint, format, stem, options, answer, source_ref, "
        "cognitive, difficulty, status, payload FROM catalog.items ORDER BY id"
    ).fetchall()
    out: List[Dict[str, Any]] = []
    for row in rows:
        data = dict(row)
        out.append(data)
    return out


def catalog_uniqueness_report(limit: int = 5000) -> Dict[str, Any]:
    """On-demand audit of stored catalog questions for the admin API."""
    import history_db

    try:
        lim = max(1, min(int(limit), 20000))
    except (TypeError, ValueError):
        lim = 5000
    try:
        with history_db._raw_connect("public") as conn:
            rows = conn.execute(
                "SELECT id, topic_id, fingerprint, format, stem, options, answer, source_ref, "
                "cognitive, difficulty, status, payload FROM catalog.items "
                "WHERE status = 'approved' ORDER BY id DESC LIMIT %s",
                (lim,),
            ).fetchall()
            items = [dict(r) for r in rows]
            total = int(conn.execute(
                "SELECT count(*) AS c FROM catalog.items WHERE status = 'approved'"
            ).fetchone()["c"] or 0)
            tagged = int(conn.execute(
                "SELECT count(*) AS c FROM catalog.items WHERE status = 'approved' AND payload ? 'uniqueness'"
            ).fetchone()["c"] or 0)
            task_rows = conn.execute(
                "SELECT id, status, updated_at, result->'uniqueness' AS uniqueness "
                "FROM catalog.agent_tasks WHERE result ? 'uniqueness' ORDER BY id DESC LIMIT 20"
            ).fetchall()
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:240], "items": 0, "findings": []}
    report = audit_items(items, config=config_from_env())
    task_stats = []
    for row in task_rows:
        stats = row.get("uniqueness")
        if isinstance(stats, dict):
            task_stats.append({
                "id": int(row.get("id") or 0),
                "status": str(row.get("status") or ""),
                "updated_at": str(row.get("updated_at") or ""),
                "uniqueness": stats,
            })
    return {
        "ok": True,
        "total_items": total,
        "audited_items": report["items"],
        "limit": lim,
        "metadata_tagged": tagged,
        "unique_questions": report["unique_questions"],
        "unique_facts": report["unique_facts"],
        "perspective_variants": report["perspective_variants"],
        "duplicate_pairs": report["duplicate_pairs"],
        "by_reason": report["by_reason"],
        "findings": report["findings"],
        "recent_tasks": task_stats,
        "config": {k: v for k, v in config_from_env().items()},
    }
