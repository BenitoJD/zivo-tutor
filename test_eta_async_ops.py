"""End-to-end tests for async ETA ops (TTS, oral recall, research DAG, chat turn SSE)."""
from __future__ import annotations

import base64
import io
import os
import struct
import tempfile
import threading
import time
import unittest
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock

TEST_DB_URL = os.environ.get("ZIVO_ETA_TEST_DATABASE_URL", "postgresql:///zivo_eta_test")
os.environ["ZIVO_DATABASE_URL"] = TEST_DB_URL
os.environ["ZIVO_LISTEN_DATABASE_URL"] = TEST_DB_URL

import feature_eta_async  # noqa: E402
import history_db  # noqa: E402
import tenant  # noqa: E402
import tts_cache  # noqa: E402
import eta  # noqa: E402
from eta.db import eta_connect  # noqa: E402
from eta.registry import clear_handlers_for_tests  # noqa: E402
from eta.schema import ensure_tables, reset_schema_cache  # noqa: E402
from eta.worker_io import run_eta_worker_io  # noqa: E402
from eta.workflows import chat_turn  # noqa: E402


def _pg_available() -> bool:
    try:
        with history_db._raw_connect("public") as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _make_tiny_wav_b64() -> str:
    # 16kHz mono 16-bit PCM silence (0.05s = 800 samples)
    samples = 800
    data_size = samples * 2
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        16000,
        32000,
        2,
        16,
        b"data",
        data_size,
    )
    return base64.b64encode(header + (b"\x00" * data_size)).decode("ascii")


class _FakeHandler:
    def __init__(self, path: str = "", headers: Optional[Dict[str, str]] = None, user: Optional[Dict[str, Any]] = None) -> None:
        self.path = path
        self.headers = headers or {}
        self._user = user
        self.responses: List[Tuple[int, Any]] = []
        self.response_code: Optional[int] = None
        self.sent_headers: Dict[str, str] = {}
        self.wfile = io.BytesIO()
        self.protocol_version = "HTTP/1.0"
        self.close_connection = False

    def _current_user(self) -> Optional[Dict[str, Any]]:
        return self._user

    def _send(self, code: int, body: Any, extra_headers: Optional[Dict[str, str]] = None) -> None:
        self.responses.append((code, body))

    def send_response(self, code: int) -> None:
        self.response_code = code

    def send_header(self, k: str, v: str) -> None:
        self.sent_headers[k] = v

    def end_headers(self) -> None:
        pass


def _reset_tables() -> None:
    ensure_tables()
    chat_turn.ensure_tables()
    with eta_connect() as conn:
        with conn.transaction():
            conn.execute(
                "TRUNCATE TABLE public.eta_job_dependencies, public.eta_jobs, "
                "public.eta_executions, public.eta_schedules, public.chat_turn_events CASCADE"
            )


def _run_io_until(stop_event: threading.Event, predicate, timeout: float = 8.0) -> None:
    thread = threading.Thread(
        target=run_eta_worker_io,
        kwargs={
            "stop_event": stop_event,
            "register_signals": False,
            "poll_interval": 0.05,
            "max_workers": 3,
            "grace_sec": 3.0,
        },
        daemon=True,
    )
    thread.start()
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.03)
    finally:
        stop_event.set()
        thread.join(timeout=4.0)


@unittest.skipUnless(_pg_available(), "PostgreSQL test DB unavailable (create zivo_eta_test)")
class EtaAsyncOpsTests(unittest.TestCase):
    def setUp(self) -> None:
        import importlib
        import eta.handlers.io

        reset_schema_cache()
        chat_turn.reset_cache()
        clear_handlers_for_tests()
        importlib.reload(eta.handlers.io)
        _reset_tables()
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_cache_dir = os.environ.get("ZIVO_TTS_CACHE_DIR")
        os.environ["ZIVO_TTS_CACHE_DIR"] = self._tmpdir.name
        self._orig_s3 = os.environ.get("ZIVO_S3_BUCKET")
        os.environ.pop("ZIVO_S3_BUCKET", None)

    def tearDown(self) -> None:
        if self._orig_cache_dir is None:
            os.environ.pop("ZIVO_TTS_CACHE_DIR", None)
        else:
            os.environ["ZIVO_TTS_CACHE_DIR"] = self._orig_cache_dir
        if self._orig_s3 is None:
            os.environ.pop("ZIVO_S3_BUCKET", None)
        else:
            os.environ["ZIVO_S3_BUCKET"] = self._orig_s3
        self._tmpdir.cleanup()

    def test_tts_async_route_miss_worker_hit_and_get_by_key(self) -> None:
        wav_b64 = _make_tiny_wav_b64()
        h_miss = _FakeHandler(path="/api/tts/async")
        h_dup = _FakeHandler(path="/api/tts/async")

        with mock.patch("local_tts.tts_synthesize", return_value=(wav_b64, 0.05, 0.05)) as synth_mock, \
             mock.patch("speech_timing.build_timing", return_value={"schema": "zivo.speech", "words": []}):
            handled = feature_eta_async.handle_post_json(
                h_miss, "/api/tts/async", {"text": "Hello Zivo learner", "speed": 1.0}
            )
            self.assertTrue(handled)
            code1, body1 = h_miss.responses[-1]
            self.assertEqual(code1, 202)
            self.assertFalse(body1["cached"])
            job_id = body1["job_id"]
            key = body1["key"]

            # Duplicate in-flight submit must dedupe to the same ETA job.
            feature_eta_async.handle_post_json(
                h_dup, "/api/tts/async", {"text": "Hello Zivo learner", "speed": 1.0}
            )
            code2, body2 = h_dup.responses[-1]
            self.assertEqual(code2, 202)
            self.assertEqual(body2["job_id"], job_id)

            stop = threading.Event()
            _run_io_until(
                stop,
                lambda: eta.get_job(job_id).status.value in ("succeeded", "failed"),
            )
            self.assertEqual(synth_mock.call_count, 1)

        # Verify job polling endpoint.
        h_poll = _FakeHandler(path=f"/api/eta/jobs/{job_id}")
        self.assertTrue(feature_eta_async.handle_get(h_poll, f"/api/eta/jobs/{job_id}"))
        p_code, p_body = h_poll.responses[-1]
        self.assertEqual(p_code, 200)
        self.assertEqual(p_body["job"]["status"], "succeeded")
        self.assertEqual(p_body["job"]["result"]["key"], key)
        self.assertFalse(p_body["job"]["result"]["cached"])

        # Verify GET /api/tts?key=<hash> serves cached audio.
        h_get = _FakeHandler(path=f"/api/tts?key={key}")
        self.assertTrue(feature_eta_async.handle_get(h_get, "/api/tts"))
        g_code, g_body = h_get.responses[-1]
        self.assertEqual(g_code, 200)
        self.assertTrue(g_body["cached"])
        self.assertEqual(g_body["audio_b64"], wav_b64)

        # GET /api/tts only serves cached audio now; legacy synthesis routes are gone.
        h_legacy = _FakeHandler(path="/api/tts?message_id=42")
        self.assertTrue(feature_eta_async.handle_get(h_legacy, "/api/tts"))
        legacy_code, legacy_body = h_legacy.responses[-1]
        self.assertEqual(legacy_code, 400)
        self.assertFalse(legacy_body["ok"])

        # Verify second POST /api/tts/async returns immediate 200 cache hit.
        h_hit = _FakeHandler(path="/api/tts/async")
        feature_eta_async.handle_post_json(
            h_hit, "/api/tts/async", {"text": "Hello Zivo learner", "speed": 1.0}
        )
        c_hit, b_hit = h_hit.responses[-1]
        self.assertEqual(c_hit, 200)
        self.assertTrue(b_hit["cached"])
        self.assertEqual(b_hit["audio_b64"], wav_b64)

    def test_oral_recall_grade_async_end_to_end(self) -> None:
        h = _FakeHandler(path="/api/oral_recall/grade/async")
        payload = {
            "item": {"prompt": "Explain idempotency"},
            "rubric": [
                {"label": "Same outcome", "keywords": ["same", "result"]},
                {"label": "Safe retries", "keywords": ["retry", "repeat"]},
            ],
            "text": "Calling it again gives the same result so you can safely retry the request.",
            "enabled": False,
        }
        self.assertTrue(feature_eta_async.handle_post_json(h, "/api/oral_recall/grade/async", payload))
        code, body = h.responses[-1]
        self.assertEqual(code, 202)
        job_id = body["job_id"]

        stop = threading.Event()
        _run_io_until(stop, lambda: eta.get_job(job_id).status.value in ("succeeded", "failed"))

        h_poll = _FakeHandler(path=f"/api/eta/jobs/{job_id}")
        self.assertTrue(feature_eta_async.handle_get(h_poll, f"/api/eta/jobs/{job_id}"))
        p_code, p_body = h_poll.responses[-1]
        self.assertEqual(p_code, 200)
        job = p_body["job"]
        self.assertEqual(job["status"], "succeeded")
        self.assertEqual(job["result"]["grader"], "keywords")
        self.assertEqual(job["result"]["grade"], "good")
        self.assertEqual(job["result"]["percent"], 100.0)

    def test_deep_research_dag_parallel_fetch_summarize_save(self) -> None:
        saved_calls: List[Dict[str, Any]] = []

        def fake_fetch(url: str, query: str = "", max_chars: int = 180000) -> Dict[str, Any]:
            if "blocked" in url:
                return {"ok": False, "url": url, "error": "HTTP 403"}
            if url.endswith("/a"):
                return {
                    "ok": True,
                    "url": url,
                    "final_url": url,
                    "title": "Page A",
                    "site": "example.org",
                    "published": "2026-01-01",
                    "format": "html",
                    "text": "Postgres advisory locks coordinate distributed workers safely across pods. " * 6,
                    "chars": 450,
                }
            return {
                "ok": True,
                "url": url,
                "final_url": url,
                "title": "Page B",
                "site": "example.org",
                "published": "2026-02-01",
                "format": "html",
                "text": "SKIP LOCKED avoids lock contention in high concurrency PostgreSQL queues. " * 6,
                "chars": 450,
            }

        def fake_save_document(filename: str, fmt: str, text: str, **kwargs: Any) -> Dict[str, Any]:
            saved_calls.append({"filename": filename, "fmt": fmt, "text": text, **kwargs})
            return {"document": {"id": "doc-research-1"}, "deduped": False, "created": True, "evicted": []}

        h = _FakeHandler(path="/api/research/deep")
        with mock.patch("web_research.fetch_url", side_effect=fake_fetch), \
             mock.patch("history_db.save_document", side_effect=fake_save_document):
            self.assertTrue(
                feature_eta_async.handle_post_json(
                    h,
                    "/api/research/deep",
                    {
                        "urls": [
                            "https://example.org/a",
                            "https://example.org/b",
                            "https://example.org/blocked",
                        ],
                        "save": True,
                    },
                )
            )
            code, body = h.responses[-1]
            self.assertEqual(code, 202)
            exec_id = body["execution_id"]
            self.assertEqual(body["total_jobs"], 5)

            stop = threading.Event()
            _run_io_until(
                stop,
                lambda: eta.get_execution(exec_id).status.value in ("succeeded", "failed", "partial_failed"),
            )

        h_poll = _FakeHandler(path=f"/api/eta/executions/{exec_id}")
        self.assertTrue(feature_eta_async.handle_get(h_poll, f"/api/eta/executions/{exec_id}"))
        p_code, p_body = h_poll.responses[-1]
        self.assertEqual(p_code, 200)
        self.assertEqual(p_body["execution"]["status"], "succeeded")
        by_key = {j["node_key"]: j for j in p_body["jobs"]}
        self.assertEqual(by_key["save"]["result"]["pages_read"], 2)
        self.assertEqual(by_key["save"]["result"]["document_id"], "doc-research-1")
        self.assertIn("[Source 1]", by_key["save"]["result"]["context"])
        self.assertIn("[Source 2]", by_key["save"]["result"]["context"])
        self.assertEqual(len(saved_calls), 1)
        self.assertEqual(saved_calls[0]["source"], "research")

    def test_chat_turn_async_event_log_listen_notify_and_reconnect(self) -> None:
        import tutor_app

        def fake_api_chat(proxy, data: Dict[str, Any]) -> None:
            proxy._sse_begin({"session_id": data["session_id"], "turn_id": data["turn_id"], "status": "running"})
            proxy._sse_answer_progress({"type": "phase", "phase": "thinking"})
            time.sleep(0.08)
            proxy._sse_answer_progress({"type": "answer", "delta": "Hello "})
            proxy._sse_flush_answer(force=True)
            time.sleep(0.05)
            proxy._send(200, {
                "ok": True,
                "session_id": data["session_id"],
                "reply": "Hello world",
                "assistant_message_id": 101,
            })

        h = _FakeHandler(path="/api/chat/async")
        with mock.patch.object(tutor_app.H, "api_chat", autospec=True, side_effect=fake_api_chat):
            self.assertTrue(
                feature_eta_async.handle_post_json(
                    h,
                    "/api/chat/async",
                    {"session_id": "s-async-1", "text": "Explain LISTEN/NOTIFY", "thinking": "low"},
                )
            )
            code, body = h.responses[-1]
            self.assertEqual(code, 202)
            turn_id = body["turn_id"]
            job_id = body["job_id"]
            self.assertEqual(body["stream_url"], f"/api/chat/events?turn_id={turn_id}")

            received: List[Dict[str, Any]] = []

            def consume() -> None:
                for ev in chat_turn.stream_turn_events(
                    turn_id, schema_name="public", after_seq=0, poll_timeout=0.3, max_wait_sec=5.0
                ):
                    if ev is not None:
                        received.append(ev)

            consumer = threading.Thread(target=consume, daemon=True)
            consumer.start()
            time.sleep(0.05)

            stop = threading.Event()
            _run_io_until(stop, lambda: eta.get_job(job_id).status.value in ("succeeded", "failed"))
            consumer.join(timeout=4.0)
            self.assertFalse(consumer.is_alive())

        seqs = [ev["seq"] for ev in received]
        self.assertEqual(seqs, list(range(1, len(received) + 1)))
        types = [ev["event_type"] for ev in received]
        self.assertEqual(types, ["queued", "meta", "phase", "answer", "done"])
        self.assertEqual(received[-1]["payload"]["reply"], "Hello world")

        # Reconnect after seq=2 must replay strictly seq > 2 with no dupes/drops.
        replay = list(
            chat_turn.stream_turn_events(
                turn_id, schema_name="public", after_seq=2, poll_timeout=0.2, max_wait_sec=2.0
            )
        )
        replay_events = [ev for ev in replay if ev is not None]
        self.assertEqual([ev["seq"] for ev in replay_events], [3, 4, 5])
        self.assertEqual([ev["event_type"] for ev in replay_events], ["phase", "answer", "done"])

        # Prune must keep fresh rows and remove expired rows.
        self.assertEqual(chat_turn.prune_turn_events(hours=24), 0)
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE public.chat_turn_events SET created_at = now() - interval '48 hours' WHERE turn_id = %s",
                    (turn_id,),
                )
        self.assertEqual(chat_turn.prune_turn_events(hours=24), 5)

    def test_tenant_isolation_on_jobs_executions_and_chat_events(self) -> None:
        h_tts = _FakeHandler(path="/api/tts/async")
        feature_eta_async.handle_post_json(h_tts, "/api/tts/async", {"text": "Private tenant audio"})
        job_id = h_tts.responses[-1][1]["job_id"]

        h_res = _FakeHandler(path="/api/research/deep")
        feature_eta_async.handle_post_json(
            h_res, "/api/research/deep", {"urls": ["https://example.org/private"]}
        )
        exec_id = h_res.responses[-1][1]["execution_id"]

        h_chat = _FakeHandler(path="/api/chat/async")
        feature_eta_async.handle_post_json(
            h_chat, "/api/chat/async", {"session_id": "s-priv", "text": "Secret question"}
        )
        turn_id = h_chat.responses[-1][1]["turn_id"]

        tokens = tenant.activate("u_other", None)
        try:
            h_j = _FakeHandler(path=f"/api/eta/jobs/{job_id}")
            self.assertTrue(feature_eta_async.handle_get(h_j, f"/api/eta/jobs/{job_id}"))
            self.assertEqual(h_j.responses[-1][0], 404)

            h_e = _FakeHandler(path=f"/api/eta/executions/{exec_id}")
            self.assertTrue(feature_eta_async.handle_get(h_e, f"/api/eta/executions/{exec_id}"))
            self.assertEqual(h_e.responses[-1][0], 404)

            h_c = _FakeHandler(path=f"/api/chat/events?turn_id={turn_id}")
            self.assertTrue(feature_eta_async.handle_get(h_c, "/api/chat/events"))
            self.assertEqual(h_c.responses[-1][0], 404)

            with self.assertRaises(PermissionError):
                chat_turn.append_turn_event(turn_id, "u_other", "progress", {"spoof": True})
        finally:
            tenant.reset(tokens)

    def test_say_back_attempt_routes_through_eta_io_worker(self) -> None:
        import feature_ledger
        import ledger_db

        tenant.activate("public", None)
        calls = []

        def fake_attempt(*_args, **_kwargs):
            calls.append(threading.current_thread().name)
            return {"ok": True, "grade": "good", "item": {"id": 1}}

        stop = threading.Event()
        t = threading.Thread(
            target=run_eta_worker_io,
            kwargs={
                "stop_event": stop,
                "register_signals": False,
                "poll_interval": 0.05,
                "max_workers": 2,
                "grace_sec": 3.0,
            },
            daemon=True,
        )
        t.start()
        try:
            with mock.patch.dict(os.environ, {"ZIVO_ROLE": "web"}), \
                 mock.patch.object(ledger_db, "attempt_say_back", side_effect=fake_attempt):
                h = _FakeHandler(path="/api/review/say_back/attempt")
                self.assertTrue(
                    feature_ledger.handle_post_json(
                        h, "/api/review/say_back/attempt", {"item_id": 1, "text": "x" * 30}
                    )
                )
            code, body = h.responses[-1]
        finally:
            stop.set()
            t.join(timeout=4.0)
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["grade"], "good")
        self.assertTrue(calls and str(calls[0]).startswith("eta-io"))

    def test_llm_tasks_route_and_full_chat_turn_parity(self) -> None:
        import tutor_app

        # 1. Alias route POST /api/writing/analyze/async -> EtaHandlerProxy -> tutor_app.H.api_writing_analyze
        h_llm = _FakeHandler(path="/api/writing/analyze/async")
        with mock.patch.object(
            tutor_app.H,
            "api_writing_analyze",
            autospec=True,
            side_effect=lambda proxy, data: proxy._send(200, {"ok": True, "score": 92, "echo": data.get("text")}),
        ):
            self.assertTrue(
                feature_eta_async.handle_post_json(
                    h_llm, "/api/writing/analyze/async", {"text": "My essay draft"}
                )
            )
            code, body = h_llm.responses[-1]
            self.assertEqual(code, 202)
            self.assertEqual(body["task"], "writing_analyze")
            llm_job_id = body["job_id"]
            stop = threading.Event()
            _run_io_until(stop, lambda: eta.get_job(llm_job_id).status.value in ("succeeded", "failed"))

        finished = eta.get_job(llm_job_id)
        self.assertEqual(finished.status.value, "succeeded")
        self.assertEqual(finished.result["status"], 200)
        self.assertEqual(finished.result["response"]["score"], 92)
        self.assertEqual(finished.result["response"]["echo"], "My essay draft")

        # 2. Generic /api/llm/async rejects unknown task names with 400.
        h_bad = _FakeHandler(path="/api/llm/async")
        with self.assertRaises(ValueError):
            feature_eta_async.handle_post_json(h_bad, "/api/llm/async", {"task": "nonexistent"})

        # 3. Full-parity /api/chat/async (full=True) streams meta/phase/answer/done via api_chat.
        def fake_api_chat(proxy, data):
            proxy._sse_begin({"session_id": data["session_id"], "turn_id": data["turn_id"]})
            proxy._sse_answer_progress({"type": "phase", "phase": "thinking"})
            proxy._sse_answer_progress({"type": "answer", "delta": "Full parity reply"})
            proxy._sse_flush_answer(force=True)
            proxy._send(200, {
                "ok": True,
                "session_id": data["session_id"],
                "reply": "Full parity reply",
                "assistant_message_id": 777,
                "blocks": [],
                "quiz": None,
            })

        h_chat = _FakeHandler(path="/api/chat/async")
        with mock.patch.object(tutor_app.H, "api_chat", autospec=True, side_effect=fake_api_chat):
            self.assertTrue(
                feature_eta_async.handle_post_json(
                    h_chat,
                    "/api/chat/async",
                    {"session_id": "s-full-1", "text": "Teach me closures"},
                )
            )
            c2, b2 = h_chat.responses[-1]
            self.assertEqual(c2, 202)
            turn_id = b2["turn_id"]
            job_id = b2["job_id"]
            stop2 = threading.Event()
            _run_io_until(stop2, lambda: eta.get_job(job_id).status.value in ("succeeded", "failed"))

        evs = chat_turn.list_turn_events(turn_id, schema_name="public", after_seq=0)
        self.assertEqual([e["event_type"] for e in evs], ["queued", "meta", "phase", "answer", "done"])
        self.assertEqual(evs[-1]["payload"]["assistant_message_id"], 777)
        self.assertEqual(evs[-1]["payload"]["reply"], "Full parity reply")

    def test_blog_publish_schedule_dedupe_and_git_push(self) -> None:
        import importlib
        import subprocess
        from pathlib import Path
        from eta.workflows import blog_publish
        import eta.handlers.cpu
        from eta.worker_cpu import run_eta_worker_cpu

        importlib.reload(eta.handlers.cpu)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bare = root / "remote.git"
            seed = root / "seed"
            subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)], check=True, capture_output=True)
            subprocess.run(["git", "clone", str(bare), str(seed)], check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "tester"], cwd=seed, check=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=seed, check=True)
            (seed / "blog_content").mkdir()
            (seed / "site").mkdir()
            (seed / "blog_content" / "README.md").write_text("seed\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=seed, check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=seed, check=True)
            subprocess.run(["git", "push", "origin", "main"], cwd=seed, check=True)

            env_patch = {
                "ZIVO_BLOG_ETA_ENABLED": "1",
                "ZIVO_BLOG_GIT_REPO": str(bare),
                "ZIVO_BLOG_GIT_BRANCH": "main",
            }
            with mock.patch.dict(os.environ, env_patch, clear=False), \
                 mock.patch.object(blog_publish, "current_ist_slot", return_value={"key": "2026-12-27:evening", "slot": "evening"}):
                j1 = blog_publish.maybe_enqueue_scheduled_blog_publish()
                j2 = blog_publish.maybe_enqueue_scheduled_blog_publish()
                self.assertIsNotNone(j1)
                self.assertEqual(j1.id, j2.id)
                self.assertEqual(j1.dedupe_key, "blog:2026-12-27:evening")

                def fake_run_blog_agent(**kwargs: Any) -> Dict[str, Any]:
                    post_dir = Path(kwargs["content_dir"]) / "posts"
                    post_dir.mkdir(parents=True, exist_ok=True)
                    (post_dir / "eta-guide.json").write_text('{"slug":"eta-guide"}\n', encoding="utf-8")
                    site_dir = Path(kwargs["site_dir"])
                    site_dir.mkdir(parents=True, exist_ok=True)
                    (site_dir / "sitemap.xml").write_text("<urlset/>\n", encoding="utf-8")
                    return {"ok": True, "published": 1}

                with mock.patch("blog_agent.run_blog_agent", side_effect=fake_run_blog_agent):
                    stop = threading.Event()
                    tcpu = threading.Thread(
                        target=run_eta_worker_cpu,
                        kwargs={"stop_event": stop, "register_signals": False, "poll_interval": 0.05},
                        daemon=True,
                    )
                    tcpu.start()
                    try:
                        _run_io_until(stop, lambda: eta.get_job(j1.id).status.value in ("succeeded", "failed"))
                    finally:
                        stop.set()
                        tcpu.join(timeout=4.0)

            done = eta.get_job(j1.id)
            self.assertEqual(done.status.value, "succeeded")
            self.assertTrue(done.result["committed"])
            log_out = subprocess.run(
                ["git", "--git-dir", str(bare), "log", "-1", "--pretty=%s"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            self.assertEqual(log_out, "content(blog): publish the latest Zivo Blog guide")

        # Manual trigger route POST /api/blog/publish/async
        h_blog = _FakeHandler(path="/api/blog/publish/async")
        self.assertTrue(feature_eta_async.handle_post_json(h_blog, "/api/blog/publish/async", {"mock": True}))
        self.assertEqual(h_blog.responses[-1][0], 202)

    def test_asr_dag_file_extract_url_ingest_and_ops_routes(self) -> None:
        import importlib
        import local_asr
        import eta.handlers.cpu
        import feature_sources
        import file_ingest
        import object_store
        import tutor_app
        from eta.worker_cpu import run_eta_worker_cpu

        importlib.reload(eta.handlers.cpu)
        old_obj_dir = os.environ.get("ZIVO_OBJECT_STORE_DIR")
        os.environ["ZIVO_OBJECT_STORE_DIR"] = os.path.join(self._tmpdir.name, "obj")
        try:
            # 1. ASR 2-node CPU -> IO DAG
            h_asr = _FakeHandler(path="/api/asr/async")
            wav_bytes = base64.b64decode(_make_tiny_wav_b64())

            def fake_ffmpeg(cmd, **_kw):
                out_wav = cmd[-1]
                # Write 0.5s 16kHz mono PCM so dur >= 0.4s
                samples = 8000
                data_size = samples * 2
                header = struct.pack(
                    "<4sI4s4sIHHIIHH4sI",
                    b"RIFF", 36 + data_size, b"WAVE", b"fmt ", 16, 1, 1,
                    16000, 32000, 2, 16, b"data", data_size,
                )
                with open(out_wav, "wb") as fh:
                    fh.write(header + (b"\x00" * data_size))
                return mock.Mock(returncode=0, stderr="")

            with mock.patch("subprocess.run", side_effect=fake_ffmpeg), \
                 mock.patch.object(local_asr, "transcribe_bytes", return_value={"text": "hello eta asr"}):
                self.assertTrue(
                    feature_eta_async.handle_post_json(
                        h_asr, "/api/asr/async", {"audio_b64": base64.b64encode(wav_bytes).decode("ascii"), "mime": "audio/wav"}
                    )
                )
                self.assertEqual(h_asr.responses[-1][0], 202)
                exec_id = h_asr.responses[-1][1]["execution_id"]

                stop = threading.Event()
                t_cpu = threading.Thread(
                    target=run_eta_worker_cpu,
                    kwargs={"stop_event": stop, "register_signals": False, "poll_interval": 0.05},
                    daemon=True,
                )
                t_io = threading.Thread(
                    target=run_eta_worker_io,
                    kwargs={"stop_event": stop, "register_signals": False, "poll_interval": 0.05, "max_workers": 2},
                    daemon=True,
                )
                t_cpu.start()
                t_io.start()
                try:
                    deadline = time.monotonic() + 8.0
                    while time.monotonic() < deadline:
                        ex = eta.get_execution(exec_id)
                        if ex and ex.status.value in ("succeeded", "failed", "partial_failed"):
                            break
                        time.sleep(0.03)
                finally:
                    stop.set()
                    t_cpu.join(timeout=4.0)
                    t_io.join(timeout=4.0)

            done_ex = eta.get_execution(exec_id)
            self.assertEqual(done_ex.status.value, "succeeded")
            by_node = {j.node_key: j for j in eta.list_execution_jobs(exec_id)}
            self.assertEqual(by_node["convert"].workload.value, "cpu")
            self.assertEqual(by_node["transcribe"].workload.value, "io")
            self.assertEqual(by_node["transcribe"].result["text"], "hello eta asr")
            # Temp WAV must be cleaned up from object_store.
            self.assertIsNone(object_store.get_bytes(by_node["convert"].result["object_key"]))

            # 2. Heavy document extraction on eta-cpu
            h_ext = _FakeHandler(path="/api/upload/extract/async")
            with mock.patch.object(file_ingest, "extract_text", return_value={"ok": True, "text": "parsed pdf text"}):
                self.assertTrue(
                    feature_eta_async.handle_post_json(
                        h_ext,
                        "/api/upload/extract/async",
                        {"filename": "notes.pdf", "mime": "application/pdf", "content_b64": base64.b64encode(b"%PDF-1.4").decode("ascii")},
                    )
                )
                ext_id = h_ext.responses[-1][1]["job_id"]
                stop2 = threading.Event()
                t_cpu2 = threading.Thread(
                    target=run_eta_worker_cpu,
                    kwargs={"stop_event": stop2, "register_signals": False, "poll_interval": 0.05},
                    daemon=True,
                )
                t_cpu2.start()
                try:
                    deadline = time.monotonic() + 6.0
                    while time.monotonic() < deadline:
                        if eta.get_job(ext_id).status.value in ("succeeded", "failed"):
                            break
                        time.sleep(0.03)
                finally:
                    stop2.set()
                    t_cpu2.join(timeout=4.0)
            self.assertEqual(eta.get_job(ext_id).result["text"], "parsed pdf text")

            # 3. URL ingest + ops routes on eta-io
            h_url = _FakeHandler(path="/api/documents/from_url/async")
            h_hook = _FakeHandler(path="/api/hooks/test/async")
            h_lms = _FakeHandler(path="/api/lms/feeds/7/refresh/async")
            h_bak = _FakeHandler(path="/api/data/backup/async")
            with mock.patch.object(feature_sources, "_handle_import_url", side_effect=lambda p, d: p._send(200, {"ok": True, "document": {"filename": "url.txt"}})), \
                 mock.patch.object(tutor_app.H, "api_hook_test", autospec=True, side_effect=lambda p, d: p._send(200, {"ok": True, "delivered": True})), \
                 mock.patch.object(tutor_app.H, "api_lms_feed_refresh", autospec=True, side_effect=lambda p, fid: p._send(200, {"ok": True, "feed_id": fid})), \
                 mock.patch.object(tutor_app.H, "api_data_backup", autospec=True, side_effect=lambda p: p._send(200, {"ok": True, "name": "b.zivo.tar.gz"})):
                self.assertTrue(feature_eta_async.handle_post_json(h_url, "/api/documents/from_url/async", {"url": "https://example.org/doc"}))
                self.assertTrue(feature_eta_async.handle_post_json(h_hook, "/api/hooks/test/async", {"url": "https://example.org/hook"}))
                self.assertTrue(feature_eta_async.handle_post_json(h_lms, "/api/lms/feeds/7/refresh/async", {}))
                self.assertTrue(feature_eta_async.handle_post_json(h_bak, "/api/data/backup/async", {}))
                ids = [h.responses[-1][1]["job_id"] for h in (h_url, h_hook, h_lms, h_bak)]
                stop3 = threading.Event()
                t_cpu3 = threading.Thread(
                    target=run_eta_worker_cpu,
                    kwargs={"stop_event": stop3, "register_signals": False, "poll_interval": 0.05},
                    daemon=True,
                )
                t_cpu3.start()
                try:
                    _run_io_until(stop3, lambda: all(eta.get_job(i).status.value in ("succeeded", "failed") for i in ids))
                finally:
                    stop3.set()
                    t_cpu3.join(timeout=4.0)

            self.assertEqual(eta.get_job(ids[0]).result["response"]["document"]["filename"], "url.txt")
            self.assertTrue(eta.get_job(ids[1]).result["response"]["delivered"])
            self.assertEqual(eta.get_job(ids[2]).result["response"]["feed_id"], "7")
            self.assertEqual(eta.get_job(ids[3]).result["response"]["name"], "b.zivo.tar.gz")
        finally:
            if old_obj_dir is None:
                os.environ.pop("ZIVO_OBJECT_STORE_DIR", None)
            else:
                os.environ["ZIVO_OBJECT_STORE_DIR"] = old_obj_dir

    def test_data_restore_upload_and_delete_ops_routes(self) -> None:
        import importlib
        import feature_eta_async
        import object_store
        import tutor_app
        import eta.handlers.cpu
        from eta.worker_cpu import run_eta_worker_cpu

        importlib.reload(eta.handlers.cpu)

        old_obj_dir = os.environ.get("ZIVO_OBJECT_STORE_DIR")
        os.environ["ZIVO_OBJECT_STORE_DIR"] = os.path.join(self._tmpdir.name, "obj-restore")
        try:
            raw = b"fake restore archive bytes"
            h = _FakeHandler(
                path="/api/data/restore/async?mode=merge",
                headers={"Content-Type": "application/gzip", "Content-Length": str(len(raw))},
            )
            h.rfile = io.BytesIO(raw)
            self.assertTrue(feature_eta_async.handle_post_raw(h, "/api/data/restore/async"))
            code, body = h.responses[-1]
            self.assertEqual(code, 202)
            restore_job_id = body["job_id"]
            job = eta.get_job(restore_job_id)
            params = job.payload["params"]
            key = params["object_key"]
            self.assertTrue(key.startswith("restore-tmp/"))
            self.assertEqual(params["mode"], "merge")
            self.assertTrue(object_store.exists(key))

            h_bad = _FakeHandler(
                path="/api/data/restore/async?mode=replace",
                headers={"Content-Type": "application/gzip", "Content-Length": str(len(raw))},
            )
            h_bad.rfile = io.BytesIO(raw)
            self.assertTrue(feature_eta_async.handle_post_raw(h_bad, "/api/data/restore/async"))
            self.assertEqual(h_bad.responses[-1][0], 400)

            h_del = _FakeHandler(path="/api/data/delete/async")
            self.assertTrue(
                feature_eta_async.handle_post_json(
                    h_del,
                    "/api/data/delete/async",
                    {"action": "chats", "confirm": "DELETE ALL CHATS"},
                )
            )
            code2, body2 = h_del.responses[-1]
            self.assertEqual(code2, 202)
            del_job_id = body2["job_id"]

            seen = {}

            def fake_restore(p, d):
                seen.update(d)
                p._send(200, {"ok": True})

            def fake_delete(p, d):
                p._send(200, {"ok": True, "action": d.get("action")})

            with mock.patch.object(tutor_app.H, "api_data_restore_json", autospec=True, side_effect=fake_restore), \
                 mock.patch.object(tutor_app.H, "api_data_delete", autospec=True, side_effect=fake_delete):
                stop = threading.Event()
                tcpu = threading.Thread(
                    target=run_eta_worker_cpu,
                    kwargs={"stop_event": stop, "register_signals": False, "poll_interval": 0.05},
                    daemon=True,
                )
                tcpu.start()
                try:
                    deadline = time.monotonic() + 8.0
                    while time.monotonic() < deadline:
                        if all(
                            eta.get_job(i).status.value in ("succeeded", "failed")
                            for i in (restore_job_id, del_job_id)
                        ):
                            break
                        time.sleep(0.03)
                finally:
                    stop.set()
                    tcpu.join(timeout=4.0)
            self.assertEqual(eta.get_job(restore_job_id).status.value, "succeeded")
            self.assertEqual(eta.get_job(del_job_id).status.value, "succeeded")
            self.assertEqual(seen.get("object_key"), key)
            self.assertEqual(seen.get("mode"), "merge")
            self.assertEqual(eta.get_job(del_job_id).result["response"]["action"], "chats")
        finally:
            if old_obj_dir is None:
                os.environ.pop("ZIVO_OBJECT_STORE_DIR", None)
            else:
                os.environ["ZIVO_OBJECT_STORE_DIR"] = old_obj_dir

    def test_eta_handler_proxy_covers_all_delegated_methods(self) -> None:
        import pathlib
        import re
        from eta.workflows.llm_tasks import EtaHandlerProxy

        repo = pathlib.Path(__file__).resolve().parent
        proxy = EtaHandlerProxy()

        def _missing(file_name: str, fn_name: str) -> list[str]:
            lines = (repo / file_name).read_text(encoding="utf-8").splitlines()
            for i, line in enumerate(lines):
                if re.match(rf"\s*def {fn_name}\(", line):
                    indent = len(line) - len(line.lstrip())
                    body = []
                    for j in range(i + 1, len(lines)):
                        if lines[j].strip() and (len(lines[j]) - len(lines[j].lstrip())) <= indent:
                            break
                        body.append(lines[j])
                    refs = set(re.findall(r"\b(?:handler|self)\.(\w+)", "\n".join(body)))
                    return sorted(r for r in refs if not hasattr(proxy, r))
            raise AssertionError(f"{file_name}:{fn_name} not found")

        targets = [
            ("tutor_app.py", "api_chat"),
            ("tutor_app.py", "api_selection_action"),
            ("tutor_app.py", "api_writing_analyze"),
            ("tutor_app.py", "api_code_review"),
            ("tutor_app.py", "api_quiz_hint"),
            ("tutor_app.py", "api_quiz_followup"),
            ("tutor_app.py", "api_practice_block"),
            ("tutor_app.py", "api_plan_generate"),
            ("tutor_app.py", "api_recap_create"),
            ("tutor_app.py", "api_whiteboard_check"),
            ("tutor_app.py", "api_hook_test"),
            ("tutor_app.py", "api_lms_feed_refresh"),
            ("tutor_app.py", "api_data_backup"),
            ("tutor_app.py", "api_data_restore_json"),
            ("tutor_app.py", "api_data_delete"),
            ("tutor_app.py", "api_data_prune"),
            ("feature_sources.py", "_handle_import_url"),
            ("feature_voice.py", "_handle_reading_coach"),
        ]
        for fname, fn in targets:
            self.assertEqual(_missing(fname, fn), [], f"{fname}:{fn} references missing EtaHandlerProxy attr")

    def test_bearer_scopes_and_tts_message_id_async(self) -> None:
        import api_tokens

        # Least-privilege bearer scopes on ETA routes.
        self.assertTrue(api_tokens.scope_allows("GET", "/api/eta/jobs/" + "a" * 32, ["read"]))
        self.assertTrue(api_tokens.scope_allows("GET", "/api/eta/executions/" + "b" * 32, ["automation"]))
        self.assertTrue(api_tokens.scope_allows("POST", "/api/chat/async", ["chat"]))
        self.assertFalse(api_tokens.scope_allows("POST", "/api/chat/async", ["read"]))
        self.assertTrue(api_tokens.scope_allows("POST", "/api/blog/publish/async", ["automation"]))
        self.assertFalse(api_tokens.scope_allows("POST", "/api/blog/publish/async", ["write"]))
        self.assertTrue(api_tokens.scope_allows("POST", "/api/code_review/async", ["review"]))
        self.assertFalse(api_tokens.scope_allows("POST", "/api/code_review/async", ["read"]))
        # Sensitive workspace ops/data routes remain cookie-only.
        self.assertFalse(api_tokens.scope_allows("POST", "/api/ops/async", ["automation", "write", "read", "chat", "review"]))
        self.assertFalse(api_tokens.scope_allows("POST", "/api/data/restore/async", ["automation", "write"]))

        # POST /api/tts/async accepts message_id when text is omitted.
        h_msg = _FakeHandler(path="/api/tts/async")
        with mock.patch.object(history_db, "get_message_for_tts", return_value={"content": "Stored message text"}):
            self.assertTrue(feature_eta_async.handle_post_json(h_msg, "/api/tts/async", {"message_id": 42, "speed": 1.0}))
        self.assertEqual(h_msg.responses[-1][0], 202)
        job = eta.get_job(h_msg.responses[-1][1]["job_id"])
        self.assertEqual(job.payload["text"], "Stored message text")


if __name__ == "__main__":
    unittest.main()
