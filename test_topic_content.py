#!/usr/bin/env python3
"""Tests for topic study content: generation, refill order, Prep and public pages."""
from __future__ import annotations

import json
import os
import unittest
import uuid
from unittest import mock

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import catalog_content  # noqa: E402
import catalog_ops  # noqa: E402
import catalog_seed  # noqa: E402
import catalog_supply  # noqa: E402
import history_db  # noqa: E402
import mcq_explainers  # noqa: E402
import prep_service  # noqa: E402
import tenant  # noqa: E402
import tutor_harness  # noqa: E402

SOURCE_TEXT = (
    "Photosynthesis takes place in the chloroplasts of plant cells, where the green pigment chlorophyll "
    "absorbs light energy. The light-dependent reactions occur on the thylakoid membranes and split water "
    "molecules, releasing oxygen gas as a byproduct. These reactions produce ATP and NADPH, which carry "
    "energy to the Calvin cycle in the stroma. The Calvin cycle uses carbon dioxide to build glucose. "
    "Stomata on the leaf surface let carbon dioxide enter and oxygen leave the leaf."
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

STUDY_CONTENT = {
    "title": "Photosynthesis: Energy Capture and Sugar Making",
    "summary": (
        "Photosynthesis converts light energy into chemical energy stored in glucose. It happens in "
        "chloroplasts through light-dependent reactions on thylakoid membranes and the Calvin cycle in the stroma."
    ),
    "sections": [
        {
            "heading": "Light-dependent reactions",
            "body": (
                "Chlorophyll absorbs light energy inside chloroplasts. The light-dependent reactions take "
                "place on thylakoid membranes, split water molecules and release oxygen as a byproduct. "
                "They produce ATP and NADPH for the next stage."
            ),
        },
        {
            "heading": "Calvin cycle and gas exchange",
            "body": (
                "The Calvin cycle occurs in the stroma and uses carbon dioxide to build glucose. Stomata on "
                "the leaf surface let carbon dioxide enter and oxygen leave the leaf. ATP and NADPH from the "
                "light reactions power this stage."
            ),
        },
    ],
    "key_terms": [
        {"term": "Chloroplast", "definition": "The organelle where photosynthesis takes place."},
        {"term": "Thylakoid", "definition": "The membrane where the light-dependent reactions occur."},
        {"term": "Stroma", "definition": "The fluid space where the Calvin cycle builds glucose."},
    ],
    "exam_points": [
        "The light-dependent reactions occur on thylakoid membranes and release oxygen.",
        "ATP and NADPH carry energy to the Calvin cycle in the stroma.",
        "Stomata let carbon dioxide enter the leaf and oxygen leave.",
    ],
}


def _content_reply(data=None):
    return {
        "text": json.dumps(data if data is not None else STUDY_CONTENT),
        "usage": {"input_tokens": 100, "output_tokens": 80, "cost": {"total": 0.0001}},
    }


def _reply(item=None):
    data = {
        "concepts": [{"id": "c1", "label": "Light reactions of photosynthesis"}],
        "items": [dict(item or VALID_ITEM)],
    }
    return {"text": json.dumps(data), "usage": {"input_tokens": 120, "output_tokens": 80, "cost": {"total": 0.0002}}}


ENV_KEYS = (
    "ZIVO_CATALOG_AGENT", "ZIVO_CATALOG_NEWS", "ZIVO_CATALOG_REFILL_TARGET",
    "ZIVO_CATALOG_REFILL_BATCH", "ZIVO_CATALOG_REFILL_PER_TICK", "ZIVO_CATALOG_REFILL_DAILY",
    "ZIVO_CATALOG_REFILL_MAX_ACTIVE", "ZIVO_CATALOG_REFILL_COOLDOWN_SEC",
    "ZIVO_CATALOG_REFILL_RETRY_SEC", "ZIVO_CATALOG_WORDS_PER_MCQ", "ZIVO_CATALOG_COVERAGE",
    "ZIVO_CATALOG_COVERAGE_ANGLES", "ZIVO_CATALOG_REVIEW", "ZIVO_CATALOG_VERIFY",
    "ZIVO_CATALOG_CONTENT", "ZIVO_CATALOG_CONTENT_PER_TICK", "ZIVO_CATALOG_CONTENT_MAX_ACTIVE",
    "ZIVO_CATALOG_CONTENT_TIMEOUT", "ZIVO_CATALOG_CONTENT_BREAKER_FAILS",
    "ZIVO_CATALOG_CONTENT_BREAKER_WINDOW_SEC", "ZIVO_CATALOG_CONTENT_COOLDOWN_SEC",
    "ZIVO_CATALOG_WEB_RESEARCH",
)


class TopicContentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")
        cls._env_backup = {k: os.environ.get(k) for k in ENV_KEYS}
        tenant.activate("public", None)
        history_db.init_db()
        catalog_seed.ensure_catalog(force=True)

    @classmethod
    def tearDownClass(cls):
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
        os.environ["ZIVO_CATALOG_REVIEW"] = "0"
        os.environ["ZIVO_CATALOG_VERIFY"] = "0"
        os.environ["ZIVO_CATALOG_CONTENT"] = "0"
        os.environ["ZIVO_CATALOG_CONTENT_PER_TICK"] = "2"
        os.environ["ZIVO_CATALOG_CONTENT_MAX_ACTIVE"] = "4"
        os.environ["ZIVO_CATALOG_CONTENT_TIMEOUT"] = "30"
        os.environ["ZIVO_CATALOG_CONTENT_BREAKER_FAILS"] = "5"
        os.environ["ZIVO_CATALOG_CONTENT_BREAKER_WINDOW_SEC"] = "900"
        os.environ["ZIVO_CATALOG_CONTENT_COOLDOWN_SEC"] = "3600"
        os.environ["ZIVO_CATALOG_WEB_RESEARCH"] = "0"
        self.slug = "qa-content-" + uuid.uuid4().hex[:10]
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                row = conn.execute(
                    "INSERT INTO catalog.topics (slug, title, subject_id, scope_summary, status, ord) "
                    "VALUES (%s, %s, (SELECT id FROM catalog.subjects WHERE slug = 'science' LIMIT 1), "
                    "'QA content topic', 'active', 999) RETURNING id",
                    (self.slug, "QA Content " + self.slug[-4:]),
                ).fetchone()
                self.topic_id = int(row["id"])
        self.session_ids = []

    def tearDown(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                if self.session_ids:
                    conn.execute(
                        "DELETE FROM public.prep_session_items WHERE session_id = ANY(%s::uuid[])",
                        (self.session_ids,),
                    )
                    conn.execute(
                        "DELETE FROM public.prep_item_history WHERE session_id = ANY(%s::uuid[])",
                        (self.session_ids,),
                    )
                    conn.execute(
                        "DELETE FROM catalog.item_events WHERE session_ref = ANY(%s::uuid[])",
                        (self.session_ids,),
                    )
                    conn.execute(
                        "DELETE FROM public.prep_sessions WHERE id = ANY(%s::uuid[])",
                        (self.session_ids,),
                    )
                conn.execute(
                    "DELETE FROM catalog.agent_tasks WHERE kind IN ('refill', 'topic_content') AND ("
                    "(target->>'topic_id')::bigint = %s "
                    "OR (target->'scope'->>'topic_id')::bigint = %s)",
                    (self.topic_id, self.topic_id),
                )
                conn.execute("DELETE FROM catalog.items WHERE topic_id = %s", (self.topic_id,))
                conn.execute("DELETE FROM catalog.topic_content WHERE topic_id = %s", (self.topic_id,))
                conn.execute("DELETE FROM catalog.source_docs WHERE topic_id = %s", (self.topic_id,))
                conn.execute("DELETE FROM catalog.topics WHERE id = %s", (self.topic_id,))
        for key in ENV_KEYS:
            val = self._env_backup.get(key)
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val

    def _add_source(self, text=SOURCE_TEXT):
        checksum = catalog_seed.source_checksum(text)
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                row = conn.execute(
                    "INSERT INTO catalog.source_docs (slug, topic_id, title, text, source_label, license, "
                    "checksum, active, source_url) VALUES (%s, %s, 'QA Content Notes', %s, 'QA source', "
                    "'test', %s, TRUE, 'https://en.wikipedia.org/wiki/Photosynthesis') RETURNING id",
                    (self.slug + "-doc", self.topic_id, text, checksum),
                ).fetchone()
                catalog_supply.sync_topic_points(conn, self.topic_id)
        return int(row["id"])

    def _enqueue_refill(self):
        task = catalog_ops.enqueue_task(
            kind="refill",
            target={"scope": {"kind": "topic", "topic_id": self.topic_id}, "requested": 1},
            priority=90,
            dedupe_key="refill:topic:%d" % self.topic_id,
        )
        return int(task["id"])

    # ── pure validation ───────────────────────────────────────────────────

    def test_normalize_content_validates_and_cleans(self):
        topic = {"id": 1, "slug": "demo", "title": "Demo Topic", "scope_summary": "Demo"}
        out = catalog_content.normalize_content(json.dumps(STUDY_CONTENT), topic)
        self.assertEqual(out["title"], STUDY_CONTENT["title"])
        self.assertEqual(len(out["sections"]), 2)
        self.assertEqual(len(out["key_terms"]), 3)
        self.assertEqual(len(out["exam_points"]), 3)
        with self.assertRaises(catalog_content.ContentError):
            catalog_content.normalize_content("not json", topic)
        thin = {"title": "T", "summary": "short", "sections": [{"heading": "H", "body": "tiny"}]}
        with self.assertRaises(catalog_content.ContentError):
            catalog_content.normalize_content(json.dumps(thin), topic)
        # Source references are stripped or rejected, never stored as learner copy.
        dirty = json.loads(json.dumps(STUDY_CONTENT))
        dirty["summary"] = "According to the source passage, " + dirty["summary"]
        out2 = catalog_content.normalize_content(json.dumps(dirty), topic)
        self.assertNotIn("source passage", out2["summary"].lower())

    # ── content generation and storage ────────────────────────────────────

    def test_ensure_topic_content_creates_and_caches_by_checksum(self):
        self._add_source()
        os.environ["ZIVO_CATALOG_CONTENT"] = "1"
        topic = {"id": self.topic_id, "slug": self.slug, "title": "QA Content Topic",
                 "scope_summary": "QA content topic"}
        with mock.patch.object(tutor_harness, "pi_catalog_content_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_catalog_content", return_value=_content_reply()) as call:
            first = catalog_content.ensure_topic_content(topic)
            second = catalog_content.ensure_topic_content(topic)
        self.assertEqual(first.get("status"), "created")
        self.assertEqual(second.get("status"), "unchanged")
        self.assertEqual(call.call_count, 1)
        self.assertEqual(first["content"]["title"], STUDY_CONTENT["title"])
        with history_db._raw_connect("public") as conn:
            row = conn.execute(
                "SELECT * FROM catalog.topic_content WHERE topic_id = %s", (self.topic_id,),
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["status"], "ready")
        self.assertEqual(len(row["sections"]), 2)
        # Updating the source checksum refreshes the content on the next run.
        new_text = SOURCE_TEXT + " Extra light energy detail."
        new_checksum = catalog_seed.source_checksum(new_text)
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.source_docs SET text = %s, checksum = %s WHERE topic_id = %s",
                    (new_text, new_checksum, self.topic_id),
                )
        with mock.patch.object(tutor_harness, "pi_catalog_content_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_catalog_content", return_value=_content_reply()) as call2:
            third = catalog_content.ensure_topic_content(topic)
        self.assertEqual(third.get("status"), "updated")
        self.assertEqual(call2.call_count, 1)

    def test_seed_topics_have_study_content(self):
        with history_db._raw_connect("public") as conn:
            row = conn.execute(
                "SELECT count(*) AS c FROM catalog.topic_content tc "
                "JOIN catalog.topics t ON t.id = tc.topic_id WHERE t.slug = 'photosynthesis'"
            ).fetchone()
            content = catalog_content.get_public_content(
                conn,
                conn.execute("SELECT id FROM catalog.topics WHERE slug = 'photosynthesis'").fetchone()["id"],
            )
        self.assertGreaterEqual(int(row["c"]), 1)
        self.assertIsNotNone(content)
        self.assertGreaterEqual(len(content["sections"]), 2)
        self.assertTrue(content["summary"])

    # ── refill pipeline: content first, then MCQs ─────────────────────────

    def test_refill_writes_content_first_and_feeds_it_to_writer(self):
        self._add_source()
        os.environ["ZIVO_CATALOG_CONTENT"] = "1"
        os.environ["ZIVO_CATALOG_VERIFY"] = "1"
        task_id = self._enqueue_refill()
        captured = {}

        def fake_writer(prompt, **kwargs):
            captured["prompt"] = prompt
            return _reply()

        verify_reply = {
            "text": json.dumps({"verifications": [{
                "index": 0, "verdict": "pass", "issues": [], "confidence": 0.96,
                "score": 94, "evidence": "Supported by the source.",
            }]}),
            "usage": {},
        }
        with mock.patch.object(tutor_harness, "pi_catalog_content_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_catalog_content", return_value=_content_reply()) as content_call, \
             mock.patch.object(tutor_harness, "pi_mcq_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_chunk", side_effect=fake_writer), \
             mock.patch.object(tutor_harness, "pi_mcq_verify_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_verify", return_value=verify_reply):
            result = catalog_supply.handle_refill_task({"task_id": task_id})
        self.assertEqual(content_call.call_count, 1)
        self.assertEqual(int(result.get("saved") or 0), 1, result)
        self.assertEqual((result.get("content") or {}).get("status"), "created", result)
        self.assertIn("TOPIC STUDY CONTENT", captured.get("prompt") or "")
        self.assertIn(STUDY_CONTENT["sections"][0]["heading"], captured.get("prompt") or "")
        with history_db._raw_connect("public") as conn:
            row = conn.execute(
                "SELECT title FROM catalog.topic_content WHERE topic_id = %s", (self.topic_id,),
            ).fetchone()
        self.assertEqual(row["title"], STUDY_CONTENT["title"])

    def test_refill_continues_when_content_writer_fails(self):
        self._add_source()
        os.environ["ZIVO_CATALOG_CONTENT"] = "1"
        task_id = self._enqueue_refill()
        with mock.patch.object(tutor_harness, "pi_catalog_content_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_catalog_content", side_effect=RuntimeError("content offline")), \
             mock.patch.object(tutor_harness, "pi_mcq_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_chunk", return_value=_reply()):
            result = catalog_supply.handle_refill_task({"task_id": task_id})
        self.assertEqual(int(result.get("saved") or 0), 1, result)
        self.assertEqual((result.get("content") or {}).get("status"), "error")

    # ── durable content sweep ─────────────────────────────────────────────

    def test_topic_content_task_planner_and_handler(self):
        doc_id = self._add_source()
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                fp = self.slug + "-item"
                row = conn.execute(
                    "INSERT INTO catalog.items (fingerprint, topic_id, format, stem, options, answer, "
                    "explanation, payload, source_ref, difficulty, cognitive, status, quality) "
                    "VALUES (%s, %s, 'single_best', %s, %s, '0'::jsonb, %s, '{}'::jsonb, %s::jsonb, 'medium', "
                    "'recall', 'approved', 80) RETURNING id",
                    (
                        fp, self.topic_id, VALID_ITEM["question"], json.dumps(VALID_ITEM["options"]),
                        json.dumps({"core": VALID_ITEM["explanation"]}),
                        json.dumps({"source_doc_id": int(doc_id)}),
                    ),
                ).fetchone()
        item_id = int(row["id"])
        os.environ["ZIVO_CATALOG_CONTENT"] = "1"
        os.environ["ZIVO_CATALOG_CONTENT_PER_TICK"] = "100"
        os.environ["ZIVO_CATALOG_CONTENT_MAX_ACTIVE"] = "100"
        with history_db._raw_connect("public") as conn:
            row_max = conn.execute(
                "SELECT COALESCE(max(id), 0) AS m FROM catalog.agent_tasks WHERE kind = %s",
                (catalog_content.KIND_CONTENT,),
            ).fetchone()
        max_before = int((row_max or {}).get("m") or 0)
        try:
            with history_db._raw_connect("public") as conn:
                plan = catalog_content.plan_topic_content(conn)
            self.assertNotEqual(plan.get("paused"), "max_active", plan)
            with history_db._raw_connect("public") as conn:
                task = conn.execute(
                    "SELECT * FROM catalog.agent_tasks WHERE kind = %s AND target->>'topic_id' = %s "
                    "ORDER BY id DESC LIMIT 1",
                    (catalog_content.KIND_CONTENT, str(self.topic_id)),
                ).fetchone()
            self.assertIsNotNone(task)
            task = dict(task)
            with mock.patch.object(tutor_harness, "pi_catalog_content_available", return_value=True), \
                 mock.patch.object(tutor_harness, "run_catalog_content", return_value=_content_reply()) as call:
                result = catalog_content.handle_topic_content_task({"task_id": int(task["id"])})
            self.assertEqual(call.call_count, 1)
            self.assertEqual(result.get("status"), "done")
            self.assertEqual(result.get("content_status"), "created")
            with mock.patch.object(tutor_harness, "run_catalog_content", side_effect=AssertionError("no second call")):
                again = catalog_content.handle_topic_content_task({"task_id": int(task["id"])})
            self.assertEqual(again.get("content_status"), "created")
            # The item now serves with its topic content map ready.
            with history_db._raw_connect("public") as conn:
                rows = conn.execute(
                    "SELECT * FROM catalog.items WHERE topic_id = %s AND status = 'approved'", (self.topic_id,),
                ).fetchall()
            self.assertTrue(rows)
        finally:
            with history_db._raw_connect("public") as conn:
                with conn.transaction():
                    conn.execute(
                        "DELETE FROM catalog.agent_tasks WHERE kind = %s AND id > %s",
                        (catalog_content.KIND_CONTENT, max_before),
                    )

    def test_topic_content_task_serializes_datetime_fields(self):
        import datetime

        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                row = conn.execute(
                    "INSERT INTO catalog.agent_tasks (kind, target, priority, status, dedupe_key, "
                    "attempts, max_attempts, available_at) VALUES (%s, %s::jsonb, 35, 'queued', %s, "
                    "0, 3, now() - interval '1 minute') RETURNING id",
                    (
                        catalog_content.KIND_CONTENT,
                        json.dumps({"topic_id": self.topic_id}),
                        "content:test-datetime:%d" % self.topic_id,
                    ),
                ).fetchone()
        task_id = int(row["id"])
        fake_result = {
            "ok": True,
            "status": "created",
            "topic_id": self.topic_id,
            "content": {"title": "QA Content", "sections": [], "summary": "x"},
            "web_research": {
                "status": "created",
                "doc": {"id": 1, "updated_at": datetime.datetime.now(datetime.timezone.utc)},
                "query": "qa query",
                "sources": [{"url": "https://en.wikipedia.org/wiki/Test"}],
                "pages_read": 1,
            },
            "usage": {"total_tokens": 10},
        }
        with mock.patch.object(catalog_content, "ensure_topic_content", return_value=dict(fake_result)):
            result = catalog_content.handle_topic_content_task({"task_id": task_id})
        self.assertEqual(result.get("status"), "done")
        self.assertEqual(result["web_research"]["doc"]["updated_at"],
                         fake_result["web_research"]["doc"]["updated_at"].isoformat())
        with history_db._raw_connect("public") as conn:
            saved = conn.execute(
                "SELECT result FROM catalog.agent_tasks WHERE id = %s", (task_id,),
            ).fetchone()
        self.assertEqual(saved["result"].get("content_status"), "created")

    def test_content_falls_back_to_approved_items_when_no_source_exists(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "INSERT INTO catalog.items (fingerprint, topic_id, format, stem, options, answer, "
                    "explanation, payload, source_ref, difficulty, cognitive, status, quality) "
                    "VALUES (%s, %s, 'single_best', %s, %s, '0'::jsonb, %s, '{}'::jsonb, '{}'::jsonb, "
                    "'medium', 'recall', 'approved', 80)",
                    (
                        self.slug + "-fallback-item", self.topic_id, VALID_ITEM["question"],
                        json.dumps(VALID_ITEM["options"]),
                        json.dumps({"core": VALID_ITEM["explanation"]}),
                    ),
                )
        os.environ["ZIVO_CATALOG_CONTENT"] = "1"
        os.environ["ZIVO_CATALOG_WEB_RESEARCH"] = "0"
        topic = {"id": self.topic_id, "slug": self.slug, "title": "QA Content Topic",
                 "scope_summary": "QA content topic"}
        captured = {}

        def fake_run(prompt, **kwargs):
            captured["prompt"] = prompt
            return _content_reply()

        with mock.patch.object(tutor_harness, "pi_catalog_content_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_catalog_content", side_effect=fake_run):
            result = catalog_content.ensure_topic_content(topic)
        self.assertEqual(result.get("status"), "created", result)
        self.assertIn("Question:", captured.get("prompt") or "")
        self.assertIn(VALID_ITEM["question"], captured.get("prompt") or "")
        with history_db._raw_connect("public") as conn:
            row = conn.execute(
                "SELECT source_ref FROM catalog.topic_content WHERE topic_id = %s", (self.topic_id,),
            ).fetchone()
        self.assertEqual(int((row["source_ref"] or {}).get("from_items") or 0), 1)
        with mock.patch.object(tutor_harness, "run_catalog_content",
                               side_effect=AssertionError("no second call")):
            again = catalog_content.ensure_topic_content(topic)
        self.assertEqual(again.get("status"), "unchanged")

    # ── Prep and public pages ─────────────────────────────────────────────

    def test_prep_session_and_public_pages_show_study_content(self):
        with history_db._raw_connect("public") as conn:
            tid = int(conn.execute(
                "SELECT id FROM catalog.topics WHERE slug = 'photosynthesis'"
            ).fetchone()["id"])
        started = prep_service.start_session({"kind": "topic", "topic_id": tid}, limit=2)
        sid = started["session"]["id"]
        self.session_ids.append(sid)
        self.assertIsInstance(started.get("content"), dict, started)
        self.assertGreaterEqual(len(started["content"].get("sections") or []), 2)
        self.assertTrue(started.get("questions"))
        self.assertNotIn("topic_content", started["questions"][0])
        self.assertIn("passage", started["questions"][0])
        current = prep_service.current_session(sid)
        self.assertIsInstance(current.get("content"), dict)
        topic_html = mcq_explainers.render_topic_page(
            "photosynthesis", app_base="https://zivo.fyi", site_base="https://zivo.fyi/site",
        )
        self.assertIn("Study content first", topic_html)
        self.assertIn(started["content"]["title"], topic_html)
        import mcq_public
        import mcq_site

        catalog = mcq_public.public_catalog()
        seed_item = dict(catalog["by_slug"]["article-14-equality-before-law"])
        self.assertTrue(seed_item.get("passage"))
        item_html = mcq_site._render_question_page(seed_item, catalog)
        self.assertIn("Read this first", item_html)
        self.assertNotIn("Study content first", item_html)

    def test_content_prompt_file_and_handler_registration(self):
        import eta
        import eta.handlers.io  # noqa: F401

        self.assertIn(catalog_content.NODE_CONTENT, eta.list_handlers())
        self.assertIn("Never write source", catalog_content.CONTENT_SYSTEM)
        tutor_harness.set_catalog_content_system_prompt(catalog_content.CONTENT_SYSTEM)
        self.assertTrue(tutor_harness._ensure_catalog_content_system_file())


if __name__ == "__main__":
    unittest.main()
