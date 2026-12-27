"""End-to-end tests for all 4 native multi-step ETA CPU/IO DAG workflows."""
from __future__ import annotations

import base64
import importlib
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

TEST_DB_URL = os.environ.get("ZIVO_ETA_TEST_DATABASE_URL", "postgresql:///zivo_eta_test")
os.environ["ZIVO_DATABASE_URL"] = TEST_DB_URL
os.environ["ZIVO_LISTEN_DATABASE_URL"] = TEST_DB_URL

import audio_ingest  # noqa: E402
import audiobooks  # noqa: E402
import cloud_speech  # noqa: E402
import diagram_harness  # noqa: E402
import diagrams_studio  # noqa: E402
import history_db  # noqa: E402
import job_runner  # noqa: E402
import object_store  # noqa: E402
import studio_jobs  # noqa: E402
import tutor_harness  # noqa: E402
from eta import EtaExecutionStatus, ensure_tables, get_execution, list_execution_jobs  # noqa: E402
from eta.db import eta_connect  # noqa: E402
from eta.worker_cpu import run_eta_worker_cpu  # noqa: E402
from eta.worker_io import run_eta_worker_io  # noqa: E402
from eta.workflows import (  # noqa: E402
    submit_audio_ingest_dag,
    submit_audio_lesson_dag,
    submit_audiobook_dag,
    submit_diagram_refine_dag,
    submit_diagram_studio_dag,
    submit_mcq_dag,
)


def _pg_available() -> bool:
    try:
        with history_db._raw_connect("public") as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _minimal_wav(duration_bytes: int = 32000) -> bytes:
    # 16 kHz, 16-bit mono PCM WAV header
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x01\x00" * (duration_bytes // 2))
    return buf.getvalue()


@unittest.skipUnless(_pg_available(), "PostgreSQL test DB unavailable (create zivo_eta_test)")
class NativeEtaDagTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_env = {
            k: os.environ.get(k)
            for k in ("ZIVO_OBJECT_STORE_DIR", "ZIVO_S3_BUCKET", "ZIVO_AUDIOBOOK_DIR", "ZIVO_ROLE")
        }
        os.environ.pop("ZIVO_S3_BUCKET", None)
        os.environ["ZIVO_OBJECT_STORE_DIR"] = os.path.join(self._tmp.name, "objects")
        os.environ["ZIVO_AUDIOBOOK_DIR"] = os.path.join(self._tmp.name, "books")
        os.environ["ZIVO_ROLE"] = "web"

        history_db.init_db()
        ensure_tables()
        if not job_runner.has_handler("notes_generate"):
            job_runner.register_handler("notes_generate", lambda *_a: {"ok": True})
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute("TRUNCATE public.eta_job_dependencies, public.eta_jobs, public.eta_executions CASCADE")
        import eta.handlers.cpu
        import eta.handlers.io
        importlib.reload(eta.handlers.cpu)
        importlib.reload(eta.handlers.io)

    def tearDown(self) -> None:
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def _run_until_done(self, exec_id: str, timeout: float = 12.0):
        stop = threading.Event()
        tc = threading.Thread(
            target=run_eta_worker_cpu,
            kwargs={"stop_event": stop, "register_signals": False, "poll_interval": 0.08, "max_workers": 2},
            daemon=True,
        )
        ti = threading.Thread(
            target=run_eta_worker_io,
            kwargs={"stop_event": stop, "register_signals": False, "poll_interval": 0.08, "max_workers": 4},
            daemon=True,
        )
        tc.start()
        ti.start()
        try:
            deadline = time.monotonic() + timeout
            ex = None
            while time.monotonic() < deadline:
                ex = get_execution(exec_id)
                if ex and ex.status in (EtaExecutionStatus.succeeded, EtaExecutionStatus.failed, EtaExecutionStatus.partial_failed):
                    return ex
                time.sleep(0.05)
            return ex
        finally:
            stop.set()
            tc.join(timeout=4.0)
            ti.join(timeout=4.0)

    def test_audio_ingest_dag_cpu_then_io(self) -> None:
        wav_bytes = _minimal_wav(6400)
        obj_key = "audio-uploads/public/test-lecture.wav"
        object_store.put_bytes(obj_key, wav_bytes)
        fake_job = job_runner.submit("public", "notes_generate", {"noop": 1})
        # Override to test our explicit DAG submission helper directly.
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute("TRUNCATE public.eta_job_dependencies, public.eta_jobs, public.eta_executions CASCADE")

        def fake_norm(src, dst, _dur=0.0):
            Path(dst).write_bytes(wav_bytes)
            return dst

        def fake_chunks(_norm_path, out_dir, _sec):
            Path(out_dir).mkdir(parents=True, exist_ok=True)
            cp = Path(out_dir) / "c0.wav"
            cp.write_bytes(wav_bytes)
            return [(str(cp), 0.0, 1.0)]

        saved_doc = {"document": {"id": "doc-audio-1", "preview": "hello world"}, "deduped": False}
        with mock.patch.object(audio_ingest, "audio_availability_error", return_value=""), \
             mock.patch.object(audio_ingest, "probe_duration", return_value=1.0), \
             mock.patch.object(audio_ingest, "normalize_to_pcm", side_effect=fake_norm), \
             mock.patch.object(audio_ingest, "chunk_wav_file", side_effect=fake_chunks), \
             mock.patch.object(audio_ingest, "consume_asr_quota", return_value=(True, "")), \
             mock.patch.object(cloud_speech, "transcribe_bytes", return_value={"text": "hello world", "language": "en"}), \
             mock.patch.object(history_db, "find_document_by_sha256", return_value=None), \
             mock.patch.object(history_db, "save_document", return_value=saved_doc):
            ex = submit_audio_ingest_dag("public", fake_job["id"], {"object_key": obj_key, "filename": "lecture.wav", "mime": "audio/wav"})
            jobs = {j.node_key: j for j in list_execution_jobs(ex.id)}
            self.assertEqual(jobs["normalize"].workload.value, "cpu")
            self.assertEqual(jobs["transcribe"].workload.value, "io")

            done = self._run_until_done(ex.id)
            self.assertEqual(done.status, EtaExecutionStatus.succeeded)
        self.assertEqual((job_runner.get("public", fake_job["id"]) or {}).get("status"), "ready")
        self.assertFalse(object_store.exists(obj_key))

    def test_audiobook_dag_parallel_chapters_io_io_cpu_io(self) -> None:
        wav_b64 = base64.b64encode(_minimal_wav(3200)).decode("ascii")
        book = {
            "id": 91,
            "mode": "verbatim",
            "voice": "af_heart",
            "language": "en",
            "meta": {"tts_lang": "en"},
            "chapters": [
                {"idx": 0, "title": "Ch 1", "status": "pending", "source_text": "Hello one."},
                {"idx": 1, "title": "Ch 2", "status": "pending", "source_text": "Hello two."},
            ],
        }
        fake_job = job_runner.submit("public", "notes_generate", {"noop": 1})
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute("TRUNCATE public.eta_job_dependencies, public.eta_jobs, public.eta_executions CASCADE")

        def fake_transcode(wav_p, mp3_p, _title):
            Path(mp3_p).write_bytes(Path(wav_p).read_bytes())
            return True

        real_connect = history_db._connect

        class _SelectiveConn:
            def __init__(self):
                self._real = None

            def __enter__(self):
                return self

            def __exit__(self, *args):
                if self._real is not None:
                    return self._real.__exit__(*args)
                return False

            def transaction(self):
                if self._real is None:
                    self._real = real_connect().__enter__()
                return self._real.transaction()

            def execute(self, sql, params=()):
                s = str(sql)
                if "audiobook" in s.lower():
                    return mock.MagicMock()
                if self._real is None:
                    self._real = real_connect().__enter__()
                return self._real.execute(sql, params)

        with mock.patch.object(audiobooks, "get_book", return_value=book), \
             mock.patch.object(audiobooks, "_cleanup_chapter_source", side_effect=lambda _b, ch, *_a: ({}, ch["source_text"], {}, None)), \
             mock.patch.object(audiobooks, "update_book"), \
             mock.patch.object(audiobooks, "update_chapter"), \
             mock.patch.object(audiobooks, "_synthesize_segment_with_retry", return_value={"audio_b64": wav_b64, "duration": 0.1, "key": "k"}), \
             mock.patch.object(audiobooks, "transcode_chapter", side_effect=fake_transcode), \
             mock.patch.object(audiobooks, "_invalidate_downloads"), \
             mock.patch.object(audiobooks, "_recalc_book", return_value={"ready_chapters": 2, "total_chapters": 2}), \
             mock.patch.object(history_db, "_connect", side_effect=_SelectiveConn):
            ex = submit_audiobook_dag("public", fake_job["id"], {"book_id": 91})
            jobs = {j.node_key: j for j in list_execution_jobs(ex.id)}
            self.assertEqual(jobs["prep-0"].workload.value, "io")
            self.assertEqual(jobs["synth-0"].workload.value, "io")
            self.assertEqual(jobs["encode-0"].workload.value, "cpu")
            self.assertEqual(jobs["finalize"].workload.value, "io")
            self.assertEqual(len(jobs), 7)  # 2 * (prep, synth, encode) + finalize

            done = self._run_until_done(ex.id)
            self.assertEqual(done.status, EtaExecutionStatus.succeeded)
        self.assertEqual((job_runner.get("public", fake_job["id"]) or {}).get("status"), "ready")

    def test_diagram_studio_dag_io_cpu_io(self) -> None:
        fake_job = job_runner.submit("public", "notes_generate", {"noop": 1})
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute("TRUNCATE public.eta_job_dependencies, public.eta_jobs, public.eta_executions CASCADE")

        fake_app = mock.Mock()
        fake_spec = {"meta": {"title": "HTTP Flow"}, "svg": "<svg xmlns='http://www.w3.org/2000/svg'/>"}
        with mock.patch.object(studio_jobs, "_app", return_value=fake_app), \
             mock.patch.object(studio_jobs, "_diagram_cartoon_call", return_value=(fake_spec, 0.5)), \
             mock.patch.object(diagram_harness, "check_svg_quality", return_value={"ok": True, "issues": []}), \
             mock.patch.object(history_db, "save_diagram", return_value={"id": 55, "title": "HTTP Flow"}):
            ex = submit_diagram_studio_dag("public", fake_job["id"], {"preset": "cartoon", "diagram_type": "cartoon", "prompt": "http"})
            jobs = {j.node_key: j for j in list_execution_jobs(ex.id)}
            self.assertEqual(jobs["draft"].workload.value, "io")
            self.assertEqual(jobs["verify"].workload.value, "cpu")
            self.assertEqual(jobs["finalize"].workload.value, "io")

            done = self._run_until_done(ex.id)
            self.assertEqual(done.status, EtaExecutionStatus.succeeded)
            res = (job_runner.get("public", fake_job["id"]) or {})
            self.assertEqual(res.get("status"), "ready")
            self.assertEqual((res.get("result") or {}).get("diagram", {}).get("id"), 55)

    def test_mcq_dag_fan_out_fan_in_partial_survival(self) -> None:
        fake_job = job_runner.submit("public", "notes_generate", {"noop": 1})
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute("TRUNCATE public.eta_job_dependencies, public.eta_jobs, public.eta_executions CASCADE")

        pack = {
            "id": 7,
            "item_count": 1,
            "meta": {
                "plan": {
                    "profile": {"id": "neet", "digest": "d1"},
                    "chunks": [{"chunk_id": "c0", "text": "cells"}],
                    "batches": [
                        {"index": 0, "chunk_index": 0, "target": 1},
                        {"index": 1, "chunk_index": 0, "target": 1},
                    ],
                },
                "mcq": {},
            },
        }
        call_n = {"i": 0}
        lock = threading.Lock()

        def fake_run_chunk(*_a, **_kw):
            with lock:
                idx = call_n["i"]
                call_n["i"] += 1
            if idx == 1:
                raise RuntimeError("transient LLM 503")
            return {"text": "ok", "usage": {}}

        with mock.patch.object(history_db, "get_quiz_pack", return_value=pack), \
             mock.patch.object(history_db, "get_mcq_batches", return_value={}), \
             mock.patch.object(history_db, "question_bank_fingerprints", return_value=[]), \
             mock.patch.object(history_db, "consume_usage", return_value={"ok": True}), \
             mock.patch.object(tutor_harness, "run_mcq_chunk", side_effect=fake_run_chunk), \
             mock.patch("mcq_studio.build_chunk_prompt", return_value="prompt"), \
             mock.patch("mcq_studio.parse_chunk_reply", return_value={"items": [{"q": "Q1", "fingerprint": "fp1"}]}), \
             mock.patch("mcq_studio.select_items", return_value={"items": [{"q": "Q1", "fingerprint": "fp1"}]}), \
             mock.patch.object(history_db, "append_quiz_pack_items", return_value={"saved": 1}), \
             mock.patch.object(history_db, "mark_mcq_batch_failed"), \
             mock.patch.object(history_db, "finalize_mcq_pack") as mock_finalize:
            ex = submit_mcq_dag("public", fake_job["id"], {"pack_id": 7}, dedupe_key="mcq:7:r1")
            jobs = {j.node_key: j for j in list_execution_jobs(ex.id)}
            self.assertEqual(set(jobs.keys()), {"batch-0", "batch-1", "finalize"})
            self.assertTrue(all(j.workload.value == "io" for j in jobs.values()))

            done = self._run_until_done(ex.id)
            self.assertEqual(done.status, EtaExecutionStatus.succeeded)
            # Finalize ran despite batch-1 failing and marked pack partial (not failed!).
            mock_finalize.assert_called_once()
            self.assertEqual(mock_finalize.call_args.kwargs["status"], "partial")
            self.assertEqual((job_runner.get("public", fake_job["id"]) or {}).get("status"), "ready")

    def test_diagram_refine_dag_io_cpu_io(self) -> None:
        fake_job = job_runner.submit("public", "notes_generate", {"noop": 1})
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute("TRUNCATE public.eta_job_dependencies, public.eta_jobs, public.eta_executions CASCADE")

        fake_app = mock.Mock()
        existing = {"id": 55, "preset": "cartoon", "prompt": "orig", "spec": {"svg": "<svg/>", "prompt": "orig"}}
        refined_spec = {"meta": {"title": "Refined Flow"}, "svg": "<svg xmlns='http://www.w3.org/2000/svg'/>"}
        with mock.patch.object(history_db, "get_diagram", return_value=existing), \
             mock.patch.object(studio_jobs, "_app", return_value=fake_app), \
             mock.patch.object(studio_jobs, "_diagram_cartoon_call", return_value=(refined_spec, 0.4)), \
             mock.patch.object(diagram_harness, "check_svg_quality", return_value={"ok": True, "issues": []}), \
             mock.patch.object(history_db, "update_diagram", return_value={"id": 55, "title": "Refined Flow"}):
            ex = submit_diagram_refine_dag(
                "public",
                fake_job["id"],
                {"diagram_id": 55, "instruction": "make labels larger", "preset": "cartoon"},
            )
            jobs = {j.node_key: j for j in list_execution_jobs(ex.id)}
            self.assertEqual(jobs["draft"].workload.value, "io")
            self.assertEqual(jobs["verify"].workload.value, "cpu")
            self.assertEqual(jobs["verify"].name, "zivo.dag.diagram.verify_cpu")
            self.assertEqual(jobs["finalize"].workload.value, "io")

            done = self._run_until_done(ex.id)
            self.assertEqual(done.status, EtaExecutionStatus.succeeded)
            res = job_runner.get("public", fake_job["id"]) or {}
            self.assertEqual(res.get("status"), "ready")
            self.assertEqual((res.get("result") or {}).get("diagram", {}).get("title"), "Refined Flow")

    def test_audio_lesson_dag_parallel_io_fan_out_and_cached_reuse(self) -> None:
        import audio_lessons

        fake_job = job_runner.submit("public", "notes_generate", {"noop": 1})
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute("TRUNCATE public.eta_job_dependencies, public.eta_jobs, public.eta_executions CASCADE")

        built_segments = [
            {"i": 0, "chapter_index": 0, "chapter_title": "Intro", "text": "Seg 0", "voice": "v1", "lang": "en"},
            {"i": 1, "chapter_index": 0, "chapter_title": "Intro", "text": "Seg 1", "voice": "v1", "lang": "en"},
            {"i": 2, "chapter_index": 1, "chapter_title": "Deep", "text": "Seg 2", "voice": "v2", "lang": "en"},
        ]
        lesson_row = {
            "id": 9,
            "status": "pending",
            "language": "en",
            "voice_a": "v1",
            "voice_b": "v2",
            "script": {"chapters": []},
            "segments": [
                {"i": 0, "text": "Seg 0", "voice": "v1", "audio_b64": "cached0", "duration_sec": 1.5, "key": "k0", "timing": None},
            ],
        }
        updated_payload: dict = {}
        synth_calls: list[str] = []

        def fake_synth(text: str, *, voice: str, lang: str):
            synth_calls.append(text)
            return {"audio_b64": f"aud-{text}", "adur": 2.0, "key": f"k-{text}", "timing": None}

        def fake_update(lid: int, **fields):
            updated_payload["id"] = lid
            updated_payload.update(fields)
            return {"id": lid, **fields}

        with mock.patch.object(audio_lessons, "get_lesson", return_value=lesson_row), \
             mock.patch.object(audio_lessons, "validate_script", return_value={"ok": True}), \
             mock.patch.object(audio_lessons, "build_tts_segments", return_value=built_segments), \
             mock.patch.object(audio_lessons, "synthesize_text", side_effect=fake_synth), \
             mock.patch.object(audio_lessons, "_update_row", side_effect=fake_update):
            ex = submit_audio_lesson_dag("public", fake_job["id"], {"lesson_id": 9})
            self.assertIsNotNone(ex)
            jobs = {j.node_key: j for j in list_execution_jobs(ex.id)}
            # Segment 0 was cached, so only synth-1, synth-2, and finalize are scheduled on IO.
            self.assertEqual(set(jobs.keys()), {"synth-1", "synth-2", "finalize"})
            self.assertTrue(all(j.workload.value == "io" for j in jobs.values()))

            done = self._run_until_done(ex.id)
            self.assertEqual(done.status, EtaExecutionStatus.succeeded)

        self.assertEqual(sorted(synth_calls), ["Seg 1", "Seg 2"])
        self.assertEqual(updated_payload["status"], "ready")
        self.assertEqual(updated_payload["duration_sec"], 5.5)
        self.assertEqual([s["i"] for s in updated_payload["segments"]], [0, 1, 2])
        self.assertEqual(len(updated_payload["chapters"]), 2)
        self.assertEqual((job_runner.get("public", fake_job["id"]) or {}).get("status"), "ready")

    def test_scheduler_webhook_enqueue_pushes_to_eta_io_only(self) -> None:
        import central_scheduler
        import webhook_queue
        from eta.schedules.maintenance import enqueue_due_webhooks_once

        with mock.patch.object(central_scheduler, "claim_due_webhooks", side_effect=[[("public", 42), ("u_t1", 99)], []]), \
             mock.patch.object(webhook_queue, "deliver_one") as mock_deliver:
            count = enqueue_due_webhooks_once(limit=10)
            self.assertEqual(count, 2)
            mock_deliver.assert_not_called()

        with eta_connect() as conn:
            rows = conn.execute(
                "SELECT name, schema_name, workload, dedupe_key FROM public.eta_jobs ORDER BY dedupe_key ASC"
            ).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["name"], "zivo.webhook.deliver")
        self.assertEqual(rows[0]["schema_name"], "public")
        self.assertEqual(rows[0]["workload"], "io")
        self.assertEqual(rows[0]["dedupe_key"], "webhook:42")
        self.assertEqual(rows[1]["schema_name"], "u_t1")
        self.assertEqual(rows[1]["dedupe_key"], "webhook:99")

    def test_inline_diagram_dag_pass_skips_repair_and_fail_triggers_repair(self) -> None:
        from eta.workflows import submit_inline_diagram_dag

        svg_bad = "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 10 10'><text>bad</text></svg>"
        svg_good = "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text>good</text></svg>"

        def _make_fake_run(svg_text: str, counter: dict):
            def _run(workdir: Path, **_kw):
                counter["n"] += 1
                (workdir / "diagram.svg").write_text(svg_text, encoding="utf-8")
                return {"cancelled": False, "timed_out": False, "returncode": 0, "elapsed": 0.1, "events": 1}

            return _run

        # Case 1: first draft passes -> repair never runs Pi a second time.
        j_pass = job_runner.submit("public", "notes_generate", {"noop": 1})
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute("TRUNCATE public.eta_job_dependencies, public.eta_jobs, public.eta_executions CASCADE")
        calls_pass = {"n": 0}
        with mock.patch.object(diagram_harness, "_diagram_cache_get", return_value=None), \
             mock.patch.object(diagram_harness, "_diagram_cache_put"), \
             mock.patch.object(diagram_harness, "pi_available", return_value=True), \
             mock.patch.object(diagram_harness, "_run_pi", side_effect=_make_fake_run(svg_good, calls_pass)), \
             mock.patch.object(diagram_harness, "check_svg_quality", return_value={"status": "pass", "errors": []}), \
             mock.patch.object(diagram_harness, "diagram_repair_rounds", return_value=1), \
             mock.patch("learning_blocks.validate_diagram", return_value=(svg_good, None)), \
             mock.patch.object(history_db, "update_message_diagram") as mock_upd:
            ex = submit_inline_diagram_dag("public", j_pass["id"], {"question": "Q1", "explanation": "E1", "message_id": 12})
            jobs = {j.node_key: j for j in list_execution_jobs(ex.id)}
            self.assertEqual(jobs["draft"].workload.value, "io")
            self.assertEqual(jobs["verify"].workload.value, "cpu")
            self.assertEqual(jobs["repair_draft"].workload.value, "io")
            self.assertEqual(jobs["repair_verify"].workload.value, "cpu")
            self.assertEqual(jobs["finalize"].workload.value, "io")
            done = self._run_until_done(ex.id)
            self.assertEqual(done.status, EtaExecutionStatus.succeeded)
            self.assertEqual(calls_pass["n"], 1)
            mock_upd.assert_called_once_with(12, svg_good, "pi")
            self.assertEqual((job_runner.get("public", j_pass["id"]) or {}).get("status"), "ready")

        # Case 2: first check fails -> repair_draft runs Pi -> repair_verify passes.
        j_rep = job_runner.submit("public", "notes_generate", {"noop": 1})
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute("TRUNCATE public.eta_job_dependencies, public.eta_jobs, public.eta_executions CASCADE")
        calls_rep = {"n": 0}
        check_results = iter([{"status": "fail", "errors": ["overlap"]}, {"status": "pass", "errors": []}])

        def _two_pass_pi(workdir: Path, **_kw):
            calls_rep["n"] += 1
            chosen = svg_bad if calls_rep["n"] == 1 else svg_good
            (workdir / "diagram.svg").write_text(chosen, encoding="utf-8")
            return {"cancelled": False, "timed_out": False, "returncode": 0, "elapsed": 0.1, "events": 1}

        with mock.patch.object(diagram_harness, "_diagram_cache_get", return_value=None), \
             mock.patch.object(diagram_harness, "_diagram_cache_put"), \
             mock.patch.object(diagram_harness, "pi_available", return_value=True), \
             mock.patch.object(diagram_harness, "_run_pi", side_effect=_two_pass_pi), \
             mock.patch.object(diagram_harness, "check_svg_quality", side_effect=lambda *_a, **_kw: next(check_results)), \
             mock.patch.object(diagram_harness, "diagram_repair_rounds", return_value=1), \
             mock.patch("learning_blocks.validate_diagram", side_effect=lambda s: (s, None)), \
             mock.patch.object(history_db, "update_message_diagram") as mock_upd2:
            ex2 = submit_inline_diagram_dag("public", j_rep["id"], {"question": "Q2", "explanation": "E2", "message_id": 13})
            done2 = self._run_until_done(ex2.id)
            self.assertEqual(done2.status, EtaExecutionStatus.succeeded)
            self.assertEqual(calls_rep["n"], 2)
            mock_upd2.assert_called_once_with(13, svg_good, "pi")
            res2 = job_runner.get("public", j_rep["id"]) or {}
            self.assertEqual(res2.get("status"), "ready")
            self.assertEqual((res2.get("result") or {}).get("repairs"), 1)


if __name__ == "__main__":
    unittest.main()
