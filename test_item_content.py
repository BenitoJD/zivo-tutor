#!/usr/bin/env python3
"""Tests for per-question reading passages: validation, backfill, Prep and public pages."""
from __future__ import annotations

import json
import os
import unittest
import uuid
from unittest import mock

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import catalog_seed  # noqa: E402
import catalog_verify  # noqa: E402
import exam_profiles  # noqa: E402
import mcq_studio  # noqa: E402
import history_db  # noqa: E402
import item_content  # noqa: E402
import mcq_public  # noqa: E402
import mcq_site  # noqa: E402
import prep_service  # noqa: E402
import tenant  # noqa: E402
import tutor_harness  # noqa: E402

SOURCE_TEXT = (
    "Photosynthesis takes place in the chloroplasts of plant cells, where the green pigment chlorophyll "
    "absorbs light energy. The light-dependent reactions occur on the thylakoid membranes and split water "
    "molecules, releasing oxygen gas as a byproduct. These reactions produce ATP and NADPH, which carry "
    "energy to the Calvin cycle in the stroma. The Calvin cycle uses carbon dioxide to build glucose."
)

VALID_PASSAGE = (
    "Light-dependent reactions take place on the thylakoid membranes inside chloroplasts. They absorb "
    "light energy and split water, releasing oxygen. The reactions produce ATP and NADPH, which carry "
    "energy to the Calvin cycle in the stroma."
)

ENV_KEYS = (
    "ZIVO_CATALOG_PASSAGES", "ZIVO_CATALOG_PASSAGES_PER_TICK", "ZIVO_CATALOG_PASSAGES_MAX_ACTIVE",
    "ZIVO_CATALOG_PASSAGES_TIMEOUT", "ZIVO_CATALOG_PASSAGES_BREAKER_FAILS",
    "ZIVO_CATALOG_PASSAGES_BREAKER_WINDOW_SEC", "ZIVO_CATALOG_PASSAGES_COOLDOWN_SEC",
)


def _item(**overrides):
    data = {
        "stem": "Which molecules carry energy from the light-dependent reactions to the Calvin cycle?",
        "options": ["ATP and NADPH", "Glucose and oxygen", "Carbon dioxide and water", "Chlorophyll and stroma"],
        "answer": 0,
        "explanation": {
            "core": "The light-dependent reactions produce ATP and NADPH, which carry energy to the Calvin cycle in the stroma.",
            "option_notes": ["Correct.", "Not it.", "Not it.", "Not it."],
        },
        "source_ref": {"label": "QA source", "quote": SOURCE_TEXT[:150]},
    }
    data.update(overrides)
    return data


class PassagePureTests(unittest.TestCase):
    def test_clean_passage_accepts_grounded_rewrite_and_rejects_bad_shapes(self):
        self.assertEqual(item_content.clean_passage(VALID_PASSAGE), VALID_PASSAGE)
        self.assertEqual(item_content.clean_passage("Too short to teach."), "")
        self.assertEqual(
            item_content.clean_passage(
                "According to the source passage, light reactions occur on thylakoid membranes and "
                "produce ATP and NADPH for the Calvin cycle in the chloroplast stroma of plant cells."
            ),
            "",
        )
        self.assertEqual(
            item_content.clean_passage(
                "Option A is correct because light reactions occur on the thylakoid membranes and "
                "produce ATP and NADPH, which carry energy into the Calvin cycle in the stroma."
            ),
            "",
        )
        self.assertEqual(
            item_content.normalize_passage(json.dumps({"passage": VALID_PASSAGE})),
            VALID_PASSAGE,
        )

    def test_passage_prompt_names_scope_and_rules(self):
        prompt = item_content.build_passage_prompt(dict(_item(), id=1), SOURCE_TEXT, topic_title="Photosynthesis")
        self.assertIn("this exact question", prompt)
        self.assertIn("60 to 120 words", prompt)
        self.assertIn("OPTIONS:", prompt)
        self.assertIn(SOURCE_TEXT[:60], prompt)
        self.assertIn("option", item_content.PASSAGE_SYSTEM.lower())
        self.assertLess(prompt.index("<EVIDENCE>"), prompt.index("<QUESTION>"))

    def test_passage_prompt_puts_shared_lesson_before_evidence_and_question(self):
        lesson = "TOPIC STUDY CONTENT\nTITLE: Photosynthesis\nSUMMARY: Plants make glucose from light."
        prompt = item_content.build_passage_prompt(
            dict(_item(), id=1), SOURCE_TEXT, topic_title="Photosynthesis", topic_content=lesson)
        self.assertLess(prompt.index("TOPIC: Photosynthesis"), prompt.index(lesson))
        self.assertLess(prompt.index(lesson), prompt.index("<EVIDENCE>"))
        self.assertLess(prompt.index("<EVIDENCE>"), prompt.index("<QUESTION>"))

    def test_writer_empty_passage_reply_is_a_non_retryable_no_source_skip(self):
        reply = {"text": json.dumps({"passage": ""}), "usage": {"total_tokens": 20}}
        with mock.patch.object(tutor_harness, "pi_mcq_passage_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_passage", return_value=reply):
            with self.assertRaises(item_content.PassageError) as caught:
                item_content.generate_passage(dict(_item(), id=1), SOURCE_TEXT)
        self.assertEqual(caught.exception.code, "passage_no_source")
        self.assertTrue(caught.exception.terminal)
        self.assertTrue(item_content.reply_declined_passage('{"passage":""}'))
        self.assertFalse(item_content.reply_declined_passage('{"passage":"Valid text."}'))
        self.assertFalse(item_content.reply_declined_passage("not json"))

    def test_writer_reviewer_and_verifier_require_and_preserve_the_passage(self):
        profile = exam_profiles.load_profile("professional-cert")
        chunk = {"chunk_id": "c1", "text": SOURCE_TEXT, "kind": "prose"}
        base = {
            "question": "Which molecules carry energy from the light-dependent reactions to the Calvin cycle?",
            "options": ["ATP and NADPH", "Glucose and oxygen", "Carbon dioxide and water", "Chlorophyll and stroma"],
            "answer": 0,
            "explanation": (
                "The light-dependent reactions produce ATP and NADPH, which carry energy to the Calvin "
                "cycle in the stroma, so the other options are incorrect."
            ),
            "topic": "Photosynthesis",
            "difficulty": "medium",
            "question_format": "single_best",
            "cognitive_level": "conceptual",
            "source_quote": "These reactions produce ATP and NADPH, which carry energy to the Calvin cycle in the stroma.",
            "passage": VALID_PASSAGE,
        }
        missing = dict(base)
        missing.pop("passage")
        parsed = mcq_studio.parse_chunk_reply(
            json.dumps({"items": [missing]}), chunk, profile, require_passage=True,
        )
        self.assertEqual(parsed["items"], [])
        self.assertIn("passage_missing", parsed["errors"])
        bad = dict(base, passage="According to the source passage, light reactions produce ATP and NADPH for the Calvin cycle in the stroma of plant cells.")
        parsed_bad = mcq_studio.parse_chunk_reply(
            json.dumps({"items": [bad]}), chunk, profile, require_passage=True,
        )
        self.assertEqual(parsed_bad["items"], [])
        self.assertIn("passage_invalid", parsed_bad["errors"])
        parsed = mcq_studio.parse_chunk_reply(
            json.dumps({"items": [base]}), chunk, profile, require_passage=True,
        )
        self.assertEqual(len(parsed["items"]), 1, parsed)
        item = parsed["items"][0]
        self.assertEqual(item.get("passage"), VALID_PASSAGE)
        fixed = dict(base)
        fixed["passage"] = (
            "Light reactions occur in the thylakoid membranes of chloroplasts. They capture light energy, "
            "split water and release oxygen, while producing ATP and NADPH that carry energy into the "
            "Calvin cycle in the stroma. Chlorophyll inside the chloroplast absorbs the light energy "
            "that drives these reactions."
        )
        review = mcq_studio.apply_review_reply(
            json.dumps({"reviews": [{"index": 0, "verdict": "fix", "score": 92, "issues": [],
                                     "confidence": 0.95, "fixed": fixed}]}),
            [item], chunk, profile, min_score=50,
        )
        self.assertEqual(len(review["items"]), 1, review)
        self.assertEqual(review["items"][0]["passage"], fixed["passage"])
        no_passage_fix = dict(fixed)
        no_passage_fix.pop("passage")
        rejected = mcq_studio.apply_review_reply(
            json.dumps({"reviews": [{"index": 0, "verdict": "fix", "score": 92, "issues": [],
                                     "confidence": 0.95, "fixed": no_passage_fix}]}),
            [item], chunk, profile, min_score=50,
        )
        self.assertEqual(rejected["items"], [])
        self.assertIn("review_fix_passage_missing", [r.get("reason") for r in rejected["rejected"]])
        verified = catalog_verify.apply_verify_reply(
            json.dumps({"verifications": [{
                "index": 0, "verdict": "pass", "issues": [], "confidence": 0.97, "score": 95,
                "evidence": "Supported by the source.",
            }]}),
            [item], source_text=SOURCE_TEXT, profile=profile,
        )
        self.assertEqual(len(verified["items"]), 1, verified)
        self.assertEqual(verified["items"][0].get("passage"), VALID_PASSAGE)
        fixed_verify = catalog_verify.apply_verify_reply(
            json.dumps({"verifications": [{
                "index": 0, "verdict": "fix", "issues": ["passage_incomplete"], "confidence": 0.95,
                "score": 93, "evidence": "Rewrote the passage for completeness.",
                "fix_summary": "Rewrote passage.", "fixed": fixed,
            }]}),
            [item], source_text=SOURCE_TEXT, profile=profile,
        )
        self.assertEqual(len(fixed_verify["items"]), 1, fixed_verify)
        self.assertEqual(fixed_verify["items"][0].get("passage"), fixed["passage"])

    def test_seed_items_all_carry_valid_passages_and_static_question_pages_use_them(self):
        with open("catalog_seed.json", encoding="utf-8") as handle:
            data = json.load(handle)
        self.assertEqual(len(data["items"]), 61)
        for item in data["items"]:
            passage = item_content.clean_passage(
                item.get("passage"), stem=item.get("stem"), options=item.get("options"),
            )
            self.assertTrue(passage, item.get("slug"))
        catalog = mcq_public.public_catalog()
        seed = dict(catalog["by_slug"]["article-14-equality-before-law"])
        self.assertTrue(seed.get("passage"))
        html = mcq_site._render_question_page(seed, catalog)
        self.assertIn("mcq-reading-passage", html)
        self.assertIn("Read this first", html)
        self.assertNotIn("mcq-study-content", html)


class PassageDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")
        cls._env_backup = {k: os.environ.get(k) for k in ENV_KEYS}
        tenant.activate("public", None)
        history_db.init_db()
        catalog_seed.ensure_catalog()

    @classmethod
    def tearDownClass(cls):
        for key, val in (cls._env_backup or {}).items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val

    def setUp(self):
        tenant.activate("public", None)
        for key in ENV_KEYS:
            os.environ.pop(key, None)
        os.environ["ZIVO_CATALOG_PASSAGES"] = "1"
        os.environ["ZIVO_CATALOG_PASSAGES_PER_TICK"] = "50"
        os.environ["ZIVO_CATALOG_PASSAGES_MAX_ACTIVE"] = "100"
        os.environ["ZIVO_CATALOG_PASSAGES_COOLDOWN_SEC"] = "3600"
        self.slug = "qa-passage-" + uuid.uuid4().hex[:10]
        self.task_ids = []
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "DELETE FROM catalog.agent_tasks WHERE kind = %s AND status IN ('queued', 'submitted', 'running')",
                    (item_content.KIND_PASSAGE,),
                )
                topic = conn.execute(
                    "INSERT INTO catalog.topics (slug, title, subject_id, scope_summary, status, ord) "
                    "VALUES (%s, %s, (SELECT id FROM catalog.subjects WHERE slug = 'science' LIMIT 1), "
                    "'QA passage topic', 'active', 999) RETURNING id",
                    (self.slug, "QA Passage " + self.slug[-4:]),
                ).fetchone()
                self.topic_id = int(topic["id"])
                doc = conn.execute(
                    "INSERT INTO catalog.source_docs (slug, topic_id, title, text, source_label, license, checksum) "
                    "VALUES (%s, %s, 'QA Passage Source', %s, 'QA source', 'test', %s) RETURNING id",
                    (self.slug + "-doc", self.topic_id, SOURCE_TEXT,
                     catalog_seed.source_checksum(SOURCE_TEXT)),
                ).fetchone()
                self.doc_id = int(doc["id"])
                row = conn.execute(
                    "SELECT subject_id FROM catalog.topics WHERE id = %s", (self.topic_id,),
                ).fetchone()
                self.subject_id = int(row["subject_id"])
                item = _item(source_ref={
                    "label": "QA source", "source_doc_id": self.doc_id, "source_doc_slug": self.slug + "-doc",
                    "quote": SOURCE_TEXT[:150],
                })
                inserted = conn.execute(
                    "INSERT INTO catalog.items (fingerprint, topic_id, format, stem, options, answer, "
                    "explanation, payload, source_ref, difficulty, cognitive, language, status, quality) "
                    "VALUES (%s, %s, 'single_best', %s, %s, %s, %s, '{}'::jsonb, %s, 'medium', 'conceptual', "
                    "'en', 'approved', 90) RETURNING id",
                    (
                        "qa-passage-" + uuid.uuid4().hex, self.topic_id, item["stem"],
                        history_db._jsonb(item["options"]), history_db._jsonb(item["answer"]),
                        history_db._jsonb(item["explanation"]), history_db._jsonb(item["source_ref"]),
                    ),
                ).fetchone()
                self.item_id = int(inserted["id"])
                conn.execute(
                    "UPDATE catalog.items SET updated_at = now() - interval '10 years' WHERE id = %s",
                    (self.item_id,),
                )

    def tearDown(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "DELETE FROM catalog.agent_tasks WHERE kind = %s",
                    (item_content.KIND_PASSAGE,),
                )
                conn.execute("DELETE FROM catalog.items WHERE topic_id = %s", (self.topic_id,))
                conn.execute("DELETE FROM catalog.source_docs WHERE topic_id = %s", (self.topic_id,))
                conn.execute("DELETE FROM catalog.topics WHERE id = %s", (self.topic_id,))
        for key in ENV_KEYS:
            val = self._env_backup.get(key)
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val

    def _plan_for_item(self):
        for _ in range(12):
            with history_db._raw_connect("public") as conn:
                with conn.transaction():
                    item_content.plan_item_passages(conn)
                    row = conn.execute(
                        "SELECT * FROM catalog.agent_tasks WHERE kind = %s AND status = 'queued' "
                        "AND (target->>'item_id')::bigint = %s ORDER BY id DESC LIMIT 1",
                        (item_content.KIND_PASSAGE, self.item_id),
                    ).fetchone()
            if row:
                return dict(row)
        return None

    def test_planner_skips_items_without_item_level_evidence(self):
        pyq_ref = {
            "kind": "previous_year", "label": "QA previous year paper",
            "exam_slug": "school-boards", "year": 2025, "question_no": 7,
        }
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                row = conn.execute(
                    "INSERT INTO catalog.items (fingerprint, topic_id, format, stem, options, answer, "
                    "explanation, payload, source_ref, difficulty, cognitive, language, status, quality) "
                    "VALUES (%s, %s, 'single_best', %s, %s, %s, %s, '{}'::jsonb, %s, 'medium', "
                    "'conceptual', 'en', 'approved', 90) RETURNING id",
                    (
                        "qa-passage-pyq-" + uuid.uuid4().hex, self.topic_id,
                        "Which of the following is a chain store?",
                        history_db._jsonb(["Local shop", "Chain store outlet", "Mall", "Supermarket"]),
                        history_db._jsonb(1),
                        history_db._jsonb({"core": "A chain store outlet is a chain store."}),
                        history_db._jsonb(pyq_ref),
                    ),
                ).fetchone()
                pyq_id = int(row["id"])
                conn.execute(
                    "UPDATE catalog.items SET updated_at = now() - interval '10 years' WHERE id = %s",
                    (pyq_id,),
                )
            task = self._plan_for_item()
            self.assertIsNotNone(task, "the evidence-backed item should still be planned")
            self.task_ids.append(int(task["id"]))
            with history_db._raw_connect("public") as conn:
                queued_pyq = conn.execute(
                    "SELECT id FROM catalog.agent_tasks WHERE kind = %s "
                    "AND (target->>'item_id')::bigint = %s AND status = 'queued'",
                    (item_content.KIND_PASSAGE, pyq_id),
                ).fetchone()
                evidence, _info = item_content._load_evidence(conn, {
                    "id": pyq_id, "topic_id": self.topic_id, "stem": "chain store",
                    "source_ref": pyq_ref,
                    "explanation": {"core": "A chain store outlet is a chain store."},
                })
                empty_evidence, _info2 = item_content._load_evidence(conn, {
                    "id": pyq_id, "topic_id": self.topic_id, "stem": "chain store",
                    "source_ref": pyq_ref, "explanation": {},
                })
        self.assertIsNotNone(queued_pyq)
        self.assertIn("chain store", evidence)
        self.assertEqual(empty_evidence, "")

    def test_backfill_planner_handler_saves_passage_and_prep_serves_it(self):
        reply = {"text": json.dumps({"passage": VALID_PASSAGE}), "usage": {"total_tokens": 50}}
        with mock.patch.object(tutor_harness, "pi_mcq_passage_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_passage", return_value=reply) as call:
            task = self._plan_for_item()
            self.assertIsNotNone(task)
            self.task_ids.append(int(task["id"]))
            result = item_content.handle_item_passage_task({"task_id": int(task["id"])})
            again = item_content.handle_item_passage_task({"task_id": int(task["id"])})
        self.assertEqual(result.get("status"), "done", result)
        self.assertEqual(result.get("passage"), VALID_PASSAGE)
        self.assertEqual(again.get("passage"), VALID_PASSAGE)
        self.assertEqual(call.call_count, 1)
        with history_db._raw_connect("public") as conn:
            row = conn.execute("SELECT payload FROM catalog.items WHERE id = %s", (self.item_id,)).fetchone()
            payload = row["payload"] if isinstance(row["payload"], dict) else {}
            self.assertEqual(payload.get("passage"), VALID_PASSAGE)
            self.assertTrue(payload.get("passage_checksum"))
            health = item_content.passage_health(conn)
        self.assertGreaterEqual(health.get("ready_items") or 0, 1)
        # The item is no longer planned once its passage is present and the checksum is recorded.
        self.assertIsNone(self._plan_for_item())
        started = prep_service.start_session({"kind": "topic", "topic_id": self.topic_id}, limit=1)
        try:
            self.assertTrue(started.get("questions"), started)
            q = started["questions"][0]
            self.assertEqual(q.get("passage"), VALID_PASSAGE)
            self.assertNotIn("topic_content", q)
            self.assertEqual((q.get("source") or {}).get("label"), "QA source")
        finally:
            prep_service.end_session(started["session"]["id"])

    def test_handler_is_registered_and_prompt_file_is_available(self):
        import eta
        import eta.handlers.io  # noqa: F401
        import catalog_content  # noqa: F401

        self.assertIn(item_content.NODE_PASSAGE, eta.list_handlers())
        tutor_harness.set_mcq_passage_system_prompt(item_content.PASSAGE_SYSTEM)
        self.assertTrue(tutor_harness._ensure_mcq_passage_system_file())


if __name__ == "__main__":
    unittest.main()
