#!/usr/bin/env python3
"""MCP server tests for zivo_mcp.py.

Spins up a fake Zivo HTTP API, launches zivo_mcp.py as a real stdio MCP server
subprocess, and drives it with the official MCP ClientSession: initialize,
tools/list, tools/call (every tool + validation/errors/uploads), resources/list,
resources/read (including the session URI template) and prompts/list/get.
Only the MCP SDK and test HTTP fixture are required; no Pi, Postgres or Chrome.
"""
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parent
SERVER_SCRIPT = ROOT / 'zivo_mcp.py'
REQUESTS = []
REQ_LOCK = threading.Lock()
ASYNC_JOBS = {}
_JOB_COUNTER = [0]


def _queue_job(status, *, result=None, error=None, raw=None, ctype=None):
    _JOB_COUNTER[0] += 1
    jid = 'job-%d' % _JOB_COUNTER[0]
    ASYNC_JOBS[jid] = {'status': status, 'result': result, 'error': error, 'raw': raw, 'ctype': ctype}
    return jid


def _chat_payload(body, text, sid):
    return {
        'ok': True, 'session_id': sid, 'transcript': text, 'reply': 'Ice floats because it is less dense than water.',
        'quiz': {'question': 'Why?', 'options': ['a', 'b', 'c', 'd'], 'answer': 1, 'explanation': 'Open lattice.'},
        'diagram': '<svg/>', 'diagram_engine': 'pi-pending', 'diagram_job': 'job-1', 'diagram_recovery': True, 'audio_b64': 'SHOULD_BE_STRIPPED',
        'speech_timing': {'duration': 1.2}, 'reasoning_effort': body.get('reasoning_effort') or 'high',
        'reasoning_why': 'because', 'reasoning_mode': 'auto', 'sources': [{'url': 'https://example.org', 'site': 'example.org', 'title': 'Example'}],
        'blocks': [{'type': 'flashcards', 'cards': [{'front': 'F1', 'back': 'B1'}, {'front': 'F2', 'back': 'B2'}]}],
        'review_items': [{'id': 11, 'kind': 'quiz', 'reps': 0}], 'tools_used': [], 'compactions': [],
        'dictation': None, 'memory': {'profile_updated': [], 'memories_added': []},
        'timings': {'llm_sec': 1.0}, 'usage': {'totalTokens': 12}, 'user_message_id': 43, 'assistant_message_id': 44,
        'session_title': 'Why does ice float?', 'text_only': True, 'raw_secret': 'hidden',
    }

SESSIONS = [
    {'id': 'sess-alpha', 'title': 'Why does ice float?', 'preview': 'Ice floats because...', 'message_count': 3,
     'created_at': '2026-12-18T09:00:00+00:00', 'updated_at': '2026-12-18T09:05:00+00:00'},
    {'id': 'sess-beta', 'title': 'Photosynthesis', 'preview': 'Plants make sugar...', 'message_count': 2,
     'created_at': '2026-12-17T09:00:00+00:00', 'updated_at': '2026-12-17T09:05:00+00:00'},
]
MESSAGES = [
    {'id': 40, 'turn_index': 1, 'role': 'user', 'content': 'Why does ice float?'},
    {'id': 41, 'turn_index': 1, 'role': 'assistant', 'content': 'Ice floats because water expands when it freezes.',
     'quiz': {'question': 'Why is ice less dense?', 'options': ['A', 'B', 'C', 'D'], 'answer': 1, 'explanation': 'Open lattice.'},
     'blocks': [{'type': 'flashcards', 'cards': [{'front': 'F1', 'back': 'B1'}, {'front': 'F2', 'back': 'B2'}]}],
     'sources': [], 'review_items': [{'id': 11, 'kind': 'quiz', 'reps': 0}]},
    {'id': 42, 'turn_index': 2, 'role': 'user', 'content': 'Quiz me'},
]
PROFILE = {'name': 'Asha', 'location': 'Pune', 'profession': 'Physics teacher', 'about': '', 'onboarded': True}
MEMORIES = [{'id': 7, 'text': 'Prefers one concrete example.', 'kind': 'preference', 'source': 'manual'}]
LIBRARY_ITEMS = [
    {'id': '1-flashcards', 'message_id': 1, 'session_id': 'sess-alpha', 'session_title': 'Mitosis', 'type': 'flashcards',
     'label': 'Flashcards', 'title': 'Mitosis cards', 'preview': 'Prophase, metaphase', 'meta': '4 cards'},
    {'id': '2-quiz', 'message_id': 2, 'session_id': 'sess-beta', 'session_title': 'Photosynthesis', 'type': 'quiz',
     'label': 'Quick checks', 'title': 'Why do plants need light?', 'preview': 'Light-dependent reactions produce ATP and NADPH.', 'meta': '4 choices'},
    {'id': '3-flashcards', 'message_id': 3, 'session_id': 'sess-beta', 'session_title': 'Photosynthesis', 'type': 'flashcards',
     'label': 'Flashcards', 'title': 'Light reactions', 'preview': 'ATP and NADPH', 'meta': '3 cards'},
]
HEALTH = {
    'ok': True, 'llm_runner': 'pi', 'llm': 'deepseek-v4.1-flash', 'reasoning': 'smart-auto', 'pi_tutor': True,
    'pi_diagram': True, 'web_research': True, 'review_queue': True, 'history': True, 'live_listening': True,
    'asr': 'parakeet', 'tts': 'kokoro', 'uploads': True, 'code_review': True, 'database': {'ok': True, 'sessions': 2, 'messages': 5},
    'cache': {'prompt_tokens': 10}, 'pi_cache': {'tokens': 10}, 'secret_internal_key': 'do-not-leak', 'unrelated': 'hidden',
}


class _Upstream(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def _record(self):
        parsed = urlparse(self.path)
        n = int(self.headers.get('Content-Length', '0') or 0)
        raw = self.rfile.read(n) if n else b''
        body = None
        ctype = str(self.headers.get('Content-Type') or '')
        if raw and 'json' in ctype:
            try:
                body = json.loads(raw.decode('utf-8'))
            except ValueError:
                body = None
        rec = {'method': self.command, 'path': parsed.path, 'query': parse_qs(parsed.query),
               'headers': {k.lower(): v for k, v in self.headers.items()}, 'raw': raw,
               'json': body, 'ctype': ctype}
        with REQ_LOCK:
            REQUESTS.append(rec)
        return rec

    def _send(self, code, payload):
        raw = json.dumps(payload).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _handle(self):
        rec = self._record()
        method, path, q = rec['method'], rec['path'], rec['query']
        body = rec['json'] if isinstance(rec['json'], dict) else {}
        if method == 'GET' and (path.startswith('/api/eta/jobs/') or path.startswith('/api/jobs/')):
            jid = path.rsplit('/', 1)[-1]
            entry = ASYNC_JOBS.get(jid)
            if entry is None:
                return self._send(404, {'ok': False, 'error': 'job not found'})
            if entry.get('raw') is not None:
                raw = entry['raw']
                self.send_response(200)
                self.send_header('Content-Type', entry.get('ctype') or 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            job = {'id': jid, 'status': entry['status']}
            if entry.get('result') is not None:
                job['result'] = entry['result']
            if entry.get('error'):
                job['error'] = entry['error']
            return self._send(200, {'ok': True, 'job': job})
        if method == 'GET' and path == '/api/health':
            return self._send(200, HEALTH)
        if method == 'GET' and path == '/api/sessions':
            return self._send(200, {'ok': True, 'sessions': SESSIONS})
        if method == 'GET' and path == '/api/sessions/sess-alpha':
            return self._send(200, {'ok': True, 'session': SESSIONS[0], 'messages': MESSAGES})
        if method == 'GET' and path.startswith('/api/sessions/'):
            return self._send(404, {'ok': False, 'error': 'chat not found'})
        if method == 'PATCH' and path.startswith('/api/sessions/'):
            sid = path.rsplit('/', 1)[-1]
            return self._send(200, {'ok': True, 'session': {'id': sid, 'title': body.get('title')}})
        if method == 'DELETE' and path.startswith('/api/sessions/'):
            return self._send(200, {'ok': True, 'id': path.rsplit('/', 1)[-1], 'deleted': True})
        if method == 'GET' and path == '/api/documents':
            return self._send(200, {'ok': True, 'documents': [{'id': 'doc-alpha', 'filename': 'photosynthesis.txt', 'format': 'txt', 'chars': 12,
                                                               'preview': 'Photosynthesis', 'collection_id': 3, 'collection_name': 'Biology', 'pinned': False, 'ocr_confidence': None, 'meta': {}}],
                                    'total': 1, 'limit': int((q.get('limit') or ['50'])[0]), 'offset': 0,
                                    'collections': [{'id': 3, 'name': 'Biology', 'document_count': 1}],
                                    'quota': {'docs': 1, 'chars': 12, 'max_docs': 200, 'max_chars': 20000000}})
        if method == 'GET' and path == '/api/documents/doc-alpha':
            return self._send(200, {'ok': True, 'document': {'id': 'doc-alpha', 'filename': 'photosynthesis.txt', 'format': 'txt', 'chars': 12,
                                                              'text': 'Photosynthesis text.', 'preview': 'Photosynthesis', 'meta': {}}})
        if method == 'GET' and path == '/api/documents/doc-long':
            return self._send(200, {'ok': True, 'document': {'id': 'doc-long', 'filename': 'long.txt', 'format': 'txt', 'chars': 45000,
                                                              'text': 'x' * 45000, 'preview': 'xxx', 'meta': {}}})
        if method == 'GET' and path.startswith('/api/documents/'):
            return self._send(404, {'ok': False, 'error': 'document not found'})
        if method == 'DELETE' and path == '/api/documents/doc-alpha':
            return self._send(200, {'ok': True, 'id': 'doc-alpha', 'deleted': True})
        if method == 'POST' and path in ('/api/upload', '/api/upload/async'):
            if not rec['raw']:
                return self._send(400, {'ok': False, 'error': 'missing file data'})
            final = {'ok': True, 'id': 'att-1', 'filename': (q.get('filename') or ['file.txt'])[0],
                     'chars': len(rec['raw'].decode('utf-8', 'replace')), 'preview': rec['raw'][:20].decode('utf-8', 'replace'),
                     'truncated': False, 'format': 'txt', 'bytes': len(rec['raw']),
                     'document_id': 'doc-alpha', 'durable': True, 'deduped': False, 'ocr_confidence': None}
            jid = _queue_job('succeeded', result={'ok': True, 'status': 200, 'response': final})
            return self._send(202, {'ok': True, 'kind': 'document', 'job_id': jid, 'status': 'queued'})
        if method == 'POST' and path == '/api/chat/async':
            text = str(body.get('text') or '')
            if 'force-fail' in text:
                jid = _queue_job('failed', error='Pi tutor failed: test outage')
                return self._send(202, {'ok': True, 'job_id': jid, 'status': 'queued'})
            if 'force-html' in text:
                jid = _queue_job('succeeded', raw=b'<html><body>not a zivo response</body></html>', ctype='text/html; charset=utf-8')
                return self._send(202, {'ok': True, 'job_id': jid, 'status': 'queued'})
            if 'force-empty' in text:
                jid = _queue_job('succeeded', raw=b'', ctype='application/json')
                return self._send(202, {'ok': True, 'job_id': jid, 'status': 'queued'})
            if 'force-null' in text:
                jid = _queue_job('succeeded', raw=b'null', ctype='application/json')
                return self._send(202, {'ok': True, 'job_id': jid, 'status': 'queued'})
            sid = body.get('session_id') or 'sess-new-1'
            jid = _queue_job('succeeded', result={'ok': True, 'status': 200, 'response': _chat_payload(body, text, sid)})
            return self._send(202, {'ok': True, 'job_id': jid, 'turn_id': 'turn-%s' % jid, 'status': 'queued'})
        if method == 'POST' and path == '/api/code_review/async':
            final = {'ok': True, 'session_id': body.get('session_id'), 'message_id': body.get('message_id'),
                     'block_index': body.get('block_index'), 'state': {'status': 'solved', 'marked': body.get('marked')},
                     'locked': False}
            jid = _queue_job('succeeded', result={'ok': True, 'status': 200, 'response': final})
            return self._send(202, {'ok': True, 'job_id': jid, 'status': 'queued'})
        if method == 'POST' and path == '/api/writing/analyze/async':
            final = {'ok': True, 'messages': [], 'total_messages': 2, 'has_more': False,
                     'review': {'overall': 'Clear enough.', 'items': []}, 'cached': False}
            jid = _queue_job('succeeded', result={'ok': True, 'status': 200, 'response': final})
            return self._send(202, {'ok': True, 'job_id': jid, 'status': 'queued'})
        if method == 'POST' and path == '/api/plan/generate/async':
            final = {'ok': True, 'plan': {'days_count': body.get('days'), 'minutes_per_day': body.get('minutes_per_day')},
                     'items': [{'id': 9, 'title': 'Generated', 'source': 'plan'}], 'feed': {'path': '/calendar.ics?token=t'}}
            jid = _queue_job('succeeded', result={'ok': True, 'status': 200, 'response': final})
            return self._send(202, {'ok': True, 'job_id': jid, 'status': 'queued'})
        if method == 'POST' and (path == '/api/ops/backup' or (path == '/api/ops/async' and body.get('task') == 'data_backup')):
            final = {'ok': True, 'backup': {'name': 'zivo-backup-test.zivo.tar.gz', 'bytes': 1234, 'counts': {'sessions': 2}}}
            jid = _queue_job('succeeded', result={'ok': True, 'status': 200, 'response': final})
            return self._send(202, {'ok': True, 'job_id': jid, 'status': 'queued'})
        if method == 'POST' and path == '/api/ops/async':
            return self._send(404, {'ok': False, 'error': 'fake upstream: unknown ops task'})
        if method == 'POST' and path == '/api/quiz_packs':
            final = {'ok': True, 'pack': {'id': 5, 'title': body.get('title') or 'Photosynthesis pack',
                                          'topic': body.get('topic') or 'Biology', 'item_count': body.get('count', 5)},
                     'dropped': 0, 'errors': []}
            jid = _queue_job('ready', result=final)
            return self._send(202, {'ok': True, 'status': 'pending', 'job_id': jid})
        if method == 'POST' and path == '/api/chat':
            text = str(body.get('text') or '')
            if 'force-fail' in text:
                return self._send(503, {'ok': False, 'error': 'Pi tutor failed: test outage'})
            if 'force-html' in text:
                raw = b'<html><body>not a zivo response</body></html>'
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            if 'force-empty' in text:
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            if 'force-null' in text:
                raw = b'null'
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            sid = body.get('session_id') or 'sess-new-1'
            return self._send(200, {
                'ok': True, 'session_id': sid, 'transcript': text, 'reply': 'Ice floats because it is less dense than water.',
                'quiz': {'question': 'Why?', 'options': ['a', 'b', 'c', 'd'], 'answer': 1, 'explanation': 'Open lattice.'},
                'diagram': '<svg/>', 'diagram_engine': 'pi-pending', 'diagram_job': 'job-1', 'diagram_recovery': True, 'audio_b64': 'SHOULD_BE_STRIPPED',
                'speech_timing': {'duration': 1.2}, 'reasoning_effort': body.get('reasoning_effort') or 'high',
                'reasoning_why': 'because', 'reasoning_mode': 'auto', 'sources': [{'url': 'https://example.org', 'site': 'example.org', 'title': 'Example'}],
                'blocks': [{'type': 'flashcards', 'cards': [{'front': 'F1', 'back': 'B1'}, {'front': 'F2', 'back': 'B2'}]}],
                'review_items': [{'id': 11, 'kind': 'quiz', 'reps': 0}], 'tools_used': [], 'compactions': [],
                'dictation': None, 'memory': {'profile_updated': [], 'memories_added': []},
                'timings': {'llm_sec': 1.0}, 'usage': {'totalTokens': 12}, 'user_message_id': 43, 'assistant_message_id': 44,
                'session_title': 'Why does ice float?', 'text_only': True, 'raw_secret': 'hidden',
            })
        if method == 'POST' and path == '/api/quiz_answer':
            correct = body.get('answer') == 1
            return self._send(200, {'ok': True, 'session_id': body.get('session_id'), 'message_id': body.get('message_id'),
                                    'answer': body.get('answer'), 'correct': correct, 'correct_answer': 1, 'first_attempt': True,
                                    'attempts': 1, 'item_id': 11, 'last_grade': 'good' if correct else 'again',
                                    'review_summary': {'due_now': 0}})
        if method == 'POST' and path == '/api/code_review':
            return self._send(200, {'ok': True, 'session_id': body.get('session_id'), 'message_id': body.get('message_id'),
                                    'block_index': body.get('block_index'), 'state': {'status': 'solved', 'marked': body.get('marked')},
                                    'locked': False})
        if method == 'GET' and path == '/api/review/summary':
            return self._send(200, {'ok': True, 'summary': {'total_items': 7, 'due_now': 3, 'mastered': 1}})
        if method == 'GET' and path == '/api/review':
            mode = (q.get('mode') or ['due'])[0]
            if mode == 'bad':
                return self._send(400, {'ok': False, 'error': 'mode must be due or all'})
            return self._send(200, {'ok': True, 'mode': mode, 'kind': (q.get('kind') or [''])[0], 'items': [{'id': 11, 'kind': 'quiz', 'prompt': 'Q?'}],
                                    'summary': {'total_items': 7, 'due_now': 3}})
        if method == 'POST' and path == '/api/review/answer':
            correct = body.get('selected') == 2
            return self._send(200, {'ok': True, 'item_id': body.get('item_id'), 'selected': body.get('selected'), 'correct': correct,
                                    'correct_answer': 2, 'explanation': 'Because.', 'grade': 'good' if correct else 'again',
                                    'item': {'id': body.get('item_id'), 'last_grade': 'good' if correct else 'again'}, 'summary': {'due_now': 1}})
        if method == 'POST' and path == '/api/review/grade':
            return self._send(200, {'ok': True, 'item_id': body.get('item_id') or 12, 'grade': body.get('grade'), 'is_correct': body.get('grade') in ('good', 'easy'),
                                    'item': {'id': body.get('item_id') or 12, 'last_grade': body.get('grade'), 'reps': 1}, 'summary': {'due_now': 0}})
        if method == 'GET' and path == '/api/mastery':
            return self._send(200, {'ok': True, 'mastery': {'totals': {'total': 7}, 'topics': [{'topic': 'Physics', 'total': 7}], 'recent': []}})
        if method == 'GET' and path == '/api/library':
            return self._send(200, {'ok': True, 'items': LIBRARY_ITEMS, 'counts': {'flashcards': 2, 'quiz': 1}, 'total_items': 3})
        if method == 'GET' and path == '/api/insights':
            return self._send(200, {'ok': True, 'totals': {'messages': 5, 'study_blocks': 2}, 'week': {'days': []}})
        if method == 'GET' and path == '/api/profile':
            return self._send(200, {'ok': True, 'profile': PROFILE, 'memories': MEMORIES})
        if method == 'POST' and path == '/api/profile':
            fields = {k: v for k, v in body.items() if k in ('name', 'location', 'profession', 'about')}
            if not fields or any(not isinstance(v, str) or not v.strip() for v in fields.values()):
                return self._send(400, {'ok': False, 'error': 'no non-empty profile fields provided'})
            merged = dict(PROFILE); merged.update(fields); merged['onboarded'] = True
            return self._send(200, {'ok': True, 'profile': merged, 'memories': MEMORIES})
        if method == 'POST' and path == '/api/memories':
            return self._send(200, {'ok': True, 'memory': {'id': 8, 'text': body.get('text'), 'kind': body.get('kind')}, 'created': True, 'memories': MEMORIES + [{'id': 8}]})
        if method == 'DELETE' and path == '/api/memories/7':
            return self._send(200, {'ok': True, 'id': 7, 'deleted': True, 'memories': []})
        if method == 'GET' and path == '/api/writing':
            return self._send(200, {'ok': True, 'messages': [], 'total_messages': 2, 'has_more': False, 'review': None, 'cached': False})
        if method == 'POST' and path == '/api/writing/analyze':
            return self._send(200, {'ok': True, 'messages': [], 'total_messages': 2, 'has_more': False,
                                    'review': {'overall': 'Clear enough.', 'items': []}, 'cached': False})
        if method == 'POST' and path == '/api/quiz_packs':
            return self._send(200, {'ok': True, 'pack': {'id': 5, 'title': body.get('title') or 'Photosynthesis pack',
                                                         'topic': body.get('topic') or 'Biology', 'item_count': body.get('count', 5)},
                                    'dropped': 0, 'errors': []})
        if method == 'POST' and path == '/api/diagram_job':
            return self._send(200, {'ok': True, 'id': 'job-test-1', 'job_id': 'job-test-1', 'status': 'pending'})
        if method == 'GET' and path == '/api/diagram_job':
            jid = (q.get('id') or [''])[0]
            if jid == 'missing':
                return self._send(404, {'ok': False, 'error': 'diagram job not found or expired'})
            return self._send(200, {'ok': True, 'id': jid, 'status': 'ready', 'diagram': '<svg/>', 'engine': 'pi', 'error': None, 'elapsed': 1.2})
        if method == 'GET' and path == '/api/plan':
            return self._send(200, {'ok': True, 'items': [{'id': 1, 'title': 'Review cells', 'done': False, 'duration_min': 30},
                                                          {'id': 2, 'title': 'Old item', 'done': True, 'duration_min': 15}],
                                    'lms_feeds': [], 'lms_events': [], 'feed': {'path': '/calendar.ics?token=t'}})
        if method == 'POST' and path == '/api/plan/generate':
            return self._send(200, {'ok': True, 'plan': {'days_count': body.get('days'), 'minutes_per_day': body.get('minutes_per_day')},
                                    'items': [{'id': 9, 'title': 'Generated', 'source': 'plan'}], 'feed': {'path': '/calendar.ics?token=t'}})
        if method == 'POST' and path == '/api/plan':
            return self._send(200, {'ok': True, 'item': {'id': 7, 'title': body.get('title'), 'done': False, **{k: v for k, v in body.items() if k != 'title'}}})
        if method == 'PATCH' and path.startswith('/api/plan/'):
            return self._send(200, {'ok': True, 'item': {'id': int(path.rsplit('/', 1)[-1]), **{k: v for k, v in body.items()}}})
        if method == 'DELETE' and path.startswith('/api/plan/'):
            return self._send(200, {'ok': True, 'id': int(path.rsplit('/', 1)[-1]), 'deleted': True})
        if method == 'POST' and path == '/api/data/backup':
            return self._send(200, {'ok': True, 'backup': {'name': 'zivo-backup-test.zivo.tar.gz', 'bytes': 1234, 'counts': {'sessions': 2}}})
        if method == 'GET' and path == '/api/export/anki':
            import base64 as _b64
            fmt = (q.get('format') or ['apkg'])[0]
            content = b'front\tback\n' if fmt == 'tsv' else b'PK-APKG-TEST'
            return self._send(200, {'ok': True, 'format': fmt, 'scope': (q.get('scope') or ['all'])[0],
                                    'topic': (q.get('topic') or [None])[0], 'session_id': (q.get('session_id') or [None])[0],
                                    'filename': 'zivo-anki-test.%s' % fmt, 'bytes': len(content),
                                    'content_b64': _b64.b64encode(content).decode('ascii')})
        if method == 'GET' and path == '/api/events':
            since = int((q.get('since') or ['0'])[0] or 0)
            all_events = [{'id': 1, 'name': 'turn_finished', 'data': {'session_id': 'sess-alpha'}},
                          {'id': 2, 'name': 'review_due', 'data': {'due_now': 3}},
                          {'id': 3, 'name': 'backup_done', 'data': {'backup': 'b.tar.gz'}}]
            name = (q.get('name') or [None])[0]
            rows = [e for e in all_events if e['id'] > since and (not name or e['name'] == name)]
            return self._send(200, {'ok': True, 'events': rows, 'cursor': 3, 'next_since': 3})
        if method == 'GET' and path == '/api/sql/datasets':
            return self._send(200, {'ok': True, 'datasets': [{'name': 'school', 'title': 'School records', 'tables': [{'name': 'students', 'rows': 5}]}]})
        if method == 'POST' and path == '/api/sql/run':
            if 'drop' in str(body.get('sql') or '').lower():
                return self._send(400, {'ok': False, 'error': 'only read-only SELECT queries are allowed'})
            return self._send(200, {'ok': True, 'dataset': body.get('dataset'), 'columns': ['name'], 'rows': [['Asha']],
                                    'row_count': 1, 'truncated': False})
        return self._send(404, {'ok': False, 'error': 'fake upstream: no route for %s %s' % (method, path)})

    def do_GET(self):
        return self._handle()

    def do_POST(self):
        return self._handle()

    def do_PATCH(self):
        return self._handle()

    def do_DELETE(self):
        return self._handle()


def _reset_requests():
    with REQ_LOCK:
        REQUESTS.clear()


def _last_request(method=None, path=None):
    with REQ_LOCK:
        rows = list(REQUESTS)
    for row in reversed(rows):
        if method and row['method'] != method:
            continue
        if path and row['path'] != path:
            continue
        return row
    return None


def _requests_for(method, path):
    with REQ_LOCK:
        return [r for r in REQUESTS if r['method'] == method and r['path'] == path]


def _text(result):
    return ''.join(str(getattr(item, 'text', '')) for item in (getattr(result, 'content', None) or []))


def _is_error(result):
    return bool(getattr(result, 'is_error', getattr(result, 'isError', False)))


def _ok_json(result):
    if _is_error(result):
        raise AssertionError('unexpected tool error: ' + _text(result))
    return json.loads(_text(result))


def _err_text(result):
    if not _is_error(result):
        raise AssertionError('expected tool error, got: ' + _text(result)[:300])
    return _text(result)


class McpServerStdioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.upstream = ThreadingHTTPServer(('127.0.0.1', 0), _Upstream)
        cls.upstream.daemon_threads = True
        cls.upstream_port = cls.upstream.server_address[1]
        cls.thread = threading.Thread(target=cls.upstream.serve_forever, daemon=True)
        cls.thread.start()
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.allowed_dir = Path(cls.tmpdir.name) / 'notes'
        cls.allowed_dir.mkdir()
        cls.allowed_file = cls.allowed_dir / 'photosynthesis.txt'
        cls.allowed_file.write_text('Photosynthesis converts light, water and carbon dioxide into glucose and oxygen.', encoding='utf-8')
        cls.empty_file = cls.allowed_dir / 'empty.txt'
        cls.empty_file.write_bytes(b'')
        cls.outside_dir = tempfile.TemporaryDirectory()
        cls.outside_file = Path(cls.outside_dir.name) / 'outside.txt'
        cls.outside_file.write_text('outside the allowed roots', encoding='utf-8')

    @classmethod
    def tearDownClass(cls):
        cls.upstream.shutdown()
        cls.upstream.server_close()
        cls.thread.join(timeout=2)
        cls.tmpdir.cleanup()
        cls.outside_dir.cleanup()

    def _server_params(self, **extra_env):
        env = dict(os.environ)
        env.update({
            'ZIVO_MCP_URL': 'http://127.0.0.1:%d' % self.upstream_port,
            'ZIVO_MCP_ALLOWED_ROOTS': str(self.allowed_dir),
            'ZIVO_MCP_TIMEOUT': '20',
            'ZIVO_MCP_CHAT_TIMEOUT': '30',
            'ZIVO_MCP_UPLOAD_TIMEOUT': '20',
        })
        env.update(extra_env)
        return StdioServerParameters(command=sys.executable, args=[str(SERVER_SCRIPT), '--transport', 'stdio'], env=env, cwd=str(ROOT))

    async def _with_session(self, scenario, **extra_env):
        params = self._server_params(**extra_env)
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                init = await session.initialize()
                await scenario(session, init)

    def test_initialize_tools_and_read_only_tools(self):
        _reset_requests()

        async def scenario(session, init):
            info = getattr(init, 'server_info', None) or getattr(init, 'serverInfo', None)
            self.assertIsNotNone(info)
            self.assertEqual(getattr(info, 'name', None), 'zivo')
            self.assertIn('Zivo', getattr(init, 'instructions', '') or '')
            listed = await session.list_tools()
            tools = {t.name: t for t in listed.tools}
            expected = {'zivo_chat', 'zivo_attach_file', 'zivo_health', 'zivo_list_sessions', 'zivo_get_session',
                        'zivo_rename_session', 'zivo_delete_session', 'zivo_list_library', 'zivo_get_insights',
                        'zivo_quiz_answer', 'zivo_code_review', 'zivo_review_queue', 'zivo_review_summary',
                        'zivo_review_answer', 'zivo_review_grade', 'zivo_mastery', 'zivo_get_profile',
                        'zivo_update_profile', 'zivo_remember', 'zivo_forget_memory', 'zivo_writing_coach',
                        'zivo_list_documents', 'zivo_get_document', 'zivo_delete_document',
                        'zivo_make_quiz_pack', 'zivo_make_diagram', 'zivo_list_plan', 'zivo_generate_plan',
                        'zivo_add_plan_item', 'zivo_update_plan_item', 'zivo_delete_plan_item', 'zivo_backup_create',
                        'zivo_export_anki', 'zivo_batch_quiz_packs', 'zivo_events_since', 'zivo_job_status',
                        'zivo_list_sql_datasets', 'zivo_sql_query', 'zivo_learning_lesson',
                        'zivo_learning_state', 'zivo_knowledge_spine', 'zivo_calibration_insights',
                        'zivo_proofs_passport', 'zivo_verify_schema', 'zivo_verify_deck',
                        'zivo_review_attempt', 'zivo_oral_recall_grade', 'zivo_learning_action',
                        'zivo_say_back_attempt', 'zivo_exam_review_misses', 'zivo_issue_challenge',
                        'zivo_verify_chain', 'zivo_verify_check', 'zivo_verify_audit'}
            self.assertEqual(set(tools), expected)
            for t in tools.values():
                self.assertTrue((t.description or '').strip(), t.name)
                self.assertTrue(t.title, t.name)
            self.assertTrue(getattr(tools['zivo_health'].annotations, 'read_only_hint', False))
            self.assertTrue(getattr(tools['zivo_delete_session'].annotations, 'destructive_hint', False))
            self.assertTrue(getattr(tools['zivo_delete_document'].annotations, 'destructive_hint', False))
            self.assertTrue(getattr(tools['zivo_list_documents'].annotations, 'read_only_hint', False))
            self.assertTrue(getattr(tools['zivo_get_document'].annotations, 'read_only_hint', False))
            self.assertTrue(getattr(tools['zivo_chat'].annotations, 'open_world_hint', False))
            chat_props = (tools['zivo_chat'].input_schema or {}).get('properties', {})
            self.assertIn('text', chat_props)
            self.assertTrue(chat_props['text'].get('description', ''))
            self.assertIn('session_id', chat_props)
            self.assertIn('attachment_paths', chat_props)
            self.assertIn('document_ids', chat_props)

            health = _ok_json(await session.call_tool('zivo_health', {}))
            self.assertEqual(health['server'], 'http://127.0.0.1:%d' % self.upstream_port)
            self.assertTrue(health['zivo']['pi_tutor'])
            self.assertTrue(health['zivo']['review_queue'])
            self.assertEqual(health['zivo']['database'], {'ok': True, 'sessions': 2, 'messages': 5})
            self.assertNotIn('secret_internal_key', _text(await session.call_tool('zivo_health', {})))
            self.assertNotIn('unrelated', health['zivo'])

            # Unknown/misspelled arguments are rejected instead of silently ignored by the SDK.
            before = len(REQUESTS)
            unknown = _err_text(await session.call_tool('zivo_health', {'bogus': 1}))
            self.assertIn('Unknown argument for zivo_health: bogus', unknown)
            self.assertIn('none (this tool takes no arguments)', unknown)
            typo = _err_text(await session.call_tool('zivo_chat', {'text': 'hi', 'attachments': ['a'], 'sessionId': 'sess-alpha'}))
            self.assertIn('Unknown arguments for zivo_chat: attachments, sessionId', typo)
            self.assertIn('attachment_ids', typo)
            self.assertEqual(len(REQUESTS), before)

            sessions = _ok_json(await session.call_tool('zivo_list_sessions', {'limit': 1, 'offset': 1}))
            self.assertEqual(sessions['total'], 2)
            self.assertEqual([s['id'] for s in sessions['sessions']], ['sess-beta'])
            self.assertEqual(sessions['offset'], 1)
            self.assertEqual(sessions['server_cap'], 200)
            self.assertFalse(sessions['capped'])
            self.assertNotIn('note', sessions)

            detail = _ok_json(await session.call_tool('zivo_get_session', {'session_id': 'sess-alpha', 'last_messages': 1}))
            self.assertEqual(detail['total_messages'], 3)
            self.assertEqual(detail['returned_messages'], 1)
            self.assertTrue(detail['truncated'])
            self.assertEqual(detail['messages'][0]['id'], 42)
            full = _ok_json(await session.call_tool('zivo_get_session', {'session_id': 'sess-alpha'}))
            self.assertEqual(len(full['messages']), 3)
            self.assertFalse(full['truncated'])
            error = _err_text(await session.call_tool('zivo_get_session', {'session_id': 'sess-missing'}))
            self.assertIn('chat not found', error)

            renamed = _ok_json(await session.call_tool('zivo_rename_session', {'session_id': 'sess-alpha', 'title': '  New title  '}))
            self.assertEqual(renamed['session']['title'], 'New title')
            patch = _last_request('PATCH', '/api/sessions/sess-alpha')
            self.assertEqual(patch['json'], {'title': 'New title'})
            deleted = _ok_json(await session.call_tool('zivo_delete_session', {'session_id': 'sess-alpha'}))
            self.assertTrue(deleted['deleted'])
            self.assertIsNotNone(_last_request('DELETE', '/api/sessions/sess-alpha'))

            lib = _ok_json(await session.call_tool('zivo_list_library', {'type': 'flashcards', 'query': 'light', 'limit': 1}))
            self.assertEqual(lib['total_matches'], 1)
            self.assertEqual(lib['items'][0]['title'], 'Light reactions')
            self.assertEqual(lib['returned'], 1)
            lib_all = _ok_json(await session.call_tool('zivo_list_library', {}))
            self.assertEqual(lib_all['total_matches'], 3)
            self.assertEqual(lib_all['counts'], {'flashcards': 2, 'quiz': 1})
            quiz_lib = [i for i in lib_all['items'] if i['type'] == 'quiz']
            self.assertEqual(len(quiz_lib), 1)
            self.assertTrue(quiz_lib[0]['spoiler_redacted'])
            self.assertEqual(quiz_lib[0]['preview'], 'Quick check - explanation hidden until the learner attempts it.')
            self.assertNotIn('ATP', quiz_lib[0]['preview'])
            spoiler_search = _ok_json(await session.call_tool('zivo_list_library', {'query': 'produce'}))
            self.assertEqual(spoiler_search['total_matches'], 0)
            before = len(REQUESTS)
            self.assertIn('must be one of', _err_text(await session.call_tool('zivo_list_library', {'type': 'diagram2'})))
            self.assertEqual(len(REQUESTS), before)

            insights = _ok_json(await session.call_tool('zivo_get_insights', {}))
            self.assertEqual(insights['totals']['messages'], 5)
            mastery = _ok_json(await session.call_tool('zivo_mastery', {}))
            self.assertEqual(mastery['mastery']['totals']['total'], 7)
            profile = _ok_json(await session.call_tool('zivo_get_profile', {}))
            self.assertEqual(profile['profile']['name'], 'Asha')

        asyncio.run(self._with_session(scenario))

    def test_chat_uploads_practice_profile_and_writing_tools(self):
        _reset_requests()

        async def scenario(session, init):
            # Primary tutor turn with session, effort and quiz/study payload.
            chat = _ok_json(await session.call_tool('zivo_chat', {'text': 'Why does ice float?', 'session_id': 'sess-alpha', 'reasoning_effort': 'high'}))
            self.assertEqual(chat['reply'], 'Ice floats because it is less dense than water.')
            self.assertEqual(chat['session_id'], 'sess-alpha')
            self.assertEqual(chat['assistant_message_id'], 44)
            self.assertEqual(chat['quiz']['answer'], 1)
            self.assertEqual(len(chat['blocks']), 1)
            self.assertEqual(chat['diagram'], '<svg/>')
            self.assertEqual(chat['diagram_engine'], 'pi-pending')
            self.assertEqual(chat['diagram_job'], 'job-1')
            self.assertTrue(chat['diagram_recovery'])
            self.assertFalse(chat['audio_returned'])
            self.assertIn('review_items', chat)
            raw = _text(await session.call_tool('zivo_chat', {'text': 'Why does ice float?', 'session_id': 'sess-alpha'}))
            self.assertNotIn('SHOULD_BE_STRIPPED', raw)
            self.assertNotIn('speech_timing', raw)
            self.assertNotIn('raw_secret', raw)
            req = _last_request('POST', '/api/chat/async')
            self.assertFalse(req['json']['speak'])
            self.assertEqual(req['json']['session_id'], 'sess-alpha')
            self.assertEqual(req['json']['text'], 'Why does ice float?')
            first_chat = req['json']
            self.assertNotIn('reasoning_effort', first_chat)
            self.assertNotIn('attachments', first_chat)

            # New chat (no session), explicit high effort.
            _ok_json(await session.call_tool('zivo_chat', {'text': 'Start new', 'reasoning_effort': 'high'}))
            req_new = _last_request('POST', '/api/chat/async')['json']
            self.assertNotIn('session_id', req_new)
            self.assertEqual(req_new['reasoning_effort'], 'high')
            self.assertFalse(req_new['speak'])

            # Attachment upload inline + explicit attach_file; verify raw bytes reach /api/upload.
            inline = _ok_json(await session.call_tool('zivo_chat', {'text': 'Teach me this file', 'attachment_paths': [str(self.allowed_file)]}))
            self.assertEqual(inline['uploaded_attachments'][0]['attachment_id'], 'att-1')
            upload = _last_request('POST', '/api/upload')
            self.assertEqual(upload['query']['filename'], ['photosynthesis.txt'])
            self.assertEqual(upload['raw'], self.allowed_file.read_bytes())
            self.assertEqual(_last_request('POST', '/api/chat/async')['json']['attachments'], ['att-1'])
            attached = _ok_json(await session.call_tool('zivo_attach_file', {'path': str(self.allowed_file)}))
            self.assertEqual(attached['attachment_id'], 'att-1')
            self.assertEqual(attached['document_id'], 'doc-alpha')
            self.assertTrue(attached['durable'])
            self.assertTrue(attached['preview'].startswith('Photosynthesis'))
            # Source Shelf documents: list, read (with text cap), delete, attach to chat.
            listed = _ok_json(await session.call_tool('zivo_list_documents', {'query': 'photo', 'collection_id': 3, 'limit': 10}))
            self.assertEqual(listed['total'], 1)
            self.assertEqual(listed['documents'][0]['id'], 'doc-alpha')
            self.assertEqual(listed['collections'][0]['name'], 'Biology')
            dreq = _last_request('GET', '/api/documents')
            self.assertEqual(dreq['query']['query'], ['photo'])
            self.assertEqual(dreq['query']['collection_id'], ['3'])
            self.assertEqual(dreq['query']['limit'], ['10'])
            doc = _ok_json(await session.call_tool('zivo_get_document', {'document_id': 'doc-alpha'}))
            self.assertEqual(doc['document']['text'], 'Photosynthesis text.')
            self.assertTrue(_last_request('GET', '/api/documents/doc-alpha')['query']['include_text'] == ['1'])
            long_doc = _ok_json(await session.call_tool('zivo_get_document', {'document_id': 'doc-long'}))
            self.assertEqual(len(long_doc['document']['text']), 40000)
            self.assertTrue(long_doc['document']['text_truncated'])
            self.assertEqual(long_doc['document']['text_total_chars'], 45000)
            by_docs = _ok_json(await session.call_tool('zivo_chat', {'text': 'Explain this source', 'document_ids': ['doc-alpha', 'doc-beta'], 'session_id': 'sess-alpha'}))
            self.assertTrue(by_docs['ok'])
            req_docs = _last_request('POST', '/api/chat/async')['json']
            self.assertEqual(req_docs['document_ids'], ['doc-alpha', 'doc-beta'])
            only_docs = _ok_json(await session.call_tool('zivo_chat', {'document_ids': ['doc-alpha']}))
            self.assertTrue(only_docs['ok'])
            self.assertEqual(_last_request('POST', '/api/chat/async')['json']['document_ids'], ['doc-alpha'])
            both = _ok_json(await session.call_tool('zivo_chat', {'text': 'Read both', 'attachment_ids': ['att-9'], 'document_ids': ['doc-alpha']}))
            self.assertEqual(_last_request('POST', '/api/chat/async')['json']['attachments'], ['att-9'])
            self.assertEqual(_last_request('POST', '/api/chat/async')['json']['document_ids'], ['doc-alpha'])
            self.assertTrue(both['ok'])
            gone = _ok_json(await session.call_tool('zivo_delete_document', {'document_id': 'doc-alpha'}))
            self.assertTrue(gone['deleted'])
            self.assertEqual(_last_request('DELETE', '/api/documents/doc-alpha')['method'], 'DELETE')
            self.assertIn('document not found', _err_text(await session.call_tool('zivo_get_document', {'document_id': 'doc-missing'})))
            self.assertIn('document_id must be', _err_text(await session.call_tool('zivo_get_document', {'document_id': 'bad id!'})))
            self.assertIn('document_id must be', _err_text(await session.call_tool('zivo_delete_document', {'document_id': 'x'})))
            self.assertIn('Input should be a valid list', _err_text(await session.call_tool('zivo_chat', {'text': 'x', 'document_ids': 'doc-alpha'})))
            self.assertIn('document_id must be', _err_text(await session.call_tool('zivo_chat', {'text': 'x', 'document_ids': ['!!']})))
            self.assertIn('cannot be combined', _err_text(await session.call_tool('zivo_chat', {'text': 'x', 'session_id': 'sess-alpha', 'edit_message_id': 40, 'document_ids': ['doc-alpha']})))
            self.assertIn('query', _err_text(await session.call_tool('zivo_list_documents', {'query': 5})))
            by_id = _ok_json(await session.call_tool('zivo_chat', {'text': 'Follow up', 'attachment_ids': ['att-9'], 'reasoning_effort': 'auto'}))
            req_id = _last_request('POST', '/api/chat/async')['json']
            self.assertEqual(req_id['attachments'], ['att-9'])
            self.assertNotIn('reasoning_effort', req_id)
            self.assertTrue(by_id['ok'])
            # Edit-and-reask parameter.
            _ok_json(await session.call_tool('zivo_chat', {'text': 'Corrected question?', 'session_id': 'sess-alpha', 'edit_message_id': 40}))
            self.assertEqual(_last_request('POST', '/api/chat/async')['json']['edit_message_id'], 40)
            # Validation before any upstream call.
            before = len(REQUESTS)
            self.assertIn('text is required', _err_text(await session.call_tool('zivo_chat', {})))
            self.assertIn('outside ZIVO_MCP_ALLOWED_ROOTS', _err_text(await session.call_tool('zivo_attach_file', {'path': str(self.outside_file)})))
            self.assertIn('file not found', _err_text(await session.call_tool('zivo_attach_file', {'path': str(self.allowed_dir / 'nope.txt')})))
            self.assertIn('cannot be combined', _err_text(await session.call_tool('zivo_chat', {'text': 'x', 'session_id': 'sess-alpha', 'edit_message_id': 40, 'attachment_ids': ['att-1']})))
            self.assertIn('cannot be combined', _err_text(await session.call_tool('zivo_chat', {'text': 'x', 'session_id': 'sess-alpha', 'edit_message_id': 40, 'attachment_paths': [str(self.allowed_file)]})))
            self.assertIn('session_id is required', _err_text(await session.call_tool('zivo_chat', {'text': 'x', 'edit_message_id': 40})))
            self.assertIn('reasoning_effort', _err_text(await session.call_tool('zivo_chat', {'text': 'x', 'reasoning_effort': 'turbo'})))
            # Every inline path is validated before the first upload, so an invalid second path has no side effect.
            self.assertIn('outside ZIVO_MCP_ALLOWED_ROOTS', _err_text(await session.call_tool('zivo_chat', {
                'text': 'mixed paths', 'attachment_paths': [str(self.allowed_file), str(self.outside_file)]})))
            self.assertEqual(len(REQUESTS), before)
            # An empty upload is rejected by the server and surfaces as a readable tool error.
            empty_err = _err_text(await session.call_tool('zivo_attach_file', {'path': str(self.empty_file)}))
            self.assertIn('HTTP 400', empty_err)
            self.assertIn('missing file data', empty_err)
            # Upstream 503 becomes a readable MCP tool error.
            fail = _err_text(await session.call_tool('zivo_chat', {'text': 'please force-fail'}))
            self.assertIn('Pi tutor failed', fail)
            # Non-JSON and empty HTTP 200 responses are errors, not fake success.
            html_err = _err_text(await session.call_tool('zivo_chat', {'text': 'please force-html'}))
            self.assertIn('HTTP 200', html_err)
            self.assertIn('expected JSON but got:', html_err)
            self.assertIn('not a zivo response', html_err)
            empty_200 = _err_text(await session.call_tool('zivo_chat', {'text': 'please force-empty'}))
            self.assertIn('HTTP 200', empty_200)
            self.assertIn('empty response body', empty_200)
            null_200 = _err_text(await session.call_tool('zivo_chat', {'text': 'please force-null'}))
            self.assertIn('HTTP 200', null_200)
            self.assertIn('expected a JSON object', null_200)

            # In-chat quiz answer and code review.
            quiz = _ok_json(await session.call_tool('zivo_quiz_answer', {'session_id': 'sess-alpha', 'message_id': 41, 'answer': 1, 'elapsed_ms': 1200}))
            self.assertTrue(quiz['correct'])
            self.assertEqual(_last_request('POST', '/api/quiz_answer')['json'],
                             {'session_id': 'sess-alpha', 'message_id': 41, 'answer': 1, 'elapsed_ms': 1200})
            wrong = _ok_json(await session.call_tool('zivo_quiz_answer', {'session_id': 'sess-alpha', 'message_id': 41, 'answer': 0}))
            self.assertFalse(wrong['correct'])
            self.assertEqual(wrong['last_grade'], 'again')
            before = len(REQUESTS)
            self.assertIn('answer must be <= 3', _err_text(await session.call_tool('zivo_quiz_answer', {'session_id': 'sess-alpha', 'message_id': 41, 'answer': 7})))
            self.assertIn('valid integer', _err_text(await session.call_tool('zivo_quiz_answer', {'session_id': 'sess-alpha', 'message_id': 41, 'answer': True})))
            self.assertEqual(len(REQUESTS), before)
            cr = _ok_json(await session.call_tool('zivo_code_review', {'session_id': 'sess-alpha', 'message_id': 41, 'marked': [2], 'explanation': 'Index off by one.', 'action': 'check'}))
            self.assertEqual(cr['state']['status'], 'solved')
            self.assertEqual(_last_request('POST', '/api/code_review/async')['json'],
                             {'session_id': 'sess-alpha', 'message_id': 41, 'block_index': 0, 'marked': [2], 'explanation': 'Index off by one.', 'action': 'check'})
            before = len(REQUESTS)
            self.assertIn('action must be', _err_text(await session.call_tool('zivo_code_review', {'session_id': 'sess-alpha', 'message_id': 41, 'action': 'solve'})))
            self.assertEqual(len(REQUESTS), before)

            # Review queue / summary / answer / grade.
            q = _ok_json(await session.call_tool('zivo_review_queue', {'mode': 'due', 'kind': 'flashcard', 'limit': 5}))
            self.assertEqual(q['mode'], 'due')
            self.assertEqual(q['kind'], 'flashcard')
            self.assertIsNotNone(_last_request('GET', '/api/review'))
            self.assertEqual(_last_request('GET', '/api/review')['query'], {'mode': ['due'], 'kind': ['flashcard'], 'limit': ['5']})
            self.assertIn('items', q)
            self.assertIn('summary', q)
            before = len(REQUESTS)
            self.assertIn('mode must be', _err_text(await session.call_tool('zivo_review_queue', {'mode': 'later'})))
            self.assertIn('kind must be', _err_text(await session.call_tool('zivo_review_queue', {'kind': 'diagram'})))
            self.assertEqual(len(REQUESTS), before)
            summary = _ok_json(await session.call_tool('zivo_review_summary', {}))
            self.assertEqual(summary['summary']['due_now'], 3)
            ans = _ok_json(await session.call_tool('zivo_review_answer', {'item_id': 11, 'selected': 2, 'elapsed_ms': 900}))
            self.assertTrue(ans['correct'])
            self.assertEqual(_last_request('POST', '/api/review/answer')['json'], {'item_id': 11, 'selected': 2, 'elapsed_ms': 900})
            wrong_ans = _ok_json(await session.call_tool('zivo_review_answer', {'item_id': 11, 'selected': 0}))
            self.assertFalse(wrong_ans['correct'])
            before = len(REQUESTS)
            self.assertIn('selected must be <= 3', _err_text(await session.call_tool('zivo_review_answer', {'item_id': 11, 'selected': 4})))
            self.assertIn('item_id must be >= 1', _err_text(await session.call_tool('zivo_review_answer', {'item_id': 0, 'selected': 1})))
            self.assertEqual(len(REQUESTS), before)
            good = _ok_json(await session.call_tool('zivo_review_grade', {'item_id': 12, 'grade': 'good', 'elapsed_ms': 500}))
            self.assertTrue(good['is_correct'])
            self.assertEqual(_last_request('POST', '/api/review/grade')['json'], {'grade': 'good', 'elapsed_ms': 500, 'item_id': 12})
            loc = _ok_json(await session.call_tool('zivo_review_grade', {'grade': 'easy', 'message_id': 41, 'block_index': 0, 'card_index': 1}))
            self.assertEqual(loc['item_id'], 12)
            self.assertEqual(_last_request('POST', '/api/review/grade')['json'], {'grade': 'easy', 'elapsed_ms': 0, 'message_id': 41, 'block_index': 0, 'card_index': 1})
            before = len(REQUESTS)
            self.assertIn('grade must be', _err_text(await session.call_tool('zivo_review_grade', {'grade': 'perfect', 'item_id': 12})))
            self.assertIn('item_id is required', _err_text(await session.call_tool('zivo_review_grade', {'grade': 'good'})))
            self.assertEqual(len(REQUESTS), before)

            # Profile, memories and writing coach.
            before = len(REQUESTS)
            self.assertIn('at least one non-empty', _err_text(await session.call_tool('zivo_update_profile', {})))
            self.assertIn('at least one non-empty', _err_text(await session.call_tool('zivo_update_profile', {'name': '   ', 'location': ''})))
            self.assertIn('too long (max 800 characters)', _err_text(await session.call_tool('zivo_update_profile', {'name': 'Asha', 'about': 'x' * 801})))
            self.assertIn('kind must be', _err_text(await session.call_tool('zivo_remember', {'text': 'x', 'kind': 'secret'})))
            self.assertIn('too long (max 240 characters)', _err_text(await session.call_tool('zivo_remember', {'text': 'x' * 241, 'kind': 'fact'})))
            self.assertEqual(len(REQUESTS), before)
            upd = _ok_json(await session.call_tool('zivo_update_profile', {'name': 'Asha', 'about': 'Physics teacher', 'location': '   '}))
            self.assertEqual(upd['profile']['name'], 'Asha')
            # Blank optional fields are omitted rather than clearing stored profile values.
            self.assertEqual(_last_request('POST', '/api/profile')['json'], {'name': 'Asha', 'about': 'Physics teacher'})
            long_about = 'x' * 800
            upd_full = _ok_json(await session.call_tool('zivo_update_profile', {'about': long_about}))
            self.assertEqual(upd_full['profile']['about'], long_about)
            rem = _ok_json(await session.call_tool('zivo_remember', {'text': 'Prefers one concrete example', 'kind': 'preference'}))
            self.assertTrue(rem['created'])
            self.assertEqual(_last_request('POST', '/api/memories')['json'], {'text': 'Prefers one concrete example', 'kind': 'preference'})
            rem_max = _ok_json(await session.call_tool('zivo_remember', {'text': 'm' * 240}))
            self.assertTrue(rem_max['created'])
            self.assertEqual(_last_request('POST', '/api/memories')['json'], {'text': 'm' * 240, 'kind': 'fact'})
            forget = _ok_json(await session.call_tool('zivo_forget_memory', {'memory_id': 7}))
            self.assertTrue(forget['deleted'])
            self.assertIsNotNone(_last_request('DELETE', '/api/memories/7'))
            panel = _ok_json(await session.call_tool('zivo_writing_coach', {}))
            self.assertTrue(panel['ok'])
            self.assertIsNotNone(_last_request('GET', '/api/writing'))
            analyzed = _ok_json(await session.call_tool('zivo_writing_coach', {'analyze': True, 'force': True}))
            self.assertEqual(analyzed['review']['overall'], 'Clear enough.')
            self.assertEqual(_last_request('POST', '/api/writing/analyze/async')['json'], {'force': True})

        asyncio.run(self._with_session(scenario))

    def test_authoring_automation_events_and_sql_tools(self):
        _reset_requests()

        async def scenario(session, init):
            # Quiz pack authoring + validation before HTTP.
            before = len(REQUESTS)
            self.assertIn('provide at least one', _err_text(await session.call_tool('zivo_make_quiz_pack', {})))
            self.assertIn('count must be <= 12', _err_text(await session.call_tool('zivo_make_quiz_pack', {'text': 'x', 'count': 99})))
            self.assertIn('difficulty must be', _err_text(await session.call_tool('zivo_make_quiz_pack', {'text': 'x', 'difficulty': 'extreme'})))
            self.assertEqual(len(REQUESTS), before)
            pack = _ok_json(await session.call_tool('zivo_make_quiz_pack', {'topic': 'Biology', 'document_ids': ['doc-alpha'], 'count': 4, 'difficulty': 'hard', 'title': 'Bio pack'}))
            self.assertTrue(pack['ok'])
            req = _last_request('POST', '/api/quiz_packs')
            self.assertEqual(req['json'], {'count': 4, 'difficulty': 'hard', 'document_ids': ['doc-alpha'], 'topic': 'Biology', 'title': 'Bio pack'})

            # Async diagram job + poll.
            made = _ok_json(await session.call_tool('zivo_make_diagram', {'question': 'Why ice floats?', 'explanation': 'Ice is less dense.', 'rough_svg': '<svg/>'}))
            self.assertEqual(made['job_id'], 'job-test-1')
            self.assertEqual(_last_request('POST', '/api/diagram_job')['json']['question'], 'Why ice floats?')
            self.assertIn('explanation cannot be empty', _err_text(await session.call_tool('zivo_make_diagram', {'question': 'q', 'explanation': '   '})))
            job = _ok_json(await session.call_tool('zivo_job_status', {'job_id': 'job-test-1'}))
            self.assertEqual(job['status'], 'ready')
            self.assertEqual(_last_request('GET', '/api/diagram_job')['query']['id'], ['job-test-1'])
            self.assertIn('diagram job not found', _err_text(await session.call_tool('zivo_job_status', {'job_id': 'missing'})))
            self.assertIn('job_id must be', _err_text(await session.call_tool('zivo_job_status', {'job_id': 'bad id'})))

            # Plan CRUD.
            listed = _ok_json(await session.call_tool('zivo_list_plan', {'include_done': False}))
            self.assertEqual(listed['returned'], 1)
            self.assertEqual(listed['items'][0]['id'], 1)
            gen = _ok_json(await session.call_tool('zivo_generate_plan', {'minutes_per_day': 45, 'days': 10, 'start_date': '2026-12-21'}))
            self.assertTrue(gen['ok'])
            self.assertEqual(_last_request('POST', '/api/plan/generate/async')['json'], {'minutes_per_day': 45, 'days': 10, 'start_date': '2026-12-21'})
            self.assertIn('start_date must be', _err_text(await session.call_tool('zivo_generate_plan', {'start_date': '21-12-2026'})))
            added = _ok_json(await session.call_tool('zivo_add_plan_item', {'title': 'Read chapter 4', 'due_date': '2026-12-22', 'duration_min': 40, 'topic': 'Cells', 'notes': 'Focus on ATP'}))
            self.assertEqual(added['item']['title'], 'Read chapter 4')
            self.assertEqual(_last_request('POST', '/api/plan')['json']['due_date'], '2026-12-22')
            self.assertIn('due_date or starts_at is required', _err_text(await session.call_tool('zivo_add_plan_item', {'title': 'No date'})))
            upd = _ok_json(await session.call_tool('zivo_update_plan_item', {'item_id': 1, 'done': True, 'title': 'Reviewed'}))
            self.assertTrue(upd['ok'])
            self.assertEqual(_last_request('PATCH', '/api/plan/1')['json'], {'done': True, 'title': 'Reviewed'})
            self.assertIn('at least one field', _err_text(await session.call_tool('zivo_update_plan_item', {'item_id': 1})))
            deleted = _ok_json(await session.call_tool('zivo_delete_plan_item', {'item_id': 1}))
            self.assertTrue(deleted['deleted'])
            self.assertEqual(_last_request('DELETE', '/api/plan/1')['method'], 'DELETE')

            # Backup + Anki export (save inside allowed root and outside rejected before HTTP).
            backup = _ok_json(await session.call_tool('zivo_backup_create', {}))
            self.assertTrue(backup['backup']['name'].endswith('.tar.gz'))
            export_path = self.allowed_dir / 'zivo-deck.tsv'
            exp = _ok_json(await session.call_tool('zivo_export_anki', {'format': 'tsv', 'scope': 'topic', 'topic': 'Biology', 'save_to': str(export_path)}))
            self.assertEqual(Path(exp['saved_to']).resolve(), export_path.resolve())
            self.assertEqual(export_path.read_bytes(), b'front\tback\n')
            self.assertEqual(_last_request('GET', '/api/export/anki')['query']['json'], ['1'])
            before = len(REQUESTS)
            outside = Path(self.outside_dir.name) / 'lain.apkg'
            self.assertIn('outside ZIVO_MCP_ALLOWED_ROOTS', _err_text(await session.call_tool('zivo_export_anki', {'format': 'apkg', 'save_to': str(outside)})))
            self.assertEqual(len(REQUESTS), before)
            inline = _ok_json(await session.call_tool('zivo_export_anki', {'format': 'apkg'}))
            self.assertEqual(inline['filename'], 'zivo-anki-test.apkg')
            self.assertIn('content_base64', inline)

            # Batch quiz packs: explicit ids and newest shelf docs fallback.
            batch = _ok_json(await session.call_tool('zivo_batch_quiz_packs', {'document_ids': ['doc-alpha', 'doc-beta'], 'count_per_doc': 3}))
            self.assertEqual((batch['requested'], batch['completed'], batch['failed']), (2, 2, 0))
            self.assertEqual(len([r for r in _requests_for('POST', '/api/quiz_packs') if r['json'].get('document_ids') == ['doc-beta']]), 1)
            batch2 = _ok_json(await session.call_tool('zivo_batch_quiz_packs', {}))
            self.assertEqual(batch2['completed'], 1)
            self.assertEqual(batch2['results'][0]['document_id'], 'doc-alpha')
            self.assertIn('more entries than max_docs', _err_text(await session.call_tool('zivo_batch_quiz_packs', {'document_ids': ['doc-a', 'doc-b', 'doc-c'], 'max_docs': 2})))

            # Events polling and filtering.
            ev = _ok_json(await session.call_tool('zivo_events_since', {'since_id': 1, 'name': 'review_due'}))
            self.assertEqual([e['id'] for e in ev['events']], [2])
            self.assertEqual(ev['next_since'], 3)
            self.assertEqual(_last_request('GET', '/api/events')['query']['since'], ['1'])
            evall = _ok_json(await session.call_tool('zivo_events_since', {'limit': 2}))
            self.assertEqual(len(evall['events']), 3)

            # SQL Playground tools.
            ds = _ok_json(await session.call_tool('zivo_list_sql_datasets', {}))
            self.assertEqual(ds['datasets'][0]['name'], 'school')
            out = _ok_json(await session.call_tool('zivo_sql_query', {'dataset': 'school', 'sql': 'SELECT name FROM students', 'max_rows': 10}))
            self.assertEqual(out['columns'], ['name'])
            self.assertEqual(out['rows'], [['Asha']])
            self.assertEqual(_last_request('POST', '/api/sql/run')['json'], {'dataset': 'school', 'sql': 'SELECT name FROM students', 'max_rows': 10})
            self.assertIn('read-only SELECT', _err_text(await session.call_tool('zivo_sql_query', {'dataset': 'school', 'sql': 'drop table students'})))
            self.assertIn('dataset must be', _err_text(await session.call_tool('zivo_sql_query', {'dataset': 'bad dataset', 'sql': 'SELECT 1'})))
            self.assertIn('sql cannot be empty', _err_text(await session.call_tool('zivo_sql_query', {'dataset': 'school', 'sql': '  '})))

        asyncio.run(self._with_session(scenario))

    def test_resources_and_prompts(self):
        _reset_requests()

        async def scenario(session, init):
            res = await session.list_resources()
            uris = {str(r.uri) for r in res.resources}
            self.assertEqual(uris, {'zivo://guide', 'zivo://health', 'zivo://documents', 'zivo://review/summary', 'zivo://review/queue',
                                     'zivo://mastery', 'zivo://profile', 'zivo://sessions/recent', 'zivo://library', 'zivo://insights',
                                     'zivo://events', 'zivo://calibration', 'zivo://verify/schema'})
            templates = await session.list_resource_templates()
            self.assertEqual([t.uri_template for t in templates.resource_templates], ['zivo://sessions/{session_id}'])

            async def read(uri):
                out = await session.read_resource(uri)
                return ''.join(str(getattr(item, 'text', '')) for item in out.contents)

            guide = await read('zivo://guide')
            self.assertIn('# Zivo MCP operating guide', guide)
            self.assertIn('zivo_review_queue', guide)
            self.assertIn('zivo_list_documents', guide)
            self.assertIn('Never reveal', guide)
            health = json.loads(await read('zivo://health'))
            self.assertTrue(health['zivo']['pi_tutor'])
            self.assertNotIn('secret_internal_key', await read('zivo://health'))
            shelf = json.loads(await read('zivo://documents'))
            self.assertEqual(shelf['total'], 1)
            self.assertEqual(shelf['documents'][0]['id'], 'doc-alpha')
            self.assertNotIn('text', shelf['documents'][0])
            summary = json.loads(await read('zivo://review/summary'))
            self.assertEqual(summary['due_now'], 3)
            queue = json.loads(await read('zivo://review/queue'))
            self.assertEqual(queue['mode'], 'due')
            self.assertIn('items', queue)
            mastery = json.loads(await read('zivo://mastery'))
            self.assertEqual(mastery['mastery']['totals']['total'], 7)
            profile = json.loads(await read('zivo://profile'))
            self.assertEqual(profile['profile']['name'], 'Asha')
            recent = json.loads(await read('zivo://sessions/recent'))
            self.assertEqual(recent['sessions'][0]['id'], 'sess-alpha')
            library_text = await read('zivo://library')
            self.assertNotIn('produce ATP', library_text)
            library = json.loads(library_text)
            self.assertEqual(library['total_items'], 3)
            res_quiz = [i for i in library['items'] if i['type'] == 'quiz'][0]
            self.assertTrue(res_quiz['spoiler_redacted'])
            self.assertEqual(res_quiz['preview'], 'Quick check - explanation hidden until the learner attempts it.')
            insights = json.loads(await read('zivo://insights'))
            self.assertEqual(insights['totals']['messages'], 5)
            session_doc = json.loads(await read('zivo://sessions/sess-alpha'))
            self.assertEqual(session_doc['session']['id'], 'sess-alpha')
            self.assertEqual(len(session_doc['messages']), 3)

            events_doc = json.loads(await read('zivo://events'))
            self.assertEqual([e['id'] for e in events_doc['events']], [1, 2, 3])
            # Prompt listing + rendered prompt text.
            listed = await session.list_prompts()
            names = {p.name for p in listed.prompts}
            self.assertEqual(names, {'tutor_me', 'quiz_me', 'daily_review', 'review_my_mistakes', 'study_from_file', 'plan_my_learning', 'study_session_runner'})
            for p in listed.prompts:
                self.assertTrue(p.description, p.name)
            def prompt_text(res):
                return ' '.join(str(getattr(getattr(m, 'content', None), 'text', '')) for m in res.messages)
            tutor = prompt_text(await session.get_prompt('tutor_me', {'topic': 'photosynthesis', 'level': 'beginner', 'goal': 'pass a test'}))
            self.assertIn('photosynthesis', tutor)
            self.assertIn('zivo_chat', tutor)
            self.assertIn('pass a test', tutor)
            review = prompt_text(await session.get_prompt('daily_review', {'limit': '5'}))
            self.assertIn('limit=5', review)
            self.assertIn('zivo_review_answer', review)
            self.assertIn('zivo_review_grade', review)
            quiz = prompt_text(await session.get_prompt('quiz_me', {'topic': 'ice', 'count': '3'}))
            self.assertIn('ice', quiz)
            self.assertIn('3', quiz)
            file_prompt = prompt_text(await session.get_prompt('study_from_file', {'file_path': '/tmp/notes.pdf', 'goal': 'exam'}))
            self.assertIn('/tmp/notes.pdf', file_prompt)
            self.assertIn('zivo_attach_file', file_prompt)
            mistakes = prompt_text(await session.get_prompt('review_my_mistakes', {}))
            self.assertIn('zivo_mastery', mistakes)
            plan = prompt_text(await session.get_prompt('plan_my_learning', {'available_minutes_per_day': '45', 'days': '10'}))
            self.assertIn('10-day', plan)
            self.assertIn('45 minutes', plan)
            runner = prompt_text(await session.get_prompt('study_session_runner', {'topic': 'algebra', 'minutes': '20', 'review_limit': '4'}))
            self.assertIn('20-minute', runner)
            self.assertIn('algebra', runner)
            self.assertIn('limit=4', runner)
            self.assertIn('zivo_events_since', runner)
            # Out-of-range numbers clamp, and non-numeric prompt arguments give a readable error.
            clamped = prompt_text(await session.get_prompt('quiz_me', {'topic': 'ice', 'count': '99'}))
            self.assertIn('Desired number of questions: 20.', clamped)
            with self.assertRaises(Exception) as pctx:
                await session.get_prompt('daily_review', {'limit': 'abc'})
            self.assertIn('limit must be an integer', str(pctx.exception))

        asyncio.run(self._with_session(scenario))

    def test_streamable_http_transport_serves_mcp(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        env = dict(os.environ)
        env.update({'ZIVO_MCP_URL': 'http://127.0.0.1:%d' % self.upstream_port, 'ZIVO_MCP_ALLOWED_ROOTS': str(self.allowed_dir)})
        env.pop('ZIVO_MCP_ALLOW_REMOTE', None)
        proc = subprocess.Popen(
            [sys.executable, str(SERVER_SCRIPT), '--transport', 'streamable-http', '--host', '127.0.0.1', '--port', str(port), '--path', '/mcp'],
            env=env, cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
        )
        try:
            deadline = time.time() + 15
            ready = False
            while time.time() < deadline:
                if proc.poll() is not None:
                    break
                try:
                    with socket.create_connection(('127.0.0.1', port), timeout=0.3):
                        ready = True
                        break
                except OSError:
                    time.sleep(0.1)
            self.assertTrue(ready, 'streamable-http server did not open port; stderr=%r' % (proc.stderr.read() if proc.poll() is not None else ''))
            url = 'http://127.0.0.1:%d/mcp' % port

            async def scenario():
                async with streamable_http_client(url) as streams:
                    read_stream, write_stream = streams[0], streams[1]
                    async with ClientSession(read_stream, write_stream) as session:
                        init = await session.initialize()
                        info = getattr(init, 'server_info', None) or getattr(init, 'serverInfo', None)
                        self.assertEqual(getattr(info, 'name', None), 'zivo')
                        tools = await session.list_tools()
                        self.assertEqual(len(tools.tools), 54)
                        health = _ok_json(await session.call_tool('zivo_health', {}))
                        self.assertTrue(health['zivo']['pi_tutor'])
                        self.assertEqual(health['server'], 'http://127.0.0.1:%d' % self.upstream_port)
                        resources = await session.list_resources()
                        self.assertEqual(len(resources.resources), 13)

            asyncio.run(scenario())
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill(); proc.wait(timeout=5)
            if proc.stderr is not None:
                proc.stderr.close()

    def test_streamable_http_refuses_non_loopback_without_opt_in(self):
        env = dict(os.environ)
        env.update({'ZIVO_MCP_URL': 'http://127.0.0.1:%d' % self.upstream_port})
        env.pop('ZIVO_MCP_ALLOW_REMOTE', None)
        env.pop('ZIVO_MCP_ALLOWED_HOSTS', None)
        out = subprocess.run(
            [sys.executable, str(SERVER_SCRIPT), '--transport', 'streamable-http', '--host', '0.0.0.0', '--port', '8799'],
            env=env, cwd=str(ROOT), capture_output=True, text=True, timeout=20,
        )
        self.assertNotEqual(out.returncode, 0)
        self.assertIn('loopback only by default', out.stderr + out.stdout)
        env['ZIVO_MCP_ALLOW_REMOTE'] = '1'
        out2 = subprocess.run(
            [sys.executable, str(SERVER_SCRIPT), '--transport', 'streamable-http', '--host', '0.0.0.0', '--port', '8799'],
            env=env, cwd=str(ROOT), capture_output=True, text=True, timeout=20,
        )
        self.assertNotEqual(out2.returncode, 0)
        self.assertIn('ZIVO_MCP_ALLOWED_HOSTS is required', out2.stderr + out2.stdout)

    def test_invalid_env_transport_and_port_fail_readably(self):
        env = dict(os.environ)
        env['ZIVO_MCP_TRANSPORT'] = 'sse'
        env.pop('ZIVO_MCP_PORT', None)
        out = subprocess.run(
            [sys.executable, str(SERVER_SCRIPT)], env=env, cwd=str(ROOT), stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=20,
        )
        self.assertNotEqual(out.returncode, 0)
        self.assertIn('must be stdio or streamable-http', out.stderr + out.stdout)
        self.assertNotIn('Traceback', out.stderr + out.stdout)
        env2 = dict(os.environ)
        env2.pop('ZIVO_MCP_TRANSPORT', None)
        env2['ZIVO_MCP_PORT'] = 'abc'
        out2 = subprocess.run(
            [sys.executable, str(SERVER_SCRIPT), '--transport', 'streamable-http'], env=env2, cwd=str(ROOT),
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20,
        )
        self.assertNotEqual(out2.returncode, 0)
        self.assertIn('port must be an integer', out2.stderr + out2.stdout)
        self.assertIn('ZIVO_MCP_PORT', out2.stderr + out2.stdout)
        self.assertNotIn('Traceback', out2.stderr + out2.stdout)
        env3 = dict(os.environ)
        env3.pop('ZIVO_MCP_TRANSPORT', None)
        env3['ZIVO_MCP_PORT'] = '70000'
        out3 = subprocess.run(
            [sys.executable, str(SERVER_SCRIPT), '--transport', 'streamable-http'], env=env3, cwd=str(ROOT),
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20,
        )
        self.assertNotEqual(out3.returncode, 0)
        self.assertIn('port must be between 1 and 65535', out3.stderr + out3.stdout)

    def test_upload_size_cap_enforced_locally(self):
        big = self.allowed_dir / 'big.bin'
        big.write_bytes(b'x' * (1024 * 1024 + 1))
        _reset_requests()

        async def scenario(session, init):
            err = _err_text(await session.call_tool('zivo_attach_file', {'path': str(big)}))
            self.assertIn('MCP uploads are capped at 1 MB', err)
            self.assertEqual(len(REQUESTS), 0)

        asyncio.run(self._with_session(scenario, ZIVO_MCP_MAX_UPLOAD_MB='1'))

    def test_downstream_unreachable_returns_tool_error(self):
        params = self._server_params(ZIVO_MCP_URL='http://127.0.0.1:9')
        async def run():
            async with stdio_client(params) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    out = _err_text(await session.call_tool('zivo_health', {}))
                    self.assertIn('not reachable', out)
                    self.assertIn('ZIVO_MCP_URL', out)
                    chat_err = _err_text(await session.call_tool('zivo_chat', {'text': 'hello'}))
                    self.assertIn('not reachable', chat_err)
        asyncio.run(run())



class ZivoUrlValidationTests(unittest.TestCase):
    def test_base_url_env_precedence_and_validation(self):
        import zivo_mcp
        from unittest import mock as _mock
        cases = [
            ({}, 'https://zivo.fyi'),
            ({'ZIVO_URL': 'http://127.0.0.1:9999/'}, 'http://127.0.0.1:9999'),
            ({'ZIVO_URL': 'http://127.0.0.1:9999', 'ZIVO_MCP_URL': 'http://localhost:8788/'}, 'http://localhost:8788'),
            ({'ZIVO_MCP_URL': 'https://tutor.example/prefix/'}, 'https://tutor.example/prefix'),
            ({'ZIVO_MCP_URL': 'http://[::1]:8787'}, 'http://[::1]:8787'),
        ]
        for env, expected in cases:
            with _mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(zivo_mcp.zivo_base_url(), expected)
        bad = ['ftp://127.0.0.1:8787', '127.0.0.1:8787', 'http://127.0.0.1:8787?x=1', 'http://127.0.0.1:8787/#frag',
               'http://user:pass@127.0.0.1:8787', 'http://127.0.0.1:8787 bad', '', 'http://']
        for raw in bad:
            env = {'ZIVO_URL': raw}
            with _mock.patch.dict(os.environ, env, clear=True):
                if raw == '':
                    # Empty values fall back to the default rather than failing.
                    self.assertEqual(zivo_mcp.zivo_base_url(), 'https://zivo.fyi')
                else:
                    with self.assertRaises(zivo_mcp.ZivoApiError) as ctx:
                        zivo_mcp.zivo_base_url()
                    self.assertIn('invalid Zivo URL', str(ctx.exception))

    def test_cli_env_defaults_and_port_resolution(self):
        import zivo_mcp
        from unittest import mock as _mock
        base = {k: v for k, v in os.environ.items() if k not in ('ZIVO_MCP_TRANSPORT', 'ZIVO_MCP_PORT')}
        with _mock.patch.dict(os.environ, base, clear=True):
            self.assertEqual(zivo_mcp._build_parser().parse_args([]).transport, 'stdio')
            self.assertEqual(zivo_mcp._resolve_http_port(None), 8788)
        with _mock.patch.dict(os.environ, {**base, 'ZIVO_MCP_TRANSPORT': 'STREAMABLE-HTTP', 'ZIVO_MCP_PORT': '9123'}, clear=True):
            self.assertEqual(zivo_mcp._build_parser().parse_args([]).transport, 'streamable-http')
            self.assertEqual(zivo_mcp._resolve_http_port(None), 9123)
            self.assertEqual(zivo_mcp._resolve_http_port('9200'), 9200)
        with _mock.patch.dict(os.environ, {**base, 'ZIVO_MCP_TRANSPORT': '', 'ZIVO_MCP_PORT': ''}, clear=True):
            self.assertEqual(zivo_mcp._build_parser().parse_args([]).transport, 'stdio')
            self.assertEqual(zivo_mcp._resolve_http_port(None), 8788)
        for raw in ('abc', '0', '70000', '-1'):
            with _mock.patch.dict(os.environ, {**base, 'ZIVO_MCP_PORT': raw}, clear=True):
                with self.assertRaises(SystemExit) as ctx:
                    zivo_mcp._resolve_http_port(None)
                self.assertIn('port must be', str(ctx.exception))
        with _mock.patch.dict(os.environ, base, clear=True):
            with self.assertRaises(SystemExit) as ctx:
                zivo_mcp._resolve_http_port('abc')
            self.assertIn('--port', str(ctx.exception))


if __name__ == '__main__':
    unittest.main(verbosity=2)
