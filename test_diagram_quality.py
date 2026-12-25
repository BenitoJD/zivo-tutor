#!/usr/bin/env python3
"""Unit tests for the diagram quality gate: server-side checker enforcement,
repair rounds, portable checker prompts and the finished house-style tutor draft contract."""
import importlib.util
import os
import unittest
from pathlib import Path
from unittest import mock

import diagram_harness as dh
import learning_blocks

ROOT = Path(__file__).resolve().parent
GOOD_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 300" role="img" '
    'aria-label="An open lattice makes ice less dense than water" '
    'font-family="-apple-system, BlinkMacSystemFont, \'Segoe UI\', Roboto, Helvetica, Arial, sans-serif">'
    '<title>Why ice floats</title>'
    '<desc>An open hydrogen-bond lattice makes ice less dense than water, so ice floats.</desc>'
    '<text x="24" y="44" font-size="28" font-weight="700" fill="#0f172a">Why ice floats</text>'
    '<text x="24" y="266" font-size="21" font-weight="500" fill="#475569">Ice floats on water</text>'
    '</svg>'
)
BAD_SVG = GOOD_SVG.replace('<title>Why ice floats</title>', '<title>First attempt</title>', 1)
PASS = {"status": "pass", "exit_code": 0, "errors": [], "warnings": [], "metrics": {"textCount": 2}}
FAIL = {
    "status": "fail", "exit_code": 1,
    "errors": [
        "[text_line_overlap] text #2 \"Ice floats on water\" is crossed by a connector or stroke <line>.",
        "[text_too_small] text #1 \"Why ice floats\" is too small.",
    ],
    "warnings": [], "metrics": {"textLineCrossings": 1},
}
UNAVAILABLE = {"status": "unavailable", "exit_code": 2, "errors": [], "warnings": [], "reason": "no Chrome"}


class QualityGateTests(unittest.TestCase):
    def setUp(self):
        self._td = __import__('tempfile').TemporaryDirectory(prefix='zivo-dq-')
        self.work = Path(self._td.name) / 'current'

    def tearDown(self):
        self._td.cleanup()

    def _run(self, run_side_effect, quality_side_effect, *, env=None, round_raises=None):
        extra_env = {'ZIVO_DIAGRAM_REPAIR_ROUNDS': '1'}
        if env:
            extra_env.update(env)
        with mock.patch.dict(os.environ, extra_env), \
             mock.patch.object(dh, 'WORK_ROOT', self.work), \
             mock.patch.object(dh, '_diagram_cache_get', return_value=None), \
             mock.patch.object(dh, '_diagram_cache_put') as cache_put, \
             mock.patch.object(dh, 'pi_available', return_value=True), \
             mock.patch.object(dh, '_run_pi', side_effect=run_side_effect) as run_pi, \
             mock.patch.object(dh, 'check_svg_quality', side_effect=quality_side_effect) as check:
            res = dh.generate_diagram('Why does ice float?', 'Ice is less dense than water because of its open lattice.', style='clean')
        return res, run_pi, check, cache_put

    def test_failed_checker_triggers_one_bounded_repair_and_then_accepts(self):
        requests = []

        def fake_run(workdir, timeout=0, cancel_event=None, style='clean'):
            workdir = Path(workdir)
            req = (workdir / 'request.md').read_text(encoding='utf-8')
            requests.append(req)
            if len(requests) == 1:
                (workdir / 'diagram.svg').write_text(BAD_SVG, encoding='utf-8')
                (workdir / 'preview.png').write_bytes(b'old preview')
            else:
                self.assertTrue((workdir / 'previous.svg').is_file(), 'failed SVG must be kept as previous.svg for the repair pass')
                self.assertFalse((workdir / 'diagram.svg').exists(), 'staged repair must start without a stale diagram.svg')
                self.assertFalse((workdir / 'preview.png').exists(), 'staged repair must clear the stale preview')
                (workdir / 'diagram.svg').write_text(GOOD_SVG, encoding='utf-8')
            return {'ok': True, 'returncode': 0, 'elapsed': 1.5, 'events': 4,
                    'usage': {'input': 100, 'output': 20, 'cacheRead': 0, 'cacheWrite': 0,
                              'reasoning': 5, 'totalTokens': 125, 'cost': {'total': 0.01}}}

        res, run_pi, check, cache_put = self._run(fake_run, [dict(FAIL), dict(PASS)])
        self.assertTrue(res['ok'], res)
        self.assertEqual(res['svg'], GOOD_SVG)
        self.assertEqual(res['repairs'], 1)
        self.assertEqual(res['quality']['status'], 'pass')
        self.assertEqual(run_pi.call_count, 2)
        self.assertEqual(check.call_count, 2)
        cache_put.assert_called_once()
        self.assertEqual(cache_put.call_args[0][1], GOOD_SVG)
        self.assertNotIn('Checker feedback', requests[0])
        self.assertIn('Checker feedback on your previous diagram (repair round 1 of 1)', requests[1])
        self.assertIn('previous.svg', requests[1])
        self.assertIn('[text_line_overlap]', requests[1])
        self.assertIn('[text_too_small]', requests[1])
        self.assertEqual(res['usage']['input'], 200)
        self.assertEqual(res['usage']['output'], 40)
        self.assertAlmostEqual(res['usage']['cost']['total'], 0.02)
        self.assertEqual(res['agent_sec'], 3.0)

    def test_concurrent_diagram_slots_run_in_parallel(self):
        import threading
        entered = []
        lock = threading.Lock()
        both = threading.Event()
        dirs = []

        def fake_run(workdir, timeout=0, cancel_event=None, style='clean'):
            wd = Path(workdir)
            with lock:
                entered.append(wd.name)
                dirs.append(str(wd))
                if len(entered) >= 2:
                    both.set()
            both.wait(3.0)
            (wd / 'diagram.svg').write_text(GOOD_SVG, encoding='utf-8')
            return {'ok': True, 'returncode': 0, 'elapsed': 0.05, 'events': 1, 'usage': None}

        results = []
        with mock.patch.dict(os.environ, {'ZIVO_DIAGRAM_CONCURRENCY': '2', 'ZIVO_DIAGRAM_REPAIR_ROUNDS': '0'}), \
             mock.patch.object(dh, 'WORK_ROOT', self.work), \
             mock.patch.object(dh, '_diagram_cache_get', return_value=None), \
             mock.patch.object(dh, '_diagram_cache_put'), \
             mock.patch.object(dh, 'pi_available', return_value=True), \
             mock.patch.object(dh, '_run_pi', side_effect=fake_run), \
             mock.patch.object(dh, 'check_svg_quality', return_value=dict(PASS)):
            t1 = threading.Thread(target=lambda: results.append(dh.generate_diagram('Q1', 'E1', style='clean')))
            t2 = threading.Thread(target=lambda: results.append(dh.generate_diagram('Q2', 'E2', style='clean')))
            t1.start(); t2.start()
            t1.join(timeout=5.0); t2.join(timeout=5.0)
        self.assertTrue(both.is_set(), 'expected two diagrams to run concurrently')
        self.assertEqual(len(set(dirs)), 2, 'concurrent diagrams must use distinct slot workspaces')
        self.assertEqual(len(results), 2)
        self.assertTrue(all(r.get('ok') for r in results), results)

    def test_env_work_root_isolates_container_workdir(self):
        env_dir = Path(self._td.name) / 'container-work'
        with mock.patch.dict(os.environ, {'ZIVO_DIAGRAM_WORK_ROOT': str(env_dir)}):
            self.assertEqual(dh._base_work_root(), env_dir)
        with mock.patch.dict(os.environ, {'ZIVO_DIAGRAM_WORK_ROOT': str(env_dir)}), \
             mock.patch.object(dh, 'WORK_ROOT', self.work):
            self.assertEqual(dh._base_work_root(), self.work)

    def test_diagram_that_never_passes_checker_is_rejected_not_cached(self):
        calls = {'n': 0}

        def fake_run(workdir, timeout=0, cancel_event=None, style='clean'):
            calls['n'] += 1
            (Path(workdir) / 'diagram.svg').write_text(BAD_SVG if calls['n'] == 1 else GOOD_SVG, encoding='utf-8')
            return {'ok': True, 'returncode': 0, 'elapsed': 0.5, 'events': 1}

        res, run_pi, check, cache_put = self._run(fake_run, [dict(FAIL), dict(FAIL)])
        self.assertFalse(res['ok'])
        self.assertIn('failed checker after 1 repair round', res['error'])
        self.assertIn('text_line_overlap', res['error'])
        self.assertEqual(run_pi.call_count, 2)
        self.assertEqual(check.call_count, 2)
        self.assertEqual(res['repairs'], 1)
        cache_put.assert_not_called()

    def test_unavailable_checker_does_not_block_a_valid_svg(self):
        def fake_run(workdir, timeout=0, cancel_event=None, style='clean'):
            (Path(workdir) / 'diagram.svg').write_text(GOOD_SVG, encoding='utf-8')
            return {'ok': True, 'returncode': 0, 'elapsed': 0.5, 'events': 1}

        res, run_pi, check, cache_put = self._run(fake_run, [dict(UNAVAILABLE)])
        self.assertTrue(res['ok'], res)
        self.assertEqual(res['quality']['status'], 'unavailable')
        self.assertEqual(res['repairs'], 0)
        run_pi.assert_called_once()
        cache_put.assert_called_once()

    def test_quality_gate_can_be_disabled_for_explicit_offline_runs(self):
        with mock.patch.dict(os.environ, {'ZIVO_DIAGRAM_CHECK': '0'}):
            out = dh.check_svg_quality(Path('/tmp/not-used.svg'))
        self.assertEqual(out['status'], 'disabled')
        with mock.patch.dict(os.environ, {'ZIVO_DIAGRAM_CHECK': '1', 'ZIVO_DIAGRAM_REPAIR_ROUNDS': '99'}):
            self.assertEqual(dh.diagram_repair_rounds(), 4)
        with mock.patch.dict(os.environ, {'ZIVO_DIAGRAM_REPAIR_ROUNDS': 'nonsense'}):
            self.assertEqual(dh.diagram_repair_rounds(), dh.DEFAULT_REPAIR_ROUNDS)


class PromptQualityContractTests(unittest.TestCase):
    def test_clean_and_cartoon_prompts_use_the_portable_checker_path(self):
        for rel in ('harness/prompts/diagram_artist.md', 'harness/skills/diagram/SKILL.md',
                    'harness/prompts/cartoon_diagram_artist.md', 'harness/skills/cartoon-diagram/SKILL.md'):
            text = (ROOT / rel).read_text(encoding='utf-8')
            self.assertIn('python3 ../../skills/diagram/scripts/check_diagram.py diagram.svg --png preview.png', text, rel)
            self.assertNotIn('/Users/benito/Desktop/zivo-tutor', text, rel)
        self.assertIn('The harness runs this same checker after you finish', (ROOT / 'harness/prompts/diagram_artist.md').read_text(encoding='utf-8'))

    def test_tutor_diagram_prompt_requires_finished_house_style_not_a_rough_sketch(self):
        instructions = learning_blocks.block_instructions()
        low = instructions.lower()
        for phrase in (
            'finished house-style figure, not a rough whiteboard sketch',
            'viewbox="0 0 480 300"',
            '21-22 unit labels (never below 21)',
            'fill #0f172a',
            'cobalt #2456e6 with tint #e9f0ff and line #bfd2ff',
            'neutral tint #f8fafc with hairline #dbe3ee',
            '4-7 labelled elements',
            'at most 35 visible words',
            'never crosses a word',
            'white canvas with no colored page background',
        ):
            self.assertIn(phrase, low, phrase)
        self.assertIn('finished house-style figure', __import__('tutor_app').SYSTEM.lower())
        self.assertNotIn('\u2014', instructions)
        self.assertNotIn('\u2013', instructions)

    def test_checker_prompt_example_uses_house_canvas_and_palette(self):
        start = learning_blocks.block_instructions().index('[[DIAGRAM]]') + len('[[DIAGRAM]]')
        end = learning_blocks.block_instructions().index('[[/DIAGRAM]]', start)
        example = learning_blocks.block_instructions()[start:end].strip()
        svg, err = learning_blocks.validate_diagram(example)
        self.assertIsNotNone(svg, err)
        self.assertIn('viewBox="0 0 480 300"', example)
        self.assertIn('font-family="-apple-system', example)
        self.assertIn('#2456e6', example)
        self.assertIn('#0f172a', example)


class CheckerGeometryUnitTests(unittest.TestCase):
    def _load_checker(self):
        path = ROOT / 'harness' / 'skills' / 'diagram' / 'scripts' / 'check_diagram.py'
        spec = importlib.util.spec_from_file_location('zivo_check_diagram_unit', path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_segment_rect_crossing_flags_label_lines_and_ignores_clear_arrows(self):
        mod = self._load_checker()
        box = {'x': 100, 'y': 100, 'w': 80, 'h': 20}
        self.assertTrue(mod._segment_hits_rect((60, 110), (140, 110), box))
        self.assertFalse(mod._segment_hits_rect((20, 110), (90, 110), box))
        data = {
            'texts': [{'text': 'Ice floats', 'bbox': {'x': 100, 'y': 100, 'w': 80, 'h': 20},
                       'lines': [{'x': 100, 'y': 100, 'w': 80, 'h': 20}], 'fontSizeUnits': 22}],
            'shapes': [], 'rects': [],
            'strokes': [
                {'tag': 'line', 'id': 'arrow', 'segments': [[{'x': 60, 'y': 110}, {'x': 140, 'y': 110}]]},
            ],
            'counts': {'elements': 4},
        }
        issues, metrics = mod.analyze_geometry(data, [0, 0, 480, 300], 20.25, 8.0)
        codes = [i['code'] for i in issues]
        self.assertIn('text_line_overlap', codes)
        self.assertEqual(metrics['textLineCrossings'], 1)
        self.assertEqual(metrics['textOverlapPairs'], 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
