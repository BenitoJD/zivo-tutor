#!/usr/bin/env python3
"""Unit + mocked-handler tests for visual coherence: no phantom pictures in spoken replies."""
import base64
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')
import learning_blocks as lb
import tutor_app
import history_db
from diagram_harness import _write_request

QUIZ = {
    'question': 'Which statement best describes the Big Bang?',
    'options': [
        'An explosion of matter outward from one point into empty space',
        'The expansion of space itself, so the universe was hotter and denser in the past',
        'The moment the first stars and galaxies lit up',
        'A theory that the universe is static and unchanging',
    ],
    'answer': 1,
    'explanation': 'The Big Bang describes space itself expanding; option A is the tempting explosion misconception.',
}
QUIZ_MARKUP = '[ [QUIZ] ]'
GOOD_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 200" role="img" aria-label="Expansion grid">'
    '<title>Expansion grid</title><desc>Space itself stretches over time</desc>'
    '<rect x="8" y="8" width="304" height="184" rx="12" fill="#eef5ff"/>'
    '<text x="160" y="100" text-anchor="middle" font-size="18" fill="#12224a">Space expands</text></svg>'
).replace('[ [QUIZ] ]', '')
DIAGRAM_BLOCK = '[[DIAGRAM]]\n' + GOOD_SVG + '\n[[/DIAGRAM]]'


def quiz_block():
    return '[[QUIZ]]\n' + json.dumps(QUIZ) + '\n[[/QUIZ]]'


class _FakeHandler:
    def __init__(self):
        self.sent = None

    def _send(self, code, payload):
        self.sent = (code, payload)


def _turn(raw_reply):
    return {'text': raw_reply, 'seconds': 1.25, 'first_sec': 0.4, 'usage': {}, 'cache': None}


class RepairTests(unittest.TestCase):
    def test_big_bang_claim_is_repaired(self):
        raw = 'Happy to. Pick the answer that matches the picture we just built.'
        out, found = lb.repair_dangling_visual_references(raw)
        self.assertEqual(out, 'Happy to. Pick the answer that matches the explanation.')
        self.assertEqual(found, ['the picture we just built'])
        self.assertNotIn('picture', out.lower())

    def test_other_visual_claims_are_repaired(self):
        cases = {
            'Look at the diagram above.': 'Look at the explanation.',
            'The chart shows the expansion.': 'The explanation shows the expansion.',
            'Take a look at the diagram.': 'Take a look at the explanation.',
            'In the picture above, galaxies recede.': 'In the explanation, galaxies recede.',
            'See the figure below for details.': 'See the explanation for details.',
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                out, found = lb.repair_dangling_visual_references(raw)
                self.assertEqual(out, expected)
                self.assertEqual(len(found), 1)

    def test_hypotheticals_and_metaphors_untouched(self):
        for raw in (
            'The standard picture is called the Big Bang model.',
            'The big picture is that space itself expands.',
            'A diagram would help here later.',
            'We can draw a diagram next time.',
            'Imagine a picture of raisins in rising dough.',
        ):
            with self.subTest(raw=raw):
                out, found = lb.repair_dangling_visual_references(raw)
                self.assertEqual(out, raw)
                self.assertEqual(found, [])

    def test_prompts_require_same_reply_picture(self):
        instr = lb.block_instructions().lower()
        self.assertIn('same reply', instr)
        self.assertIn('matches the picture', instr)
        self.assertIn('never mention or imply a picture', instr)
        sys = tutor_app.SYSTEM.lower()
        self.assertIn('never refer to a picture', sys)
        self.assertIn('same reply', sys)
        self.assertIn('the picture we just built', sys)

    def test_recovery_request_identifies_missing_visual(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            _write_request(d, 'Quiz me on the Big Bang.', 'The universe expanded.', QUIZ, None, 'raw reply', recovery=True)
            text = (d / 'request.md').read_text(encoding='utf-8')
            self.assertIn('Missing visual recovery', text)
            self.assertIn('no diagram was included', text)
            self.assertIn('Which statement best describes the Big Bang?', text)
            _write_request(d, 'Quiz me.', 'The universe expanded.', QUIZ, None, 'raw reply', recovery=False)
            self.assertNotIn('Missing visual recovery', (d / 'request.md').read_text(encoding='utf-8'))


class ChatGuardTests(unittest.TestCase):
    def setUp(self):
        self.sid = 'visual-guard-test-' + self._testMethodName
        with tutor_app.SESS_LOCK:
            tutor_app.sessions.pop(self.sid, None)

    def tearDown(self):
        with tutor_app.SESS_LOCK:
            tutor_app.sessions.pop(self.sid, None)
        try:
            history_db.delete_session(self.sid)
        except Exception:
            pass

    def _call(self, raw_reply, extra=None, patches=()):
        handler = _FakeHandler()
        data = {'session_id': self.sid, 'text': 'Quiz me on the Big Bang.', 'speak': True}
        if extra:
            data.update(extra)
        with mock.patch.dict(os.environ, {'ZIVO_PI_DIAGRAM': '1'}), \
             mock.patch.object(tutor_app, 'run_tutor_turn', return_value=_turn(raw_reply)), \
             mock.patch.object(tutor_app, 'pi_available', return_value=True), \
             mock.patch.object(tutor_app, 'tts_b64', return_value=('', 0.0, 0.0)) as tts:
            for p in patches:
                p.start()
            try:
                with mock.patch.object(tutor_app, 'start_diagram_job', return_value='job-visual-1') as job:
                    tutor_app.H.api_chat(handler, data)
            finally:
                for p in reversed(patches):
                    p.stop()
        self.assertEqual(handler.sent[0], 200)
        return handler.sent[1], job, tts

    def test_chat_rewrites_missing_picture_and_queues_recovery(self):
        raw = 'Happy to. Pick the answer that matches the picture we just built.\n\n' + quiz_block()
        payload, job, tts = self._call(raw)
        self.assertEqual(payload['reply'], 'Happy to. Pick the answer that matches the explanation.')
        self.assertNotIn('picture', payload['reply'].lower())
        self.assertEqual(payload['quiz']['question'], QUIZ['question'])
        self.assertEqual(payload['quiz']['explanation'], QUIZ['explanation'])
        self.assertEqual(sorted(payload['quiz']['options']), sorted(QUIZ['options']))
        self.assertEqual(payload['quiz']['options'][payload['quiz']['answer']], QUIZ['options'][QUIZ['answer']])
        self.assertIsNone(payload['diagram'])
        self.assertEqual(payload['diagram_job'], 'job-visual-1')
        self.assertEqual(payload['diagram_engine'], 'pi-pending')
        self.assertIn('the picture we just built', payload['visual_guard'])
        self.assertTrue(payload['diagram_recovery'])
        args, kwargs = job.call_args
        self.assertEqual(args[0], 'Quiz me on the Big Bang.')
        self.assertEqual(args[1], payload['reply'])
        self.assertEqual(args[2], payload['quiz'])
        self.assertIsNone(args[3])
        self.assertEqual(args[4], raw)
        self.assertEqual(args[5], self.sid)
        self.assertTrue(kwargs.get('recovery'))
        self.assertEqual(job.call_count, 1)
        tts.assert_called_once_with('Happy to.', 1.0)
        self.assertTrue(payload['speech_more'])
        self.assertEqual([s['text'] for s in payload['speech_segments']],
                         ['Happy to.', 'Pick the answer that matches the explanation.'])
        notes = tutor_app.sessions[self.sid]['pending_notes']
        self.assertTrue(any('Visual coherence guard' in n for n in notes))
        self.assertEqual(tutor_app.sessions[self.sid]['last_diagram_turn'], 1)

    def test_chat_queues_cartoon_illustrator_style_from_profile(self):
        raw = 'Space itself stretches over time.\n\n' + DIAGRAM_BLOCK + '\n\n' + quiz_block()
        with mock.patch.object(tutor_app.history_db, 'get_learner_profile', return_value={'diagram_style': 'cartoon'}):
            payload, job, _ = self._call(raw)
        self.assertEqual(payload['diagram_job'], 'job-visual-1')
        self.assertEqual(payload['diagram_engine'], 'pi-pending')
        self.assertEqual(job.call_args.kwargs.get('style'), 'cartoon')

    def test_chat_keeps_valid_inline_diagram_and_queues_illustrator(self):
        raw = 'Space itself stretches over time.\n\n' + DIAGRAM_BLOCK + '\n\n' + quiz_block()
        payload, job, _ = self._call(raw)
        self.assertEqual(payload['reply'], 'Space itself stretches over time.')
        self.assertIsNotNone(payload['diagram'])
        self.assertIn('<svg', payload['diagram'])
        self.assertEqual(payload['visual_guard'], [])
        self.assertFalse(payload['diagram_recovery'])
        args, kwargs = job.call_args
        self.assertEqual(args[3], payload['diagram'])
        self.assertFalse(kwargs.get('recovery'))

    def test_chat_allows_visible_prior_diagram_reference(self):
        with tutor_app.SESS_LOCK:
            _now = time.time()
            tutor_app.sessions[self.sid] = {'created': _now, 'last_used': _now, 'last_effort': None, 'pending_notes': [], 'turn': 1, 'last_diagram_turn': 1}
        raw = 'Look at the chart above.\n\n' + quiz_block()
        payload, job, _ = self._call(raw)
        self.assertTrue(payload['reply'].startswith('Look at the chart above.'))
        self.assertEqual(payload['visual_guard'], [])
        self.assertFalse(payload['diagram_recovery'])
        self.assertIsNone(payload['diagram_job'])
        job.assert_not_called()
        self.assertEqual(tutor_app.sessions[self.sid]['turn'], 2)
        self.assertEqual(tutor_app.sessions[self.sid]['last_diagram_turn'], 1)

    def test_chat_skips_guard_for_learner_attachment(self):
        raw = 'Pick the answer that matches the picture above.\n\n' + quiz_block()
        p1 = mock.patch.object(tutor_app, 'get_attachments', return_value=[{'id': 'att1', 'name': 'diagram.png', 'kind': 'image'}])
        p2 = mock.patch.object(tutor_app, 'build_attachment_context', return_value='[attached image: diagram.png]')
        payload, job, _ = self._call(raw, extra={'attachments': ['att1']}, patches=[p1, p2])
        self.assertIn('matches the picture above', payload['reply'])
        self.assertEqual(payload['visual_guard'], [])
        self.assertFalse(payload['diagram_recovery'])
        self.assertIsNone(payload['diagram_job'])
        job.assert_not_called()

    def test_chat_treats_visual_study_blocks_as_present_visuals(self):
        study = {'blocks': [{'type': 'timeline', 'events': [
            {'when': '1947', 'title': 'Independence'}, {'when': '1950', 'title': 'Republic'}]}]}
        raw = 'Pick the right order below. Look at the chart above.\n\n[[STUDY]]\n' + json.dumps(study) + '\n[[/STUDY]]'
        payload, job, _ = self._call(raw)
        self.assertIn('Look at the chart above.', payload['reply'])
        self.assertEqual(payload['reply'], 'Pick the right order below. Look at the chart above.')
        self.assertEqual([b['type'] for b in payload['blocks']], ['timeline'])
        self.assertEqual(payload['visual_guard'], [])
        self.assertFalse(payload['diagram_recovery'])
        self.assertIsNone(payload['diagram_job'])
        job.assert_not_called()
        # Recall-only blocks (flashcards) are not pictures: a missing-picture claim is still repaired.
        recall = {'blocks': [{'type': 'flashcards', 'cards': [{'front': 'Q1', 'back': 'A1'}, {'front': 'Q2', 'back': 'A2'}]}]}
        raw2 = 'Pick the answer that matches the picture above.\n\n[[STUDY]]\n' + json.dumps(recall) + '\n[[/STUDY]]'
        payload2, job2, _ = self._call(raw2)
        self.assertEqual(payload2['reply'], 'Pick the answer that matches the explanation.')
        self.assertEqual(len(payload2['visual_guard']), 1)
        self.assertTrue(payload2['diagram_recovery'])
        self.assertEqual(payload2['diagram_job'], 'job-visual-1')
        self.assertEqual([b['type'] for b in payload2['blocks']], ['flashcards'])
        job2.assert_called_once()


class ProgressTraceTests(unittest.TestCase):
    def setUp(self):
        with tutor_app.PROGRESS_LOCK:
            tutor_app.progress_jobs.clear()

    def tearDown(self):
        with tutor_app.PROGRESS_LOCK:
            tutor_app.progress_jobs.clear()

    def test_trace_lifecycle_accumulates_reasoning_and_enforces_phases(self):
        tid = 'trace-unit-1'
        tutor_app._start_progress(tid)
        tutor_app._trace_event(tid, {'type': 'phase', 'phase': 'thinking'})
        tutor_app._trace_event(tid, {'type': 'thinking', 'delta': 'First idea. '})
        tutor_app._trace_event(tid, {'type': 'thinking', 'delta': 'Second idea.'})
        p = tutor_app.progress_jobs[tid]
        self.assertEqual(p['phase'], 'thinking')
        self.assertEqual(p['thinking'], 'First idea. Second idea.')
        self.assertEqual(p['thinking_chars'], 24)
        tutor_app._trace_event(tid, {'type': 'phase', 'phase': 'writing'})
        tutor_app._trace_event(tid, {'type': 'answer', 'chars': 40})
        tutor_app._trace_event(tid, {'type': 'phase', 'phase': 'thinking'})
        tutor_app._trace_event(tid, {'type': 'thinking', 'delta': 'late note'})
        self.assertEqual(p['phase'], 'writing')
        self.assertEqual(p['answer_chars'], 40)
        self.assertEqual(p['thinking_chars'], 33)
        tutor_app._finish_progress(tid)
        self.assertTrue(p['done'])
        self.assertEqual(p['phase'], 'done')
        tutor_app._trace_event(tid, {'type': 'thinking', 'delta': 'after done'})
        self.assertEqual(p['thinking_chars'], 33)

    def test_trace_tail_cap_and_pruning(self):
        tid = 'trace-unit-2'
        old_cap = tutor_app.TRACE_MAX_CHARS
        tutor_app.TRACE_MAX_CHARS = 20
        try:
            tutor_app._start_progress(tid)
            tutor_app._trace_event(tid, {'type': 'thinking', 'delta': '0123456789'})
            tutor_app._trace_event(tid, {'type': 'thinking', 'delta': 'abcdefghij'})
            tutor_app._trace_event(tid, {'type': 'thinking', 'delta': 'KLMNOPQRST'})
        finally:
            tutor_app.TRACE_MAX_CHARS = old_cap
        p = tutor_app.progress_jobs[tid]
        self.assertEqual(p['thinking'], 'abcdefghijKLMNOPQRST')
        self.assertEqual(p['thinking_chars'], 30)
        p['updated'] = time.time() - tutor_app.PROGRESS_TTL_SEC - 5
        tutor_app._prune_progress()
        self.assertNotIn(tid, tutor_app.progress_jobs)

    def test_trace_strips_long_dashes(self):
        tid = 'trace-unit-3'
        tutor_app._start_progress(tid)
        em = chr(0x2014)
        en = chr(0x2013)
        tutor_app._trace_event(tid, {'type': 'thinking', 'delta': 'alpha ' + em + ' beta ' + en + ' gamma'})
        text = tutor_app.progress_jobs[tid]['thinking']
        self.assertNotIn(em, text)
        self.assertNotIn(en, text)
        self.assertIn('alpha', text)
        self.assertIn('gamma', text)

    def test_progress_api_snapshot_and_missing(self):
        tid = 'trace-unit-api'
        tutor_app._start_progress(tid)
        tutor_app._trace_event(tid, {'type': 'thinking', 'delta': 'Working it out.'})
        tutor_app._trace_event(tid, {'type': 'answer', 'chars': 12})
        h = _FakeHandler()
        h.path = '/api/progress?id=' + tid
        tutor_app.H.api_progress(h)
        code, body = h.sent
        self.assertEqual(code, 200)
        self.assertTrue(body['ok'])
        self.assertEqual(body['id'], tid)
        self.assertEqual(body['phase'], 'writing')
        self.assertEqual(body['thinking'], 'Working it out.')
        self.assertEqual(body['answer_chars'], 12)
        self.assertFalse(body['done'])
        h2 = _FakeHandler()
        h2.path = '/api/progress?id=missing-trace'
        tutor_app.H.api_progress(h2)
        self.assertEqual(h2.sent[0], 404)
        self.assertFalse(h2.sent[1]['ok'])

    def test_trace_records_web_research_tool_phase_and_lines(self):
        tid = 'trace-tool-1'
        tutor_app._start_progress(tid)
        tutor_app._trace_event(tid, {'type': 'phase', 'phase': 'thinking'})
        tutor_app._trace_event(tid, {'type': 'thinking', 'delta': 'First idea. '})
        tutor_app._trace_event(tid, {'type': 'tool_start', 'name': 'web_research',
                                     'args': {'query': 'latest Node.js LTS', 'urls': ['https://nodejs.org/en/']}})
        p = tutor_app.progress_jobs[tid]
        self.assertEqual(p['phase'], 'searching')
        self.assertIn('First idea.', p['thinking'])
        self.assertIn('Searching the web for "latest Node.js LTS" and reading 1 link.', p['thinking'])
        tutor_app._trace_event(tid, {'type': 'tool_end', 'name': 'web_research', 'ok': True, 'query': 'latest Node.js LTS',
                                     'pages_read': 3, 'sites': ['nodejs.org', 'example.com', 'nodejs.org'], 'elapsed': 1.2})
        self.assertIn('Read 3 pages: nodejs.org, example.com.', p['thinking'])
        self.assertEqual(p['phase'], 'searching')
        tutor_app._trace_event(tid, {'type': 'phase', 'phase': 'thinking'})
        self.assertEqual(p['phase'], 'thinking')
        tutor_app._trace_event(tid, {'type': 'thinking', 'delta': 'After the search.'})
        self.assertIn('example.com.\n\nAfter the search.', p['thinking'])
        self.assertTrue(p['thinking'].endswith('After the search.'))
        self.assertEqual(p['thinking_chars'], len('First idea. ') + len('After the search.'))
        # Direct URL reads, snippet-only runs and failures get honest trace lines.
        tutor_app._trace_event(tid, {'type': 'tool_start', 'name': 'web_research',
                                     'args': {'urls': ['https://a.example', 'https://b.example']}})
        self.assertIn('Reading 2 shared links.', p['thinking'])
        tutor_app._trace_event(tid, {'type': 'tool_end', 'name': 'web_research', 'ok': True, 'pages_read': 0})
        self.assertIn('checking the snippets.', p['thinking'])
        em = chr(0x2014)
        tutor_app._trace_event(tid, {'type': 'tool_start', 'name': 'web_research', 'args': {'query': 'x ' + em + ' y'}})
        tutor_app._trace_event(tid, {'type': 'tool_end', 'name': 'web_research', 'ok': False, 'error': 'HTTP 503 ' + em + ' busy'})
        self.assertIn('Searching the web for "x - y".', p['thinking'])
        self.assertIn('Web search failed: HTTP 503 - busy. Answering without it.', p['thinking'])
        self.assertNotIn(em, p['thinking'])
        tutor_app._finish_progress(tid)
        tutor_app._trace_event(tid, {'type': 'tool_start', 'name': 'web_research', 'args': {'query': 'zzz-after-done'}})
        self.assertNotIn('zzz-after-done', p['thinking'])

    def test_trace_records_document_search_tool_lines(self):
        tid = 'trace-tool-2'
        tutor_app._start_progress(tid)
        tutor_app._trace_event(tid, {'type': 'tool_start', 'name': 'search_documents',
                                     'args': {'query': 'override code', 'attachment': 'handbook.pdf'}})
        p = tutor_app.progress_jobs[tid]
        self.assertEqual(p['phase'], 'searching')
        self.assertIn('Searching in handbook.pdf for "override code".', p['thinking'])
        tutor_app._trace_event(tid, {'type': 'tool_end', 'name': 'search_documents', 'ok': True, 'match_count': 3,
                                     'files': ['handbook.pdf'], 'files_searched': 1})
        self.assertIn('Found 3 matching passages in handbook.pdf.', p['thinking'])
        tutor_app._trace_event(tid, {'type': 'tool_start', 'name': 'search_documents', 'args': {'query': 'xylophone'}})
        self.assertIn('Searching in the attached files for "xylophone".', p['thinking'])
        tutor_app._trace_event(tid, {'type': 'tool_end', 'name': 'search_documents', 'ok': True, 'match_count': 0})
        self.assertIn('No passages matched those keywords; trying another angle.', p['thinking'])
        tutor_app._trace_event(tid, {'type': 'tool_start', 'name': 'search_documents', 'args': {'query': 'broken'}})
        tutor_app._trace_event(tid, {'type': 'tool_end', 'name': 'search_documents', 'ok': False, 'error': 'boom'})
        self.assertIn('Document search failed: boom.', p['thinking'])
        # The phase must not be dragged backwards from writing by a late tool event.
        tutor_app._trace_event(tid, {'type': 'answer', 'chars': 10})
        tutor_app._trace_event(tid, {'type': 'tool_start', 'name': 'search_documents', 'args': {'query': 'late'}})
        self.assertEqual(p['phase'], 'writing')

    def test_trace_tool_lines_respect_tail_cap_and_api_phase(self):
        tid = 'trace-tool-3'
        old_cap = tutor_app.TRACE_MAX_CHARS
        tutor_app.TRACE_MAX_CHARS = 140
        try:
            tutor_app._start_progress(tid)
            tutor_app._trace_event(tid, {'type': 'tool_start', 'name': 'web_research', 'args': {'query': 'q' * 200}})
            tutor_app._trace_event(tid, {'type': 'tool_end', 'name': 'web_research', 'ok': True, 'pages_read': 2, 'sites': ['example.com']})
        finally:
            tutor_app.TRACE_MAX_CHARS = old_cap
        text = tutor_app.progress_jobs[tid]['thinking']
        self.assertLessEqual(len(text), 140)
        self.assertTrue(text.endswith('Read 2 pages: example.com.'))
        h = _FakeHandler()
        h.path = '/api/progress?id=' + tid
        tutor_app.H.api_progress(h)
        code, body = h.sent
        self.assertEqual(code, 200)
        self.assertEqual(body['phase'], 'searching')
        self.assertIn('Read 2 pages: example.com.', body['thinking'])

    def test_trace_records_compaction_phase_and_lines(self):
        tid = 'trace-compact-1'
        tutor_app._start_progress(tid)
        p = tutor_app.progress_jobs[tid]
        tutor_app._trace_event(tid, {'type': 'compact_start', 'reason': 'threshold'})
        self.assertEqual(p['phase'], 'compacting')
        self.assertIn('The chat is getting long. Compacting earlier turns into a short memory summary.', p['thinking'])
        tutor_app._trace_event(tid, {'type': 'compact_end', 'reason': 'threshold', 'ok': True, 'tokens_before': 150000, 'tokens_after': 32000})
        self.assertIn('Compacted earlier turns: 150,000 to 32,000 tokens. Continuing with the summary.', p['thinking'])
        self.assertEqual(p['phase'], 'thinking')
        tutor_app._trace_event(tid, {'type': 'thinking', 'delta': 'Now I remember the key facts.'})
        self.assertIn('summary.\n\nNow I remember the key facts.', p['thinking'])
        tutor_app._trace_event(tid, {'type': 'compact_start', 'reason': 'overflow'})
        self.assertIn('went over the context limit. Compacting earlier turns and retrying.', p['thinking'])
        em = chr(0x2014)
        tutor_app._trace_event(tid, {'type': 'compact_end', 'reason': 'overflow', 'ok': False, 'error': 'summary ' + em + ' failed'})
        self.assertIn('Compaction did not finish: summary - failed. Continuing with the current context.', p['thinking'])
        self.assertNotIn(em, p['thinking'])
        tutor_app._trace_event(tid, {'type': 'compact_start', 'reason': 'manual'})
        self.assertIn('Compacting the conversation into a shorter memory.', p['thinking'])
        tutor_app._trace_event(tid, {'type': 'compact_end', 'reason': 'manual', 'ok': True, 'tokens_before': 0, 'tokens_after': 0, 'summary_chars': 420})
        self.assertIn('Compacted earlier turns into a memory summary of 420 characters. Continuing.', p['thinking'])
        tutor_app._trace_event(tid, {'type': 'compact_end', 'reason': 'threshold', 'ok': True, 'tokens_before': 1000, 'tokens_after': 1400, 'summary_chars': 0})
        self.assertIn('Compacted earlier turns into a memory summary. Continuing.', p['thinking'])
        tutor_app._trace_event(tid, {'type': 'answer', 'chars': 10})
        tutor_app._trace_event(tid, {'type': 'compact_start', 'reason': 'threshold'})
        self.assertEqual(p['phase'], 'writing')
        tutor_app._trace_event(tid, {'type': 'compact_end', 'reason': 'threshold', 'ok': True, 'tokens_before': 1000, 'tokens_after': 400})
        self.assertEqual(p['phase'], 'writing')


class UploadLimitTests(unittest.TestCase):
    def test_limits_are_one_gigabyte_in_client_ingest_and_server(self):
        self.assertEqual(tutor_app.MAX_UPLOAD_BYTES, 1024 * 1024 * 1024)
        self.assertEqual(tutor_app.MAX_UPLOAD_BYTES, lesson_ingest_max())
        self.assertGreaterEqual(tutor_app.MAX_UPLOAD_JSON_BYTES, 1_400_000_000)
        self.assertEqual(tutor_app.MAX_JSON_BODY_BYTES, 50_000_000)
        js = (Path(__file__).resolve().parent / 'web' / 'upload.js').read_text(encoding='utf-8')
        self.assertIn('maxFileBytes: 1024 * 1024 * 1024', js)
        self.assertIn("' GB'", js)
        self.assertNotIn('maxFileBytes: 20 * 1024 * 1024', js)
        self.assertNotIn('readFileBase64', js)

    def test_raw_binary_upload_streams_to_extraction(self):
        body = b'Hello raw upload world.\nSecond line.'
        h = _FakeHandler()
        h.path = '/api/upload?filename=notes.txt&mime=text%2Fplain'
        h.headers = {'Content-Length': str(len(body)), 'Content-Type': 'text/plain'}
        h.rfile = io.BytesIO(body)
        h.close_connection = False
        h._finish_upload = lambda filename, mime, raw, t0: tutor_app.H._finish_upload(h, filename, mime, raw, t0)
        q = parse_qs(urlparse(h.path).query)
        tutor_app.H.api_upload_raw(h, len(body), q)
        code, payload = h.sent
        self.assertEqual(code, 200, payload)
        self.assertEqual(payload['filename'], 'notes.txt')
        self.assertEqual(payload['format'], 'txt')
        self.assertEqual(payload['bytes'], len(body))
        self.assertIn('Hello raw upload world.', payload['preview'])
        rec = tutor_app.attachments.get(payload['id'])
        self.assertIsNotNone(rec)
        self.assertIn('Second line.', rec['text'])
        tutor_app.attachments.pop(payload['id'], None)

    def test_raw_upload_over_limit_returns_413_without_reading(self):
        h = _FakeHandler()
        h.path = '/api/upload?filename=huge.pdf&mime=application%2Fpdf'
        h.headers = {'Content-Length': str(tutor_app.MAX_UPLOAD_BYTES + 1)}
        h.rfile = io.BytesIO(b'')
        h.close_connection = False
        q = parse_qs(urlparse(h.path).query)
        tutor_app.H.api_upload_raw(h, tutor_app.MAX_UPLOAD_BYTES + 1, q)
        code, payload = h.sent
        self.assertEqual(code, 413)
        self.assertEqual(payload['error_code'], 'too_large')
        self.assertIn('1 GB', payload['error'])
        self.assertTrue(h.close_connection)
        self.assertEqual(h.rfile.tell(), 0)

    def test_legacy_json_upload_too_large_and_text_upload_ok(self):
        def upload_handler():
            h = _FakeHandler()
            h._finish_upload = lambda filename, mime, raw, t0: tutor_app.H._finish_upload(h, filename, mime, raw, t0)
            return h
        h = upload_handler()
        tutor_app.H.api_upload(h, {'filename': 'j.txt', 'mime': 'text/plain', 'b64': base64.b64encode(b'JSON path works.').decode()})
        self.assertEqual(h.sent[0], 200, h.sent[1])
        self.assertEqual(h.sent[1]['bytes'], len(b'JSON path works.'))
        tutor_app.attachments.pop(h.sent[1]['id'], None)
        h2 = upload_handler()
        with mock.patch.object(tutor_app, 'ingest_extract_text', return_value={'ok': False, 'error': 'That file is 1.2 GB; the upload limit is 1.0 GB.', 'error_code': 'too_large'}):
            tutor_app.H.api_upload(h2, {'filename': 'huge.pdf', 'mime': 'application/pdf', 'b64': 'JVBERg=='})
        self.assertEqual(h2.sent[0], 413)
        self.assertEqual(h2.sent[1]['error_code'], 'too_large')
        h3 = upload_handler()
        with self.assertRaises(ValueError):
            tutor_app.H.api_upload(h3, {'filename': 'x.pdf', 'mime': 'application/pdf', 'b64': ''})


def lesson_ingest_max():
    import file_ingest
    return file_ingest.MAX_UPLOAD_BYTES


if __name__ == '__main__':
    unittest.main(verbosity=2)
