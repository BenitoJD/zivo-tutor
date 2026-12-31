#!/usr/bin/env python3
"""Unit tests for client-side TinyASR browser integration and its asset route."""
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import local_asr
import speech_packs
import tutor_app

ROOT = Path(__file__).resolve().parent


class _AssetHandler:
    def __init__(self, path, headers=None):
        self.path = path
        self.headers = headers or {}
        self.wfile = io.BytesIO()
        self.status = None
        self.out = {}
        self._head_only = False
        self.sent = None

    def send_response(self, code):
        self.status = code

    def send_header(self, key, value):
        self.out[key] = value

    def end_headers(self):
        pass

    def _send(self, code, payload):
        self.sent = (code, payload)


class ClientAsrAssetTests(unittest.TestCase):
    def test_asset_allowlist_and_path_resolution(self):
        with tempfile.TemporaryDirectory() as td:
            web = os.path.join(td, "web")
            models = os.path.join(td, "models")
            os.makedirs(web)
            os.makedirs(models)
            Path(web, "tinyasr.wasm").write_bytes(b"\x00asmwasm")
            Path(web, "tinyasr-relaxed.wasm").write_bytes(b"\x00asmrelaxed")
            Path(models, "silero_vad.onnx").write_bytes(b"vad")
            Path(models, "tinypar.tpar").write_bytes(b"para")
            with mock.patch.dict(os.environ, {
                "ZIVO_TINYASR_WEB_DIR": web, "ZIVO_TINYASR_MODELS_DIR": models,
            }):
                self.assertTrue(local_asr.client_asset_path("tinyasr.wasm").endswith("tinyasr.wasm"))
                self.assertTrue(local_asr.client_asset_path("tinyasr-relaxed.wasm").endswith("tinyasr-relaxed.wasm"))
                self.assertTrue(local_asr.client_asset_path("silero_vad.onnx").endswith("silero_vad.onnx"))
                self.assertTrue(local_asr.client_asset_path("tinypar.tpar").endswith("tinypar.tpar"))
                for bad in ("../etc/passwd", "/etc/passwd", "tinylid.bin", "", "unknown.tzf"):
                    self.assertIsNone(local_asr.client_asset_path(bad), bad)

    def test_asset_route_streams_wasm_with_cache_and_etag(self):
        with tempfile.TemporaryDirectory() as td:
            web = os.path.join(td, "web")
            models = os.path.join(td, "models")
            os.makedirs(web)
            os.makedirs(models)
            wasm = b"\x00asm\x01\x00\x00\x00client-wasm"
            Path(web, "tinyasr-relaxed.wasm").write_bytes(wasm)
            with mock.patch.dict(os.environ, {
                "ZIVO_TINYASR_WEB_DIR": web, "ZIVO_TINYASR_MODELS_DIR": models,
            }):
                h = _AssetHandler("/api/tinyasr/asset?name=tinyasr-relaxed.wasm")
                tutor_app.H._serve_tinyasr_asset(h)
                self.assertEqual(h.status, 200)
                self.assertEqual(h.out.get("Content-Type"), "application/wasm")
                self.assertEqual(h.out.get("Content-Length"), str(len(wasm)))
                self.assertIn("max-age=31536000", h.out.get("Cache-Control", ""))
                self.assertIn("immutable", h.out.get("Cache-Control", ""))
                self.assertEqual(h.wfile.getvalue(), wasm)
                etag = h.out.get("ETag")
                self.assertTrue(etag)
                h2 = _AssetHandler("/api/tinyasr/asset?name=tinyasr-relaxed.wasm",
                                   {"If-None-Match": etag})
                tutor_app.H._serve_tinyasr_asset(h2)
                self.assertEqual(h2.status, 304)
                self.assertEqual(h2.wfile.getvalue(), b"")
                h3 = _AssetHandler("/api/tinyasr/asset?name=../secret.wasm")
                tutor_app.H._serve_tinyasr_asset(h3)
                self.assertEqual(h3.sent[0], 404)
                self.assertFalse(h3.wfile.getvalue())

    def test_asset_route_is_public_and_head_safe(self):
        h = _AssetHandler("/api/tinyasr/asset?name=tinyasr.wasm")
        h._head_only = True
        with tempfile.TemporaryDirectory() as td:
            web = os.path.join(td, "web")
            os.makedirs(web)
            Path(web, "tinyasr.wasm").write_bytes(b"abc")
            with mock.patch.dict(os.environ, {
                "ZIVO_TINYASR_WEB_DIR": web, "ZIVO_TINYASR_MODELS_DIR": td,
            }):
                tutor_app.H._serve_tinyasr_asset(h)
        self.assertEqual(h.status, 200)
        self.assertEqual(h.out.get("Content-Length"), "3")
        self.assertEqual(h.wfile.getvalue(), b"")

    def test_speech_capabilities_report_client_side_browser_runtime(self):
        caps = speech_packs.capabilities()
        asr = caps["asr"]
        self.assertEqual(asr["provider"], "tinyasr")
        self.assertTrue(asr["client_side"])
        self.assertEqual(asr["runtime"], "browser-wasm")
        self.assertTrue(asr["on_device"])


class ClientAsrWiringTests(unittest.TestCase):
    def test_frontend_loads_tinyasr_client_and_worker(self):
        index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('<script src="/features/tinyasr_client.js"></script>', index)
        self.assertIn("startLocalLiveSession", index)
        self.assertIn("Z.startLive", index)
        self.assertIn("window.ZivoTinyASR", index)
        self.assertIn("ZivoTinyASR.transcribeBlob", index)
        self.assertIn("sendBlobTurn", index)
        # Primary supported-browser path must not depend on the server ASR API.
        live = (ROOT / "web" / "features" / "tinyasr_client.js").read_text(encoding="utf-8")
        worker = (ROOT / "web" / "features" / "tinyasr_worker.js").read_text(encoding="utf-8")
        self.assertIn("/api/tinyasr/asset", live)
        self.assertIn("new Worker('/features/tinyasr_worker.js')", live)
        self.assertIn("tinyasr_session_new", worker)
        self.assertIn("tinyasr_file_new", worker)
        self.assertIn("downloadModelOnce", worker)
        self.assertIn("attempt >= 3", worker)
        self.assertIn("fetchAssetBuffer", worker)
        self.assertIn("transcribeBlob", live)
        # Preferred speech pack is auto-downloaded once on app open; no loading
        # progress or model-prep hints are shown in the tutor composer.
        self.assertIn("autoWarm", live)
        self.assertIn("setTimeout(autoWarm", live)
        self.assertIn("assetUrl", worker)
        self.assertIn("ASSET_VERSION", worker)
        self.assertIn("ZivoTinyASR.preload(tinyVoiceLang())", index)
        self.assertNotIn("Preparing on-device speech model", index)
        self.assertNotIn("__zivoTtsLoadingToast", index)
        # Worker must copy the session result before freeing it (returned strings are owned by the session).
        finish = worker[worker.index("function finishSession"):worker.index("function cancelSession")]
        self.assertLess(finish.index("JSON.parse(str(raw))"), finish.index("tinyasr_session_free"))
        # Client worker failures must tear down the stale worker so the next call can retry cleanly.
        fail_all = live[live.index("Engine.prototype._failAll"):live.index("Engine.prototype._onMessage")]
        self.assertIn("this.worker = null", fail_all)
        self.assertIn("this.ready = null", fail_all)
        self.assertIn("this.loaded = {}", fail_all)
        self.assertIn("oldWorker.terminate()", fail_all)
        # Empty PCM rejects before downloading a language pack.
        file_from_pcm = live[live.index("Engine.prototype._fileFromPcm"):live.index("Engine.prototype.transcribeBlob")]
        self.assertLess(file_from_pcm.index("No audio to transcribe."), file_from_pcm.index("this.loadModel"))
        # Voice lab recorder, learning voice recorder and language drills use the blob API first.
        voice_lab = index[index.index("async function toggleVoiceCapture"):]
        self.assertIn("ZivoTinyASR.transcribeBlob", voice_lab[:2500])
        learning_voice = (ROOT / "web" / "features" / "learning_voice.js").read_text(encoding="utf-8")
        self.assertIn("ZivoTinyASR.transcribeBlob", learning_voice)
        listen = (ROOT / "web" / "features" / "listen_pipeline.js").read_text(encoding="utf-8")
        self.assertIn("ZivoTinyASR.transcribeBlob", listen)
        # The MCQ coach chat uses the same on-device dictation in its composer.
        coach = (ROOT / "web" / "mcq" / "assets" / "mcq-coach.js").read_text(encoding="utf-8")
        self.assertIn("ZivoTinyASR", coach)
        self.assertIn("startLive", coach)
        self.assertIn("transcribeBlob", coach)
        self.assertIn("coachMicBtn", coach)
        self.assertIn("coachMicLive", coach)
        self.assertNotIn("/api/asr", coach)
        self.assertNotIn("/api/listening", coach)

    def test_packaging_ships_browser_wasm(self):
        docker = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("/build/src/web/tinyasr.wasm", docker)
        self.assertIn("/build/src/web/tinyasr-relaxed.wasm", docker)
        self.assertIn("/app/vendor/tinyasr/web/", docker)
        setup = (ROOT / "scripts" / "setup_tinyasr.sh").read_text(encoding="utf-8")
        self.assertIn("tinyasr-relaxed.wasm", setup)
        self.assertIn('"$DEST/web/$WASM"', setup)

    def test_tutor_app_serves_tinyasr_asset_publicly(self):
        src = (ROOT / "tutor_app.py").read_text(encoding="utf-8")
        self.assertIn("path == '/api/tinyasr/asset'", src)
        self.assertIn("def _serve_tinyasr_asset", src)
        self.assertIn("local_asr.client_asset_path", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
