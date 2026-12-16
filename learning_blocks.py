"""Structured learning blocks for Zivo.

A reply is clean spoken text optionally followed by at most one QUIZ block and
one DIAGRAM block:

    [[QUIZ]]
    {"question": "...", "options": ["...", "...", "...", "..."],
     "answer": 2, "explanation": "..."}
    [[/QUIZ]]
    [[DIAGRAM]]
    <svg viewBox="0 0 640 360">...</svg>
    [[/DIAGRAM]]

parse_blocks(raw_text) returns the clean spoken text plus validated quiz
and diagram payloads.  Malformed or unsafe blocks are dropped and reported
through parse_blocks_with_issues() so raw JSON, marker text or unsafe SVG
never reaches TTS.  block_instructions() is the prompt fragment describing
the protocol to the model.
"""

from __future__ import annotations

import json
import math
import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple

QUIZ_OPEN = '[[QUIZ]]'
QUIZ_CLOSE = '[[/QUIZ]]'
DIAGRAM_OPEN = '[[DIAGRAM]]'
DIAGRAM_CLOSE = '[[/DIAGRAM]]'

MAX_DIAGRAM_CHARS = 30000
MAX_DIAGRAM_ELEMENTS = 200

_OPEN_RE = re.compile(r'\[\[\s*(QUIZ|DIAGRAM)\s*\]\]', re.IGNORECASE)
_CLOSE_RE = {
    'QUIZ': re.compile(r'\[\[\s*/\s*QUIZ\s*\]\]', re.IGNORECASE),
    'DIAGRAM': re.compile(r'\[\[\s*/\s*DIAGRAM\s*\]\]', re.IGNORECASE),
}
_ANY_MARKER_RE = re.compile(r'\[\[\s*/?\s*(?:QUIZ|DIAGRAM)\s*\]\]', re.IGNORECASE)

# An empty code fence left behind after a fenced block was removed.
_EMPTY_FENCE_RE = re.compile(
    r'^[ \t]*\x60{3}[ \t]*[A-Za-z0-9_+.-]*[ \t]*\n(?:[ \t]*\n)*[ \t]*\x60{3}[ \t]*$',
    re.MULTILINE,
)
_CSS_URL_RE = re.compile(
    r"url\s*\(\s*(?P<quote>['\"]?)(?P<url>.*?)(?P=quote)\s*\)",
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


def _tidy_text(text: str) -> str:
    text = _EMPTY_FENCE_RE.sub('', text)
    text = '\n'.join(line.rstrip() for line in text.split('\n'))
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def parse_blocks_with_issues(raw_text: str) -> Tuple[Dict[str, Any], List[str]]:
    """Parse raw model output into (result, issues).

    result is {'text': clean_text, 'quiz': dict | None, 'diagram': str | None}.
    At most the first valid quiz and first valid diagram are kept.  All block
    markup (including stray or unclosed markers and malformed block bodies) is
    stripped from clean_text.  issues is a list of short diagnostic strings.
    """
    empty = {'text': '', 'quiz': None, 'diagram': None}
    if not isinstance(raw_text, str):
        return empty, ['reply was not a string']
    text = raw_text.replace('\r\n', '\n').replace('\r', '\n')
    issues: List[str] = []
    quiz: Optional[Dict[str, Any]] = None
    diagram: Optional[str] = None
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
        else:
            parsed_svg, end, sub_issues = _parse_diagram_at(text, match.end())
            issues.extend(sub_issues)
            if parsed_svg is not None:
                if diagram is None:
                    diagram = parsed_svg
                else:
                    issues.append('extra diagram block ignored (only one allowed)')
        if end <= match.start():
            end = match.end()  # defensive: always make progress
        pos = end

    clean = ''.join(pieces)
    stray_markers = len(_ANY_MARKER_RE.findall(clean))
    if stray_markers:
        issues.append('%d stray block marker(s) removed' % stray_markers)
        clean = _ANY_MARKER_RE.sub('', clean)
    clean = _tidy_text(clean)
    return {'text': clean, 'quiz': quiz, 'diagram': diagram}, issues


def parse_blocks(raw_text: str) -> Dict[str, Any]:
    """Return {'text': clean_text, 'quiz': dict | None, 'diagram': str | None}."""
    result, _issues = parse_blocks_with_issues(raw_text)
    return result


def history_content(text: str, quiz: Optional[Dict[str, Any]] = None,
                    diagram: Optional[str] = None) -> str:
    """Build the assistant history entry so Zivo remembers what she asked.

    Stores the clean spoken text plus validated blocks in canonical wire
    format.  A later turn can then refer back to the exact quiz question,
    options and correct answer, while malformed model output is never stored.
    """
    parts = [(text or '').strip()]
    if quiz is not None:
        payload = json.dumps(quiz, ensure_ascii=False, separators=(',', ':'))
        parts.append(QUIZ_OPEN + '\n' + payload + '\n' + QUIZ_CLOSE)
    if diagram is not None:
        parts.append(DIAGRAM_OPEN + '\n' + diagram.strip() + '\n' + DIAGRAM_CLOSE)
    return '\n\n'.join(part for part in parts if part)


_BLOCK_INSTRUCTIONS = (
    'LEARNING BLOCKS (optional; at most one QUIZ and one DIAGRAM per reply)\n\n'
    'After your spoken explanation, you may add at most one QUIZ block and at most one DIAGRAM block. '
    'Put blocks at the very end of your reply, each marker on its own line, using exactly this format:\n\n'
    '[[QUIZ]]\n'
    '{"question":"...","options":["...","...","...","..."],"answer":2,"explanation":"..."}\n'
    '[[/QUIZ]]\n\n'
    '[[DIAGRAM]]\n'
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 200" role="img" aria-label="Short description"><title>Short title</title><desc>One-line takeaway</desc>...</svg>\n'
    '[[/DIAGRAM]]\n\n'
    'QUIZ: Add a quick-check multiple-choice question (MCQ) only when it genuinely checks the main explanation AND you have strong misconception-based distractors to build it from. Many explanations need no quiz; never add trivia just to have one. '
    'It should test the main idea. Give exactly four short, plausible options; build the three distractors from real, tempting misconceptions (never jokes or obviously absurd choices). '
    '"answer" is the zero-based index of the correct option, 0 to 3 (a letter A-D is also accepted). '
    '"explanation" should be 1-3 sentences: say why the correct answer is right AND why the most tempting wrong option is wrong. '
    'Do not repeat the quiz question or its options in the spoken text: the spoken explanation must stand on its own, and a brief lead-in such as "Let us check that." is enough. '
    'Do not also ask a separate check question in the spoken text, and never describe the quiz as matching a picture or diagram unless that DIAGRAM block is included in the same reply. '
    'Skip the quiz for greetings, acknowledgements, short factual answers, clarifying questions, or when you are asking the learner for information.\n\n'
    'DIAGRAM: Use one only when a simple picture genuinely clarifies the idea (a cycle, a structure, a comparison, a step-by-step flow). '
    'The block must contain one self-contained, well-formed SVG starting with <svg, with a compact landscape viewBox (roughly 320 wide; example 0 0 320 200), role="img", an aria-label, and <title> and <desc> as the first children. '
    'Keep it simple and readable: at least 16-unit label text in that compact viewBox, strong contrast, generous margins, no fixed width/height attributes on the root, a handful of shapes, no clutter. '
    'Plan coordinates so text never overlaps a shape or another label, and every text stays inside the viewBox with at least 8 units of margin. '
    'Use only plain SVG shapes, text, and inline colors. No scripts, no event handlers, no foreignObject, no HTML, no style sheets, no external images, fonts, links, or URLs; the only URL allowed is the SVG namespace. '
    'Do not put markdown fences or HTML around the SVG. '
    'The spoken text must explain the idea fully on its own. Never refer to the diagram or to any picture, image, figure, chart or illustration in the spoken text: "as you can see", "look at the diagram", "the picture we built" and "matches the picture" are forbidden references to a visual. '
    'A quiz that depends on a picture must include the DIAGRAM block in the same reply. If you do not include a DIAGRAM block, never mention or imply a picture or diagram in the spoken text, and keep the explanation and quiz fully text-based.\n\n'
    'RULES: Never mention blocks, markers, JSON, or SVG in the spoken text. Never read out block content or marker syntax. '
    'At most one QUIZ and one DIAGRAM per reply. Blocks may appear together (quiz first, then diagram) but only at the end. '
    'If you add a quiz, the spoken reply should still feel complete; do not end with a separate question. '
    'If the learner answers your quiz, respond to their choice specifically, explain the reasoning, and continue teaching. '
    'When you include no blocks, reply with plain text only.'
)


def block_instructions() -> str:
    """Prompt fragment describing the QUIZ / DIAGRAM protocol."""
    return _BLOCK_INSTRUCTIONS
