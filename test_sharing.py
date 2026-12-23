#!/usr/bin/env python3
"""Tests for Workstream E sharing: share tokens, registry, public report and
artifact pages, rate limits, feature routes and quiz pack export / import.

Uses a dedicated PostgreSQL database ``zivo_ws_e`` and per-test tenant schemas.
"""
import json
import os
import unittest
import uuid
from contextlib import contextmanager
from unittest import mock

os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_ws_e'

import diagrams_studio
import feature_routes
import feature_sharing
import history_db
import sharing
import tenant

@contextmanager
def _conn(schema='public'):
    conn = history_db._raw_connect(schema)
    try:
        yield conn
    finally:
        try:
            conn.close()
        except Exception:
            pass


GOOD_ITEMS = [
    {'question': 'Which organelle makes ATP?', 'options': ['Nucleus', 'Mitochondrion', 'Ribosome', 'Golgi body'],
     'answer': 1, 'explanation': 'Mitochondria produce ATP through cellular respiration.'},
    {'question': 'Where is DNA stored in a eukaryote?', 'options': ['Cytoplasm', 'Cell wall', 'Nucleus', 'Lysosome'],
     'answer': 2, 'explanation': 'The nucleus contains the cell DNA.'},
]


class _FakeHandler:
    def __init__(self, path='/', client_address=('127.0.0.1', 50000), headers=None):
        self.path = path
        self.client_address = client_address
        self.headers = headers or {}
        self.sent = None
        self.web = None

    def _send(self, code, body, ctype='application/json', extra_headers=None):
        hdrs = {'Cache-Control': 'no-store'}
        if extra_headers:
            hdrs.update({str(k): str(v) for k, v in dict(extra_headers).items()})
        self.sent = {'code': code, 'body': body, 'ctype': ctype, 'headers': hdrs}

    def _send_web_bytes(self, raw, ctype, cache='no-cache', extra_headers=None, frame_options='DENY'):
        hdrs = {'Cache-Control': cache, 'X-Frame-Options': frame_options}
        if extra_headers:
            hdrs.update({str(k): str(v) for k, v in dict(extra_headers).items()})
        self.web = {'raw': bytes(raw), 'ctype': ctype, 'cache': cache,
                    'extra_headers': {str(k): str(v) for k, v in dict(extra_headers or {}).items()},
                    'frame_options': frame_options, 'headers': hdrs}

    def result_code(self):
        if self.web is not None:
            return 200
        return self.sent['code'] if self.sent else None

    def result_headers(self):
        if self.web is not None:
            return self.web['headers']
        return self.sent['headers'] if self.sent else {}

    def result_body(self):
        if self.web is not None:
            return self.web['raw']
        return self.sent['body'] if self.sent else None


class SharingPureTests(unittest.TestCase):
    def tearDown(self):
        sharing.reset_rate_limits()

    def test_tokens_and_format(self):
        t1 = sharing.generate_token()
        t2 = sharing.generate_token()
        self.assertEqual(len(t1), 43)
        self.assertNotEqual(t1, t2)
        self.assertTrue(sharing.validate_token_format(t1))
        self.assertTrue(sharing.validate_token_format('a' * 32))
        self.assertTrue(sharing.validate_token_format('A' * 64))
        self.assertFalse(sharing.validate_token_format('a' * 31))
        self.assertFalse(sharing.validate_token_format('a' * 65))
        self.assertFalse(sharing.validate_token_format('a' * 42 + '!'))
        self.assertFalse(sharing.validate_token_format('a' * 20 + ' ' + 'b' * 11))
        self.assertFalse(sharing.validate_token_format(None))
        self.assertFalse(sharing.validate_token_format(123))
        h = sharing.token_hash(t1)
        self.assertEqual(len(h), 64)
        self.assertEqual(h, sharing.token_hash(t1))
        self.assertNotEqual(h, t1)
        self.assertNotIn(t1, h)

    def test_rate_limit_token_buckets(self):
        sharing.reset_rate_limits()
        key = 'ip-' + uuid.uuid4().hex
        for _ in range(120):
            self.assertEqual(sharing.allow('token_get', key), (True, 0))
        allowed, retry = sharing.allow('token_get', key)
        self.assertFalse(allowed)
        self.assertGreaterEqual(retry, 1)
        # A separate scope has its own bucket.
        k2 = 'tenant-' + uuid.uuid4().hex
        for _ in range(60):
            self.assertTrue(sharing.allow('share_list', k2)[0])
        self.assertFalse(sharing.allow('share_list', k2)[0])
        k3 = 'tenant-' + uuid.uuid4().hex
        for _ in range(20):
            self.assertTrue(sharing.allow('share_create', k3)[0])
        self.assertFalse(sharing.allow('share_create', k3)[0])
        # Explicit custom limits work too.
        k4 = 'custom-' + uuid.uuid4().hex
        self.assertTrue(sharing.allow('anything', k4, limit=1, window_sec=60)[0])
        self.assertFalse(sharing.allow('anything', k4, limit=1, window_sec=60)[0])

    def test_public_headers_and_csp_constants(self):
        hdrs = sharing.public_headers()
        self.assertEqual(hdrs['Cache-Control'], 'no-store')
        self.assertEqual(hdrs['X-Robots-Tag'], 'noindex, nofollow, noarchive')
        self.assertEqual(hdrs['X-Frame-Options'], 'DENY')
        self.assertIn("default-src 'none'", hdrs['Content-Security-Policy'])
        self.assertIn("script-src 'none'", hdrs['Content-Security-Policy'])
        self.assertIn("style-src 'unsafe-inline'", hdrs['Content-Security-Policy'])
        self.assertIn("img-src data:", hdrs['Content-Security-Policy'])
        self.assertIn("base-uri 'none'", hdrs['Content-Security-Policy'])
        self.assertIn("form-action 'none'", hdrs['Content-Security-Policy'])
        self.assertIn("frame-ancestors 'none'", hdrs['Content-Security-Policy'])
        framed = sharing.public_headers(allow_self_frame=True)
        self.assertIn("frame-src 'self'", framed['Content-Security-Policy'])
        self.assertIn("script-src 'none'", framed['Content-Security-Policy'])
        viewer = sharing.public_headers(iframe_viewer=True)
        self.assertEqual(viewer['Content-Security-Policy'], sharing.DIAGRAM_IFRAME_CSP)
        self.assertEqual(
            viewer['Content-Security-Policy'],
            "frame-ancestors 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "img-src data: blob:; connect-src 'none'; base-uri 'none'; form-action 'none'",
        )
        self.assertEqual(viewer['X-Frame-Options'], 'SAMEORIGIN')

    def test_report_html_escaped_no_scripts(self):
        window = {
            'from': '2026-12-15', 'to': '2026-12-21', 'active_days': 3, 'messages': 10,
            'quizzes_answered': 2, 'quiz_correct': 1, 'quiz_accuracy': 50.0,
            'review_quiz_attempts': 2, 'review_quiz_correct': 2, 'review_accuracy': 100.0,
            'items_reviewed': 4, 'spoken_sec': 90.0,
        }
        report = {
            'generated_at': '2026-12-21T10:00:00+00:00',
            'learner': {'name': '<script>alert(1)</script><img src=x onerror=alert(2)>'},
            'redacted': False,
            'range': {'from': '2026-12-15', 'to': '2026-12-21', 'days': 7},
            'windows': {'7': window, '30': dict(window), '90': dict(window)},
            'mastery_now': {'total_items': 5, 'due_now': 2, 'mastered': 1},
            'topics': [{'topic': '<b>Cells</b>', 'total': 3, 'due': 1, 'mastered': 1,
                        'quiz_attempts': 2, 'quiz_correct': 1, 'quiz_accuracy': 50.0,
                        'flashcard_attempts': 1}],
            'notes': ['No "quotes" <script>x</script>'],
            'reflection': {'text': 'Reflect <img src=x onerror=1>', 'week_start': '2026-12-20'},
            'definitions': {'quiz_accuracy': 'safe <text>'},
        }
        out = sharing.render_report_share_html(report, days=7)
        self.assertTrue(out.startswith('<!DOCTYPE html>'))
        self.assertIn('noindex, nofollow, noarchive', out)
        self.assertIn('og:title', out)
        self.assertIn('og:description', out)
        self.assertIn('Last 7 days', out)
        self.assertIn('Last 30 days', out)
        self.assertIn('Last 90 days', out)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', out)
        self.assertNotIn('<script', out.lower())
        self.assertNotIn('<img', out.lower())
        self.assertNotIn('onerror=alert(2)>', out)
        self.assertNotIn('onclick=', out.lower())
        self.assertNotIn('contenteditable', out.lower())
        self.assertNotIn('<b>Cells</b>', out)
        self.assertIn('&lt;b&gt;Cells&lt;/b&gt;', out)
        self.assertIn('Weekly reflection', out)
        self.assertIn('Reflect &lt;img', out)
        self.assertNotIn('http://', out)
        self.assertNotIn('https://', out)
        redacted = dict(report, redacted=True, learner={'name': 'Learner'})
        redacted.pop('reflection', None)
        out2 = sharing.render_report_share_html(redacted, days=30)
        self.assertIn('name hidden', out2)
        self.assertNotIn('Weekly reflection', out2)
        self.assertNotIn('alert(1)', out2)

    def test_note_html_escaped_allowlisted(self):
        note = {
            'id': 1,
            'title': 'Title <script>alert(1)</script>',
            'subtitle': 'Sub <img src=x onerror=1>',
            'style': 'evil" onmouseover="alert(1)',
            'mode': 'nonsense',
            'paper': 'wallpaper',
            'kind': 'poster',
            'source_label': '<b>Source</b>',
            'updated_at': '2026-12-21T00:00:00+00:00',
            'content': {
                'title': 'Content <script>alert(3)</script>',
                'subtitle': 'Sub & <img src=x onerror=2>',
                'sections': [
                    {'heading': 'Head <b>1</b>', 'points': ['Point <script>x</script>', 'Second point']},
                    {'heading': '', 'points': ['Only point']},
                ],
            },
        }
        out = sharing.render_note_share_html(note)
        self.assertTrue(out.startswith('<!DOCTYPE html>'))
        self.assertIn('noindex, nofollow, noarchive', out)
        self.assertIn('og:title', out)
        self.assertIn('zsh-style-student', out)
        self.assertIn('zsh-paper-ruled', out)
        self.assertIn('zsh-kind-notes', out)
        self.assertNotIn('evil"', out)
        self.assertNotIn('wallpaper', out)
        self.assertNotIn('<script', out.lower())
        self.assertNotIn('<img', out.lower())
        self.assertNotIn('contenteditable', out.lower())
        self.assertNotIn('onmouseover=', out.lower())
        self.assertIn('&lt;script&gt;alert(3)&lt;/script&gt;', out)
        self.assertIn('Point &lt;script&gt;x&lt;/script&gt;', out)
        self.assertIn('Head &lt;b&gt;1&lt;/b&gt;', out)
        self.assertIn('Second point', out)
        empty = sharing.render_note_share_html({'id': 2, 'content': {}, 'style': 'formal', 'paper': 'grid'})
        self.assertIn('zsh-style-formal', empty)
        self.assertIn('zsh-paper-grid', empty)
        self.assertIn('no text yet', empty)

    def test_diagram_wrapper_escaped_and_sandboxed(self):
        token = sharing.generate_token()
        out = sharing.render_diagram_wrapper_html(token, 'Diagram <script>alert(1)</script>')
        self.assertTrue(out.startswith('<!DOCTYPE html>'))
        self.assertIn('noindex, nofollow, noarchive', out)
        self.assertIn('src="/s/%s/diagram"' % token, out)
        self.assertIn('sandbox="allow-scripts allow-downloads"', out)
        self.assertNotIn('allow-same-origin', out)
        self.assertNotIn('<script', out.lower())
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', out)
        with self.assertRaises(ValueError):
            sharing.render_diagram_wrapper_html('short', 'x')

    def test_import_rejects_bad_shapes_before_db(self):
        with self.assertRaises(ValueError):
            sharing.import_quiz_pack([])
        with self.assertRaises(ValueError):
            sharing.import_quiz_pack({'items': GOOD_ITEMS, 'blob': 'x' * (70 * 1024)})
        with self.assertRaises(ValueError):
            sharing.import_quiz_pack({'format': 'other.format', 'items': GOOD_ITEMS})
        with self.assertRaises(ValueError):
            sharing.import_quiz_pack({'format': 'zivo.quizpack.v1', 'version': 2, 'items': GOOD_ITEMS})
        with self.assertRaises(ValueError):
            sharing.import_quiz_pack('not json')
        with self.assertRaises(ValueError):
            sharing.import_quiz_pack({'items': []})

    def test_route_module_discovered(self):
        feature_routes.reset_cache()
        try:
            mods = feature_routes._discover()
            self.assertIn(feature_sharing, mods)
        finally:
            feature_routes.reset_cache()


class SharingDatabaseTests(unittest.TestCase):
    def setUp(self):
        history_db._ensure_auth_tables(force=True)
        self.schema = 'ws_e_' + uuid.uuid4().hex[:10]
        tokens = tenant.activate(self.schema, None)
        try:
            history_db._ensure_schema()
        finally:
            tenant.reset(tokens)
        self.tokens = tenant.activate(self.schema, None)
        sharing.reset_rate_limits()

    def tearDown(self):
        tenant.reset(self.tokens)
        try:
            with _conn('public') as conn:
                conn.execute('DELETE FROM public.share_registry WHERE user_schema = %s', (self.schema,))
                conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % self.schema)
                conn.commit()
        except Exception:
            pass
        sharing.reset_rate_limits()

    def _raw(self):
        return _conn(self.schema)

    def _save_note(self, title='Cell notes', points=None):
        points = points or ['Mitochondria make ATP.', 'The nucleus stores DNA.']
        content = {'title': title, 'subtitle': 'Quick sheet', 'sections': [{'heading': 'Key ideas', 'points': points}]}
        note = history_db.save_note(title=title, subtitle='Quick sheet', mode='detailed', style='student',
                                    paper='ruled', kind='notes', content=content)
        return note

    def _save_diagram(self, title='Cell map'):
        spec = {'diagram_type': 'tree', 'meta': {'title': title}, 'nodes': []}
        return history_db.save_diagram(title=title, diagram_type='tree', preset='classic', prompt='Cell map',
                                       source_kind='prompt', spec=spec)

    def _seed_report_data(self):
        with _conn(self.schema) as conn:
            conn.execute(
                "INSERT INTO learner_profile (id, name) VALUES (1, %s) ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name",
                ('Asha <b>X</b>',),
            )
            gid = int(conn.execute("INSERT INTO goal_spaces (name) VALUES ('Biology') RETURNING id").fetchone()['id'])
            conn.execute("INSERT INTO chat_sessions (id, title, goal_space_id) VALUES ('s-goal', 'Goal chat', %s)", (gid,))
            conn.execute("INSERT INTO chat_sessions (id, title) VALUES ('s-other', 'Other')")
            quiz = history_db._jsonb({'question': 'Q?', 'options': ['a', 'b', 'c', 'd'], 'answer': 1})
            conn.execute(
                "INSERT INTO messages (session_id, turn_index, role, content, created_at) "
                "VALUES ('s-goal', 0, 'user', 'hello', now())"
            )
            conn.execute(
                "INSERT INTO messages (session_id, turn_index, role, content, quiz, quiz_answer, quiz_answered_at, blocks, created_at) "
                "VALUES ('s-goal', 1, 'assistant', 'answer', %s, 1, now(), %s, now())",
                (quiz, history_db._jsonb([{'type': 'steps', 'title': 'Steps'}])),
            )
            conn.execute(
                "INSERT INTO messages (session_id, turn_index, role, content, created_at) "
                "VALUES ('s-other', 0, 'user', 'outside', now())"
            )
            item_goal = int(conn.execute(
                "INSERT INTO review_items (item_key, kind, source_session_id, topic, prompt, options, answer, due_at, interval_days, reps, streak, last_reviewed_at) "
                "VALUES ('e-goal-1', 'quiz', 's-goal', 'Cells', 'Q?', %s, 1, now() + interval '2 days', 30, 3, 3, now()) RETURNING id",
                (history_db._jsonb(['a', 'b', 'c', 'd']),),
            ).fetchone()['id'])
            conn.execute(
                "INSERT INTO review_items (item_key, kind, source_session_id, topic, prompt, due_at) "
                "VALUES ('e-other-1', 'flashcard', 's-other', 'Other', 'Card', now() - interval '1 hour')"
            )
            conn.execute(
                "INSERT INTO review_attempts (item_id, item_kind, session_id, selected, is_correct, grade, reviewed_at) "
                "VALUES (%s, 'quiz', 's-goal', 1, true, 'good', now())",
                (item_goal,),
            )
            conn.execute(
                "INSERT INTO weekly_reviews (goal_space_id, week_start, confidence, reflection) "
                "VALUES (%s, CURRENT_DATE, 4, %s)", (gid, 'Reflection <script>alert(1)</script> text'),
            )
            conn.commit()
        return gid

    # ── Artifact links ───────────────────────────────────────────────────
    def test_note_share_lifecycle_registry_and_revocation(self):
        note = self._save_note(title='Photosynthesis <script>alert(1)</script>')
        share = sharing.create_artifact_share('note', note['id'], expires_days=7)
        token = share['token']
        self.assertTrue(sharing.validate_token_format(token))
        self.assertEqual(share['url'], '/s/' + token)
        self.assertTrue(share['active'])
        th = sharing.token_hash(token)
        self.assertEqual(share['token_hash'], th)
        with self._raw() as conn:
            row = conn.execute('SELECT token_hash, kind, item_id, view_count FROM share_links WHERE id = %s',
                               (share['id'],)).fetchone()
        self.assertEqual(row['token_hash'], th)
        self.assertEqual(row['kind'], 'note')
        self.assertEqual(int(row['item_id']), int(note['id']))
        self.assertNotEqual(row['token_hash'], token)
        with _conn('public') as conn:
            reg = conn.execute('SELECT token_hash, user_schema, kind, link_id FROM public.share_registry WHERE token_hash = %s',
                               (th,)).fetchone()
            stored_all = json.dumps([dict(r) for r in conn.execute(
                'SELECT * FROM public.share_registry WHERE user_schema = %s', (self.schema,)).fetchall()], default=str)
        self.assertEqual(reg['user_schema'], self.schema)
        self.assertEqual(reg['kind'], 'note')
        self.assertEqual(int(reg['link_id']), share['id'])
        self.assertNotIn(token, stored_all)
        resolved = sharing.resolve_public_token(token)
        self.assertEqual(resolved, {'schema': self.schema, 'kind': 'note',
                                    'link_id': share['id'], 'token_hash': th})
        page = sharing.public_artifact_page(token)
        self.assertIsNotNone(page)
        self.assertEqual(page['kind'], 'note')
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', page['html'])
        self.assertNotIn('<script', page['html'].lower())
        self.assertNotIn('contenteditable', page['html'].lower())
        listing = sharing.list_artifact_shares(kind='note', item_id=note['id'])
        self.assertEqual(len(listing), 1)
        self.assertEqual(listing[0]['view_count'], 1)
        self.assertTrue(listing[0]['active'])
        self.assertNotIn('token', listing[0])
        self.assertNotIn('url', listing[0])
        # Second view increments again.
        sharing.public_artifact_page(token)
        self.assertEqual(sharing.list_artifact_shares(kind='note', item_id=note['id'])[0]['view_count'], 2)
        # Schema isolation: another tenant cannot see or revoke it.
        other = 'ws_e_other_' + uuid.uuid4().hex[:8]
        ot = tenant.activate(other, None)
        try:
            history_db._ensure_schema()
            self.assertEqual(sharing.list_artifact_shares(kind='note'), [])
            self.assertFalse(sharing.revoke_artifact_share(share['id']))
        finally:
            tenant.reset(ot)
            with _conn('public') as conn:
                conn.execute('DELETE FROM public.share_registry WHERE user_schema = %s', (other,))
                conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % other)
                conn.commit()
        # Revoke updates both rows and resolve returns None.
        self.assertTrue(sharing.revoke_artifact_share(share['id']))
        self.assertIsNone(sharing.resolve_public_token(token))
        self.assertIsNone(sharing.public_artifact_page(token))
        self.assertEqual(sharing.list_artifact_shares(kind='note', item_id=note['id']), [])
        all_rows = sharing.list_artifact_shares(kind='note', item_id=note['id'], include_inactive=True)
        self.assertEqual(len(all_rows), 1)
        self.assertIsNotNone(all_rows[0]['revoked_at'])
        self.assertFalse(all_rows[0]['active'])
        with _conn('public') as conn:
            reg = conn.execute('SELECT revoked_at FROM public.share_registry WHERE token_hash = %s', (th,)).fetchone()
        self.assertIsNotNone(reg['revoked_at'])
        self.assertFalse(sharing.revoke_artifact_share(999999))
        # Create + bulk revoke for item + delete source behavior.
        s2 = sharing.create_artifact_share('note', note['id'])
        s3 = sharing.create_artifact_share('note', note['id'], expires_days=365)
        self.assertEqual(sharing.revoke_links_for_item('note', note['id']), 2)
        self.assertIsNone(sharing.resolve_public_token(s2['token']))
        self.assertIsNone(sharing.resolve_public_token(s3['token']))
        s4 = sharing.create_artifact_share('note', note['id'])
        self.assertTrue(history_db.delete_note(note['id']))
        # Deleting the source row revokes its links immediately.
        self.assertIsNone(sharing.public_artifact_page(s4['token']))
        self.assertIsNone(sharing.resolve_public_token(s4['token']))
        self.assertEqual(sharing.revoke_for_item('note', note['id']), 0)
        self.assertIsNone(sharing.resolve_public_token(s4['token']))
        # Invalid inputs.
        with self.assertRaises(ValueError):
            sharing.create_artifact_share('bad', note['id'])
        with self.assertRaises(LookupError):
            sharing.create_artifact_share('note', 999999)
        with self.assertRaises(ValueError):
            sharing.create_artifact_share('note', note['id'], expires_days=0)
        with self.assertRaises(ValueError):
            sharing.create_artifact_share('note', note['id'], expires_days=366)

    def test_diagram_share_wrapper_iframe_render_and_errors(self):
        diagram = self._save_diagram(title='Cell <b>map</b>')
        share = sharing.create_artifact_share('diagram', diagram['id'], expires_days=30)
        token = share['token']
        page = sharing.public_artifact_page(token)
        self.assertIsNotNone(page)
        self.assertEqual(page['kind'], 'diagram')
        self.assertTrue(page['allow_self_frame'])
        self.assertIn('src="/s/%s/diagram"' % token, page['html'])
        self.assertIn('sandbox="allow-scripts allow-downloads"', page['html'])
        self.assertIn('Cell &lt;b&gt;map&lt;/b&gt;', page['html'])
        self.assertNotIn('<script', page['html'].lower())
        self.assertEqual(sharing.list_artifact_shares(kind='diagram', item_id=diagram['id'])[0]['view_count'], 1)
        fake_html = b'<!DOCTYPE html><html><head><title>x</title></head><body><div id="viewer">ok</div></body></html>'
        with mock.patch.object(diagrams_studio, 'render_diagram_html', return_value=fake_html) as render_mock:
            iframe = sharing.public_diagram_iframe(token)
        self.assertIsNotNone(iframe)
        self.assertTrue(iframe['ok'])
        self.assertIn(b'zivo-viewer-fit', iframe['html'])
        self.assertIn(b'<div id="viewer">ok</div>', iframe['html'])
        self.assertEqual(render_mock.call_args[0][0]['diagram_type'], 'tree')
        # Iframe requests do not double count views.
        self.assertEqual(sharing.list_artifact_shares(kind='diagram', item_id=diagram['id'])[0]['view_count'], 1)
        with mock.patch.object(diagrams_studio, 'render_diagram_html', side_effect=RuntimeError('render down')):
            err = sharing.public_diagram_iframe(token)
        self.assertIsNotNone(err)
        self.assertFalse(err['ok'])
        self.assertIn(b'Diagram unavailable', err['html'])
        with mock.patch.object(diagrams_studio, 'render_diagram_html', None):
            err2 = sharing.public_diagram_iframe(token)
        self.assertFalse(err2['ok'])
        self.assertIn(b'Diagram unavailable', err2['html'])
        # Kind mismatches.
        note = self._save_note()
        note_share = sharing.create_artifact_share('note', note['id'])
        report_share = sharing.create_report_share(days=7)
        self.assertIsNone(sharing.public_diagram_iframe(note_share['token']))
        self.assertIsNone(sharing.public_artifact_page(report_share['token']))
        self.assertIsNone(sharing.public_report_html(note_share['token']))
        # Expiry enforced from registry and tenant row.
        s_exp = sharing.create_artifact_share('diagram', diagram['id'], expires_days=1)
        with _conn('public') as conn:
            conn.execute("UPDATE public.share_registry SET expires_at = now() - interval '1 minute' WHERE token_hash = %s",
                         (sharing.token_hash(s_exp['token']),))
            conn.commit()
        self.assertIsNone(sharing.resolve_public_token(s_exp['token']))
        self.assertIsNone(sharing.public_artifact_page(s_exp['token']))
        # Revocation in registry alone is enough for token resolution.
        s_rev = sharing.create_artifact_share('diagram', diagram['id'], expires_days=5)
        with _conn('public') as conn:
            conn.execute("UPDATE public.share_registry SET revoked_at = now() WHERE token_hash = %s",
                         (sharing.token_hash(s_rev['token']),))
            conn.commit()
        self.assertIsNone(sharing.resolve_public_token(s_rev['token']))
        self.assertIsNone(sharing.public_artifact_page(s_rev['token']))

    def test_schema_guard_prevents_migration_on_public_lookup(self):
        old_schema = 'ws_e_old_' + uuid.uuid4().hex[:8]
        empty_schema = 'ws_e_empty_' + uuid.uuid4().hex[:8]
        try:
            with _conn('public') as conn:
                conn.execute('CREATE SCHEMA "%s"' % old_schema)
                conn.execute('CREATE SCHEMA "%s"' % empty_schema)
                conn.commit()
            with _conn(old_schema) as conn:
                conn.execute('CREATE TABLE schema_state (id INTEGER PRIMARY KEY CHECK (id = 1), '
                             'version INTEGER NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT now())')
                conn.execute('INSERT INTO schema_state (id, version) VALUES (1, 20)')
                conn.commit()
            self.assertIsNone(sharing.open_tenant_readonly(old_schema))
            self.assertIsNone(sharing.open_tenant_readonly(empty_schema))
            self.assertIsNone(sharing.open_tenant_readonly('bad schema!'))
            self.assertIsNone(sharing.open_tenant_readonly('ws_e_missing_' + uuid.uuid4().hex[:8]))
            token = sharing.generate_token()
            th = sharing.token_hash(token)
            with _conn('public') as conn:
                conn.execute(
                    "INSERT INTO public.share_registry (token_hash, user_schema, kind, link_id, expires_at) "
                    "VALUES (%s, %s, 'note', 1, now() + interval '1 day')",
                    (th, old_schema),
                )
                conn.commit()
            resolved = sharing.resolve_public_token(token)
            self.assertEqual(resolved['schema'], old_schema)
            self.assertIsNone(sharing.public_artifact_page(token))
            self.assertIsNone(sharing.public_report_html(token))
            # The old schema must remain untouched (version 20, no share tables added).
            with _conn(old_schema) as conn:
                ver = conn.execute('SELECT version FROM schema_state WHERE id = 1').fetchone()['version']
                tables = {r['tablename'] for r in conn.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname = %s", (old_schema,)).fetchall()}
            self.assertEqual(int(ver), 20)
            self.assertNotIn('share_links', tables)
            self.assertNotIn('report_shares', tables)
            with _conn(empty_schema) as conn:
                tables2 = {r['tablename'] for r in conn.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname = %s", (empty_schema,)).fetchall()}
            self.assertEqual(tables2, set())
        finally:
            with _conn('public') as conn:
                conn.execute('DELETE FROM public.share_registry WHERE user_schema IN (%s, %s)', (old_schema, empty_schema))
                conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % old_schema)
                conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % empty_schema)
                conn.commit()

    # ── Report shares ────────────────────────────────────────────────────
    def test_report_share_projection_redaction_reflection_and_goal_filter(self):
        gid = self._seed_report_data()
        share = sharing.create_report_share(days=7, expires_days=30, include_reflection=False, redact_name=True)
        token = share['token']
        self.assertTrue(sharing.validate_token_format(token))
        self.assertEqual(share['url'], '/share/report/' + token)
        self.assertEqual(share['days'], 7)
        self.assertTrue(share['redact_name'])
        self.assertFalse(share['include_reflection'])
        data = sharing.load_public_report(token)
        self.assertIsNotNone(data)
        report = data['report']
        self.assertEqual(report['learner']['name'], 'Learner')
        self.assertTrue(report['redacted'])
        self.assertNotIn('reflection', report)
        self.assertEqual(report['range']['days'], 7)
        self.assertEqual(set(report['windows'].keys()), {'7', '30', '90'})
        w7 = report['windows']['7']
        self.assertEqual(w7['messages'], 3)
        self.assertEqual(w7['quizzes_answered'], 1)
        self.assertEqual(w7['quiz_correct'], 1)
        self.assertEqual(w7['quiz_accuracy'], 100.0)
        self.assertEqual(w7['review_quiz_attempts'], 1)
        self.assertEqual(w7['review_accuracy'], 100.0)
        self.assertEqual(report['mastery_now']['total_items'], 2)
        self.assertEqual(report['mastery_now']['due_now'], 1)
        self.assertEqual(report['mastery_now']['mastered'], 1)
        topics = {t['topic']: t for t in report['topics']}
        self.assertEqual(topics['Cells']['mastered'], 1)
        html_text = data['html']
        self.assertIn('Prepared for a Zivo learner (name hidden)', html_text)
        self.assertNotIn('Asha', html_text)
        self.assertNotIn('Reflection', html_text)
        self.assertNotIn('Reflect &lt;script', html_text)
        self.assertIn('Last 7 days', html_text)
        self.assertIn('Last 30 days', html_text)
        self.assertIn('Last 90 days', html_text)
        # view count increments on load
        self.assertEqual(sharing.list_report_shares()[0]['view_count'], 1)
        self.assertEqual(sharing.list_report_shares()[0]['id'], share['id'])

        # Full options: goal-space filter, reflection opt-in, real name (escaped).
        share2 = sharing.create_report_share(days=30, expires_days=90, goal_space_id=gid,
                                             include_reflection=True, redact_name=False)
        self.assertEqual(share2['goal_space_id'], gid)
        self.assertTrue(share2['include_reflection'])
        self.assertFalse(share2['redact_name'])
        data2 = sharing.load_public_report(share2['token'])
        rep2 = data2['report']
        self.assertEqual(rep2['learner']['name'], 'Asha <b>X</b>')
        self.assertFalse(rep2['redacted'])
        self.assertEqual(rep2['goal_space_id'], gid)
        self.assertEqual(rep2['windows']['7']['messages'], 2)
        self.assertEqual(rep2['windows']['30']['messages'], 2)
        self.assertEqual(rep2['mastery_now']['total_items'], 1)
        self.assertEqual([t['topic'] for t in rep2['topics']], ['Cells'])
        self.assertIn('reflection', rep2)
        self.assertEqual(rep2['reflection']['text'], 'Reflection <script>alert(1)</script> text')
        self.assertIn('&lt;b&gt;X&lt;/b&gt;', data2['html'])
        self.assertIn('Asha &lt;b&gt;X&lt;/b&gt;', data2['html'])
        self.assertIn('Reflection &lt;script&gt;alert(1)&lt;/script&gt; text', data2['html'])
        self.assertNotIn('<script>alert(1)</script>', data2['html'])
        self.assertNotIn('<b>X</b>', data2['html'])
        listed = sharing.list_report_shares()
        self.assertEqual(len(listed), 2)
        self.assertNotIn('token', listed[0])
        # Goal-scoped redaction and payload shape.
        self.assertEqual(set(data['report']['windows']['7'].keys()) >= {'from', 'to', 'messages', 'daily'}, True)
        # Revoke one and verify both rows.
        self.assertTrue(sharing.revoke_report_share(share['id']))
        self.assertIsNone(sharing.resolve_public_token(token))
        self.assertIsNone(sharing.load_public_report(token))
        self.assertEqual(len(sharing.list_report_shares()), 1)
        self.assertTrue(sharing.revoke_report_share(share['id']))  # idempotent while row exists
        self.assertFalse(sharing.revoke_report_share(999999))
        # Expiry updates make token unusable.
        with _conn('public') as conn:
            conn.execute("UPDATE public.share_registry SET expires_at = now() - interval '1 minute' WHERE token_hash = %s",
                         (sharing.token_hash(share2['token']),))
            conn.commit()
        self.assertIsNone(sharing.resolve_public_token(share2['token']))
        self.assertIsNone(sharing.load_public_report(share2['token']))
        # Input validation.
        with self.assertRaises(ValueError):
            sharing.create_report_share(days=14)
        with self.assertRaises(ValueError):
            sharing.create_report_share(days=True)
        with self.assertRaises(ValueError):
            sharing.create_report_share(days=7, expires_days=91)
        with self.assertRaises(ValueError):
            sharing.create_report_share(days=7, expires_days=0)
        with self.assertRaises(LookupError):
            sharing.create_report_share(days=7, goal_space_id=999999)

    # ── Registry sync ────────────────────────────────────────────────────
    def test_sync_share_registry_rebuilds_and_removes_stale_rows(self):
        note = self._save_note()
        s_link = sharing.create_artifact_share('note', note['id'])
        s_report = sharing.create_report_share(days=7)
        with _conn('public') as conn:
            conn.execute('DELETE FROM public.share_registry WHERE user_schema = %s', (self.schema,))
            conn.commit()
        self.assertIsNone(sharing.resolve_public_token(s_link['token']))
        self.assertIsNone(sharing.resolve_public_token(s_report['token']))
        result = sharing.sync_share_registry()
        self.assertEqual(result, {'synced': 2, 'removed': 0})
        self.assertEqual(sharing.resolve_public_token(s_link['token'])['kind'], 'note')
        self.assertEqual(sharing.resolve_public_token(s_report['token'])['kind'], 'report')
        # Removing a tenant link row removes its registry row on the next sync.
        with self._raw() as conn:
            conn.execute('DELETE FROM share_links WHERE id = %s', (s_link['id'],))
            conn.commit()
        result2 = sharing.sync_share_registry(self.schema)
        self.assertEqual(result2, {'synced': 1, 'removed': 1})
        self.assertIsNone(sharing.resolve_public_token(s_link['token']))
        # Revoked state is carried over by sync.
        sharing.revoke_report_share(s_report['id'])
        with _conn('public') as conn:
            conn.execute('DELETE FROM public.share_registry WHERE user_schema = %s', (self.schema,))
            conn.commit()
        sharing.sync_share_registry()
        self.assertIsNone(sharing.resolve_public_token(s_report['token']))

    # ── Quiz packs ───────────────────────────────────────────────────────
    def test_quiz_pack_export_import_round_trip(self):
        created = history_db.create_quiz_pack('Cell biology', 'Cells', 'typed notes', GOOD_ITEMS)
        pack_id = created['pack_id']
        exported = sharing.export_quiz_pack(pack_id)
        self.assertEqual(exported['format'], 'zivo.quizpack.v1')
        self.assertEqual(exported['version'], 1)
        self.assertEqual(exported['title'], 'Cell biology')
        self.assertEqual(exported['topic'], 'Cells')
        self.assertEqual(len(exported['items']), 2)
        self.assertEqual(set(exported['items'][0].keys()), {'question', 'options', 'answer', 'explanation', 'topic'})
        self.assertEqual(exported['items'][0]['answer'], 1)
        self.assertEqual(len(exported['items'][0]['options']), 4)
        self.assertIsNone(sharing.export_quiz_pack(999999))
        # Export caps at 12 even if more bank rows point at one pack.
        with self._raw() as conn:
            for i in range(13):
                conn.execute(
                    "INSERT INTO question_bank (fingerprint, kind, topic, prompt, options, answer, explanation, source, pack_id, tags) "
                    "VALUES (%s, 'quiz', 'Cells', %s, %s, 0, 'Because.', 'quiz_pack', %s, '[]'::jsonb)",
                    ('extra-fp-%d' % i, 'Extra question %d?' % i,
                     history_db._jsonb(['a', 'b', 'c', 'd']), pack_id),
                )
            conn.commit()
        capped = sharing.export_quiz_pack(pack_id)
        self.assertEqual(len(capped['items']), 12)
        # Import adds new questions and dedupes repeats.
        payload = {
            'format': 'zivo.quizpack.v1', 'version': 1,
            'title': '  Fraction <basics>  ', 'topic': '  Fractions  ',
            'items': [
                {'question': 'What is 1/2 + 1/4?', 'options': ['1/6', '2/6', '3/4', '1/8'], 'answer': 2,
                 'explanation': 'Common denominator 4 gives 2/4 + 1/4 = 3/4.'},
                {'question': 'What is 1/3 as a decimal?', 'options': ['0.3', '0.33 repeating', '0.13', '1.3'], 'answer': 1,
                 'explanation': 'One third is a repeating decimal.'},
                {'question': 'Bad item', 'options': ['a', 'b'], 'answer': 0, 'explanation': 'x'},
                {'question': 'What is 1/2 + 1/4?', 'options': ['1/6', '2/6', '3/4', '1/8'], 'answer': 2,
                 'explanation': 'Duplicate.'},
            ],
        }
        res = sharing.import_quiz_pack(payload)
        self.assertTrue(res['ok'])
        self.assertEqual(res['added'], 2)
        self.assertEqual(res['duplicates'], 0)
        self.assertEqual(res['total_items'], 2)
        self.assertEqual(res['pack']['title'], 'Fraction <basics>')
        self.assertEqual(res['pack']['topic'], 'Fractions')
        self.assertGreater(res['pack']['id'], pack_id)
        # Exported copy can be imported again but dedupes against the bank.
        again = sharing.import_quiz_pack({'json': json.dumps(payload)})
        self.assertEqual(again['added'], 0)
        self.assertEqual(again['duplicates'], 2)
        self.assertEqual(again['total_items'], 2)
        # A different tenant starts with an empty bank and can import the exported pack.
        other = 'ws_e_q_' + uuid.uuid4().hex[:8]
        ot = tenant.activate(other, None)
        try:
            history_db._ensure_schema()
            fresh = sharing.import_quiz_pack(json.dumps(capped))
            self.assertEqual(fresh['added'], 12)
            self.assertEqual(fresh['duplicates'], 0)
            self.assertEqual(fresh['total_items'], 12)
            self.assertEqual(sharing.export_quiz_pack(fresh['pack']['id'])['title'], 'Cell biology')
        finally:
            tenant.reset(ot)
            with _conn('public') as conn:
                conn.execute('DELETE FROM public.share_registry WHERE user_schema = %s', (other,))
                conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % other)
                conn.commit()
        # Oversized / malformed imports.
        with self.assertRaises(ValueError) as cm:
            sharing.import_quiz_pack({'items': GOOD_ITEMS, 'blob': 'x' * 70000})
        self.assertIn('too large', str(cm.exception).lower())
        with self.assertRaises(ValueError):
            sharing.import_quiz_pack({'format': 'zivo.quizpack.v1', 'items': [{'question': 'bad'}]})

    # ── HTTP routes ──────────────────────────────────────────────────────
    def test_public_routes_headers_and_uniform_404(self):
        note = self._save_note(title='Public <script>alert(1)</script> note')
        diagram = self._save_diagram()
        note_share = sharing.create_artifact_share('note', note['id'])
        diag_share = sharing.create_artifact_share('diagram', diagram['id'])
        report_share = sharing.create_report_share(days=7)
        # Note page via pre-auth GET.
        h = _FakeHandler('/s/' + note_share['token'], client_address=('10.0.0.1', 1234))
        self.assertTrue(feature_sharing.handle_pre_auth_get(h, '/s/' + note_share['token']))
        self.assertEqual(h.result_code(), 200)
        self.assertEqual(h.web['ctype'], 'text/html; charset=utf-8')
        self.assertEqual(h.web['cache'], 'no-store')
        self.assertEqual(h.web['extra_headers']['X-Robots-Tag'], 'noindex, nofollow, noarchive')
        self.assertEqual(h.web['extra_headers']['Content-Security-Policy'], sharing.PUBLIC_CSP)
        self.assertEqual(h.web['frame_options'], 'DENY')
        self.assertIn(b'Public &lt;script&gt;alert(1)&lt;/script&gt; note', h.web['raw'])
        self.assertNotIn(b'<script>alert(1)</script>', h.web['raw'])
        # Report page.
        hr = _FakeHandler('/share/report/' + report_share['token'], client_address=('10.0.0.1', 1234))
        self.assertTrue(feature_sharing.handle_pre_auth_get(hr, '/share/report/' + report_share['token']))
        self.assertEqual(hr.result_code(), 200)
        self.assertEqual(hr.web['extra_headers']['Content-Security-Policy'], sharing.PUBLIC_CSP)
        self.assertIn(b'Last 7 days', hr.web['raw'])
        # Diagram wrapper allows same-origin iframe but keeps scripts off.
        hd = _FakeHandler('/s/' + diag_share['token'], client_address=('10.0.0.1', 1234))
        self.assertTrue(feature_sharing.handle_pre_auth_get(hd, '/s/' + diag_share['token']))
        self.assertEqual(hd.result_code(), 200)
        self.assertEqual(hd.web['extra_headers']['Content-Security-Policy'], sharing.PUBLIC_CSP_FRAMED)
        self.assertEqual(hd.web['frame_options'], 'DENY')
        self.assertIn(b'<iframe', hd.web['raw'])
        # Diagram iframe viewer uses viewer CSP and SAMEORIGIN.
        fake_html = b'<!DOCTYPE html><html><head></head><body>viewer</body></html>'
        with mock.patch.object(diagrams_studio, 'render_diagram_html', return_value=fake_html):
            hi = _FakeHandler('/s/' + diag_share['token'] + '/diagram', client_address=('10.0.0.1', 1234))
            self.assertTrue(feature_sharing.handle_pre_auth_get(hi, '/s/' + diag_share['token'] + '/diagram'))
        self.assertEqual(hi.result_code(), 200)
        self.assertEqual(hi.web['frame_options'], 'SAMEORIGIN')
        self.assertEqual(hi.web['cache'], 'no-store')
        self.assertEqual(hi.web['extra_headers']['Content-Security-Policy'], sharing.DIAGRAM_IFRAME_CSP)
        self.assertIn(b'viewer', hi.web['raw'])
        self.assertIn(b'zivo-viewer-fit', hi.web['raw'])
        # Render failure returns a safe error page in the iframe endpoint.
        with mock.patch.object(diagrams_studio, 'render_diagram_html', side_effect=RuntimeError('no render')):
            he = _FakeHandler('/s/' + diag_share['token'] + '/diagram', client_address=('10.0.0.1', 1234))
            self.assertTrue(feature_sharing.handle_pre_auth_get(he, '/s/' + diag_share['token'] + '/diagram'))
        self.assertEqual(he.result_code(), 200)
        self.assertEqual(he.web['extra_headers']['Content-Security-Policy'], sharing.DIAGRAM_IFRAME_CSP)
        self.assertIn(b'Diagram unavailable', he.web['raw'])
        # Uniform 404 for invalid, unknown, kind mismatch, missing source, revoked, expired.
        expected_404 = sharing.render_public_error_html('Not found', 'This link is not available.').encode('utf-8')
        cases = [
            '/s/short',
            '/share/report/short',
            '/s/' + ('Z' * 43),
            '/share/report/' + ('Z' * 43),
            '/s/' + report_share['token'],
            '/share/report/' + note_share['token'],
            '/s/' + note_share['token'] + '/diagram',
            '/s/' + note_share['token'] + '/diagram',
        ]
        for path in cases:
            h404 = _FakeHandler(path, client_address=('10.0.0.2', 1234))
            self.assertTrue(feature_sharing.handle_pre_auth_get(h404, path))
            self.assertEqual(h404.sent['code'], 404, path)
            self.assertEqual(h404.sent['body'], expected_404)
            self.assertEqual(h404.sent['headers']['Cache-Control'], 'no-store')
            self.assertEqual(h404.sent['headers']['X-Robots-Tag'], 'noindex, nofollow, noarchive')
            self.assertEqual(h404.sent['headers']['Content-Security-Policy'], sharing.PUBLIC_CSP)
        # Revoked and expired and missing source all use the same 404 page.
        note2 = self._save_note(title='Second')
        s_rev = sharing.create_artifact_share('note', note2['id'])
        sharing.revoke_artifact_share(s_rev['id'])
        s_del = sharing.create_artifact_share('note', note2['id'])
        history_db.delete_note(note2['id'])
        s_exp = sharing.create_artifact_share('note', note['id'], expires_days=1)
        with _conn('public') as conn:
            conn.execute("UPDATE public.share_registry SET expires_at = now() - interval '1 minute' WHERE token_hash = %s",
                         (sharing.token_hash(s_exp['token']),))
            conn.commit()
        for tok in (s_rev['token'], s_del['token'], s_exp['token']):
            h404 = _FakeHandler('/s/' + tok, client_address=('10.0.0.3', 1234))
            self.assertTrue(feature_sharing.handle_pre_auth_get(h404, '/s/' + tok))
            self.assertEqual(h404.sent['code'], 404)
            self.assertEqual(h404.sent['body'], expected_404)
        # Unrelated paths are not handled.
        hx = _FakeHandler('/api/health')
        self.assertFalse(feature_sharing.handle_pre_auth_get(hx, '/api/health'))
        self.assertFalse(feature_sharing.handle_pre_auth_get(hx, '/'))
        # Token GET rate limit: invalid tokens still consume the per-IP bucket.
        sharing.reset_rate_limits()
        ip = '10.9.9.9'
        for _ in range(120):
            hb = _FakeHandler('/s/short', client_address=(ip, 1234))
            self.assertTrue(feature_sharing.handle_pre_auth_get(hb, '/s/short'))
            self.assertEqual(hb.sent['code'], 404)
        h429 = _FakeHandler('/s/short', client_address=(ip, 1234))
        self.assertTrue(feature_sharing.handle_pre_auth_get(h429, '/s/short'))
        self.assertEqual(h429.sent['code'], 429)
        self.assertIn('Retry-After', h429.sent['headers'])
        self.assertEqual(h429.sent['headers']['Content-Security-Policy'], sharing.PUBLIC_CSP)

    def test_authenticated_share_and_quiz_routes(self):
        note = self._save_note()
        share_path = '/api/share'
        # POST /api/share
        hp = _FakeHandler(share_path)
        self.assertTrue(feature_sharing.handle_post_json(
            hp, '/api/share', {'kind': 'note', 'item_id': note['id'], 'expires_days': 14}))
        self.assertEqual(hp.sent['code'], 200)
        share = hp.sent['body']['share']
        self.assertEqual(share['url'], '/s/' + share['token'])
        # GET /api/share?kind=&item_id=
        hg = _FakeHandler('/api/share?kind=note&item_id=%d' % note['id'])
        self.assertTrue(feature_sharing.handle_get(hg, '/api/share'))
        self.assertEqual(hg.sent['code'], 200)
        self.assertEqual(len(hg.sent['body']['shares']), 1)
        self.assertEqual(hg.sent['body']['shares'][0]['view_count'], 0)
        # DELETE /api/share/<id>
        hdel = _FakeHandler('/api/share/%d' % share['id'])
        self.assertTrue(feature_sharing.handle_delete(hdel, '/api/share/%d' % share['id']))
        self.assertEqual(hdel.sent['code'], 200)
        self.assertTrue(hdel.sent['body']['revoked'])
        hdel2 = _FakeHandler('/api/share/%d' % share['id'])
        self.assertTrue(feature_sharing.handle_delete(hdel2, '/api/share/%d' % share['id']))
        self.assertEqual(hdel2.sent['code'], 200)
        # Invalid artifact share inputs.
        hbad = _FakeHandler('/api/share')
        self.assertTrue(feature_sharing.handle_post_json(hbad, '/api/share', {'kind': 'other', 'item_id': 1}))
        self.assertEqual(hbad.sent['code'], 400)
        hmiss = _FakeHandler('/api/share')
        self.assertTrue(feature_sharing.handle_post_json(hmiss, '/api/share', {'kind': 'note', 'item_id': 999999}))
        self.assertEqual(hmiss.sent['code'], 404)
        hbadq = _FakeHandler('/api/share?kind=note')
        self.assertTrue(feature_sharing.handle_get(hbadq, '/api/share'))
        self.assertEqual(hbadq.sent['code'], 400)
        # Report share routes.
        hpr = _FakeHandler('/api/report/shares')
        self.assertTrue(feature_sharing.handle_post_json(
            hpr, '/api/report/shares', {'days': 30, 'expires_days': 30, 'include_reflection': False}))
        self.assertEqual(hpr.sent['code'], 200)
        rs = hpr.sent['body']['share']
        self.assertEqual(rs['url'], '/share/report/' + rs['token'])
        self.assertTrue(rs['redact_name'])
        hgr = _FakeHandler('/api/report/shares')
        self.assertTrue(feature_sharing.handle_get(hgr, '/api/report/shares'))
        self.assertEqual(hgr.sent['code'], 200)
        self.assertEqual(len(hgr.sent['body']['shares']), 1)
        hdr = _FakeHandler('/api/report/shares/%d' % rs['id'])
        self.assertTrue(feature_sharing.handle_delete(hdr, '/api/report/shares/%d' % rs['id']))
        self.assertEqual(hdr.sent['code'], 200)
        hdr2 = _FakeHandler('/api/report/shares/%d' % rs['id'])
        self.assertTrue(feature_sharing.handle_delete(hdr2, '/api/report/shares/%d' % rs['id']))
        self.assertEqual(hdr2.sent['code'], 200)
        hbadr = _FakeHandler('/api/report/shares')
        self.assertTrue(feature_sharing.handle_post_json(hbadr, '/api/report/shares', {'days': 14}))
        self.assertEqual(hbadr.sent['code'], 400)
        # Quiz pack export / import routes.
        pack = history_db.create_quiz_pack('Route pack', 'Cells', 'typed notes', GOOD_ITEMS)
        hexp = _FakeHandler('/api/quiz_packs/%d/export' % pack['pack_id'])
        self.assertTrue(feature_sharing.handle_get(hexp, '/api/quiz_packs/%d/export' % pack['pack_id']))
        self.assertEqual(hexp.sent['code'], 200)
        self.assertEqual(hexp.sent['body']['format'], 'zivo.quizpack.v1')
        self.assertIn('zivo-quizpack-%d.json' % pack['pack_id'], hexp.sent['headers']['Content-Disposition'])
        hexp404 = _FakeHandler('/api/quiz_packs/999999/export')
        self.assertTrue(feature_sharing.handle_get(hexp404, '/api/quiz_packs/999999/export'))
        self.assertEqual(hexp404.sent['code'], 404)
        # Export without attachment header uses the same JSON shape for blob download.
        himp = _FakeHandler('/api/quiz_packs/import')
        self.assertTrue(feature_sharing.handle_post_json(himp, '/api/quiz_packs/import', {
            'format': 'zivo.quizpack.v1', 'version': 1, 'title': 'Imported', 'topic': 'Cells',
            'items': [GOOD_ITEMS[0]],
        }))
        self.assertEqual(himp.sent['code'], 200)
        self.assertEqual(himp.sent['body']['added'], 0)
        self.assertEqual(himp.sent['body']['duplicates'], 1)
        self.assertIn('pack', himp.sent['body'])
        himp400 = _FakeHandler('/api/quiz_packs/import')
        self.assertTrue(feature_sharing.handle_post_json(himp400, '/api/quiz_packs/import', {'items': []}))
        self.assertEqual(himp400.sent['code'], 400)
        himp413 = _FakeHandler('/api/quiz_packs/import')
        self.assertTrue(feature_sharing.handle_post_json(
            himp413, '/api/quiz_packs/import', {'items': GOOD_ITEMS, 'blob': 'x' * 70000}))
        self.assertEqual(himp413.sent['code'], 413)
        # Create rate limit (20/hour/tenant) returns 429 with Retry-After.
        sharing.reset_rate_limits()
        fake_share = {'id': 1, 'url': '/share/report/' + sharing.generate_token()}
        with mock.patch.object(feature_sharing.sharing, 'create_report_share', return_value=fake_share) as mk:
            for _ in range(20):
                h = _FakeHandler('/api/report/shares')
                self.assertTrue(feature_sharing.handle_post_json(h, '/api/report/shares', {'days': 7}))
                self.assertEqual(h.sent['code'], 200)
            h21 = _FakeHandler('/api/report/shares')
            self.assertTrue(feature_sharing.handle_post_json(h21, '/api/report/shares', {'days': 7}))
            self.assertEqual(h21.sent['code'], 429)
            self.assertIn('Retry-After', h21.sent['headers'])
            self.assertEqual(mk.call_count, 20)
        # List rate limit (60/min/tenant).
        sharing.reset_rate_limits()
        with mock.patch.object(feature_sharing.sharing, 'list_report_shares', return_value=[]) as ml:
            for _ in range(60):
                h = _FakeHandler('/api/report/shares')
                self.assertTrue(feature_sharing.handle_get(h, '/api/report/shares'))
                self.assertEqual(h.sent['code'], 200)
            h61 = _FakeHandler('/api/report/shares')
            self.assertTrue(feature_sharing.handle_get(h61, '/api/report/shares'))
            self.assertEqual(h61.sent['code'], 429)
            self.assertEqual(ml.call_count, 60)
        # Unrelated paths are not handled.
        hx = _FakeHandler('/api/other')
        self.assertFalse(feature_sharing.handle_get(hx, '/api/other'))
        self.assertFalse(feature_sharing.handle_post_json(hx, '/api/other', {}))
        self.assertFalse(feature_sharing.handle_delete(hx, '/api/other'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
