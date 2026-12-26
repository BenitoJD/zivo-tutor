"""Persistent topic mastery ("Keep learning") roadmap engine for Zivo.

When a learner starts studying a topic (for example "photosynthesis"), Zivo builds
a structured roadmap of the subtopics needed to cover the topic thoroughly and
tracks each item across turns:

    todo -> in_progress -> covered -> mastered
                              ^         |
                              |    (missed quiz/check)
                              +-- needs_review

The roadmap lives inside ``chat_sessions.metadata['learning_path']`` (with a small
archive of previous topics in ``learning_paths_archive``). Zero extra LLM calls are
needed: the tutor emits an optional ``[[PATH]]...[[/PATH]]`` JSON block alongside
its reply, and this module validates, merges, persists, advances deterministically
when a block is omitted, updates statuses on quiz/practice results, and guarantees
that the "Keep learning" next-step chips stay grounded in uncovered, weak or
unchecked subtopics until the entire topic is covered and verified.
"""

from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, Optional, Tuple

PATH_OPEN = '[[PATH]]'
PATH_CLOSE = '[[/PATH]]'
MAX_PATH_JSON_CHARS = 8000
MAX_PATH_ITEMS = 12
MIN_PATH_ITEMS = 2
MAX_PATH_ADD = 4
MAX_ARCHIVE_PATHS = 5
MAX_TOPIC_CHARS = 80
MAX_TITLE_CHARS = 68
MAX_PROMPT_CHARS = 150
MAX_ID_CHARS = 40
MAX_FOLLOWUPS = 3
PATH_VERSION = 1

VALID_STATUSES = ('todo', 'in_progress', 'covered', 'needs_review', 'mastered')
VALID_KINDS = ('core', 'detail', 'misconception', 'application', 'connection')
_STATUS_RANK = {
    'todo': 0,
    'in_progress': 1,
    'covered': 2,
    'needs_review': 2,
    'mastered': 3,
}

# Written-text policy: strip typographic em/en dashes.
_EM_DASH = '\u2014'
_EN_DASH = '\u2013'
_HORIZONTAL_BAR = '\u2015'
_FIGURE_DASH = '\u2012'

_GENERIC_FILLER_RE = re.compile(
    r'^(?:'
    r'tell me more\.?'
    r'|more details?\.?'
    r'|go deeper\.?'
    r'|explain more\.?'
    r'|what else\??'
    r'|anything else\??'
    r'|continue\.?'
    r'|next\.?'
    r'|can you give me a concrete example of this\??'
    r'|if this idea scaled up,\s*what bigger system would work the same way\??'
    r'|what is the part people most often get wrong\??'
    r')$',
    re.IGNORECASE,
)

# Broader social / greeting / small-talk detector so non-learning turns never show
# generic "Keep learning" pills (for example after "Hi, how are you?").
_SOCIAL_USER_RE = re.compile(
    r'^\s*(?:'
    r'(?:hi|hello|hey|hiya|howdy|yo|sup|namaste|hola|good\s+(?:morning|afternoon|evening|night|day))'
    r'(?:\s+(?:zivo|there|friend|tutor|buddy|everyone|all))?'
    r'(?:\s*[,!.]?\s*(?:how\s+are\s+you(?:\s+(?:doing|today))?|how(?:\'s|\s+is)\s+(?:it\s+going|your\s+day|everything|life)|what(?:\'s|\s+is)\s+up|you\s+good|all\s+good|hope\s+you(?:\'re|\s+are)\s+(?:well|good)))?'
    r'|(?:how\s+are\s+you(?:\s+(?:doing|today))?|how(?:\'s|\s+is)\s+(?:it\s+going|your\s+day|everything)|what(?:\'s|\s+is)\s+up)'
    r'|(?:thanks?(?:\s+a\s+lot|\s+so\s+much|\s+zivo)?|thank\s+you(?:\s+so\s+much|\s+zivo)?|ty|cheers)'
    r'|(?:ok(?:ay)?|yes|yep|yeah|no|nope|nah|got\s+it|makes\s+sense|understood|cool|nice|great|awesome|perfect|sounds\s+good|alright|fine|sure)'
    r'|(?:bye|goodbye|see\s+(?:you|ya)(?:\s+(?:later|soon))?|good\s+night|take\s+care|talk\s+(?:to\s+you\s+)?later)'
    r'|(?:who\s+are\s+you|what\s+(?:can\s+you\s+do|is\s+your\s+name))'
    r')[\s!,.?…]*$',
    re.IGNORECASE,
)

_SOCIAL_REPLY_RE = re.compile(
    r'^(?:'
    r'(?:hi|hello|hey|good\s+(?:morning|afternoon|evening)|welcome|thanks|thank\s+you|you(?:\'re|\s+are)\s+welcome|no\s+problem|happy\s+to\s+help|glad\s+(?:that|to)\s+help|goodbye|bye|see\s+you|take\s+care)\b'
    r')',
    re.IGNORECASE,
)

_SOCIAL_REPLY_CUE_RE = re.compile(
    r'(?:'
    r'anything\s+on\s+your\s+mind'
    r'|what\s+(?:would\s+you\s+like\s+to|should\s+we|do\s+you\s+want\s+to)\s+(?:learn|study|work\s+on|explore|tackle|cover)'
    r'|how\s+can\s+i\s+help(?:\s+you)?\s+(?:today|with)?'
    r'|what\s+can\s+i\s+help(?:\s+you)?\s+with'
    r'|ready\s+(?:when|whenever)\s+you\s+are'
    r'|doing\s+well|treating\s+you\s+well|hope\s+(?:you(?:\'re|\s+are)|your\s+day)'
    r')',
    re.IGNORECASE,
)

_ACK_ONLY_RE = re.compile(
    r'^\s*(?:ok(?:ay)?|got\s+it|makes\s+sense|understood|clear|cool|nice|great|awesome|perfect|yes|yep|yeah|sure|next|continue|keep\s+going|go\s+on|what(?:\'s|\s+is)\s+next|move\s+on|carry\s+on|ready)[\s!,.?…]*$',
    re.IGNORECASE,
)

_CLARIFY_ONLY_RE = re.compile(
    r'^\s*(?:(?:can\s+you\s+)?(?:explain\s+(?:that\s+)?(?:again|simpler|simply)|say\s+that\s+(?:again|simpler)|repeat\s+that|i\s+(?:don\'t|do\s+not)\s+(?:get|understand)(?:\s+(?:it|that|this))?|still\s+confused|simpler\s+please|huh\??|what\s+do\s+you\s+mean\??))[\s!,.?…]*$',
    re.IGNORECASE,
)

_STOPWORDS = frozenset({
    'a', 'an', 'and', 'are', 'as', 'at', 'be', 'by', 'can', 'could', 'do', 'does',
    'did', 'explain', 'for', 'from', 'give', 'how', 'i', 'in', 'into', 'is', 'it',
    'its', 'know', 'learn', 'let', 'lets', 'make', 'me', 'more', 'most', 'my', 'of',
    'on', 'or', 'our', 'out', 'really', 'show', 'so', 'some', 'sure', 'teach', 'tell',
    'that', 'the', 'their', 'them', 'then', 'there', 'this', 'through', 'to', 'up',
    'us', 'walk', 'want', 'was', 'we', 'were', 'what', 'when', 'where', 'which', 'why',
    'with', 'work', 'works', 'would', 'you', 'your', 'about', 'check', 'quiz', 'test',
    'ask', 'question', 'topic', 'part', 'idea', 'thing', 'things', 'way', 'ways',
    'difference', 'differences', 'between', 'versus', 'vs', 'brief', 'short', 'simple',
    'simpler', 'step', 'steps', 'help', 'understand', 'revisit', 'review', 'practice',
    'master', 'cover', 'everything', 'all', 'also', 'please',
})


def _strip_long_dashes(text: str) -> str:
    if not isinstance(text, str) or not text:
        return ''
    out = text
    for ch in (_EM_DASH, _HORIZONTAL_BAR, _FIGURE_DASH):
        if ch in out:
            out = out.replace(' ' + ch + ' ', ' - ').replace(ch, ' - ')
    if _EN_DASH in out:
        out = out.replace(_EN_DASH, '-')
    while '  -  ' in out:
        out = out.replace('  -  ', '  - ')
    return out


def _clean_text(value: Any, max_len: int) -> str:
    if not isinstance(value, str):
        return ''
    s = _strip_long_dashes(value)
    if '[[' in s or ']]' in s or chr(96) * 3 in s:
        s = s.replace('[[', ' ').replace(']]', ' ').replace(chr(96) * 3, ' ')
    s = re.sub(r'<[^>]{1,160}>', ' ', s)
    s = re.sub(r'\[([^\]]{1,160})\]\([^)]{1,300}\)', r'\1', s)
    s = re.sub(r'[*_~`]+', '', s)
    s = re.sub(r'^\s*(?:[-*]|\d+[.)])\s+', '', s)
    s = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+', ' ', s)
    s = re.sub(r'\s+', ' ', s).strip().strip(' "\'')
    if len(s) > max_len:
        s = s[:max_len].rstrip(' ,;:-')
    return s


def slugify_id(text: Any, fallback: str = 'item') -> str:
    raw = _strip_long_dashes(str(text or '')).lower()
    raw = re.sub(r'[^a-z0-9]+', '-', raw).strip('-')
    if not raw:
        raw = re.sub(r'[^a-z0-9]+', '-', str(fallback or 'item').lower()).strip('-') or 'item'
    return raw[:MAX_ID_CHARS].strip('-') or 'item'


def _tokenize(text: Any) -> set:
    s = _strip_long_dashes(str(text or '')).lower()
    words = re.findall(r'[a-z0-9]{2,}', s)
    out = set()
    for w in words:
        if w in _STOPWORDS:
            continue
        # Light stemming for simple plural/verb variants ("reactions" -> "reaction").
        if len(w) > 4 and w.endswith('s') and not w.endswith('ss'):
            w = w[:-1]
        out.add(w)
    return out


def is_social_turn(question: Any = '', reply: Any = '') -> bool:
    """True for greetings, check-ins, thanks and farewells (never substantive lessons)."""
    q = re.sub(r'\s+', ' ', str(question or '')).strip()
    if q and _SOCIAL_USER_RE.match(q):
        return True
    r = re.sub(r'\s+', ' ', str(reply or '')).strip()
    if not r:
        return False
    # Short greeting/check-in replies (even >100 chars!) like "I'm doing well! Anything on your mind today..."
    if len(r) <= 360 and _SOCIAL_REPLY_CUE_RE.search(r):
        if not q or len(q.split()) <= 10:
            return True
    if _SOCIAL_REPLY_RE.match(r) and len(r) <= 200 and (not q or len(q.split()) <= 6):
        if _SOCIAL_REPLY_CUE_RE.search(r) or r.endswith('?'):
            return True
    return False


def is_ack_or_continue(question: Any = '') -> bool:
    q = re.sub(r'\s+', ' ', str(question or '')).strip()
    return bool(q and _ACK_ONLY_RE.match(q))


def is_clarification_turn(question: Any = '') -> bool:
    q = re.sub(r'\s+', ' ', str(question or '')).strip()
    return bool(q and _CLARIFY_ONLY_RE.match(q))


def _default_prompt_for(title: str, topic: str, role: str = 'next') -> str:
    t = _clean_text(title, MAX_TITLE_CHARS)
    tp = _clean_text(topic, MAX_TOPIC_CHARS)
    if not t:
        return _clean_text('Walk me through the next part of ' + (tp or 'this topic') + '.', MAX_PROMPT_CHARS)
    if role == 'review':
        return _clean_text('Let us revisit ' + t + ' with a fresh example and check it again.', MAX_PROMPT_CHARS)
    if role == 'check':
        return _clean_text('Quiz me on ' + t + ' to make sure I really know it.', MAX_PROMPT_CHARS)
    if tp and tp.lower() not in t.lower():
        return _clean_text('Teach me ' + t + ' in ' + tp + '.', MAX_PROMPT_CHARS)
    return _clean_text('Walk me through ' + t + '.', MAX_PROMPT_CHARS)


def _norm_status(raw: Any, default: str = 'todo') -> str:
    s = str(raw or '').strip().lower().replace(' ', '_').replace('-', '_')
    aliases = {
        'not_started': 'todo',
        'unstarted': 'todo',
        'pending': 'todo',
        'remaining': 'todo',
        'next': 'todo',
        'active': 'in_progress',
        'current': 'in_progress',
        'learning': 'in_progress',
        'started': 'in_progress',
        'partial': 'in_progress',
        'done': 'covered',
        'taught': 'covered',
        'explained': 'covered',
        'visited': 'covered',
        'learned': 'covered',
        'review': 'needs_review',
        'revisit': 'needs_review',
        'weak': 'needs_review',
        'missed': 'needs_review',
        'incorrect': 'needs_review',
        'retry': 'needs_review',
        'checked': 'mastered',
        'verified': 'mastered',
        'complete': 'mastered',
        'completed': 'mastered',
        'got_it': 'mastered',
        'correct': 'mastered',
    }
    s = aliases.get(s, s)
    return s if s in VALID_STATUSES else default


def _norm_kind(raw: Any) -> str:
    k = str(raw or '').strip().lower()
    aliases = {
        'fundamental': 'core',
        'foundation': 'core',
        'basics': 'core',
        'mechanism': 'core',
        'concept': 'core',
        'nuance': 'detail',
        'deep': 'detail',
        'edge': 'detail',
        'trap': 'misconception',
        'mistake': 'misconception',
        'pitfall': 'misconception',
        'example': 'application',
        'practice': 'application',
        'adaptation': 'application',
        'link': 'connection',
        'bridge': 'connection',
        'zoomout': 'connection',
        'scale': 'connection',
    }
    k = aliases.get(k, k)
    return k if k in VALID_KINDS else 'core'


def _clean_int(value: Any, default: int = 0, lo: int = 0, hi: int = 9999) -> int:
    if isinstance(value, bool):
        return default
    try:
        v = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def normalize_item(raw: Any, *, topic: str = '', fallback_idx: int = 1, default_status: str = 'todo') -> Optional[Dict[str, Any]]:
    if isinstance(raw, str):
        title = _clean_text(raw, MAX_TITLE_CHARS)
        if not title:
            return None
        item_id = slugify_id(title, 'step-%d' % fallback_idx)
        return {
            'id': item_id,
            'title': title,
            'status': default_status,
            'prompt': _default_prompt_for(title, topic, 'next'),
            'kind': 'core',
            'covered_turns': [],
            'checked_count': 0,
            'correct_count': 0,
            'missed_count': 0,
            'user_marked': False,
            'last_turn': 0,
        }
    if not isinstance(raw, dict):
        return None
    title = _clean_text(raw.get('title') or raw.get('label') or raw.get('name') or raw.get('concept') or '', MAX_TITLE_CHARS)
    raw_id = raw.get('id') or raw.get('slug') or title or ('step-%d' % fallback_idx)
    item_id = slugify_id(raw_id, 'step-%d' % fallback_idx)
    if not title:
        title = _clean_text(str(raw.get('id') or '').replace('-', ' ').replace('_', ' '), MAX_TITLE_CHARS).title()
    if not title:
        return None
    status = _norm_status(raw.get('status'), default_status)
    prompt = _clean_text(raw.get('prompt') or raw.get('question') or '', MAX_PROMPT_CHARS)
    if not prompt or _GENERIC_FILLER_RE.match(prompt):
        prompt = _default_prompt_for(title, topic, 'review' if status == 'needs_review' else 'next')
    kind = _norm_kind(raw.get('kind'))
    turns_raw = raw.get('covered_turns') if isinstance(raw.get('covered_turns'), list) else []
    turns: List[int] = []
    for t in turns_raw:
        ti = _clean_int(t, 0, 1, 99999)
        if ti and ti not in turns:
            turns.append(ti)
    turns = turns[-12:]
    return {
        'id': item_id,
        'title': title,
        'status': status,
        'prompt': prompt,
        'kind': kind,
        'covered_turns': turns,
        'checked_count': _clean_int(raw.get('checked_count'), 0, 0, 999),
        'correct_count': _clean_int(raw.get('correct_count'), 0, 0, 999),
        'missed_count': _clean_int(raw.get('missed_count'), 0, 0, 999),
        'user_marked': bool(raw.get('user_marked')),
        'last_turn': _clean_int(raw.get('last_turn'), 0, 0, 99999),
    }


def _dedupe_items(items: List[Dict[str, Any]], max_items: int = MAX_PATH_ITEMS) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen_ids = set()
    seen_titles = set()
    for it in items:
        tk = re.sub(r'[^a-z0-9]+', ' ', it['title'].lower()).strip()
        if not tk or tk in seen_titles:
            continue
        base_id = it['id']
        iid = base_id
        n = 2
        while iid in seen_ids:
            suffix = '-%d' % n
            iid = (base_id[:MAX_ID_CHARS - len(suffix)].rstrip('-') + suffix)
            n += 1
        it = dict(it)
        it['id'] = iid
        seen_ids.add(iid)
        seen_titles.add(tk)
        out.append(it)
        if len(out) >= max_items:
            break
    return out


def compute_summary(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    total = len(items)
    if total == 0:
        return {
            'total': 0,
            'covered': 0,
            'mastered': 0,
            'needs_review': 0,
            'in_progress': 0,
            'remaining': 0,
            'unchecked': 0,
            'coverage_pct': 0,
            'mastery_pct': 0,
            'all_covered': False,
            'all_mastered': False,
        }
    mastered = sum(1 for it in items if it.get('status') == 'mastered')
    needs_review = sum(1 for it in items if it.get('status') == 'needs_review')
    in_progress = sum(1 for it in items if it.get('status') == 'in_progress')
    covered_only = sum(1 for it in items if it.get('status') == 'covered')
    remaining = sum(1 for it in items if it.get('status') == 'todo')
    covered = covered_only + mastered
    unchecked = total - mastered
    return {
        'total': total,
        'covered': covered,
        'mastered': mastered,
        'needs_review': needs_review,
        'in_progress': in_progress,
        'remaining': remaining,
        'unchecked': unchecked,
        'coverage_pct': int(round(100.0 * covered / total)),
        'mastery_pct': int(round(100.0 * mastered / total)),
        'all_covered': remaining == 0 and in_progress == 0 and needs_review == 0,
        'all_mastered': mastered == total,
    }


def _status_for_summary(summary: Dict[str, Any]) -> str:
    if summary.get('all_mastered'):
        return 'complete'
    if summary.get('all_covered'):
        return 'covered'
    return 'learning'


def next_steps(path: Optional[Dict[str, Any]], limit: int = MAX_FOLLOWUPS) -> List[Dict[str, str]]:
    """Prioritize the exact next 2-3 actions to reach 100% topic mastery."""
    if not isinstance(path, dict):
        return []
    items = path.get('items') if isinstance(path.get('items'), list) else []
    if not items:
        return []
    topic = _clean_text(path.get('topic') or 'this topic', MAX_TOPIC_CHARS) or 'this topic'
    limit = max(1, min(MAX_FOLLOWUPS, int(limit or MAX_FOLLOWUPS)))
    candidates: List[Dict[str, str]] = []
    used_keys = set()

    def push(item_id: str, title: str, prompt: str, role: str, status: str) -> None:
        p = _clean_text(prompt, MAX_PROMPT_CHARS)
        if not p:
            return
        k = (item_id or p).casefold()
        pk = p.casefold()
        if k in used_keys or pk in used_keys or len(candidates) >= limit:
            return
        used_keys.add(k)
        used_keys.add(pk)
        candidates.append({
            'id': item_id,
            'title': _clean_text(title, MAX_TITLE_CHARS),
            'prompt': p,
            'role': role,
            'status': status,
        })

    # 1) Weak / missed concepts come first so gaps are closed immediately.
    for it in items:
        if it.get('status') == 'needs_review':
            push(it['id'], it['title'], _default_prompt_for(it['title'], topic, 'review'), 'review', 'needs_review')
    # 2) Currently in-progress concept (preferring current_id first).
    cur_id = str(path.get('current_id') or '')
    for it in items:
        if it.get('status') == 'in_progress' and it['id'] == cur_id:
            push(it['id'], it['title'], it.get('prompt') or _default_prompt_for(it['title'], topic, 'next'), 'next', 'in_progress')
    for it in items:
        if it.get('status') == 'in_progress' and it['id'] != cur_id:
            push(it['id'], it['title'], it.get('prompt') or _default_prompt_for(it['title'], topic, 'next'), 'next', 'in_progress')
    # 3) Remaining uncovered concepts in roadmap order.
    for it in items:
        if it.get('status') == 'todo':
            push(it['id'], it['title'], it.get('prompt') or _default_prompt_for(it['title'], topic, 'next'), 'next', 'todo')
    # 4) Covered concepts that still haven't been verified via a check/quiz.
    for it in items:
        if it.get('status') == 'covered':
            push(it['id'], it['title'], _default_prompt_for(it['title'], topic, 'check'), 'check', 'covered')
    # 5) Once everything is mastered, offer synthesis, cheat sheet and next topic.
    if len(candidates) < limit:
        summary = compute_summary(items)
        if summary['all_mastered']:
            push('', 'Final check', _clean_text('Give me a mixed final quiz covering all parts of ' + topic + '.', MAX_PROMPT_CHARS), 'recap', 'mastered')
            push('', 'Cheat sheet', _clean_text('Make a compact summary sheet and flashcards for all of ' + topic + '.', MAX_PROMPT_CHARS), 'recap', 'mastered')
            push('', 'What next', _clean_text('What related topic should I learn next after mastering ' + topic + '?', MAX_PROMPT_CHARS), 'connect', 'mastered')
        elif summary['all_covered']:
            push('', 'Mixed check', _clean_text('Run a quick mixed check across the parts of ' + topic + ' I have not verified yet.', MAX_PROMPT_CHARS), 'check', 'covered')
    return candidates[:limit]


def _pick_current_id(items: List[Dict[str, Any]], preferred_id: str = '') -> str:
    if not items:
        return ''
    ids = {it['id'] for it in items}
    if preferred_id and preferred_id in ids:
        return preferred_id
    for want in ('needs_review', 'in_progress', 'todo', 'covered'):
        for it in items:
            if it.get('status') == want:
                return it['id']
    return items[-1]['id']


def _finalize_path(path: Dict[str, Any]) -> Dict[str, Any]:
    items = _dedupe_items(list(path.get('items') or []), MAX_PATH_ITEMS)
    topic = _clean_text(path.get('topic') or '', MAX_TOPIC_CHARS) or 'Topic'
    summary = compute_summary(items)
    cur_id = _pick_current_id(items, str(path.get('current_id') or ''))
    out = {
        'topic': topic,
        'status': _status_for_summary(summary),
        'created_turn': _clean_int(path.get('created_turn'), 1, 1, 99999),
        'updated_turn': _clean_int(path.get('updated_turn'), 1, 1, 99999),
        'current_id': cur_id,
        'items': items,
        'summary': summary,
        'version': PATH_VERSION,
    }
    out['next_steps'] = next_steps(out, MAX_FOLLOWUPS)
    return out


def normalize_path(raw: Any) -> Optional[Dict[str, Any]]:
    """Validate and enrich a stored learning_path dict (or return None)."""
    if not isinstance(raw, dict):
        return None
    topic = _clean_text(raw.get('topic') or raw.get('title') or '', MAX_TOPIC_CHARS)
    raw_items = raw.get('items')
    if not topic or not isinstance(raw_items, list):
        return None
    items: List[Dict[str, Any]] = []
    for idx, entry in enumerate(raw_items, 1):
        norm = normalize_item(entry, topic=topic, fallback_idx=idx)
        if norm is not None:
            items.append(norm)
    items = _dedupe_items(items, MAX_PATH_ITEMS)
    if len(items) < MIN_PATH_ITEMS:
        return None
    return _finalize_path({
        'topic': topic,
        'created_turn': raw.get('created_turn') or 1,
        'updated_turn': raw.get('updated_turn') or raw.get('created_turn') or 1,
        'current_id': raw.get('current_id') or raw.get('current') or '',
        'items': items,
    })


def normalize_archive(raw: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: List[Dict[str, Any]] = []
    seen = set()
    for entry in raw:
        norm = normalize_path(entry)
        if norm is None:
            continue
        key = norm['topic'].casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(norm)
        if len(out) >= MAX_ARCHIVE_PATHS:
            break
    return out


def _archive_push(archive: List[Dict[str, Any]], old_path: Optional[Dict[str, Any]], new_topic: str) -> List[Dict[str, Any]]:
    clean_arch = normalize_archive(archive)
    if old_path is None:
        return clean_arch
    old_norm = normalize_path(old_path)
    if old_norm is None:
        return clean_arch
    if new_topic and old_norm['topic'].casefold() == new_topic.casefold():
        return clean_arch
    filtered = [p for p in clean_arch if p['topic'].casefold() != old_norm['topic'].casefold()]
    return [old_norm] + filtered[:MAX_ARCHIVE_PATHS - 1]


def normalize_path_block(data: Any) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Validate a [[PATH]] block emitted by Pi.

    Accepts two actions:
      - {"topic": "...", "action": "init", "current": "id", "items": [...]}
      - {"topic": "...", "action": "update", "current": "id", "updates": [...], "add": [...]}

    Also tolerates omitting "action" (inferred from presence of items vs updates).
    """
    if not isinstance(data, dict):
        return None, 'path block JSON is not an object'
    action = str(data.get('action') or '').strip().lower()
    if not action:
        if isinstance(data.get('items'), list) and data.get('items'):
            action = 'init'
        elif isinstance(data.get('updates'), list) or isinstance(data.get('add'), list):
            action = 'update'
        else:
            return None, 'path block missing action, items or updates'
    if action in ('create', 'new', 'start', 'replace'):
        action = 'init'
    elif action in ('patch', 'advance', 'progress', 'mark'):
        action = 'update'
    if action not in ('init', 'update'):
        return None, 'path action must be init or update'

    topic = _clean_text(data.get('topic') or data.get('title') or '', MAX_TOPIC_CHARS)
    current = slugify_id(data.get('current') or data.get('current_id') or '', '') if (data.get('current') or data.get('current_id')) else ''

    if action == 'init':
        raw_items = data.get('items')
        if not topic:
            return None, 'path init requires a topic'
        if not isinstance(raw_items, list):
            return None, 'path init requires an items array'
        items: List[Dict[str, Any]] = []
        for idx, entry in enumerate(raw_items, 1):
            norm = normalize_item(entry, topic=topic, fallback_idx=idx)
            if norm is not None:
                items.append(norm)
        items = _dedupe_items(items, MAX_PATH_ITEMS)
        if len(items) < MIN_PATH_ITEMS:
            return None, 'path init requires at least %d usable items' % MIN_PATH_ITEMS
        return {
            'action': 'init',
            'topic': topic,
            'current_id': current,
            'items': items,
        }, None

    # action == 'update'
    raw_updates = data.get('updates') if isinstance(data.get('updates'), list) else []
    updates: List[Dict[str, Any]] = []
    for entry in raw_updates:
        if not isinstance(entry, dict):
            continue
        uid = slugify_id(entry.get('id') or entry.get('slug') or entry.get('title') or '', '')
        title_hint = _clean_text(entry.get('title') or '', MAX_TITLE_CHARS)
        raw_st = entry.get('status')
        st = _norm_status(raw_st, '') if raw_st is not None else ''
        if not uid and not title_hint:
            continue
        if not st:
            continue
        upd = {'id': uid, 'status': st}
        if title_hint:
            upd['title'] = title_hint
        updates.append(upd)
    raw_add = data.get('add') if isinstance(data.get('add'), list) else []
    adds: List[Dict[str, Any]] = []
    for idx, entry in enumerate(raw_add[:MAX_PATH_ADD], 1):
        norm = normalize_item(entry, topic=topic, fallback_idx=idx)
        if norm is not None:
            adds.append(norm)
    if not updates and not adds and not current:
        return None, 'path update had no usable updates, additions or current id'
    return {
        'action': 'update',
        'topic': topic,
        'current_id': current,
        'updates': updates,
        'add': adds,
    }, None


def match_item_index(path: Optional[Dict[str, Any]], *, item_id: str = '', text: str = '', reply: str = '') -> Optional[int]:
    """Find the best matching item index in path.items, or None if no confident match."""
    if not isinstance(path, dict):
        return None
    items = path.get('items') if isinstance(path.get('items'), list) else []
    if not items:
        return None
    clean_id = slugify_id(item_id, '') if item_id else ''
    if clean_id:
        for i, it in enumerate(items):
            if it.get('id') == clean_id:
                return i
    q = re.sub(r'\s+', ' ', str(text or '')).strip()
    if q:
        q_low = q.casefold()
        for i, it in enumerate(items):
            p_low = str(it.get('prompt') or '').casefold()
            if p_low and q_low == p_low:
                return i
            # Also handle check/review prompts generated by next_steps().
            for role in ('review', 'check', 'next'):
                gen = _default_prompt_for(it.get('title') or '', path.get('topic') or '', role).casefold()
                if gen and q_low == gen:
                    return i
        for i, it in enumerate(items):
            t_clean = re.sub(r'[^a-z0-9]+', ' ', str(it.get('title') or '').lower()).strip()
            q_clean = re.sub(r'[^a-z0-9]+', ' ', q_low).strip()
            if t_clean and len(t_clean) >= 5 and t_clean in q_clean:
                return i
    # Token overlap scoring (question weighted much higher than reply).
    topic_tokens = _tokenize(path.get('topic') or '')
    q_tokens = _tokenize(q) - topic_tokens
    r_tokens = _tokenize(reply) - topic_tokens
    best_idx = None
    best_score = 0.0
    for i, it in enumerate(items):
        t_tokens = _tokenize(it.get('title') or '') - topic_tokens
        if not t_tokens:
            continue
        q_hit = len(q_tokens & t_tokens)
        q_ratio = q_hit / max(1, len(t_tokens))
        r_hit = len(r_tokens & t_tokens)
        r_ratio = r_hit / max(1, len(t_tokens))
        score = 0.0
        if q_hit >= 2 or (q_hit >= 1 and q_ratio >= 0.5):
            score += q_ratio * 2.0 + q_hit * 0.25
        elif r_hit >= 2 and r_ratio >= 0.6:
            score += r_ratio * 0.75
        if score > best_score:
            best_score = score
            best_idx = i
    if best_idx is not None and best_score >= 0.6:
        return best_idx
    return None


def _merge_status(old_status: str, new_status: str, *, allow_demote_to_review: bool = True) -> str:
    """Monotonic status transition protecting mastered items from accidental loss."""
    old_s = _norm_status(old_status, 'todo')
    new_s = _norm_status(new_status, old_s)
    if new_s == 'needs_review' and allow_demote_to_review:
        return 'needs_review'
    if old_s == 'needs_review':
        # Only explicit mastery or re-covering advances out of needs_review.
        if new_s in ('covered', 'mastered'):
            return new_s
        return 'needs_review'
    if _STATUS_RANK.get(new_s, 0) >= _STATUS_RANK.get(old_s, 0):
        return new_s
    return old_s


def _mark_covered_turn(item: Dict[str, Any], turn_index: int) -> None:
    if turn_index > 0:
        turns = list(item.get('covered_turns') or [])
        if turn_index not in turns:
            turns.append(turn_index)
            item['covered_turns'] = turns[-12:]
        item['last_turn'] = max(int(item.get('last_turn') or 0), turn_index)


def apply_turn(
    current_path: Optional[Dict[str, Any]],
    archive: Optional[List[Dict[str, Any]]],
    path_block: Optional[Dict[str, Any]],
    *,
    user_text: str = '',
    reply: str = '',
    turn_index: int = 1,
    clicked_item_id: str = '',
    is_edit: bool = False,
    is_regen: bool = False,
    quiz: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    """Merge a tutor turn's [[PATH]] block (or advance deterministically) and return (path, archive)."""
    cur = normalize_path(current_path)
    arch = normalize_archive(archive)
    turn_n = _clean_int(turn_index, 1, 1, 99999)

    if isinstance(path_block, dict) and path_block.get('action') == 'init':
        new_topic = _clean_text(path_block.get('topic') or '', MAX_TOPIC_CHARS)
        items = copy.deepcopy(path_block.get('items') or [])
        # Guard: if Pi accidentally re-emits action="init" for the SAME active topic mid-chat
        # (not an edit of turn 1), preserve already-earned progress by matching ids/titles!
        same_topic = bool(cur and new_topic and cur['topic'].casefold() == new_topic.casefold())
        preserve_progress = same_topic and not (is_edit and turn_n == 1)
        if preserve_progress and cur is not None:
            old_by_id = {it['id']: it for it in cur['items']}
            old_by_title = {re.sub(r'[^a-z0-9]+', ' ', it['title'].lower()).strip(): it for it in cur['items']}
            for it in items:
                tk = re.sub(r'[^a-z0-9]+', ' ', it['title'].lower()).strip()
                prev = old_by_id.get(it['id']) or old_by_title.get(tk)
                if prev:
                    it['status'] = _merge_status(prev['status'], it['status'], allow_demote_to_review=True)
                    it['covered_turns'] = list(dict.fromkeys(list(prev.get('covered_turns') or []) + list(it.get('covered_turns') or [])))[-12:]
                    it['checked_count'] = max(int(prev.get('checked_count') or 0), int(it.get('checked_count') or 0))
                    it['correct_count'] = max(int(prev.get('correct_count') or 0), int(it.get('correct_count') or 0))
                    it['missed_count'] = max(int(prev.get('missed_count') or 0), int(it.get('missed_count') or 0))
                    it['user_marked'] = bool(prev.get('user_marked') or it.get('user_marked'))
                    it['last_turn'] = max(int(prev.get('last_turn') or 0), int(it.get('last_turn') or 0))
        elif cur is not None and not is_edit and not is_regen:
            arch = _archive_push(arch, cur, new_topic)
        # Ensure at least the current/first explained item counts as covered if Pi forgot to set status.
        if items and all(it.get('status') == 'todo' for it in items):
            pref = str(path_block.get('current_id') or '')
            idx = next((i for i, it in enumerate(items) if it['id'] == pref), 0)
            items[idx]['status'] = 'covered'
        for it in items:
            if it.get('status') in ('covered', 'mastered') and not it.get('covered_turns'):
                _mark_covered_turn(it, turn_n)
        created_t = cur['created_turn'] if (preserve_progress and cur is not None) else turn_n
        merged = _finalize_path({
            'topic': new_topic,
            'created_turn': created_t,
            'updated_turn': turn_n,
            'current_id': path_block.get('current_id') or '',
            'items': items,
        })
        return merged, arch

    if isinstance(path_block, dict) and path_block.get('action') == 'update':
        if cur is None:
            return None, arch
        items = copy.deepcopy(cur['items'])
        by_id = {it['id']: i for i, it in enumerate(items)}
        touched_id = ''
        for upd in (path_block.get('updates') or []):
            uid = upd.get('id') or ''
            idx = by_id.get(uid)
            if idx is None and upd.get('title'):
                idx = match_item_index({'topic': cur['topic'], 'items': items}, text=upd['title'])
            if idx is None:
                continue
            item = items[idx]
            new_st = _merge_status(item['status'], upd['status'], allow_demote_to_review=True)
            # Only let Pi promote directly to 'mastered' if the turn genuinely verifies understanding
            # (or the item was already covered and learner answered a question / quiz in this turn).
            if new_st == 'mastered' and item['status'] == 'todo':
                new_st = 'covered'
            item['status'] = new_st
            if new_st in ('in_progress', 'covered', 'mastered'):
                _mark_covered_turn(item, turn_n)
            if not touched_id:
                touched_id = item['id']
        for add_it in (path_block.get('add') or []):
            if len(items) >= MAX_PATH_ITEMS:
                break
            norm_add = normalize_item(add_it, topic=cur['topic'], fallback_idx=len(items) + 1)
            if norm_add is None:
                continue
            tk = re.sub(r'[^a-z0-9]+', ' ', norm_add['title'].lower()).strip()
            existing_titles = {re.sub(r'[^a-z0-9]+', ' ', x['title'].lower()).strip() for x in items}
            if norm_add['id'] in by_id or tk in existing_titles:
                continue
            if norm_add['status'] in ('covered', 'mastered'):
                _mark_covered_turn(norm_add, turn_n)
            items.append(norm_add)
            by_id[norm_add['id']] = len(items) - 1
        pref_id = str(path_block.get('current_id') or touched_id or cur.get('current_id') or '')
        if clicked_item_id and not touched_id:
            ci = match_item_index({'topic': cur['topic'], 'items': items}, item_id=clicked_item_id)
            if ci is not None:
                if items[ci]['status'] in ('todo', 'in_progress', 'needs_review'):
                    items[ci]['status'] = 'covered'
                    _mark_covered_turn(items[ci], turn_n)
                pref_id = items[ci]['id']
        # If the tutor included a quiz specifically checking a covered item, keep current_id on it.
        if pref_id and pref_id not in {it['id'] for it in items}:
            pref_id = touched_id or cur.get('current_id') or ''
        return _finalize_path({
            'topic': cur['topic'],
            'created_turn': cur['created_turn'],
            'updated_turn': turn_n,
            'current_id': pref_id,
            'items': items,
        }), arch

    # No [[PATH]] block emitted this turn: deterministically keep the active roadmap moving!
    if cur is None:
        return None, arch
    if is_social_turn(user_text, reply) or is_ack_or_continue(user_text) or is_clarification_turn(user_text):
        return _finalize_path(cur), arch
    items = copy.deepcopy(cur['items'])
    idx = match_item_index(cur, item_id=clicked_item_id, text=user_text, reply=reply)
    pref_id = cur.get('current_id') or ''
    if idx is not None:
        it = items[idx]
        if it['status'] in ('todo', 'in_progress', 'needs_review'):
            # Re-explaining a missed item moves it back to covered (ready to re-check!).
            it['status'] = 'covered'
        _mark_covered_turn(it, turn_index=turn_n)
        pref_id = it['id']
    elif isinstance(quiz, dict) and quiz.get('question'):
        qidx = match_item_index(cur, text=str(quiz.get('question') or ''))
        if qidx is not None:
            pref_id = items[qidx]['id']
    return _finalize_path({
        'topic': cur['topic'],
        'created_turn': cur['created_turn'],
        'updated_turn': turn_n,
        'current_id': pref_id,
        'items': items,
    }), arch


def record_assessment(
    current_path: Optional[Dict[str, Any]],
    *,
    correct: bool,
    item_id: str = '',
    text: str = '',
    topic_hint: str = '',
) -> Optional[Dict[str, Any]]:
    """Update roadmap mastery after a quiz or practice-block check is graded."""
    cur = normalize_path(current_path)
    if cur is None:
        return None
    items = copy.deepcopy(cur['items'])
    idx = match_item_index(cur, item_id=item_id, text=text)
    if idx is None and topic_hint:
        idx = match_item_index(cur, text=topic_hint)
    if idx is None:
        cid = str(cur.get('current_id') or '')
        idx = next((i for i, it in enumerate(items) if it['id'] == cid), None)
    if idx is None:
        return cur
    it = items[idx]
    it['checked_count'] = min(999, int(it.get('checked_count') or 0) + 1)
    if correct:
        it['correct_count'] = min(999, int(it.get('correct_count') or 0) + 1)
        it['status'] = 'mastered'
        # After mastering the current item, point current_id to the next priority gap.
        next_pref = ''
        for want in ('needs_review', 'in_progress', 'todo', 'covered'):
            nxt = next((x['id'] for x in items if x['id'] != it['id'] and x.get('status') == want), '')
            if nxt:
                next_pref = nxt
                break
        pref_id = next_pref or it['id']
    else:
        it['missed_count'] = min(999, int(it.get('missed_count') or 0) + 1)
        it['status'] = 'needs_review'
        pref_id = it['id']
    return _finalize_path({
        'topic': cur['topic'],
        'created_turn': cur['created_turn'],
        'updated_turn': cur['updated_turn'],
        'current_id': pref_id,
        'items': items,
    })


def apply_user_action(
    current_path: Optional[Dict[str, Any]],
    archive: Optional[List[Dict[str, Any]]],
    action: str,
    payload: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    """Apply an explicit learner action from the Keep learning UI."""
    p = payload if isinstance(payload, dict) else {}
    act = str(action or '').strip().lower()
    cur = normalize_path(current_path)
    arch = normalize_archive(archive)

    if act == 'restore':
        want_topic = _clean_text(p.get('topic') or '', MAX_TOPIC_CHARS)
        if not want_topic:
            raise ValueError('topic is required')
        match = next((x for x in arch if x['topic'].casefold() == want_topic.casefold()), None)
        if match is None:
            raise ValueError('saved topic not found in this chat')
        remaining_arch = [x for x in arch if x['topic'].casefold() != want_topic.casefold()]
        if cur is not None and cur['topic'].casefold() != want_topic.casefold():
            remaining_arch = [cur] + remaining_arch[:MAX_ARCHIVE_PATHS - 1]
        return _finalize_path(match), remaining_arch

    if cur is None:
        raise ValueError('no active learning path in this chat')
    items = copy.deepcopy(cur['items'])

    if act == 'set_status':
        item_id = slugify_id(p.get('item_id') or p.get('id') or '', '')
        raw_st = p.get('status')
        if not item_id:
            raise ValueError('item_id is required')
        if str(raw_st or '').strip().lower() not in VALID_STATUSES:
            raise ValueError('invalid status')
        new_st = _norm_status(raw_st, 'todo')
        target = next((it for it in items if it['id'] == item_id), None)
        if target is None:
            raise ValueError('subtopic not found')
        target['status'] = new_st
        target['user_marked'] = new_st == 'mastered'
        pref_id = item_id if new_st in ('needs_review', 'in_progress', 'todo') else ''
        return _finalize_path({
            'topic': cur['topic'],
            'created_turn': cur['created_turn'],
            'updated_turn': cur['updated_turn'],
            'current_id': pref_id,
            'items': items,
        }), arch

    if act == 'add_item':
        if len(items) >= MAX_PATH_ITEMS:
            raise ValueError('this topic map already has the maximum of %d subtopics' % MAX_PATH_ITEMS)
        title = _clean_text(p.get('title') or '', MAX_TITLE_CHARS)
        if len(title) < 2:
            raise ValueError('enter a short subtopic title')
        tk = re.sub(r'[^a-z0-9]+', ' ', title.lower()).strip()
        if any(re.sub(r'[^a-z0-9]+', ' ', x['title'].lower()).strip() == tk for x in items):
            raise ValueError('that subtopic is already in the roadmap')
        prompt = _clean_text(p.get('prompt') or '', MAX_PROMPT_CHARS) or _default_prompt_for(title, cur['topic'], 'next')
        new_it = normalize_item({'id': slugify_id(title, 'custom'), 'title': title, 'status': 'todo', 'prompt': prompt, 'kind': 'detail'}, topic=cur['topic'], fallback_idx=len(items) + 1)
        items.append(new_it)
        return _finalize_path({
            'topic': cur['topic'],
            'created_turn': cur['created_turn'],
            'updated_turn': cur['updated_turn'],
            'current_id': new_it['id'],
            'items': items,
        }), arch

    if act == 'reset':
        for it in items:
            it['status'] = 'todo'
            it['covered_turns'] = []
            it['checked_count'] = 0
            it['correct_count'] = 0
            it['missed_count'] = 0
            it['user_marked'] = False
            it['last_turn'] = 0
        return _finalize_path({
            'topic': cur['topic'],
            'created_turn': cur['created_turn'],
            'updated_turn': cur['updated_turn'],
            'current_id': items[0]['id'] if items else '',
            'items': items,
        }), arch

    raise ValueError('unknown learning path action')


def ensure_path_followups(
    model_followups: Any,
    path: Optional[Dict[str, Any]],
    *,
    limit: int = MAX_FOLLOWUPS,
) -> Tuple[List[str], List[Dict[str, str]]]:
    """Guarantee Keep learning chips drive the active topic roadmap to 100% mastery.

    Returns (followup_strings, followup_items) where followup_items carries the
    matching roadmap item id, title, role ('review'|'next'|'check'|'recap'|'connect')
    and status so the UI can show clear guidance and pass item_id back on click.
    """
    norm_path = normalize_path(path)
    if norm_path is None:
        return [], []
    steps = next_steps(norm_path, limit=limit)
    raw_list = model_followups if isinstance(model_followups, (list, tuple)) else []
    cleaned_model: List[str] = []
    seen_model = set()
    for q in raw_list:
        if not isinstance(q, str):
            continue
        s = _clean_text(q, MAX_PROMPT_CHARS)
        if not s or _GENERIC_FILLER_RE.match(s):
            continue
        if s.casefold() in seen_model:
            continue
        seen_model.add(s.casefold())
        cleaned_model.append(s)

    summary = norm_path['summary']
    items_out: List[Dict[str, str]] = []
    used_prompts = set()
    used_item_ids = set()

    def add_item(prompt: str, item_id: str = '', title: str = '', role: str = 'next', status: str = 'todo') -> None:
        p = _clean_text(prompt, MAX_PROMPT_CHARS)
        if not p or p.casefold() in used_prompts or len(items_out) >= limit:
            return
        if item_id and item_id in used_item_ids:
            return
        used_prompts.add(p.casefold())
        if item_id:
            used_item_ids.add(item_id)
        items_out.append({
            'text': p,
            'item_id': item_id,
            'title': title,
            'role': role,
            'status': status,
        })

    # Always surface prioritized roadmap steps first when gaps remain (review -> todo -> check)
    # so the learner can systematically go through every single subtopic. If Pi wrote a
    # sharper learner-voice question that targets that exact subtopic, reuse Pi's phrasing!
    if not summary['all_mastered']:
        for st in steps:
            chosen_text = st['prompt']
            if st['id'] and st['role'] in ('next', 'review'):
                for mq in cleaned_model:
                    midx = match_item_index(norm_path, text=mq)
                    if midx is not None and norm_path['items'][midx]['id'] == st['id']:
                        chosen_text = mq
                        break
            add_item(chosen_text, item_id=st['id'], title=st['title'], role=st['role'], status=st['status'])
            if len(items_out) >= limit:
                break
        # Fill any remaining slot with a sharp non-filler model question that doesn't target a mastered item.
        if len(items_out) < limit:
            for mq in cleaned_model:
                midx = match_item_index(norm_path, text=mq)
                if midx is not None:
                    matched = norm_path['items'][midx]
                    if matched['status'] == 'mastered' or matched['id'] in used_item_ids:
                        continue
                    add_item(mq, item_id=matched['id'], title=matched['title'],
                             role=('review' if matched['status'] == 'needs_review' else ('check' if matched['status'] == 'covered' else 'next')),
                             status=matched['status'])
                else:
                    add_item(mq, item_id='', title='', role='connect', status='')
                if len(items_out) >= limit:
                    break
    else:
        # Topic is 100% mastered: prefer Pi's topic-specific extension questions alongside recap.
        for st in steps[:2]:
            add_item(st['prompt'], item_id='', title=st['title'], role=st['role'], status='mastered')
        for mq in cleaned_model:
            if len(items_out) >= limit:
                break
            add_item(mq, item_id='', title='', role='connect', status='mastered')
        for st in steps[2:]:
            if len(items_out) >= limit:
                break
            add_item(st['prompt'], item_id='', title=st['title'], role=st['role'], status='mastered')

    return [x['text'] for x in items_out], items_out


def build_context(path: Optional[Dict[str, Any]], *, user_text: str = '', clicked_item_id: str = '') -> str:
    """Compact private tail instruction block for Pi (keeps static system prompt cache hot)."""
    norm = normalize_path(path)
    if norm is None:
        return (
            '[Keep learning roadmap - private instruction for this turn; never mention this block]\n'
            'No topic roadmap is active in this chat yet. '
            'If the learner is asking to learn, explain or explore a topic (for example photosynthesis, recursion, French Revolution, etc.), '
            'include one [[PATH]] block with "action":"init" and 6-10 ordered subtopics covering everything needed to truly understand the topic '
            '(core ideas, key parts/mechanisms, limiting factors/edge cases, common misconceptions, and real-world applications or connections). '
            'Mark the subtopic(s) thoroughly taught in this reply as "covered" and all others as "todo". '
            'Write each item\'s "prompt" in the learner\'s voice (short, plain text, under 140 chars). '
            'Align your [[FOLLOWUP]] questions with the next uncovered subtopics. '
            'Skip [[PATH]] and [[FOLLOWUP]] for greetings, small talk, thanks, or pure single-number factual lookups.'
        )
    s = norm['summary']
    lines = [
        '[Active learning path - private state for this turn; never recite or mention this block]',
        'Topic: %s | Progress: %d/%d covered, %d/%d mastered, %d to review, %d remaining.' % (
            norm['topic'], s['covered'], s['total'], s['mastered'], s['total'], s['needs_review'], s['remaining']),
    ]
    if clicked_item_id:
        lines.append('Learner selected roadmap item id: %s' % slugify_id(clicked_item_id, ''))
    for it in norm['items']:
        extra = ''
        if it.get('missed_count'):
            extra = ' [missed %d]' % it['missed_count']
        elif it.get('correct_count'):
            extra = ' [verified]'
        lines.append('- [%s] (%s) %s%s' % (it['id'], it['status'], it['title'], extra))
    if s['all_mastered']:
        lines.append(
            'All subtopics are mastered. Emit [[PATH]] with "action":"update" only if adding a new extension subtopic ("add"). '
            'In [[FOLLOWUP]], offer a final mixed mastery check, a compact summary/flashcards, or the best next related topic. '
            'If the learner clearly switched to a brand-new major topic, emit [[PATH]] with "action":"init" for the new topic.'
        )
    else:
        lines.append(
            'Update [[PATH]] with "action":"update" and "topic":"%s": mark every subtopic thoroughly taught in THIS reply as "covered" '
            '(use "mastered" only if the learner actually answered/explained it correctly), set "current" to the active id, and use "add" only if '
            'the learner raised a genuinely missing subtopic. '
            'In [[FOLLOWUP]], ALWAYS choose 2-3 specific questions targeting the highest-priority needs_review, todo, or unchecked covered items '
            'above so the learner covers and verifies 100%% of %s; never repeat already-mastered questions or generic filler. '
            'If the learner clearly switched to a brand-new major topic, emit [[PATH]] with "action":"init" for the new topic.'
            % (norm['topic'], norm['topic'])
        )
    return '\n'.join(lines)


def path_instructions() -> str:
    """Protocol instructions describing the [[PATH]] block for learning_blocks._BLOCK_INSTRUCTIONS."""
    return (
        'PATH: Whenever the learner starts studying a topic (for example "photosynthesis"), include one [[PATH]] block at the end of the reply '
        'so Zivo can guide them through everything needed to master it across turns. '
        'On the first turn of a topic (or when switching to a brand-new major topic), use "action":"init" with 6-10 ordered subtopics covering '
        'fundamentals, mechanisms, key details/edge cases, common misconceptions and applications/connections: '
        '{"topic":"Photosynthesis","action":"init","current":"overview","items":['
        '{"id":"overview","title":"Purpose and overall equation","status":"covered","kind":"core","prompt":"Walk me through what photosynthesis does and its overall equation."},'
        '{"id":"structure","title":"Leaf and chloroplast structure","status":"todo","kind":"core","prompt":"Explain the parts of a leaf and chloroplast where photosynthesis happens."}'
        ']}. '
        'Valid statuses are todo, in_progress, covered, needs_review, mastered. Valid kinds are core, detail, misconception, application, connection. '
        'On later turns of the same topic, emit a compact update instead of repeating all items: '
        '{"topic":"Photosynthesis","action":"update","current":"structure","updates":[{"id":"structure","status":"covered"}],"add":[]}. '
        'Skip [[PATH]] for greetings, small talk, thanks or one-line factual lookups. Never mention the roadmap markup, IDs or JSON in spoken text.'
    )
