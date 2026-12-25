#!/usr/bin/env python3
"""Tests for audio_ingest.py: detection, ffmpeg/ffprobe flow, chunking, quota, jobs and cleanup."""
import hashlib
import io
import os
import shutil
import tempfile
import threading
import time
import unittest
import wave
from unittest import mock

os.environ["ZIVO_DATABASE_URL"] = "postgresql:///zivo_ws_d"

import audio_ingest
import cloud_speech
import history_db
import tenant


def write_silence_wav(path, seconds=1.0, rate=16000, channels=1, width=2):
    frames = int(round(seconds * rate))
    with wave.open(path, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(b"\x00" * (frames * channels * width))


class AudioDetectionTests(unittest.TestCase):
    def test_detect_by_extension_mime_and_magic(self):
        self.assertEqual(audio_ingest.detect_audio("Lecture.MP3", ""), "mp3")
        self.assertEqual(audio_ingest.detect_audio("voice.m4a", ""), "m4a")
        self.assertEqual(audio_ingest.detect_audio("clip.WAV", ""), "wav")
        self.assertEqual(audio_ingest.detect_audio("recording.webm", ""), "webm")
        self.assertEqual(audio_ingest.detect_audio("memo.ogg", ""), "ogg")
        self.assertEqual(audio_ingest.detect_audio("memo.opus", ""), "ogg")
        self.assertEqual(audio_ingest.detect_audio("blob", "audio/mpeg"), "mp3")
        self.assertEqual(audio_ingest.detect_audio("blob", "audio/mp4"), "m4a")
        self.assertEqual(audio_ingest.detect_audio("blob", "audio/wav"), "wav")
        self.assertEqual(audio_ingest.detect_audio("blob", "audio/webm"), "webm")
        self.assertEqual(audio_ingest.detect_audio("blob", "application/ogg"), "ogg")
        self.assertEqual(audio_ingest.detect_audio("", "", b"RIFF\x00\x00\x00\x00WAVEfmt "), "wav")
        self.assertEqual(audio_ingest.detect_audio("", "", b"OggS\x00\x02"), "ogg")
        self.assertEqual(audio_ingest.detect_audio("", "", b"\x1a\x45\xdf\xa3\x9f\x42"), "webm")
        self.assertEqual(audio_ingest.detect_audio("", "", b"ID3\x04\x00"), "mp3")
        self.assertEqual(audio_ingest.detect_audio("", "", b"\x00\x00\x00\x18ftypM4A "), "m4a")
        self.assertEqual(audio_ingest.detect_audio("", "", b"\xff\xfb\x90\x00"), "mp3")
        self.assertIsNone(audio_ingest.detect_audio("paper.pdf", "application/pdf", b"%PDF-1.4"))
        self.assertIsNone(audio_ingest.detect_audio("notes.txt", "text/plain", b"hello"))
        self.assertTrue(audio_ingest.is_audio_upload("x.mp3", "", b""))
        self.assertFalse(audio_ingest.is_audio_upload("x.pdf", "application/pdf", b""))

    def test_max_minutes_and_availability(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ZIVO_AUDIO_MAX_MINUTES", None)
            self.assertEqual(audio_ingest.max_audio_minutes(), 120.0)
        with mock.patch.dict(os.environ, {"ZIVO_AUDIO_MAX_MINUTES": "5"}):
            self.assertEqual(audio_ingest.max_audio_minutes(), 5.0)
        with mock.patch.dict(os.environ, {"ZIVO_AUDIO_MAX_MINUTES": "bad"}):
            self.assertEqual(audio_ingest.max_audio_minutes(), 120.0)
        with mock.patch.dict(os.environ, {"ZIVO_AUDIO_MAX_MINUTES": "-3"}):
            self.assertEqual(audio_ingest.max_audio_minutes(), 120.0)
        with mock.patch.object(audio_ingest.shutil, "which", return_value=None):
            self.assertIn("ffmpeg", audio_ingest.audio_availability_error())
        with mock.patch.object(audio_ingest.shutil, "which", side_effect=lambda name: "/usr/bin/" + name), \
             mock.patch.object(cloud_speech, "asr_available", return_value=False):
            self.assertIn("DEEPINFRA", audio_ingest.audio_availability_error())
        with mock.patch.object(audio_ingest.shutil, "which", side_effect=lambda name: "/usr/bin/" + name), \
             mock.patch.object(cloud_speech, "asr_available", return_value=True):
            self.assertEqual(audio_ingest.audio_availability_error(), "")


class AudioToolTests(unittest.TestCase):
    def test_probe_duration_and_errors(self):
        with mock.patch.object(audio_ingest, "_run_tool", return_value=(0, "125.5\n", "")):
            self.assertEqual(audio_ingest.probe_duration("a.mp3"), 125.5)
        with mock.patch.object(audio_ingest, "_run_tool", return_value=(1, "", "Invalid data found")):
            with self.assertRaises(audio_ingest.AudioError) as ctx:
                audio_ingest.probe_duration("a.mp3")
            self.assertEqual(ctx.exception.code, "audio_unreadable")
        with mock.patch.object(audio_ingest, "_run_tool", return_value=(0, "N/A\n", "")):
            with self.assertRaises(audio_ingest.AudioError) as ctx2:
                audio_ingest.probe_duration("a.mp3")
            self.assertEqual(ctx2.exception.code, "audio_unreadable")
        with mock.patch.object(audio_ingest.shutil, "which", return_value=None):
            with self.assertRaises(audio_ingest.AudioUnavailableError):
                audio_ingest.probe_duration("a.mp3")

    def test_normalize_errors_and_chunk_wav(self):
        with mock.patch.object(audio_ingest.shutil, "which", return_value="/usr/bin/ffmpeg"), \
             mock.patch.object(audio_ingest, "_run_tool", return_value=(1, "", "conversion error")):
            with self.assertRaises(audio_ingest.AudioError) as ctx:
                audio_ingest.normalize_to_pcm("in.mp3", "/tmp/out.wav", 5.0)
            self.assertEqual(ctx.exception.code, "audio_convert_failed")
        with mock.patch.object(audio_ingest.shutil, "which", return_value=None):
            with self.assertRaises(audio_ingest.AudioUnavailableError):
                audio_ingest.normalize_to_pcm("in.mp3", "/tmp/out.wav", 5.0)
        td = tempfile.mkdtemp(prefix="zivo_audio_test_")
        try:
            src = os.path.join(td, "norm.wav")
            write_silence_wav(src, 3.0, 16000, 1, 2)
            chunks = audio_ingest.chunk_wav_file(src, os.path.join(td, "chunks"), chunk_seconds=1)
            self.assertEqual(len(chunks), 3)
            self.assertAlmostEqual(chunks[0][1], 0.0, places=3)
            self.assertAlmostEqual(chunks[1][1], 1.0, places=3)
            self.assertAlmostEqual(chunks[2][1], 2.0, places=3)
            self.assertAlmostEqual(chunks[2][2], 1.0, places=3)
            with wave.open(chunks[0][0], "rb") as w:
                self.assertEqual(w.getframerate(), 16000)
                self.assertEqual(w.getnchannels(), 1)
                self.assertEqual(w.getsampwidth(), 2)
            bad = os.path.join(td, "bad.wav")
            with open(bad, "wb") as fh:
                fh.write(b"not a wav")
            with self.assertRaises(audio_ingest.AudioError):
                audio_ingest.chunk_wav_file(bad, os.path.join(td, "c2"), 1)
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_transcribe_flow_stitching_caps_quota_cancel_and_cleanup(self):
        td = tempfile.mkdtemp(prefix="zivo_audio_in_")
        try:
            input_path = os.path.join(td, "lecture.mp3")
            with open(input_path, "wb") as fh:
                fh.write(b"ID3fake audio payload")
            made_dirs = []
            real_mkdtemp = tempfile.mkdtemp

            def tracking_mkdtemp(*args, **kwargs):
                path = real_mkdtemp(*args, **kwargs)
                made_dirs.append(path)
                return path

            def fake_normalize(src, dst, duration_sec=0.0):
                write_silence_wav(dst, 25.0, 16000, 1, 2)
                return dst

            chunk_results = [
                {"text": "Intro", "segments": [{"start": 0.0, "text": "Intro sentence."}, {"start": 5.0, "text": "Second segment."}],
                 "language": "en", "model": "whisper-x"},
                {"text": "Middle chunk starts.", "segments": [{"start": 0.0, "text": "Middle chunk starts."}],
                 "language": "en", "model": "whisper-x"},
                {"text": "Ending words.", "segments": [], "language": "en", "model": "whisper-x"},
            ]
            calls = []

            def fake_transcribe(raw, *, filename="audio.wav", mime="audio/wav", language=None, fast=False):
                calls.append({"filename": filename, "mime": mime, "fast": fast, "bytes": len(raw)})
                return chunk_results[len(calls) - 1]

            quota_calls = []
            def quota_gate(n):
                quota_calls.append(n)
                return True, ""

            with mock.patch.object(audio_ingest, "audio_availability_error", return_value=""), \
                 mock.patch.object(audio_ingest, "probe_duration", return_value=25.0), \
                 mock.patch.object(audio_ingest, "normalize_to_pcm", side_effect=fake_normalize), \
                 mock.patch.object(audio_ingest, "CHUNK_SECONDS", 10), \
                 mock.patch.object(audio_ingest.tempfile, "mkdtemp", side_effect=tracking_mkdtemp), \
                 mock.patch.object(cloud_speech, "transcribe_bytes", side_effect=fake_transcribe):
                out = audio_ingest.transcribe_audio_file(input_path, filename="lecture.mp3", mime="audio/mpeg", quota_gate=quota_gate)
            self.assertTrue(out["ok"])
            self.assertEqual(out["chunks"], 3)
            self.assertEqual(out["duration_sec"], 25.0)
            self.assertEqual(out["language"], "en")
            self.assertEqual(out["model"], "whisper-x")
            lines = out["text"].splitlines()
            self.assertEqual(lines[0], "[00:00] Intro sentence. Second segment.")
            self.assertEqual(lines[1], "[00:10] Middle chunk starts.")
            self.assertEqual(lines[2], "[00:20] Ending words.")
            self.assertEqual(len(calls), 3)
            self.assertTrue(all(c["fast"] is False and c["mime"] == "audio/wav" for c in calls))
            self.assertEqual(quota_calls, [1, 1, 1])
            self.assertTrue(os.path.exists(input_path))
            self.assertTrue(made_dirs)
            for dpath in made_dirs:
                self.assertFalse(os.path.exists(dpath), "workdir must be cleaned up")

            # Too long audio is rejected before normalization or quota.
            with mock.patch.dict(os.environ, {"ZIVO_AUDIO_MAX_MINUTES": "0.1"}), \
                 mock.patch.object(audio_ingest, "audio_availability_error", return_value=""), \
                 mock.patch.object(audio_ingest, "probe_duration", return_value=20.0), \
                 mock.patch.object(audio_ingest, "normalize_to_pcm") as norm:
                with self.assertRaises(audio_ingest.AudioError) as ctx:
                    audio_ingest.transcribe_audio_file(input_path)
                self.assertEqual(ctx.exception.code, "audio_too_long")
                self.assertEqual(ctx.exception.http_status, 413)
                norm.assert_not_called()

            # Quota denial on chunk 2 stops processing and cleans workdir.
            made_dirs.clear()
            quota_state = {"n": 0}
            def deny_second(n):
                quota_state["n"] += 1
                if quota_state["n"] >= 2:
                    return False, "Daily asr_calls limit reached"
                return True, ""
            calls.clear()
            with mock.patch.object(audio_ingest, "audio_availability_error", return_value=""), \
                 mock.patch.object(audio_ingest, "probe_duration", return_value=25.0), \
                 mock.patch.object(audio_ingest, "normalize_to_pcm", side_effect=fake_normalize), \
                 mock.patch.object(audio_ingest, "CHUNK_SECONDS", 10), \
                 mock.patch.object(audio_ingest.tempfile, "mkdtemp", side_effect=tracking_mkdtemp), \
                 mock.patch.object(cloud_speech, "transcribe_bytes", side_effect=fake_transcribe):
                with self.assertRaises(audio_ingest.AudioQuotaError) as qctx:
                    audio_ingest.transcribe_audio_file(input_path, quota_gate=deny_second)
            self.assertIn("Daily asr_calls", str(qctx.exception))
            self.assertEqual(len(calls), 1)
            for dpath in made_dirs:
                self.assertFalse(os.path.exists(dpath))

            # Cancellation before start and between chunks.
            ev = threading.Event()
            ev.set()
            with mock.patch.object(audio_ingest, "audio_availability_error", return_value=""), \
                 mock.patch.object(audio_ingest, "probe_duration", return_value=5.0), \
                 mock.patch.object(audio_ingest, "normalize_to_pcm") as norm2:
                with self.assertRaises(audio_ingest.AudioCancelled):
                    audio_ingest.transcribe_audio_file(input_path, cancel_event=ev)
                norm2.assert_not_called()
            ev2 = threading.Event()
            calls.clear()
            def cancel_after_first(raw, **kwargs):
                calls.append(1)
                ev2.set()
                return chunk_results[0]
            made_dirs.clear()
            with mock.patch.object(audio_ingest, "audio_availability_error", return_value=""), \
                 mock.patch.object(audio_ingest, "probe_duration", return_value=25.0), \
                 mock.patch.object(audio_ingest, "normalize_to_pcm", side_effect=fake_normalize), \
                 mock.patch.object(audio_ingest, "CHUNK_SECONDS", 10), \
                 mock.patch.object(audio_ingest.tempfile, "mkdtemp", side_effect=tracking_mkdtemp), \
                 mock.patch.object(cloud_speech, "transcribe_bytes", side_effect=cancel_after_first):
                with self.assertRaises(audio_ingest.AudioCancelled):
                    audio_ingest.transcribe_audio_file(input_path, cancel_event=ev2, quota_gate=lambda n: (True, ""))
            self.assertEqual(len(calls), 1)
            for dpath in made_dirs:
                self.assertFalse(os.path.exists(dpath))

            # Missing tool or API key surfaces a readable AudioUnavailableError.
            with mock.patch.object(audio_ingest, "audio_availability_error", return_value="Audio transcription is unavailable right now because ffmpeg is not installed on this server."):
                with self.assertRaises(audio_ingest.AudioUnavailableError) as uctx:
                    audio_ingest.transcribe_audio_file(input_path)
                self.assertIn("ffmpeg", str(uctx.exception))
                self.assertEqual(uctx.exception.http_status, 503)
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_consume_asr_quota(self):
        with mock.patch("google_auth.enabled", return_value=False):
            self.assertEqual(audio_ingest.consume_asr_quota(1), (True, ""))
        with mock.patch("google_auth.enabled", return_value=True), \
             mock.patch.object(history_db, "bump_usage", return_value={"ok": True}):
            self.assertEqual(audio_ingest.consume_asr_quota(1), (True, ""))
        with mock.patch("google_auth.enabled", return_value=True), \
             mock.patch.object(history_db, "bump_usage", return_value={"ok": False, "error": "Daily asr_calls limit reached (300/day)."}):
            ok, err = audio_ingest.consume_asr_quota(1)
            self.assertFalse(ok)
            self.assertIn("asr_calls", err)
        with mock.patch("google_auth.enabled", return_value=True), \
             mock.patch.object(history_db, "bump_usage", side_effect=RuntimeError("db down")):
            ok2, err2 = audio_ingest.consume_asr_quota(1)
            self.assertFalse(ok2)
            self.assertIn("unavailable", err2.lower())


class AudioDbAndJobTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["ZIVO_DATABASE_URL"] = "postgresql:///zivo_ws_d"
        tenant.activate("public", None)
        history_db.init_db()

    def setUp(self):
        tenant.activate("public", None)
        try:
            import job_runner
            job_runner.reset_for_tests()
        except Exception:
            pass
        audio_ingest.reset_audio_jobs()
        audio_ingest.reset_job_runner_cache()
        with history_db._connect() as conn:
            conn.execute("TRUNCATE TABLE documents, document_collections, goal_spaces, goal_space_collections, doc_citations, chat_sessions, messages, jobs, notes_sheets, diagrams RESTART IDENTITY CASCADE")

    def tearDown(self):
        try:
            import job_runner
            job_runner.reset_for_tests()
        except Exception:
            pass
        audio_ingest.reset_audio_jobs()
        with history_db._connect() as conn:
            conn.execute("TRUNCATE TABLE documents, jobs RESTART IDENTITY CASCADE")

    def test_process_audio_file_saves_document_and_dedupes(self):
        td = tempfile.mkdtemp(prefix="zivo_audio_doc_")
        try:
            path = os.path.join(td, "lecture.mp3")
            with open(path, "wb") as fh:
                fh.write(b"raw audio bytes for sha")
            sha = hashlib.sha256(b"raw audio bytes for sha").hexdigest()
            fake_res = {"ok": True, "text": "[00:00] Hello learners.\n[00:05] Today we study cells.", "duration_sec": 25.0,
                        "chunks": 3, "language": "en", "model": "whisper-large", "truncated": False}
            with mock.patch.object(audio_ingest, "transcribe_audio_file", return_value=fake_res):
                res = audio_ingest.process_audio_file(path, "lecture.mp3", "audio/mpeg", raw_sha256=sha)
            self.assertTrue(res["ok"])
            self.assertTrue(res["created"])
            doc = res["document"]
            self.assertEqual(doc["source"], "audio")
            self.assertEqual(doc["filename"], "lecture.txt")
            self.assertEqual(doc["meta"]["source"], "audio")
            self.assertEqual(doc["meta"]["duration_sec"], 25.0)
            self.assertEqual(doc["meta"]["chunks"], 3)
            self.assertEqual(doc["meta"]["language"], "en")
            self.assertEqual(doc["meta"]["model"], "whisper-large")
            self.assertEqual(doc["meta"]["asr_provider"], "deepinfra")
            self.assertIn("[00:05]", doc["text"])
            stored = history_db.get_document(doc["id"], include_text=True)
            self.assertEqual(stored["source"], "audio")
            self.assertIn("Today we study cells.", stored["text"])
            with mock.patch.object(audio_ingest, "transcribe_audio_file", side_effect=AssertionError("should not transcribe duplicate")):
                again = audio_ingest.process_audio_file(path, "lecture.mp3", "audio/mpeg", raw_sha256=sha)
            self.assertTrue(again["deduped"])
            self.assertFalse(again["created"])
            self.assertEqual(again["document"]["id"], doc["id"])
            with history_db._connect() as conn:
                cnt = conn.execute("SELECT count(*) AS c FROM documents").fetchone()["c"]
            self.assertEqual(cnt, 1)
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_prune_stale_uploads_removes_only_old_audio_temps(self):
        td = tempfile.mkdtemp(prefix="zivo_audio_prune_")
        try:
            old_audio = os.path.join(td, "zivo_audio_up_old.mp3")
            new_audio = os.path.join(td, "zivo_audio_up_new.mp3")
            other_old = os.path.join(td, "unrelated.txt")
            for p in (old_audio, new_audio, other_old):
                with open(p, "wb") as fh:
                    fh.write(b"data")
            old_ts = time.time() - 7200
            os.utime(old_audio, (old_ts, old_ts))
            os.utime(other_old, (old_ts, old_ts))
            with mock.patch.dict(os.environ, {"ZIVO_AUDIO_UPLOAD_DIR": td}):
                removed = audio_ingest.prune_stale_uploads(max_age_sec=3600)
            self.assertEqual(removed, 1)
            self.assertFalse(os.path.exists(old_audio))
            self.assertTrue(os.path.exists(new_audio))
            self.assertTrue(os.path.exists(other_old))
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_job_runner_integration_busy_state_and_cleanup(self):
        try:
            import job_runner
        except Exception:
            self.skipTest("job_runner not available")
        td = tempfile.mkdtemp(prefix="zivo_audio_job_")
        try:
            path = os.path.join(td, "talk.mp3")
            with open(path, "wb") as fh:
                fh.write(b"audio job payload")
            gate = threading.Event()
            started = threading.Event()

            def fake_process(input_path, filename, mime="", **kwargs):
                started.set()
                gate.wait(4)
                return {"ok": True, "document": {"id": "doc-audio-1", "filename": "talk.txt", "chars": 42, "format": "txt"},
                        "deduped": False, "duration_sec": 12.0, "chunks": 2, "language": "en", "model": "whisper-x"}

            with mock.patch.object(audio_ingest, "audio_availability_error", return_value=""), \
                 mock.patch.object(audio_ingest, "process_audio_file", side_effect=fake_process):
                queued = audio_ingest.enqueue_audio_job(path, "talk.mp3", "audio/mpeg", raw_sha256="d" * 64)
                job_id = queued["job_id"]
                self.assertEqual(queued["status"], "queued")
                self.assertEqual(len(job_id), 32)
                self.assertEqual(queued["id"], job_id)
                jr_job = job_runner.get("public", job_id)
                self.assertIsNotNone(jr_job)
                self.assertEqual(jr_job["kind"], "audio_ingest")
                with self.assertRaises(audio_ingest.AudioBusyError):
                    path2 = os.path.join(td, "talk2.mp3")
                    with open(path2, "wb") as fh:
                        fh.write(b"audio job payload 2")
                    audio_ingest.enqueue_audio_job(path2, "talk2.mp3", "audio/mpeg")
                gate.set()
                deadline = time.time() + 6.0
                final = None
                while time.time() < deadline:
                    final = job_runner.get("public", job_id)
                    if final and final.get("status") in ("ready", "failed", "cancelled"):
                        break
                    time.sleep(0.05)
                self.assertIsNotNone(final)
                self.assertEqual(final["status"], "ready", final)
                self.assertEqual(final["result"]["document_id"], "doc-audio-1")
                self.assertEqual(final["result"]["chunks"], 2)
                self.assertFalse(os.path.exists(path), "job handler must remove the upload temp file")
            # dispatch through feature_sources status/cancel wrapper contract
            import feature_sources
            class _H:
                def __init__(self, path):
                    self.path = path
                    self.sent = None
                def _send(self, code, body, ctype="application/json", extra_headers=None):
                    self.sent = (code, body, extra_headers)
            h = _H("/api/ingest/jobs/" + job_id)
            self.assertTrue(feature_sources.handle_get(h, "/api/ingest/jobs/" + job_id))
            self.assertEqual(h.sent[0], 200)
            self.assertEqual(h.sent[1]["job"]["status"], "ready")
            self.assertEqual(h.sent[1]["document_id"], "doc-audio-1")
            h404 = _H("/api/ingest/jobs/" + "0" * 32)
            self.assertTrue(feature_sources.handle_get(h404, "/api/ingest/jobs/" + "0" * 32))
            self.assertEqual(h404.sent[0], 404)
        finally:
            shutil.rmtree(td, ignore_errors=True)

    def test_fallback_worker_and_cancel(self):
        td = tempfile.mkdtemp(prefix="zivo_audio_fb_")
        try:
            path = os.path.join(td, "fallback.wav")
            with open(path, "wb") as fh:
                fh.write(b"RIFF\x00\x00\x00\x00WAVEfmt ")
            gate = threading.Event()
            started = threading.Event()

            def fake_process(input_path, filename, mime="", **kwargs):
                started.set()
                gate.wait(4)
                return {"ok": True, "document": {"id": "doc-fb", "filename": "fallback.txt"}, "deduped": False,
                        "duration_sec": 3.0, "chunks": 1, "language": "en", "model": "whisper-x"}

            with mock.patch.object(audio_ingest, "_job_runner", return_value=None), \
                 mock.patch.object(audio_ingest, "audio_availability_error", return_value=""), \
                 mock.patch.object(audio_ingest, "process_audio_file", side_effect=fake_process):
                queued = audio_ingest.enqueue_audio_job(path, "fallback.wav", "audio/wav")
                self.assertEqual(queued["status"], "queued")
                self.assertTrue(started.wait(3.0))
                job = audio_ingest.get_audio_job(queued["job_id"])
                self.assertEqual(job["status"], "running")
                with self.assertRaises(audio_ingest.AudioBusyError):
                    audio_ingest.enqueue_audio_job(path, "second.wav", "audio/wav")
                cancelled = audio_ingest.cancel_audio_job(queued["job_id"])
                self.assertTrue(cancelled is not None)
                gate.set()
                deadline = time.time() + 4.0
                final = None
                while time.time() < deadline:
                    final = audio_ingest.get_audio_job(queued["job_id"])
                    if final and final["status"] in ("cancelled", "ready", "failed"):
                        break
                    time.sleep(0.05)
                self.assertEqual(final["status"], "cancelled")
                self.assertFalse(os.path.exists(path), "fallback worker cleans temp input")
            # Pre-start cancellation path cleans queued job.
            import uuid as _uuid
            path2 = os.path.join(td, "queued.wav")
            with open(path2, "wb") as fh:
                fh.write(b"RIFF\x00\x00\x00\x00WAVEfmt ")
            qid = _uuid.uuid4().hex
            with audio_ingest._JOBS_LOCK:
                audio_ingest._JOBS[qid] = {
                    "id": qid, "tenant": "public", "kind": "audio_ingest", "status": "queued",
                    "progress": 0, "error": "", "filename": "queued.wav", "mime": "audio/wav",
                    "bytes": 16, "input_path": path2, "cancel_event": threading.Event(),
                    "result": None, "created_at": audio_ingest._now_iso(), "updated_at": audio_ingest._now_iso(),
                }
            c2 = audio_ingest.cancel_audio_job(qid)
            self.assertEqual(c2["status"], "cancelled")
            self.assertFalse(os.path.exists(path2))
            audio_ingest.shutdown_audio_workers()
        finally:
            shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
