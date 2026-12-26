"""Live code-language registry for Zivo code checks.

The language list comes from LeetCode's own public GraphQL ``languageList`` at
runtime and is cached in-process with a short TTL.  A small bundled snapshot of
the same list is used only when the live request is unavailable so the chooser
still works offline.  The frontend never hardcodes a language list: it reads
``GET /api/learning/code_languages``.

Canonical names match LeetCode's ``verboseName`` labels (``C++``, ``Java``,
``Python3``, ``JavaScript``, ``TypeScript``, ``C#``, ``Go``, ``Rust`` ...),
plus generic ``SQL`` for existing SQLite-compatible SQL cards.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

LEETCODE_GRAPHQL_URL = 'https://leetcode.com/graphql'
LANGUAGE_QUERY = 'query { languageList { id name verboseName } }'

# Same order and labels as LeetCode's public languageList response.  Used only
# when the live request fails (offline / sandbox / rate limit).
_FALLBACK_ROWS: Tuple[Tuple[str, str], ...] = (
    ('cpp', 'C++'),
    ('java', 'Java'),
    ('python3', 'Python3'),
    ('python', 'Python'),
    ('javascript', 'JavaScript'),
    ('typescript', 'TypeScript'),
    ('csharp', 'C#'),
    ('c', 'C'),
    ('golang', 'Go'),
    ('kotlin', 'Kotlin'),
    ('swift', 'Swift'),
    ('rust', 'Rust'),
    ('ruby', 'Ruby'),
    ('php', 'PHP'),
    ('dart', 'Dart'),
    ('scala', 'Scala'),
    ('elixir', 'Elixir'),
    ('erlang', 'Erlang'),
    ('racket', 'Racket'),
    ('bash', 'Bash'),
    ('mysql', 'MySQL'),
    ('mssql', 'MS SQL Server'),
    ('postgresql', 'PostgreSQL'),
    ('oraclesql', 'Oracle'),
    ('pythondata', 'Pandas'),
)

# Generic SQL (SQLite dialect) is kept alongside LeetCode's SQL dialects so
# existing SQL cards and aliases keep working.
EXTRA_LANGUAGES: Tuple[str, ...] = ('SQL',)

_STATIC_ALIASES: Dict[str, str] = {
    'c++': 'C++', 'cpp': 'C++', 'cplusplus': 'C++', 'cxx': 'C++',
    'java': 'Java',
    'python3': 'Python3', 'py3': 'Python3', 'python 3': 'Python3',
    'python': 'Python', 'py': 'Python', 'python2': 'Python', 'py2': 'Python',
    'javascript': 'JavaScript', 'js': 'JavaScript', 'node': 'JavaScript',
    'nodejs': 'JavaScript', 'node.js': 'JavaScript',
    'typescript': 'TypeScript', 'ts': 'TypeScript',
    'c#': 'C#', 'csharp': 'C#', 'cs': 'C#',
    'c': 'C',
    'go': 'Go', 'golang': 'Go',
    'kotlin': 'Kotlin', 'kt': 'Kotlin',
    'swift': 'Swift',
    'rust': 'Rust', 'rs': 'Rust',
    'ruby': 'Ruby', 'rb': 'Ruby',
    'php': 'PHP',
    'dart': 'Dart',
    'scala': 'Scala',
    'elixir': 'Elixir', 'ex': 'Elixir',
    'erlang': 'Erlang', 'erl': 'Erlang',
    'racket': 'Racket', 'rkt': 'Racket',
    'bash': 'Bash', 'sh': 'Bash', 'shell': 'Bash', 'zsh': 'Bash',
    'mysql': 'MySQL',
    'mssql': 'MS SQL Server', 'ms sql server': 'MS SQL Server',
    'sql server': 'MS SQL Server', 'sqlserver': 'MS SQL Server', 'tsql': 'MS SQL Server',
    'postgresql': 'PostgreSQL', 'postgres': 'PostgreSQL', 'psql': 'PostgreSQL',
    'oracle': 'Oracle', 'oraclesql': 'Oracle', 'plsql': 'Oracle',
    'pandas': 'Pandas', 'pythondata': 'Pandas', 'python data': 'Pandas',
    'sql': 'SQL', 'sqlite': 'SQL', 'sequel': 'SQL', 'ansi sql': 'SQL',
}

# Aliases that are common English words / single letters only count as a
# language when nearby code context makes the intent explicit.
_AMBIGUOUS_KEYS = {'c', 'go'}

_LOCK = threading.RLock()
_CACHE: Dict[str, Any] = {
    'languages': [],
    'aliases': {},
    'source': '',
    'fetched_at': '',
    'expires': 0.0,
    'live_ts': 0.0,
}


def _norm_key(value: Any) -> str:
    return re.sub(r'\s+', ' ', str(value or '').strip().lower())


def _env_float(name: str, default: float, minimum: float = 0.1) -> float:
    try:
        val = float(str(os.environ.get(name, '') or default))
        if val != val or val < minimum:
            return default
        return val
    except (TypeError, ValueError):
        return default


def _live_enabled() -> bool:
    raw = str(os.environ.get('ZIVO_CODE_LANGS_LIVE', '') or '').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _fetch_live_rows(timeout: float) -> Optional[List[Tuple[str, str]]]:
    url = str(os.environ.get('ZIVO_CODE_LANGS_URL', '') or LEETCODE_GRAPHQL_URL).strip()
    req = urllib.request.Request(
        url,
        data=json.dumps({'query': LANGUAGE_QUERY}).encode('utf-8'),
        headers={
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'User-Agent': 'ZivoTutor/1.0 (code language list)',
            'Referer': 'https://leetcode.com/problemset/',
        },
        method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(256 * 1024)
        data = json.loads(raw.decode('utf-8', 'replace'))
        rows = ((data or {}).get('data') or {}).get('languageList')
        if not isinstance(rows, list):
            return None
        out: List[Tuple[str, str]] = []
        seen = set()
        for item in rows[:120]:
            if not isinstance(item, dict):
                continue
            name = str(item.get('verboseName') or '').strip()
            slug = str(item.get('name') or '').strip()
            if not name:
                continue
            key = name.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append((slug, name))
        if len(out) < 5:
            return None
        return out
    except Exception:
        return None


def _build_state(rows: List[Tuple[str, str]], source: str, now_ts: float, now_iso: str,
                 expires: float) -> Dict[str, Any]:
    languages: List[str] = []
    aliases: Dict[str, str] = dict(_STATIC_ALIASES)
    for slug, name in rows:
        if name not in languages:
            languages.append(name)
        aliases[_norm_key(name)] = name
        if slug:
            aliases[_norm_key(slug)] = name
    for extra in EXTRA_LANGUAGES:
        if extra not in languages:
            languages.append(extra)
        aliases[_norm_key(extra)] = extra
    return {
        'languages': languages,
        'aliases': aliases,
        'source': source,
        'fetched_at': now_iso,
        'expires': expires,
        'live_ts': now_ts if source == 'leetcode-live' else _CACHE.get('live_ts', 0.0),
    }


def _ensure_loaded(force: bool = False) -> Dict[str, Any]:
    now_ts = time.time()
    with _LOCK:
        if not force and _CACHE['languages'] and now_ts < float(_CACHE.get('expires') or 0):
            return _CACHE
        ttl = _env_float('ZIVO_CODE_LANGS_TTL', 21600.0, minimum=1.0)
        timeout = _env_float('ZIVO_CODE_LANGS_TIMEOUT', 2.5, minimum=0.2)
        rows: Optional[List[Tuple[str, str]]] = None
        if _live_enabled():
            rows = _fetch_live_rows(timeout)
        now_iso = _now_iso()
        if rows:
            state = _build_state(rows, 'leetcode-live', now_ts, now_iso, now_ts + ttl)
        else:
            # Retry the live endpoint sooner than the full TTL after a fallback.
            state = _build_state(list(_FALLBACK_ROWS), 'fallback', now_ts, now_iso,
                                 now_ts + min(ttl, 300.0))
        _CACHE.update(state)
        return _CACHE


def reset_cache() -> None:
    """Clear the in-process language cache (used by tests)."""
    with _LOCK:
        _CACHE.update({
            'languages': [], 'aliases': {}, 'source': '', 'fetched_at': '',
            'expires': 0.0, 'live_ts': 0.0,
        })


def refresh() -> Dict[str, Any]:
    return _ensure_loaded(force=True)


def languages() -> List[str]:
    return list(_ensure_loaded()['languages'])


def fallback_languages() -> List[str]:
    out = [name for _, name in _FALLBACK_ROWS]
    for extra in EXTRA_LANGUAGES:
        if extra not in out:
            out.append(extra)
    return out


def info() -> Dict[str, Any]:
    state = _ensure_loaded()
    return {
        'languages': list(state['languages']),
        'source': state['source'],
        'fetched_at': state['fetched_at'],
        'count': len(state['languages']),
        'extra_languages': list(EXTRA_LANGUAGES),
    }


def is_language(value: Any) -> bool:
    return bool(canonical_language(value))


def _current_aliases(load: bool = True) -> Dict[str, str]:
    cached = _CACHE.get('aliases') if _CACHE.get('languages') else None
    if cached:
        return cached
    if not load:
        aliases = dict(_STATIC_ALIASES)
        for extra in EXTRA_LANGUAGES:
            aliases[_norm_key(extra)] = extra
        return aliases
    return _ensure_loaded().get('aliases') or {}


def canonical_language(value: Any) -> str:
    """Map a language name, slug or common alias to its canonical label."""
    raw = str(value or '').strip()
    if not raw:
        return ''
    key = _norm_key(raw)
    # Fast path for every known LeetCode label/alias, without touching the network.
    if key in _STATIC_ALIASES:
        return _STATIC_ALIASES[key]
    state = _ensure_loaded()
    aliases = state.get('aliases') or {}
    lang = aliases.get(key)
    if lang:
        return str(lang)
    # Case-insensitive fallback for any live LeetCode verbose name.
    for known in state.get('languages') or []:
        if _norm_key(known) == key:
            return str(known)
    return ''


def _detect_regex(aliases: Dict[str, str]) -> re.Pattern:
    keys = [k for k in aliases if k and k not in _AMBIGUOUS_KEYS]
    keys.sort(key=lambda k: (-len(k), k))
    body = '|'.join(re.escape(k) for k in keys)
    # Keep language tags like C++ and C# intact at word boundaries.
    return re.compile(r'(?<![a-z0-9_+#])(?:' + body + r')(?![a-z0-9_+#])')


def _detect_ambiguous(low: str) -> Optional[str]:
    for key, lang in (('go', 'Go'), ('c', 'C')):
        if not re.search(r'(?:^|[^a-z0-9_+#])' + re.escape(key) + r'(?:[^a-z0-9_+#]|$)', low):
            continue
        ctx = (
            r'\b(?:in|using|with|for|my|this|that|the|a|an|another|next|new)\s+' + key + r'\b'
            r'|\b' + key + r'\s+(?:code|snippet|function|query|program|check|review|fix|practice|exercise|problem|language)\b'
            r'|\b(?:practice|practicing|learn|learning|write|writing|fix|fixing|check|checking|review|reviewing|try|trying)\s+' + key + r'\b'
            r'|^' + key + r'\s+(?:code|snippet|function|query|program|check|review|fix|exercise|problem)\b'
        )
        if re.search(ctx, low):
            return lang
    return None


def detect_language(text: Any) -> str:
    """Return the canonical language named in a learner message, or ''."""
    low = re.sub(r'\s+', ' ', str(text or '')).strip().lower()
    if not low:
        return ''
    # Use the loaded live map when available; otherwise static aliases cover
    # every current LeetCode label without adding network latency to chat.
    aliases = _current_aliases(load=False)
    match = _detect_regex(aliases).search(low)
    if match:
        return str(aliases.get(match.group(0), ''))
    amb = _detect_ambiguous(low)
    return amb or ''


def alias_map() -> Dict[str, str]:
    return dict(_ensure_loaded().get('aliases') or {})
