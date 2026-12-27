"""Structured learning blocks for Zivo.

A reply is clean spoken text optionally followed by at most one STUDY block
(up to three UI-native study aids), one QUIZ block, one DIAGRAM block and one
FOLLOWUP block with 2-3 clickable next questions:

    [[QUIZ]]
    {"question": "...", "options": ["...", "...", "...", "..."],
     "answer": 2, "explanation": "..."}
    [[/QUIZ]]
    [[DIAGRAM]]
    <svg viewBox="0 0 640 360">...</svg>
    [[/DIAGRAM]]
    [[STUDY]]
    {"blocks": [{"type": "timeline", "events": [...]}, {"type": "flashcards", "cards": [...]}]}
    [[/STUDY]]
    [[FOLLOWUP]]
    {"questions": ["What does chlorophyll do?", "How is photosynthesis linked to respiration?"]}
    [[/FOLLOWUP]]

STUDY block types are flowchart, mindmap, timeline, compare, terms, steps,
flashcards and codereview. FOLLOWUP holds short related next questions the
learner can click below the explanation.  They are rendered natively by the UI (no second
model call), so the tutor can pick the format that makes an idea fastest to
grasp and easiest to remember.  A codereview block is a short code snippet
with one findable bug: the learner marks the exact buggy line(s), explains
what goes wrong, and then compares with the reference explanation and fix.

parse_blocks(raw_text) returns the clean spoken text plus validated quiz,
diagram and study-block payloads.  Malformed or unsafe blocks are dropped and
reported through parse_blocks_with_issues() so raw JSON, marker text or unsafe
SVG never reaches TTS.  block_instructions() is the prompt fragment describing
the protocol to the model.
"""

from __future__ import annotations

import copy
import json
import math
import random
import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple

import code_languages
import keep_learning
import chat_learning
import number_memory
import sql_playground
import stem_calc

QUIZ_OPEN = '[[QUIZ]]'
QUIZ_CLOSE = '[[/QUIZ]]'
DIAGRAM_OPEN = '[[DIAGRAM]]'
DIAGRAM_CLOSE = '[[/DIAGRAM]]'
STUDY_OPEN = '[[STUDY]]'
STUDY_CLOSE = '[[/STUDY]]'
FOLLOWUP_OPEN = '[[FOLLOWUP]]'
FOLLOWUP_CLOSE = '[[/FOLLOWUP]]'
PATH_OPEN = keep_learning.PATH_OPEN
PATH_CLOSE = keep_learning.PATH_CLOSE
LESSON_OPEN = chat_learning.LESSON_OPEN
LESSON_CLOSE = chat_learning.LESSON_CLOSE

MAX_DIAGRAM_CHARS = 30000
MAX_DIAGRAM_ELEMENTS = 200
MAX_STUDY_BLOCKS = 3
MAX_STUDY_CHARS = 14000
MAX_FOLLOWUPS = 3
MAX_FOLLOWUP_CHARS = 150
MAX_FOLLOWUP_JSON_CHARS = 2400
MAX_PATH_JSON_CHARS = keep_learning.MAX_PATH_JSON_CHARS
MAX_LESSON_JSON_CHARS = getattr(chat_learning, 'MAX_LESSON_JSON_CHARS', 9000)
MAX_CODE_LINES = 20
MAX_CODE_CHARS = 2400
MAX_FIX_LINES = 12
CODE_FAMILIES = ('boundary', 'null_type', 'control_logic', 'data_state', 'runtime_env',
                 'numeric_text', 'api_contract', 'security', 'review_only', 'none', 'legacy_unknown')
CODE_DIFFICULTIES = ('intro', 'core', 'stretch')
CODE_SOURCES = ('curated', 'generated', 'fallback', 'pasted')
CODE_VERIFY_REASONS = ('exact', 'missing', 'extra', 'partial', 'wrong', 'revealed',
                       'wrong_verdict', 'false_alarm', 'missing_reason', 'unmatched',
                       'wrong_fix', 'unrelated', 'wrong_line')
CODE_FIX_MODES = ('choice', 'edit', 'say', 'swap', 'cloze', '')
CODE_FIX_REASONS = ('exact', 'equivalent', 'partial', 'wrong_line', 'wrong_fix', 'unrelated',
                    'missing', 'unmatched', 'revealed', '')
CODE_KEYWORDS = frozenset((
    'if', 'else', 'elif', 'for', 'while', 'return', 'def', 'class', 'import', 'from', 'try',
    'except', 'finally', 'raise', 'with', 'lambda', 'true', 'false', 'none', 'and', 'or',
    'not', 'in', 'is', 'pass', 'break', 'continue', 'yield', 'global', 'nonlocal', 'assert',
    'del', 'async', 'await', 'function', 'var', 'let', 'const', 'new', 'this', 'typeof',
    'instanceof', 'switch', 'case', 'default', 'do', 'throw', 'catch', 'void', 'null',
    'undefined', 'select', 'where', 'order', 'by', 'limit', 'join', 'inner', 'left', 'right',
    'outer', 'on', 'group', 'having', 'as', 'insert', 'into', 'values', 'update', 'delete',
    'create', 'table', 'alter', 'drop', 'distinct', 'set', 'returning', 'union', 'all', 'asc',
    'desc', 'like', 'between', 'exists', 'primary', 'key', 'foreign', 'references',
    'public', 'private', 'protected', 'static', 'final', 'interface', 'extends', 'implements',
    'enum', 'package', 'abstract', 'synchronized', 'throws', 'int', 'float', 'double', 'char',
    'long', 'short', 'boolean', 'byte', 'struct', 'typedef', 'sizeof', 'unsigned', 'signed',
    'goto', 'defer', 'chan', 'map', 'range', 'go', 'func', 'type', 'fn', 'impl', 'trait',
    'match', 'mod', 'mut', 'ref', 'crate', 'unsafe', 'extern', 'loop', 'move', 'dyn', 'pub',
    'use', 'end', 'elsif', 'unless', 'until', 'begin', 'rescue', 'ensure', 'nil', 'self',
    'super', 'require', 'include', 'puts', 'echo', 'fi', 'then', 'done', 'esac', 'local',
    'declare', 'export', 'source', 'read', 'printf', 'exit', 'fun', 'val', 'when', 'object',
    'companion', 'init', 'deinit', 'extension', 'protocol', 'guard', 'repeat', 'inout',
    'switch', 'fallthrough', 'throws', 'rethrows', 'associatedtype', 'open', 'internal',
    'override', 'sealed', 'suspend', 'data', 'lateinit', 'by', 'receive', 'send', 'spawn',
    'after', 'atom', 'case', 'cond', 'define', 'display', 'let*', 'letrec', 'set!', 'begin',
    'car', 'cdr', 'cons', 'list', 'null?', 'pair?', 'lambda', 'module', 'defmodule', 'do',
    'end', 'else', 'elseif', 'case', 'cond', 'receive', 'try', 'catch', 'rescue', 'after',
    'throw', 'raise', 'import', 'alias', 'require', 'use', 'defp', 'defmodule', 'defmacro',
    'with', 'for', 'fn', 'true', 'false', 'nil',
))
STUDY_TYPES = ('flowchart', 'mindmap', 'timeline', 'compare', 'terms', 'steps', 'flashcards', 'codereview', 'cloze', 'shortanswer', 'worked', 'graph', 'sql', 'mnemonic')
BLOCK_TYPES = STUDY_TYPES

_OPEN_RE = re.compile(r'\[\[\s*(QUIZ|DIAGRAM|STUDY|FOLLOWUP|PATH|LESSON)\s*\]\]', re.IGNORECASE)
_CLOSE_RE = {
    'QUIZ': re.compile(r'\[\[\s*/\s*QUIZ\s*\]\]', re.IGNORECASE),
    'DIAGRAM': re.compile(r'\[\[\s*/\s*DIAGRAM\s*\]\]', re.IGNORECASE),
    'STUDY': re.compile(r'\[\[\s*/\s*STUDY\s*\]\]', re.IGNORECASE),
    'FOLLOWUP': re.compile(r'\[\[\s*/\s*FOLLOWUP\s*\]\]', re.IGNORECASE),
    'PATH': re.compile(r'\[\[\s*/\s*PATH\s*\]\]', re.IGNORECASE),
    'LESSON': re.compile(r'\[\[\s*/\s*LESSON\s*\]\]', re.IGNORECASE),
}
_ANY_MARKER_RE = re.compile(r'\[\[\s*/?\s*(?:QUIZ|DIAGRAM|STUDY|FOLLOWUP|PATH|LESSON)\s*\]\]', re.IGNORECASE)

# An empty code fence left behind after a fenced block was removed.
_EMPTY_FENCE_RE = re.compile(
    r'^[ \t]*\x60{3}[ \t]*[A-Za-z0-9_+.-]*[ \t]*\n(?:[ \t]*\n)*[ \t]*\x60{3}[ \t]*$',
    re.MULTILINE,
)
_CSS_URL_RE = re.compile(
    r"url\s*\(\s*(?P<quote>['\"]?)(?P<url>[^'\")]{0,2000}?)(?P=quote)\s*\)",
    re.IGNORECASE | re.DOTALL,
)
_FORBIDDEN_SVG_TAGS = frozenset({
    'script', 'foreignobject', 'iframe', 'object', 'embed', 'link', 'meta',
    'base', 'style', 'form', 'input', 'button', 'textarea', 'select', 'option',
    'optgroup', 'audio', 'video', 'source', 'track', 'canvas', 'template',
    'noscript', 'portal', 'handler', 'listener', 'math', 'param', 'applet',
    'frame', 'frameset', 'animate', 'animatecolor', 'animatemotion',
    'animatetransform', 'set', 'discard',
})



# Zivo's written-text policy: never emit typographic em/en dashes. Model output is
# normalized through this helper before block parsing, TTS, quiz display or SVG
# validation. Source intentionally uses escapes so this file contains no long dash.
_EM_DASH = '\u2014'
_EN_DASH = '\u2013'
_HORIZONTAL_BAR = '\u2015'
_FIGURE_DASH = '\u2012'

def strip_long_dashes(text):
    if not isinstance(text, str) or not text:
        return text
    out = text
    for ch in (_EM_DASH, _HORIZONTAL_BAR, _FIGURE_DASH):
        if ch in out:
            out = out.replace(' ' + ch + ' ', ' - ').replace(ch, ' - ')
    if _EN_DASH in out:
        out = out.replace(_EN_DASH, '-')
    while '  -  ' in out:
        out = out.replace('  -  ', '  - ')
    return out

# Visual coherence guard: a spoken reply must never refer to a picture or diagram
# that is not actually present. The tutor model is instructed to include a DIAGRAM
# block in the same reply; this deterministic server guard catches the rare miss,
# rewrites the dangling reference into self-contained wording, and lets the caller
# queue a recovery illustration.
_VISUAL_NOUNS = r'(?:pictures?|images?|figures?|diagrams?|illustrations?|drawings?|charts?|graphics?|visuals?|graphs?)'
_VISUAL_CUES = r'(?:above|below|is\s+(?:above|below)|shown(?:\s+(?:above|below))?|here|we\s+(?:just\s+)?(?:built|made|drew|created|showed)|you\s+(?:just\s+)?(?:built|made|drew|created|shown)|i\s+(?:just\s+)?(?:built|made|drew|created|showed))'
_VISUAL_REF_RULES = (
    (re.compile(r'\b(?:the|this|that|these|those|our)\s+' + _VISUAL_NOUNS + r'\s+' + _VISUAL_CUES + r'\b', re.I), 'cue'),
    (re.compile(r'\b(matches?|match|see|look\s+at|check\s+out|refer\s+to|based\s+on|according\s+to|shown\s+in|depicted\s+in|pictured\s+in|in)\s+(?:the|this|that|our)\s+(?:pictures?|images?|figures?)\b', re.I), 'verb'),
    (re.compile(r'\b(?:pictures?|images?|figures?)\s+(above|below)\b', re.I), 'postfix'),
    (re.compile(r'\b(?:the|this|that|these|those|our)\s+(?:diagrams?|illustrations?|drawings?|charts?|graphics?|visuals?|graphs?)\b', re.I), 'diagram'),
)

def repair_dangling_visual_references(text):
    """Rewrite definite references to an absent picture/diagram as 'the explanation'.

    Returns (repaired_text, found_phrases). Used by tutor_app only when no diagram
    is present in this reply, no recent diagram exists in the conversation and the
    learner did not attach an image. Pure function for deterministic unit testing.
    """
    if not isinstance(text, str) or not text:
        return text, []
    out = text
    found = []
    for pattern, kind in _VISUAL_REF_RULES:
        def sub(m):
            original = m.group(0)
            found.append(original)
            low = original.lower()
            if kind == 'verb':
                rep = m.group(1) + ' the explanation'
            else:
                rep = 'the explanation'
            if original[:1].isupper():
                rep = rep[:1].upper() + rep[1:]
            return rep
        out = pattern.sub(sub, out)
    if found:
        out = re.sub(r'[ \t]{2,}', ' ', out)
    return out, found

def _local_name(name: Any) -> str:
    if not isinstance(name, str):
        return ''
    return name.rsplit('}', 1)[-1].rsplit(':', 1)[-1]


def _short(exc: BaseException) -> str:
    return (' '.join(str(exc).split()) or exc.__class__.__name__)[:160]


def _strip_code_fence(text: str) -> str:
    s = text.strip()
    if not s.startswith('\x60\x60\x60'):
        return s
    newline = s.find('\n')
    if newline == -1:
        s = s[3:]
    else:
        s = s[newline + 1:]
    s = s.rstrip()
    if s.endswith('\x60\x60\x60'):
        s = s[:-3]
    return s.strip()


def _normalize_answer(value: Any) -> Optional[int]:
    """Return a zero-based option index, or None if the answer is invalid."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 <= value <= 3 else None
    if isinstance(value, str):
        s = value.strip()
        if s in ('0', '1', '2', '3'):
            return int(s)
        m = re.fullmatch(r'[\(\[]?\s*([A-Da-d])\s*[\)\].]?', s)
        if m:
            return ord(m.group(1).upper()) - ord('A')
    return None


def normalize_quiz(data: Any) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Validate one decoded quiz object; return (quiz, error)."""
    if not isinstance(data, dict):
        return None, 'quiz JSON is not an object'
    question = data.get('question')
    if not isinstance(question, str) or not question.strip():
        return None, 'quiz is missing a non-empty question'
    options = data.get('options')
    if not isinstance(options, (list, tuple)):
        return None, 'quiz options must be an array'
    if len(options) != 4:
        return None, 'quiz must have exactly 4 options (got %d)' % len(options)
    norm_options = []
    for idx, option in enumerate(options):
        if not isinstance(option, str) or not option.strip():
            return None, 'quiz option %d is empty' % (idx + 1)
        norm_options.append(option.strip())
    answer = _normalize_answer(data.get('answer'))
    if answer is None:
        return None, 'quiz answer must be an integer 0-3 or a letter A-D'
    explanation = data.get('explanation')
    if not isinstance(explanation, str) or not explanation.strip():
        return None, 'quiz is missing a non-empty explanation'
    return {
        'question': question.strip(),
        'options': norm_options,
        'answer': answer,
        'explanation': explanation.strip(),
    }, None


def normalize_followups(data: Any) -> Tuple[List[str], Optional[str]]:
    """Validate suggested follow-up questions from a FOLLOWUP block.

    Accepts {"questions": [...]}, {"followups": [...]} or a bare array. Returns
    at most MAX_FOLLOWUPS short plain-text questions, stripped of long dashes and
    duplicates. Empty or malformed entries are skipped; a non-list payload is an
    error so the caller can strip the block cleanly.
    """
    if isinstance(data, dict):
        raw = data.get('questions')
        if raw is None:
            raw = data.get('followups')
    else:
        raw = data
    if not isinstance(raw, (list, tuple)):
        return [], 'followup questions must be an array'
    out: List[str] = []
    seen = set()
    for item in raw:
        if isinstance(item, dict):
            item = item.get('question') or item.get('text') or item.get('prompt') or ''
        if not isinstance(item, str):
            continue
        text = strip_long_dashes(item)
        if '[[' in text or ']]' in text or chr(96) * 3 in text:
            continue
        # Suggested questions render as plain buttons, so never let HTML or
        # Markdown formatting leak through from model output.
        text = re.sub(r'<[^>]{1,160}>', ' ', text)
        text = re.sub(r'\[([^\]]{1,160})\]\([^)]{1,300}\)', r'\1', text)
        text = re.sub(r'[*_~]+', '', text)
        text = re.sub(r'^\s*(?:[-*]|\d+[.)])\s+', '', text)
        text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+', ' ', text)
        text = re.sub(r'\s+', ' ', text).strip()
        text = text.strip(' "\'')
        if not text or len(text) > MAX_FOLLOWUP_CHARS:
            continue
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(text)
        if len(out) >= MAX_FOLLOWUPS:
            break
    if not out:
        return [], 'followup block had no usable questions'
    return out, None


FALLBACK_FOLLOWUPS = (
    'Can you give me a concrete example of this?',
    'If this idea scaled up, what bigger system would work the same way?',
    'What is the part people most often get wrong?',
)
_EXPLANATION_FALLBACK_MIN_CHARS = 100
_NON_EXPLANATION_REPLY_RE = re.compile(
    r'^(?:hi|hello|hey|thanks|thank you|ok(?:ay)?|got it|cool|nice|great|awesome|perfect|yes|no|sure|bye|goodbye|see you)[!\s.?,]*$',
    re.IGNORECASE,
)


def fallback_followups(question: Any = '', reply: Any = '', *, quiz: Any = None,
                       blocks: Any = None, diagram: Any = None) -> List[str]:
    """Return useful generic next questions when Pi omits a FOLLOWUP block.

    Only substantive explanations get fallback suggestions: short greetings,
    acknowledgements and one-line factual notes stay clean. A reply that carries
    a quiz, diagram or study block always counts as substantive.
    """
    q = re.sub(r'\s+', ' ', str(question or '')).strip()
    if q and _NON_EXPLANATION_REPLY_RE.match(q):
        return []
    text = re.sub(r'\s+', ' ', str(reply or '')).strip()
    if keep_learning.is_social_turn(q, text):
        return []
    has_visual = bool(isinstance(quiz, dict) and quiz) or bool(diagram and str(diagram).strip())
    has_blocks = isinstance(blocks, list) and any(isinstance(b, dict) and b for b in blocks)
    if not (has_visual or has_blocks or len(text) >= _EXPLANATION_FALLBACK_MIN_CHARS):
        return []
    if _NON_EXPLANATION_REPLY_RE.match(text):
        return []
    return list(FALLBACK_FOLLOWUPS)


def ensure_followups(existing: Any = None, question: Any = '', reply: Any = '', *,
                     quiz: Any = None, blocks: Any = None, diagram: Any = None) -> List[str]:
    """Return 2-3 short follow-up questions, padding Pi output with fallback prompts.

    Valid model-provided questions are kept in order (up to three). When fewer
    than two remain and the reply is a substantive explanation, useful generic
    fallback questions fill the gap so the UI never shows a lone orphan chip.
    Greetings and short notes stay empty.
    """
    base, _err = normalize_followups(existing if isinstance(existing, (list, tuple)) else [])
    if len(base) >= 2:
        return base[:MAX_FOLLOWUPS]
    extras = fallback_followups(question, reply, quiz=quiz, blocks=blocks, diagram=diagram)
    seen = {q.casefold() for q in base}
    out = list(base)
    for q in extras:
        if q.casefold() in seen:
            continue
        seen.add(q.casefold())
        out.append(q)
        if len(out) >= MAX_FOLLOWUPS:
            break
    return out


def shuffle_quiz_options(quiz: Any, *, rng: Any = None) -> Any:
    """Return a copy of one quiz with option order randomized and answer remapped.

    The stored correct option is tracked by identity before shuffling, so the
    same content stays correct after the reorder. Invalid shapes pass through
    unchanged for backward compatibility.
    """
    if not isinstance(quiz, dict):
        return quiz
    options = quiz.get('options')
    answer = _normalize_answer(quiz.get('answer'))
    if not isinstance(options, list) or len(options) != 4 or answer is None or not 0 <= answer < len(options):
        return quiz
    chooser = rng if rng is not None else random.SystemRandom()
    order = list(range(len(options)))
    chooser.shuffle(order)
    out = dict(quiz)
    out['options'] = [options[i] for i in order]
    out['answer'] = order.index(answer)
    return out


# ── STUDY blocks: UI-native visual and active-recall study aids ──────────────
# Each helper cleans every string (no long dashes, collapse whitespace, length cap),
# drops unusable entries and returns (normalised_block, error). The frontend renders
# these with textContent / escaped SVG text, so no markup can ever execute.

def _trim_dangling_math(s: str) -> str:
    """Drop a truncated trailing math opener so fields never end mid-formula."""
    if not s:
        return s
    bare = s.replace('\\$', '')
    if bare.count('$$') % 2 == 1:
        idx = s.rfind('$$')
        if idx >= 0:
            s = s[:idx].rstrip()
    elif bare.count('$') % 2 == 1:
        idx = s.rfind('$')
        if idx >= 0:
            s = s[:idx].rstrip()
    for opener, closer in (('\\[', '\\]'), ('\\(', '\\)')):
        if s.count(opener) > s.count(closer):
            idx = s.rfind(opener)
            if idx >= 0:
                s = s[:idx].rstrip()
    return s


def _clean_str(value: Any, limit: int, required: bool = True) -> Optional[str]:
    if value is None:
        return None if required else ''
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None if required else ''
    s = re.sub(r'\s+', ' ', strip_long_dashes(str(value))).strip()
    if not s:
        return None if required else ''
    out = _trim_dangling_math(s[:limit].strip())
    if len(out) > limit:
        out = out[:limit].rstrip()
    return out


def _clean_id(value: Any, fallback: str) -> str:
    raw = _clean_str(value, 30, required=False) or fallback
    cleaned = re.sub(r'[^A-Za-z0-9_-]', '', raw)
    return (cleaned or fallback)[:24]


def _normalize_flowchart(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    raw_nodes = data.get('nodes')
    if not isinstance(raw_nodes, (list, tuple)) or not raw_nodes:
        return None, 'flowchart needs a non-empty nodes array'
    if len(raw_nodes) > 10:
        return None, 'flowchart has too many nodes (%d, max 10)' % len(raw_nodes)
    nodes: List[Dict[str, Any]] = []
    ids = set()
    for idx, raw in enumerate(raw_nodes):
        if not isinstance(raw, dict):
            return None, 'flowchart node %d is not an object' % (idx + 1)
        nid = _clean_id(raw.get('id'), 'n%d' % (idx + 1))
        if nid in ids:
            return None, 'flowchart node id "%s" is duplicated' % nid
        label = _clean_str(raw.get('label'), 90)
        if not label:
            return None, 'flowchart node %d is missing a label' % (idx + 1)
        kind = str(raw.get('kind') or 'step').strip().lower()
        if kind not in ('start', 'step', 'decision', 'end'):
            kind = 'step'
        node: Dict[str, Any] = {'id': nid, 'label': label, 'kind': kind}
        detail = _clean_str(raw.get('detail'), 200, required=False)
        if detail:
            node['detail'] = detail
        ids.add(nid)
        nodes.append(node)
    raw_edges = data.get('edges')
    if raw_edges is None:
        raw_edges = []
    if not isinstance(raw_edges, (list, tuple)):
        return None, 'flowchart edges must be an array'
    edges: List[Dict[str, Any]] = []
    for raw in raw_edges:
        if not isinstance(raw, dict):
            continue
        src = _clean_id(raw.get('from'), '')
        dst = _clean_id(raw.get('to'), '')
        if not src or not dst or src == dst or src not in ids or dst not in ids:
            continue
        edge: Dict[str, Any] = {'from': src, 'to': dst}
        label = _clean_str(raw.get('label'), 30, required=False)
        if label:
            edge['label'] = label
        edges.append(edge)
        if len(edges) >= 14:
            break
    if len(nodes) > 1 and not edges:
        return None, 'flowchart with multiple nodes needs at least one valid edge'
    block: Dict[str, Any] = {'type': 'flowchart', 'nodes': nodes, 'edges': edges}
    title = _clean_str(data.get('title'), 90, required=False)
    if title:
        block['title'] = title
    return block, None


def _normalize_mindmap(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    center = _clean_str(data.get('center'), 90)
    if not center:
        return None, 'mindmap is missing a center'
    raw_branches = data.get('branches')
    if not isinstance(raw_branches, (list, tuple)) or not raw_branches:
        return None, 'mindmap needs 1 to 6 branches'
    branches: List[Dict[str, Any]] = []
    for raw in raw_branches[:6]:
        if isinstance(raw, str):
            label = _clean_str(raw, 70)
            if label:
                branches.append({'label': label, 'items': []})
            continue
        if not isinstance(raw, dict):
            continue
        label = _clean_str(raw.get('label'), 70)
        if not label:
            continue
        items: List[str] = []
        raw_items = raw.get('items')
        if isinstance(raw_items, (list, tuple)):
            for item in raw_items:
                text = _clean_str(item, 90, required=False)
                if text:
                    items.append(text)
                if len(items) >= 4:
                    break
        branches.append({'label': label, 'items': items})
    if not branches:
        return None, 'mindmap needs at least one valid branch'
    block: Dict[str, Any] = {'type': 'mindmap', 'center': center, 'branches': branches}
    title = _clean_str(data.get('title'), 90, required=False)
    if title:
        block['title'] = title
    return block, None


def _normalize_timeline(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    raw_events = data.get('events')
    if not isinstance(raw_events, (list, tuple)):
        return None, 'timeline needs 2 to 8 events'
    events: List[Dict[str, Any]] = []
    for raw in raw_events[:8]:
        if not isinstance(raw, dict):
            continue
        when = _clean_str(raw.get('when'), 36)
        title = _clean_str(raw.get('title'), 90)
        if not when or not title:
            continue
        event: Dict[str, Any] = {'when': when, 'title': title}
        detail = _clean_str(raw.get('detail'), 220, required=False)
        if detail:
            event['detail'] = detail
        events.append(event)
    if len(events) < 2:
        return None, 'timeline needs at least 2 events with when and title'
    block: Dict[str, Any] = {'type': 'timeline', 'events': events}
    title = _clean_str(data.get('title'), 90, required=False)
    if title:
        block['title'] = title
    return block, None


def _normalize_compare(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    raw_cols = data.get('columns')
    if not isinstance(raw_cols, (list, tuple)) or not 2 <= len(raw_cols) <= 4:
        return None, 'compare needs 2 to 4 columns'
    columns = [_clean_str(col, 60) for col in raw_cols]
    if any(not col for col in columns):
        return None, 'compare columns must all be non-empty'
    raw_rows = data.get('rows')
    if not isinstance(raw_rows, (list, tuple)) or not raw_rows:
        return None, 'compare needs 1 to 6 rows'
    rows: List[Dict[str, Any]] = []
    for idx, raw in enumerate(raw_rows[:6]):
        if not isinstance(raw, dict):
            return None, 'compare row %d is not an object' % (idx + 1)
        raw_cells = raw.get('cells')
        if not isinstance(raw_cells, (list, tuple)) or len(raw_cells) != len(columns):
            return None, 'compare row %d must have %d cells' % (idx + 1, len(columns))
        cells = [_clean_str(cell, 220) for cell in raw_cells]
        if any(not cell for cell in cells):
            return None, 'compare row %d has an empty cell' % (idx + 1)
        row: Dict[str, Any] = {'cells': cells}
        label = _clean_str(raw.get('label'), 60, required=False)
        if label:
            row['label'] = label
        rows.append(row)
    block: Dict[str, Any] = {'type': 'compare', 'columns': columns, 'rows': rows}
    title = _clean_str(data.get('title'), 90, required=False)
    if title:
        block['title'] = title
    return block, None


def _normalize_terms(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    raw_items = data.get('items')
    if not isinstance(raw_items, (list, tuple)):
        return None, 'terms needs 1 to 8 items'
    items: List[Dict[str, Any]] = []
    for raw in raw_items[:8]:
        if not isinstance(raw, dict):
            continue
        term = _clean_str(raw.get('term'), 80)
        meaning = _clean_str(raw.get('meaning'), 260)
        if not term or not meaning:
            continue
        item: Dict[str, Any] = {'term': term, 'meaning': meaning}
        example = _clean_str(raw.get('example'), 180, required=False)
        if example:
            item['example'] = example
        items.append(item)
    if not items:
        return None, 'terms needs at least one item with term and meaning'
    block: Dict[str, Any] = {'type': 'terms', 'items': items}
    title = _clean_str(data.get('title'), 90, required=False)
    if title:
        block['title'] = title
    return block, None


def _normalize_steps(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    raw_steps = data.get('steps')
    if not isinstance(raw_steps, (list, tuple)):
        return None, 'steps needs 1 to 8 steps'
    steps: List[Dict[str, Any]] = []
    for raw in raw_steps[:8]:
        if isinstance(raw, str):
            title = _clean_str(raw, 90)
            if title:
                steps.append({'title': title})
            continue
        if not isinstance(raw, dict):
            continue
        title = _clean_str(raw.get('title'), 90)
        if not title:
            continue
        step: Dict[str, Any] = {'title': title}
        detail = _clean_str(raw.get('detail'), 240, required=False)
        if detail:
            step['detail'] = detail
        tip = _clean_str(raw.get('tip'), 160, required=False)
        if tip:
            step['tip'] = tip
        steps.append(step)
    if not steps:
        return None, 'steps needs at least one step with a title'
    block: Dict[str, Any] = {'type': 'steps', 'steps': steps}
    title = _clean_str(data.get('title'), 90, required=False)
    if title:
        block['title'] = title
    return block, None


def _normalize_flashcards(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    raw_cards = data.get('cards')
    if not isinstance(raw_cards, (list, tuple)):
        return None, 'flashcards needs 2 to 8 cards'
    cards: List[Dict[str, Any]] = []
    for raw in raw_cards[:8]:
        if not isinstance(raw, dict):
            continue
        front = _clean_str(raw.get('front'), 140)
        back = _clean_str(raw.get('back'), 240)
        if not front or not back:
            continue
        cards.append({'front': front, 'back': back})
    if len(cards) < 2:
        return None, 'flashcards needs at least 2 cards with front and back'
    block: Dict[str, Any] = {'type': 'flashcards', 'cards': cards}
    title = _clean_str(data.get('title'), 90, required=False)
    if title:
        block['title'] = title
    return block, None


def _normalize_mnemonic(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Number memory peg story: number -> chunks of character+action pegs -> story."""
    try:
        digits = number_memory.normalize_digits(data.get('number'))
    except ValueError:
        return None, 'mnemonic needs a number with at least one digit'
    try:
        chunk_size = number_memory.normalize_chunk_size(data.get('chunk_size'))
    except ValueError:
        return None, 'mnemonic chunk_size must be 2, 4, 6 or 8'
    overrides: Dict[str, Dict[str, Any]] = {}
    chunks: List[Dict[str, Any]] = []
    raw_chunks = data.get('chunks')
    if isinstance(raw_chunks, (list, tuple)):
        for raw in raw_chunks[:20]:
            if not isinstance(raw, dict):
                continue
            chunk_digits = str(raw.get('digits') or '').strip()
            if not chunk_digits.isdigit() or len(chunk_digits) > 8:
                continue
            if len(chunk_digits) > chunk_size:
                chunk_digits = chunk_digits[:chunk_size]
            raw_pairs = raw.get('pairs') if isinstance(raw.get('pairs'), list) else []
            pairs: List[Dict[str, str]] = []
            for item in raw_pairs[:4]:
                if not isinstance(item, dict):
                    continue
                try:
                    slot = number_memory.normalize_slot(item.get('slot'))
                except ValueError:
                    continue
                character = _clean_str(item.get('character'), 80, required=False) or ''
                action = _clean_str(item.get('action'), 160, required=False) or ''
                initials = (_clean_str(item.get('initials'), 12, required=False) or '').upper()
                if not re.fullmatch(r'[A-Z]{1,6}', initials):
                    initials = number_memory.initials_for_slot(slot)
                entry = {'slot': slot, 'initials': initials, 'character': character, 'action': action}
                pairs.append(entry)
                if slot not in overrides:
                    overrides[slot] = dict(entry)
            if not pairs:
                continue
            scene = _clean_str(raw.get('scene'), 400, required=False) or number_memory.scene_text(pairs)
            chunks.append({'digits': chunk_digits, 'scene': scene, 'pairs': pairs})
    if not chunks or ''.join(c['digits'] for c in chunks) != digits:
        try:
            encoded = number_memory.encode_number(digits, overrides or None, chunk_size)
        except ValueError:
            return None, 'mnemonic number could not be encoded'
        chunks = [{
            'digits': c['digits'],
            'scene': c['scene'],
            'pairs': [{'slot': p['slot'], 'initials': p['initials'], 'character': p['character'],
                       'action': p['action']} for p in c['pairs']],
        } for c in encoded['chunks']]
    story = _clean_str(data.get('story'), 2000, required=False) or ''
    if len(story) < number_memory.MIN_STORY_CHARS:
        story = number_memory.story_from_chunks(chunks)
    block: Dict[str, Any] = {
        'type': 'mnemonic',
        'number': digits,
        'chunk_size': chunk_size,
        'chunks': chunks,
        'story': story,
        'digit_letters': dict(number_memory.DIGIT_LETTERS),
    }
    title = _clean_str(data.get('title'), 90, required=False)
    if title:
        block['title'] = title
    return block, None


def _as_int(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r"\s*\d+\s*", value):
        return int(value)
    return None


def _clean_code(value: Any, max_lines: int, max_chars: int) -> Optional[str]:
    if not isinstance(value, str):
        return None
    raw = value.replace("\r\n", "\n").replace("\r", "\n")
    raw = _strip_code_fence(raw)
    lines = [line.rstrip() for line in raw.split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines or len(lines) > max_lines:
        return None
    text = strip_long_dashes("\n".join(lines))
    if not text.strip() or len(text) > max_chars:
        return None
    return text


def canonical_code_language(value: Any) -> Optional[str]:
    lang = code_languages.canonical_language(value)
    return lang or None


def _is_v2_codereview(data: Dict[str, Any]) -> bool:
    new_keys = ('v', 'task', 'verdict', 'key_points', 'fix_options', 'accepted_fixes',
                'fix_points', 'fix_hints', 'checks', 'bug_family', 'difficulty',
                'reference_code', 'mutation', 'check_meta', 'source')
    if any(k in data for k in new_keys):
        return True
    return False


def _single_line_text(value: Any, max_len: int) -> Optional[str]:
    if not isinstance(value, str):
        return None
    raw = value.replace('\r\n', '\n').replace('\r', '\n')
    if '\n' in raw:
        return None
    s = re.sub(r'\s+', ' ', strip_long_dashes(raw)).strip()
    if not s or len(s) > max_len:
        return None
    return s


def _normalize_checks(raw: Any) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    if not isinstance(raw, (list, tuple)):
        return out
    for item in raw[:4]:
        if not isinstance(item, dict):
            continue
        inp = _clean_str(item.get('input'), 120, required=False)
        exp = _clean_str(item.get('expected'), 120, required=False)
        if inp is not None and exp is not None and (inp or exp):
            out.append({'input': inp, 'expected': exp})
    return out


def _normalize_fix_options(raw: Any, line_count: int) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]]:
    if not isinstance(raw, (list, tuple)) or not (3 <= len(raw) <= 4):
        return None, "codereview fix_options must have 3 or 4 options"
    out: List[Dict[str, Any]] = []
    seen_ids = set()
    correct_n = 0
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            return None, "codereview fix option must be an object"
        oid = str(item.get('id') or '').strip().upper()
        if not oid:
            oid = chr(ord('A') + idx)
        oid = _clean_str(oid, 2, required=False) or ''
        if len(oid) != 1 or not ('A' <= oid <= 'D') or oid in seen_ids:
            return None, "codereview fix option ids must be unique A to D"
        seen_ids.add(oid)
        try:
            oline = int(item.get('line'))
        except (TypeError, ValueError):
            return None, "codereview fix option line must be an integer"
        if isinstance(item.get('line'), bool) or not (1 <= oline <= max(1, line_count)):
            return None, "codereview fix option line must be within the snippet"
        repl = _single_line_text(item.get('replacement'), 240)
        if repl is None:
            return None, "codereview fix option replacement must be one line under 240 chars"
        say = _clean_str(item.get('say'), 80, required=False) or ''
        why = _clean_str(item.get('why'), 160, required=False) or ''
        correct = item.get('correct') is True
        if correct:
            correct_n += 1
        out.append({'id': oid, 'line': oline, 'replacement': strip_long_dashes(repl),
                    'say': say, 'correct': correct, 'why': why})
    if correct_n != 1:
        return None, "codereview fix_options must mark exactly one option correct"
    out.sort(key=lambda x: x['id'])
    return out, None


def _norm_fix_line_text(s: str) -> str:
    return re.sub(r'\s+', ' ', str(s or '').strip())


def _normalize_accepted_fixes(raw: Any, line_count: int) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(raw, (list, tuple)):
        return out, None
    for item in raw[:3]:
        if not isinstance(item, dict):
            continue
        try:
            fline = int(item.get('line'))
        except (TypeError, ValueError):
            continue
        if isinstance(item.get('line'), bool) or not (1 <= fline <= max(1, line_count)):
            continue
        repl = _single_line_text(item.get('replacement'), 240)
        if repl is None:
            continue
        kind = _clean_str(item.get('kind'), 12, required=False).lower() or 'equivalent'
        if kind not in ('minimal', 'equivalent'):
            kind = 'equivalent'
        say = _clean_str(item.get('say'), 80, required=False) or ''
        out.append({'line': fline, 'replacement': strip_long_dashes(repl), 'kind': kind, 'say': say})
    return out, None


def _normalize_mutation(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    family = _clean_str(raw.get('family'), 24, required=False) or ''
    if family not in CODE_FAMILIES:
        return None
    try:
        line = int(raw.get('line'))
    except (TypeError, ValueError):
        return None
    if isinstance(raw.get('line'), bool) or line < 1:
        return None
    src = _clean_str(raw.get('from'), 160, required=False)
    dst = _clean_str(raw.get('to'), 160, required=False)
    if src is None or dst is None:
        return None
    return {'family': family, 'line': line, 'from': src, 'to': dst}


def _normalize_check_meta(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    method = _clean_str(raw.get('method'), 20, required=False).lower()
    if method not in ('curated', 'static', 'generated'):
        method = ''
    source = _clean_str(raw.get('source'), 20, required=False).lower()
    if source not in CODE_SOURCES:
        source = 'generated'
    confidence = _clean_str(raw.get('confidence'), 12, required=False).lower()
    if confidence not in ('low', 'medium', 'high'):
        confidence = 'medium'
    verifier = _clean_str(raw.get('verifier'), 20, required=False) or 'pi'
    out: Dict[str, Any] = {
        'method': method or ('curated' if source == 'curated' else 'static'),
        'source': source,
        'agreed': bool(raw.get('agreed')),
        'confidence': confidence,
        'verifier': verifier,
        'v': 1,
        'fix_checked': bool(raw.get('fix_checked')),
    }
    return out


def _normalize_trace_cases(raw: Any, line_count: int) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    if raw is None:
        return [], None
    if not isinstance(raw, (list, tuple)):
        return [], "trace_cases must be an array"
    out: List[Dict[str, Any]] = []
    for item in list(raw)[:2]:
        if not isinstance(item, dict):
            return [], "trace case must be an object"
        inp = _clean_str(item.get('input'), 80)
        if not inp:
            return [], "trace case needs an input label"
        raw_steps = item.get('steps')
        if not isinstance(raw_steps, (list, tuple)) or not raw_steps:
            return [], "trace case needs at least one step"
        steps: List[Dict[str, Any]] = []
        for step in list(raw_steps)[:12]:
            if not isinstance(step, dict):
                continue
            line = _as_int(step.get('line'))
            if line is None or line < 1 or line > max(1, line_count):
                return [], "trace step line must be inside the snippet"
            note = _clean_str(step.get('note'), 160, required=False)
            vars_out: List[Dict[str, str]] = []
            raw_vars = step.get('vars') if isinstance(step.get('vars'), list) else []
            for v in raw_vars[:6]:
                if not isinstance(v, dict):
                    continue
                name = _clean_str(v.get('name'), 24, required=False)
                val = _clean_str(v.get('value'), 40, required=False)
                if name:
                    vars_out.append({'name': name, 'value': val})
            if not note and not vars_out:
                continue
            steps.append({'line': line, 'vars': vars_out, 'note': note or ''})
        if not steps:
            return [], "trace case needs at least one usable step"
        out.append({'input': inp, 'steps': steps})
    if not out:
        return [], "trace case list is empty"
    return out, None


def _normalize_codereview_v2(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    raw_v = data.get('v')
    if raw_v is not None and (isinstance(raw_v, bool) or raw_v != 2):
        return None, "codereview v must be 2"
    task = _clean_str(data.get('task'), 12, required=False).lower() or 'check'
    if task not in ('check', 'fix'):
        return None, "codereview task must be check or fix"
    difficulty = _clean_str(data.get('difficulty'), 12, required=False).lower() or 'core'
    if difficulty not in CODE_DIFFICULTIES:
        return None, "codereview difficulty must be intro, core or stretch"
    language = canonical_code_language(data.get('language'))
    if language is None:
        return None, "codereview language must be a supported LeetCode language"
    prompt = _clean_str(data.get('prompt'), 320)
    if not prompt:
        return None, "codereview is missing a prompt"
    if re.search(r'\b(find|spot)\s+the\s+(bug|error)\b|\bbuggy\s+line\b', prompt, re.I):
        return None, "codereview prompt must be neutral, not find-the-bug wording"
    max_lines = 20
    if task == 'fix':
        max_lines = {'intro': 8, 'core': 12, 'stretch': 16}.get(difficulty, 12)
    code = _clean_code(data.get('code'), max_lines, MAX_CODE_CHARS)
    if code is None:
        return None, "codereview code must be 1 to %d lines under %d chars" % (max_lines, MAX_CODE_CHARS)
    lines = code.split("\n")
    line_count = len(lines)
    verdict = _clean_str(data.get('verdict'), 12, required=False).lower()
    if verdict not in ('buggy', 'sound'):
        return None, "codereview verdict must be buggy or sound"
    if task == 'fix' and verdict != 'buggy':
        return None, "codereview fix task must be buggy"
    explanation = _clean_str(data.get('explanation'), 600)
    if not explanation:
        return None, "codereview is missing an explanation"
    raw_points = data.get('key_points')
    key_points: List[str] = []
    if isinstance(raw_points, (list, tuple)):
        for kp in raw_points[:4]:
            p = _clean_str(kp, 160, required=False)
            if p and p.casefold() not in [x.casefold() for x in key_points]:
                key_points.append(p)
    if len(key_points) < 2:
        return None, "codereview needs 2 to 4 key points"
    title = _clean_str(data.get('title'), 90, required=False)
    if title and re.search(r'\b(find|spot)\s+the\s+(bug|error)\b|\bbuggy\s+line\b', title, re.I):
        return None, "codereview title must be neutral"
    hint = _clean_str(data.get('hint'), 220, required=False) or ''
    bug_family = _clean_str(data.get('bug_family'), 24, required=False).lower() or ''
    if not bug_family:
        bug_family = 'none' if verdict == 'sound' else 'legacy_unknown'
    if bug_family not in CODE_FAMILIES:
        return None, "codereview bug_family is not recognised"
    block: Dict[str, Any] = {
        'type': 'codereview', 'v': 2, 'task': task, 'language': language,
        'prompt': prompt, 'code': code, 'verdict': verdict,
        'explanation': explanation, 'key_points': key_points,
        'bug_family': bug_family, 'difficulty': difficulty,
    }
    if title:
        block['title'] = title
    if hint:
        block['hint'] = hint
    checks = _normalize_checks(data.get('checks'))
    if checks:
        block['checks'] = checks
    trace_cases, trace_err = _normalize_trace_cases(data.get('trace_cases'), line_count)
    if trace_err:
        return None, trace_err
    if trace_cases:
        block['trace_cases'] = trace_cases
    if verdict == 'buggy':
        line = _as_int(data.get('line'))
        if line is None or not (1 <= line <= line_count):
            return None, "codereview line must be a 1-based line within the snippet"
        raw_end = data.get('line_end')
        line_end = line if raw_end is None or raw_end == '' else _as_int(raw_end)
        if line_end is None or line_end < line or line_end > line_count:
            return None, "codereview line_end must be within the snippet and not before line"
        block['line'] = line
        block['line_end'] = line_end
        raw_fix = data.get('fix')
        fix = _clean_code(raw_fix, MAX_FIX_LINES, 1200) if isinstance(raw_fix, str) and raw_fix.strip() else None
        if task == 'fix' and fix is None:
            return None, "codereview fix task needs a one-line fix"
        if task == 'fix' and fix is not None and '\n' in fix:
            return None, "codereview fix task needs a one-line fix"
        if task == 'fix' and fix is not None and len(fix) > 240:
            return None, "codereview fix line is too long"
        if fix:
            block['fix'] = fix
    else:
        if data.get('line') not in (None, '', 0) or data.get('line_end') not in (None, '', 0):
            return None, "sound codereview must not include a buggy line"
        if data.get('fix'):
            return None, "sound codereview must not include a fix"
        if task == 'fix':
            return None, "sound codereview cannot be a fix task"
    if task == 'fix':
        fix_options, ferr = _normalize_fix_options(data.get('fix_options'), line_count)
        if ferr or fix_options is None:
            return None, ferr or "codereview fix_options are invalid"
        accepted, _aerr = _normalize_accepted_fixes(data.get('accepted_fixes'), line_count)
        fix_line = block['line']
        canonical_fix = block['fix']
        correct_opt = next((o for o in fix_options if o.get('correct')), None)
        must_have: List[Dict[str, Any]] = [{'line': fix_line, 'replacement': canonical_fix, 'kind': 'minimal', 'say': ''}]
        if correct_opt and not (correct_opt['line'] == fix_line and _norm_fix_line_text(correct_opt['replacement']) == _norm_fix_line_text(canonical_fix)):
            must_have.append({'line': correct_opt['line'], 'replacement': correct_opt['replacement'], 'kind': 'equivalent', 'say': correct_opt.get('say') or ''})
        deduped = []
        for a in must_have + accepted:
            if any(x['line'] == a['line'] and _norm_fix_line_text(x['replacement']) == _norm_fix_line_text(a['replacement']) for x in deduped):
                continue
            deduped.append(a)
        if len(deduped) > 3:
            deduped = deduped[:3]
        block['fix_options'] = fix_options
        block['accepted_fixes'] = deduped
        raw_fp = data.get('fix_points')
        fix_points: List[str] = []
        if isinstance(raw_fp, (list, tuple)):
            for p in raw_fp[:3]:
                s = _clean_str(p, 160, required=False)
                if s and s.casefold() not in [x.casefold() for x in fix_points]:
                    fix_points.append(s)
        if not fix_points:
            return None, "codereview fix task needs 1 to 3 fix points"
        block['fix_points'] = fix_points
        raw_hints = data.get('fix_hints')
        fix_hints: List[str] = []
        if isinstance(raw_hints, (list, tuple)):
            for h in raw_hints[:3]:
                s = _clean_str(h, 180, required=False)
                if s:
                    fix_hints.append(s)
        if fix_hints:
            block['fix_hints'] = fix_hints
    raw_ref = data.get('reference_code')
    if isinstance(raw_ref, str) and raw_ref.strip():
        ref = _clean_code(raw_ref, MAX_CODE_LINES, MAX_CODE_CHARS)
        if ref:
            block['reference_code'] = ref
    mutation = _normalize_mutation(data.get('mutation'))
    if mutation:
        block['mutation'] = mutation
    meta = _normalize_check_meta(data.get('check_meta'))
    if meta:
        block['check_meta'] = meta
    return block, None


def _normalize_codereview_legacy(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    prompt = _clean_str(data.get("prompt"), 320)
    if not prompt:
        return None, "codereview is missing a prompt"
    code = _clean_code(data.get("code"), MAX_CODE_LINES, MAX_CODE_CHARS)
    if code is None:
        return None, "codereview code must be 1 to %d lines under %d chars" % (MAX_CODE_LINES, MAX_CODE_CHARS)
    lines = code.split("\n")
    line = _as_int(data.get("line"))
    if line is None or not 1 <= line <= len(lines):
        return None, "codereview line must be a 1-based line within the snippet"
    raw_end = data.get("line_end")
    line_end = line if raw_end is None or raw_end == "" else _as_int(raw_end)
    if line_end is None or line_end < line or line_end > len(lines):
        return None, "codereview line_end must be within the snippet and not before line"
    explanation = _clean_str(data.get("explanation"), 600)
    if not explanation:
        return None, "codereview is missing an explanation"
    language = _clean_str(data.get("language"), 24, required=False) or "code"
    hint = _clean_str(data.get("hint"), 220, required=False) or ""
    fix_raw = data.get("fix")
    fix = _clean_code(fix_raw, MAX_FIX_LINES, 1200) if isinstance(fix_raw, str) and fix_raw.strip() else None
    block: Dict[str, Any] = {
        "type": "codereview",
        "language": language,
        "prompt": prompt,
        "code": code,
        "line": line,
        "line_end": line_end,
        "explanation": explanation,
    }
    title = _clean_str(data.get("title"), 90, required=False)
    if title:
        block["title"] = title
    if hint:
        block["hint"] = hint
    if fix:
        block["fix"] = fix
    return block, None


def _normalize_codereview(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if _is_v2_codereview(data):
        return _normalize_codereview_v2(data)
    return _normalize_codereview_legacy(data)


def evaluate_code_review(block: Any, marked: Any = None, explanation: Any = "",
                         action: str = "check", prev_attempts: int = 0) -> Dict[str, Any]:
    """Evaluate a legacy (v1) code review block; v2 blocks use evaluate_code_review_v2.

    Returns the persisted state dict: {marked, explanation, status, reason, attempts}.
    status is solved, wrong or revealed.  reason is exact, missing, extra, partial,
    wrong or revealed.  check requires at least one marked line and a short explanation; reveal
    never increments attempts and locks in the answer.
    """
    if not isinstance(block, dict) or block.get("type") != "codereview":
        raise ValueError("invalid code review block")
    code = block.get("code") if isinstance(block.get("code"), str) else ""
    line_count = len(code.split("\n")) if code else 0
    line = _as_int(block.get("line"))
    raw_end = block.get("line_end")
    line_end = line if raw_end is None or raw_end == "" else _as_int(raw_end)
    if line_count < 1 or line is None or line_end is None or line < 1 or line_end < line or line_end > line_count:
        raise ValueError("invalid code review block")
    act = str(action or "check").strip().lower()
    if act not in ("check", "reveal"):
        raise ValueError("action must be check or reveal")
    if marked is None:
        marked = []
    if not isinstance(marked, (list, tuple, set)):
        raise ValueError("marked must be an array of line numbers")
    norm_marked = set()
    for value in marked:
        if isinstance(value, bool):
            raise ValueError("marked lines must be integers")
        val = _as_int(value)
        if val is None:
            raise ValueError("marked lines must be integers")
        if val < 1 or val > line_count:
            raise ValueError("marked lines must be within the snippet")
        norm_marked.add(val)
    raw_expl = "" if explanation is None else str(explanation)
    text = re.sub(r"\s+", " ", strip_long_dashes(raw_expl)).strip()[:600]
    try:
        prev = max(0, int(prev_attempts or 0))
    except (TypeError, ValueError):
        prev = 0
    if act == "reveal":
        return {"marked": sorted(norm_marked), "explanation": text, "status": "revealed", "reason": "revealed", "attempts": prev}
    if not norm_marked:
        raise ValueError("mark at least one line")
    if len(text) < 2:
        raise ValueError("add an explanation of what goes wrong")
    correct = set(range(line, line_end + 1))
    attempts = prev + 1
    if norm_marked == correct:
        status, reason = "solved", "exact"
    elif norm_marked < correct:
        status, reason = "wrong", "missing"
    elif norm_marked > correct and correct.issubset(norm_marked):
        status, reason = "wrong", "extra"
    elif norm_marked & correct:
        status, reason = "wrong", "partial"
    else:
        status, reason = "wrong", "wrong"
    return {"marked": sorted(norm_marked), "explanation": text, "status": status, "reason": reason, "attempts": attempts}


# -- Code verification v2 state machine: verdict-first check + fix stage --
_CODE_STOPWORDS = frozenset((
    'a', 'an', 'the', 'is', 'are', 'was', 'were', 'be', 'been', 'being', 'of', 'to', 'in',
    'on', 'at', 'for', 'from', 'with', 'by', 'as', 'it', 'its', 'this', 'that', 'these',
    'those', 'and', 'or', 'but', 'so', 'if', 'then', 'than', 'when', 'where', 'which',
    'what', 'who', 'how', 'why', 'do', 'does', 'did', 'not', 'no', 'yes', 'can', 'could',
    'will', 'would', 'should', 'may', 'might', 'must', 'has', 'have', 'had', 'there',
    'here', 'into', 'out', 'up', 'down', 'over', 'under', 'again', 'once', 'same', 'each',
    'every', 'all', 'any', 'both', 'more', 'most', 'some', 'such', 'only', 'own', 'just',
    'also', 'very', 'just', 'like', 'about', 'because', 'before', 'after', 'first', 'one',
    'two', 'three', 'line', 'lines', 'code', 'bug', 'wrong', 'right', 'correct', 'fix',
    'should', 'happen', 'instead', 'because', 'causes', 'cause', 'runs', 'run',
))


def _verify_stem(tok: str) -> str:
    t = str(tok or '').lower()
    if len(t) > 4 and t.endswith('ies'):
        return t[:-3] + 'y'
    if len(t) > 4 and t.endswith('ing'):
        return t[:-3]
    if len(t) > 3 and t.endswith('ed'):
        return t[:-2]
    if len(t) > 3 and t.endswith('es'):
        return t[:-2]
    if len(t) > 3 and t.endswith('s'):
        return t[:-1]
    return t


def verify_content_tokens(text: Any) -> List[str]:
    raw = str(text or '').lower()
    out: List[str] = []
    for tok in re.findall(r'[a-z0-9_]+', raw):
        if tok in _CODE_STOPWORDS:
            continue
        if len(tok) < 2 and not tok.isdigit():
            continue
        st = _verify_stem(tok)
        if st not in out:
            out.append(st)
    return out


def explain_coverage(text: Any, points: Any) -> Dict[str, Any]:
    pts = [str(p or '').strip() for p in (points or []) if str(p or '').strip()]
    ans = str(text or '')
    ans_tokens = verify_content_tokens(ans)
    ans_set = set(ans_tokens)
    lowered = re.sub(r'\s+', ' ', ans).strip().lower()
    covered: List[str] = []
    missed: List[str] = []
    for point in pts:
        p_tokens = verify_content_tokens(point)
        unique = []
        for t in p_tokens:
            if t not in unique:
                unique.append(t)
        if not unique:
            hit = bool(point.lower() and point.lower() in lowered)
        else:
            # A short correct phrase naming distinctive terms counts; filler does not.
            need = max(1, int(math.ceil(len(unique) * 0.34)))
            hits = sum(1 for t in unique if t in ans_set)
            phrase = re.sub(r'\s+', ' ', point).strip().lower()
            hit = hits >= need or (len(phrase) >= 8 and phrase in lowered)
        if hit:
            covered.append(point)
        else:
            missed.append(point)
    total = len(pts)
    score = int(round(100.0 * len(covered) / total)) if total else 0
    pass_gate = bool(total and len(covered) >= max(1, int(math.ceil(total / 2.0))) and len(ans_tokens) >= 3)
    return {'score': max(0, min(100, score)), 'pass': pass_gate, 'covered': covered,
            'missed': missed, 'words': len(ans_tokens)}


def _clean_v2_explanation(value: Any, limit: int = 600) -> str:
    if value is None:
        return ''
    return re.sub(r'\s+', ' ', strip_long_dashes(str(value))).strip()[:limit]


def _norm_confidence(value: Any) -> str:
    low = str(value or '').strip().lower()
    if low in ('sure', 'mostly', 'guess'):
        return low
    if low in ('unsure', 'not sure', 'wobbly'):
        return 'mostly'
    return ''


def code_review_fingerprint(block: Dict[str, Any]) -> str:
    import hashlib
    parts: List[Any] = [
        str(block.get('v') or ''), str(block.get('task') or 'check'), str(block.get('language') or ''),
        str(block.get('code') or ''), str(block.get('verdict') or ''), block.get('line'),
        block.get('line_end'), [a.get('id') for a in (block.get('fix_options') or []) if isinstance(a, dict)],
        [a.get('replacement') for a in (block.get('accepted_fixes') or []) if isinstance(a, dict)],
    ]
    raw = json.dumps(parts, ensure_ascii=True, separators=(',', ':'), sort_keys=False)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:32]


def _now_iso(now: Any = None) -> str:
    from datetime import datetime, timezone
    if isinstance(now, str) and now:
        return now
    if isinstance(now, datetime):
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        return now.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _blank_v2_state(block: Dict[str, Any], now: str) -> Dict[str, Any]:
    meta = block.get('check_meta') if isinstance(block.get('check_meta'), dict) else {}
    return {
        'v': 2, 'task': block.get('task') or 'check', 'stage': 'judge',
        'language': block.get('language') or '', 'source': meta.get('source') or 'generated',
        'verdict_choice': '', 'verdict_ok': None, 'marked': [], 'explanation': '',
        'explain_score': 0, 'explain_pass': False, 'status': '', 'reason': '',
        'attempts': 0, 'confidence': '', 'fix_mode': '', 'fix_choice': '', 'fix_input': '',
        'fix_pass': None, 'fix_reason': '', 'fix_score': 0, 'fix_ok': False,
        'fix_attempts': 0, 'fix_why_ok': False, 'fix_why_score': 0,
        'fix_hint_rung': 0, 'fix_conf': '', 'fix_seen': False, 'alt_ok': False,
        'first_at': '', 'last_at': now, 'first_try': False, 'hinted': False,
        'reported': False, 'report_kind': '', 'report_note': '',
        'stage_reason': '', 'fp': code_review_fingerprint(block),
        'trail': [],
    }


def _upgrade_v2_prev(block: Dict[str, Any], prev: Any, now: str) -> Dict[str, Any]:
    state = _blank_v2_state(block, now)
    if not isinstance(prev, dict):
        return state
    for key in state.keys():
        if key in ('v', 'task', 'stage', 'language', 'source', 'fp', 'trail'):
            continue
        if key in prev and prev.get(key) is not None:
            state[key] = copy.deepcopy(prev.get(key))
    if prev.get('v') == 2:
        for key in ('task', 'stage', 'language', 'source', 'fp', 'stage_reason'):
            if prev.get(key):
                state[key] = prev.get(key)
        if isinstance(prev.get('trail'), list):
            state['trail'] = copy.deepcopy(prev['trail'])[-8:]
    else:
        # Older state on an upgraded block: keep status/attempts so it cannot regress.
        if prev.get('status') in ('solved', 'revealed'):
            state['stage'] = 'done' if prev.get('status') == 'revealed' or state['task'] != 'fix' else 'fix'
        if prev.get('marked') is not None:
            state['marked'] = list(prev.get('marked') or [])
    state['fp'] = code_review_fingerprint(block)
    return state


def _norm_marked_v2(marked: Any, line_count: int) -> List[int]:
    if marked is None:
        marked = []
    if not isinstance(marked, (list, tuple, set)):
        raise ValueError('marked must be an array of line numbers')
    out = set()
    for value in marked:
        if isinstance(value, bool):
            raise ValueError('marked lines must be integers')
        val = _as_int(value)
        if val is None:
            raise ValueError('marked lines must be integers')
        if val < 1 or val > line_count:
            raise ValueError('marked lines must be within the snippet')
        out.add(val)
    return sorted(out)


def _append_v2_trail(state: Dict[str, Any], now: str) -> None:
    trails = state.get('trail') if isinstance(state.get('trail'), list) else []
    trails = list(trails) + [{
        'verdict_choice': state.get('verdict_choice') or '',
        'marked': list(state.get('marked') or []),
        'status': state.get('status') or '',
        'reason': state.get('reason') or '',
        'explain_score': int(state.get('explain_score') or 0),
        'confidence': state.get('confidence') or '',
        'fix_mode': state.get('fix_mode') or '',
        'fix_choice': state.get('fix_choice') or '',
        'fix_pass': state.get('fix_pass'),
        'fix_reason': state.get('fix_reason') or '',
        'fix_score': int(state.get('fix_score') or 0),
        'at': now,
    }]
    state['trail'] = trails[-8:]


def _comment_markers(language: str) -> Tuple[str, ...]:
    lang = str(language or '').strip().lower()
    if lang in ('python', 'python3', 'py', 'py3', 'pandas', 'ruby', 'rb', 'elixir', 'bash', 'sh',
                'shell', 'zsh', 'perl', 'r'):
        return ('#',)
    if lang in ('sql', 'sqlite', 'mysql', 'mssql', 'ms sql server', 'postgresql', 'postgres',
                'oracle', 'oraclesql', 'plsql', 'lua', 'haskell'):
        return ('--',)
    if lang in ('erlang', 'erl'):
        return ('%',)
    if lang in ('racket', 'rkt', 'lisp', 'clojure'):
        return (';',)
    if lang in ('php',):
        return ('//', '#')
    return ('//',)


def _clean_fix_edit_line(text: Any, language: str) -> str:
    raw = str(text or '').replace('\u2018', "'").replace('\u2019', "'").replace('\u201c', '"').replace('\u201d', '"')
    raw = strip_long_dashes(raw)
    if '\n' in raw or '\r' in raw:
        raise ValueError('fix edit must be a single line')
    raw = raw.strip()
    if len(raw) > 240:
        raise ValueError('fix edit is too long')
    # Strip a trailing line comment outside simple quote handling; best effort only.
    out_chars: List[str] = []
    quote = ''
    i = 0
    markers = _comment_markers(language)
    while i < len(raw):
        ch = raw[i]
        if quote:
            out_chars.append(ch)
            if ch == '\\' and i + 1 < len(raw):
                out_chars.append(raw[i + 1]); i += 2; continue
            if ch == quote:
                quote = ''
            i += 1; continue
        if ch in ("'", '"', '`'):
            quote = ch; out_chars.append(ch); i += 1; continue
        if any(raw.startswith(marker, i) for marker in markers):
            break
        out_chars.append(ch); i += 1
    s = ''.join(out_chars).strip().rstrip(';').strip()
    return re.sub(r'[ \t]+', ' ', s)


_TOKEN_RE = re.compile(
    r"(?:'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`(?:\\.|[^`\\])*`|"
    r"===|!==|==|!=|<=|>=|=>|\*\*|//|&&|\|\||[A-Za-z_$][A-Za-z0-9_$]*|\d+(?:\.\d+)?|"
    r"[^\s])"
)


def fix_line_skeleton(text: Any, language: str = 'Python') -> str:
    line = _clean_fix_edit_line(text, language)
    parts: List[str] = []
    for tok in _TOKEN_RE.findall(line):
        if tok.startswith("'") or tok.startswith('"') or tok.startswith('`'):
            parts.append('STR')
        elif tok[0].isdigit():
            parts.append('N:' + tok)
        elif re.match(r'^[A-Za-z_$]', tok):
            low = tok.lower()
            parts.append(low if low in CODE_KEYWORDS else 'ID:' + tok)
        else:
            parts.append(tok)
    return ' '.join(parts)


def _fix_edit_reason(block: Dict[str, Any], state: Dict[str, Any], text: str) -> Tuple[Optional[bool], str, int, bool]:
    lang = str(block.get('language') or 'Python')
    skeleton = fix_line_skeleton(text, lang)
    if not text.strip() or skeleton == fix_line_skeleton('', lang):
        return False, 'wrong_fix', 0, False
    accepted = [a for a in (block.get('accepted_fixes') or []) if isinstance(a, dict)]
    if not accepted and block.get('fix') and '\n' not in str(block.get('fix')):
        accepted = [{'line': block.get('line') or 1, 'replacement': block.get('fix'), 'kind': 'minimal', 'say': ''}]
    for item in accepted:
        repl = str(item.get('replacement') or '')
        if not repl:
            continue
        if skeleton == fix_line_skeleton(repl, lang):
            kind = str(item.get('kind') or 'equivalent').lower()
            return True, ('exact' if kind == 'minimal' else 'equivalent'), 100, kind != 'minimal'
    lines = str(block.get('code') or '').split('\n')
    try:
        orig = lines[int(block.get('line')) - 1]
    except Exception:
        orig = ''
    if orig and skeleton == fix_line_skeleton(orig, lang):
        return False, 'wrong_fix', 0, False
    import difflib
    best = 0.0
    learner_toks = skeleton.split()
    for item in accepted:
        repl_toks = fix_line_skeleton(str(item.get('replacement') or ''), lang).split()
        if not learner_toks or not repl_toks:
            continue
        ratio = difflib.SequenceMatcher(None, learner_toks, repl_toks).ratio()
        if ratio > best:
            best = ratio
    if best >= 0.68:
        return False, 'partial', 50, False
    return None, 'unmatched', 0, False


def evaluate_code_review_v2(block: Any, prev: Any = None, action: str = 'check',
                            verdict_choice: Any = None, marked: Any = None,
                            explanation: Any = '', confidence: Any = '',
                            help: Any = None, fix_mode: Any = '', fix_choice: Any = None,
                            fix_input: Any = '', fix_explanation: Any = '',
                            now: Any = None) -> Dict[str, Any]:
    """Evaluate one v2 verification action and return the extended state dict.

    Actions: check (judge verdict + marked lines + reason), fix (choice/edit/say repair),
    reveal (judge or fix reveal). Locking is enforced by history_db from stage/status.
    """
    if not isinstance(block, dict) or block.get('type') != 'codereview' or not _is_v2_codereview(block):
        raise ValueError('invalid code review block')
    act = str(action or 'check').strip().lower()
    if act not in ('check', 'fix', 'reveal'):
        raise ValueError('action must be check, fix or reveal')
    now_s = _now_iso(now)
    state = _upgrade_v2_prev(block, prev, now_s)
    if not state.get('first_at'):
        state['first_at'] = now_s
    state['last_at'] = now_s
    code = str(block.get('code') or '')
    lines = code.split('\n') if code else []
    line_count = len(lines)
    task = str(block.get('task') or 'check')
    expected = str(block.get('verdict') or 'buggy')
    help_d = help if isinstance(help, dict) else {}
    if help_d.get('hint_used') is True:
        state['hinted'] = True
    try:
        rung = int(help_d.get('fix_hint_rung') or 0)
    except (TypeError, ValueError):
        rung = 0
    if rung > int(state.get('fix_hint_rung') or 0):
        state['fix_hint_rung'] = max(0, min(3, rung))
    conf = _norm_confidence(confidence)

    if act == 'reveal':
        if state.get('stage') == 'fix':
            state['fix_seen'] = True
            state['fix_pass'] = False
            state['fix_ok'] = False
            state['fix_reason'] = 'revealed'
            state['fix_score'] = 0
            state['stage'] = 'done'
            state['stage_reason'] = 'fix_revealed'
            _append_v2_trail(state, now_s)
            return state
        if state.get('stage') == 'done':
            raise ValueError('this review is already complete')
        # Judge reveal: preserve any submitted mark/reason for reflection, lock as revealed.
        vc = str(verdict_choice or '').strip().lower()
        if vc in ('sound', 'right', 'looks_right', 'looks right'):
            state['verdict_choice'] = 'sound'
        elif vc in ('buggy', 'bug', 'has_a_bug', 'has a bug', 'wrong'):
            state['verdict_choice'] = 'buggy'
        state['marked'] = _norm_marked_v2(marked, line_count)
        state['explanation'] = _clean_v2_explanation(explanation, 600)
        state['confidence'] = conf or state.get('confidence') or ''
        state['verdict_ok'] = None
        state['status'] = 'revealed'
        state['reason'] = 'revealed'
        state['stage'] = 'done'
        state['stage_reason'] = 'judge_revealed'
        _append_v2_trail(state, now_s)
        return state

    if act == 'fix':
        if task != 'fix' and not block.get('fix') and not block.get('fix_options'):
            raise ValueError('this review has no fix step')
        if state.get('stage') == 'judge':
            raise ValueError('judge the code before fixing it')
        if state.get('stage') == 'done':
            raise ValueError('this review is already complete')
        mode = str(fix_mode or '').strip().lower()
        if mode not in ('choice', 'edit', 'say'):
            raise ValueError('fix_mode must be choice, edit or say')
        state['fix_mode'] = mode
        state['fix_conf'] = conf or state.get('fix_conf') or ''
        state['fix_attempts'] = int(state.get('fix_attempts') or 0) + 1
        passed: Optional[bool] = False
        reason = 'wrong_fix'
        score = 0
        alt = False
        feedback = ''
        if mode == 'choice':
            cid = str(fix_choice or '').strip().upper()
            opts = [o for o in (block.get('fix_options') or []) if isinstance(o, dict)]
            chosen = next((o for o in opts if str(o.get('id') or '').upper() == cid), None)
            if chosen is None:
                raise ValueError('choose one of the repair options')
            state['fix_choice'] = cid
            state['fix_input'] = ''
            if chosen.get('correct') is True:
                passed, reason, score = True, 'exact', 100
            else:
                passed, reason, score = False, 'wrong_fix', 0
                feedback = str(chosen.get('why') or '')
        elif mode == 'edit':
            if fix_choice not in (None, ''):
                state['fix_choice'] = ''
            text = _clean_fix_edit_line(fix_input, str(block.get('language') or 'Python'))
            if not text:
                raise ValueError('type the corrected line')
            state['fix_input'] = text
            passed, reason, score, alt = _fix_edit_reason(block, state, text)
        else:  # say
            state['fix_choice'] = ''
            text = _clean_v2_explanation(fix_input, 1200)
            if not text:
                raise ValueError('say the fix in your own words')
            state['fix_input'] = text
            points = [str(p) for p in (block.get('fix_points') or []) if str(p).strip()]
            gate = explain_coverage(text, points)
            score = int(gate.get('score') or 0)
            if gate.get('pass'):
                passed, reason, alt = True, 'equivalent', True
            else:
                passed, reason = False, 'missing'
        state['fix_pass'] = passed
        state['fix_reason'] = reason
        state['fix_score'] = max(0, min(100, int(score)))
        state['fix_ok'] = passed is True
        state['alt_ok'] = bool(alt) if passed is True else False
        if passed is True:
            state['stage'] = 'done'
            why_text = _clean_v2_explanation(fix_explanation, 600)
            why_points = [str(p) for p in (block.get('fix_points') or []) if str(p).strip()]
            if why_text:
                wg = explain_coverage(why_text, why_points)
                state['fix_why_ok'] = bool(wg.get('pass'))
                state['fix_why_score'] = int(wg.get('score') or 0)
            else:
                state['fix_why_ok'] = False
                state['fix_why_score'] = 0
            state['stage_reason'] = '' if state.get('fix_why_ok') else 'fix_why_pending'
        else:
            state['stage'] = 'fix'
            state['stage_reason'] = 'fix_unmatched' if passed is None else ('fix_hint' if state.get('fix_hint_rung') else 'fix_retry')
        _append_v2_trail(state, now_s)
        return state

    # action == check (judge stage)
    if state.get('stage') != 'judge':
        raise ValueError('this review has moved past the verdict step')
    vc_raw = str(verdict_choice or '').strip().lower()
    if vc_raw in ('sound', 'right', 'looks_right', 'looks right'):
        choice = 'sound'
    elif vc_raw in ('buggy', 'bug', 'has_a_bug', 'has a bug'):
        choice = 'buggy'
    elif vc_raw in ('unsure', 'not_sure', 'not sure', ''):
        raise ValueError('choose Looks right or Has a bug before checking')
    else:
        raise ValueError('verdict_choice must be sound or buggy')
    marks = _norm_marked_v2(marked, line_count)
    text = _clean_v2_explanation(explanation, 600)
    gate = explain_coverage(text, block.get('key_points') or [])
    state['verdict_choice'] = choice
    state['marked'] = marks
    state['explanation'] = text
    state['explain_score'] = int(gate.get('score') or 0)
    state['explain_pass'] = bool(gate.get('pass'))
    state['confidence'] = conf or state.get('confidence') or ''
    state['attempts'] = int(state.get('attempts') or 0) + 1
    verdict_ok = choice == expected
    state['verdict_ok'] = bool(verdict_ok)
    markset = set(marks)
    if not verdict_ok:
        status, reason = 'wrong', ('false_alarm' if expected == 'sound' else 'wrong_verdict')
    elif expected == 'sound':
        if markset:
            status, reason = 'wrong', 'false_alarm'
        elif not gate.get('pass'):
            status, reason = 'wrong', 'missing_reason'
        else:
            status, reason = 'solved', 'exact'
    else:
        line = int(block.get('line') or 1)
        line_end = int(block.get('line_end') or line)
        correct = set(range(line, line_end + 1))
        if markset != correct:
            if markset < correct:
                status, reason = 'wrong', 'missing'
            elif markset > correct and correct.issubset(markset):
                status, reason = 'wrong', 'extra'
            elif markset & correct:
                status, reason = 'wrong', 'partial'
            else:
                status, reason = 'wrong', 'wrong'
        elif not gate.get('pass'):
            status, reason = 'wrong', 'missing_reason'
        else:
            status, reason = 'solved', 'exact'
    state['status'] = status
    state['reason'] = reason
    if status == 'solved':
        state['first_try'] = bool(state['attempts'] == 1 and not state.get('hinted'))
        if task == 'fix' or (expected == 'buggy' and (block.get('fix') or block.get('fix_options'))):
            state['stage'] = 'fix'
            state['stage_reason'] = 'fix_pending'
        else:
            state['stage'] = 'done'
            state['stage_reason'] = ''
    else:
        state['stage'] = 'judge'
        state['stage_reason'] = 'missing_reason' if reason == 'missing_reason' else ''
    _append_v2_trail(state, now_s)
    return state


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _normalize_cloze(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    raw_items = data.get('items')
    if not isinstance(raw_items, (list, tuple)) or not raw_items:
        return None, 'cloze needs a non-empty items array'
    items: List[Dict[str, Any]] = []
    for raw in raw_items[:6]:
        if not isinstance(raw, dict):
            continue
        raw_text = raw.get('text')
        if not isinstance(raw_text, str):
            continue
        text = _clean_str(raw_text, 340)
        if not text:
            continue
        if text.count('{{') != text.count('}}'):
            continue
        matches = list(re.finditer(r'\{\{([^{}]+)\}\}', text))
        if not matches or len(matches) > 4:
            continue
        # Reject nested/unbalanced brace soup like "A {{x{{y}}}} B" instead of leaving raw braces.
        leftover = re.sub(r'\{\{[^{}]+\}\}', '', text)
        if '{{' in leftover or '}}' in leftover:
            continue
        answers: List[List[str]] = []
        rebuilt_parts: List[str] = []
        last = 0
        ok = True
        for m in matches:
            variants = []
            for part in m.group(1).split('|'):
                v = re.sub(r'\s+', ' ', strip_long_dashes(part)).strip()
                if v and v not in variants:
                    variants.append(v[:80])
            if not variants:
                ok = False
                break
            answers.append(variants)
            rebuilt_parts.append(text[last:m.start()])
            rebuilt_parts.append('{{' + '|'.join(variants) + '}}')
            last = m.end()
        if not ok:
            continue
        rebuilt_parts.append(text[last:])
        rebuilt = ''.join(rebuilt_parts).strip()
        if len(rebuilt) > 360:
            continue
        items.append({'text': rebuilt, 'answers': answers})
    if not items:
        return None, 'cloze needs at least one item with 1 to 4 {{blank}} placeholders'
    block: Dict[str, Any] = {'type': 'cloze', 'items': items}
    title = _clean_str(data.get('title'), 90, required=False)
    if title:
        block['title'] = title
    explanation = _clean_str(data.get('explanation'), 400, required=False)
    if explanation:
        block['explanation'] = explanation
    return block, None


def _normalize_shortanswer(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    prompt = _clean_str(data.get('prompt'), 320)
    if not prompt:
        return None, 'shortanswer is missing a prompt'
    explanation = _clean_str(data.get('explanation'), 400)
    if not explanation:
        return None, 'shortanswer is missing an explanation'
    accepted: List[str] = []
    raw_accepted = data.get('accepted')
    if isinstance(raw_accepted, (list, tuple)):
        for raw in raw_accepted[:12]:
            if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
                continue
            val = re.sub(r'\s+', ' ', strip_long_dashes(str(raw))).strip()[:120]
            if val and val.casefold() not in [a.casefold() for a in accepted]:
                accepted.append(val)
    numeric = None
    raw_num = data.get('numeric')
    if isinstance(raw_num, dict) and _is_number(raw_num.get('value')):
        import math as _math
        value = float(raw_num.get('value'))
        if not _math.isnan(value) and not _math.isinf(value):
            spec: Dict[str, Any] = {'value': value}
            tol = raw_num.get('tolerance')
            if _is_number(tol):
                spec['tolerance'] = max(0.0, min(abs(float(tol)), 1e12))
            rel = raw_num.get('rel_tolerance', raw_num.get('relative_tolerance'))
            if _is_number(rel):
                spec['rel_tolerance'] = max(0.0, min(abs(float(rel)), 10.0))
            unit = _clean_str(raw_num.get('unit'), 30, required=False)
            if unit:
                spec['unit'] = unit
            numeric = spec
    algebra = _normalize_algebra(data.get('algebra'))
    if algebra is None and isinstance(data.get('answer'), dict):
        algebra = _normalize_algebra(data['answer'].get('algebra'))
    if not accepted and numeric is None and algebra is None:
        return None, 'shortanswer needs accepted answers, a numeric specification or an algebra specification'
    block: Dict[str, Any] = {'type': 'shortanswer', 'prompt': prompt, 'accepted': accepted, 'explanation': explanation}
    title = _clean_str(data.get('title'), 90, required=False)
    if title:
        block['title'] = title
    if data.get('case_sensitive') is True:
        block['case_sensitive'] = True
    if numeric is not None:
        block['numeric'] = numeric
    if algebra is not None:
        block['algebra'] = algebra
    hint = _clean_str(data.get('hint'), 200, required=False)
    if hint:
        block['hint'] = hint
    return block, None


def _normalize_algebra(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    raw_acc = raw.get('accepted')
    if isinstance(raw_acc, str):
        raw_acc = [raw_acc]
    if not isinstance(raw_acc, (list, tuple)):
        return None
    accepted: List[str] = []
    for item in raw_acc[:6]:
        if isinstance(item, bool) or not isinstance(item, (str, int, float)):
            continue
        val = re.sub(r'\s+', ' ', strip_long_dashes(str(item))).strip()[:120]
        if val and val.casefold() not in [a.casefold() for a in accepted]:
            accepted.append(val)
    if not accepted:
        return None
    raw_vars = raw.get('variables')
    if not isinstance(raw_vars, (list, tuple)):
        return None
    try:
        variables = stem_calc.validate_variables(list(raw_vars))
    except ValueError:
        return None
    return {'accepted': accepted, 'variables': variables}


def _normalize_numeric_check(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict) or not _is_number(raw.get('value')):
        return None
    value = float(raw.get('value'))
    if math.isnan(value) or math.isinf(value):
        return None
    spec: Dict[str, Any] = {'value': value}
    tol = raw.get('tolerance')
    if _is_number(tol):
        spec['tolerance'] = max(0.0, min(abs(float(tol)), 1e12))
    rel = raw.get('rel_tolerance', raw.get('relative_tolerance'))
    if _is_number(rel):
        spec['rel_tolerance'] = max(0.0, min(abs(float(rel)), 10.0))
    unit = _clean_str(raw.get('unit'), 30, required=False)
    if unit:
        spec['unit'] = unit
    return spec


def _normalize_step_check(raw: Any) -> Optional[Dict[str, Any]]:
    if raw is None:
        return None
    if isinstance(raw, str):
        val = re.sub(r'\s+', ' ', strip_long_dashes(raw)).strip()[:120]
        return {'accepted': [val]} if val else None
    if not isinstance(raw, dict):
        return None
    kind = str(raw.get('kind') or '').strip().lower()
    raw_alg = raw.get('algebra')
    if raw_alg is None and kind == 'algebra':
        raw_alg = raw
    if raw_alg is None and 'variables' in raw and 'accepted' in raw and kind not in ('accepted', 'text'):
        raw_alg = raw
    if raw_alg is not None:
        alg = _normalize_algebra(raw_alg)
        return {'algebra': alg} if alg else None
    raw_acc = raw.get('accepted')
    if raw_acc is None and 'text' in raw:
        raw_acc = raw.get('text')
    if raw_acc is not None:
        if isinstance(raw_acc, (str, int, float)) and not isinstance(raw_acc, bool):
            raw_acc = [raw_acc]
        if isinstance(raw_acc, (list, tuple)):
            accepted: List[str] = []
            for item in raw_acc[:6]:
                if isinstance(item, bool) or not isinstance(item, (str, int, float)):
                    continue
                val = re.sub(r'\s+', ' ', strip_long_dashes(str(item))).strip()[:120]
                if val and val.casefold() not in [a.casefold() for a in accepted]:
                    accepted.append(val)
            if accepted:
                out: Dict[str, Any] = {'accepted': accepted}
                if raw.get('case_sensitive') is True:
                    out['case_sensitive'] = True
                return out
    raw_num = raw.get('numeric')
    if raw_num is None and any(k in raw for k in ('value', 'tolerance', 'unit')):
        raw_num = raw
    if isinstance(raw_num, dict):
        spec = _normalize_numeric_check(raw_num)
        if spec is not None:
            return {'numeric': spec}
    return None


def _finite_number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(num) or abs(num) > 1e6:
        return None
    return num


def _parse_graph_range(raw: Any, default: Tuple[float, float]) -> Tuple[Optional[List[float]], Optional[str]]:
    if raw is None:
        return [float(default[0]), float(default[1])], None
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        return None, 'range must be two numbers'
    lo = _finite_number(raw[0])
    hi = _finite_number(raw[1])
    if lo is None or hi is None:
        return None, 'range values must be finite and within 1e6'
    if hi <= lo:
        return None, 'range must have a positive width'
    return [lo, hi], None


def _parse_graph_point(raw: Any, with_label: bool = False) -> Optional[Dict[str, Any]]:
    if isinstance(raw, dict):
        x = _finite_number(raw.get('x'))
        y = _finite_number(raw.get('y'))
        label = ''
        if with_label:
            label = _clean_str(raw.get('label'), 60, required=False) or ''
    elif isinstance(raw, (list, tuple)) and len(raw) == 2:
        x = _finite_number(raw[0])
        y = _finite_number(raw[1])
        label = ''
    else:
        return None
    if x is None or y is None:
        return None
    point: Dict[str, Any] = {'x': x, 'y': y}
    if with_label and label:
        point['label'] = label
    return point


def _normalize_graph(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    kind = str(data.get('kind') or '').strip().lower()
    if kind not in ('function', 'data', 'numberline'):
        return None, 'graph kind must be function, data or numberline'
    block: Dict[str, Any] = {'type': 'graph', 'kind': kind}
    title = _clean_str(data.get('title'), 90, required=False)
    if title:
        block['title'] = title
    if kind == 'numberline':
        lo = _finite_number(data.get('min'))
        hi = _finite_number(data.get('max'))
        if lo is None or hi is None:
            return None, 'numberline needs finite min and max within 1e6'
        if hi <= lo:
            return None, 'numberline max must be greater than min'
        raw_step = data.get('step', 1)
        step = _finite_number(raw_step)
        if step is None or step <= 0:
            return None, 'numberline step must be a positive finite number'
        marks: List[Dict[str, Any]] = []
        raw_marks = data.get('marks')
        if raw_marks is not None and not isinstance(raw_marks, (list, tuple)):
            return None, 'numberline marks must be an array'
        for raw in (raw_marks or [])[:30]:
            if isinstance(raw, dict):
                val = _finite_number(raw.get('value', raw.get('x')))
                label = _clean_str(raw.get('label'), 60, required=False) or ''
            else:
                val = _finite_number(raw)
                label = ''
            if val is None:
                continue
            mark: Dict[str, Any] = {'value': val}
            if label:
                mark['label'] = label
            marks.append(mark)
        block.update({'min': lo, 'max': hi, 'step': step, 'marks': marks})
        return block, None
    x_range, err = _parse_graph_range(data.get('x_range'), (-10.0, 10.0))
    if err or x_range is None:
        return None, err or 'invalid x_range'
    y_range, err = _parse_graph_range(data.get('y_range'), (-10.0, 10.0))
    if err or y_range is None:
        return None, err or 'invalid y_range'
    curves: List[Dict[str, Any]] = []
    raw_curves = data.get('curves')
    if raw_curves is not None and not isinstance(raw_curves, (list, tuple)):
        return None, 'graph curves must be an array'
    for raw in (raw_curves or [])[:3]:
        if not isinstance(raw, dict):
            continue
        label = _clean_str(raw.get('label'), 60, required=False) or ''
        if raw.get('expr') is not None:
            raw_expr = raw.get('expr')
            if not isinstance(raw_expr, str):
                continue
            expr = re.sub(r'\s+', ' ', strip_long_dashes(raw_expr)).strip()
            if not expr or len(expr) > 160:
                continue
            try:
                norm = stem_calc.normalize_symbolic(expr, ['x'])
            except Exception:
                continue
            valid = 0
            for i in range(32):
                xv = x_range[0] + (x_range[1] - x_range[0]) * (i / 31.0)
                try:
                    yv = float(stem_calc.evaluate_symbolic(norm, {'x': xv}))
                except Exception:
                    continue
                if math.isfinite(yv) and abs(yv) <= 1e12:
                    valid += 1
            if valid < 2:
                continue
            curve: Dict[str, Any] = {'expr': expr}
            if label:
                curve['label'] = label
            curves.append(curve)
        elif raw.get('points') is not None:
            raw_points = raw.get('points')
            if not isinstance(raw_points, (list, tuple)):
                continue
            pts = []
            for rp in raw_points[:200]:
                pt = _parse_graph_point(rp)
                if pt is not None:
                    pts.append(pt)
            if not pts:
                continue
            curve = {'points': pts}
            if label:
                curve['label'] = label
            curves.append(curve)
    points: List[Dict[str, Any]] = []
    raw_points = data.get('points')
    if raw_points is not None:
        if not isinstance(raw_points, (list, tuple)):
            return None, 'graph points must be an array'
        for rp in raw_points[:30]:
            pt = _parse_graph_point(rp, with_label=True)
            if pt is not None:
                points.append(pt)
    if kind == 'function' and not curves:
        return None, 'function graph needs at least one valid curve'
    if kind == 'data' and not curves and not points:
        return None, 'data graph needs points or curves'
    block['x_range'] = x_range
    block['y_range'] = y_range
    if curves:
        block['curves'] = curves
    if points:
        block['points'] = points
    for key, limit in (('x_label', 60), ('y_label', 60), ('caption', 200), ('description', 200)):
        val = _clean_str(data.get(key), limit, required=False)
        if val:
            block[key] = val
    return block, None


def _normalize_sql(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    raw_dataset = data.get('dataset')
    if not isinstance(raw_dataset, str):
        return None, 'sql is missing a dataset'
    dataset = raw_dataset.strip().lower()
    if dataset not in sql_playground.DATASETS:
        return None, 'sql dataset must be one of: ' + ', '.join(sql_playground.DATASETS)
    prompt = _clean_str(data.get('prompt'), 500)
    if not prompt:
        return None, 'sql is missing a prompt'
    explanation = _clean_str(data.get('explanation'), 600)
    if not explanation:
        return None, 'sql is missing an explanation'
    raw_ref = data.get('reference_sql')
    if not isinstance(raw_ref, str) or not raw_ref.strip():
        return None, 'sql is missing reference_sql'
    ref_sql = strip_long_dashes(raw_ref.replace('\r\n', '\n').replace('\r', '\n'))
    ref_sql = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', ref_sql).strip()
    if not ref_sql:
        return None, 'sql is missing reference_sql'
    if len(ref_sql) > sql_playground.MAX_SQL_CHARS:
        return None, 'sql reference_sql is too long (max %d characters)' % sql_playground.MAX_SQL_CHARS
    try:
        result = sql_playground.run_query(dataset, ref_sql, max_rows=201, timeout_ms=800)
    except Exception as exc:
        return None, 'sql reference query failed: ' + _short(exc)
    if not isinstance(result, dict) or not result.get('ok'):
        return None, 'sql reference query failed'
    if result.get('truncated') or int(result.get('row_count') or 0) > 200:
        return None, 'sql reference query must return at most 200 rows'
    float_tol_raw = data.get('float_tol', 1e-6)
    if isinstance(float_tol_raw, bool) or not isinstance(float_tol_raw, (int, float)):
        float_tol = 1e-6
    else:
        try:
            val = float(float_tol_raw)
            float_tol = max(0.0, min(val, 1e-3)) if math.isfinite(val) else 1e-6
        except (TypeError, ValueError, OverflowError):
            float_tol = 1e-6
    block: Dict[str, Any] = {
        'type': 'sql', 'dataset': dataset, 'prompt': prompt, 'explanation': explanation,
        'order_matters': data.get('order_matters') is True,
        'float_tol': float_tol,
        'check_columns': data.get('check_columns') is True,
    }
    title = _clean_str(data.get('title'), 90, required=False)
    if title:
        block['title'] = title
    hint = _clean_str(data.get('hint'), 240, required=False)
    if hint:
        block['hint'] = hint
    starter_raw = data.get('starter')
    if isinstance(starter_raw, str) and starter_raw.strip():
        starter = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', strip_long_dashes(starter_raw.replace('\r\n', '\n').replace('\r', '\n'))).strip()
        if starter:
            block['starter'] = starter[:4000]
    block['reference_sql'] = ref_sql
    return block, None


def split_sql_refs(blocks: Any) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """Split SQL blocks into public blocks and hidden reference specs keyed by str(index)."""
    public_blocks: List[Dict[str, Any]] = []
    refs: Dict[str, Dict[str, Any]] = {}
    if not isinstance(blocks, (list, tuple)):
        return public_blocks, refs
    for idx, block in enumerate(blocks):
        if isinstance(block, dict) and str(block.get('type') or '').strip().lower() == 'sql':
            pub = copy.deepcopy(block)
            ref_sql = pub.pop('reference_sql', None)
            raw_max = pub.pop('max_rows', 200)
            if isinstance(ref_sql, str):
                try:
                    max_rows = int(raw_max)
                except (TypeError, ValueError):
                    max_rows = 200
                if isinstance(raw_max, bool):
                    max_rows = 200
                max_rows = max(1, min(max_rows, 200))
                try:
                    ftol = float(block.get('float_tol', 1e-6))
                    if isinstance(block.get('float_tol'), bool) or not math.isfinite(ftol):
                        ftol = 1e-6
                except (TypeError, ValueError):
                    ftol = 1e-6
                refs[str(idx)] = {
                    'dataset': block.get('dataset'),
                    'reference_sql': ref_sql,
                    'order_matters': bool(block.get('order_matters')),
                    'float_tol': max(0.0, min(ftol, 1e-3)),
                    'check_columns': bool(block.get('check_columns')),
                    'max_rows': max_rows,
                }
            public_blocks.append(pub)
        else:
            public_blocks.append(copy.deepcopy(block))
    return public_blocks, refs


def _normalize_worked(data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    problem = _clean_str(data.get('problem'), 420)
    if not problem:
        return None, 'worked is missing a problem statement'
    raw_steps = data.get('steps')
    steps: List[Dict[str, Any]] = []
    if isinstance(raw_steps, (list, tuple)):
        for raw in raw_steps[:8]:
            if not isinstance(raw, dict):
                continue
            title = _clean_str(raw.get('title'), 90)
            if not title:
                continue
            step: Dict[str, Any] = {'title': title}
            detail = _clean_str(raw.get('detail'), 320, required=False)
            if detail:
                step['detail'] = detail
            expr = _clean_str(raw.get('expr'), 220, required=False)
            if expr:
                step['expr'] = expr
            check = _normalize_step_check(raw.get('check'))
            if check is not None:
                step['check'] = check
            steps.append(step)
    if len(steps) < 2:
        return None, 'worked needs at least 2 steps with a title'
    raw_answer = data.get('answer')
    if not isinstance(raw_answer, dict):
        return None, 'worked is missing an answer object'
    answer: Dict[str, Any] = {}
    if _is_number(raw_answer.get('value')):
        import math as _math
        value = float(raw_answer.get('value'))
        if _math.isnan(value) or _math.isinf(value):
            return None, 'worked answer value must be a finite number'
        answer['value'] = value
        tol = raw_answer.get('tolerance')
        if _is_number(tol):
            answer['tolerance'] = max(0.0, min(abs(float(tol)), 1e12))
        rel = raw_answer.get('rel_tolerance', raw_answer.get('relative_tolerance'))
        if _is_number(rel):
            answer['rel_tolerance'] = max(0.0, min(abs(float(rel)), 10.0))
        unit = _clean_str(raw_answer.get('unit'), 30, required=False)
        if unit:
            answer['unit'] = unit
    accepted: List[str] = []
    if isinstance(raw_answer.get('accepted'), (list, tuple)):
        for raw in raw_answer.get('accepted')[:8]:
            if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
                continue
            val = re.sub(r'\s+', ' ', strip_long_dashes(str(raw))).strip()[:120]
            if val and val.casefold() not in [a.casefold() for a in accepted]:
                accepted.append(val)
    if accepted:
        answer['accepted'] = accepted
    algebra = _normalize_algebra(raw_answer.get('algebra'))
    if algebra is None and isinstance(data.get('algebra'), dict):
        algebra = _normalize_algebra(data.get('algebra'))
    if algebra is not None:
        answer['algebra'] = algebra
    if 'value' not in answer and not accepted and algebra is None:
        return None, 'worked answer needs a numeric value, accepted answers or an algebra specification'
    block: Dict[str, Any] = {'type': 'worked', 'problem': problem, 'steps': steps, 'answer': answer}
    title = _clean_str(data.get('title'), 90, required=False)
    if title:
        block['title'] = title
    explanation = _clean_str(data.get('explanation'), 420, required=False)
    if explanation:
        block['explanation'] = explanation
    hints: List[str] = []
    raw_hints = data.get('hints')
    if isinstance(raw_hints, (list, tuple)):
        for raw in raw_hints[:4]:
            h = _clean_str(raw, 200, required=False)
            if h:
                hints.append(h)
    if hints:
        block['hints'] = hints
    return block, None


_STUDY_NORMALIZERS = {
    'flowchart': _normalize_flowchart,
    'mindmap': _normalize_mindmap,
    'timeline': _normalize_timeline,
    'compare': _normalize_compare,
    'terms': _normalize_terms,
    'steps': _normalize_steps,
    'flashcards': _normalize_flashcards,
    'codereview': _normalize_codereview,
    'cloze': _normalize_cloze,
    'shortanswer': _normalize_shortanswer,
    'worked': _normalize_worked,
    'graph': _normalize_graph,
    'sql': _normalize_sql,
    'mnemonic': _normalize_mnemonic,
}


def normalize_study_block(data: Any) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Validate one study block object; return (block, error)."""
    if not isinstance(data, dict):
        return None, 'study block is not an object'
    typ = str(data.get('type') or '').strip().lower()
    fn = _STUDY_NORMALIZERS.get(typ)
    if fn is None:
        return None, 'unknown study block type "%s"' % (typ[:30] or '?')
    return fn(data)


def normalize_study_payload(data: Any) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Validate the decoded STUDY payload ({"blocks": [...]} or a bare list).

    Returns (blocks, errors); at most MAX_STUDY_BLOCKS valid blocks are kept.
    """
    raw = data.get('blocks') if isinstance(data, dict) else data
    if not isinstance(raw, (list, tuple)) or not raw:
        return [], ['study block rejected: JSON must contain a non-empty blocks array']
    blocks: List[Dict[str, Any]] = []
    errors: List[str] = []
    for idx, item in enumerate(raw):
        if len(blocks) >= MAX_STUDY_BLOCKS:
            errors.append('extra study block ignored (only %d allowed)' % MAX_STUDY_BLOCKS)
            break
        block, error = normalize_study_block(item)
        if block is None:
            errors.append('study block %d rejected: %s' % (idx + 1, error))
        else:
            blocks.append(block)
    return blocks, errors


def validate_diagram(body: str) -> Tuple[Optional[str], Optional[str]]:
    """Validate one diagram block body; return (safe_svg, error).

    The SVG must be well-formed XML with an <svg> root and a numeric viewBox.
    Active content (scripts, foreignObject, event handlers, style sheets,
    animations) and any external/non-fragment URL or resource reference is
    rejected.  The validated source is returned unchanged (apart from outer
    whitespace / code fences).
    """
    svg = _strip_code_fence(body)
    if not svg:
        return None, 'empty diagram block'
    if len(svg) > MAX_DIAGRAM_CHARS:
        return None, 'SVG is too large (%d chars)' % len(svg)
    if re.search(r'<!\s*(?:DOCTYPE|ENTITY)\b', svg, re.IGNORECASE):
        return None, 'DOCTYPE/ENTITY declarations are not allowed'
    if '<?' in svg:
        return None, 'processing instructions are not allowed'
    if not re.match(r'<svg(?=[\s/>])', svg, re.IGNORECASE):
        return None, 'SVG must start with <svg'
    if not re.search(r'</svg\s*>\s*$', svg, re.IGNORECASE):
        return None, 'SVG must end with </svg>'
    try:
        root = ET.fromstring(svg)
    except ET.ParseError as exc:
        return None, 'SVG is not well-formed XML: ' + _short(exc)
    if _local_name(root.tag).lower() != 'svg':
        return None, 'root element must be <svg>'
    view_box = root.attrib.get('viewBox')
    if not view_box:
        return None, 'SVG is missing a viewBox'
    nums = [p for p in re.split(r'[\s,]+', view_box.strip()) if p]
    if len(nums) != 4:
        return None, 'viewBox must contain 4 numbers'
    try:
        values = [float(n) for n in nums]
    except ValueError:
        return None, 'viewBox must be numeric'
    if not all(math.isfinite(v) for v in values) or values[2] <= 0 or values[3] <= 0:
        return None, 'viewBox width and height must be positive'
    elements = list(root.iter())
    if len(elements) > MAX_DIAGRAM_ELEMENTS:
        return None, 'SVG has too many elements (%d)' % len(elements)
    for el in elements:
        tag = _local_name(el.tag).lower()
        if tag in _FORBIDDEN_SVG_TAGS:
            return None, 'forbidden SVG element <%s>' % tag
        for attr, value in el.attrib.items():
            name = _local_name(attr).lower()
            val = str(value)
            compact = re.sub(r'[\s\x00-\x1f]+', '', val).lower()
            if name.startswith('on'):
                return None, 'event handler attribute not allowed (%s)' % name
            if name in ('srcdoc', 'srcset', 'formaction', 'action'):
                return None, 'attribute %s is not allowed in SVG' % name
            if 'javascript:' in compact or 'vbscript:' in compact:
                return None, 'script URL not allowed in SVG'
            if name == 'style':
                if '\\' in val:
                    return None, 'CSS escapes are not allowed in style attributes'
                if '@import' in compact or 'expression(' in compact or 'behavior:' in compact:
                    return None, 'unsafe CSS is not allowed in SVG'
            if name in ('href', 'src'):
                url = val.strip()
                if not (url.startswith('#') and len(url) > 1):
                    return None, 'only internal #fragment %s references are allowed' % name
            for match in _CSS_URL_RE.finditer(val):
                target = match.group('url').strip()
                if not (target.startswith('#') and len(target) > 1):
                    return None, 'external url() references are not allowed in SVG'
    return svg, None


def _next_open_start(text: str, start: int) -> int:
    match = _OPEN_RE.search(text, start)
    return match.start() if match else len(text)


def _parse_quiz_at(text: str, body_start: int) -> Tuple[Optional[Dict[str, Any]], int, List[str]]:
    """Parse a quiz block whose opening marker ends at body_start.

    Returns (quiz_or_None, index_after_block, issues).  The JSON object is
    decoded with JSONDecoder.raw_decode so braces or marker-like text inside
    JSON strings cannot truncate the object.  If no JSON can be decoded, the
    whole tail up to the next block (or end of reply) is consumed so raw JSON
    and marker text can never leak into the spoken text.
    """
    issues: List[str] = []
    limit = _next_open_start(text, body_start)
    i = body_start
    while i < limit and text[i].isspace():
        i += 1
    if i < limit and text[i] != '{':
        i = text.find('{', i, limit)
    if i == -1 or i >= limit:
        issues.append('quiz block rejected: no JSON object found')
        return None, limit, issues
    try:
        data, json_end = json.JSONDecoder().raw_decode(text, i)
    except Exception as exc:
        issues.append('quiz block rejected: invalid JSON (%s)' % _short(exc))
        return None, limit, issues
    after_limit = _next_open_start(text, json_end)
    close = _CLOSE_RE['QUIZ'].search(text, json_end, after_limit)
    if close is not None:
        end = close.end()
    else:
        end = json_end
        issues.append('quiz block missing closing marker (recovered)')
    quiz, error = normalize_quiz(data)
    if quiz is None:
        issues.append('quiz block rejected: ' + error)
        return None, end, issues
    return quiz, end, issues


def _parse_diagram_at(text: str, body_start: int) -> Tuple[Optional[str], int, List[str]]:
    """Parse a diagram block whose opening marker ends at body_start."""
    issues: List[str] = []
    limit = _next_open_start(text, body_start)
    close = _CLOSE_RE['DIAGRAM'].search(text, body_start, limit)
    if close is not None:
        body = text[body_start:close.start()]
        end = close.end()
        closed = True
    else:
        body = text[body_start:limit]
        end = limit
        closed = False
    svg, error = validate_diagram(body)
    if svg is None:
        issues.append('diagram block rejected: ' + error)
        # Consume through the next block (or the end) so a half-valid SVG
        # cannot leak into the spoken text.
        return None, limit, issues
    if not closed:
        issues.append('diagram block missing closing marker (recovered)')
    return svg, end, issues


def _parse_study_at(text: str, body_start: int) -> Tuple[List[Dict[str, Any]], int, List[str]]:
    """Parse one STUDY block whose opening marker ends at body_start.

    The payload is a JSON object {"blocks": [...]} or a bare array. raw_decode
    keeps marker-like text inside JSON strings from truncating the payload. If
    the JSON cannot be decoded, the whole region up to the next block (or end
    of reply) is consumed so raw JSON can never leak into the spoken text.
    """
    issues: List[str] = []
    limit = _next_open_start(text, body_start)
    i = body_start
    while i < limit and text[i].isspace():
        i += 1
    if i < limit and text[i] not in '{[':
        candidates = [p for p in (text.find('{', i, limit), text.find('[', i, limit)) if p != -1]
        i = min(candidates) if candidates else -1
    if i == -1 or i >= limit:
        issues.append('study block rejected: no JSON found')
        close_m = _CLOSE_RE['STUDY'].search(text, body_start, limit)
        return [], (close_m.end() if close_m is not None else limit), issues
    try:
        data, json_end = json.JSONDecoder().raw_decode(text, i)
    except Exception as exc:
        issues.append('study block rejected: invalid JSON (%s)' % _short(exc))
        close_m = _CLOSE_RE['STUDY'].search(text, body_start, limit)
        return [], (close_m.end() if close_m is not None else limit), issues
    after_limit = _next_open_start(text, json_end)
    close = _CLOSE_RE['STUDY'].search(text, json_end, after_limit)
    if close is not None:
        end = close.end()
    else:
        end = json_end
        # Swallow a closing code fence that wrapped the JSON so it cannot leak as text.
        fence = re.match(r'\s*\x60\x60\x60[A-Za-z0-9_+.-]*\s*', text[json_end:limit])
        if fence:
            end = json_end + fence.end()
        issues.append('study block missing closing marker (recovered)')
    if json_end - i > MAX_STUDY_CHARS:
        issues.append('study block rejected: JSON is too large (%d chars)' % (json_end - i))
        return [], (close.end() if close is not None else limit), issues
    blocks, errors = normalize_study_payload(data)
    issues.extend(errors)
    return blocks, end, issues


def _parse_followup_at(text: str, body_start: int) -> Tuple[List[str], int, List[str]]:
    """Parse one FOLLOWUP block whose opening marker ends at body_start.

    The payload is a JSON object {"questions": [...]} or a bare array. Invalid
    JSON consumes the whole region to the next block or end of reply so raw JSON
    and markers never leak into the spoken text.
    """
    issues: List[str] = []
    limit = _next_open_start(text, body_start)
    i = body_start
    while i < limit and text[i].isspace():
        i += 1
    if i < limit and text[i] not in '{[':
        candidates = [p for p in (text.find('{', i, limit), text.find('[', i, limit)) if p != -1]
        i = min(candidates) if candidates else -1
    if i == -1 or i >= limit:
        issues.append('followup block rejected: no JSON found')
        close_m = _CLOSE_RE['FOLLOWUP'].search(text, body_start, limit)
        return [], (close_m.end() if close_m is not None else limit), issues
    try:
        data, json_end = json.JSONDecoder().raw_decode(text, i)
    except Exception as exc:
        issues.append('followup block rejected: invalid JSON (%s)' % _short(exc))
        close_m = _CLOSE_RE['FOLLOWUP'].search(text, body_start, limit)
        return [], (close_m.end() if close_m is not None else limit), issues
    after_limit = _next_open_start(text, json_end)
    close = _CLOSE_RE['FOLLOWUP'].search(text, json_end, after_limit)
    if close is not None:
        end = close.end()
    else:
        end = json_end
        fence = re.match(r'\s*\x60\x60\x60[A-Za-z0-9_+.-]*\s*', text[json_end:limit])
        if fence:
            end = json_end + fence.end()
        issues.append('followup block missing closing marker (recovered)')
    if json_end - i > MAX_FOLLOWUP_JSON_CHARS:
        issues.append('followup block rejected: JSON is too large (%d chars)' % (json_end - i))
        return [], (close.end() if close is not None else limit), issues
    questions, error = normalize_followups(data)
    if error:
        issues.append('followup block ignored: ' + error)
        return [], end, issues
    return questions, end, issues


def _parse_path_at(text: str, body_start: int) -> Tuple[Optional[Dict[str, Any]], int, List[str]]:
    """Parse one PATH block whose opening marker ends at body_start.

    Invalid JSON consumes the region to the next block marker or end of reply so
    roadmap metadata never leaks into spoken text or streaming previews.
    """
    issues: List[str] = []
    limit = _next_open_start(text, body_start)
    i = body_start
    while i < limit and text[i].isspace():
        i += 1
    if i < limit and text[i] != '{':
        brace = text.find('{', i, limit)
        i = brace
    if i == -1 or i >= limit:
        issues.append('path block rejected: no JSON object found')
        close_m = _CLOSE_RE['PATH'].search(text, body_start, limit)
        return None, (close_m.end() if close_m is not None else limit), issues
    try:
        data, json_end = json.JSONDecoder().raw_decode(text, i)
    except Exception as exc:
        issues.append('path block rejected: invalid JSON (%s)' % _short(exc))
        close_m = _CLOSE_RE['PATH'].search(text, body_start, limit)
        return None, (close_m.end() if close_m is not None else limit), issues
    after_limit = _next_open_start(text, json_end)
    close = _CLOSE_RE['PATH'].search(text, json_end, after_limit)
    if close is not None:
        end = close.end()
    else:
        end = json_end
        fence = re.match(r'\s*\x60\x60\x60[A-Za-z0-9_+.-]*\s*', text[json_end:limit])
        if fence:
            end = json_end + fence.end()
        issues.append('path block missing closing marker (recovered)')
    if json_end - i > MAX_PATH_JSON_CHARS:
        issues.append('path block rejected: JSON is too large (%d chars)' % (json_end - i))
        return None, (close.end() if close is not None else limit), issues
    norm, error = keep_learning.normalize_path_block(data)
    if error:
        issues.append('path block ignored: ' + error)
        return None, end, issues
    return norm, end, issues


def _parse_lesson_at(text: str, body_start: int) -> Tuple[Optional[Dict[str, Any]], int, List[str]]:
    """Parse one LESSON block whose opening marker ends at body_start.

    Invalid JSON consumes the region to the next block marker or end of reply so
    lesson metadata never leaks into spoken text or streaming previews.
    """
    issues: List[str] = []
    limit = _next_open_start(text, body_start)
    i = body_start
    while i < limit and text[i].isspace():
        i += 1
    if i < limit and text[i] != '{':
        brace = text.find('{', i, limit)
        i = brace
    if i == -1 or i >= limit:
        issues.append('lesson block rejected: no JSON object found')
        close_m = _CLOSE_RE['LESSON'].search(text, body_start, limit)
        return None, (close_m.end() if close_m is not None else limit), issues
    try:
        data, json_end = json.JSONDecoder().raw_decode(text, i)
    except Exception as exc:
        issues.append('lesson block rejected: invalid JSON (%s)' % _short(exc))
        close_m = _CLOSE_RE['LESSON'].search(text, body_start, limit)
        return None, (close_m.end() if close_m is not None else limit), issues
    after_limit = _next_open_start(text, json_end)
    close = _CLOSE_RE['LESSON'].search(text, json_end, after_limit)
    if close is not None:
        end = close.end()
    else:
        end = json_end
        fence = re.match(r'\s*\x60\x60\x60[A-Za-z0-9_+.-]*\s*', text[json_end:limit])
        if fence:
            end = json_end + fence.end()
        issues.append('lesson block missing closing marker (recovered)')
    if json_end - i > MAX_LESSON_JSON_CHARS:
        issues.append('lesson block rejected: JSON is too large (%d chars)' % (json_end - i))
        return None, (close.end() if close is not None else limit), issues
    norm, error = chat_learning.normalize_lesson_block(data)
    if error:
        issues.append('lesson block ignored: ' + error)
        return None, end, issues
    return norm, end, issues


def _tidy_text(text: str) -> str:
    text = _EMPTY_FENCE_RE.sub('', text)
    text = '\n'.join(line.rstrip() for line in text.split('\n'))
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def parse_blocks_with_issues(raw_text: str) -> Tuple[Dict[str, Any], List[str]]:
    """Parse raw model output into (result, issues).

    result is {'text': clean_text, 'quiz': dict | None, 'diagram': str | None,
    'blocks': list} plus 'followups': list when a FOLLOWUP block was present.
    blocks holds up to MAX_STUDY_BLOCKS validated study blocks
    (flowchart, mindmap, timeline, compare, terms, steps, flashcards, codereview), merged in
    order across any STUDY blocks in the reply. At most the first valid quiz,
    the first valid diagram and the first three valid study blocks are kept.
    All block markup (including stray or unclosed markers and malformed block
    bodies) is stripped from clean_text. issues is a list of short diagnostics.
    """
    empty = {'text': '', 'quiz': None, 'diagram': None, 'blocks': []}
    if not isinstance(raw_text, str):
        return empty, ['reply was not a string']
    text = raw_text.replace('\r\n', '\n').replace('\r', '\n')
    issues: List[str] = []
    quiz: Optional[Dict[str, Any]] = None
    diagram: Optional[str] = None
    blocks: List[Dict[str, Any]] = []
    followups: List[str] = []
    saw_followup = False
    path_block: Optional[Dict[str, Any]] = None
    saw_path = False
    lesson_block: Optional[Dict[str, Any]] = None
    saw_lesson = False
    pieces: List[str] = []
    pos = 0
    while True:
        match = _OPEN_RE.search(text, pos)
        if match is None:
            pieces.append(text[pos:])
            break
        pieces.append(text[pos:match.start()])
        tag = match.group(1).upper()
        if tag == 'QUIZ':
            parsed_quiz, end, sub_issues = _parse_quiz_at(text, match.end())
            issues.extend(sub_issues)
            if parsed_quiz is not None:
                if quiz is None:
                    quiz = parsed_quiz
                else:
                    issues.append('extra quiz block ignored (only one allowed)')
        elif tag == 'DIAGRAM':
            parsed_svg, end, sub_issues = _parse_diagram_at(text, match.end())
            issues.extend(sub_issues)
            if parsed_svg is not None:
                if diagram is None:
                    diagram = parsed_svg
                else:
                    issues.append('extra diagram block ignored (only one allowed)')
        elif tag == 'FOLLOWUP':
            parsed_followups, end, sub_issues = _parse_followup_at(text, match.end())
            issues.extend(sub_issues)
            if parsed_followups:
                if not saw_followup:
                    followups = parsed_followups
                else:
                    issues.append('extra followup block ignored (only one allowed)')
            saw_followup = True
        elif tag == 'PATH':
            parsed_path, end, sub_issues = _parse_path_at(text, match.end())
            issues.extend(sub_issues)
            if parsed_path is not None:
                if path_block is None:
                    path_block = parsed_path
                else:
                    issues.append('extra path block ignored (only one allowed)')
            saw_path = True
        elif tag == 'LESSON':
            parsed_lesson, end, sub_issues = _parse_lesson_at(text, match.end())
            issues.extend(sub_issues)
            if parsed_lesson is not None:
                if lesson_block is None:
                    lesson_block = parsed_lesson
                else:
                    issues.append('extra lesson block ignored (only one allowed)')
            saw_lesson = True
        else:
            parsed_blocks, end, sub_issues = _parse_study_at(text, match.end())
            issues.extend(sub_issues)
            for block in parsed_blocks:
                if len(blocks) < MAX_STUDY_BLOCKS:
                    blocks.append(block)
                else:
                    issues.append('extra study block ignored (only %d allowed)' % MAX_STUDY_BLOCKS)
                    break
        if end <= match.start():
            end = match.end()  # defensive: always make progress
        pos = end

    clean = ''.join(pieces)
    stray_markers = len(_ANY_MARKER_RE.findall(clean))
    if stray_markers:
        issues.append('%d stray block marker(s) removed' % stray_markers)
        clean = _ANY_MARKER_RE.sub('', clean)
    loose_marker = re.search(r'\[\[\s*/?\s*(QUIZ|DIAGRAM|STUDY|FOLLOWUP|PATH|LESSON)\s*\](?!\])', clean, re.IGNORECASE)
    if loose_marker:
        # A truncated marker like [[QUIZ] carries raw JSON after it; never let marker or
        # its malformed payload reach speech/display.
        issues.append('malformed %s block marker removed' % loose_marker.group(1).upper())
        clean = clean[:loose_marker.start()]
    dangling_marker = re.search(r'\[\[\s*/?\s*[A-Za-z]{0,12}\s*\]?$', clean)
    if dangling_marker:
        issues.append('incomplete block marker removed')
        clean = clean[:dangling_marker.start()]
    clean = _tidy_text(clean)
    result = {'text': clean, 'quiz': quiz, 'diagram': diagram, 'blocks': blocks}
    if saw_followup:
        result['followups'] = followups
    if saw_path and path_block is not None:
        result['learning_path'] = path_block
    if saw_lesson:
        result['lesson'] = lesson_block
    return result, issues


def parse_blocks(raw_text: str) -> Dict[str, Any]:
    """Return clean text, quiz, diagram, study blocks and optional followups."""
    result, _issues = parse_blocks_with_issues(raw_text)
    return result


def history_content(text: str, quiz: Optional[Dict[str, Any]] = None,
                    diagram: Optional[str] = None,
                    blocks: Optional[List[Dict[str, Any]]] = None) -> str:
    """Build the assistant history entry so Zivo remembers what she asked.

    Stores the clean spoken text plus validated blocks in canonical wire
    format.  A later turn can then refer back to the exact quiz question,
    options and correct answer, or to the study blocks shown, while malformed
    model output is never stored.
    """
    parts = [(text or '').strip()]
    clean_blocks: List[Dict[str, Any]] = []
    for block in (blocks or []):
        if len(clean_blocks) >= MAX_STUDY_BLOCKS:
            break
        valid, _error = normalize_study_block(block)
        if valid is not None:
            clean_blocks.append(valid)
    if clean_blocks:
        payload = json.dumps({'blocks': clean_blocks}, ensure_ascii=False, separators=(',', ':'))
        parts.append(STUDY_OPEN + '\n' + payload + '\n' + STUDY_CLOSE)
    if quiz is not None:
        payload = json.dumps(quiz, ensure_ascii=False, separators=(',', ':'))
        parts.append(QUIZ_OPEN + '\n' + payload + '\n' + QUIZ_CLOSE)
    if diagram is not None:
        parts.append(DIAGRAM_OPEN + '\n' + diagram.strip() + '\n' + DIAGRAM_CLOSE)
    return '\n\n'.join(part for part in parts if part)


_BLOCK_INSTRUCTIONS = r'''VISUAL-FIRST LEARNING BLOCKS (visual and study blocks carry the main explanation while prose stays a very short caption; at most one STUDY block with up to three study aids, one QUIZ, one DIAGRAM and one FOLLOWUP per reply)

DIAGRAMS ARE A NORMAL OUTPUT: before you answer, ask silently whether one picture would make this idea easier to understand. If yes, include a DIAGRAM block in the same reply on your own judgment, even when the learner never asked for a diagram. A DIAGRAM is a first-class answer for how something works, parts and structures, cycles, processes, cause and effect, spatial layouts, comparisons, graphs and before/after states. Do not reserve DIAGRAM for rare cases and do not replace a helpful picture with text alone.

Always write the short spoken caption BEFORE the first block marker, even when a diagram or study block is the main explanation: stream the caption first, then append the visual learning blocks that make the idea visible at the very end of your reply, each marker on its own line, using exactly these formats. Never start a reply with a block marker.

[[STUDY]]
{"blocks":[{"type":"timeline","title":"Three key dates","events":[{"when":"15 Aug 1947","title":"Independence","detail":"India becomes independent."},{"when":"26 Jan 1950","title":"Constitution comes into force","detail":"The Constitution of India takes effect."}]}]}
[[/STUDY]]

[[QUIZ]]
{"question":"...","options":["...","...","...","..."],"answer":2,"explanation":"..."}
[[/QUIZ]]

[[FOLLOWUP]]
{"questions":["How does the light reaction make energy?","If one chloroplast captures light this way, what would a whole forest look like at a larger scale?","How is photosynthesis linked to respiration?"]}
[[/FOLLOWUP]]

[[DIAGRAM]]
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 300" role="img" aria-label="An open lattice makes ice less dense than water, so ice floats" font-family="-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"><title>Why ice floats</title><desc>An open hydrogen-bond lattice makes ice less dense than water.</desc><defs><marker id="ice-arrow" viewBox="0 0 12 12" refX="9.5" refY="6" markerWidth="12" markerHeight="12" markerUnits="userSpaceOnUse" orient="auto"><path d="M2.5 2 L9.5 6 L2.5 10" fill="none" stroke="#2456e6" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></marker></defs><rect x="24" y="92" width="120" height="132" rx="18" fill="#f8fafc" stroke="#dbe3ee" stroke-width="2"/><rect x="180" y="92" width="120" height="132" rx="18" fill="#f8fafc" stroke="#dbe3ee" stroke-width="2"/><rect x="336" y="92" width="120" height="132" rx="18" fill="#e9f0ff" stroke="#bfd2ff" stroke-width="2"/><text x="24" y="44" font-size="28" font-weight="700" fill="#0f172a">Why ice floats</text><text x="84" y="166" text-anchor="middle" font-size="21" font-weight="600" fill="#0f172a">Open</text><text x="84" y="192" text-anchor="middle" font-size="21" font-weight="600" fill="#0f172a">lattice</text><text x="240" y="166" text-anchor="middle" font-size="21" font-weight="600" fill="#0f172a">Lower</text><text x="240" y="192" text-anchor="middle" font-size="21" font-weight="600" fill="#0f172a">density</text><text x="396" y="166" text-anchor="middle" font-size="22" font-weight="700" fill="#1e40af">Ice</text><text x="396" y="192" text-anchor="middle" font-size="22" font-weight="700" fill="#1e40af">floats</text><line x1="148" y1="158" x2="177" y2="158" stroke="#2456e6" stroke-width="2.5" stroke-linecap="round" marker-end="url(#ice-arrow)"/><line x1="304" y1="158" x2="333" y2="158" stroke="#2456e6" stroke-width="2.5" stroke-linecap="round" marker-end="url(#ice-arrow)"/></svg>
[[/DIAGRAM]]

STUDY BLOCKS (up to 3 per reply, all inside one [[STUDY]] block, ordered the way the learner should study them): pick the format that fits the content so the learner understands faster and remembers longer. Use plain text strings only: no markdown, no HTML, no em or en dashes. Keep labels to 2-6 words and details to one short sentence. Valid shapes:
- flowchart: processes, algorithms, cause and effect, decisions. {"type":"flowchart","title":"...","nodes":[{"id":"a","label":"...","detail":"...","kind":"start|step|decision|end"}],"edges":[{"from":"a","to":"b","label":"Yes"}]} Use 2-10 nodes with short unique ids; kind defaults to step; use decision only for real branch points; label branch edges briefly; every edge must join valid node ids.
- mindmap: topic overviews and how the parts connect. {"type":"mindmap","title":"...","center":"Main idea","branches":[{"label":"Branch","items":["short point","short point"]}]} Use 1-6 branches and up to 4 short items per branch.
- timeline: dates, historical sequences and stages. {"type":"timeline","title":"...","events":[{"when":"15 Aug 1947","title":"Independence","detail":"..."}]} Use 2-8 events in order; "when" is a very short date or stage label.
- compare: two to four things that are easily confused. {"type":"compare","title":"...","columns":["Mitosis","Meiosis"],"rows":[{"label":"Purpose","cells":["...","..."]}]} Use 2-4 columns and 1-6 rows; every row needs exactly one cell per column.
- terms: key vocabulary. {"type":"terms","title":"...","items":[{"term":"...","meaning":"...","example":"..."}]} Use 1-8 items; "example" is optional.
- steps: an ordered method or procedure. {"type":"steps","title":"...","steps":[{"title":"...","detail":"...","tip":"..."}]} Use 1-8 steps; "detail" and "tip" are optional.
- flashcards: facts the learner must recall from memory. {"type":"flashcards","title":"...","cards":[{"front":"Question or cue","back":"Short answer"}]} Use 2-8 cards, one fact per card, with fronts that ask for one specific answer.
- mnemonic: remembering any number (phone number, PIN, date, constant digits, exam value) with the learner's 00-99 peg table. {"type":"mnemonic","title":"...","number":"480129","chunk_size":4,"chunks":[{"digits":"4801","scene":"david gutta (Disk jockey) with Orphan Annie (playing with doll)","pairs":[{"slot":"48","initials":"DG","character":"david gutta","action":"Disk jockey"},{"slot":"01","initials":"OA","character":"Orphan Annie","action":"playing with doll"}]}],"story":"Picture david gutta (Disk jockey) with Orphan Annie (playing with doll)."} Call the encode_number tool first to get the learner's exact pegs and chunks, then copy its chunks verbatim; never invent peg characters or actions. Keep "number" as a digit string so leading zeros survive. "chunk_size" is 2, 4, 6 or 8. Each chunk has its digit span, its ordered pairs (slot, initials, character, action) and a short scene; "story" links the chunk scenes in order into one memorable story. Never reveal hidden peg answers in the caption or read the full story aloud unless the learner asks.
- codereview (v2): verify AI-written code. Use one when the learner asks whether a snippet is right or wrong, asks to check/fix code, wants code practice in any supported language, or asks for another code check. Prefer check for right/wrong verification and task "fix" when the learner wants a repair exercise. Do not assume every snippet has exactly one real bug: sound cards are first-class and a buggy card has one primary root-cause bug. Use neutral prompts and titles that state what the code should do; never write "find the bug", "spot the bug", "buggy line" or hint the verdict in the prompt, title, comments or spoken reply. Shape: {"type":"codereview","v":2,"task":"check|fix","language":"Python","difficulty":"intro|core|stretch","prompt":"Does this function return the last item? If not, mark the line that must change and explain why.","code":"def last_item(items):\n    return items[len(items)]","verdict":"buggy|sound","line":2,"line_end":2,"explanation":"Why it breaks or why it is sound.","key_points":["2 to 4 short ideas the learner reason must mention"],"hint":"Nudge without revealing the line or fix.","fix":"return items[len(items) - 1]","bug_family":"boundary","checks":[{"input":"[1, 2, 3]","expected":"3"}]}. Sound cards use "verdict":"sound" and omit line, line_end, fix, fix_options and accepted_fixes. Buggy cards use "verdict":"buggy" with line/line_end, explanation, optional hint, and optional fix. For task "fix" the card is always buggy, code is at most 8/12/16 lines for intro/core/stretch, and it also includes "fix_options" (3-4 options with unique ids A-D, each {"id","line","replacement","say","correct","why"} with exactly one correct), "accepted_fixes" (1-3 valid one-line repairs including the canonical minimal fix), "fix_points" (1-3 reasons the fix works) and optional "fix_hints" (up to 3 nudges). Keep code 1-20 lines and 2400 chars maximum, no package or import boilerplate unless required for that language, no answer in comments, no dashes. "language" must be the requested supported language name using LeetCode labels (for example Python, Python3, JavaScript, C++, Java, Go, Rust, TypeScript, C#, Bash, MySQL, PostgreSQL, Pandas or SQL); write real idiomatic syntax for that exact language. "bug_family" is one of boundary, null_type, control_logic, data_state, runtime_env, numeric_text, api_contract, security, review_only, none. Never reveal the buggy line, line numbers, explanation, key points, checks, fix or answers in the spoken caption or other blocks; never read code aloud unless the learner explicitly asks. For task fix the options may show the buggy line only after the verdict step, and the server hides answers until attempts.

- cloze: fill-in-the-blank recall for definitions, formulas, dates or code keywords. {"type":"cloze","title":"...","items":[{"text":"The capital of France is {{Paris}} and the river is the {{Seine}}.","answers":[["Paris"],["Seine"]]}]} Use 1-6 items and 1-4 blanks per item written as {{answer}} or {{answer|alternative}} inside the text; keep each item short and unambiguous.
- shortanswer: typed recall for one exact word, number or short phrase. {"type":"shortanswer","title":"...","prompt":"How many states are in India?","accepted":["28","twenty-eight"],"numeric":{"value":28,"tolerance":0.01,"unit":"states"},"explanation":"India has 28 states."} Use 1-12 accepted spellings; include a numeric object with value, optional tolerance and unit for number answers, or leave it out for word answers; case_sensitive is optional and defaults to false; explanation is required; optional hint.
- worked: a step-by-step worked solution with a final answer check for math, physics, chemistry or unit conversions. {"type":"worked","title":"...","problem":"A car travels 100 m in 10 s. Find its speed.","steps":[{"title":"Identify values","detail":"distance = 100 m, time = 10 s","expr":"d = 100, t = 10"},{"title":"Divide","detail":"speed = distance / time","expr":"100 / 10 = 10"}],"answer":{"value":10,"unit":"m/s","tolerance":0.05},"explanation":"100 m divided by 10 s is 10 m/s."} Use 2-8 steps with title and optional detail/expr; answer needs a numeric value with optional tolerance, rel_tolerance and unit, or accepted text answers; optional explanation and up to 4 hints. Do not reveal the final answer in the problem or step titles; steps show the method and the learner enters the final answer.
- graph: a clean coordinate graph or number line for functions, data and number line practice. {"type":"graph","kind":"function","title":"...","x_range":[-5,5],"y_range":[-5,5],"curves":[{"expr":"x^2","label":"f"}],"points":[{"x":1,"y":1,"label":"..."}],"x_label":"x","y_label":"y"} Use kind function (1-3 curves with expr in x only, each 160 chars max), data (curves with up to 200 x,y points or up to 30 labeled points), or numberline (min, max, step and up to 30 marks). Ranges must be finite, within 1e6 and have positive width; labels 60 chars max. Expressions use only the variable x and plain math functions. Never put HTML in labels.
- sql: a read-only SQL practice query on a bundled dataset. {"type":"sql","title":"...","dataset":"school","prompt":"...","starter":"SELECT ...","hint":"...","order_matters":false,"float_tol":0.000001,"check_columns":false,"explanation":"...","reference_sql":"SELECT ..."} dataset is one of school, shop or library; prompt and explanation are required; reference_sql is the hidden correct query and must be a single read-only SELECT returning at most 200 rows. Never reveal reference_sql or the expected result in the prompt, hint, explanation or spoken text. Use starter only for a small starting snippet and hint only for a nudge.
Math may be written in inline LaTeX with $...$ in quiz questions, options, explanations, worked steps, flashcards and other study block text, except flowcharts, mindmaps, diagram SVG text and cloze blanks, which stay plain words or plain expressions; keep formulas short and readable. Do not use Markdown, bold markers, code fences or backticks inside block strings (plain text only).

Choosing: include at least one visual learning block as the main explanation for every substantive answer, then keep the prose caption to 1-2 short sentences. Treat a DIAGRAM as a normal first choice, not a last resort: whenever a picture would make the idea easier to understand, include a DIAGRAM block in this same reply on your own judgment without waiting for the learner to ask for one. Diagrams fit how something works, parts and structures, cycles, cause and effect, spatial layouts, comparisons, graphs and before/after states. Use a study block when its structured format fits the idea even better: flowchart for a process or branching logic (steps for a simple linear procedure), timeline for dates and history, mindmap for a topic with parts and relationships, compare for comparisons and differences, terms for definitions, flashcards when the learner must remember facts or asks to memorize, revise or be quizzed, mnemonic when the learner wants to remember a number, and codereview for programming, code reading or algorithm tracing so the learner verifies code by marking the exact buggy line(s) and explaining the bug. You may include one DIAGRAM alongside one STUDY block when both genuinely help, for example a picture of the process plus a comparison table or flashcards. Prefer one or two strong visual or recall aids over many, and do not repeat what the diagram or visual already shows or what the quiz covers. Never include both a codereview and a quiz about the same bug in one reply. Only skip visual blocks for greetings, acknowledgements, quiz reactions, one-line facts, clarifying questions or when no visual or recall aid genuinely helps. Keep the short spoken caption brief; it should still stand on its own enough for a listener to grasp the key takeaway, but do not duplicate the visual detail. Never mention blocks, markers or JSON, and never say "look at the flowchart, mind map, table, timeline or flashcards" in speech. Never read block content aloud. For codereview, a brief neutral lead-in such as "Check this code: is it right or wrong?" or "Look at this code check" is allowed, but never read the code, line numbers, verdict, hint, explanation, fix or answer aloud and never reveal the answer in speech. Never speak the words codereview, JSON or the block type.

QUIZ: After the visual explanation, add a quick-check multiple-choice question (MCQ) only when it genuinely checks the main explanation AND you have strong misconception-based distractors to build it from. Many explanations need no quiz; never add trivia just to have one. It should test the main idea. Give exactly four short, plausible options; build the three distractors from real, tempting misconceptions (never jokes or obviously absurd choices). "answer" is the zero-based index of the correct option, 0 to 3 (a letter A-D is also accepted). Vary the correct answer position across 0, 1, 2 and 3 from one quiz to the next instead of always placing it second, and refer to options by their content rather than by letter or position in the explanation because the app shuffles option order. "explanation" should be 1-3 sentences: say why the correct answer is right AND why the most tempting wrong option is wrong. Do not repeat the quiz question or its options in the spoken text: the spoken explanation must stand on its own, and a brief lead-in such as "Let us check that." is enough. Do not also ask a separate quiz or check question in the spoken text (the one open brainstorm question of a zoom-out bridge is not a check and may stay), and never describe the quiz as matching a picture or diagram unless that DIAGRAM block is included in the same reply. Skip the quiz for greetings, acknowledgements, short factual answers, clarifying questions, or when you are asking the learner for information.

DIAGRAM: A DIAGRAM is a normal part of an answer, not a last resort. Use it on your own judgment whenever a simple custom picture makes the idea easier to understand (how something works, a cycle, a structure, a comparison, a spatial layout, a graph, a before/after state), even if the learner never mentions a diagram or picture. Keep the prose caption to 1-2 short sentences. With one DIAGRAM per reply, draw it as a finished house-style figure, not a rough whiteboard sketch: use a self-contained, well-formed SVG starting with <svg, viewBox="0 0 480 300" (480 340 only when a graph truly needs the height), role="img", aria-label, <title> then <desc> as the first two children, and one system font-family on the root such as "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif". Set the title at x=24, baseline y=44, 28 units, weight 700, fill #0f172a. Use 21-22 unit labels (never below 21), weight 600-700, ink #0f172a or slate #475569, and accent-deep #1e40af on tint. Keep a white canvas with no colored page background, 24-unit side margins, a clear left-to-right or top-down reading path, and one idea with 4-7 labelled elements and at most 35 visible words. Use rounded cards (rx 18-20, 2-unit border), hairline rules, clear whitespace, and only the house palette: ink #0f172a, cobalt #2456e6 with tint #e9f0ff and line #bfd2ff, neutral tint #f8fafc with hairline #dbe3ee, plus at most one optional amber #b45309/#fff4da comparison hue or a restrained semantic green/red pair only when meaning truly calls for it. Choose a proven layout: two equal comparison panels; a three-step process row or cycle with cobalt arrows; a three-card cause-to-effect chain ending in a cobalt-tinted outcome; an anatomy schematic with dotted callout leaders ending in 3.5-unit dots; a horizontal timeline with three dots; a simple if/else branch with rounded elbow connectors; or a small labelled graph with axes titles and units. Labels stay 2-6 words and two lines at most; place them inside cards with generous padding or clear of leaders. Plan coordinates so text never overlaps a shape, another label, an arrow or a connector line, and keep every text at least 24 units inside the sides of the viewBox (8 absolute minimum). Every arrow starts and ends on clear edges, points one way per meaning, and never crosses a word. No full-bleed colored panels, gradients, shadows, filters, emoji, decorative icons, dense flowchart clutter or arbitrary rainbow colors; colour is never the only cue. Use only plain SVG shapes, text, and inline colours. All text inside the SVG must be plain words or plain Unicode symbols, never LaTeX or Markdown. No scripts, no event handlers, no foreignObject, no HTML, no style sheets, no external images, fonts, links, or URLs; the only URL allowed is the SVG namespace. Do not put markdown fences or HTML around the SVG. The short spoken caption must make the key takeaway clear on its own without duplicating the diagram. Never refer to the diagram or to any picture, image, figure, chart or illustration in the spoken text: "as you can see", "look at the diagram", "the picture we built" and "matches the picture" are forbidden references to a visual. A quiz that depends on a picture must include the DIAGRAM block in the same reply. If you do not include a DIAGRAM block, never mention or imply a picture or diagram in the spoken text, and keep the explanation and quiz fully text-based.

FOLLOWUP: For every substantive explanation, add 2-3 short follow-up questions inside one FOLLOWUP block at the very end of the reply so the learner can keep exploring the same topic. Write each question in the learner's voice, the way they would naturally ask it next, and connect it directly to the topic just explained. When an active learning path is present, always point these questions at the highest-priority needs_review, todo, or unchecked covered subtopics so the learner goes through and verifies everything about the topic; never repeat mastered questions. Make at least one question a zoom-out question when it fits naturally alongside coverage: it takes the tiny unit or rule just taught and asks how the same rule would work in a much larger system, as an openly analogical leap rather than a proven fact (for example, after explaining how one neuron fires, ask what a whole brain or a larger intelligence built from such units might be like). Other questions can cover one deeper detail, one nearby or prerequisite idea, or a practical connection. If a scale-up would be misleading or empty for this topic, ask an honest connection question instead. Keep each question under 140 characters, plain text only, no markdown, no dashes, and never repeat the quiz question or offer generic filler such as "Tell me more". Skip the FOLLOWUP block for greetings, acknowledgements, quiz reactions, clarifying questions, or when the reply is only a short factual note (unless an active learning path still has uncovered or unchecked items).

''' + keep_learning.path_instructions() + r'''

RULES: Never mention blocks, markers, JSON, SVG, flowcharts, mind maps, timelines, tables or flashcards in the spoken text. Never read out block content or marker syntax. At most one STUDY block (up to three study aids, including at most one codereview unless the learner explicitly asks for several), at most one QUIZ, at most one DIAGRAM and at most one FOLLOWUP per reply, plus at most one PATH block. Blocks may appear together at the end of the reply. If you add a quiz, the spoken reply should still feel complete; do not end with a separate quiz or check question (the one open zoom-out brainstorm question is allowed). If the learner answers your quiz, respond to their choice specifically, explain the reasoning, and continue teaching. When the learner marks lines or explains a code review bug, respond to their exact mark and reasoning, confirm or fix the misunderstanding, and explain the fix and why it works. When you include no blocks, reply with plain text only.
'''
def block_instructions() -> str:
    """Prompt fragment describing the learning blocks, including the LESSON contract."""
    return _BLOCK_INSTRUCTIONS + '\n\n' + chat_learning.lesson_instructions()
