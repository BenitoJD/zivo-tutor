#!/usr/bin/env python3
"""Tests for the browser-side NeuTTS Mini 1 engine assets, client helpers and routes."""
import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent

import tutor_app


class AssetRouteTests(unittest.TestCase):
    def setUp(self):
        class _H(tutor_app.H):
            def __init__(self):
                self.calls = []

            def _send(self, code, body, ctype='application/json', extra_headers=None):
                self.calls.append(('send', code, body))

            def _serve_web_file(self, path, ctype, **kw):
                self.calls.append(('web', Path(path).name, ctype, kw.get('cache')))

            def _serve_binary_file(self, path, ctype, **kw):
                self.calls.append(('bin', Path(path).name, ctype, kw.get('cache')))

        self.h = _H()

    def test_vendored_browser_engine_and_voices_are_served(self):
        h = self.h
        self.assertTrue(h._serve_public_asset('/vendor/neutts/neutts-web.mjs'))
        self.assertEqual(h.calls[-1][0], 'web')
        self.assertEqual(h.calls[-1][1], 'neutts-web.mjs')
        self.assertIn('javascript', h.calls[-1][2])
        self.assertTrue(h._serve_public_asset('/vendor/neutts/neutts-web.wasm'))
        self.assertEqual(h.calls[-1][:3], ('bin', 'neutts-web.wasm', 'application/wasm'))
        for voice in ('arthur', 'nora', 'javier', 'valeria'):
            self.assertTrue(h._serve_public_asset('/vendor/neutts/voices/' + voice + '.mtv'))
            self.assertEqual(h.calls[-1][:4], ('web', voice + '.mtv', 'application/octet-stream', h.calls[-1][3]))
        self.assertTrue(h._serve_public_asset('/vendor/neutts/voices.json'))
        self.assertEqual(h.calls[-1][1], 'voices.json')

    def test_model_weights_are_streamed_with_long_cache(self):
        model = ROOT / 'vendor' / 'neutts' / 'models' / 'neutts-backbone-q8_0.gguf'
        if not model.is_file():
            self.skipTest('NeuTTS model weights are not installed')
        h = self.h
        for name in ('neutts-backbone-q8_0.gguf', 'neutts-decoder-q8_0.gguf'):
            self.assertTrue(h._serve_public_asset('/vendor/neutts/models/' + name))
            self.assertEqual(h.calls[-1][0], 'bin')
            self.assertEqual(h.calls[-1][1], name)
            self.assertEqual(h.calls[-1][2], 'application/octet-stream')
            self.assertIn('max-age=31536000', h.calls[-1][3])

    def test_unknown_and_traversal_paths_are_rejected(self):
        h = self.h
        for bad in ('/vendor/neutts/../tutor_app.py', '/vendor/neutts/models/secret.txt',
                    '/vendor/neutts/voices/missing.mtv', '/vendor/neutts/engine.txt'):
            h.calls = []
            self.assertTrue(h._serve_public_asset(bad))
            self.assertEqual(h.calls[-1][0], 'send')
            self.assertEqual(h.calls[-1][1], 404, bad)

    def test_assets_are_public_and_licensed(self):
        self.assertTrue(self.h._auth_exempt('/vendor/neutts/neutts-web.wasm'))
        self.assertTrue(self.h._auth_exempt('/vendor/neutts/models/neutts-backbone-q8_0.gguf'))
        base = ROOT / 'web' / 'vendor' / 'neutts'
        self.assertGreater((base / 'neutts-web.mjs').stat().st_size, 10000)
        self.assertGreater((base / 'neutts-web.wasm').stat().st_size, 1000000)
        licenses = (base / 'LICENSES.txt').read_text(encoding='utf-8')
        self.assertIn('NeuTTS Open License', licenses)
        voices = json.loads((base / 'voices.json').read_text(encoding='utf-8'))
        self.assertEqual(set(voices), {'arthur', 'nora', 'javier', 'valeria'})
        for vid, meta in voices.items():
            self.assertTrue(meta.get('transcript'))
            self.assertIn(meta.get('language'), ('en', 'es'))
            self.assertGreater((base / 'voices' / (vid + '.mtv')).stat().st_size, 1000)


class ClientTtsHelpersTests(unittest.TestCase):
    def _node(self, script):
        proc = subprocess.run(
            ['node', '-e', script], capture_output=True, text=True, timeout=30,
            cwd=str(ROOT),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_client_text_splitter_script_cleanup_and_wav(self):
        out = self._node(r"""
const fs = require('fs');
const vm = require('vm');
const ctx = { console: console, CustomEvent: function (name, opts) { this.name = name; this.detail = opts && opts.detail; }, btoa: function (s) { return Buffer.from(s, 'binary').toString('base64'); } };
ctx.window = ctx; ctx.globalThis = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync('web/features/client_tts.js', 'utf8'), ctx);
const T = ctx.ZivoClientTTS._test;
const long = ('Sentence number one is fairly short. ').repeat(20).trim();
const parts = T.splitText(long, 'en');
const cjk = ('这是一个很长的句子用来测试没有空格时的批处理限制。').repeat(20);
const cjkParts = T.splitText(cjk, 'zh');
const spoken = T.toSpokenScript('## Heading\n**Cost** is $5 on 3 May, 50% off.');
const wav = T.pcmToWav(new Float32Array([0, 0.5, -0.5]), 24000);
const view = new DataView(wav.buffer);
const b64 = T.bytesToBase64(wav);
const wavBack = Buffer.from(b64, 'base64');
console.log(JSON.stringify({
  parts: parts.length, maxPart: Math.max.apply(null, parts.map(p => p.length)),
  joinedOk: parts.join(' ').replace(/\s+/g, ' ').trim() === long.replace(/\s+/g, ' ').trim(),
  short: T.splitText('Hello from Zivo.', 'en'),
  cjkParts: cjkParts.length, cjkMax: Math.max.apply(null, cjkParts.map(p => p.length)),
  spoken: spoken,
  riff: wavBack.subarray(0, 4).toString(), wave: wavBack.subarray(8, 12).toString(),
  sr: view.getUint32(24, true), ch: view.getUint16(22, true), bits: view.getUint16(34, true),
  len: wav.length, voiceLegacy: T.voiceFor('Mia', 'en-us'), voiceEs: T.voiceFor(null, 'es'),
  voiceDefault: T.voiceFor('unknown', 'en'), langEs: T.languageFor('es-MX'), langHi: T.languageFor('hi'),
  availNoWorker: (delete ctx.Worker, ctx.ZivoClientTTS.available()),
}));
""")
        self.assertGreater(out['parts'], 1)
        self.assertLessEqual(out['maxPart'], 220)
        self.assertTrue(out['joinedOk'])
        self.assertEqual(out['short'], ['Hello from Zivo.'])
        self.assertGreater(out['cjkParts'], 1)
        self.assertLessEqual(out['cjkMax'], 50)
        self.assertIn('5 dollars', out['spoken'])
        self.assertIn('50 percent', out['spoken'])
        self.assertNotIn('**', out['spoken'])
        self.assertEqual((out['riff'], out['wave'], out['sr'], out['ch'], out['bits']), ('RIFF', 'WAVE', 24000, 1, 16))
        self.assertEqual(out['len'], 44 + 6)
        self.assertEqual((out['voiceLegacy'], out['voiceEs'], out['voiceDefault']), ('nora', 'javier', 'arthur'))
        self.assertEqual((out['langEs'], out['langHi']), ('es', 'en'))
        self.assertFalse(out['availNoWorker'])


class ClientTtsWiringTests(unittest.TestCase):
    def test_client_tts_warms_silently_on_open(self):
        index = (ROOT / 'web' / 'index.html').read_text(encoding='utf-8')
        client = (ROOT / 'web' / 'features' / 'client_tts.js').read_text(encoding='utf-8')
        self.assertIn('function autoWarm', client)
        self.assertIn('setTimeout(autoWarm', client)
        self.assertIn('if (warmPromise) return warmPromise', client)
        self.assertNotIn('Loading the on-device voice', index)
        self.assertNotIn('__zivoTtsLoadingToast', index)


if __name__ == '__main__':
    unittest.main(verbosity=2)
