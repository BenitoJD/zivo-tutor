#!/usr/bin/env python3
"""Regression tests for chat rich-text rendering, math fallbacks and wiring.

Pure tests only: static asset checks, Node-driven math tokenizer/fallback checks
and learning-block truncation checks. Browser behaviour is covered by QA suites.
"""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

import learning_blocks

ROOT = Path(__file__).resolve().parent


class ChatRenderingWiringTests(unittest.TestCase):
    def test_assets_and_routes_are_wired(self):
        html = (ROOT / 'web' / 'index.html').read_text(encoding='utf-8')
        self.assertIn('<script defer src="/math.js"></script>\n<script defer src="/richtext.js"></script>\n<script defer src="/upload.js"></script>', html)
        self.assertIn('zivo-rich-ready', (ROOT / 'web' / 'richtext.js').read_text(encoding='utf-8'))
        self.assertFalse((ROOT / 'web' / 'sw.js').exists())
        app = (ROOT / 'tutor_app.py').read_text(encoding='utf-8')
        self.assertIn('WEB_PUBLIC_ASSETS', app)
        self.assertIn('_serve_public_asset', app)
        self.assertIn("'/richtext.js':", app)
        self.assertIn("'/math.js':", app)

    def test_math_and_rich_modules_have_safe_fallbacks(self):
        mathjs = (ROOT / 'web' / 'math.js').read_text(encoding='utf-8')
        self.assertIn('throwOnError: true', mathjs)
        self.assertIn('trust: false', mathjs)
        self.assertIn('zivo-math-fallback', mathjs)
        self.assertNotIn('select, button', mathjs)
        self.assertNotIn('button, svg', mathjs)
        rich = (ROOT / 'web' / 'richtext.js').read_text(encoding='utf-8')
        for needle in ('function renderInto', 'function toPlain', 'function toExportHtml', 'function apply',
                       'data-zivo-rich', 'noopener noreferrer', 'host.innerHTML'):
            self.assertIn(needle, rich)
        self.assertNotIn('href="javascript:', rich)
        # Rich DOM never assigns model HTML; only sanitized KaTeX output uses innerHTML.
        self.assertEqual(rich.count('innerHTML = '), 1)
        self.assertIn('el.innerHTML = html', rich)

    def test_export_copy_paths_cover_practice_blocks_and_plain_math(self):
        html = (ROOT / 'web' / 'index.html').read_text(encoding='utf-8')
        for needle in ("b.type === 'cloze'", "b.type === 'shortanswer'", "b.type === 'worked'",
                       'const rp = richPlain', 'rp(data.text)', 'function richExportHtml',
                       'richExportHtml(data.text)', 'function richPlain'):
            self.assertIn(needle, html)


class MathTokenizerNodeTests(unittest.TestCase):
    def _node(self, script):
        node = shutil.which('node')
        if not node:
            self.skipTest('node is not installed')
        p = subprocess.run([node, '-e', script], cwd=str(ROOT), capture_output=True, text=True, timeout=30)
        if p.returncode != 0:
            self.fail('node failed: ' + (p.stderr or p.stdout)[:600])
        return json.loads(p.stdout or '{}')

    def test_math_tokenizer_and_plain_fallback(self):
        script = r"""
global.window = { addEventListener(){}, dispatchEvent(){}, katex: null };
global.Event = function(){};
require('./web/math.js');
const Z = window.ZivoMath;
const chem = Z.tokenize('Overall: $6CO_2 + 6H_2O \\rightarrow C_6H_{12}O_6 + 6O_2$.');
const prices = Z.tokenize('Cost: $5 and $10.');
const spaced = Z.tokenize('$ x + y $');
const suffix = Z.tokenize('$x^2$2');
const env = Z.tokenize('echo $PATH$HOME');
const plain = Z.plain('6CO_2 + 6H_2O \\rightarrow C_6H_{12}O_6 + 6O_2');
console.log(JSON.stringify({
  chemTex: chem.filter(t => t.tex !== undefined).map(t => t.tex),
  chemPlain: plain,
  pricesTex: prices.filter(t => t.tex !== undefined).length,
  pricesText: prices.map(t => t.text || '').join(''),
  spacedTex: spaced.filter(t => t.tex !== undefined).map(t => t.tex),
  suffixTex: suffix.filter(t => t.tex !== undefined).map(t => t.tex),
  suffixRest: suffix.filter(t => t.text).map(t => t.text).join(''),
  envTex: env.filter(t => t.tex !== undefined).length
}));
"""
        out = self._node(script)
        self.assertEqual(out['chemTex'], ['6CO_2 + 6H_2O \\rightarrow C_6H_{12}O_6 + 6O_2'])
        self.assertIn('→', out['chemPlain'])
        self.assertIn('C₆H₁₂O₆', out['chemPlain'])
        self.assertNotIn('\\', out['chemPlain'])
        self.assertEqual(out['pricesTex'], 0)
        self.assertIn('$5 and $10', out['pricesText'])
        self.assertEqual(out['spacedTex'], [' x + y '])
        self.assertEqual(out['suffixTex'], ['x^2'])
        self.assertEqual(out['suffixRest'], '2')
        self.assertEqual(out['envTex'], 0)


class LearningBlockMathTrimTests(unittest.TestCase):
    def test_truncated_math_delimiters_are_trimmed(self):
        long = 'prefix $x^2 + y^2 = z^2$ tail'
        cleaned = learning_blocks._clean_str(long, 18, required=False)
        self.assertEqual(cleaned, 'prefix')
        open_paren = learning_blocks._clean_str('prefix \\(x + y + z', 16, required=False)
        self.assertNotIn('\\(', open_paren)
        fine = learning_blocks._clean_str('Use $x^2$ here', 40, required=False)
        self.assertEqual(fine, 'Use $x^2$ here')


if __name__ == '__main__':
    unittest.main(verbosity=2)
