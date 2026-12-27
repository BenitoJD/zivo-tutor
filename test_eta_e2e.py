"""True end-to-end tests for ETA bridge, real subprocess SIGTERM, schedules, and S3 paths."""
from __future__ import annotations

import importlib
import io
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

TEST_DB_URL = os.environ.get("ZIVO_ETA_TEST_DATABASE_URL", "postgresql:///zivo_eta_test")
os.environ["ZIVO_DATABASE_URL"] = TEST_DB_URL
os.environ["ZIVO_LISTEN_DATABASE_URL"] = TEST_DB_URL

import central_scheduler  # noqa: E402
import eta  # noqa: E402
import history_db  # noqa: E402
import job_runner  # noqa: E402
import object_store  # noqa: E402
import runtime_state  # noqa: E402
import tenant  # noqa: E402
from eta.db import eta_connect  # noqa: E402
from eta.models import JobStatus  # noqa: E402
from eta.schema import ensure_tables  # noqa: E402
from eta.worker_io import run_eta_worker_io  # noqa: E402


def _pg_available() -> bool:
    try:
        with history_db._raw_connect("public") as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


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


@unittest.skipUnless(_pg_available(), "PostgreSQL test DB unavailable (create zivo_eta_test)")
class EtaEndToEndTests(unittest.TestCase):
    def setUp(self) -> None:
        self._old_env = {
            k: os.environ.get(k)
            for k in (
                "ZIVO_ROLE",
                "ZIVO_PI_MAX_PER_TENANT",
                "ZIVO_S3_BUCKET",
                "ZIVO_AUDIOBOOK_DIR",
                "ZIVO_BACKUP_DIR",
                "ZIVO_SHARED_STATE",
            )
        }
        self._tmp = tempfile.TemporaryDirectory()
        os.environ["ZIVO_ROLE"] = "web"
        os.environ["ZIVO_SHARED_STATE"] = "1"
        history_db.init_db()
        ensure_tables()
        central_scheduler.ensure_tables()
        runtime_state.ensure_tables()
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute(
                    "TRUNCATE public.eta_job_dependencies, public.eta_jobs, "
                    "public.eta_executions, public.eta_schedules, public.webhook_outbox, "
                    "public.tenant_schedules, public.revoked_sessions, "
                    "public.turn_progress, public.voice_quiz_sessions CASCADE"
                )
        job_runner.reset_for_tests(clear_handlers=False)
        job_runner.unregister_handler("notes_generate")
        import eta.handlers.io
        import eta.schedules.maintenance
        importlib.reload(eta.handlers.io)
        importlib.reload(eta.schedules.maintenance)

    def tearDown(self) -> None:
        object_store.reset_client_for_tests()
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def test_dispatch_bridge_success_failure_mirror_and_tenant_cap(self) -> None:
        first_started = threading.Event()
        release_first = threading.Event()
        overlap = {"max_concurrent": 0, "cur": 0}
        lock = threading.Lock()

        def notes_handler(_schema, payload, _ctx):
            mode = payload.get("mode")
            if mode == "fail":
                raise job_runner.JobFailed("upstream boom")
            with lock:
                overlap["cur"] += 1
                overlap["max_concurrent"] = max(overlap["max_concurrent"], overlap["cur"])
            if mode == "hold":
                first_started.set()
                release_first.wait(timeout=5.0)
            time.sleep(0.05)
            with lock:
                overlap["cur"] -= 1
            return {"ok": True, "tag": payload.get("tag")}

        os.environ["ZIVO_PI_MAX_PER_TENANT"] = "1"
        job_runner.register_handler("notes_generate", notes_handler)

        j1 = job_runner.submit("public", "notes_generate", {"mode": "hold", "tag": "first"})
        j2 = job_runner.submit("public", "notes_generate", {"mode": "ok", "tag": "second"})
        j_fail = job_runner.submit("public", "notes_generate", {"mode": "fail"})

        # Verify ETA bridge enqueued all 3 rows on workload='io'.
        with eta_connect() as conn:
            eta_rows = conn.execute("SELECT id, name, dedupe_key, workload FROM public.eta_jobs").fetchall()
        self.assertEqual(len(eta_rows), 3)
        self.assertTrue(all(r["name"] == "zivo.job.notes_generate" and r["workload"] == "io" for r in eta_rows))

        stop = threading.Event()
        # Mock ensure_zivo_handlers_registered so our test notes_handler stays installed.
        with mock.patch("eta.handlers.zivo_bridge.ensure_zivo_handlers_registered"):
            t = threading.Thread(
                target=run_eta_worker_io,
                kwargs={"stop_event": stop, "register_signals": False, "poll_interval": 0.1, "max_workers": 4},
                daemon=True,
            )
            t.start()
            try:
                self.assertTrue(first_started.wait(timeout=5.0))
                time.sleep(0.25)
                release_first.set()

                deadline = time.monotonic() + 10.0
                while time.monotonic() < deadline:
                    s1 = (job_runner.get("public", j1["id"]) or {}).get("status")
                    s2 = (job_runner.get("public", j2["id"]) or {}).get("status")
                    sf = (job_runner.get("public", j_fail["id"]) or {}).get("status")
                    if s1 == "ready" and s2 == "ready" and sf == "failed":
                        break
                    time.sleep(0.05)

                self.assertEqual((job_runner.get("public", j1["id"]) or {}).get("status"), "ready")
                self.assertEqual((job_runner.get("public", j2["id"]) or {}).get("status"), "ready")
                self.assertEqual((job_runner.get("public", j_fail["id"]) or {}).get("status"), "failed")
                self.assertEqual(overlap["max_concurrent"], 1, "per-tenant concurrency cap was violated")

                # Failure on tenant jobs row MUST mirror as terminal failed on eta_jobs (1 attempt).
                with eta_connect() as conn:
                    fail_eta = conn.execute(
                        "SELECT status, attempts, error FROM public.eta_jobs WHERE dedupe_key = %s",
                        (f"legacy:{j_fail['id']}",),
                    ).fetchone()
                self.assertEqual(fail_eta["status"], JobStatus.failed.value)
                self.assertEqual(int(fail_eta["attempts"]), 1)
                self.assertIn("upstream boom", str(fail_eta["error"]))
            finally:
                stop.set()
                t.join(timeout=4.0)

    def test_all_real_eta_scheduler_functions_run_cleanly(self) -> None:
        from eta.schedules import maintenance

        # Seed one due webhook outbox row to confirm webhooks_drain fans out to zivo.webhook.deliver.
        with eta_connect() as conn:
            with conn.transaction():
                conn.execute(
                    "INSERT INTO public.webhook_outbox (schema_name, delivery_id, next_attempt_at) "
                    "VALUES ('public', 4242, now() - interval '1 second')"
                )
        maintenance.schedule_eta_reaper()
        maintenance.schedule_legacy_reaper()
        maintenance.schedule_webhooks_drain()
        maintenance.schedule_maintenance()
        maintenance.schedule_lms_sync()
        maintenance.schedule_prune()

        with eta_connect() as conn:
            row = conn.execute(
                "SELECT name, workload, payload FROM public.eta_jobs "
                "WHERE name = 'zivo.webhook.deliver' AND dedupe_key = 'webhook:4242'"
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["workload"], "io")
        self.assertEqual(row["payload"], {"schema_name": "public", "delivery_id": 4242})

    def test_real_worker_subprocesses_health_and_sigterm_clean_exit(self) -> None:
        repo = Path(__file__).resolve().parent
        py = str(repo / ".venv" / "bin" / "python")
        scripts = [
            ("worker-io", "run_eta_worker_io.py"),
            ("worker-cpu", "run_eta_worker_cpu.py"),
            ("scheduler", "run_eta_scheduler.py"),
        ]
        procs = []
        try:
            for label, script in scripts:
                port = _free_port()
                env = dict(os.environ)
                env["ETA_METRICS_PORT"] = str(port)
                env["ZIVO_DATABASE_URL"] = TEST_DB_URL
                env["ZIVO_LISTEN_DATABASE_URL"] = TEST_DB_URL
                env["ZIVO_WORKER_BACKFILL"] = "0"
                proc = subprocess.Popen(
                    [py, str(repo / script)],
                    cwd=str(repo),
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                procs.append((label, port, proc))

            for label, port, proc in procs:
                ready = False
                deadline = time.monotonic() + 15.0
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        out, err = proc.communicate(timeout=2)
                        self.fail(f"{label} exited early rc={proc.returncode}\n{out.decode()}\n{err.decode()}")
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/livez", timeout=2) as resp:
                            if resp.status == 200:
                                ready = True
                                break
                    except Exception:
                        time.sleep(0.15)
                self.assertTrue(ready, f"{label} did not become live on :{port}")
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/readyz", timeout=2) as resp:
                    self.assertEqual(resp.status, 200)
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=2) as resp:
                    body = resp.read().decode("utf-8")
                    self.assertIn("eta_worker_loop_heartbeat_age_seconds", body)

            # Real OS SIGTERM must exit cleanly with status 0.
            for label, _port, proc in procs:
                os.kill(proc.pid, signal.SIGTERM)
            for label, _port, proc in procs:
                rc = proc.wait(timeout=10.0)
                self.assertEqual(rc, 0, f"{label} did not exit cleanly on SIGTERM (rc={rc})")
        finally:
            for _label, _port, proc in procs:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=3)
                for stream in (proc.stdout, proc.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except Exception:
                            pass

    def test_eta_mode_gates_fallbacks_and_inline_webhook_threads(self) -> None:
        import audio_ingest
        import audio_lessons
        import tutor_app

        # No inline webhook thread spawned in ETA mode.
        with mock.patch("threading.Thread") as mock_thread, \
             mock.patch("webhook_queue.enqueue_event", return_value=1):
            tutor_app.emit_event("review_due", {"due_now": 2})
            mock_thread.assert_not_called()

        # audio_ingest must fail closed instead of falling back to in-process threads.
        src = Path(self._tmp.name) / "a.wav"
        src.write_bytes(b"RIFF" + b"\x00" * 40)
        with mock.patch.object(audio_ingest, "_job_runner", return_value=None), \
             mock.patch.object(audio_ingest, "audio_availability_error", return_value=""):
            with self.assertRaises(audio_ingest.AudioUnavailableError):
                audio_ingest.enqueue_audio_job(str(src), "a.wav", "audio/wav")

        # audio_lessons must fail closed instead of spawning zivo-audio-lesson-* thread.
        with mock.patch("job_runner.submit", side_effect=RuntimeError("db down")):
            with self.assertRaises(RuntimeError):
                audio_lessons.start_background_synthesis(123)

    def test_remaining_s3_paths_audio_enqueue_audiobooks_and_backups(self) -> None:
        import audio_ingest
        import audiobooks
        import feature_trust

        fake = _FakeS3Client()
        os.environ["ZIVO_S3_BUCKET"] = "zivo-app"
        os.environ["ZIVO_AUDIOBOOK_DIR"] = os.path.join(self._tmp.name, "books")
        os.environ["ZIVO_BACKUP_DIR"] = os.path.join(self._tmp.name, "backups")
        object_store.reset_client_for_tests(fake)

        # 1. audio_ingest.enqueue_audio_job uploads to S3 and deletes local web copy.
        src = Path(self._tmp.name) / "lecture.wav"
        src.write_bytes(b"RIFF" + b"\x00" * 32)
        captured_payload = {}

        class _FakeJR:
            @staticmethod
            def has_handler(_k):
                return True

            @staticmethod
            def register_handler(_k, _fn):
                return None

            @staticmethod
            def submit(_schema, _kind, payload, **_kw):
                captured_payload.update(payload)
                return {"id": "j1"}

        with mock.patch.object(audio_ingest, "_job_runner", return_value=_FakeJR()), \
             mock.patch.object(audio_ingest, "_db_active_audio_job", return_value=None), \
             mock.patch.object(audio_ingest, "audio_availability_error", return_value=""):
            audio_ingest.enqueue_audio_job(str(src), "lecture.wav", "audio/wav")
        self.assertTrue(captured_payload["object_key"].startswith("audio-uploads/public/"))
        self.assertIn(("zivo-app", captured_payload["object_key"]), fake.objects)
        self.assertFalse(src.exists())

        # 2. audiobooks.get_chapter_audio hydrates from S3 when local file is absent.
        ch_key = "audiobooks/public/77/ch-0.mp3"
        fake.objects[("zivo-app", ch_key)] = b"mp3-data"
        fake_row = {"status": "ready", "audio_file": "ch-0.mp3", "mime": "audio/mpeg", "title": "Ch 1"}
        fake_conn = mock.MagicMock()
        fake_conn.__enter__.return_value = fake_conn
        fake_conn.execute.return_value.fetchone.return_value = fake_row
        with mock.patch("history_db._connect", return_value=fake_conn):
            got = audiobooks.get_chapter_audio(77, 0)
        self.assertIsNotNone(got)
        self.assertEqual(got["path"].read_bytes(), b"mp3-data")

        # 3. history_db write_backup + list_backups + feature_trust DELETE via S3.
        info = history_db.write_backup()
        bname = info["name"]
        self.assertIn(("zivo-app", f"backups/public/{bname}"), fake.objects)
        # Remove local copy so list_backups must surface remote S3 backup.
        Path(info["path"]).unlink()
        listed = history_db.list_backups()
        self.assertTrue(any(b["name"] == bname and b.get("remote") for b in listed))
        handler = mock.Mock()
        handled = feature_trust.handle_delete(handler, f"/api/data/backups/{bname}")
        self.assertTrue(handled)
        self.assertNotIn(("zivo-app", f"backups/public/{bname}"), fake.objects)


if __name__ == "__main__":
    unittest.main()
