#!/usr/bin/env python3
"""Tests for central O(log N) webhook outbox and multi-tenant scheduler tables."""
import os
import unittest
import uuid
from unittest import mock

os.environ["ZIVO_DATABASE_URL"] = "postgresql:///zivo_ws_i"

import central_scheduler
import eta
import event_hub
import history_db
import tenant
import webhook_queue
from eta.db import eta_connect
from eta.schedules.maintenance import enqueue_due_webhooks_once
from eta.worker_io import run_eta_worker_io


def _drain_via_eta(limit=10):
    import importlib
    import threading
    import time
    import eta.handlers.io

    importlib.reload(eta.handlers.io)
    count = enqueue_due_webhooks_once(limit=limit)
    if count <= 0:
        return 0
    stop = threading.Event()
    t = threading.Thread(
        target=run_eta_worker_io,
        kwargs={"stop_event": stop, "register_signals": False, "poll_interval": 0.05, "max_workers": 2},
        daemon=True,
    )
    t.start()
    deadline = time.monotonic() + 5.0
    try:
        while time.monotonic() < deadline:
            with eta_connect() as conn:
                pending = conn.execute(
                    "SELECT count(*) AS n FROM public.eta_jobs WHERE name = 'zivo.webhook.deliver' AND status IN ('queued', 'running')"
                ).fetchone()["n"]
            if pending == 0:
                break
            time.sleep(0.03)
    finally:
        stop.set()
        t.join(timeout=3.0)
    return count


def _as(schema, fn):
    tokens = tenant.activate(schema, None)
    try:
        return fn()
    finally:
        tenant.reset(tokens)


class CentralSchedulerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schemas = ["u_cs_" + uuid.uuid4().hex[:8], "u_cs_" + uuid.uuid4().hex[:8]]
        central_scheduler.reset_cache()
        central_scheduler.ensure_tables()
        eta.ensure_tables()
        for sc in cls.schemas:
            _as(sc, lambda sc=sc: history_db.ensure_user_schema(sc))

    @classmethod
    def tearDownClass(cls):
        with history_db._raw_connect("public") as conn:
            conn.execute("DELETE FROM public.webhook_outbox WHERE schema_name = ANY(%s)", (cls.schemas,))
            conn.execute("DELETE FROM public.tenant_schedules WHERE schema_name = ANY(%s)", (cls.schemas,))
            for sc in cls.schemas:
                conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % sc)
            conn.commit()
        for sc in cls.schemas:
            history_db._SCHEMA_READY.discard((history_db.database_url(), sc))

    def setUp(self):
        with history_db._raw_connect("public") as conn:
            conn.execute("DELETE FROM public.webhook_outbox")
            conn.execute("DELETE FROM public.eta_jobs WHERE name = 'zivo.webhook.deliver'")
            conn.execute("DELETE FROM public.tenant_schedules WHERE schema_name = ANY(%s)", (self.schemas,))
            conn.commit()
        for sc in self.schemas:
            with history_db._raw_connect(sc) as conn:
                conn.execute("TRUNCATE TABLE webhook_deliveries, webhook_endpoints, lms_events, lms_feeds RESTART IDENTITY CASCADE")
                conn.commit()

    def test_webhook_outbox_sync_claim_retry_and_drain(self):
        a, b = self.schemas
        with mock.patch.object(event_hub, "validate_webhook_target", return_value={"ok": True, "url": "https://example.com/hook"}):
            _as(a, lambda: history_db.add_webhook("https://example.com/hook", ["review_due"], "sec-a", True))
            _as(b, lambda: history_db.add_webhook("https://example.com/hook", ["*"], "sec-b", True))

        def _enqueue(sc, name):
            def _run():
                with history_db._connect() as conn:
                    return webhook_queue.enqueue_event(conn, name, {"due_now": 2})
            return _as(sc, _run)

        self.assertEqual(_enqueue(a, "review_due"), 1)
        self.assertEqual(_enqueue(b, "deadline_due"), 1)
        with history_db._raw_connect("public") as conn:
            cnt = conn.execute(
                "SELECT count(*) AS n FROM public.webhook_outbox WHERE schema_name = ANY(%s)",
                (self.schemas,),
            ).fetchone()["n"]
        self.assertEqual(cnt, 2)

        # Transient failure keeps row in outbox with delayed next_attempt_at; success removes it.
        with mock.patch.object(event_hub, "deliver_webhook", side_effect=[
            {"ok": False, "status": 502, "error": "bad gateway"},
            {"ok": True, "status": 200, "error": None},
        ]):
            # Drain without calling list_user_schemas at all.
            with mock.patch.object(history_db, "list_user_schemas", side_effect=AssertionError("must not scan all schemas")):
                drained = _drain_via_eta(limit=10)
        self.assertEqual(drained, 2)

        with history_db._raw_connect("public") as conn:
            remaining = conn.execute(
                "SELECT schema_name, delivery_id, next_attempt_at > now() AS delayed "
                "FROM public.webhook_outbox WHERE schema_name = ANY(%s)",
                (self.schemas,),
            ).fetchall()
        self.assertEqual(len(remaining), 1)
        self.assertTrue(remaining[0]["delayed"])

        # Manual retry puts it back immediately due and second drain removes it cleanly.
        failed_sc = remaining[0]["schema_name"]
        failed_did = remaining[0]["delivery_id"]
        _as(failed_sc, lambda: webhook_queue.retry_delivery(failed_did))
        with mock.patch.object(event_hub, "deliver_webhook", return_value={"ok": True, "status": 200, "error": None}):
            self.assertEqual(_drain_via_eta(limit=10), 1)
        with history_db._raw_connect("public") as conn:
            left = conn.execute(
                "SELECT count(*) AS n FROM public.webhook_outbox WHERE schema_name = ANY(%s)",
                (self.schemas,),
            ).fetchone()["n"]
        self.assertEqual(left, 0)

    def test_tenant_schedules_for_lms_and_webhooks_and_fleet_dedupe(self):
        a, _b = self.schemas
        feed = _as(a, lambda: history_db.add_lms_feed("CS101", "https://example.com/cal.ics"))
        with history_db._raw_connect("public") as conn:
            row = conn.execute(
                "SELECT * FROM public.tenant_schedules WHERE schema_name = %s AND task_kind = 'lms_feed' AND target_id = %s",
                (a, str(feed["id"])),
            ).fetchone()
        self.assertIsNotNone(row)

        claimed = central_scheduler.claim_due_schedules("lms_feed", limit=10, lease_sec=60.0, worker_id="w1")
        self.assertTrue(any(c["schema_name"] == a and c["target_id"] == str(feed["id"]) for c in claimed))
        # Second sibling worker cannot double-claim while lease is held.
        claimed2 = central_scheduler.claim_due_schedules("lms_feed", limit=10, lease_sec=60.0, worker_id="w2")
        self.assertFalse(any(c["schema_name"] == a and c["target_id"] == str(feed["id"]) for c in claimed2))

        _as(a, lambda: history_db.delete_lms_feed(feed["id"]))
        with history_db._raw_connect("public") as conn:
            gone = conn.execute(
                "SELECT 1 FROM public.tenant_schedules WHERE schema_name = %s AND task_kind = 'lms_feed' AND target_id = %s",
                (a, str(feed["id"])),
            ).fetchone()
        self.assertIsNone(gone)

        # Webhook toggles drive review_due / lms_deadlines schedules automatically.
        with mock.patch.object(event_hub, "validate_webhook_target", return_value={"ok": True, "url": "https://example.com/w"}):
            hook = _as(a, lambda: history_db.add_webhook("https://example.com/w", ["review_due", "deadline_due"], "s", True))
        with history_db._raw_connect("public") as conn:
            kinds = {
                r["task_kind"]
                for r in conn.execute(
                    "SELECT task_kind FROM public.tenant_schedules WHERE schema_name = %s", (a,)
                ).fetchall()
            }
        self.assertIn("review_due", kinds)
        self.assertIn("lms_deadlines", kinds)

        # Persist signature across worker replicas.
        central_scheduler.finish_schedule(a, "review_due", "", delay_sec=60.0, last_sig="3:2:1")
        with history_db._raw_connect("public") as conn:
            conn.execute(
                "UPDATE public.tenant_schedules SET next_run_at = now() - interval '1 second' "
                "WHERE schema_name = %s AND task_kind = 'review_due'",
                (a,),
            )
            conn.commit()
        reclaimed = central_scheduler.claim_due_schedules("review_due", limit=10, lease_sec=30.0, worker_id="w2")
        hit = [r for r in reclaimed if r["schema_name"] == a]
        self.assertTrue(hit)
        self.assertEqual(hit[0]["last_sig"], "3:2:1")

        _as(a, lambda: history_db.update_webhook(hook["id"], {"enabled": False}))
        with history_db._raw_connect("public") as conn:
            kinds_after = {
                r["task_kind"]
                for r in conn.execute(
                    "SELECT task_kind FROM public.tenant_schedules WHERE schema_name = %s", (a,)
                ).fetchall()
            }
        self.assertNotIn("review_due", kinds_after)
        self.assertNotIn("lms_deadlines", kinds_after)

    def test_backfill_and_listen_url_override(self):
        a, _b = self.schemas
        # Seed a feed and delete its schedule row to simulate pre-existing tenant data.
        feed = _as(a, lambda: history_db.add_lms_feed("Math", "https://example.com/m.ics"))
        with history_db._raw_connect("public") as conn:
            conn.execute("DELETE FROM public.tenant_schedules WHERE schema_name = %s", (a,))
            conn.commit()
        central_scheduler.backfill_all()
        with history_db._raw_connect("public") as conn:
            row = conn.execute(
                "SELECT 1 FROM public.tenant_schedules WHERE schema_name = %s AND task_kind = 'lms_feed' AND target_id = %s",
                (a, str(feed["id"])),
            ).fetchone()
            ret = conn.execute(
                "SELECT 1 FROM public.tenant_schedules WHERE schema_name = %s AND task_kind = 'retention'",
                (a,),
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertIsNotNone(ret)

        with mock.patch.dict(os.environ, {"ZIVO_LISTEN_DATABASE_URL": "postgresql://direct:5432/zivo"}):
            self.assertEqual(central_scheduler.listen_database_url(), "postgresql://direct:5432/zivo")


if __name__ == "__main__":
    unittest.main()
