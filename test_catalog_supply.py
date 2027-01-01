#!/usr/bin/env python3
"""Tests for the durable MCQ supply plane (source library, planner, ETA refill, publish)."""
from __future__ import annotations

import json
import os
import unittest
import uuid
from unittest import mock

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import catalog_ops  # noqa: E402
import catalog_seed  # noqa: E402
import catalog_supply  # noqa: E402
import eta_test_support  # noqa: E402
import history_db  # noqa: E402
import prep_service  # noqa: E402
import tenant  # noqa: E402
import tutor_harness  # noqa: E402

SOURCE_TEXT = (
    "Photosynthesis takes place in the chloroplasts of plant cells, where the green pigment chlorophyll "
    "absorbs light energy. The light-dependent reactions occur on the thylakoid membranes and split water "
    "molecules, releasing oxygen gas as a byproduct. These reactions produce ATP and NADPH, which carry "
    "energy to the Calvin cycle in the stroma. The Calvin cycle uses carbon dioxide to build glucose. "
    "Stomata on the leaf surface let carbon dioxide enter and oxygen leave the leaf. Photosynthesis stores "
    "light energy as chemical energy in glucose and releases oxygen for respiration."
)

VALID_ITEM = {
    "concept_id": "c1",
    "question": "Which molecules carry energy from the light-dependent reactions to the Calvin cycle?",
    "options": ["ATP and NADPH", "Glucose and oxygen", "Carbon dioxide and water", "Chlorophyll and stroma"],
    "answer": 0,
    "explanation": (
        "The light-dependent reactions produce ATP and NADPH, which carry energy to the Calvin cycle "
        "in the stroma. Glucose and oxygen are products of the light reactions and the Calvin cycle, "
        "not energy carriers. Carbon dioxide and water are inputs used to build glucose. Chlorophyll "
        "and stroma are structures and pigments, not energy carriers."
    ),
    "topic": "Photosynthesis",
    "difficulty": "medium",
    "question_format": "single_best",
    "cognitive_level": "conceptual",
    "source_quote": "These reactions produce ATP and NADPH, which carry energy to the Calvin cycle in the stroma.",
    "passage": (
        "Light-dependent reactions take place on the thylakoid membranes inside chloroplasts. "
        "They absorb light energy and split water, releasing oxygen. The reactions produce ATP and "
        "NADPH, which carry energy to the Calvin cycle in the stroma."
    ),
}


def _reply(item=None):
    data = {
        "concepts": [{"id": "c1", "label": "Light reactions of photosynthesis"}],
        "items": [dict(item or VALID_ITEM)],
    }
    return {"text": json.dumps(data), "usage": {"input_tokens": 120, "output_tokens": 80, "cost": {"total": 0.0002}}}


class CatalogSupplyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")
        cls._env_backup = {k: os.environ.get(k) for k in (
            "ZIVO_CATALOG_AGENT",
            "ZIVO_CATALOG_REFILL_TARGET",
            "ZIVO_CATALOG_REFILL_BATCH",
            "ZIVO_CATALOG_REFILL_PER_TICK",
            "ZIVO_CATALOG_REFILL_DAILY",
            "ZIVO_CATALOG_REFILL_MAX_ACTIVE",
            "ZIVO_CATALOG_REFILL_COOLDOWN_SEC",
            "ZIVO_CATALOG_REFILL_RETRY_SEC",
            "ZIVO_CATALOG_WORDS_PER_MCQ",
            "ZIVO_CATALOG_NEWS",
            "ZIVO_CATALOG_COVERAGE",
            "ZIVO_CATALOG_COVERAGE_ANGLES",
        )}
        tenant.activate("public", None)
        history_db.init_db()
        catalog_seed.ensure_catalog(force=True)
        eta_test_support.clear_eta_tables()
        cls.worker_stop, cls.worker_thread = eta_test_support.start_io_worker(clear_pending=False)

    @classmethod
    def tearDownClass(cls):
        try:
            eta_test_support.stop_io_worker(cls.worker_stop, cls.worker_thread)
        except Exception:
            pass
        try:
            eta_test_support.clear_eta_tables()
        except Exception:
            pass
        for key, val in (cls._env_backup or {}).items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val

    def setUp(self):
        tenant.activate("public", None)
        os.environ["ZIVO_CATALOG_AGENT"] = "0"
        os.environ["ZIVO_CATALOG_NEWS"] = "0"
        os.environ["ZIVO_CATALOG_REFILL_TARGET"] = "1"
        os.environ["ZIVO_CATALOG_REFILL_BATCH"] = "1"
        os.environ["ZIVO_CATALOG_REFILL_PER_TICK"] = "1"
        os.environ["ZIVO_CATALOG_REFILL_DAILY"] = "5000"
        os.environ["ZIVO_CATALOG_REFILL_MAX_ACTIVE"] = "5"
        os.environ["ZIVO_CATALOG_REFILL_COOLDOWN_SEC"] = "3600"
        os.environ["ZIVO_CATALOG_REFILL_RETRY_SEC"] = "2"
        os.environ["ZIVO_CATALOG_WORDS_PER_MCQ"] = "40"
        os.environ["ZIVO_CATALOG_COVERAGE"] = "0"
        os.environ["ZIVO_CATALOG_COVERAGE_ANGLES"] = "1"
        self.slug = "qa-supply-" + uuid.uuid4().hex[:10]
        self.topic_ids = []
        self.session_ids = []
        self._paused_docs = []
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                row = conn.execute(
                    "INSERT INTO catalog.topics (slug, title, subject_id, scope_summary, status, ord) "
                    "VALUES (%s, %s, (SELECT id FROM catalog.subjects WHERE slug = 'science' LIMIT 1), "
                    "'QA supply topic', 'active', 999) RETURNING id",
                    (self.slug, "QA Supply " + self.slug[-4:]),
                ).fetchone()
                self.topic_id = int(row["id"])
                self.topic_ids.append(self.topic_id)

    def tearDown(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                if self.session_ids:
                    conn.execute("DELETE FROM public.prep_session_items WHERE session_id = ANY(%s::uuid[])", (self.session_ids,))
                    conn.execute("DELETE FROM public.prep_item_history WHERE session_id = ANY(%s::uuid[])", (self.session_ids,))
                    conn.execute("DELETE FROM public.prep_sessions WHERE id = ANY(%s::uuid[])", (self.session_ids,))
                conn.execute(
                    "DELETE FROM catalog.agent_tasks WHERE kind = 'refill' AND ("
                    "((target->>'topic_id')::bigint = ANY(%s::bigint[])) OR dedupe_key = %s)",
                    (self.topic_ids or [0], "refill:topic:%d" % self.topic_id),
                )
                conn.execute("DELETE FROM catalog.items WHERE topic_id = ANY(%s::bigint[])", (self.topic_ids or [0],))
                conn.execute("DELETE FROM catalog.source_docs WHERE topic_id = ANY(%s::bigint[])", (self.topic_ids or [0],))
                if self._paused_docs:
                    conn.execute(
                        "UPDATE catalog.source_docs SET active = TRUE WHERE id = ANY(%s::bigint[])",
                        (self._paused_docs,),
                    )
                conn.execute("DELETE FROM catalog.topics WHERE id = ANY(%s::bigint[])", (self.topic_ids or [0],))
        for key, val in self._env_backup.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val

    def _add_source(self, text=SOURCE_TEXT):
        checksum = catalog_seed.source_checksum(text)
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "INSERT INTO catalog.source_docs (slug, topic_id, title, text, source_label, license, checksum, active) "
                    "VALUES (%s, %s, 'QA Photosynthesis Notes', %s, 'QA source', 'test', %s, TRUE)",
                    (self.slug + "-doc", self.topic_id, text, checksum),
                )

    def _isolate_sources(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                rows = conn.execute(
                    "UPDATE catalog.source_docs SET active = FALSE WHERE active AND topic_id <> %s RETURNING id",
                    (self.topic_id,),
                ).fetchall()
        self._paused_docs = [int(r["id"]) for r in rows]

    def _task(self, task_id):
        with history_db._raw_connect("public") as conn:
            row = conn.execute("SELECT * FROM catalog.agent_tasks WHERE id = %s", (task_id,)).fetchone()
            return dict(row) if row else None

    def test_sources_are_seeded_for_catalog_topics(self):
        with history_db._raw_connect("public") as conn:
            rows = conn.execute(
                "SELECT t.slug, count(d.id)::int AS n FROM catalog.topics t "
                "JOIN catalog.source_docs d ON d.topic_id = t.id AND d.active "
                "WHERE t.slug = ANY(%s::text[]) GROUP BY t.slug",
                (["fundamental-rights", "photosynthesis", "sql-queries", "time-complexity"],),
            ).fetchall()
        got = {str(r["slug"]): int(r["n"]) for r in rows}
        for slug in ("fundamental-rights", "photosynthesis", "sql-queries", "time-complexity"):
            self.assertGreaterEqual(got.get(slug, 0), 1, slug)

    def test_planner_dispatch_worker_authors_and_publishes_grounded_item(self):
        self._add_source()
        self._isolate_sources()
        os.environ["ZIVO_CATALOG_AGENT"] = "1"
        with mock.patch.object(tutor_harness, "pi_mcq_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_chunk", return_value=_reply()) as call:
            tick = catalog_ops.ops_tick()
            self.assertGreaterEqual(int(tick["refill_enqueued"]), 1, tick)
            with history_db._raw_connect("public") as conn:
                task = conn.execute(
                    "SELECT * FROM catalog.agent_tasks WHERE kind = 'refill' AND dedupe_key = %s "
                    "ORDER BY id DESC LIMIT 1",
                    ("refill:topic:%d" % self.topic_id,),
                ).fetchone()
                self.assertIsNotNone(task, tick)
                task_id = int(task["id"])
                job = conn.execute(
                    "SELECT id FROM public.eta_jobs WHERE dedupe_key = %s ORDER BY created_at DESC LIMIT 1",
                    ("catalog_task:%d" % task_id,),
                ).fetchone()
                self.assertIsNotNone(job, tick)
            done = eta_test_support.wait_job(str(job["id"]), timeout=15.0)
            self.assertEqual(done.status.value, "succeeded", getattr(done, "error", ""))
            self.assertEqual(call.call_count, 1)
        task = self._task(task_id)
        self.assertEqual(task["status"], "done", task.get("last_error"))
        result = task["result"] if isinstance(task["result"], dict) else {}
        self.assertEqual(int(result.get("saved") or 0), 1, result)
        with history_db._raw_connect("public") as conn:
            row = conn.execute(
                "SELECT * FROM catalog.items WHERE topic_id = %s ORDER BY id DESC LIMIT 1", (self.topic_id,),
            ).fetchone()
        self.assertIsNotNone(row)
        row = dict(row)
        self.assertEqual(row["status"], "approved")
        self.assertEqual(row["format"], "single_best")
        self.assertEqual(row["stem"], VALID_ITEM["question"])
        self.assertEqual(len(row["options"]), 4)
        self.assertEqual(row["options"][int(row["answer"])], "ATP and NADPH")
        self.assertEqual(row["explanation"]["core"], VALID_ITEM["explanation"])
        self.assertEqual(len(row["explanation"]["option_notes"]), 4)
        self.assertEqual((row.get("payload") or {}).get("passage"), VALID_ITEM["passage"])
        self.assertTrue(row["explanation"]["takeaway"])
        ref = row["source_ref"]
        self.assertEqual(int(ref["source_doc_id"]), int(result["source_doc_id"]))
        self.assertEqual(ref["chunk_id"], result["chunk_id"])
        self.assertIn("atp and nadph", ref["quote"].lower())
        # The published item is immediately playable by the Prep desk.
        os.environ["ZIVO_CATALOG_AGENT"] = "0"
        started = prep_service.start_session({"kind": "topic", "topic_id": self.topic_id}, 1)
        self.session_ids.append(started["session"]["id"])
        self.assertFalse(started["exhausted"])
        self.assertEqual(started["questions"][0]["item_id"], int(row["id"]))
        self.assertEqual(started["questions"][0]["stem"], VALID_ITEM["question"])
        # Re-running the completed task is idempotent and makes no additional LLM call.
        with mock.patch.object(tutor_harness, "pi_mcq_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_chunk", return_value=_reply()) as call2:
            again = catalog_supply.handle_refill_task({"task_id": task_id})
        self.assertEqual(call2.call_count, 0)
        self.assertEqual(int(again.get("saved") or 0), 1)

    def test_missing_source_fails_task_without_llm_call(self):
        task = catalog_ops.enqueue_task(
            kind="refill",
            target={"scope": {"kind": "topic", "topic_id": self.topic_id}, "requested": 1},
            priority=90,
            dedupe_key="refill:topic:%d" % self.topic_id,
        )
        task_id = int(task["id"])
        with mock.patch.object(tutor_harness, "pi_mcq_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_chunk", return_value=_reply()) as call:
            with self.assertRaises(catalog_supply.SupplyTerminalError):
                catalog_supply.handle_refill_task({"task_id": task_id})
        self.assertEqual(call.call_count, 0)
        row = self._task(task_id)
        self.assertEqual(row["status"], "failed")
        self.assertEqual(int(row["attempts"]), 1)
        self.assertIn("No active source material", row["last_error"])

    def test_handler_failure_requeues_with_backoff_then_fails_at_max_attempts(self):
        self._add_source()
        task = catalog_ops.enqueue_task(
            kind="refill",
            target={"scope": {"kind": "topic", "topic_id": self.topic_id}, "requested": 1},
            priority=90,
            dedupe_key="refill:topic:%d" % self.topic_id,
        )
        task_id = int(task["id"])
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute("UPDATE catalog.agent_tasks SET max_attempts = 2 WHERE id = %s", (task_id,))
        with mock.patch.object(tutor_harness, "pi_mcq_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_chunk", side_effect=RuntimeError("pi exploded")):
            with self.assertRaises(Exception):
                catalog_supply.handle_refill_task({"task_id": task_id})
            row = self._task(task_id)
            self.assertEqual(row["status"], "queued")
            self.assertEqual(int(row["attempts"]), 1)
            self.assertIn("pi exploded", row["last_error"])
            with history_db._raw_connect("public") as conn:
                age = conn.execute(
                    "SELECT EXTRACT(EPOCH FROM (available_at - now())) AS sec FROM catalog.agent_tasks WHERE id = %s",
                    (task_id,),
                ).fetchone()["sec"]
            self.assertGreater(float(age or 0), 0.0)
            with self.assertRaises(Exception):
                catalog_supply.handle_refill_task({"task_id": task_id})
        row = self._task(task_id)
        self.assertEqual(row["status"], "failed")
        self.assertEqual(int(row["attempts"]), 2)
        self.assertIn("pi exploded", row["last_error"])

    def test_invalid_writer_reply_is_retryable_and_never_published(self):
        self._add_source()
        task = catalog_ops.enqueue_task(
            kind="refill",
            target={"scope": {"kind": "topic", "topic_id": self.topic_id}, "requested": 1},
            priority=90,
            dedupe_key="refill:topic:%d" % self.topic_id,
        )
        task_id = int(task["id"])
        with mock.patch.object(tutor_harness, "pi_mcq_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_chunk", return_value={"text": "not json"}):
            with self.assertRaises(catalog_supply.SupplyError):
                catalog_supply.handle_refill_task({"task_id": task_id})
        row = self._task(task_id)
        self.assertEqual(row["status"], "queued")
        with history_db._raw_connect("public") as conn:
            n = conn.execute("SELECT count(*) AS c FROM catalog.items WHERE topic_id = %s", (self.topic_id,)).fetchone()["c"]
        self.assertEqual(int(n), 0)

    def test_planner_waits_for_new_source_after_zero_item_run(self):
        self._add_source()
        self._isolate_sources()
        os.environ["ZIVO_CATALOG_AGENT"] = "1"
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "INSERT INTO catalog.agent_tasks (kind, target, priority, status, dedupe_key, result, "
                    "max_attempts, updated_at) VALUES ('refill', %s, 40, 'done', %s, %s, 3, now())",
                    (
                        json.dumps({"scope": {"kind": "topic", "topic_id": self.topic_id}}),
                        "refill:topic:%d" % self.topic_id,
                        json.dumps({"ok": True, "saved": 0, "reason": "no_new_items"}),
                    ),
                )
                out = catalog_supply.plan_refills(conn)
        self.assertEqual(int(out["created"]), 0, out)
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.source_docs SET updated_at = now() + interval '1 second' "
                    "WHERE topic_id = %s", (self.topic_id,),
                )
                out2 = catalog_supply.plan_refills(conn)
        self.assertGreaterEqual(int(out2["created"]), 1, out2)
        self.assertIn(self.topic_id, out2["topics"])

    def test_reconcile_requeues_abandoned_task_then_deadletters_at_max_attempts(self):
        task = catalog_ops.enqueue_task(
            kind="refill",
            target={"scope": {"kind": "topic", "topic_id": self.topic_id}, "requested": 1},
            priority=90,
            dedupe_key="refill:topic:%d" % self.topic_id,
        )
        task_id = int(task["id"])
        job_id = str(uuid.uuid4())
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'running', attempts = 1, max_attempts = 2, "
                    "updated_at = now() - interval '2 minutes' WHERE id = %s",
                    (task_id,),
                )
                conn.execute(
                    "INSERT INTO public.eta_jobs (id, name, status, workload, priority, schema_name, "
                    "dedupe_key, payload, error, max_attempts) VALUES (%s, %s, 'failed', 'io', 'MEDIUM', "
                    "'public', %s, '{}'::jsonb, 'worker crashed', 1)",
                    (job_id, catalog_supply.NODE_REFILL, "catalog_task:%d" % task_id),
                )
                recovered = catalog_ops._reconcile_stale_tasks(conn)
                row = conn.execute("SELECT status, last_error, available_at > now() AS delayed FROM catalog.agent_tasks WHERE id = %s", (task_id,)).fetchone()
                self.assertEqual(recovered, 1)
                self.assertEqual(row["status"], "queued")
                self.assertIn("worker crashed", row["last_error"])
                self.assertTrue(row["delayed"])
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'running', attempts = 2, "
                    "updated_at = now() - interval '2 minutes' WHERE id = %s",
                    (task_id,),
                )
                recovered2 = catalog_ops._reconcile_stale_tasks(conn)
                row2 = conn.execute("SELECT status, result FROM catalog.agent_tasks WHERE id = %s", (task_id,)).fetchone()
                self.assertEqual(recovered2, 1)
                self.assertEqual(row2["status"], "failed")
                self.assertEqual((row2["result"] or {}).get("error_code"), "abandoned")
                conn.execute("DELETE FROM public.eta_jobs WHERE id = %s", (job_id,))

    def test_publish_rechecks_near_duplicates_under_topic_lock(self):
        self._add_source()
        with history_db._raw_connect("public") as conn:
            trow = conn.execute("SELECT id, slug, title, subject_id FROM catalog.topics WHERE id = %s", (self.topic_id,)).fetchone()
            topic = dict(trow)
            doc = {"id": 1, "slug": "qa-doc", "title": "QA Doc", "source_label": "QA source", "license": "test"}
            chunk = {"chunk_id": "qa-chunk"}
            profile = catalog_supply._catalog_profile(topic)
            first = dict(VALID_ITEM)
            with conn.transaction():
                ids1, dup1 = catalog_supply._publish_items(
                    conn, topic=topic, doc=doc, chunk=chunk, items=[first], profile=profile,
                )
            self.assertEqual(len(ids1), 1)
            self.assertEqual(dup1, 0)
            # A concurrent writer rewords the same question with the same options.
            reworded = dict(first)
            reworded["question"] = "Where do the light-dependent reactions of photosynthesis take place in a plant?"
            unique = dict(first)
            unique["question"] = "Which green pigment absorbs light energy inside chloroplasts?"
            unique["options"] = ["Chlorophyll", "Stomata", "Stroma", "Water"]
            unique["answer"] = 0
            unique["explanation"] = (
                "Chlorophyll absorbs light energy inside chloroplasts, while stomata are leaf pores, "
                "the stroma is the fluid around the thylakoids and water is a reactant in photosynthesis."
            )
            unique["source_quote"] = "Photosynthesis takes place in the chloroplasts of plant cells, where the green pigment chlorophyll absorbs light energy."
            with conn.transaction():
                ids2, dup2 = catalog_supply._publish_items(
                    conn, topic=topic, doc=doc, chunk=chunk, items=[reworded, unique], profile=profile,
                )
            self.assertEqual(len(ids2), 1)
            self.assertEqual(dup2, 1)
            n = conn.execute("SELECT count(*) AS c FROM catalog.items WHERE topic_id = %s", (self.topic_id,)).fetchone()["c"]
            self.assertEqual(int(n), 2)

    def test_publish_multi_select_and_numeric_entry_items(self):
        self._add_source()
        with history_db._raw_connect("public") as conn:
            topic = dict(conn.execute(
                "SELECT id, slug, title, subject_id FROM catalog.topics WHERE id = %s", (self.topic_id,),
            ).fetchone())
            doc = {"id": 1, "slug": "qa-doc", "title": "QA Doc", "source_label": "QA source", "license": "test"}
            chunk = {"chunk_id": "qa-chunk"}
            profile = catalog_supply._catalog_profile(topic, profile_id="gate", exam_slug="gate")
            multi = {
                "question": "Which molecules are produced by the light-dependent reactions?",
                "options": ["ATP", "NADPH", "Glucose", "Oxygen"],
                "answer": [0, 1, 3],
                "explanation": (
                    "ATP, NADPH and oxygen are produced by the light-dependent reactions, while glucose is "
                    "incorrect because it is built later in the Calvin cycle from carbon dioxide."
                ),
                "topic": "Photosynthesis",
                "difficulty": "medium",
                "question_format": "multi_select",
                "cognitive_level": "conceptual",
                "source_quote": "These reactions produce ATP and NADPH, which carry energy to the Calvin cycle in the stroma.",
                "passage": VALID_ITEM["passage"],
            }
            numeric = {
                "question": "The balanced equation uses 6 carbon dioxide molecules and 6 water molecules. How many oxygen molecules are produced?",
                "options": [],
                "answer": 6,
                "explanation": (
                    "The balanced equation produces 6 oxygen molecules together with one glucose molecule, so "
                    "6 is the correct numeric answer and other counts do not balance the printed equation."
                ),
                "topic": "Photosynthesis",
                "difficulty": "medium",
                "question_format": "numerical_entry",
                "cognitive_level": "conceptual",
                "source_quote": "The overall balanced equation for photosynthesis is six carbon dioxide plus six water molecules producing one glucose molecule and six oxygen molecules using light energy captured by chlorophyll.",
                "passage": VALID_ITEM["passage"],
            }
            with conn.transaction():
                ids, dup = catalog_supply._publish_items(
                    conn, topic=topic, doc=doc, chunk=chunk, items=[multi, numeric], profile=profile,
                )
            self.assertEqual(len(ids), 2, (ids, dup))
            rows = {str(r["format"]): dict(r) for r in conn.execute(
                "SELECT format, options, answer, explanation FROM catalog.items WHERE id = ANY(%s::bigint[])",
                (ids,),
            ).fetchall()}
            self.assertEqual(rows["multi_select"]["answer"], [0, 1, 3])
            self.assertEqual(len(rows["multi_select"]["options"]), 4)
            self.assertEqual(rows["multi_select"]["explanation"]["option_notes"][0][:7], "Correct")
            self.assertEqual(rows["numerical_entry"]["options"], [])
            self.assertEqual(rows["numerical_entry"]["answer"], {"value": 6.0, "tolerance": 0.0})
            self.assertEqual(rows["numerical_entry"]["explanation"]["option_notes"], [])
            self.assertIn("Correct", rows["multi_select"]["explanation"]["option_notes"][1])

    def test_handler_skips_reentrant_call_while_task_is_running(self):
        self._add_source()
        task = catalog_ops.enqueue_task(
            kind="refill",
            target={"scope": {"kind": "topic", "topic_id": self.topic_id}, "requested": 1},
            priority=90,
            dedupe_key="refill:topic:%d" % self.topic_id,
        )
        task_id = int(task["id"])
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'running', attempts = 1, updated_at = now() WHERE id = %s",
                    (task_id,),
                )
        with mock.patch.object(tutor_harness, "pi_mcq_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_chunk", return_value=_reply()) as call:
            out = catalog_supply.handle_refill_task({"task_id": task_id})
        self.assertTrue(out.get("skipped"))
        self.assertTrue(out.get("already_running"))
        self.assertEqual(call.call_count, 0)
        row = self._task(task_id)
        self.assertEqual(row["status"], "running")
        self.assertEqual(int(row["attempts"]), 1)

    def test_planner_circuit_breaker_pauses_after_recent_failures(self):
        self._add_source()
        os.environ["ZIVO_CATALOG_AGENT"] = "1"
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                for i in range(5):
                    conn.execute(
                        "INSERT INTO catalog.agent_tasks (kind, target, priority, status, result, last_error, "
                        "max_attempts, updated_at) VALUES ('refill', %s, 40, 'failed', %s, 'pi exploded', 3, now())",
                        (
                            json.dumps({"scope": {"kind": "topic", "topic_id": self.topic_id},
                                        "topic_id": self.topic_id}),
                            json.dumps({"ok": False, "error": "pi exploded", "error_code": "supply_failed"}),
                        ),
                    )
                out = catalog_supply.plan_refills(conn)
        self.assertEqual(int(out["created"]), 0)
        self.assertEqual(out.get("paused"), "provider_unhealthy")
        self.assertGreaterEqual(int(out.get("recent_failures") or 0), 5)
        tick = catalog_ops.ops_tick()
        self.assertEqual(tick.get("refill_paused"), "provider_unhealthy")
        self.assertEqual(int(tick.get("refill_enqueued") or 0), 0)
        health = catalog_ops.catalog_health()
        self.assertEqual(health.get("status"), "degraded")
        self.assertEqual(health.get("refill_paused"), "provider_unhealthy")
        catalog_ops.set_heartbeat(catalog_ops.SCHEDULE_PIPELINE, {"refill_paused": ""})

    def test_planner_breaker_recovers_after_successful_saved_refill(self):
        self._add_source()
        self._isolate_sources()
        os.environ["ZIVO_CATALOG_AGENT"] = "1"
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                for i in range(5):
                    conn.execute(
                        "INSERT INTO catalog.agent_tasks (kind, target, priority, status, result, last_error, "
                        "max_attempts, updated_at) VALUES ('refill', %s, 40, 'failed', %s, 'pi auth failed', 3, "
                        "now() - interval '30 seconds')",
                        (
                            json.dumps({"scope": {"kind": "topic", "topic_id": self.topic_id},
                                        "topic_id": self.topic_id}),
                            json.dumps({"ok": False, "error": "pi auth failed", "error_code": "writer_failed"}),
                        ),
                    )
                # A zero-saved run does not prove the provider is healthy.
                conn.execute(
                    "INSERT INTO catalog.agent_tasks (kind, target, priority, status, dedupe_key, result, "
                    "max_attempts, updated_at) VALUES ('refill', %s, 40, 'done', %s, %s, 3, now())",
                    (
                        json.dumps({"scope": {"kind": "topic", "topic_id": self.topic_id}}),
                        "refill:topic:%d" % self.topic_id,
                        json.dumps({"ok": True, "saved": 0, "reason": "duplicate"}),
                    ),
                )
                still_paused = catalog_supply.plan_refills(conn)
        self.assertEqual(still_paused.get("paused"), "provider_unhealthy", still_paused)
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "INSERT INTO catalog.agent_tasks (kind, target, priority, status, dedupe_key, result, "
                    "last_error, max_attempts, updated_at) VALUES ('refill', %s, 40, 'done', %s, %s, '', 3, now())",
                    (
                        json.dumps({"scope": {"kind": "topic", "topic_id": self.topic_id}}),
                        "refill:topic:%d" % self.topic_id,
                        json.dumps({"ok": True, "saved": 3, "topic_id": self.topic_id}),
                    ),
                )
                recovered = catalog_supply.plan_refills(conn)
        self.assertNotEqual(recovered.get("paused"), "provider_unhealthy", recovered)
        self.assertGreaterEqual(int(recovered.get("created") or 0), 1, recovered)

    def test_planner_breaker_ignores_source_data_failures(self):
        self._add_source()
        self._isolate_sources()
        os.environ["ZIVO_CATALOG_AGENT"] = "1"
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                for i in range(5):
                    conn.execute(
                        "INSERT INTO catalog.agent_tasks (kind, target, priority, status, result, last_error, "
                        "max_attempts, updated_at) VALUES ('refill', %s, 40, 'failed', %s, 'source short', 3, now())",
                        (
                            json.dumps({"scope": {"kind": "topic", "topic_id": self.topic_id},
                                        "topic_id": self.topic_id}),
                            json.dumps({"ok": False, "error": "source short", "error_code": "source_too_short"}),
                        ),
                    )
                out = catalog_supply.plan_refills(conn)
        self.assertNotEqual(out.get("paused"), "provider_unhealthy", out)
        self.assertGreaterEqual(int(out.get("created") or 0), 1, out)

    def test_reconcile_ignores_skipped_duplicate_job_for_owner_task(self):
        task = catalog_ops.enqueue_task(
            kind="refill",
            target={"scope": {"kind": "topic", "topic_id": self.topic_id}, "requested": 1},
            priority=90,
            dedupe_key="refill:topic:%d" % self.topic_id,
        )
        task_id = int(task["id"])
        job_id = str(uuid.uuid4())
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'running', attempts = 1, "
                    "updated_at = now() - interval '2 minutes' WHERE id = %s",
                    (task_id,),
                )
                conn.execute(
                    "INSERT INTO public.eta_jobs (id, name, status, workload, priority, schema_name, "
                    "dedupe_key, payload, result, max_attempts) VALUES (%s, %s, 'succeeded', 'io', "
                    "'MEDIUM', 'public', %s, '{}'::jsonb, %s, 1)",
                    (
                        job_id, catalog_supply.NODE_REFILL, "catalog_task:%d" % task_id,
                        json.dumps({"ok": True, "task_id": task_id, "status": "running", "skipped": True}),
                    ),
                )
                recovered = catalog_ops._reconcile_stale_tasks(conn)
        try:
            row = self._task(task_id)
            self.assertEqual(recovered, 0)
            self.assertEqual(row["status"], "running")
        finally:
            with history_db._raw_connect("public") as conn:
                with conn.transaction():
                    conn.execute("DELETE FROM public.eta_jobs WHERE id = %s", (job_id,))

    def test_health_reports_stalled_catalog_tasks_as_degraded(self):
        task = catalog_ops.enqueue_task(
            kind="refill",
            target={"scope": {"kind": "topic", "topic_id": self.topic_id}, "requested": 1},
            priority=90,
            dedupe_key="refill:topic:%d" % self.topic_id,
        )
        task_id = int(task["id"])
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'running', updated_at = now() - interval '20 minutes' "
                    "WHERE id = %s", (task_id,),
                )
                conn.execute(
                    "INSERT INTO catalog.pipeline_heartbeats (pipeline, last_ok_at, detail) "
                    "VALUES (%s, now(), '{}'::jsonb) ON CONFLICT (pipeline) DO UPDATE SET last_ok_at = now()",
                    (catalog_ops.SCHEDULE_PIPELINE,),
                )
        health = catalog_ops.catalog_health()
        self.assertEqual(health["status"], "degraded")
        self.assertGreaterEqual(int(health["stalled_tasks"]), 1)
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute("DELETE FROM catalog.agent_tasks WHERE id = %s", (task_id,))


if __name__ == "__main__":
    unittest.main()
