#!/usr/bin/env python3
"""Zivo text policy: no em dashes or en dashes anywhere in the app or its docs.

Scans every tracked/untracked non-ignored text file for U+2014 (em dash),
U+2013 (en dash), U+2015 (horizontal bar), U+2012 (figure dash) and their HTML
entities (named or numeric, case-insensitive), then checks that the runtime
sanitizer removes them from model output. Source deliberately builds forbidden
characters with chr() and numeric entities so this file itself never contains one.
"""
from __future__ import annotations
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from learning_blocks import strip_long_dashes

FORBIDDEN_CODES = {0x2014: 'em dash', 0x2013: 'en dash', 0x2015: 'horizontal bar', 0x2012: 'figure dash'}
ENTITY_RE = re.compile(
    r'&(?:mdash|ndash|horbar);|&#0*(?:8210|8211|8212|8213);|&#x0*201[2-5];',
    re.IGNORECASE,
)
BINARY_EXT = ('.wav', '.aiff', '.png', '.whl', '.gz', '.npz', '.dylib', '.bin', '.jpg', '.jpeg', '.webp', '.pdf', '.woff', '.woff2', '.ttf', '.ico')


def text_problems(text: str) -> list[str]:
    problems = []
    for code, label in FORBIDDEN_CODES.items():
        n = text.count(chr(code))
        if n:
            problems.append('%s x%d' % (label, n))
    n = len(ENTITY_RE.findall(text))
    if n:
        problems.append('dash entity x%d' % n)
    return problems


def candidate_files():
    try:
        listed = subprocess.check_output(
            ['git', 'ls-files', '--cached', '--others', '--exclude-standard'],
            cwd=str(ROOT), text=True,
        ).splitlines()
    except Exception:
        listed = []
        for dirpath, dirnames, filenames in os.walk(ROOT):
            dirnames[:] = [d for d in dirnames if d not in ('.git', '.venv', 'node_modules', 'work')]
            for name in filenames:
                listed.append(str(Path(dirpath, name).relative_to(ROOT)))
    for rel in sorted(set(listed)):
        if rel.endswith(BINARY_EXT):
            continue
        if rel.startswith('web/vendor/'):
            continue
        yield rel


def main() -> int:
    hits = []
    scanned = 0
    for rel in candidate_files():
        p = ROOT / rel
        if not p.is_file():
            continue
        try:
            raw = p.read_bytes()
        except Exception:
            continue
        if b'\x00' in raw[:2000] or rel.endswith(BINARY_EXT):
            continue
        try:
            text = raw.decode('utf-8')
        except Exception:
            continue
        scanned += 1
        problems = text_problems(text)
        if problems:
            hits.append((rel, ', '.join(problems)))
    em = chr(0x2014); en = chr(0x2013); bar = chr(0x2015)
    sample = 'Alpha ' + em + ' beta ' + en + ' 90' + em + 'done ' + bar + ' tail'
    cleaned = strip_long_dashes(sample)
    if any(chr(c) in cleaned for c in FORBIDDEN_CODES):
        hits.append(('learning_blocks.strip_long_dashes()', 'long dash survived sanitizer'))
    if 'Alpha - beta - 90 - done - tail' != cleaned:
        hits.append(('learning_blocks.strip_long_dashes()', 'unexpected normalization: %r' % (cleaned,)))
    if strip_long_dashes('well-known 480x300') != 'well-known 480x300':
        hits.append(('learning_blocks.strip_long_dashes()', 'plain hyphen changed'))
    if hits:
        print('FAIL  long-dash policy:')
        for rel, why in hits:
            print('  - %s: %s' % (rel, why))
        return 1
    print('PASS  zero em/en dashes in %d text files; runtime sanitizer verified' % scanned)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
