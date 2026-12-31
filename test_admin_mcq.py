#!/usr/bin/env python3
"""Tests for the owner-only MCQ generation admin console and its data model."""
from __future__ import annotations

import copy
import json
import os
import unittest
import uuid
from pathlib import Path
from unittest import mock

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import admin_mcq  # noqa: E402
import api_tokens  # noqa: E402
import catalog_seed  # noqa: E402
import feature_admin  # noqa: E402
import history_db  # noqa: E402
import qa_text_policy  # noqa: E402
import tenant  # noqa: E402

ROOT = Path(__file__).resolve().parent


class FakeHandler:
    def __init__(self, path: str):
        self.path = path
        self.sent = []
        self._user = None

    def _send(self, code, body, ctype="application/json", extra_headers=None):
        self.sent.append((code, body, ctype, extra_headers or {}))

    def _send_web_bytes(self, raw, ctype, cache="no-cache", extra_headers=None, frame_options="DENY",
                        status=200, cache_key=None):
        self.sent.append((status, raw, ctype, extra_headers or {}))

    def _serve_web_file(self, file_path, ctype, *, cache="no-cache", extra_headers=None, status=200):
        self.sent.append((status, Path(file_path).read_bytes(), ctype, extra_headers or {}))

    def _current_user(self):
        return self._user

    def last(self):
        code, body, ctype, headers = self.sent[-1]
        if ctype == "application/json" and isinstance(body, dict):
            return code, body
        return code, body


class AdminDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")
        tenant.activate("public", None)
        history_db.init_db()
        catalog_seed.ensure_catalog()

    def setUp(self):
        tenant.activate("public", None)
        self.topic_id = None
        self.item_id = None
        self.doc_id = None
        self.task_ids = []
        self.eta_ids = []
        self.slug = "qa-admin-" + uuid.uuid4().hex[:10]
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                subject = conn.execute("SELECT id FROM catalog.subjects ORDER BY id LIMIT 1").fetchone()
                self.assertIsNotNone(subject, "catalog subjects are seeded")
                row = conn.execute(
                    "INSERT INTO catalog.topics (slug, title, subject_id, scope_summary, status, ord) "
                    "VALUES (%s, %s, %s, 'QA admin topic', 'active', 9999) RETURNING id",
                    (self.slug, "QA Admin " + self.slug[-4:], int(subject["id"])),
                ).fetchone()
                self.topic_id = int(row["id"])
                doc = conn.execute(
                    "INSERT INTO catalog.source_docs (slug, topic_id, title, text, source_label, license, checksum, active) "
                    "VALUES (%s, %s, 'QA Admin Source', %s, 'QA', 'test', %s, TRUE) RETURNING id",
                    (self.slug + "-doc", self.topic_id,
                     "Photosynthesis occurs in chloroplasts and stores energy in glucose. " * 6,
                     catalog_seed.source_checksum(self.slug + "-payload")),
                ).fetchone()
                self.doc_id = int(doc["id"])
                item = conn.execute(
                    "INSERT INTO catalog.items (fingerprint, topic_id, format, stem, options, answer_idx, "
                    "explanation, payload, source_ref, difficulty, status) "
                    "VALUES (%s, %s, 'single_best', %s, %s::jsonb, 0, %s::jsonb, '{}'::jsonb, '{}'::jsonb, "
                    "'medium', 'approved') RETURNING id",
                    ("qa-admin-fp-" + self.slug, self.topic_id, "Where does photosynthesis happen?",
                     json.dumps(["Chloroplasts", "Nucleus", "Ribosome", "Vacuole"]),
                     json.dumps({"core": "Chloroplasts house chlorophyll.", "option_notes": ["a", "b", "c", "d"]})),
                ).fetchone()
                self.item_id = int(item["id"])

    def tearDown(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                if self.eta_ids:
                    conn.execute("DELETE FROM public.eta_jobs WHERE id = ANY(%s::uuid[])", (self.eta_ids,))
                if self.task_ids:
                    conn.execute("DELETE FROM catalog.agent_tasks WHERE id = ANY(%s::bigint[])", (self.task_ids,))
                if self.topic_id:
                    conn.execute("DELETE FROM catalog.agent_tasks WHERE kind = 'refill' AND "
                                 "COALESCE(NULLIF(target->>'topic_id','')::bigint, NULLIF(target->'scope'->>'topic_id','')::bigint) = %s",
                                 (self.topic_id,))
                    conn.execute("DELETE FROM catalog.item_reports WHERE item_id = %s", (self.item_id or 0,))
                    conn.execute("DELETE FROM catalog.items WHERE topic_id = %s", (self.topic_id,))
                    conn.execute("DELETE FROM catalog.source_docs WHERE topic_id = %s", (self.topic_id,))
                    conn.execute("DELETE FROM catalog.topics WHERE id = %s", (self.topic_id,))
        tenant.activate("public", None)

    def _add_task(self, *, kind="refill", status="done", target=None, result=None, last_error="",
                  priority=40, attempts=0, max_attempts=3, dedupe_key=None):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                row = conn.execute(
                    "INSERT INTO catalog.agent_tasks (kind, target, priority, status, attempts, max_attempts, "
                    "last_error, result, dedupe_key, created_at, updated_at) "
                    "VALUES (%s, %s::jsonb, %s, %s, %s, %s, %s, %s::jsonb, %s, now() - interval '30 seconds', now()) "
                    "RETURNING id",
                    (kind, json.dumps(target or {"scope": {"kind": "topic", "topic_id": self.topic_id},
                                                 "topic_id": self.topic_id, "requested": 3}),
                     priority, status, attempts, max_attempts, last_error, json.dumps(result or {}), dedupe_key),
                ).fetchone()
        tid = int(row["id"])
        self.task_ids.append(tid)
        return tid

    def test_snapshot_reports_topic_active_task_failure_and_eta(self):
        active_id = self._add_task(
            status="running", attempts=1, dedupe_key="refill:topic:%d" % self.topic_id,
            last_error="", result={},
        )
        failed_id = self._add_task(
            status="failed", attempts=3, result={"ok": False, "error_code": "qa_probe_failed",
                                                 "error": "qa probe failure"},
            last_error="qa probe failure text",
        )
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute("UPDATE catalog.agent_tasks SET created_at = now() - interval '2 hours', "
                             "updated_at = now() - interval '2 hours' WHERE id = %s", (failed_id,))
                job_id = str(uuid.uuid4())
                conn.execute(
                    "INSERT INTO public.eta_jobs (id, name, status, workload, priority, schema_name, "
                    "dedupe_key, payload, result, max_attempts, progress, stage) "
                    "VALUES (%s, %s, 'running', 'io', 'MEDIUM', 'public', %s, '{}'::jsonb, '{}'::jsonb, 1, 20, 'authoring')",
                    (job_id, "zivo.catalog.refill", "catalog_task:%d" % active_id),
                )
        self.eta_ids.append(uuid.UUID(job_id))

        snap = admin_mcq.snapshot(recent_limit=60, active_limit=60)
        self.assertTrue(snap.get("ok"))
        self.assertIn(snap.get("state"), ("ok", "attention", "blocked", "error"))
        self.assertIsInstance(snap.get("issues"), list)
        progress = snap["progress"]
        self.assertEqual(progress["topics"], len(snap["topics"]))
        self.assertEqual(progress["at_target"] + progress["below_target"], progress["topics"])
        self.assertEqual(progress["goal_all"], sum(int(t.get("target") or 0) for t in snap["topics"]))
        self.assertIn("points_total", progress)
        self.assertIn("points_covered", progress)

        topic = next(t for t in snap["topics"] if t["id"] == self.topic_id)
        self.assertEqual(topic["approved"], 1)
        self.assertEqual(topic["source_docs"], 1)
        self.assertEqual(topic["state"], "cooking")
        self.assertEqual(topic["active_task"]["id"], active_id)

        active = next(t for t in snap["active_tasks"] if t["id"] == active_id)
        self.assertEqual(active["kind"], "refill")
        self.assertEqual(active["topic_title"], "QA Admin " + self.slug[-4:])
        self.assertIsNotNone(active["eta_job"])
        self.assertEqual(active["eta_job"]["status"], "running")
        self.assertEqual(active["eta_job"]["stage"], "authoring")
        self.assertGreaterEqual(snap["queue"]["by_kind"].get("refill", {}).get("running", 0), 1)

        failure = next(f for f in snap["failures"] if f["error_code"] == "qa_probe_failed")
        self.assertEqual(failure["kind"], "refill")
        self.assertGreaterEqual(failure["total"], 1)
        self.assertIn("qa probe failure", failure["sample_error"])

        eta = snap["eta"]
        self.assertTrue(eta["available"])
        job_ids = {j["id"] for j in eta["active_jobs"]}
        self.assertIn(job_id, job_ids)

        recent_active = next(t for t in snap["recent_tasks"] if t["id"] == active_id)
        self.assertEqual(recent_active["topic_title"], "QA Admin " + self.slug[-4:])
        self.assertIn("planner", snap)
        self.assertIn("next_tick_in_sec", snap["planner"])
        self.assertIn("last_enqueued", snap["planner"])

        encoded = json.dumps(snap)
        self.assertGreater(len(encoded), 1000)
        self.assertIn("zivo.catalog.refill", encoded)

    def test_snapshot_exposes_recent_auto_repairs(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                rep = conn.execute(
                    "INSERT INTO catalog.item_reports (item_id, reason_code, note, status, resolution) "
                    "VALUES (%s, 'wrong_answer', 'key check', 'confirmed', 'auto_fixed') RETURNING id",
                    (self.item_id,),
                ).fetchone()
                report_id = int(rep["id"])
                conn.execute(
                    "INSERT INTO catalog.item_revisions (item_id, report_id, task_id, action, issue, confidence, "
                    "summary, reasoning, model, before_state, after_state) "
                    "VALUES (%s, %s, 1, 'fixed', 'wrong_answer', 0.91, 'Corrected answer key.', "
                    "'source proves it', 'test:model', '{\"answer_idx\": 0}'::jsonb, '{\"answer_idx\": 1}'::jsonb)",
                    (self.item_id, report_id),
                )
        snap = admin_mcq.snapshot(recent_limit=20, active_limit=20)
        reports = snap["reports"]
        self.assertIn("repair", reports)
        self.assertGreaterEqual(int(reports["repair"].get("fixed_24h") or 0), 1)
        resolved = reports.get("recent_resolved") or []
        match = next((r for r in resolved if r["id"] == report_id), None)
        self.assertIsNotNone(match, resolved)
        self.assertEqual(match["action"], "fixed")
        self.assertEqual(match["summary"], "Corrected answer key.")
        self.assertEqual(match["resolution"], "auto_fixed")

    def test_list_tasks_filters_and_validates(self):
        failed_id = self._add_task(status="failed", result={"ok": False, "error_code": "qa_filter_probe"},
                                   last_error="qa filter probe")
        res = admin_mcq.list_tasks(status="failed", kind="refill", limit=300)
        self.assertTrue(res["ok"])
        ids = {t["id"] for t in res["tasks"]}
        self.assertIn(failed_id, ids)
        self.assertTrue(all(t["status"] == "failed" and t["kind"] == "refill" for t in res["tasks"]))
        with self.assertRaises(ValueError):
            admin_mcq.list_tasks(status="bogus")
        with self.assertRaises(ValueError):
            admin_mcq.list_tasks(kind="bogus")

    def _healthy_inputs(self):
        config = copy.deepcopy(admin_mcq._config())
        config.update({"prep_enabled": True, "supply_enabled": True, "news_enabled": True,
                       "target_pool": 12, "batch": 3, "per_tick": 4, "daily_cap": 360,
                       "max_active": 16, "cooldown_sec": 21600, "breaker_fails": 5,
                       "breaker_window_sec": 900})
        pipelines = {admin_mcq.catalog_ops.SCHEDULE_PIPELINE: {
            "pipeline": admin_mcq.catalog_ops.SCHEDULE_PIPELINE, "age_sec": 30.0, "stale": False,
            "detail": {"submitted": 0, "refill_paused": ""}, "last_ok_at": "2026-12-31T00:00:00+00:00"},
        }
        schedule = {"enabled": True, "is_orphaned": False, "overdue": False, "last_error": "",
                    "overdue_sec": -60.0}
        stats = {"stalled": 0, "queued_due": 0}
        throughput = {"done_24h": 0, "failed_24h": 0, "saved_24h": 0}
        coverage = {"below_target": 0, "cookable": 0, "without_source": 0, "pct": 100.0}
        daily = {"active": 0, "created_today": 0}
        news = {"enabled": True, "fresh_today": True, "date": "2026-12-31", "latest_date": "2026-12-31",
                "last_status": "", "last_error": "", "last_task": None}
        eta = {"available": True, "running": 0, "queued": 0}
        reports = {"open": 0}
        return dict(config=config, pipelines=pipelines, schedule=schedule, stats=stats,
                    throughput=throughput, failures=[], coverage=coverage, topics=[],
                    daily=daily, news=news, eta=eta, reports=reports)

    def test_diagnosis_healthy_paused_stale_stalled_and_cap(self):
        inputs = self._healthy_inputs()
        issues, state, headline = admin_mcq._diagnose(**inputs)
        self.assertEqual(state, "ok")
        self.assertEqual([i["code"] for i in issues], ["healthy"])

        paused = self._healthy_inputs()
        paused["pipelines"][admin_mcq.catalog_ops.SCHEDULE_PIPELINE]["detail"]["refill_paused"] = "provider_unhealthy"
        issues, state, headline = admin_mcq._diagnose(**paused)
        self.assertEqual(state, "blocked")
        self.assertEqual(issues[0]["code"], "refill_paused")

        stale = self._healthy_inputs()
        stale["pipelines"][admin_mcq.catalog_ops.SCHEDULE_PIPELINE]["age_sec"] = 1200.0
        issues, state, headline = admin_mcq._diagnose(**stale)
        self.assertEqual(state, "blocked")
        self.assertIn("scheduler_stale", [i["code"] for i in issues])

        stalled = self._healthy_inputs()
        stalled["stats"]["stalled"] = 2
        issues, state, headline = admin_mcq._diagnose(**stalled)
        self.assertEqual(state, "attention")
        self.assertIn("stalled_tasks", [i["code"] for i in issues])

        capped = self._healthy_inputs()
        capped["coverage"].update({"below_target": 5, "cookable": 5, "pct": 50.0})
        capped["daily"].update({"created_today": 360, "active": 0})
        issues, state, headline = admin_mcq._diagnose(**capped)
        codes = [i["code"] for i in issues]
        self.assertIn("daily_cap", codes)
        self.assertNotIn("healthy", codes)

        off = self._healthy_inputs()
        off["config"]["supply_enabled"] = False
        issues, state, headline = admin_mcq._diagnose(**off)
        self.assertEqual(state, "blocked")
        self.assertIn("supply_off", [i["code"] for i in issues])

    def test_diagnosis_does_not_warn_during_normal_between_batch_gap(self):
        inputs = self._healthy_inputs()
        inputs["coverage"].update({"below_target": 45, "cookable": 45, "topics": 58, "pct": 41.7})
        inputs["topics"] = [{"title": "Eligible topic", "state": "pending"}]
        inputs["throughput"].update({"done_24h": 117, "failed_24h": 0, "saved_24h": 251})
        inputs["daily"].update({"active": 0, "created_today": 117})
        inputs["pipelines"][admin_mcq.catalog_ops.SCHEDULE_PIPELINE]["detail"] = {
            "submitted": 4, "refill_enqueued": 4, "refill_paused": "",
        }
        inputs["planner"] = {"last_enqueued": 4, "last_submitted": 4,
                             "next_tick_in_sec": 48.0, "tick_seconds": 120}
        issues, state, headline = admin_mcq._diagnose(**inputs)
        codes = [i["code"] for i in issues]
        self.assertEqual(state, "ok")
        self.assertIn("between_ticks", codes)
        self.assertIn("healthy", codes)
        self.assertNotIn("planner_stalled", codes)
        self.assertNotIn("planner_idle", codes)
        self.assertEqual(issues[0]["level"], "info")
        self.assertEqual(issues[-1]["level"], "ok")

        stalled_inputs = dict(inputs)
        stalled_inputs["pipelines"] = copy.deepcopy(inputs["pipelines"])
        stalled_inputs["pipelines"][admin_mcq.catalog_ops.SCHEDULE_PIPELINE]["detail"] = {
            "submitted": 0, "refill_enqueued": 0, "refill_paused": "",
        }
        stalled_inputs["planner"] = {"last_enqueued": 0, "last_submitted": 0,
                                     "next_tick_in_sec": 10.0, "tick_seconds": 120}
        issues2, state2, headline2 = admin_mcq._diagnose(**stalled_inputs)
        codes2 = [i["code"] for i in issues2]
        self.assertEqual(state2, "attention")
        self.assertIn("planner_stalled", codes2)
        self.assertNotIn("healthy", codes2)

        active_inputs = copy.deepcopy(inputs)
        active_inputs["daily"]["active"] = 4
        active_inputs["topics"] = [{"title": "Eligible topic", "state": "cooking"}]
        issues3, state3, headline3 = admin_mcq._diagnose(**active_inputs)
        codes3 = [i["code"] for i in issues3]
        self.assertEqual(state3, "ok")
        self.assertNotIn("between_ticks", codes3)
        self.assertNotIn("planner_stalled", codes3)
        self.assertIn("healthy", codes3)

    def test_diagnosis_reports_provider_failures_and_source_dead_ends(self):
        inputs = self._healthy_inputs()
        inputs["throughput"].update({"done_24h": 1, "failed_24h": 5, "saved_24h": 1})
        inputs["failures"] = [
            {"error_code": "pi_failed", "kind": "refill", "total": 5, "count_24h": 5,
             "sample_error": "provider timeout"},
            {"error_code": "no_sources", "kind": "refill", "total": 2, "count_24h": 2,
             "sample_error": "No active source material"},
        ]
        issues, state, headline = admin_mcq._diagnose(**inputs)
        codes = [i["code"] for i in issues]
        self.assertIn("refill_failures", codes)
        self.assertEqual(state, "attention")


class AdminRouteTests(unittest.TestCase):
    def setUp(self):
        self.tokens = tenant.activate("public", None)

    def tearDown(self):
        tenant.reset(self.tokens)
        os.environ.pop("ZIVO_OWNER_EMAILS", None)

    def test_public_owner_gets_page_assets_and_api(self):
        for path in ("/admin", "/admin/", "/admin/mcq", "/admin/mcq/"):
            h = FakeHandler(path)
            self.assertTrue(feature_admin.handle_get(h, path))
            code, raw = h.last()
            self.assertEqual(code, 200, path)
            self.assertIn(b"MCQ generation", raw)

        h = FakeHandler("/admin/assets/mcq-admin.css")
        self.assertTrue(feature_admin.handle_get(h, h.path))
        code, raw = h.last()
        self.assertEqual(code, 200)
        self.assertIn(b".adm-layout", raw)

        h = FakeHandler("/admin/assets/mcq-admin.js")
        self.assertTrue(feature_admin.handle_get(h, h.path))
        code, raw = h.last()
        self.assertEqual(code, 200)
        self.assertIn(b"/api/admin/mcq/status", raw)

        h = FakeHandler("/api/admin/mcq/status?recent=5&active=5")
        self.assertTrue(feature_admin.handle_get(h, "/api/admin/mcq/status"))
        code, body = h.last()
        self.assertEqual(code, 200)
        self.assertTrue(body.get("ok"))
        self.assertIn("progress", body)
        self.assertIn("config", body)

        h = FakeHandler("/api/admin/mcq/status?recent=oops")
        self.assertTrue(feature_admin.handle_get(h, "/api/admin/mcq/status"))
        code, body = h.last()
        self.assertEqual(code, 400)
        self.assertEqual(body.get("error_code"), "invalid_request")

        h = FakeHandler("/api/admin/mcq/tasks?status=failed&kind=refill&limit=5")
        self.assertTrue(feature_admin.handle_get(h, "/api/admin/mcq/tasks"))
        code, body = h.last()
        self.assertEqual(code, 200)
        self.assertTrue(body.get("ok"))
        self.assertLessEqual(body.get("count", 0), 5)

        h = FakeHandler("/api/admin/nope")
        self.assertTrue(feature_admin.handle_get(h, "/api/admin/nope"))
        code, body = h.last()
        self.assertEqual(code, 404)

        h = FakeHandler("/admin/nope")
        self.assertTrue(feature_admin.handle_get(h, "/admin/nope"))
        code, raw = h.last()
        self.assertEqual(code, 404)

    def test_non_owner_schema_and_guests_are_blocked(self):
        tenant.activate("u_deadbeef", None)
        h = FakeHandler("/admin/mcq")
        self.assertTrue(feature_admin.handle_get(h, "/admin/mcq"))
        code, raw = h.last()
        self.assertEqual(code, 403)
        self.assertIn(b"Owner access only", raw)

        h = FakeHandler("/api/admin/mcq/status")
        self.assertTrue(feature_admin.handle_get(h, "/api/admin/mcq/status"))
        code, body = h.last()
        self.assertEqual(code, 403)
        self.assertEqual(body.get("error_code"), "admin_only")

        h = FakeHandler("/admin/assets/mcq-admin.js")
        self.assertTrue(feature_admin.handle_get(h, "/admin/assets/mcq-admin.js"))
        code, body = h.last()
        self.assertEqual(code, 403)

    def test_google_auth_requires_owner_identity(self):
        import google_auth

        tenant.activate("public", None)
        with mock.patch.object(google_auth, "enabled", return_value=True):
            h = FakeHandler("/api/admin/mcq/status")
            self.assertTrue(feature_admin.handle_get(h, "/api/admin/mcq/status"))
            self.assertEqual(h.last()[0], 403)

            os.environ["ZIVO_OWNER_EMAILS"] = "owner@qa.test"
            owner = {"email": "owner@qa.test", "sub": "owner-sub"}
            tenant.activate("public", owner)
            h = FakeHandler("/api/admin/mcq/status")
            h._user = owner
            self.assertTrue(feature_admin.handle_get(h, "/api/admin/mcq/status"))
            self.assertEqual(h.last()[0], 200)

            other = {"email": "other@qa.test", "sub": "other-sub"}
            tenant.activate("public", other)
            h = FakeHandler("/api/admin/mcq/status")
            h._user = other
            self.assertTrue(feature_admin.handle_get(h, "/api/admin/mcq/status"))
            self.assertEqual(h.last()[0], 403)

    def test_unrelated_paths_are_not_claimed(self):
        for path in ("/", "/mcq/", "/api/mcq/jobs", "/api/prep/health", "/administrator"):
            h = FakeHandler(path)
            self.assertFalse(feature_admin.handle_get(h, path), path)
            self.assertEqual(h.sent, [], path)

    def test_admin_api_token_scope_rule(self):
        self.assertTrue(api_tokens.scope_allows("GET", "/api/admin/mcq/status", ["read"]))
        self.assertTrue(api_tokens.scope_allows("GET", "/api/admin/mcq/tasks", ["automation"]))
        self.assertFalse(api_tokens.scope_allows("GET", "/api/admin/mcq/status", ["chat"]))
        self.assertFalse(api_tokens.scope_allows("POST", "/api/admin/mcq/status", ["read", "write"]))

    def test_admin_files_follow_text_policy(self):
        for rel in ("admin_mcq.py", "feature_admin.py", "test_admin_mcq.py",
                    "web/admin/mcq.html", "web/admin/mcq-admin.css", "web/admin/mcq-admin.js"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertEqual(qa_text_policy.text_problems(text), [], rel)


if __name__ == "__main__":
    unittest.main(verbosity=2)
