#!/usr/bin/env python3
"""Tests for the automatic MCQ repair agent on reported catalog items."""
from __future__ import annotations

import json
import os
import unittest
import uuid
from unittest import mock

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import catalog_ops  # noqa: E402
import catalog_repair  # noqa: E402
import catalog_seed  # noqa: E402
import history_db  # noqa: E402
import quiz_packs  # noqa: E402
import tenant  # noqa: E402
import tutor_harness  # noqa: E402

SOURCE_TEXT = (
    "Photosynthesis takes place in the chloroplasts of plant cells, where the green pigment chlorophyll "
    "absorbs light energy. The light-dependent reactions occur on the thylakoid membranes and split water "
    "molecules, releasing oxygen gas as a byproduct. These reactions produce ATP and NADPH, which carry "
    "energy to the Calvin cycle in the stroma. The Calvin cycle uses carbon dioxide to build glucose. "
    "Stomata on the leaf surface let carbon dioxide enter and oxygen leave the leaf."
)
QUOTE = "The light-dependent reactions occur on the thylakoid membranes and split water molecules, releasing oxygen gas as a byproduct."
PASSAGE = (
    "Photosynthesis in plant cells takes place in chloroplasts, which contain the green pigment "
    "chlorophyll. Chlorophyll absorbs light energy. The light-dependent reactions occur on the "
    "thylakoid membranes, where water molecules split and release oxygen gas as a byproduct. These "
    "reactions produce ATP and NADPH, which carry energy to the Calvin cycle in the stroma. The "
    "Calvin cycle uses carbon dioxide to build glucose."
)


def _reply(payload):
    return {"text": json.dumps(payload), "usage": {"input": 100, "output": 60}}


def _fix_payload(**overrides):
    payload = {
        "action": "fix",
        "issue": "wrong_answer",
        "confidence": 0.94,
        "reasoning": "The source says the light reactions occur on the thylakoid membranes, not the stroma.",
        "summary": "Corrected answer key from Stroma to Thylakoid membranes.",
        "fixed": {
            "question": "Where do the light-dependent reactions of photosynthesis take place?",
            "options": ["Stroma", "Thylakoid membranes", "Cytoplasm", "Mitochondrial matrix"],
            "answer": 1,
            "explanation": (
                "The light-dependent reactions occur on the thylakoid membranes and split water molecules, "
                "releasing oxygen. The stroma hosts the Calvin cycle, while cytoplasm and mitochondrial "
                "matrix are not the site of the light reactions."
            ),
            "source_quote": QUOTE,
            "passage": PASSAGE,
        },
    }
    payload.update(overrides)
    return payload


class CatalogRepairTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")
        cls._env_backup = {k: os.environ.get(k) for k in (
            "ZIVO_CATALOG_REPAIR",
            "ZIVO_CATALOG_REPAIR_MIN_CONFIDENCE",
            "ZIVO_CATALOG_REPAIR_RETRY_SEC",
            "ZIVO_CATALOG_AGENT",
        )}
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
        os.environ["ZIVO_CATALOG_REPAIR"] = "1"
        os.environ.pop("ZIVO_CATALOG_REPAIR_MIN_CONFIDENCE", None)
        os.environ["ZIVO_CATALOG_REPAIR_RETRY_SEC"] = "2"
        os.environ["ZIVO_CATALOG_AGENT"] = "1"
        self.slug = "qa-repair-" + uuid.uuid4().hex[:10]
        self.topic_id = 0
        self.item_ids = []
        self.session_ids = []
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                row = conn.execute(
                    "SELECT id FROM catalog.subjects WHERE slug = 'science' LIMIT 1"
                ).fetchone()
                if not row:
                    row = conn.execute(
                        "INSERT INTO catalog.subjects (slug, title, ord) VALUES ('science', 'Science', 99) RETURNING id"
                    ).fetchone()
                sid = int(row["id"])
                trow = conn.execute(
                    "INSERT INTO catalog.topics (slug, title, subject_id, scope_summary, status, ord) "
                    "VALUES (%s, %s, %s, 'QA repair topic', 'active', 999) RETURNING id",
                    (self.slug, "QA Repair " + self.slug[-4:], sid),
                ).fetchone()
                self.topic_id = int(trow["id"])
                dr = conn.execute(
                    "INSERT INTO catalog.source_docs (slug, topic_id, title, text, source_label, license, checksum, active) "
                    "VALUES (%s, %s, 'QA Repair Notes', %s, 'QA source', 'test', %s, TRUE) RETURNING id",
                    (self.slug + "-doc", self.topic_id, SOURCE_TEXT, catalog_seed.source_checksum(SOURCE_TEXT)),
                ).fetchone()
                self.doc_id = int(dr["id"])

    def tearDown(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                if self.session_ids:
                    conn.execute("DELETE FROM prep_session_items WHERE session_id = ANY(%s::uuid[])", (self.session_ids,))
                    conn.execute("DELETE FROM prep_sessions WHERE id = ANY(%s::uuid[])", (self.session_ids,))
                conn.execute(
                    "DELETE FROM catalog.agent_tasks WHERE (target->>'item_id')::bigint = ANY(%s::bigint[]) "
                    "OR (target->>'topic_id')::bigint = %s OR dedupe_key = %s",
                    (self.item_ids or [0], self.topic_id, "refill:topic:%d" % self.topic_id),
                )
                conn.execute("DELETE FROM catalog.items WHERE topic_id = %s", (self.topic_id,))
                conn.execute("DELETE FROM catalog.topics WHERE id = %s", (self.topic_id,))
        for key, val in (self._env_backup or {}).items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val

    def _make_item(
        self,
        *,
        stem: str = "Where do the light-dependent reactions of photosynthesis take place?",
        options=None,
        answer_idx: int = 0,
        explanation: str = "The stroma is the site of the light reactions because it contains chlorophyll.",
        status: str = "approved",
        with_ref: bool = True,
        source_quote: str = "",
    ) -> int:
        options = options or ["Stroma", "Thylakoid membranes", "Cytoplasm", "Mitochondrial matrix"]
        fp = quiz_packs.fingerprint({"question": stem, "options": options})
        expl = {
            "core": explanation,
            "option_notes": [
                ("Correct - %s." if idx == answer_idx else "Incorrect - %s.") % options[idx]
                for idx in range(len(options))
            ],
            "takeaway": "Light reactions happen on thylakoid membranes.",
        }
        ref = {"label": "QA Repair Notes", "source_doc_id": self.doc_id}
        if with_ref:
            ref["quote"] = source_quote
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                row = conn.execute(
                    "INSERT INTO catalog.items (fingerprint, topic_id, format, stem, options, answer, "
                    "explanation, payload, source_ref, difficulty, cognitive, status, quality) "
                    "VALUES (%s, %s, 'single_best', %s, %s, %s, %s, %s, %s, 'medium', 'recall', %s, 82) RETURNING id",
                    (
                        fp, self.topic_id, stem, history_db._jsonb(options), history_db._jsonb(int(answer_idx)),
                        history_db._jsonb(expl), history_db._jsonb({"passage": PASSAGE}),
                        history_db._jsonb(ref), status,
                    ),
                ).fetchone()
        iid = int(row["id"])
        self.item_ids.append(iid)
        return iid

    def _make_report(self, item_id: int, *, reason: str = "wrong_answer", note: str = "answer key looks wrong") -> tuple:
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.items SET status = 'quarantined', updated_at = now() "
                    "WHERE id = %s AND status = 'approved'",
                    (item_id,),
                )
                rep = conn.execute(
                    "INSERT INTO catalog.item_reports (item_id, reason_code, note, status) "
                    "VALUES (%s, %s, %s, 'open') RETURNING id",
                    (item_id, reason, note),
                ).fetchone()
                rid = int(rep["id"])
                task = catalog_ops.enqueue_task(
                    kind="report_triage",
                    target={"report_id": rid, "item_id": item_id, "reason_code": reason},
                    priority=95,
                    dedupe_key="report:%d" % rid,
                    conn=conn,
                )
        return rid, int(task["id"])

    def _row(self, table: str, where: str, params: tuple):
        with history_db._raw_connect("public") as conn:
            return conn.execute("SELECT * FROM %s WHERE %s" % (table, where), params).fetchone()

    def _run_repair(self, task_id: int, payload: dict, *, writer=None):
        writer = writer or mock.Mock(return_value=_reply(payload))
        with mock.patch.object(tutor_harness, "pi_mcq_repair_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_repair", writer) as call:
            result = catalog_repair.handle_report_triage({"task_id": task_id})
        return result, call

    def test_fix_corrects_answer_grounds_item_and_records_revision(self):
        item_id = self._make_item(answer_idx=0)
        report_id, task_id = self._make_report(item_id, reason="wrong_answer", note="The answer should be B")
        result, call = self._run_repair(task_id, _fix_payload())
        self.assertEqual(call.call_count, 1)
        prompt = call.call_args.args[0]
        self.assertIn("The answer should be B", prompt)
        self.assertIn("Thylakoid membranes", prompt)
        self.assertIn("light-dependent reactions", prompt)
        self.assertEqual(result["action"], "fixed")
        self.assertEqual(result["resolution"], "auto_fixed")
        self.assertEqual(result["changed"], ["answer", "explanation"])
        item = self._row("catalog.items", "id = %s", (item_id,))
        self.assertEqual(item["status"], "approved")
        self.assertEqual(int(item["answer"]), 1)
        self.assertIn("thylakoid membranes", item["explanation"]["core"].lower())
        self.assertEqual(int(item["source_ref"]["source_doc_id"]), self.doc_id)
        self.assertIn("thylakoid membranes", item["source_ref"]["quote"])
        self.assertIsInstance(item["source_ref"].get("quote_start"), int)
        self.assertGreaterEqual(int(item["quality"]), 45)
        report = self._row("catalog.item_reports", "id = %s", (report_id,))
        self.assertEqual((report["status"], report["resolution"]), ("confirmed", "auto_fixed"))
        self.assertIsNotNone(report["resolved_at"])
        task = self._row("catalog.agent_tasks", "id = %s", (task_id,))
        self.assertEqual(task["status"], "done")
        self.assertEqual(task["result"]["action"], "fixed")
        rev = self._row("catalog.item_revisions", "report_id = %s ORDER BY id DESC LIMIT 1", (report_id,))
        self.assertEqual(rev["action"], "fixed")
        self.assertEqual(rev["issue"], "wrong_answer")
        self.assertAlmostEqual(float(rev["confidence"]), 0.94, places=2)
        self.assertEqual(int(rev["before_state"]["answer"]), 0)
        self.assertEqual(int(rev["after_state"]["answer"]), 1)
        hb = self._row("catalog.pipeline_heartbeats", "pipeline = 'catalog.report_triage'", ())
        self.assertIsNotNone(hb)
        # Re-running the completed task is idempotent and calls no writer.
        with mock.patch.object(tutor_harness, "pi_mcq_repair_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_repair") as call2:
            again = catalog_repair.handle_report_triage({"task_id": task_id})
        self.assertEqual(call2.call_count, 0)
        self.assertEqual(again["action"], "fixed")

    def test_dismiss_restores_approved_only_when_no_other_open_reports(self):
        item_id = self._make_item(answer_idx=1, explanation="The light reactions occur on the thylakoid membranes.")
        report1, task1 = self._make_report(item_id, reason="unclear", note="not sure")
        report2, task2 = self._make_report(item_id, reason="other", note="maybe wrong")
        payload = {
            "action": "dismiss",
            "issue": "no_issue",
            "confidence": 0.9,
            "reasoning": "The item and explanation are correct.",
            "summary": "Dismissed: question is correct.",
        }
        result1, _ = self._run_repair(task1, payload)
        self.assertEqual(result1["action"], "dismissed")
        item = self._row("catalog.items", "id = %s", (item_id,))
        self.assertEqual(item["status"], "quarantined")
        rep1 = self._row("catalog.item_reports", "id = %s", (report1,))
        self.assertEqual((rep1["status"], rep1["resolution"]), ("dismissed", "auto_dismissed"))
        result2, _ = self._run_repair(task2, payload)
        self.assertEqual(result2["action"], "dismissed")
        item = self._row("catalog.items", "id = %s", (item_id,))
        self.assertEqual(item["status"], "approved")
        rev = self._row("catalog.item_revisions", "report_id = %s ORDER BY id DESC LIMIT 1", (report2,))
        self.assertEqual(rev["action"], "dismissed")

    def test_retire_marks_item_retired_and_enqueues_refill(self):
        item_id = self._make_item(answer_idx=0)
        report_id, task_id = self._make_report(item_id, reason="inappropriate", note="off color")
        payload = {
            "action": "retire",
            "issue": "inappropriate",
            "confidence": 0.88,
            "reasoning": "The item is not suitable for learners.",
            "summary": "Retired: inappropriate item.",
        }
        result, _ = self._run_repair(task_id, payload)
        self.assertEqual(result["action"], "retired")
        self.assertEqual(result["resolution"], "auto_retired")
        item = self._row("catalog.items", "id = %s", (item_id,))
        self.assertEqual(item["status"], "retired")
        report = self._row("catalog.item_reports", "id = %s", (report_id,))
        self.assertEqual((report["status"], report["resolution"]), ("confirmed", "auto_retired"))
        refill = self._row(
            "catalog.agent_tasks", "kind = 'refill' AND dedupe_key = %s ORDER BY id DESC LIMIT 1",
            ("refill:topic:%d" % self.topic_id,),
        )
        self.assertIsNotNone(refill)
        self.assertEqual(refill["target"]["reason"], "report_repair_retire")
        rev = self._row("catalog.item_revisions", "report_id = %s ORDER BY id DESC LIMIT 1", (report_id,))
        self.assertEqual(rev["action"], "retired")
        self.assertEqual(rev["after_state"]["status"], "retired")

    def test_low_confidence_fix_retires_instead_of_publishing(self):
        item_id = self._make_item(answer_idx=0)
        report_id, task_id = self._make_report(item_id, reason="wrong_answer")
        payload = _fix_payload(confidence=0.3)
        result, _ = self._run_repair(task_id, payload)
        self.assertEqual(result["action"], "retired")
        self.assertEqual(result["issue"], "low_confidence")
        item = self._row("catalog.items", "id = %s", (item_id,))
        self.assertEqual(item["status"], "retired")
        self.assertEqual(int(item["answer"]), 0)
        report = self._row("catalog.item_reports", "id = %s", (report_id,))
        self.assertEqual((report["status"], report["resolution"]), ("confirmed", "auto_retired"))

    def test_invalid_ungrounded_fix_retries_then_fails_leaving_item_hidden(self):
        item_id = self._make_item(answer_idx=0)
        report_id, task_id = self._make_report(item_id, reason="wrong_answer")
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute("UPDATE catalog.agent_tasks SET max_attempts = 2 WHERE id = %s", (task_id,))
        bad = _fix_payload()
        bad["fixed"] = dict(bad["fixed"], source_quote="A quote that is not anywhere in the source passage at all.")
        writer = mock.Mock(return_value=_reply(bad))
        with mock.patch.object(tutor_harness, "pi_mcq_repair_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_repair", writer):
            with self.assertRaises(catalog_repair.RepairError):
                catalog_repair.handle_report_triage({"task_id": task_id})
            task = self._row("catalog.agent_tasks", "id = %s", (task_id,))
            self.assertEqual(task["status"], "queued")
            self.assertEqual(int(task["attempts"]), 1)
            self.assertIn("not in the evidence", task["last_error"])
            item = self._row("catalog.items", "id = %s", (item_id,))
            self.assertEqual(item["status"], "quarantined")
            self.assertEqual(int(item["answer"]), 0)
            with self.assertRaises(catalog_repair.RepairError):
                catalog_repair.handle_report_triage({"task_id": task_id})
        task = self._row("catalog.agent_tasks", "id = %s", (task_id,))
        self.assertEqual(task["status"], "failed")
        self.assertEqual(int(task["attempts"]), 2)
        item = self._row("catalog.items", "id = %s", (item_id,))
        self.assertEqual(item["status"], "quarantined")
        self.assertEqual(int(item["answer"]), 0)
        report = self._row("catalog.item_reports", "id = %s", (report_id,))
        self.assertEqual(report["status"], "open")
        rev = self._row("catalog.item_revisions", "task_id = %s ORDER BY id DESC LIMIT 1", (task_id,))
        self.assertEqual(rev["action"], "repair_failed")
        self.assertEqual(rev["report_id"], report_id)

    def test_validate_fixed_item_supports_multi_select_and_numeric_entry(self):
        multi_item = {
            "id": 1,
            "format": "multi_select",
            "stem": "Which structures carry out photosynthesis inside a plant cell?",
            "options": ["Chloroplasts", "Mitochondria", "Thylakoid membranes", "Ribosomes"],
            "answer": [0, 1],
            "explanation": {"core": "Old explanation."},
            "source_ref": {"quote": QUOTE},
        }
        fixed_multi = {
            "question": multi_item["stem"],
            "options": multi_item["options"],
            "answer": [0, 2],
            "explanation": (
                "Chloroplasts and thylakoid membranes carry out photosynthesis, while mitochondria are "
                "incorrect because they perform respiration and ribosomes are incorrect because they build proteins."
            ),
            "source_quote": QUOTE,
            "passage": PASSAGE,
        }
        context = {
            "sources": [{"id": 1, "text": SOURCE_TEXT}],
            "points": [],
            "other_items": [],
            "existing_fps": set(),
            "topic": {"id": 1, "title": "Biology", "slug": "biology"},
        }
        fixed = catalog_repair.validate_fixed_item(fixed_multi, item=multi_item, context=context)
        self.assertEqual(fixed["answer"], [0, 2])
        self.assertIn("answer", fixed["changed"])
        numeric_item = {
            "id": 2,
            "format": "numerical_entry",
            "stem": "A body travels 120 m in 6 s. What is its speed in m/s?",
            "options": [],
            "answer": {"value": 20.0, "tolerance": 0.0},
            "explanation": {"core": "Old explanation."},
            "source_ref": {},
        }
        fixed_numeric = {
            "question": "A body travels 75 m in 5 s. What is its speed in m/s?",
            "options": [],
            "answer": 15,
            "tolerance": 0.01,
            "explanation": (
                "Speed equals distance divided by time, so 75 divided by 5 equals 15 metres per second. "
                "The other arithmetic slips are incorrect because they invert or misread the printed data."
            ),
            "passage": PASSAGE,
        }
        fixed = catalog_repair.validate_fixed_item(
            fixed_numeric, item=numeric_item,
            context={"sources": [], "points": [], "other_items": [], "existing_fps": set(),
                     "topic": {"id": 1, "title": "Physics", "slug": "physics"}},
        )
        self.assertEqual(fixed["answer"], {"value": 15.0, "tolerance": 0.01})
        self.assertEqual(fixed["options"], [])
        self.assertIn("answer", fixed["changed"])
        self.assertIn("stem", fixed["changed"])

    def test_duplicate_fix_retires_the_reported_item(self):
        fixed_item = _fix_payload()["fixed"]
        keeper = self._make_item(
            stem=fixed_item["question"], options=fixed_item["options"], answer_idx=1,
            explanation=fixed_item["explanation"],
        )
        item_id = self._make_item(
            stem="Which plant structure lets carbon dioxide enter the leaf?",
            options=["Stomata", "Stroma", "Thylakoid", "Chlorophyll"],
            answer_idx=1,
        )
        report_id, task_id = self._make_report(item_id, reason="duplicate")
        result, _ = self._run_repair(task_id, _fix_payload())
        self.assertEqual(result["action"], "retired")
        self.assertEqual(result["issue"], "duplicate")
        self.assertEqual(self._row("catalog.items", "id = %s", (item_id,))["status"], "retired")
        self.assertEqual(self._row("catalog.items", "id = %s", (keeper,))["status"], "approved")
        report = self._row("catalog.item_reports", "id = %s", (report_id,))
        self.assertEqual((report["status"], report["resolution"]), ("confirmed", "auto_retired"))

    def test_item_change_during_agent_call_requeues_without_overwriting(self):
        item_id = self._make_item(answer_idx=0)
        report_id, task_id = self._make_report(item_id, reason="wrong_answer")

        def writer(*_args, **_kwargs):
            with history_db._raw_connect("public") as conn:
                with conn.transaction():
                    conn.execute(
                        "UPDATE catalog.items SET stem = stem || ' (edited)', updated_at = now() WHERE id = %s",
                        (item_id,),
                    )
            return _reply(_fix_payload())

        with mock.patch.object(tutor_harness, "pi_mcq_repair_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_repair", side_effect=writer):
            with self.assertRaises(catalog_repair.RepairError) as ctx:
                catalog_repair.handle_report_triage({"task_id": task_id})
        self.assertEqual(ctx.exception.code, "item_conflict")
        task = self._row("catalog.agent_tasks", "id = %s", (task_id,))
        self.assertEqual(task["status"], "queued")
        self.assertEqual(int(task["attempts"]), 1)
        item = self._row("catalog.items", "id = %s", (item_id,))
        self.assertIn("(edited)", item["stem"])
        self.assertEqual(int(item["answer"]), 0)
        report = self._row("catalog.item_reports", "id = %s", (report_id,))
        self.assertEqual(report["status"], "open")

    def test_confirmed_fix_updates_unanswered_session_snapshot(self):
        item_id = self._make_item(answer_idx=0)
        sid = str(uuid.uuid4())
        self.session_ids.append(sid)
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "INSERT INTO prep_sessions (id, scope, scope_kind, title, status) "
                    "VALUES (%s, '{}'::jsonb, 'topic', 'QA', 'active')",
                    (sid,),
                )
                conn.execute(
                    "INSERT INTO prep_session_items (session_id, ord, catalog_item_id, option_order, correct_display) "
                    "VALUES (%s, 0, %s, %s, '1'::jsonb)",
                    (sid, item_id, history_db._jsonb([2, 0, 3, 1])),
                )
        _report_id, task_id = self._make_report(item_id, reason="wrong_answer")
        result, _ = self._run_repair(task_id, _fix_payload())
        self.assertEqual(result["action"], "fixed")
        row = self._row(
            "prep_session_items", "session_id = %s AND ord = 0", (sid,),
        )
        self.assertEqual(row["option_order"], [2, 0, 3, 1])
        self.assertEqual(int(row["correct_display"]), 3)

    def test_flag_off_uses_legacy_deterministic_triage(self):
        os.environ["ZIVO_CATALOG_REPAIR"] = "0"
        item_id = self._make_item(answer_idx=0)
        report_id, task_id = self._make_report(item_id, reason="wrong_answer")
        with mock.patch.object(tutor_harness, "pi_mcq_repair_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_repair") as call:
            result = catalog_repair.handle_report_triage({"task_id": task_id})
        self.assertEqual(call.call_count, 0)
        self.assertEqual(result["resolution"], "auto_quarantined")
        report = self._row("catalog.item_reports", "id = %s", (report_id,))
        self.assertEqual((report["status"], report["resolution"]), ("confirmed", "auto_quarantined"))
        self.assertEqual(self._row("catalog.items", "id = %s", (item_id,))["status"], "quarantined")


if __name__ == "__main__":
    unittest.main()
