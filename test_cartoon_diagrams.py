#!/usr/bin/env python3
"""Unit tests for the cartoon diagram illustrator path: style routing, brief files,
the isolated Pi command and the kid-friendly art-direction contract."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')

import diagram_harness as dh

ROOT = Path(__file__).resolve().parent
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
    '<text x="327" y="147" font-size="22" font-weight="700" text-anchor="middle" fill="#1f2937">Cloud</text>'
    '<path d="M164 142 L236 142" fill="none" stroke="#1f2937" stroke-width="3" stroke-linecap="round"/>'
    '<text x="322" y="232" font-size="21" font-weight="700" fill="#1f2937">Rain falls</text>'
    '<text x="70" y="264" font-size="21" font-weight="700" fill="#1f2937">Water rises</text>'
    '</svg>'
)


class CartoonArtDirectionTests(unittest.TestCase):
    def test_skill_and_prompt_files_carry_the_cartoon_contract(self):
        skill = (ROOT / 'harness' / 'skills' / 'cartoon-diagram' / 'SKILL.md').read_text(encoding='utf-8')
        prompt = (ROOT / 'harness' / 'prompts' / 'cartoon_diagram_artist.md').read_text(encoding='utf-8')
        for text in (skill, prompt):
            for needle in ('480 300', 'friendly', 'check_diagram.py', 'cartoon-diagram', 'diagram.svg'):
                self.assertIn(needle, text)
            for code in (0x2012, 0x2013, 0x2014, 0x2015):
                self.assertNotIn(chr(code), text)
            self.assertNotIn('\u0026mdash;', text)
            self.assertNotIn('\u0026ndash;', text)
        for needle in ('storybook', 'Speech bubbles', 'Faces and characters', 'copyrighted characters', 'stroke-width'):
            self.assertIn(needle, skill)
        self.assertIn('## 5. Required quality loop', skill)
        self.assertIn('python3 ../../skills/diagram/scripts/check_diagram.py diagram.svg --png preview.png', skill)
        for color in ('#1f2937', '#dff4ff', '#ffe08a', '#7ddc9a', '#ff9b85', '#6fa8ff', '#b79cff'):
            self.assertIn(color, skill)
        self.assertIn('children\'s book illustrator', prompt)
        self.assertIn('reply with exactly this one word', prompt.lower())
        self.assertIn('done', prompt)
        self.assertTrue(dh.CARTOON_SKILL_DIR.joinpath('SKILL.md').is_file())
        self.assertTrue(dh.CARTOON_PROMPT_FILE.is_file())

    def test_style_normalization_and_paths(self):
        for value in ('cartoon', 'CARTOON', ' kids ', 'kid', 'storybook', 'comic', 'illustrated'):
            self.assertEqual(dh.normalize_style(value), 'cartoon')
        for value in (None, '', 'clean', 'unknown', 'neon'):
            self.assertEqual(dh.normalize_style(value), 'clean')
        self.assertEqual(dh._style_paths('cartoon'), (dh.CARTOON_SKILL_DIR, dh.CARTOON_PROMPT_FILE))
        self.assertEqual(dh._style_paths(), (dh.SKILL_DIR, dh.PROMPT_FILE))
        key_clean = dh.diagram_cache_key('q', 'e', None, None, None)
        key_cartoon = dh.diagram_cache_key('q', 'e', None, None, None, style='cartoon')
        key_instruction = dh.diagram_cache_key('q', 'e', None, None, None, style='cartoon', instruction='Add sun')
        self.assertNotEqual(key_clean, key_cartoon)
        self.assertNotEqual(key_cartoon, key_instruction)

    def test_cartoon_request_brief_and_previous_illustration(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            dh._write_request(
                work, 'Show the water cycle.', 'Warm water rises and falls as rain.',
                None, None, None, recovery=False, style='cartoon',
            )
            text = (work / 'request.md').read_text(encoding='utf-8')
            self.assertIn("Zivo's cartoon diagram illustrator", text)
            self.assertIn('Visual style', text)
            self.assertIn('Zivo Cartoon Classroom', text)
            self.assertIn('friendly storybook illustration', text)
            self.assertIn('Show the water cycle.', text)
            self.assertNotIn('Refinement request', text)

            dh._write_request(
                work, 'Add a smiling sun.', 'Revise the previous illustration.',
                None, CARTOON_SVG, None, recovery=False, style='cartoon', instruction='Add a smiling sun.',
            )
            refine = (work / 'request.md').read_text(encoding='utf-8')
            self.assertIn('## Refinement request', refine)
            self.assertIn('Add a smiling sun.', refine)
            self.assertIn('## Previous cartoon illustration', refine)
            self.assertIn('<title>Water drop and cloud</title>', refine)
            self.assertNotIn('rough SVG draft', refine)

            dh._write_request(
                work, 'Quiz me.', 'Warm water rises.', None, None, None,
                recovery=True, style='clean',
            )
            clean = (work / 'request.md').read_text(encoding='utf-8')
            self.assertIn('Design one clear, self-contained diagram', clean)
            self.assertNotIn('cartoon illustration from the explanation', clean)

    def test_generate_diagram_routes_style_and_instruction_to_pi(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td) / 'current'
            seen = {}

            def fake_run(workdir, timeout=0, cancel_event=None, style='clean'):
                seen['style'] = style
                seen['workdir'] = Path(workdir)
                seen['request'] = (Path(workdir) / 'request.md').read_text(encoding='utf-8')
                (Path(workdir) / 'diagram.svg').write_text(CARTOON_SVG, encoding='utf-8')
                return {'ok': True, 'returncode': 0, 'elapsed': 0.4}

            with mock.patch.object(dh, 'WORK_ROOT', work), \
                 mock.patch.object(dh, '_diagram_cache_get', return_value=None), \
                 mock.patch.object(dh, '_diagram_cache_put') as cache_put, \
                 mock.patch.object(dh, 'pi_available', return_value=True) as pi_avail, \
                 mock.patch.object(dh, '_run_pi', side_effect=fake_run) as run_pi:
                res = dh.generate_diagram(
                    'Show the water cycle.', 'Warm water rises and falls as rain.',
                    rough_svg=CARTOON_SVG, style='cartoon', instruction='Add a smiling sun.',
                )
            self.assertTrue(res.get('ok'), res)
            self.assertIn('<title>Water drop and cloud</title>', res.get('svg') or '')
            self.assertIsInstance(res.get('elapsed'), float)
            pi_avail.assert_called_with('cartoon')
            run_pi.assert_called_once()
            self.assertEqual(seen.get('style'), 'cartoon')
            self.assertTrue(cache_put.called)
            req = seen.get('request') or ''
            self.assertIn('## Refinement request', req)
            self.assertIn('## Previous cartoon illustration', req)
            self.assertIn('## Learner\'s question or request', req)

    def test_run_pi_uses_cartoon_skill_prompt_and_instruction(self):
        class FakeProc:
            returncode = 0
            pid = 4321
            stdout = None
            stderr = None

            def communicate(self, timeout=None):
                return ('', '')

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            fake_bin = tmp / 'pi'
            fake_bin.write_text('#!/bin/sh\n', encoding='utf-8')
            with mock.patch.object(dh, 'PI_BIN', fake_bin), \
                 mock.patch.object(dh, 'AGENT_DIR', tmp / 'agent'), \
                 mock.patch.object(dh, '_api_key', return_value='test-key'), \
                 mock.patch.object(dh, '_apply_provider_env'), \
                 mock.patch.object(dh, '_record_pi_usage'), \
                 mock.patch.object(dh.llm_models, 'active_selection', return_value={'provider': 'amr-link', 'model': 'deepseek-v4.1-flash-eco-1214'}), \
                 mock.patch.object(dh.tenant, 'safe_child_env', return_value={}), \
                 mock.patch.object(dh.subprocess, 'Popen', return_value=FakeProc()) as popen:
                res = dh._run_pi(tmp, timeout=5, style='cartoon')
        self.assertTrue(res.get('ok'))
        cmd = popen.call_args[0][0]
        self.assertEqual(cmd[cmd.index('--skill') + 1], str(dh.CARTOON_SKILL_DIR))
        self.assertEqual(cmd[cmd.index('--append-system-prompt') + 1], str(dh.CARTOON_PROMPT_FILE))
        self.assertIn('cartoon diagram illustrator', cmd[-1])
        self.assertIn('original smiling characters or objects', cmd[-1])
        self.assertIn('not a plain box-and-arrow flowchart', cmd[-1])


if __name__ == '__main__':
    unittest.main(verbosity=2)
