"""Tests for stateless object_store, runtime_state, auth revocation, and graceful drain."""
from __future__ import annotations

import base64
import io
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

TEST_DB_URL = os.environ.get("ZIVO_ETA_TEST_DATABASE_URL", "postgresql:///zivo_eta_test")
os.environ["ZIVO_DATABASE_URL"] = TEST_DB_URL
os.environ["ZIVO_LISTEN_DATABASE_URL"] = TEST_DB_URL

import google_auth  # noqa: E402
import history_db  # noqa: E402
import object_store  # noqa: E402
import runtime_state  # noqa: E402
import tts_cache  # noqa: E402


def _pg_available() -> bool:
    try:
        with history_db._raw_connect("public") as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


class _FakeS3Client:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def put_object(self, Bucket: str, Key: str, Body: bytes, ContentType: str = "") -> None:
        self.objects[(Bucket, Key)] = bytes(Body)

    def get_object(self, Bucket: str, Key: str) -> dict:
        if (Bucket, Key) not in self.objects:
            err = RuntimeError("NoSuchKey")
            err.response = {"Error": {"Code": "NoSuchKey"}}  # type: ignore[attr-defined]
            raise err
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def head_object(self, Bucket: str, Key: str) -> dict:
        if (Bucket, Key) not in self.objects:
            err = RuntimeError("404")
            err.response = {"Error": {"Code": "404"}}  # type: ignore[attr-defined]
            raise err
        return {}

    def delete_object(self, Bucket: str, Key: str) -> None:
        self.objects.pop((Bucket, Key), None)

    def upload_file(self, Filename: str, Bucket: str, Key: str, ExtraArgs=None) -> None:
        self.objects[(Bucket, Key)] = Path(Filename).read_bytes()

    def download_file(self, Bucket: str, Key: str, Filename: str) -> None:
        if (Bucket, Key) not in self.objects:
            err = RuntimeError("NoSuchKey")
            err.response = {"Error": {"Code": "NoSuchKey"}}  # type: ignore[attr-defined]
            raise err
        Path(Filename).write_bytes(self.objects[(Bucket, Key)])

    def list_objects_v2(self, Bucket: str, Prefix: str = "", MaxKeys: int = 1000, ContinuationToken=None) -> dict:
        keys = sorted(k for (b, k) in self.objects if b == Bucket and k.startswith(Prefix))
        return {"Contents": [{"Key": k} for k in keys[:MaxKeys]], "IsTruncated": False}

    def generate_presigned_url(self, op: str, Params: dict, ExpiresIn: int = 3600) -> str:
        return f"https://s3.example/{Params['Bucket']}/{Params['Key']}?expires={ExpiresIn}"


class ObjectStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._old_env = {k: os.environ.get(k) for k in ("ZIVO_S3_BUCKET", "ZIVO_OBJECT_STORE_DIR", "ZIVO_TTS_CACHE_DIR")}
        self._tmp = tempfile.TemporaryDirectory()
        os.environ.pop("ZIVO_S3_BUCKET", None)
        os.environ["ZIVO_OBJECT_STORE_DIR"] = self._tmp.name
        os.environ["ZIVO_TTS_CACHE_DIR"] = os.path.join(self._tmp.name, "tts-local")
        object_store.reset_client_for_tests()

    def tearDown(self) -> None:
        object_store.reset_client_for_tests()
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def test_local_fallback_crud_and_path_traversal_guard(self) -> None:
        self.assertFalse(object_store.s3_enabled())
        object_store.put_bytes("audiobooks/public/1/book.mp3", b"abc")
        self.assertTrue(object_store.exists("audiobooks/public/1/book.mp3"))
        self.assertEqual(object_store.get_bytes("audiobooks/public/1/book.mp3"), b"abc")
        self.assertEqual(object_store.list_keys("audiobooks/"), ["audiobooks/public/1/book.mp3"])
        self.assertTrue(object_store.delete("audiobooks/public/1/book.mp3"))
        self.assertIsNone(object_store.get_bytes("audiobooks/public/1/book.mp3"))
        with self.assertRaises(ValueError):
            object_store.put_bytes("../escape.txt", b"no")

    def test_s3_backend_and_tts_cache_read_through(self) -> None:
        fake = _FakeS3Client()
        os.environ["ZIVO_S3_BUCKET"] = "zivo-app"
        object_store.reset_client_for_tests(fake)
        self.assertTrue(object_store.s3_enabled())

        url = object_store.presign_get("pi-sessions/public/chat.jsonl", expires_sec=600)
        self.assertEqual(url, "https://s3.example/zivo-app/pi-sessions/public/chat.jsonl?expires=600")
        self.assertIsNone(object_store.get_bytes("missing.bin"))

        # Minimal valid RIFF/WAVE header bytes.
        wav = b"RIFF\x24\x00\x00\x00WAVEfmt " + (b"\x00" * 28)
        b64 = base64.b64encode(wav).decode("ascii")
        self.assertTrue(tts_cache.put_cached("k123", b64, text="hi", duration=0.1))
        self.assertIn(("zivo-app", "tts-cache/k123.wav"), fake.objects)

        # Wipe local cache directory -> read-through must hydrate from S3.
        for p in Path(os.environ["ZIVO_TTS_CACHE_DIR"]).glob("*"):
            p.unlink()
        got = tts_cache.get_cached("k123")
        self.assertIsNotNone(got)
        self.assertEqual(base64.b64decode(got["audio_b64"]), wav)

    def test_diagram_cache_and_pi_session_s3_sync(self) -> None:
        import diagram_harness
        import tutor_harness

        fake = _FakeS3Client()
        os.environ["ZIVO_S3_BUCKET"] = "zivo-app"
        object_store.reset_client_for_tests(fake)

        old_diag_dir = os.environ.get("ZIVO_DIAGRAM_CACHE_DIR")
        os.environ["ZIVO_DIAGRAM_CACHE_DIR"] = os.path.join(self._tmp.name, "diag-local")
        try:
            svg = "<svg xmlns='http://www.w3.org/2000/svg'><rect width='10' height='10'/></svg>"
            diagram_harness._diagram_cache_put("dg1", svg)
            self.assertIn(("zivo-app", "diagram-cache/public/dg1.svg"), fake.objects)
            for p in Path(os.environ["ZIVO_DIAGRAM_CACHE_DIR"]).glob("*.svg"):
                p.unlink()
            self.assertEqual(diagram_harness._diagram_cache_get("dg1"), svg)
        finally:
            if old_diag_dir is None:
                os.environ.pop("ZIVO_DIAGRAM_CACHE_DIR", None)
            else:
                os.environ["ZIVO_DIAGRAM_CACHE_DIR"] = old_diag_dir

        old_sessions = tutor_harness.TUTOR_SESSIONS
        tutor_harness.TUTOR_SESSIONS = Path(self._tmp.name) / "pi-sessions"
        try:
            sid = "s3-sync-test-chat"
            psid = tutor_harness.pi_session_id(sid)
            tutor_harness.TUTOR_SESSIONS.mkdir(parents=True, exist_ok=True)
            local_file = tutor_harness.TUTOR_SESSIONS / f"2026-12-27T00-00-00Z_{psid}.jsonl"
            local_file.write_text('{"role":"user","text":"hi"}\n', encoding="utf-8")
            self.assertTrue(tutor_harness.sync_pi_session_to_store(sid))
            self.assertIn(("zivo-app", f"pi-sessions/public/{local_file.name}"), fake.objects)
            local_file.unlink()
            self.assertFalse(tutor_harness.pi_session_exists(sid))
            self.assertTrue(tutor_harness.sync_pi_session_from_store(sid))
            self.assertTrue(tutor_harness.pi_session_exists(sid))
            tutor_harness.delete_pi_session(sid)
            self.assertNotIn(("zivo-app", f"pi-sessions/public/{local_file.name}"), fake.objects)
        finally:
            tutor_harness.TUTOR_SESSIONS = old_sessions

    def test_audio_ingest_handler_downloads_and_cleans_s3_object(self) -> None:
        from unittest import mock
        import audio_ingest

        fake = _FakeS3Client()
        os.environ["ZIVO_S3_BUCKET"] = "zivo-app"
        object_store.reset_client_for_tests(fake)
        obj_key = "audio-uploads/public/abc-lecture.wav"
        fake.objects[("zivo-app", obj_key)] = b"fake-audio-bytes"
        seen_paths: list[str] = []

        def fake_process(path, *_args, **_kwargs):
            seen_paths.append(path)
            self.assertTrue(os.path.isfile(path))
            self.assertEqual(Path(path).read_bytes(), b"fake-audio-bytes")
            return {"document": {"id": "doc1", "preview": "hello"}, "duration_sec": 1.0, "chunks": 1}

        import eta.workflows.audio_ingest_dag as audio_ingest_dag
        from pathlib import Path as _Path

        def fake_norm(src, dst, _dur=0.0):
            seen_paths.append(src)
            self.assertTrue(os.path.isfile(src))
            _Path(dst).write_bytes(b"fake-audio-bytes")
            return dst

        def fake_chunks(_norm, out_dir, _sec):
            _Path(out_dir).mkdir(parents=True, exist_ok=True)
            cp = _Path(out_dir) / "c0.wav"
            cp.write_bytes(b"RIFF" + b"\x00" * 40)
            return [(str(cp), 0.0, 1.0)]

        with mock.patch.object(audio_ingest, "audio_availability_error", return_value=""), \
             mock.patch.object(audio_ingest, "probe_duration", return_value=1.0), \
             mock.patch.object(audio_ingest, "normalize_to_pcm", side_effect=fake_norm), \
             mock.patch.object(audio_ingest, "chunk_wav_file", side_effect=fake_chunks):
            res = audio_ingest_dag.handle_audio_normalize_cpu(
                {"object_key": obj_key, "filename": "lecture.wav", "mime": "audio/wav"}
            )
        self.assertEqual(res["filename"], "lecture.wav")
        self.assertEqual(len(res["chunks"]), 1)
        self.assertEqual(len(seen_paths), 1)
        self.assertFalse(os.path.exists(seen_paths[0]))
        self.assertNotIn(("zivo-app", obj_key), fake.objects)


@unittest.skipUnless(_pg_available(), "PostgreSQL test DB unavailable (create zivo_eta_test)")
class RuntimeStateTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["ZIVO_DATABASE_URL"] = TEST_DB_URL
        os.environ["ZIVO_LISTEN_DATABASE_URL"] = TEST_DB_URL
        self._old_shared = os.environ.get("ZIVO_SHARED_STATE")
        self._old_secret = os.environ.get("ZIVO_SESSION_SECRET")
        os.environ["ZIVO_SHARED_STATE"] = "1"
        os.environ["ZIVO_SESSION_SECRET"] = "x" * 48
        runtime_state.reset_cache()
        runtime_state.ensure_tables()
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "TRUNCATE public.revoked_sessions, public.turn_progress, public.voice_quiz_sessions, "
                    "public.voice_review_sessions, public.shared_events"
                )

    def tearDown(self) -> None:
        if self._old_shared is None:
            os.environ.pop("ZIVO_SHARED_STATE", None)
        else:
            os.environ["ZIVO_SHARED_STATE"] = self._old_shared
        if self._old_secret is None:
            os.environ.pop("ZIVO_SESSION_SECRET", None)
        else:
            os.environ["ZIVO_SESSION_SECRET"] = self._old_secret

    def test_cross_pod_session_revocation_and_progress(self) -> None:
        token = google_auth.make_session({"sub": "1", "email": "a@b.com", "name": "A"})
        self.assertIsNotNone(google_auth.verify_session(token))
        self.assertTrue(google_auth.revoke_session(token))

        # Simulate a second pod with an empty local _REVOKED_SESSIONS dict.
        with google_auth._REVOKED_LOCK:
            google_auth._REVOKED_SESSIONS.clear()
        self.assertIsNone(google_auth.verify_session(token))

        runtime_state.put_progress("t-1", {"id": "t-1", "phase": "writing"}, ttl_sec=60)
        self.assertEqual(runtime_state.get_progress("t-1"), {"id": "t-1", "phase": "writing"})
        self.assertEqual(runtime_state.delete_progress_prefix(""), 1)
        self.assertIsNone(runtime_state.get_progress("t-1"))

    def test_cross_pod_voice_quiz_voice_review_and_events(self) -> None:
        import tutor_app
        import voice_review

        class _FakeHandler:
            def __init__(self, path="/"):
                self.path = path
                self.sent = None

            def _send(self, code, body, ctype="application/json", extra_headers=None):
                self.sent = (code, body)

        qid = "cross-pod-quiz"
        state = {
            "id": qid,
            "items": [{"question": "Q?", "options": ["a", "b", "c", "d"], "answer": 1, "explanation": "e"}],
            "index": 0,
            "correct": 0,
            "created": time.time(),
            "source": "review",
        }
        runtime_state.put_voice_quiz(tutor_app._tkey(qid), state, ttl_sec=60)
        with tutor_app.VOICE_QUIZ_LOCK:
            tutor_app.voice_quiz_sessions.clear()
        h = _FakeHandler()
        tutor_app.H.api_voice_quiz_answer(h, {"quiz_id": qid, "option": 1})
        self.assertEqual(h.sent[0], 200)
        self.assertTrue(h.sent[1]["correct"])
        self.assertTrue(h.sent[1]["done"])
        self.assertIsNone(runtime_state.get_voice_quiz(tutor_app._tkey(qid)))

        voice_review.clear_voice_review_sessions()
        voice_review.create_session(
            "r-cross", [{"front": "F", "back": "B", "kind": "flashcard"}], schema="public"
        )
        with voice_review.locked_session("r-cross", schema="public") as sess:
            self.assertIsNotNone(sess)
            sess["phase"] = "back"
        self.assertEqual(
            voice_review.get_session("r-cross", schema="public", touch=False)["phase"], "back"
        )
        self.assertTrue(voice_review.delete_session("r-cross", schema="public"))
        self.assertIsNone(voice_review.get_session("r-cross", schema="public", touch=False))

        ev = tutor_app.emit_event("turn_finished", {"session_id": "shared-evt"})
        self.assertIsNotNone(ev)
        rows = runtime_state.list_events("public", since=0, names=["turn_finished"])
        self.assertTrue(any(r["data"].get("session_id") == "shared-evt" for r in rows))
        he = _FakeHandler("/api/events?since=0&name=turn_finished")
        tutor_app.H.api_events(he)
        self.assertEqual(he.sent[0], 200)
        self.assertTrue(any(r["data"].get("session_id") == "shared-evt" for r in he.sent[1]["events"]))

    def test_cross_pod_listener_receives_cancel_and_evict(self) -> None:
        got_revoked = threading.Event()
        got_cancel = threading.Event()
        got_evict = threading.Event()
        seen: dict[str, str] = {}

        listener = runtime_state.CrossPodListener(
            on_session_revoked=lambda p: (seen.__setitem__("revoked", p), got_revoked.set()),
            on_chat_cancel=lambda p: (seen.__setitem__("cancel", p), got_cancel.set()),
            on_warm_evict=lambda p: (seen.__setitem__("evict", p), got_evict.set()),
        )
        listener.start()
        try:
            time.sleep(0.3)
            runtime_state.revoke_session_jti("jti-xyz", int(time.time()) + 300)
            runtime_state.broadcast_chat_cancel("turn-99")
            runtime_state.broadcast_warm_evict("u_abc")
            self.assertTrue(got_revoked.wait(timeout=3.0))
            self.assertTrue(got_cancel.wait(timeout=3.0))
            self.assertTrue(got_evict.wait(timeout=3.0))
            self.assertEqual(seen, {"revoked": "jti-xyz", "cancel": "turn-99", "evict": "u_abc"})
        finally:
            listener.stop()


class GracefulDrainTests(unittest.TestCase):
    def test_live_stays_200_and_ready_flips_503_when_draining(self) -> None:
        import tutor_app

        srv = tutor_app._ZivoHTTPServer(("127.0.0.1", 0), tutor_app.H)
        port = int(srv.server_address[1])
        old_shared = os.environ.get("ZIVO_SHARED_STATE")
        os.environ["ZIVO_SHARED_STATE"] = "0"
        t = threading.Thread(
            target=tutor_app._serve_gracefully,
            kwargs={"server": srv, "grace_sec": 2.0, "register_signals": False},
            daemon=True,
        )
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/live", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                self.assertTrue(json.loads(resp.read())["live"])

            tutor_app.set_draining(True)
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/live", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                self.assertTrue(json.loads(resp.read())["draining"])

            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ready", timeout=3)
            self.assertEqual(ctx.exception.code, 503)
        finally:
            tutor_app.set_draining(False)
            srv.shutdown()
            t.join(timeout=3.0)
            tutor_app.set_draining(False)
            if old_shared is None:
                os.environ.pop("ZIVO_SHARED_STATE", None)
            else:
                os.environ["ZIVO_SHARED_STATE"] = old_shared


if __name__ == "__main__":
    unittest.main()
