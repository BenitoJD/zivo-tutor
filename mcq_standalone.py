#!/usr/bin/env python3
"""Completeness rules for standalone exam questions and explanations.

A learner sees only the question stem and its options. A question therefore has
to carry every fact, statement, list, scenario, passage, table, quantity and
unit it needs. It must never point at material the learner cannot see, such as
the source chunk, a textbook, a passage, a reference book or an extract.

This module is pure and shared by the MCQ writer, the catalog supply and repair
pipelines, the previous-year paper parser and the tutor quiz parsers.
"""
from __future__ import annotations

import re
from typing import Any, Optional

_NUMBER_TOKEN = r"\d+(?:\.\d+)?(?:/\d+)?"
_SCORING_PAIR_RE = re.compile(
    r"[\(\[]\s*\+\s*" + _NUMBER_TOKEN + r"\s*(?:marks?)?\s*[,/]\s*[-\u2212]\s*"
    + _NUMBER_TOKEN + r"\s*(?:marks?)?\s*[\)\]]",
    re.I,
)
_SCORING_MARKS_RE = re.compile(
    r"(?:\(\s*" + _NUMBER_TOKEN + r"\s*marks?(?:\s+each)?\s*\)"
    r"|\[\s*" + _NUMBER_TOKEN + r"\s*marks?(?:\s+each)?\s*\]"
    r"|\(\s*\+\s*" + _NUMBER_TOKEN + r"\s*marks?\s*\))",
    re.I,
)
_SCORING_PAREN_RE = re.compile(
    r"\(\s*\+\s*" + _NUMBER_TOKEN + r"\s*\)"
)
_SCORING_LABEL_RE = re.compile(r"\bmarks?\s*[:\-]\s*" + _NUMBER_TOKEN + r"\b", re.I)
_EXAM_METADATA_RE = re.compile(
    r"\b(?:Question\s*(?:Number|Id|Type)|Option\s+Shuffling|"
    r"Is\s+Question\s+Mandatory|Correct\s+Wrong\s+Options)\s*[:：]",
    re.I,
)
_OPTION_MARKER_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:\(([a-eA-E])\)|([a-eA-E])[.)])(?=[ \t]+\S)"
)
_OPTION_SEQUENCE = "abcde"
_REARRANGEMENT_STEM_RE = re.compile(
    r"\b(?:parts?\s+of\s+a\s+sentence|jumbled\s+order|"
    r"meaningful(?:\s+and\s+coherent)?\s+(?:sentence|paragraph)|"
    r"arrange\s+the\s+(?:parts|sentences?|segments?)|"
    r"rearrange\s+(?:the\s+)?(?:following\s+)?(?:jumbled\s+)?(?:sentences?|parts|segments?)|"
    r"sentence\s+rearrangement|para[- ]?jumble)\b",
    re.I,
)
_PART_LABEL_RE = re.compile(r"(?:\(([A-Z]|[1-6])\)|(?<![A-Za-z0-9])([A-Z])[.)])\s+\S")
_ORDER_CODE_RE = re.compile(r"^[A-Za-z0-9](?:[\s,;/\-]*[A-Za-z0-9]){2,7}$")


def strip_scoring_annotations(text: Any) -> str:
    """Remove exam scoring metadata such as (+2, -0.5) or (2 marks) from text."""
    raw = str(text if text is not None else "")
    if not raw:
        return raw
    cleaned = _SCORING_PAIR_RE.sub(" ", raw)
    cleaned = _SCORING_MARKS_RE.sub(" ", cleaned)
    cleaned = _SCORING_PAREN_RE.sub(" ", cleaned)
    cleaned = _SCORING_LABEL_RE.sub(" ", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"[ \t]+([,.;:!?])", r"\1", cleaned)
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
    return cleaned.strip()


def _has_embedded_option_labels(text: str) -> bool:
    """True when one option string contains a nested run such as a. ... b. ... c. ..."""
    expected = 0
    for match in _OPTION_MARKER_RE.finditer(str(text or "")):
        key = (match.group(1) or match.group(2) or "").lower()
        if key == "a":
            expected = 1
        elif expected and expected < len(_OPTION_SEQUENCE) and key == _OPTION_SEQUENCE[expected]:
            expected += 1
        else:
            expected = 0
        if expected >= 3:
            return True
    return False


def _option_is_ordering_code(option: Any, labels: set) -> bool:
    raw = str(option if option is not None else "").strip()
    if not raw or not _ORDER_CODE_RE.match(raw):
        return False
    chars = re.findall(r"[A-Za-z0-9]", raw.upper())
    if len(chars) < 3 or len(set(chars)) != len(chars):
        return False
    if labels:
        if len(chars) != len(labels) or not set(chars).issubset(labels):
            return False
    return True


def item_structure_issue(item: Any) -> Optional[str]:
    """Return a code when a rearrangement stem is paired with misplaced sentence parts."""
    if not isinstance(item, dict):
        return None
    stem = str(item.get("stem") or item.get("question") or item.get("prompt") or "")
    if not _REARRANGEMENT_STEM_RE.search(stem):
        return None
    options = item.get("options") if isinstance(item.get("options"), list) else []
    if len(options) < 2:
        return None
    labels = set()
    for match in _PART_LABEL_RE.finditer(stem):
        label = (match.group(1) or match.group(2) or "").upper()
        if label:
            labels.add(label)
    if all(_option_is_ordering_code(option, labels) for option in options):
        return None
    return "misplaced_rearrangement_parts"


def text_artifact_issue(text: Any, *, role: str = "stem") -> Optional[str]:
    """Return a reason code for exam-paper metadata leaked into learner-facing text."""
    raw = str(text if text is not None else "")
    if not raw.strip():
        return None
    if (_SCORING_PAIR_RE.search(raw) or _SCORING_MARKS_RE.search(raw)
            or _SCORING_PAREN_RE.search(raw) or _SCORING_LABEL_RE.search(raw)):
        return "scoring_artifact"
    if _EXAM_METADATA_RE.search(raw):
        return "exam_metadata_artifact"
    if str(role or "stem").strip().lower() == "option" and _has_embedded_option_labels(raw):
        return "embedded_options"
    return None


STANDALONE_RULE = (
    "SELF-CONTAINED QUESTIONS (highest priority): the learner sees only the question stem and "
    "options, never the source chunk. Every question must be complete and answerable exactly as "
    "written. Never refer to the source, the passage, the text, the book, the reference book, "
    "the article, the document, the notes, the extract, the excerpt, the chapter, the chunk or any other "
    "material the learner cannot see. Do not write phrases such as according to the source, as "
    "stated in the passage, the source says, the source-recommended, in the source, the passage "
    "states or the extract mentions. Name the subject explicitly. For statement, assertion, "
    "match, sequence, case, data and numerical formats, include every statement, list, scenario, "
    "passage, table, quantity and unit inside the question stem itself. A direct factual or "
    "conceptual question must state its subject completely so an exam candidate can answer it "
    "without any external text. For data questions embed the table or data summary in the stem "
    "instead of pointing at a table above or below. For case questions embed the scenario or "
    "passage in the stem instead of pointing at a passage above or below. Never reveal the "
    "correct option or the tested answer in the stem; include only the context needed to make "
    "the question complete and unambiguous. Explanations must state the supporting fact directly "
    "and must never say the source says, the passage states or this option is supported by the "
    "source."
)

PASSAGE_FIRST_RULE = (
    "PASSAGE-FIRST READING: The learner sees only this item's own reading passage, stem, options and "
    "explanation, never the source chunk or topic lesson. Every fact needed to answer must be in the "
    "passage, the stem's printed payload or standard curriculum knowledge. Never mention the source, "
    "textbook, chapter, notes, passage above, article, document, website or any unseen material in the "
    "stem, options or explanation. For statement, assertion, match, sequence, case and data formats, "
    "print the complete statements, pairs, ordering, scenario or table in the stem as the format "
    "requires; the passage carries the supporting facts and reasoning. A direct factual or conceptual "
    "question may rely on facts supplied only by its passage. Never reveal the correct option in the "
    "passage or stem."
)


EXPLANATION_RULE = (
    "Every explanation must state the supporting fact directly and teach the idea. Never mention "
    "the source, the passage, the text, the book, the article, the document, the material, the chunk or an "
    "extract, and never write phrases such as the source states, as stated in the passage or "
    "supported by the source passage."
)

_GUARD = (
    r"(?!\s*(?:[- ]\s*)?(?:code|files?|maps?|control|level|specific|nodes?|vertices|vertex|"
    r"address|port|host|region|table|tables|schema|database|db|repo|repository|tree|program|"
    r"script|module|package|directory|folder|lists?|graphs?|stream|signal|type|format|range|"
    r"line|column|row|key|value|object|entity|class|method|function|variable|config|"
    r"configuration|service|system|language|implementation|distribution|build|artifact|"
    r"artifacts|bundle|image|layer|engine|generator|compiler|editor|viewer|reader|data|"
    r"input|output)\b)"
)

_NOUN = (
    r"(?:sources?|passages?|texts?|books?|reference\s+books?|reference\s+texts?|"
    r"reference\s+material|textbooks?|chapters?|extracts?|excerpts?|documents?|"
    r"study\s+material|source\s+material|source\s+texts?|source\s+books?|reading\s+passages?|"
    r"readings?|notes?|chunks?)"
)
_VERB = (
    r"(?:says?|said|states?|stated|mentions?|mentioned|notes?|noted|describes?|described|"
    r"explains?|explained|defines?|defined|lists?|listed|identif(?:y|ies|ied)|gives?|gave|"
    r"provides?|provided|reports?|reported|argues?|argued|claims?|claimed|shows?|showed|"
    r"indicates?|indicated|calls?|called|names?|named|quotes?|quoted|recommends?|recommended|"
    r"suggests?|suggested|discusses?|discussed|presents?|presented|instructs?|instructed|"
    r"advises?|advised|warns?|warned|tells?|told|reveals?|revealed|contains?|contained|"
    r"has|had|uses?|used|expects?|expected|asks?|asked|specif(?:y|ies|ied)|"
    r"attributes?|attributed|emphasi[sz]es?|emphasi[sz]ed|highlights?|highlighted|"
    r"requires?|required|prefers?|preferred|terms?|termed|adds?|added|writes?|wrote|"
    r"explains?|outlines?|outlined|stresses?|stressed)"
)

_PATTERNS = (
    ("source_reference", re.compile(
        r"\b(?:according\s+to|as\s+(?:stated|mentioned|noted|described|reported|shown|given|"
        r"quoted|per)|as\s+per|per|based\s+on)\s+"
        r"(?:(?:the|this|that|the\s+above|the\s+below|the\s+given|the\s+provided|the\s+following)\s+)?"
        + _NOUN + _GUARD, re.I)),
    ("source_reference", re.compile(
        r"\b(?:in|from|under|within|inside|of|into)\s+"
        r"(?:(?:the|this|that|the\s+above|the\s+below|the\s+given|the\s+provided|the\s+following)\s+)?"
        + _NOUN + _GUARD + r"(?!\s+of\s+(?:time|a\s+bill|the\s+bill|legislation|a\s+law|the\s+law|the\s+day))",
        re.I)),
    ("source_reference", re.compile(
        r"\b(?:(?:the|this|that|given|provided|supplied|above|below|following)\s+)"
        + _NOUN + r"(?:\s+\w+ly)?\s+" + _VERB + r"\b", re.I)),
    ("source_reference", re.compile(
        r"\b(?:(?:the|this|that|given|provided|above|below)\s+)?" + _NOUN + r"(?:'s|\u2019s)\b",
        re.I)),
    ("source_reference", re.compile(
        r"\b(?:the|this|that)\s+(?:passage|book|textbook|reference\s+book|source\s+book|"
        r"reading\s+passage|extract|excerpt|chapter)\b(?!\s+of\s+(?:time|a\s+bill|the\s+bill|"
        r"legislation|a\s+law|the\s+law|the\s+day))", re.I)),
    ("source_reference", re.compile(
        r"\b(?:source|passage|reading)\s*[- ]\s*(?:based|grounded|supported|recommended|"
        r"mentioned|stated|given|described|provided|supplied|derived)\b", re.I)),
    ("source_reference", re.compile(
        r"\bsource\s+(?:passage|text|material|book|extract|excerpt|document|article)\b", re.I)),
    ("source_reference", re.compile(
        r"\b(?:above|below|preceding)\s+(?:passage|text|book|extract|excerpt|chapter|"
        r"article|document|source|reading|lines?|paragraphs?)\b", re.I)),
    ("missing_context", re.compile(
        r"\bfollowing\s+(?:passage|text|book|extract|excerpt|chapter|"
        r"article|document|source|reading|lines?|paragraphs?)\b", re.I)),
    ("source_reference", re.compile(
        r"\b(?:passage|text|book|extract|excerpt|chapter|article|document|source|reading)\s+"
        r"(?:given\s+)?(?:above|below)\b", re.I)),
    ("source_reference", re.compile(
        r"\b(?:read|refer\s+to|see|look\s+at|consult|check|study)\s+(?:the\s+)?"
        r"(?:passage|text|book|source|reference|chapter|extract|excerpt|document|article|"
        r"material|notes?|lines?|paragraphs?)\b", re.I)),
    ("source_reference", re.compile(
        r"\b(?:as\s+)?(?:mentioned|stated|described|shown|discussed|explained|noted|"
        r"reported|listed|defined)\s+(?:above|below|earlier|previously)\b", re.I)),
    ("source_reference", re.compile(
        r"\bsupported\s+by\s+(?:the\s+)?(?:source|passage|text|book|article|document|material|"
        r"extract|excerpt)\b", re.I)),
    ("source_reference", re.compile(
        r"\b(?:the|this|that|an?)\s+article\s+(?:says|states|mentions|notes|describes|explains|"
        r"argues|claims|reports|shows|indicates|calls|names|quotes|recommends|suggests|discusses|"
        r"presents)\b|\baccording\s+to\s+(?:the\s+|this\s+|that\s+)?article\b", re.I)),
    ("missing_context", re.compile(
        r"\bthe\s+following\s+(?:passage|text|extract|excerpt|article|lines?|paragraph)\b", re.I)),
    ("missing_context", re.compile(
        r"\b(?:the|this|that)\s+(?:table|chart|figure|diagram|graph|image|picture|illustration|map)"
        r"\s+(?:above|below|shown|given|provided|supplied|attached|following)\b"
        r"|\b(?:given|provided|shown|following|above|below|attached)\s+(?:table|chart|figure|diagram|"
        r"graph|image|picture|illustration|map)\b"
        r"|\b(?:the|this|that)\s+(?:table|chart|figure|diagram|graph|image|picture|illustration)"
        r"\s+(?:shows|depicts|illustrates|represents|lists)\b", re.I)),
    ("missing_context", re.compile(
        r"\b(?:table|chart|figure|diagram|graph|image|picture|illustration|data)\s+"
        r"(?:given\s+|shown\s+|provided\s+)?(?:above|below)\b", re.I)),
    ("missing_context", re.compile(
        r"\b(?:see|refer\s+to|look\s+at|use)\s+the\s+(?:table|chart|figure|diagram|graph|"
        r"image|picture|illustration|map|data)\b", re.I)),
)

_DANGLING_RE = re.compile(
    r"(?:consider\s+the\s+following(?:\s+statements?)?|read\s+the\s+following(?:\s+passage)?|"
    r"study\s+the\s+following|the\s+following\s+(?:passage|table|data|statements?)|"
    r"which\s+of\s+the\s+following\s+statements?)\s*[:\-]?\s*$",
    re.I,
)
_NUMBERED_STATEMENT_RE = re.compile(
    r"(?:^|\s)(?:\(\s*[1-4]\s*\)|[1-4][\.\)]|(?:I|II|III|IV)\.)\s+\S"
)

_ATTR_LEAD_RE = re.compile(
    r"^\s*(?:(?:the|this|that)\s+)?(?:source|passage|text|article|report|document|extract|"
    r"excerpt|chapter)\s+(?:states?|says?|mentions?|notes?|describes?|explains?|reports?|"
    r"adds?|claims?)\s+(?:that\s+)?",
    re.I,
)
_ATTR_ACCORDING_RE = re.compile(
    r"^\s*according\s+to\s+(?:the\s+)?(?:source|passage|text|article|report|document|extract|"
    r"excerpt|chapter|book|reference)\s*,?\s*",
    re.I,
)
_ATTR_TAIL_RE = re.compile(
    r",?\s+(?:as\s+)?(?:stated|mentioned|noted|described|reported|given|shown)\s+in\s+"
    r"(?:the\s+)?(?:source|passage|text|article|report|document|extract|excerpt|chapter|book)\b",
    re.I,
)
_ATTR_PHRASE_RE = re.compile(
    r"\b(?:supported\s+by|stated\s+in|mentioned\s+in|given\s+in|described\s+in|"
    r"does\s+not\s+match\s+the\s+fact\s+stated\s+in)\s+(?:the\s+)?(?:source(?:\s+passage)?|"
    r"passage|text|book|article|document|extract|excerpt|material)\b",
    re.I,
)


def _has_numbered_statements(text: str) -> bool:
    return len(_NUMBERED_STATEMENT_RE.findall(text or "")) >= 2


def _has_embedded_passage(text: str, start: int) -> bool:
    suffix = str(text or "")[max(0, int(start)):]
    suffix = suffix.lstrip(" :;-,.")
    if len(suffix) < 180:
        return False
    words = re.findall(r"[A-Za-z0-9']+", suffix)
    sentences = re.findall(r"[.!?](?:\s|$)", suffix)
    return len(words) >= 25 and len(sentences) >= 2


def _has_embedded_data(text: str) -> bool:
    raw = str(text or "")
    numbers = re.findall(r"\d+(?:[.,]\d+)*", raw)
    return len(numbers) >= 4 and len(raw) >= 80


def standalone_issue(text: Any, *, role: str = "stem",
                     format_id: Any = "single_best") -> Optional[str]:
    """Return a short reason code when text depends on unseen material, else None."""
    raw = re.sub(r"\s+", " ", str(text if text is not None else "")).strip()
    if not raw:
        return None if str(role or "").strip().lower() == "explanation" else "empty"
    artifact = text_artifact_issue(raw, role=role)
    if artifact:
        return artifact
    for code, pattern in _PATTERNS:
        for match in pattern.finditer(raw):
            if code == "missing_context":
                if re.match(r"(?:the\s+)?following\s+(?:passage|text|extract|excerpt|article|lines?|paragraph)",
                            match.group(0), re.I):
                    if role == "stem" and _has_embedded_passage(raw, match.end()):
                        continue
                if re.search(r"(?:table|chart|figure|diagram|graph|image|picture|illustration|data)",
                             match.group(0), re.I):
                    if role == "stem" and _has_embedded_data(raw):
                        continue
                return code
            return code
    if role != "stem":
        return None
    if re.search(r"\b(?:statements?|claims?|assertions?)\s+(?:given|listed|provided|shown|above|below)\b",
                 raw, re.I) and not _has_numbered_statements(raw):
        return "missing_statements"
    fmt = str(format_id or "single_best").strip().lower()
    if fmt == "statement_based":
        if re.search(r"\bstatements?\b", raw, re.I) and not _has_numbered_statements(raw):
            if re.search(r"\b(?:which|how\s+many)\b.*\bstatements?\b|\bstatements?\b.*\b(?:correct|true|false)\b", raw, re.I):
                return "missing_statements"
    if fmt in ("numerical_calculation", "numerical_entry", "data_interpretation"):
        if not re.search(r"\d", raw):
            return "missing_data"
    if fmt == "case_passage":
        if len(re.findall(r"[A-Za-z0-9']+", raw)) < 20:
            return "missing_scenario"
    if _DANGLING_RE.search(raw):
        return "dangling_stem"
    return None


def item_artifact_issue(item: Any) -> Optional[str]:
    """Return the first exam-paper artifact code found across a catalog item."""
    if not isinstance(item, dict):
        return None
    stem = str(item.get("stem") or item.get("question") or item.get("prompt") or "")
    issue = text_artifact_issue(stem, role="stem")
    if issue:
        return "stem:" + issue
    options = item.get("options") if isinstance(item.get("options"), list) else []
    for index, option in enumerate(options):
        issue = text_artifact_issue(str(option or ""), role="option")
        if issue:
            return "option:%d:%s" % (index, issue)
    explanation = item.get("explanation")
    parts: List[str] = []
    if isinstance(explanation, dict):
        parts = [str(explanation.get("core") or ""), str(explanation.get("takeaway") or "")]
        notes = explanation.get("option_notes")
        if isinstance(notes, list):
            parts.extend(str(note or "") for note in notes)
    elif explanation is not None:
        parts = [str(explanation)]
    for part in parts:
        issue = text_artifact_issue(part, role="explanation")
        if issue:
            return "explanation:" + issue
    structure = item_structure_issue(item)
    if structure:
        return "options:" + structure
    return None


def is_standalone(text: Any, *, role: str = "stem", format_id: Any = "single_best") -> bool:
    return standalone_issue(text, role=role, format_id=format_id) is None


def explanation_issue(explanation: Any, *, format_id: Any = "single_best") -> Optional[str]:
    return standalone_issue(explanation, role="explanation", format_id=format_id)


def _sentence_case(text: str) -> str:
    s = str(text or "").lstrip()
    if not s:
        return s
    if s[0].islower():
        return s[0].upper() + s[1:]
    return s


_LEGACY_NOTE_REPLACEMENTS = (
    ("Correct - this option is supported by the source passage.",
     "Correct - this option is accurate."),
    ("Incorrect - this option does not match the fact stated in the source.",
     "Incorrect - this option does not match the established fact."),
    ("this option is supported by the source passage", "this option is accurate"),
    ("does not match the fact stated in the source", "does not match the established fact"),
)


def strip_source_attribution(text: Any) -> str:
    """Remove provenance phrasing from an explanation sentence without changing its fact."""
    raw = re.sub(r"\s+", " ", str(text if text is not None else "")).strip()
    if not raw:
        return ""
    for old, new in _LEGACY_NOTE_REPLACEMENTS:
        raw = raw.replace(old, new)
    previous = None
    while previous != raw:
        previous = raw
        raw = _ATTR_LEAD_RE.sub("", raw)
        raw = _ATTR_ACCORDING_RE.sub("", raw)
        raw = _ATTR_TAIL_RE.sub("", raw)
        raw = _ATTR_PHRASE_RE.sub("", raw)
        raw = re.sub(r"\s+([,.;:!?])", r"\1", raw)
        raw = re.sub(r"\s{2,}", " ", raw).strip(" ,;:-")
    return _sentence_case(raw)
