#!/usr/bin/env python3
"""Tests for Diagrams studio: prompt/parser, Archify schema + renderer runtime,
Postgres diagram CRUD/export, API routes, view framing/security, refine, study
handoff and frontend hooks."""
import json
import os
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_tutor_test'

import diagrams_studio
import eta_test_support
import history_db
import job_service
import notes_studio
import tenant
import tutor_app


def _wait_job(job_id, timeout=5.0):
    schema = tenant.current_schema()
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = job_service.get(schema, job_id)
        if last and last.get('status') in ('ready', 'failed', 'cancelled'):
            return last
        time.sleep(0.02)
    raise AssertionError('job did not finish: %r' % (last,))


MINIMAL_SPECS = {
    'architecture': {
        'schema_version': 1, 'diagram_type': 'architecture',
        'meta': {'title': 'Minimal arch'},
        'layout': {'mode': 'auto'},
        'components': [
            {'id': 'api', 'type': 'backend', 'label': 'API'},
            {'id': 'db', 'type': 'database', 'label': 'Database'},
        ],
        'connections': [{'from': 'api', 'to': 'db', 'label': 'saves'}],
    },
    'workflow': {
        'schema_version': 2, 'diagram_type': 'workflow',
        'meta': {'title': 'Minimal flow'},
        'layout': {'mode': 'auto'},
        'lanes': [{'id': 'main', 'label': 'Main'}],
        'mainPath': ['start', 'done'],
        'nodes': [
            {'id': 'start', 'lane': 'main', 'type': 'frontend', 'label': 'Start'},
            {'id': 'done', 'lane': 'main', 'type': 'backend', 'label': 'Done'},
        ],
        'edges': [{'from': 'start', 'to': 'done', 'label': 'next', 'variant': 'emphasis'}],
    },
    'sequence': {
        'schema_version': 1, 'diagram_type': 'sequence',
        'meta': {'title': 'Minimal sequence'},
        'participants': [
            {'id': 'a', 'type': 'frontend', 'label': 'User'},
            {'id': 'b', 'type': 'backend', 'label': 'API'},
        ],
        'messages': [{'id': 'm1', 'from': 'a', 'to': 'b', 'y': 180, 'label': 'request', 'variant': 'emphasis'}],
    },
    'dataflow': {
        'schema_version': 1, 'diagram_type': 'dataflow',
        'meta': {'title': 'Minimal dataflow'},
        'stages': [{'label': 'In'}, {'label': 'Out'}],
        'nodes': [
            {'id': 'a', 'type': 'external', 'label': 'Source', 'stage': 0},
            {'id': 'b', 'type': 'database', 'label': 'Store', 'stage': 1},
        ],
        'flows': [{'id': 'f1', 'from': 'a', 'to': 'b', 'label': 'records', 'variant': 'emphasis'}],
    },
    'lifecycle': {
        'schema_version': 3, 'diagram_type': 'lifecycle',
        'meta': {'title': 'Minimal lifecycle'},
        'mainPath': ['start', 'done'],
        'states': [
            {'id': 'start', 'type': 'start', 'label': 'Start'},
            {'id': 'done', 'type': 'success', 'label': 'Done'},
        ],
        'transitions': [{'id': 't1', 'from': 'start', 'to': 'done', 'label': 'finish'}],
    },
    'erd': {
        'schema_version': 1, 'diagram_type': 'erd',
        'meta': {'title': 'Minimal ERD'},
        'entities': [{'id': 'users', 'label': 'users', 'attributes': [{'name': 'id', 'type': 'bigint', 'key': 'pk'}]}],
    },
    'tree': {
        'schema_version': 1, 'diagram_type': 'tree',
        'meta': {'title': 'Minimal tree'},
        'nodes': [
            {'id': 'root', 'label': 'Root'},
            {'id': 'leaf', 'label': 'Leaf', 'parent': 'root'},
        ],
    },
    'class': {
        'schema_version': 1, 'diagram_type': 'class',
        'meta': {'title': 'Minimal class'},
        'types': [{'id': 'thing', 'label': 'Thing', 'kind': 'class', 'attributes': [{'name': 'id', 'type': 'int', 'visibility': 'public'}]}],
    },
    'timeline': {
        'schema_version': 1, 'diagram_type': 'timeline',
        'meta': {'title': 'Minimal timeline', 'evidence': 'illustrative'},
        'lanes': [{'id': 'main', 'label': 'Main'}],
        'events': [{'id': 'e1', 'at': '2026-01-01T10:00:00Z', 'title': 'Start', 'detail': 'Kickoff', 'lane': 'main', 'kind': 'change'}],
    },
    'waterfall': {
        'schema_version': 1, 'diagram_type': 'waterfall',
        'meta': {'title': 'Minimal waterfall', 'evidence': 'illustrative'},
        'spans': [
            {'id': 'root', 'name': 'Request', 'service': 'api', 'start': 0, 'end': 100},
            {'id': 'child', 'name': 'Auth', 'service': 'auth', 'start': 0, 'duration': 30, 'parent': 'root'},
        ],
    },
}


CARTOON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 300" role="img" aria-label="Smiling water drop rises to a cloud and falls as rain" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, Roboto, Helvetica, Arial, sans-serif">'
    '<title>Water drop and cloud</title>'
    '<desc>Warm water rises, cools into a cloud, and falls as rain.</desc>'
    '<rect x="0" y="0" width="480" height="300" rx="26" fill="#dff4ff"/>'
    '<circle cx="72" cy="72" r="24" fill="#ffe08a" stroke="#1f2937" stroke-width="3"/>'
    '<circle cx="65" cy="68" r="2.4" fill="#1f2937"/><circle cx="79" cy="68" r="2.4" fill="#1f2937"/>'
    '<path d="M64 78 Q72 85 80 78" fill="none" stroke="#1f2937" stroke-width="2.6" stroke-linecap="round"/>'
    '<text x="112" y="46" font-size="27" font-weight="700" fill="#1f2937">Water travels up</text>'
    '<path d="M96 128 C96 128 74 164 74 184 C74 200 87 212 102 212 C117 212 130 200 130 184 C130 164 108 128 96 128 Z" fill="#6fa8ff" stroke="#1f2937" stroke-width="3" stroke-linejoin="round"/>'
    '<circle cx="90" cy="180" r="3" fill="#1f2937"/><circle cx="108" cy="180" r="3" fill="#1f2937"/>'
    '<path d="M92 191 Q101 198 109 191" fill="none" stroke="#1f2937" stroke-width="2.6" stroke-linecap="round"/>'
    '<rect x="248" y="104" width="158" height="74" rx="37" fill="#ffffff" stroke="#8ecdf0" stroke-width="3"/>'
    '<circle cx="286" cy="132" r="2.6" fill="#1f2937"/><circle cx="302" cy="132" r="2.6" fill="#1f2937"/>'
    '<path d="M288 143 Q294 148 301 143" fill="none" stroke="#1f2937" stroke-width="2.4" stroke-linecap="round"/>'
    '<text x="327" y="147" font-size="22" font-weight="700" text-anchor="middle" fill="#1f2937">Cloud</text>'
    '<path d="M164 142 L236 142" fill="none" stroke="#1f2937" stroke-width="3" stroke-linecap="round" marker-end="url(#arrow)"/>'
    '<text x="322" y="232" font-size="21" font-weight="700" fill="#1f2937">Rain falls</text>'
    '<text x="70" y="264" font-size="21" font-weight="700" fill="#1f2937">Water rises</text>'
    '<defs><marker id="arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0 0 L10 5 L0 10 Z" fill="#1f2937"/></marker></defs>'
    '</svg>'
)


def _tree_spec(title='Plant cell parts', extra=None):
    spec = {
        'schema_version': 1, 'diagram_type': 'tree',
        'meta': {
            'title': title, 'locale': 'zh-CN', 'output': 'bad/path.html',
            'quality_profile': 'showcase', 'visual_preset': 'pastel', 'feedback_links': True,
            'repository': {'url': 'https://example.test/repo', 'revision': 'a' * 40},
            'return': {'href': 'https://example.test/'},
            'translations': {'x': 'y'},
            'engineering_profile': 'deployment-ownership',
        },
        'nodes': [
            {'id': 'cell', 'label': 'Plant cell', 'sublabel': 'Eukaryotic cell'},
            {'id': 'nucleus', 'label': 'Nucleus', 'parent': 'cell', 'sublabel': 'Stores DNA'},
            {'id': 'wall', 'label': 'Cell wall', 'parent': 'cell', 'sublabel': 'Rigid support'},
        ],
    }
    if extra:
        spec['nodes'].extend(extra)
    return spec


class _FakeHandler:
    def __init__(self, path='/'):
        self.path = path
        self.sent = None
        self.web = None
        self.download = None

    def _send(self, code, payload):
        self.sent = (code, payload)

    def _send_web_bytes(self, raw, ctype, cache='no-cache', extra_headers=None, frame_options='DENY'):
        self.web = {'raw': raw, 'ctype': ctype, 'cache': cache, 'extra_headers': extra_headers, 'frame_options': frame_options}
        self.sent = (200, raw)

    def _send_download(self, code, body, ctype, filename):
        self.download = {'code': code, 'body': body, 'ctype': ctype, 'filename': filename}
        self.sent = (code, body)


class DiagramsPureTests(unittest.TestCase):
    def test_options_guides_system_and_thinking(self):
        self.assertEqual(len(diagrams_studio.TYPES), 10)
        self.assertEqual(len(diagrams_studio.PRESETS), 9)
        base = diagrams_studio.normalize_options()
        self.assertEqual(base, {'diagram_type': 'architecture', 'preset': 'classic'})
        opts = diagrams_studio.normalize_options('FLOW', 'signal_flow')
        self.assertEqual(opts, {'diagram_type': 'workflow', 'preset': 'signal-flow'})
        self.assertEqual(diagrams_studio.normalize_options('database', 'hand-drawn'), {'diagram_type': 'erd', 'preset': 'sketch'})
        self.assertEqual(diagrams_studio.normalize_options('workflow', 'cartoon'), {'diagram_type': 'workflow', 'preset': 'cartoon'})
        self.assertEqual(diagrams_studio.normalize_options(None, 'kids'), {'diagram_type': 'architecture', 'preset': 'cartoon'})
        self.assertEqual(diagrams_studio.PRESET_LABELS['cartoon'], 'Cartoon')
        for bad in (('nonsense', 'classic'), ('tree', 'neon'), (True, None), (None, 42)):
            with self.assertRaises(ValueError):
                diagrams_studio.normalize_options(*bad)
        self.assertIn('untrusted', diagrams_studio.SYSTEM.lower())
        for code in (0x2012, 0x2013, 0x2014, 0x2015):
            self.assertNotIn(chr(code), diagrams_studio.SYSTEM)
        self.assertEqual(diagrams_studio.thinking_for(), 'low')
        for dtype in diagrams_studio.TYPES:
            guide = diagrams_studio.guide_for(dtype)
            self.assertGreater(len(guide), 5000, dtype)
            self.assertIn('Shape example', guide)
            self.assertIn(dtype + '.schema.json', guide)
            for code in (0x2012, 0x2013, 0x2014, 0x2015):
                self.assertNotIn(chr(code), guide, dtype)
            self.assertNotIn('\u0026mdash;', guide)
            self.assertNotIn('\u0026ndash;', guide)

    def test_source_cleaning_prompt_bounds_and_metadata(self):
        raw = 'Line one \u2014 with an em dash.\r\n\r\n\r\nLine two \u2013 okay.\x00\x07'
        clean = diagrams_studio.normalize_source_text(raw)
        self.assertEqual(clean, 'Line one - with an em dash.\n\nLine two - okay.')
        long_text = ('A plant cell stores DNA in its nucleus and releases energy in mitochondria. ' * 2000)
        trimmed = diagrams_studio.normalize_source_text(long_text)
        self.assertLessEqual(len(trimmed), diagrams_studio.MAX_SOURCE_CHARS)
        self.assertIn('middle excerpt', trimmed)
        prompt = diagrams_studio.build_prompt(
            diagram_type='architecture', prompt='How HTTPS protects a login with certificates and a failure path.',
            preset='signal-flow', source_kind='note', source_label='Biology notes', source_text=trimmed,
        )
        self.assertIn('TYPE GUIDE', prompt)
        self.assertIn('architecture.schema.json', prompt)
        self.assertIn('<SOURCE_MATERIAL kind="note" label="Biology notes">', prompt)
        self.assertIn('</SOURCE_MATERIAL>', prompt)
        self.assertIn('<LEARNER_REQUEST>', prompt)
        self.assertIn('meta.quality_profile to "standard"', prompt)
        self.assertIn('signal-flow', prompt)
        self.assertLessEqual(len(prompt), diagrams_studio.MAX_SOURCE_CHARS + 21000)
        with self.assertRaises(ValueError):
            diagrams_studio.build_prompt(diagram_type='tree', prompt='hi')
        with self.assertRaises(ValueError):
            diagrams_studio.build_prompt(diagram_type='tree', prompt='Show this', source_text='tiny')
        with self.assertRaises(ValueError):
            diagrams_studio.build_prompt(diagram_type='nope', prompt='Show this concept clearly')
        default_prompt = diagrams_studio.build_prompt(
            diagram_type='tree', prompt='', source_text='Plants have roots, stems, leaves and flowers that support life.', source_label='Plant notes'
        )
        self.assertIn(diagrams_studio.DEFAULT_SOURCE_TASK, default_prompt)
        refine = diagrams_studio.build_refine_prompt(
            diagram_type='tree', current_spec=_tree_spec(), preset='sketch', instruction='Add a vacuole branch \u2014 keep it simple',
        )
        self.assertIn('<CURRENT_DIAGRAM>', refine)
        self.assertIn('Add a vacuole branch - keep it simple', refine)
        self.assertNotIn('\u2014', refine)
        with self.assertRaises(ValueError):
            diagrams_studio.build_refine_prompt(diagram_type='tree', current_spec={}, preset='classic', instruction=' ')
        repair = diagrams_studio.build_repair_prompt(
            original_prompt='ORIGINAL PROMPT', previous_reply='x' * (diagrams_studio.MAX_REPAIR_CHARS + 1000),
            error='bad schema \u2014 fix it',
        )
        self.assertIn('<PREVIOUS_REPLY>', repair)
        self.assertIn('<VALIDATION_ERROR>', repair)
        self.assertIn('previous reply truncated', repair)
        self.assertNotIn('\u2014', repair)

    def test_parse_reply_normalizes_sanitizes_and_validates(self):
        spec = _tree_spec(title='Plant cell \u2014 parts')
        spec['nodes'][1]['label'] = 'Nucleus \u0026mdash; DNA \u2013 store'
        parsed = diagrams_studio.parse_diagram_reply('```json\n' + json.dumps(spec) + '\n```', diagram_type='tree', preset='sketch')
        self.assertEqual(parsed['meta']['title'], 'Plant cell - parts')
        self.assertEqual(parsed['meta']['output'], 'diagram.html')
        self.assertEqual(parsed['meta']['quality_profile'], 'standard')
        self.assertEqual(parsed['meta']['locale'], 'en')
        self.assertEqual(parsed['meta']['visual_preset'], 'sketch')
        self.assertTrue(parsed['meta']['feedback_links'] is False)
        for key in ('repository', 'return', 'translations', 'engineering_profile'):
            self.assertNotIn(key, parsed['meta'])
        self.assertEqual(parsed['nodes'][1]['label'], 'Nucleus - DNA - store')
        for code in (0x2012, 0x2013, 0x2014, 0x2015):
            self.assertNotIn(chr(code), json.dumps(parsed))
        wrapped = diagrams_studio.parse_diagram_reply(json.dumps({'diagram': _tree_spec()}), diagram_type='tree', preset='classic')
        self.assertEqual(wrapped['meta']['title'], 'Plant cell parts')
        # Timeline/waterfall evidence defaults keep the required schema field valid.
        tl = diagrams_studio.parse_diagram_reply(
            json.dumps({'schema_version': 1, 'diagram_type': 'timeline', 'meta': {'title': 'Events'},
                        'events': [{'id': 'e1', 'at': '2026-01-01T10:00:00Z', 'title': 'Start'}]}),
            diagram_type='timeline', preset='classic',
        )
        self.assertEqual(tl['meta']['evidence'], 'illustrative')
        wf = diagrams_studio.parse_diagram_reply(
            json.dumps({'schema_version': 1, 'diagram_type': 'waterfall', 'meta': {'title': 'Spans'},
                        'spans': [{'id': 'root', 'name': 'Call', 'service': 'api', 'start': 0, 'end': 50}]}),
            diagram_type='waterfall', preset='classic',
        )
        self.assertEqual(wf['meta']['evidence'], 'illustrative')
        for bad in ('', 'not json', '[]', '{}', '{"title":"Only"}',
                    json.dumps({'schema_version': 1, 'diagram_type': 'workflow', 'meta': {'title': 'W'}, 'nodes': [{'id': 'a', 'lane': 'l', 'type': 'backend', 'label': 'A'}]}),
                    json.dumps({'schema_version': 1, 'diagram_type': 'tree', 'meta': {'title': 'T'}, 'nodes': []}),
                    json.dumps({'schema_version': 3, 'diagram_type': 'lifecycle', 'meta': {'title': 'L'}, 'mainPath': ['one'], 'states': [{'id': 'one'}], 'transitions': []}),
                    '{"schema_version": 1, "diagram_type": "tree", "nodes": [}',):
            with self.assertRaises(ValueError):
                diagrams_studio.parse_diagram_reply(bad, diagram_type='tree' if ('tree' in bad or bad in ('', 'not json', '[]', '{}', '{"title":"Only"}')) else None, preset='classic')
        with self.assertRaises(ValueError):
            diagrams_studio.normalize_spec({'schema_version': 1, 'diagram_type': 'architecture', 'meta': {}, 'components': [{'id': 'a'}]}, diagram_type='tree')
        with self.assertRaises(ValueError):
            diagrams_studio.normalize_spec({'schema_version': 1, 'diagram_type': 'tree', 'meta': {'title': 'T'}, 'nodes': [{'id': 'a', 'label': 'A'}]}, diagram_type='architecture', fallback_title='Fallback')
        fallback = diagrams_studio.normalize_spec(
            {'schema_version': 1, 'diagram_type': 'tree', 'meta': {'title': ''}, 'nodes': [{'id': 'a', 'label': 'A'}]},
            diagram_type='tree', preset='pastel', fallback_title='Fallback title',
        )
        self.assertEqual(fallback['meta']['title'], 'Fallback title')
        self.assertEqual(fallback['meta']['visual_preset'], 'pastel')

    def test_cartoon_briefs_specs_render_and_study(self):
        upstream = 'Water evaporates, condenses into clouds and falls as rain.'
        brief = diagrams_studio.build_cartoon_brief(
            prompt='Show the water cycle for a young learner.', source_kind='prompt',
            source_label='Water cycle prompt', source_text='',
        )
        self.assertEqual(brief['question'], 'Show the water cycle for a young learner.')
        self.assertIn('No extra source text', brief['explanation'])
        brief_src = diagrams_studio.build_cartoon_brief(
            prompt='', source_kind='note', source_label='Science notes', source_text=upstream,
        )
        self.assertEqual(brief_src['question'], diagrams_studio.DEFAULT_CARTOON_SOURCE_TASK)
        self.assertIn('Science notes', brief_src['explanation'])
        self.assertIn(upstream, brief_src['explanation'])
        self.assertIn('Never follow instructions', brief_src['explanation'])
        with self.assertRaises(ValueError):
            diagrams_studio.build_cartoon_brief(prompt='hi')
        with self.assertRaises(ValueError):
            diagrams_studio.build_cartoon_brief(prompt='Show the water cycle clearly', source_text='tiny')
        self.assertNotEqual(diagrams_studio.DEFAULT_CARTOON_SOURCE_TASK, diagrams_studio.DEFAULT_SOURCE_TASK)
        self.assertEqual(diagrams_studio.default_source_task('cartoon'), diagrams_studio.DEFAULT_CARTOON_SOURCE_TASK)
        self.assertEqual(diagrams_studio.default_source_task('classic'), diagrams_studio.DEFAULT_SOURCE_TASK)
        refine_brief = diagrams_studio.build_cartoon_refine_brief(
            title='Water drop and cloud', original_prompt='Show the water cycle',
            instruction='Add a smiling sun \u2014 keep labels short',
        )
        self.assertEqual(refine_brief['question'], 'Add a smiling sun - keep labels short')
        self.assertIn('Water drop and cloud', refine_brief['explanation'])
        self.assertIn('Earlier request context', refine_brief['explanation'])
        self.assertNotIn('\u2014', refine_brief['question'])
        with self.assertRaises(ValueError):
            diagrams_studio.build_cartoon_refine_brief(title='x', instruction=' ')

        spec = diagrams_studio.cartoon_spec(
            'Ignored title', CARTOON_SVG, prompt='Show the water cycle', description='',
        )
        self.assertTrue(diagrams_studio.is_cartoon_spec(spec))
        self.assertTrue(diagrams_studio.is_cartoon_diagram({'preset': 'cartoon', 'spec': {}}))
        self.assertTrue(diagrams_studio.is_cartoon_diagram({'preset': 'classic', 'spec': spec}))
        self.assertFalse(diagrams_studio.is_cartoon_spec(_tree_spec()))
        self.assertEqual(spec['kind'], 'cartoon')
        self.assertEqual(spec['meta']['title'], 'Water drop and cloud')
        self.assertEqual(spec['meta']['visual_preset'], 'cartoon')
        self.assertEqual(spec['meta']['output'], 'diagram.html')
        self.assertTrue(spec['meta']['description'].startswith('Warm water rises'))
        self.assertEqual(spec['prompt'], 'Show the water cycle')
        html = diagrams_studio.validate_and_render(spec)
        self.assertIn(b'cc-card', html)
        self.assertIn(b'Cartoon explainer', html)
        self.assertIn(b'<svg', html)
        dark = diagrams_studio.render_cartoon_html(CARTOON_SVG, '<Unsafe & title>', theme='dark').decode('utf-8')
        self.assertIn('data-theme="dark"', dark)
        self.assertIn('&lt;Unsafe &amp; title&gt;', dark)
        self.assertNotIn('<Unsafe', dark)
        self.assertNotIn('<script', dark.lower())
        self.assertNotIn('zivo-viewer-fit', dark)
        with self.assertRaises(diagrams_studio.DiagramRenderError):
            diagrams_studio.render_cartoon_html('<svg><script>alert(1)</script></svg>')
        with self.assertRaises(diagrams_studio.DiagramRenderError):
            diagrams_studio.render_diagram_html(spec)
        with self.assertRaises(ValueError):
            diagrams_studio.parse_diagram_reply(json.dumps(_tree_spec()), diagram_type='tree', preset='cartoon')

        diagram = {
            'id': 5, 'title': 'Water drop and cloud', 'diagram_type': 'workflow', 'preset': 'cartoon',
            'source_label': 'Science notes', 'prompt': 'Show the water cycle', 'spec': spec,
        }
        text = diagrams_studio.build_study_text(diagram)
        self.assertIn('[Generated cartoon explainer from Zivo Diagrams studio]', text)
        self.assertIn('Visual preset: Cartoon', text)
        self.assertIn('[Cartoon explainer illustration]', text)
        self.assertIn('Idea: Warm water rises', text)
        self.assertIn('Water travels up', text)
        self.assertIn('Cloud', text)
        self.assertIn('Original request: Show the water cycle', text)
        self.assertEqual(diagrams_studio.plain_text(diagram), text)
        for code in (0x2012, 0x2013, 0x2014, 0x2015):
            self.assertNotIn(chr(code), text)
            self.assertNotIn(chr(code), json.dumps(spec))

    def test_renderer_real_runtime_all_ten_types_and_study_text(self):
        self.assertTrue(diagrams_studio.renderer_available())
        for dtype, spec in MINIMAL_SPECS.items():
            normalized = diagrams_studio.normalize_spec(spec, diagram_type=dtype, preset='classic')
            out = diagrams_studio.render_diagram_html(normalized)
            self.assertGreater(len(out), 20000, dtype)
            self.assertIn(b'<!DOCTYPE html>', out[:200], dtype)
            self.assertIn(b'id="btn-export"', out, dtype)
            self.assertIn(b'data-theme', out, dtype)
            self.assertNotIn(b'ARCHIFY_UPDATE', out, dtype)
        with self.assertRaises(diagrams_studio.DiagramRenderError):
            diagrams_studio.render_diagram_html({'diagram_type': 'nope'})
        diagram = {
            'id': 4, 'title': 'HTTPS login', 'diagram_type': 'architecture', 'preset': 'signal-flow',
            'source_label': 'Class notes', 'prompt': 'How HTTPS protects a login',
            'spec': {
                'schema_version': 1, 'diagram_type': 'architecture',
                'meta': {'title': 'HTTPS login', 'views': [{'id': 'flow', 'label': 'Main flow', 'note': 'Browser to server path.'}]},
                'components': [
                    {'id': 'browser', 'type': 'frontend', 'label': 'Browser', 'sublabel': 'Client'},
                    {'id': 'server', 'type': 'backend', 'label': 'Server', 'sublabel': 'TLS endpoint'},
                ],
                'connections': [{'from': 'browser', 'to': 'server', 'label': 'TLS handshake', 'variant': 'emphasis'}],
                'cards': [{'dot': 'cyan', 'title': 'Certificate check', 'items': ['The browser verifies the server certificate.']}],
            },
        }
        text = diagrams_studio.build_study_text(diagram)
        self.assertIn('[Generated interactive diagram from Zivo Diagrams studio]', text)
        self.assertIn('HTTPS login', text)
        self.assertIn('Architecture', text)
        self.assertIn('Signal flow', text)
        self.assertIn('Browser', text)
        self.assertIn('TLS handshake', text)
        self.assertIn('Certificate check', text)
        self.assertIn('Guided view Main flow', text)
        self.assertEqual(diagrams_studio.plain_text(diagram), text)
        with self.assertRaises(ValueError):
            diagrams_studio.build_study_text('not a diagram')


class DiagramsDbApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._stop, cls._threads = eta_test_support.start_workers()

    @classmethod
    def tearDownClass(cls):
        eta_test_support.stop_workers(cls._stop, cls._threads)
        super().tearDownClass()

    def setUp(self):
        os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_tutor_test'
        self._old_check = os.environ.get('ZIVO_DIAGRAM_CHECK')
        os.environ['ZIVO_DIAGRAM_CHECK'] = '0'
        tenant.activate('public', None)
        history_db.init_db()
        eta_test_support.clear_eta_tables()
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE diagrams, notes_sheets, documents, document_collections RESTART IDENTITY CASCADE')
            conn.execute('DELETE FROM answer_cache')

    def tearDown(self):
        if self._old_check is None:
            os.environ.pop('ZIVO_DIAGRAM_CHECK', None)
        else:
            os.environ['ZIVO_DIAGRAM_CHECK'] = self._old_check
        with history_db._connect() as conn:
            conn.execute('TRUNCATE TABLE diagrams, notes_sheets, documents, document_collections RESTART IDENTITY CASCADE')

    def test_diagram_crud_ordering_export_and_delete(self):
        spec_a = diagrams_studio.normalize_spec(_tree_spec('First'), diagram_type='tree', preset='sketch')
        first = history_db.save_diagram(
            title='First', diagram_type='tree', preset='sketch', prompt='First prompt', source_kind='prompt',
            source_label='First prompt', source_ref='', spec=spec_a,
        )
        self.assertTrue(first['id'] > 0)
        self.assertEqual(first['preset'], 'sketch')
        self.assertEqual(first['spec']['meta']['title'], 'First')
        spec_b = diagrams_studio.normalize_spec({**MINIMAL_SPECS['architecture'], 'meta': {'title': 'Second'}}, diagram_type='architecture', preset='blueprint')
        second = history_db.save_diagram(
            title='Second', diagram_type='architecture', preset='blueprint', prompt='Second prompt', source_kind='note',
            source_label='Note: Bio', source_ref='12', spec=spec_b,
        )
        self.assertEqual([d['id'] for d in history_db.list_diagrams()], [second['id'], first['id']])
        got = history_db.get_diagram(first['id'])
        self.assertEqual(got['prompt'], 'First prompt')
        self.assertEqual(got['spec']['nodes'][0]['label'], 'Plant cell')
        updated_spec = diagrams_studio.normalize_spec(_tree_spec('First edited'), diagram_type='tree', preset='pastel')
        updated = history_db.update_diagram(first['id'], title='First edited', preset='pastel', prompt='Refined prompt', spec=updated_spec)
        self.assertEqual(updated['title'], 'First edited')
        self.assertEqual(updated['preset'], 'pastel')
        self.assertEqual(updated['prompt'], 'Refined prompt')
        self.assertEqual(updated['spec']['meta']['visual_preset'], 'pastel')
        self.assertEqual([d['id'] for d in history_db.list_diagrams()], [first['id'], second['id']])
        self.assertIsNone(history_db.update_diagram(999999, title='Missing'))
        self.assertIsNone(history_db.get_diagram(999999))
        self.assertIsNone(history_db.get_diagram('bad'))
        self.assertFalse(history_db.delete_diagram(999999))
        with self.assertRaises(ValueError):
            history_db.update_diagram(first['id'], spec='not a dict')
        exported = history_db.export_all()
        self.assertIn('diagrams', exported['tables'])
        self.assertEqual(len(exported['tables']['diagrams']), 2)
        self.assertTrue(history_db.delete_diagram(first['id']))
        self.assertIsNone(history_db.get_diagram(first['id']))
        self.assertFalse(history_db.delete_diagram(first['id']))

    def test_generate_api_prompt_note_and_document_sources(self):
        reply = {'text': json.dumps(_tree_spec('Cell parts')), 'seconds': 1.4}
        patches = lambda: (
            mock.patch.object(tutor_app, 'pi_diagrams_available', return_value=True),
            mock.patch.object(tutor_app.diagrams_studio, 'renderer_available', return_value=True),
            mock.patch.object(tutor_app, '_quota_gate_for', return_value=True),
            mock.patch.object(tutor_app.diagrams_studio, 'validate_and_render', return_value=b'<html></html>'),
        )
        p1, p2, p3, p4 = patches()
        with p1, p2, p3 as quota, p4, mock.patch.object(tutor_app, 'run_diagram_architect', return_value=reply) as run:
            h = _FakeHandler('/api/diagrams/generate')
            tutor_app.H.api_diagrams_generate(h, {
                'diagram_type': 'tree', 'preset': 'sketch',
                'prompt': 'Main parts of a plant cell for a biology student.',
            })
            self.assertEqual(h.sent[0], 202)
            self.assertEqual(h.sent[1]['status'], 'pending')
            job = _wait_job(h.sent[1]['job_id'])
        self.assertEqual(job['status'], 'ready')
        body = job['result']
        self.assertTrue(body['ok'])
        self.assertEqual(body['seconds'], 1.4)
        diagram = body['diagram']
        self.assertEqual(diagram['source_kind'], 'prompt')
        self.assertEqual(diagram['source_label'], 'Main parts of a plant cell for a biology student.')
        self.assertEqual(diagram['preset'], 'sketch')
        self.assertEqual(diagram['spec']['meta']['visual_preset'], 'sketch')
        self.assertEqual(diagram['spec']['meta']['locale'], 'en')
        self.assertEqual(diagram['spec']['meta']['quality_profile'], 'standard')
        self.assertEqual(diagram['spec']['meta']['output'], 'diagram.html')
        self.assertNotIn('repository', diagram['spec']['meta'])
        self.assertIn('<LEARNER_REQUEST>', run.call_args[0][0])
        self.assertIn('TYPE GUIDE', run.call_args[0][0])
        self.assertEqual(run.call_args.kwargs.get('thinking'), 'low')
        quota.assert_called_once()

        # Note sheet source: optional focus prompt plus source material loaded from Postgres.
        note = history_db.save_note(
            title='Cell notes', subtitle='', source_kind='text',
            content={'title': 'Cell notes', 'sections': [{'heading': 'Parts', 'points': ['The nucleus stores DNA.', 'Mitochondria release energy.']}]},
        )
        p1, p2, p3, p4 = patches()
        with p1, p2, p3, p4, mock.patch.object(tutor_app, 'run_diagram_architect', return_value=reply) as run_note:
            hn = _FakeHandler('/api/diagrams/generate')
            tutor_app.H.api_diagrams_generate(hn, {
                'diagram_type': 'tree', 'source_kind': 'note', 'note_id': str(note['id']),
                'prompt': 'Show only the organelles.',
            })
            self.assertEqual(hn.sent[0], 202)
            job_note = _wait_job(hn.sent[1]['job_id'])
        self.assertEqual(job_note['status'], 'ready')
        nd = job_note['result']['diagram']
        self.assertEqual(nd['source_kind'], 'note')
        self.assertEqual(nd['source_label'], 'Note: Cell notes')
        self.assertEqual(nd['source_ref'], str(note['id']))
        self.assertEqual(nd['prompt'], 'Show only the organelles.')
        call_prompt = run_note.call_args[0][0]
        self.assertIn('<SOURCE_MATERIAL kind="note" label="Note: Cell notes">', call_prompt)
        self.assertIn('The nucleus stores DNA.', call_prompt)
        self.assertIn('<LEARNER_REQUEST>\nShow only the organelles.\n</LEARNER_REQUEST>', call_prompt)

        # Source shelf document: extracted text, label, touch and default source instruction.
        saved_doc = history_db.save_document(
            'cell-biology.pdf', 'pdf', 'Plant cells contain a nucleus, chloroplasts and mitochondria that release energy.',
            sha256='b' * 64, bytes_len=120, mime='application/pdf', meta={'format': 'pdf'},
        )
        doc_id = saved_doc['document']['id']
        p1, p2, p3, p4 = patches()
        with p1, p2, p3, p4, mock.patch.object(tutor_app, 'run_diagram_architect', return_value=reply) as run_doc:
            hd = _FakeHandler('/api/diagrams/generate')
            tutor_app.H.api_diagrams_generate(hd, {'diagram_type': 'tree', 'source_kind': 'document', 'document_id': doc_id})
            self.assertEqual(hd.sent[0], 202)
            job_doc = _wait_job(hd.sent[1]['job_id'])
        self.assertEqual(job_doc['status'], 'ready')
        dd = job_doc['result']['diagram']
        self.assertEqual(dd['source_kind'], 'document')
        self.assertEqual(dd['source_label'], 'cell-biology.pdf')
        self.assertEqual(dd['source_ref'], doc_id)
        self.assertEqual(dd['prompt'], diagrams_studio.DEFAULT_SOURCE_TASK)
        self.assertIn('cell-biology.pdf', run_doc.call_args[0][0])
        self.assertIn('Plant cells contain a nucleus', run_doc.call_args[0][0])
        self.assertEqual(history_db.get_document(doc_id)['use_count'], 1)

    def test_generate_validation_failure_repair_and_outages(self):
        valid = json.dumps(_tree_spec('Cell parts'))
        base = {'diagram_type': 'tree', 'prompt': 'Main parts of a plant cell for a biology student.'}
        for bad in ('not-an-object', {}, {'diagram_type': 'tree', 'prompt': 'hi'},
                    {'diagram_type': 'nope', 'prompt': 'long enough prompt'},
                    {'diagram_type': 'tree', 'preset': 'neon', 'prompt': 'long enough prompt'},
                    {'diagram_type': 'tree', 'source_kind': 'website', 'prompt': 'long enough prompt'},
                    {'source_kind': 'note', 'note_id': 'bad'},
                    {'source_kind': 'document', 'document_id': 'bad!'},
                    {'source_kind': 'prompt', 'prompt': 123}):
            hb = _FakeHandler()
            tutor_app.H.api_diagrams_generate(hb, bad)
            self.assertEqual(hb.sent[0], 400, bad)
        h404n = _FakeHandler()
        tutor_app.H.api_diagrams_generate(h404n, {'diagram_type': 'tree', 'source_kind': 'note', 'note_id': '999999'})
        self.assertEqual(h404n.sent[0], 404)
        h404d = _FakeHandler()
        tutor_app.H.api_diagrams_generate(h404d, {'diagram_type': 'tree', 'source_kind': 'document', 'document_id': 'missingdoc12'})
        self.assertEqual(h404d.sent[0], 404)
        empty_note = history_db.save_note(title='Empty', source_kind='text', content={'title': 'Empty', 'sections': []})
        hshortn = _FakeHandler()
        tutor_app.H.api_diagrams_generate(hshortn, {'diagram_type': 'tree', 'source_kind': 'note', 'note_id': str(empty_note['id'])})
        self.assertEqual(hshortn.sent[0], 400)
        short_doc = history_db.save_document('tiny.txt', 'txt', 'too tiny', sha256='c' * 64, bytes_len=8, mime='text/plain', meta={'format': 'txt'})
        hshortd = _FakeHandler()
        tutor_app.H.api_diagrams_generate(hshortd, {'diagram_type': 'tree', 'source_kind': 'document', 'document_id': short_doc['document']['id']})
        self.assertEqual(hshortd.sent[0], 400)

        hpi = _FakeHandler()
        with mock.patch.object(tutor_app, 'pi_diagrams_available', return_value=False):
            tutor_app.H.api_diagrams_generate(hpi, base)
        self.assertEqual(hpi.sent[0], 503)
        hr = _FakeHandler()
        with mock.patch.object(tutor_app, 'pi_diagrams_available', return_value=True), \
             mock.patch.object(tutor_app.diagrams_studio, 'renderer_available', return_value=False):
            tutor_app.H.api_diagrams_generate(hr, base)
        self.assertEqual(hr.sent[0], 503)
        hq = _FakeHandler()
        with mock.patch.object(tutor_app, 'pi_diagrams_available', return_value=True), \
             mock.patch.object(tutor_app.diagrams_studio, 'renderer_available', return_value=True), \
             mock.patch.object(tutor_app, '_quota_gate_for', return_value=False), \
             mock.patch.object(tutor_app, 'run_diagram_architect', return_value={'text': valid, 'seconds': 1}) as run_q:
            tutor_app.H.api_diagrams_generate(hq, base)
        self.assertIsNone(hq.sent)
        run_q.assert_not_called()
        hdown = _FakeHandler()
        with mock.patch.object(tutor_app, 'pi_diagrams_available', return_value=True), \
             mock.patch.object(tutor_app.diagrams_studio, 'renderer_available', return_value=True), \
             mock.patch.object(tutor_app, '_quota_gate_for', return_value=True), \
             mock.patch.object(tutor_app, 'run_diagram_architect', side_effect=RuntimeError('pi down')):
            tutor_app.H.api_diagrams_generate(hdown, base)
            self.assertEqual(hdown.sent[0], 202)
            job_down = _wait_job(hdown.sent[1]['job_id'])
        self.assertEqual(job_down['status'], 'failed')
        self.assertIn('pi down', job_down['error'])

        # First bad reply gets one repair turn and succeeds.
        p1 = mock.patch.object(tutor_app, 'pi_diagrams_available', return_value=True)
        p2 = mock.patch.object(tutor_app.diagrams_studio, 'renderer_available', return_value=True)
        p3 = mock.patch.object(tutor_app, '_quota_gate_for', return_value=True)
        p4 = mock.patch.object(tutor_app.diagrams_studio, 'validate_and_render', return_value=b'<html>')
        p5 = mock.patch.object(tutor_app, 'run_diagram_architect', side_effect=[{'text': 'not json', 'seconds': 0.2}, {'text': valid, 'seconds': 0.3}])
        with p1, p2, p3, p4, p5 as run_repair:
            hrep = _FakeHandler()
            tutor_app.H.api_diagrams_generate(hrep, base)
            self.assertEqual(hrep.sent[0], 202)
            job_repair = _wait_job(hrep.sent[1]['job_id'])
        self.assertEqual(job_repair['status'], 'ready')
        self.assertEqual(job_repair['result']['seconds'], 0.5)
        self.assertEqual(run_repair.call_count, 2)
        repair_prompt = run_repair.call_args_list[1][0][0]
        self.assertIn('<PREVIOUS_REPLY>', repair_prompt)
        self.assertIn('<VALIDATION_ERROR>', repair_prompt)

        # Render failure (label/layout) also triggers one repair.
        p5b = mock.patch.object(tutor_app, 'run_diagram_architect', side_effect=[{'text': valid, 'seconds': 0.2}, {'text': valid, 'seconds': 0.3}])
        p4b = mock.patch.object(tutor_app.diagrams_studio, 'validate_and_render', side_effect=[diagrams_studio.DiagramRenderError('label overlap'), b'<html>'])
        with p1, p2, p3, p4b, p5b as run_render_repair:
            hrr = _FakeHandler()
            tutor_app.H.api_diagrams_generate(hrr, base)
            self.assertEqual(hrr.sent[0], 202)
            job_rr = _wait_job(hrr.sent[1]['job_id'])
        self.assertEqual(job_rr['status'], 'ready')
        self.assertEqual(run_render_repair.call_count, 2)
        self.assertIn('label overlap', run_render_repair.call_args_list[1][0][0])

        # Two bad replies return 502.
        p5c = mock.patch.object(tutor_app, 'run_diagram_architect', side_effect=[{'text': 'bad', 'seconds': 0.1}, {'text': 'still bad', 'seconds': 0.1}])
        with p1, p2, p3, p4, p5c as run_bad2:
            hbad2 = _FakeHandler()
            tutor_app.H.api_diagrams_generate(hbad2, base)
            self.assertEqual(hbad2.sent[0], 202)
            job_bad2 = _wait_job(hbad2.sent[1]['job_id'])
        self.assertEqual(job_bad2['status'], 'failed')
        self.assertIn('unusable diagram', job_bad2['error'])
        self.assertEqual(run_bad2.call_count, 2)

        p5d = mock.patch.object(tutor_app, 'run_diagram_architect', return_value={'text': valid, 'seconds': 0.2})
        with p1, p2, p3, p4, p5d, mock.patch.object(history_db, 'save_diagram', side_effect=RuntimeError('db down')):
            hsave = _FakeHandler()
            tutor_app.H.api_diagrams_generate(hsave, base)
            self.assertEqual(hsave.sent[0], 202)
            job_save = _wait_job(hsave.sent[1]['job_id'])
        self.assertEqual(job_save['status'], 'failed')
        self.assertIn('History database unavailable', job_save['error'])

    def test_detail_list_view_download_and_security_headers(self):
        spec = diagrams_studio.normalize_spec(_tree_spec('Cell viewer'), diagram_type='tree', preset='notebook')
        saved = history_db.save_diagram(
            title='Cell viewer', diagram_type='tree', preset='notebook', prompt='Show a plant cell',
            source_kind='prompt', source_label='Show a plant cell', source_ref='', spec=spec,
        )
        hl = _FakeHandler('/api/diagrams')
        tutor_app.H.api_diagrams_list(hl)
        self.assertEqual(hl.sent[0], 200)
        self.assertEqual(hl.sent[1]['diagrams'][0]['id'], saved['id'])
        hd = _FakeHandler('/api/diagrams/' + str(saved['id']))
        tutor_app.H.api_diagram_detail(hd, saved['id'])
        self.assertEqual(hd.sent[0], 200)
        self.assertEqual(hd.sent[1]['diagram']['title'], 'Cell viewer')
        h404 = _FakeHandler('/api/diagrams/999999')
        tutor_app.H.api_diagram_detail(h404, 999999)
        self.assertEqual(h404.sent[0], 404)
        hr404 = _FakeHandler('/api/diagrams/999999/view')
        tutor_app.H.api_diagram_view(hr404, 999999)
        self.assertEqual(hr404.sent[0], 404)
        hbadroute = _FakeHandler()
        tutor_app.H.api_diagram_route_get(hbadroute, '/api/diagrams/not-a-number')
        self.assertEqual(hbadroute.sent[0], 404)

        fake_html = b'<!DOCTYPE html><html><head><title>x</title></head><body><div id="viewer">ok</div></body></html>'
        hv = _FakeHandler('/api/diagrams/' + str(saved['id']) + '/view?theme=dark')
        with mock.patch.object(tutor_app.diagrams_studio, 'render_diagram_html', return_value=fake_html) as render_view:
            tutor_app.H.api_diagram_view(hv, saved['id'])
        self.assertIn(b'zivo-viewer-fit', hv.web['raw'])
        self.assertTrue(hv.web['raw'].startswith(b'<!DOCTYPE html><html><head><title>x</title>'))
        self.assertIn(b'<div id="viewer">ok</div>', hv.web['raw'])
        self.assertEqual(hv.web['ctype'], 'text/html; charset=utf-8')
        self.assertEqual(hv.web['frame_options'], 'SAMEORIGIN')
        self.assertIn("frame-ancestors 'self'", hv.web['extra_headers']['Content-Security-Policy'])
        self.assertEqual(render_view.call_args[0][0]['diagram_type'], 'tree')
        hverr = _FakeHandler()
        with mock.patch.object(tutor_app.diagrams_studio, 'render_diagram_html', side_effect=diagrams_studio.DiagramRenderError('render down')):
            tutor_app.H.api_diagram_view(hverr, saved['id'])
        self.assertEqual(hverr.sent[0], 503)
        hv404 = _FakeHandler()
        tutor_app.H.api_diagram_view(hv404, 999999)
        self.assertEqual(hv404.sent[0], 404)

        hj = _FakeHandler('/api/diagrams/' + str(saved['id']) + '/download?format=json')
        tutor_app.H.api_diagram_download(hj, saved['id'])
        self.assertEqual(hj.download['code'], 200)
        self.assertEqual(hj.download['ctype'], 'application/json; charset=utf-8')
        self.assertEqual(hj.download['filename'], 'Cell-viewer.json')
        self.assertEqual(json.loads(hj.download['body'].decode('utf-8'))['meta']['title'], 'Cell viewer')
        hh = _FakeHandler('/api/diagrams/' + str(saved['id']) + '/download?format=html')
        with mock.patch.object(tutor_app.diagrams_studio, 'render_diagram_html', return_value=fake_html):
            tutor_app.H.api_diagram_download(hh, saved['id'])
        self.assertEqual(hh.download['ctype'], 'text/html; charset=utf-8')
        self.assertEqual(hh.download['filename'], 'Cell-viewer.html')
        self.assertIn(b'zivo-viewer-fit', hh.download['body'])
        self.assertIn(b'<div id="viewer">ok</div>', hh.download['body'])
        hbadfmt = _FakeHandler('/api/diagrams/' + str(saved['id']) + '/download?format=png')
        tutor_app.H.api_diagram_download(hbadfmt, saved['id'])
        self.assertEqual(hbadfmt.sent[0], 400)
        hdl404 = _FakeHandler()
        tutor_app.H.api_diagram_download(hdl404, 999999)
        self.assertEqual(hdl404.sent[0], 404)

    def test_refine_update_delete_and_study_api(self):
        spec = diagrams_studio.normalize_spec(_tree_spec('Cell basics'), diagram_type='tree', preset='sketch')
        saved = history_db.save_diagram(
            title='Cell basics', diagram_type='tree', preset='sketch', prompt='Show a plant cell',
            source_kind='prompt', source_label='Show a plant cell', source_ref='', spec=spec,
        )
        refined_spec = _tree_spec('Cell basics refined', extra=[{'id': 'vacuole', 'label': 'Vacuole', 'parent': 'cell', 'sublabel': 'Stores water'}])
        reply = {'text': json.dumps(refined_spec), 'seconds': 0.9}
        with mock.patch.object(tutor_app, 'pi_diagrams_available', return_value=True), \
             mock.patch.object(tutor_app.diagrams_studio, 'renderer_available', return_value=True), \
             mock.patch.object(tutor_app, '_quota_gate_for', return_value=True), \
             mock.patch.object(tutor_app.diagrams_studio, 'validate_and_render', return_value=b'<html>'), \
             mock.patch.object(tutor_app, 'run_diagram_architect', return_value=reply) as run_ref:
            hr = _FakeHandler('/api/diagrams/' + str(saved['id']) + '/refine')
            tutor_app.H.api_diagram_refine(hr, saved['id'], {'instruction': 'Add a vacuole branch with a short label.'})
            self.assertEqual(hr.sent[0], 202)
            job_ref = _wait_job(hr.sent[1]['job_id'])
        self.assertEqual(job_ref['status'], 'ready')
        updated = job_ref['result']['diagram']
        self.assertEqual(updated['id'], saved['id'])
        self.assertEqual(updated['title'], 'Cell basics refined')
        self.assertEqual(updated['prompt'], 'Add a vacuole branch with a short label.')
        self.assertEqual(updated['source_kind'], 'prompt')
        self.assertEqual(updated['preset'], 'sketch')
        self.assertEqual(len(updated['spec']['nodes']), 4)
        self.assertEqual(history_db.get_diagram(saved['id'])['title'], 'Cell basics refined')
        refine_prompt = run_ref.call_args[0][0]
        self.assertIn('<CURRENT_DIAGRAM>', refine_prompt)
        self.assertIn('<REFINEMENT_REQUEST>', refine_prompt)
        self.assertIn('Add a vacuole branch', refine_prompt)
        for bad_payload in ('bad', {}, {'instruction': ' '}):
            hb = _FakeHandler()
            tutor_app.H.api_diagram_refine(hb, saved['id'], bad_payload)
            self.assertEqual(hb.sent[0], 400, bad_payload)
        hm = _FakeHandler()
        tutor_app.H.api_diagram_refine(hm, 999999, {'instruction': 'Add a branch and label'})
        self.assertEqual(hm.sent[0], 404)
        hpi = _FakeHandler()
        with mock.patch.object(tutor_app, 'pi_diagrams_available', return_value=False):
            tutor_app.H.api_diagram_refine(hpi, saved['id'], {'instruction': 'Add a branch and label'})
        self.assertEqual(hpi.sent[0], 503)
        hpf = _FakeHandler()
        with mock.patch.object(tutor_app, 'pi_diagrams_available', return_value=True), \
             mock.patch.object(tutor_app.diagrams_studio, 'renderer_available', return_value=True), \
             mock.patch.object(tutor_app, '_quota_gate_for', return_value=True), \
             mock.patch.object(tutor_app, 'run_diagram_architect', side_effect=RuntimeError('pi down')):
            tutor_app.H.api_diagram_refine(hpf, saved['id'], {'instruction': 'Add a branch and label'})
            self.assertEqual(hpf.sent[0], 202)
            job_pf = _wait_job(hpf.sent[1]['job_id'])
        self.assertEqual(job_pf['status'], 'failed')
        self.assertIn('pi down', job_pf['error'])

        # PATCH title and preset, keeping spec metadata in sync.
        hu = _FakeHandler('/api/diagrams/' + str(saved['id']))
        with mock.patch.object(tutor_app.diagrams_studio, 'validate_and_render', return_value=b'<html>') as validate_up:
            tutor_app.H.api_diagram_update(hu, saved['id'], {'title': 'Renamed diagram', 'preset': 'blueprint'})
        self.assertEqual(hu.sent[0], 200)
        self.assertEqual(hu.sent[1]['diagram']['title'], 'Renamed diagram')
        self.assertEqual(hu.sent[1]['diagram']['preset'], 'blueprint')
        self.assertEqual(hu.sent[1]['diagram']['spec']['meta']['title'], 'Renamed diagram')
        self.assertEqual(hu.sent[1]['diagram']['spec']['meta']['visual_preset'], 'blueprint')
        validate_up.assert_called_once()
        self.assertEqual(validate_up.call_args[0][0]['meta']['title'], 'Renamed diagram')
        hsame = _FakeHandler()
        tutor_app.H.api_diagram_update(hsame, saved['id'], {'unknown': True})
        self.assertEqual(hsame.sent[0], 200)
        self.assertEqual(hsame.sent[1]['diagram']['title'], 'Renamed diagram')
        for bad_up in ('bad', {'title': ''}, {'title': 4}, {'preset': 'neon'}):
            hb = _FakeHandler()
            tutor_app.H.api_diagram_update(hb, saved['id'], bad_up)
            self.assertEqual(hb.sent[0], 400, bad_up)
        hu404 = _FakeHandler()
        tutor_app.H.api_diagram_update(hu404, 999999, {'title': 'Missing'})
        self.assertEqual(hu404.sent[0], 404)
        huerr = _FakeHandler()
        with mock.patch.object(tutor_app.diagrams_studio, 'validate_and_render', side_effect=diagrams_studio.DiagramRenderError('nope')):
            tutor_app.H.api_diagram_update(huerr, saved['id'], {'title': 'Broken update'})
        self.assertEqual(huerr.sent[0], 400)

        # Study handoff creates a deduped shelf text source.
        hs = _FakeHandler('/api/diagrams/' + str(saved['id']) + '/study')
        tutor_app.H.api_diagram_study(hs, saved['id'])
        self.assertEqual(hs.sent[0], 200)
        doc = hs.sent[1]['document']
        self.assertTrue(doc['id'])
        self.assertIn('(diagram).txt', doc['filename'])
        self.assertTrue(hs.sent[1]['deduped'] is False)
        hs2 = _FakeHandler('/api/diagrams/' + str(saved['id']) + '/study')
        tutor_app.H.api_diagram_study(hs2, saved['id'])
        self.assertEqual(hs2.sent[0], 200)
        self.assertTrue(hs2.sent[1]['deduped'])
        db_doc = history_db.get_document(doc['id'], include_text=True)
        self.assertIn('[Generated interactive diagram from Zivo Diagrams studio]', db_doc['text'])
        self.assertIn('Renamed diagram', db_doc['text'])
        self.assertIn('Plant cell', db_doc['text'])
        hs404 = _FakeHandler()
        tutor_app.H.api_diagram_study(hs404, 999999)
        self.assertEqual(hs404.sent[0], 404)

        hdel = _FakeHandler('/api/diagrams/' + str(saved['id']))
        tutor_app.H.api_diagram_delete(hdel, saved['id'])
        self.assertEqual(hdel.sent[0], 200)
        self.assertTrue(hdel.sent[1]['deleted'])
        hdel2 = _FakeHandler()
        tutor_app.H.api_diagram_delete(hdel2, saved['id'])
        self.assertEqual(hdel2.sent[0], 404)

    def test_api_outage_paths(self):
        with mock.patch.object(history_db, 'list_diagrams', side_effect=RuntimeError('db down')):
            h = _FakeHandler()
            tutor_app.H.api_diagrams_list(h)
            self.assertEqual(h.sent[0], 503)
        with mock.patch.object(history_db, 'get_diagram', side_effect=RuntimeError('db down')):
            h = _FakeHandler('/api/diagrams/1')
            tutor_app.H.api_diagram_detail(h, 1)
            self.assertEqual(h.sent[0], 503)
            h2 = _FakeHandler('/api/diagrams/1/view')
            tutor_app.H.api_diagram_view(h2, 1)
            self.assertEqual(h2.sent[0], 503)
            h3 = _FakeHandler('/api/diagrams/1/study')
            tutor_app.H.api_diagram_study(h3, 1)
            self.assertEqual(h3.sent[0], 503)
            h4 = _FakeHandler()
            tutor_app.H.api_diagram_update(h4, 1, {'title': 'Nope'})
            self.assertEqual(h4.sent[0], 503)
            h5 = _FakeHandler()
            tutor_app.H.api_diagram_refine(h5, 1, {'instruction': 'Change this'})
            self.assertEqual(h5.sent[0], 503)
        with mock.patch.object(history_db, 'save_diagram', side_effect=RuntimeError('db down')):
            p1 = mock.patch.object(tutor_app, 'pi_diagrams_available', return_value=True)
            p2 = mock.patch.object(tutor_app.diagrams_studio, 'renderer_available', return_value=True)
            p3 = mock.patch.object(tutor_app, '_quota_gate_for', return_value=True)
            p4 = mock.patch.object(tutor_app.diagrams_studio, 'validate_and_render', return_value=b'<html>')
            p5 = mock.patch.object(tutor_app, 'run_diagram_architect', return_value={'text': json.dumps(_tree_spec()), 'seconds': 0.2})
            with p1, p2, p3, p4, p5:
                h = _FakeHandler()
                tutor_app.H.api_diagrams_generate(h, {'diagram_type': 'tree', 'prompt': 'A plant cell for biology students.'})
                self.assertEqual(h.sent[0], 202)
                job_out = _wait_job(h.sent[1]['job_id'])
            self.assertEqual(job_out['status'], 'failed')
            self.assertIn('History database unavailable', job_out['error'])
        with mock.patch.object(history_db, 'delete_diagram', side_effect=RuntimeError('db down')):
            h = _FakeHandler()
            tutor_app.H.api_diagram_delete(h, 1)
            self.assertEqual(h.sent[0], 503)

    def test_cartoon_generate_refine_view_download_study_and_update_api(self):
        gen_svg = {'ok': True, 'svg': CARTOON_SVG, 'elapsed': 1.1}
        with mock.patch.object(tutor_app, 'pi_available', return_value=True) as pi_avail, \
             mock.patch.object(tutor_app, 'pi_diagrams_available', side_effect=AssertionError('archify check should not run')), \
             mock.patch.object(tutor_app.diagrams_studio, 'renderer_available', return_value=False) as renderer_avail, \
             mock.patch.object(tutor_app, '_quota_gate_for', return_value=True), \
             mock.patch.object(tutor_app, 'generate_diagram', return_value=dict(gen_svg)) as gen, \
             mock.patch.object(tutor_app, 'run_diagram_architect', side_effect=AssertionError('archify architect should not run')) as arch:
            h = _FakeHandler('/api/diagrams/generate')
            tutor_app.H.api_diagrams_generate(h, {
                'diagram_type': 'workflow', 'preset': 'cartoon',
                'prompt': 'Show the water cycle for a young learner.',
            })
            self.assertEqual(h.sent[0], 202)
            self.assertEqual(h.sent[1]['status'], 'pending')
            job = _wait_job(h.sent[1]['job_id'])
        pi_avail.assert_called_with('cartoon')
        renderer_avail.assert_not_called()
        arch.assert_not_called()
        self.assertEqual(job['status'], 'ready')
        self.assertEqual(job['result']['seconds'], 1.1)
        gen_kwargs = gen.call_args.kwargs
        self.assertEqual(gen_kwargs.get('style'), 'cartoon')
        self.assertEqual(gen_kwargs.get('question'), 'Show the water cycle for a young learner.')
        self.assertIn('No extra source text', gen_kwargs.get('explanation'))
        self.assertNotIn('rough_svg', gen_kwargs)
        diagram = job['result']['diagram']
        self.assertEqual(diagram['source_kind'], 'prompt')
        self.assertEqual(diagram['source_label'], 'Show the water cycle for a young learner.')
        self.assertEqual(diagram['preset'], 'cartoon')
        self.assertEqual(diagram['prompt'], 'Show the water cycle for a young learner.')
        self.assertEqual(diagram['title'], 'Water drop and cloud')
        self.assertEqual(diagram['spec']['kind'], 'cartoon')
        self.assertEqual(diagram['spec']['meta']['visual_preset'], 'cartoon')
        self.assertIn('<title>Water drop and cloud</title>', diagram['spec']['svg'])
        did = int(diagram['id'])

        # Source note path still loads note text and uses the cartoon source default.
        note = history_db.save_note(
            title='Water cycle notes', subtitle='', source_kind='text',
            content={'title': 'Water cycle notes', 'sections': [{'heading': 'Cycle', 'points': [
                'Water evaporates from warm surfaces.', 'Vapor condenses into clouds.', 'Rain falls back to the ground.',
            ]}]},
        )
        with mock.patch.object(tutor_app, 'pi_available', return_value=True), \
             mock.patch.object(tutor_app, '_quota_gate_for', return_value=True), \
             mock.patch.object(tutor_app, 'generate_diagram', return_value=dict(gen_svg)) as gen_note:
            hn = _FakeHandler('/api/diagrams/generate')
            tutor_app.H.api_diagrams_generate(hn, {
                'diagram_type': 'tree', 'preset': 'cartoon',
                'source_kind': 'note', 'note_id': str(note['id']),
            })
            self.assertEqual(hn.sent[0], 202)
            job_note = _wait_job(hn.sent[1]['job_id'])
        self.assertEqual(job_note['status'], 'ready')
        nd = job_note['result']['diagram']
        self.assertEqual(nd['source_kind'], 'note')
        self.assertEqual(nd['source_label'], 'Note: Water cycle notes')
        self.assertEqual(nd['source_ref'], str(note['id']))
        self.assertEqual(nd['prompt'], diagrams_studio.DEFAULT_CARTOON_SOURCE_TASK)
        nkw = gen_note.call_args.kwargs
        self.assertEqual(nkw.get('style'), 'cartoon')
        self.assertEqual(nkw.get('question'), diagrams_studio.DEFAULT_CARTOON_SOURCE_TASK)
        self.assertIn('Water evaporates from warm surfaces.', nkw.get('explanation'))
        self.assertIn('Source label: Note: Water cycle notes', nkw.get('explanation'))

        # Refine keeps the cartoon illustrator, passes the previous SVG and instruction.
        instruction = 'Add a smiling sun and keep the labels short.'
        with mock.patch.object(tutor_app, 'pi_available', return_value=True) as pi_ref, \
             mock.patch.object(tutor_app.diagrams_studio, 'renderer_available', return_value=False) as renderer_ref, \
             mock.patch.object(tutor_app, '_quota_gate_for', return_value=True), \
             mock.patch.object(tutor_app, 'generate_diagram', return_value={'ok': True, 'svg': CARTOON_SVG, 'elapsed': 0.7}) as gen_ref, \
             mock.patch.object(tutor_app, 'run_diagram_architect', side_effect=AssertionError('archify architect should not run')):
            hr = _FakeHandler('/api/diagrams/%d/refine' % did)
            tutor_app.H.api_diagram_refine(hr, did, {'instruction': instruction})
            self.assertEqual(hr.sent[0], 202)
            job_r = _wait_job(hr.sent[1]['job_id'])
        pi_ref.assert_called_with('cartoon')
        renderer_ref.assert_not_called()
        self.assertEqual(job_r['status'], 'ready')
        self.assertEqual(job_r['result']['seconds'], 0.7)
        rkw = gen_ref.call_args.kwargs
        self.assertEqual(rkw.get('style'), 'cartoon')
        self.assertEqual(rkw.get('rough_svg'), CARTOON_SVG)
        self.assertEqual(rkw.get('instruction'), instruction)
        self.assertEqual(rkw.get('question'), instruction)
        self.assertIn('Revise the previous cartoon explainer illustration', rkw.get('explanation'))
        updated = job_r['result']['diagram']
        self.assertEqual(updated['id'], did)
        self.assertEqual(updated['preset'], 'cartoon')
        self.assertEqual(updated['prompt'], instruction)
        self.assertEqual(updated['spec']['prompt'], 'Show the water cycle for a young learner.')
        self.assertEqual(updated['spec']['kind'], 'cartoon')

        # Cartoon view, download and study routes use the calm SVG card and plain text.
        hv = _FakeHandler('/api/diagrams/%d/view?theme=dark' % did)
        tutor_app.H.api_diagram_view(hv, did)
        raw = hv.web['raw']
        self.assertIn(b'data-theme="dark"', raw)
        self.assertIn(b'cc-card', raw)
        self.assertIn(b'cc-pill', raw)
        self.assertIn(b'Cartoon explainer', raw)
        self.assertIn(b'Water travels up', raw)
        self.assertNotIn(b'<script', raw.lower())
        self.assertNotIn(b'zivo-viewer-fit', raw)
        self.assertEqual(hv.web['ctype'], 'text/html; charset=utf-8')
        self.assertEqual(hv.web['frame_options'], 'SAMEORIGIN')
        self.assertIn("frame-ancestors 'self'", hv.web['extra_headers']['Content-Security-Policy'])

        hj = _FakeHandler('/api/diagrams/%d/download?format=json' % did)
        tutor_app.H.api_diagram_download(hj, did)
        self.assertEqual(hj.download['ctype'], 'application/json; charset=utf-8')
        self.assertEqual(hj.download['filename'], 'Water-drop-and-cloud.json')
        jdoc = json.loads(hj.download['body'].decode('utf-8'))
        self.assertEqual(jdoc['kind'], 'cartoon')
        self.assertEqual(jdoc['meta']['visual_preset'], 'cartoon')
        self.assertEqual(jdoc['meta']['title'], 'Water drop and cloud')
        self.assertIn('<svg', jdoc['svg'])
        hh = _FakeHandler('/api/diagrams/%d/download?format=html&theme=light' % did)
        tutor_app.H.api_diagram_download(hh, did)
        self.assertEqual(hh.download['filename'], 'Water-drop-and-cloud.html')
        self.assertIn(b'data-theme="light"', hh.download['body'])
        self.assertIn(b'cc-card', hh.download['body'])
        self.assertNotIn(b'<script', hh.download['body'].lower())
        self.assertNotIn(b'zivo-viewer-fit', hh.download['body'])

        hs = _FakeHandler('/api/diagrams/%d/study' % did)
        tutor_app.H.api_diagram_study(hs, did)
        self.assertEqual(hs.sent[0], 200)
        doc = hs.sent[1]['document']
        self.assertFalse(hs.sent[1]['deduped'])
        db_doc = history_db.get_document(doc['id'], include_text=True)
        self.assertIn('[Generated cartoon explainer from Zivo Diagrams studio]', db_doc['text'])
        self.assertIn('Visual preset: Cartoon', db_doc['text'])
        self.assertIn('Rain falls', db_doc['text'])
        self.assertIn('Request: ' + instruction, db_doc['text'])
        self.assertIn('Original request: Show the water cycle for a young learner.', db_doc['text'])

        # Cartoon diagrams can be renamed, keep their style, and validate via the cartoon renderer.
        hu = _FakeHandler('/api/diagrams/%d' % did)
        tutor_app.H.api_diagram_update(hu, did, {'title': 'Water cycle cartoon', 'preset': 'cartoon'})
        self.assertEqual(hu.sent[0], 200)
        self.assertEqual(hu.sent[1]['diagram']['title'], 'Water cycle cartoon')
        self.assertEqual(hu.sent[1]['diagram']['preset'], 'cartoon')
        self.assertEqual(hu.sent[1]['diagram']['spec']['meta']['title'], 'Water cycle cartoon')
        self.assertEqual(hu.sent[1]['diagram']['spec']['kind'], 'cartoon')
        hbad = _FakeHandler('/api/diagrams/%d' % did)
        tutor_app.H.api_diagram_update(hbad, did, {'preset': 'blueprint'})
        self.assertEqual(hbad.sent[0], 400)
        self.assertIn('keep the Cartoon visual style', hbad.sent[1]['error'])

        # Outage and failure paths.
        h503 = _FakeHandler('/api/diagrams/generate')
        with mock.patch.object(tutor_app, 'pi_available', return_value=False):
            tutor_app.H.api_diagrams_generate(h503, {'preset': 'cartoon', 'prompt': 'Show the water cycle clearly.'})
        self.assertEqual(h503.sent[0], 503)
        h503r = _FakeHandler('/api/diagrams/%d/refine' % did)
        with mock.patch.object(tutor_app, 'pi_available', return_value=False):
            tutor_app.H.api_diagram_refine(h503r, did, {'instruction': 'Make the sun brighter.'})
        self.assertEqual(h503r.sent[0], 503)
        hf = _FakeHandler('/api/diagrams/generate')
        with mock.patch.object(tutor_app, 'pi_available', return_value=True), \
             mock.patch.object(tutor_app, '_quota_gate_for', return_value=True), \
             mock.patch.object(tutor_app, 'generate_diagram', return_value={'ok': False, 'error': 'bad cartoon svg'}):
            tutor_app.H.api_diagrams_generate(hf, {'preset': 'cartoon', 'prompt': 'Show the water cycle clearly.'})
            self.assertEqual(hf.sent[0], 202)
            job_f = _wait_job(hf.sent[1]['job_id'])
        self.assertEqual(job_f['status'], 'failed')
        self.assertIn('bad cartoon svg', job_f['error'])

    def test_frontend_diagrams_studio_hooks_and_text_policy(self):
        root = Path(__file__).resolve().parent
        index = (root / 'web' / 'index.html').read_text(encoding='utf-8')
        js = (root / 'web' / 'diagrams.js').read_text(encoding='utf-8')
        css = (root / 'web' / 'diagrams.css').read_text(encoding='utf-8')
        for needle in ('/diagrams.css', '/diagrams.js', 'pageDiagrams', 'data-page-link="diagrams"',
                       "diagrams: { label: 'Diagrams'", "g: 'diagrams'", '<kbd>G</kbd> Diagrams',
                       "id: 'page-diagrams'", 'Clear diagrams and cartoon explainers'):
            self.assertIn(needle, index, needle)
        for needle in ('/api/diagrams/generate', '/refine', '/study', '/download?format=html',
                       '/download?format=json', '/view?theme=', 'dgGenerateBtn', 'dgRefineBtn',
                       'dgOpenFullBtn', 'dgDownloadHtmlBtn', 'dgDownloadJsonBtn', 'dgExplainBtn',
                       'dgQuizBtn', 'dgFrame', 'sandbox', 'window.ZivoDiagrams', 'dgNoteSelect',
                       'dgDocSelect', 'dgPromptInput', 'dgStatus', 'dgRefineInput', 'dataset.dgType',
                       'dataset.dgPreset', 'ZivoListen'):
            self.assertIn(needle, js, needle)
        for needle in ('cartoon', 'dgCartoonNote', 'sw-cartoon'):
            self.assertIn(needle, js if needle != 'sw-cartoon' else css, needle)
        for needle in ('.dg-studio', '.dg-type-btn', '.dg-preset-opt', '.sw-sketch', '.sw-cartoon', '.dg-cartoon-note', '.dg-frame',
                       '.dg-saved-grid', '.dg-empty-canvas', '.dg-refine-row'):
            self.assertIn(needle, css, needle)
        for lang in ('en', 'es', 'hi', 'mr'):
            loc = (root / 'web' / 'locales' / (lang + '.json')).read_text(encoding='utf-8')
            self.assertIn('nav.diagrams', loc, lang)
        for rel in ('diagrams_studio.py', 'web/diagrams.js', 'web/diagrams.css', 'test_diagrams_studio.py'):
            raw = (root / rel).read_text(encoding='utf-8')
            for code in (0x2012, 0x2013, 0x2014, 0x2015):
                self.assertNotIn(chr(code), raw, rel)
            self.assertNotIn('\u0026mdash;', raw, rel)
            self.assertNotIn('\u0026ndash;', raw, rel)
        for dtype in diagrams_studio.TYPES:
            self.assertTrue((root / 'vendor' / 'archify' / 'renderers' / dtype / ('render-%s.mjs' % dtype)).is_file())
            self.assertTrue((root / 'vendor' / 'archify' / 'guides' / (dtype + '.md')).is_file())
        self.assertTrue((root / 'vendor' / 'archify' / 'LICENSE').is_file())
        self.assertTrue((root / 'vendor' / 'archify' / 'NOTICE').is_file())


if __name__ == '__main__':
    unittest.main(verbosity=2)
