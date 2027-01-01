#!/usr/bin/env python3
"""Tests for exhaustive topic coverage, exam-perspective assignment and 5-option serving."""
from __future__ import annotations

import hashlib
import json
import os
import re
import unittest
import uuid
from unittest import mock

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import catalog_ops  # noqa: E402
import catalog_seed  # noqa: E402
import catalog_supply  # noqa: E402
import exam_profiles  # noqa: E402
import history_db  # noqa: E402
import mcq_coverage  # noqa: E402
import mcq_explainers  # noqa: E402
import mcq_public  # noqa: E402
import mcq_studio  # noqa: E402
import prep_service  # noqa: E402
import tenant  # noqa: E402
import tutor_harness  # noqa: E402

SOURCE = (
    "Photosynthesis takes place in the chloroplasts of plant cells, where the green pigment chlorophyll "
    "absorbs light energy. The light-dependent reactions occur on the thylakoid membranes and split water "
    "molecules, releasing oxygen gas as a byproduct. These reactions produce ATP and NADPH, which carry "
    "energy to the Calvin cycle in the stroma. The Calvin cycle uses carbon dioxide to build glucose. "
    "Stomata on the leaf surface let carbon dioxide enter and oxygen leave the leaf. "
    "Photosynthesis stores light energy as chemical energy in glucose and releases oxygen for respiration."
)


DB_SOURCE = (
    "Nimbu plants store water in their bulbous roots during the dry season in the Marudham hills. "
    "The outer bark of Nimbu roots contains a blue pigment called nimbin that filters ultraviolet light. "
    "Nimbu flowers open only at dusk and release a sweet scent that attracts night moths. "
    "Each Nimbu flower produces a small seed pod within nine days after pollination. "
    "Nimbu leaves fold inward when touched by rainwater and reopen after two hours. "
    "Local farmers grind dried Nimbu bark to make a soil conditioner rich in potassium."
)


def _point_reply(prompt, *, formats=None, option_count=4, variant="v1"):
    items = []
    for match in re.finditer(
        r"point_id=(\S+) \| format=(\S+) \| cognitive=(\S+) \| difficulty=(\S+) \| TEXT: (.+)",
        prompt,
    ):
        pid, assigned_fmt, cog, diff, text = match.groups()
        chosen_fmt = (formats or {}).get(pid, assigned_fmt)
        text = text.strip()
        explanation = (
            "%s This fact is correct, while the other options are wrong and do not match it." % text
        )

        def _parallel_claim(base: str, token: str) -> str:
            target_words = max(1, len(text.split()))
            target_chars = max(1, len(text))
            words = []
            while len(words) < target_words or sum(len(w) + 1 for w in words) < target_chars:
                words.append("%s%02d" % (token[:8], len(words)))
            return "%s %s" % (base, " ".join(words))

        if variant != "v1":
            digest = hashlib.sha256(("%s:%s" % (variant, text)).encode("utf-8")).hexdigest()[:24]
            tok1, tok2, tok3 = digest[:8], digest[8:16], digest[16:24]
            if chosen_fmt == "case_passage":
                question = (
                    "A student reads the following case summary: %s The student must choose the "
                    "conclusion that matches the case. Which option is accurate for claim %s %s %s?"
                    % (text, tok1, tok2, tok3)
                )
            else:
                question = "Which option is accurate for claim %s %s %s?" % (tok1, tok2, tok3)
            options = [
                text,
                _parallel_claim("Claim one for %s" % tok1, tok1),
                _parallel_claim("Claim two for %s" % tok2, tok2),
                _parallel_claim("Claim three for %s" % tok3, tok3),
            ]
            answer = 0
            explanation = (
                "%s This fact is correct, while claim one, claim two and claim three are wrong "
                "and do not match it." % text
            )
        elif chosen_fmt == "case_passage":
            question = ("A student reads the following case: %s The student must choose the conclusion that "
                        "matches the case. Which option is correct?" % text)
            options = ["The case supports this exact fact.", "The case rejects this exact fact.",
                       "The case describes a different subject.", "The case gives no factual statement."]
            answer = 0
        elif chosen_fmt == "exception_negative":
            question = ("Which of the following is NOT correct about the following fact: %s" % text)
            options = ["A claim that contradicts this fact.", text,
                       "The fact holds as written above.", "The fact is accurate as presented."]
            answer = 0
        elif chosen_fmt == "statement_based":
            question = ("Consider the following statements: 1. %s 2. The opposite of this fact is true. "
                        "Which of the statements given above is/are correct?" % text)
            options = ["1 only", "2 only", "Both 1 and 2", "Neither 1 nor 2"]
            answer = 0
        elif chosen_fmt == "assertion_reason":
            question = ("Assertion (A): %s Reason (R): This fact is directly true. Which option is correct?" % text)
            options = ["Both A and R are true and R is the correct explanation of A",
                       "Both A and R are true but R is not the correct explanation of A",
                       "A is true but R is false", "A is false but R is true"]
            answer = 0
        else:
            question = "Which option correctly states this fact: %s" % text
            options = [
                text,
                _parallel_claim("An unrelated claim that does not match this fact.", "unrelated"),
                _parallel_claim("A different claim that contradicts this fact.", "different"),
                _parallel_claim("A made-up detail that does not fit this fact.", "madeup"),
            ]
            answer = 0
        if chosen_fmt == "sentence_rearrangement":
            words = text.rstrip(".").split()
            size = max(1, (len(words) + 3) // 4)
            chunks = [" ".join(words[i:i + size]) for i in range(0, len(words), size)][:4]
            while len(chunks) < 4:
                chunks.append("extra part %d" % (len(chunks) + 1))
            question = (
                "Parts of a sentence are given below in jumbled order. Arrange the parts in the "
                "correct order to form a meaningful sentence. A. %s B. %s C. %s D. %s"
                % tuple(chunks)
            )
            options = ["ABCD", "ABDC", "BACD", "DCBA"]
            answer = 0
            explanation = (
                "The order ABCD forms the complete sentence: %s The other orders ABDC, BACD and "
                "DCBA place the parts out of sequence." % text
            )
        while len(options) < option_count:
            options.append("Another unsupported option that does not match the fact.")
        if option_count == 5:
            correct_text = options[answer]
            options = [o for o in options if o != correct_text][:4] + [correct_text]
            answer = 4
        fixed_order = {"assertion_reason", "statement_based", "match_list", "sequence_order",
                       "error_spotting", "sentence_rearrangement"}
        if chosen_fmt not in fixed_order:
            correct_indices = set(answer if isinstance(answer, list) else [answer])
            extra = []
            for idx, option in enumerate(options):
                short = " ".join(str(option).split()[:10]).rstrip(".")
                status = "is correct" if idx in correct_indices else "is incorrect"
                extra.append("%s %s." % (short, status))
            explanation = ("%s %s" % (explanation, " ".join(extra))).strip()
        items.append({
            "point_id": pid,
            "question": question,
            "options": options,
            "answer": answer,
            "explanation": explanation,
            "topic": "Source point",
            "difficulty": diff,
            "question_format": chosen_fmt,
            "cognitive_level": cog,
            "source_quote": text,
            "passage": (
                "Photosynthesis takes place in chloroplasts, where chlorophyll absorbs light energy. "
                "The light-dependent reactions on the thylakoid membranes split water and release oxygen, "
                "and produce ATP and NADPH for the Calvin cycle in the stroma."
            ),
        })
    return {"text": json.dumps({"concepts": [{"id": "c1", "label": "coverage"}], "items": items}),
            "usage": {"input_tokens": 60, "output_tokens": 40, "cost": {"total": 0.0001}}}


class CoveragePureTests(unittest.TestCase):
    def test_extract_doc_points_is_deterministic_and_covers_sentences(self):
        doc = {"id": 7, "topic_id": 3, "text": SOURCE}
        points = mcq_coverage.extract_doc_points(doc)
        self.assertEqual(len(points), 6)
        again = mcq_coverage.extract_doc_points(doc)
        self.assertEqual([p["point_key"] for p in points], [p["point_key"] for p in again])
        self.assertEqual(len({p["point_key"] for p in points}), len(points))
        for point in points:
            self.assertTrue(point["text"])
            self.assertIn(point["text"], SOURCE)
        # News boilerplate lines and bare URLs never become coverage points.
        noisy = {
            "id": 8, "topic_id": 1,
            "text": SOURCE + "\nPublished - December 31, 2026 11:27 am IST\nRead more at https://example.com/story",
        }
        noisy_points = mcq_coverage.extract_doc_points(noisy)
        self.assertFalse(any("Published" in p["text"] or "http" in p["text"] for p in noisy_points))

    def test_assign_perspectives_uses_exam_formats_and_varies_second_angle(self):
        points = [{"id": i, "point_key": "k%d" % i, "text": SOURCE.split(". ")[i % 6]}
                  for i in range(1, 13)]
        upsc = exam_profiles.load_profile("upsc-cse-prelims")
        assigned = mcq_coverage.assign_perspectives(points, upsc, salt="batch-a")
        formats = [p["format"] for p in assigned]
        self.assertEqual(len(assigned), 12)
        self.assertIn("statement_based", formats)
        self.assertIn("single_best", formats)
        self.assertEqual({p["cognitive"] for p in assigned} - set(upsc["cognitive"]), set())
        # A second angle must not repeat the first format for a point when alternatives exist.
        first = {p["id"]: [p["format"]] for p in assigned}
        second = mcq_coverage.assign_perspectives(points, upsc, salt="batch-b", used_formats=first)
        for point in second:
            self.assertNotIn(point["format"], first[point["id"]])
        # Numeric formats are only assigned when the point carries a number.
        csat = exam_profiles.load_profile("upsc-csat")
        text_points = [{"id": 1, "point_key": "k1", "text": "No digits appear in this source point at all."}]
        assigned_num = mcq_coverage.assign_perspectives(text_points, csat, salt="num")
        self.assertNotIn(assigned_num[0]["format"], ("numerical_calculation", "data_interpretation"))

    def test_quote_coverage_and_summary(self):
        doc = {"id": 1, "topic_id": 1, "text": SOURCE}
        points = mcq_coverage.extract_doc_points(doc)
        quote = points[0]["text"] + " " + points[1]["text"]
        self.assertTrue(mcq_coverage.quote_covers_point(quote, points[0]["text"]))
        self.assertFalse(mcq_coverage.quote_covers_point(points[0]["text"], points[1]["text"]))
        # A quote missing part of the point is not full coverage.
        partial = points[0]["text"].rsplit(" ", 1)[0]
        self.assertFalse(mcq_coverage.quote_covers_point(partial, points[0]["text"]))
        rows = [{"covered_count": 0}, {"covered_count": 1}, {"covered_count": 2}]
        summary = mcq_coverage.summarize_coverage(rows, angles=2)
        self.assertEqual(summary["total_points"], 3)
        self.assertEqual(summary["covered_points"], 1)
        self.assertEqual(summary["partial_points"], 1)
        self.assertEqual(summary["uncovered_points"], 1)
        self.assertEqual(summary["target_units"], 6)
        self.assertEqual(summary["covered_units"], 3)
        self.assertEqual(summary["remaining_units"], 3)
        self.assertFalse(summary["complete"])


class CoveragePromptParseTests(unittest.TestCase):
    def test_coverage_prompt_and_parse_validation(self):
        prof = exam_profiles.load_profile("upsc-cse-prelims")
        doc = {"id": 1, "topic_id": 1, "text": SOURCE}
        points = mcq_coverage.extract_doc_points(doc)[:2]
        assigned = mcq_coverage.assign_perspectives(points, prof, salt="p")
        # Force one assigned format to statement_based and one to single_best for checks.
        assigned[0]["format"] = "statement_based"
        assigned[1]["format"] = "single_best"
        focus = [{"point_id": "p%d" % (i + 1), "text": p["text"], "format": p["format"],
                  "cognitive": p["cognitive"], "difficulty": p["difficulty"]}
                 for i, p in enumerate(assigned)]
        chunk = {"chunk_id": "cov-1", "text": SOURCE, "kind": "prose"}
        prompt = mcq_studio.build_chunk_prompt(
            chunk, prof, len(focus), coverage_points=focus, nonce="n1",
            blueprint=mcq_studio.blueprint_from_assignments(focus),
        )
        self.assertIn("COVERAGE POINTS", prompt)
        self.assertIn("point_id=p1", prompt)
        self.assertIn("TEXT: " + focus[0]["text"], prompt)
        self.assertIn("EXACT FORMAT QUOTA:", prompt)
        quota_line = next(line for line in prompt.splitlines() if line.startswith("EXACT FORMAT QUOTA:"))
        self.assertIn("1 x single_best", quota_line)
        self.assertIn("1 x statement_based", quota_line)
        reply = {
            "items": [
                {"point_id": "p1", "question": "Consider the following statements: 1. Chlorophyll absorbs light energy in chloroplasts. 2. Chlorophyll reflects all light energy. Which of the statements given above is/are correct?",
                 "options": ["1 only", "2 only", "Both 1 and 2", "Neither 1 nor 2"],
                 "answer": 0, "explanation": "Chlorophyll absorbs light energy in chloroplasts, so only the first statement is correct and the second is false.",
                 "question_format": "statement_based", "difficulty": "medium", "cognitive_level": "conceptual",
                 "source_quote": focus[0]["text"]},
                # Omits point_id but the quote covers p2; parser infers p2.
                {"question": "Where do light-dependent reactions occur?",
                 "options": ["Thylakoid membranes", "Stroma", "Cytoplasm", "Nucleus"],
                 "answer": 0, "explanation": "The light-dependent reactions occur on the thylakoid membranes and split water, not in the stroma, cytoplasm or nucleus.",
                 "question_format": "single_best", "difficulty": "easy", "cognitive_level": "recall",
                 "source_quote": focus[1]["text"]},
            ]
        }
        parsed = mcq_studio.parse_chunk_reply(json.dumps(reply), chunk, prof, coverage_points=focus)
        self.assertEqual(len(parsed["items"]), 2, parsed)
        self.assertEqual([it["point_id"] for it in parsed["items"]], ["p1", "p2"])
        self.assertEqual(parsed["items"][0]["question_format"], "statement_based")
        # Wrong format for an assigned point is rejected.
        bad_fmt = json.loads(json.dumps(reply))
        bad_fmt["items"][0]["question_format"] = "match_list"
        rejected = mcq_studio.parse_chunk_reply(json.dumps(bad_fmt), chunk, prof, coverage_points=focus)
        self.assertEqual(len(rejected["items"]), 1)
        self.assertIn("format_mismatch", rejected["errors"])
        # Quote that does not cover the assigned point is rejected.
        bad_quote = {"items": [dict(reply["items"][1], point_id="p1")]}
        rejected2 = mcq_studio.parse_chunk_reply(json.dumps(bad_quote), chunk, prof, coverage_points=focus)
        self.assertEqual(rejected2["items"], [])
        self.assertIn("point_not_covered", rejected2["errors"])
        # Duplicate point items are rejected.
        dup = json.loads(json.dumps(reply))
        dup["items"][1]["point_id"] = "p1"
        dup["items"][1]["source_quote"] = focus[0]["text"]
        rejected3 = mcq_studio.parse_chunk_reply(json.dumps(dup), chunk, prof, coverage_points=focus)
        self.assertEqual(len(rejected3["items"]), 1)
        self.assertIn("duplicate_point", rejected3["errors"])


class CoverageDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")
        cls._env = {k: os.environ.get(k) for k in (
            "ZIVO_CATALOG_AGENT", "ZIVO_CATALOG_NEWS", "ZIVO_CATALOG_REFILL_TARGET",
            "ZIVO_CATALOG_REFILL_BATCH", "ZIVO_CATALOG_REFILL_PER_TICK", "ZIVO_CATALOG_REFILL_DAILY",
            "ZIVO_CATALOG_REFILL_MAX_ACTIVE", "ZIVO_CATALOG_REFILL_COOLDOWN_SEC",
            "ZIVO_CATALOG_REFILL_RETRY_SEC", "ZIVO_CATALOG_WORDS_PER_MCQ",
            "ZIVO_CATALOG_COVERAGE", "ZIVO_CATALOG_COVERAGE_ANGLES",
        )}
        tenant.activate("public", None)
        history_db.init_db()
        catalog_seed.ensure_catalog()
        for key in cls._env:
            if cls._env[key] is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = cls._env[key]

    @classmethod
    def tearDownClass(cls):
        for key, val in cls._env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val

    def setUp(self):
        tenant.activate("public", None)
        os.environ["ZIVO_CATALOG_AGENT"] = "0"
        os.environ["ZIVO_CATALOG_NEWS"] = "0"
        os.environ["ZIVO_CATALOG_REFILL_TARGET"] = "1"
        os.environ["ZIVO_CATALOG_REFILL_BATCH"] = "12"
        os.environ["ZIVO_CATALOG_REFILL_PER_TICK"] = "1"
        os.environ["ZIVO_CATALOG_REFILL_DAILY"] = "5000"
        os.environ["ZIVO_CATALOG_REFILL_MAX_ACTIVE"] = "5"
        os.environ["ZIVO_CATALOG_REFILL_COOLDOWN_SEC"] = "3600"
        os.environ["ZIVO_CATALOG_REFILL_RETRY_SEC"] = "2"
        os.environ["ZIVO_CATALOG_WORDS_PER_MCQ"] = "40"
        os.environ["ZIVO_CATALOG_COVERAGE"] = "1"
        os.environ["ZIVO_CATALOG_COVERAGE_ANGLES"] = "1"
        self.slug = "qa-cover-" + uuid.uuid4().hex[:10]
        self.session_ids = []
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                row = conn.execute(
                    "INSERT INTO catalog.topics (slug, title, subject_id, scope_summary, status, ord) "
                    "VALUES (%s, %s, (SELECT id FROM catalog.subjects WHERE slug = 'science' LIMIT 1), "
                    "'QA coverage topic', 'active', 999) RETURNING id",
                    (self.slug, "QA Coverage " + self.slug[-4:]),
                ).fetchone()
                self.topic_id = int(row["id"])
                checksum = catalog_seed.source_checksum(DB_SOURCE)
                doc = conn.execute(
                    "INSERT INTO catalog.source_docs (slug, topic_id, title, text, source_label, license, checksum, active) "
                    "VALUES (%s, %s, 'QA Coverage Notes', %s, 'QA source', 'test', %s, TRUE) RETURNING id",
                    (self.slug + "-doc", self.topic_id, DB_SOURCE, checksum),
                ).fetchone()
                self.doc_id = int(doc["id"])
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                rows = conn.execute(
                    "UPDATE catalog.source_docs SET active = FALSE WHERE active AND topic_id <> %s RETURNING id",
                    (self.topic_id,),
                ).fetchall()
        self._paused_docs = [int(r["id"]) for r in rows]

    def tearDown(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                if self.session_ids:
                    conn.execute("DELETE FROM public.prep_session_items WHERE session_id = ANY(%s::uuid[])", (self.session_ids,))
                    conn.execute("DELETE FROM public.prep_item_history WHERE session_id = ANY(%s::uuid[])", (self.session_ids,))
                    conn.execute("DELETE FROM public.prep_sessions WHERE id = ANY(%s::uuid[])", (self.session_ids,))
                conn.execute("DELETE FROM catalog.item_points WHERE point_id IN "
                             "(SELECT id FROM catalog.source_points WHERE topic_id = %s)", (self.topic_id,))
                conn.execute("DELETE FROM catalog.source_points WHERE topic_id = %s", (self.topic_id,))
                conn.execute("DELETE FROM catalog.agent_tasks WHERE kind = 'refill' AND "
                             "(dedupe_key = %s OR COALESCE((target->>'topic_id')::bigint, 0) = %s)",
                             ("refill:topic:%d" % self.topic_id, self.topic_id))
                conn.execute("DELETE FROM catalog.items WHERE topic_id = %s", (self.topic_id,))
                conn.execute("DELETE FROM catalog.source_docs WHERE topic_id = %s", (self.topic_id,))
                if self._paused_docs:
                    conn.execute("UPDATE catalog.source_docs SET active = TRUE WHERE id = ANY(%s::bigint[])",
                                 (self._paused_docs,))
                conn.execute("DELETE FROM catalog.topics WHERE id = %s", (self.topic_id,))
        for key, val in self._env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val

    def _enqueue(self):
        task = catalog_ops.enqueue_task(
            kind="refill",
            target={"scope": {"kind": "topic", "topic_id": self.topic_id}, "requested": 12},
            priority=90,
            dedupe_key="refill:topic:%d" % self.topic_id,
        )
        return int(task["id"])

    def test_exhaustive_coverage_completes_every_source_point(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                catalog_supply.sync_topic_points(conn, self.topic_id)
            pts = catalog_supply.coverage_points(conn, self.topic_id, angles=1)
        self.assertEqual(len(pts), 6)
        task_id = self._enqueue()
        with mock.patch.object(tutor_harness, "pi_mcq_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_chunk",
                                        side_effect=lambda prompt, **kw: _point_reply(prompt)) as call:
            out = catalog_supply.handle_refill_task({"task_id": task_id})
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(int(out.get("saved") or 0), 6, out)
        self.assertEqual(call.call_count, 1)
        self.assertTrue(out.get("coverage_complete"), out)
        self.assertEqual(out.get("coverage_total"), 6)
        self.assertEqual(out.get("coverage_covered_after"), 6)
        with history_db._raw_connect("public") as conn:
            rows = conn.execute(
                "SELECT ci.id, ci.format, ci.source_ref, count(ip.point_id)::int AS n_points "
                "FROM catalog.items ci LEFT JOIN catalog.item_points ip ON ip.item_id = ci.id "
                "WHERE ci.topic_id = %s GROUP BY ci.id", (self.topic_id,),
            ).fetchall()
            n_links = conn.execute(
                "SELECT count(*)::int AS c FROM catalog.item_points ip JOIN catalog.source_points sp "
                "ON sp.id = ip.point_id WHERE sp.topic_id = %s", (self.topic_id,),
            ).fetchone()["c"]
            points = catalog_supply.coverage_points(conn, self.topic_id, angles=1)
        self.assertEqual(len(rows), 6)
        self.assertEqual(int(n_links), 6)
        self.assertTrue(all(int(r["n_points"]) == 1 for r in rows))
        self.assertTrue(all(p["covered_count"] >= 1 for p in points))
        # Every prompt asked for all six points with an exam profile mix.
        prompt = call.call_args[0][0]
        self.assertIn("COVERAGE POINTS", prompt)
        self.assertEqual(prompt.count("point_id=p"), 6)
        # Planner sees the topic as complete (no more tasks for it).
        os.environ["ZIVO_CATALOG_AGENT"] = "1"
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                plan = catalog_supply.plan_refills(conn)
        self.assertNotIn(self.topic_id, plan.get("topics") or [])

    def test_partial_coverage_resumes_from_uncovered_points_and_rotates_exam_style(self):
        os.environ["ZIVO_CATALOG_REFILL_BATCH"] = "2"
        first_task = self._enqueue()
        with mock.patch.object(tutor_harness, "pi_mcq_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_chunk",
                                        side_effect=lambda prompt, **kw: _point_reply(prompt)) as call1:
            out1 = catalog_supply.handle_refill_task({"task_id": first_task})
        self.assertEqual(int(out1.get("saved") or 0), 2, out1)
        self.assertFalse(out1.get("coverage_complete"))
        prompt1 = call1.call_args[0][0]
        self.assertEqual(prompt1.count("point_id=p"), 2)
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute("DELETE FROM catalog.agent_tasks WHERE id = %s", (first_task,))
            pts = catalog_supply.coverage_points(conn, self.topic_id, angles=1)
        covered = [p for p in pts if p["covered_count"] >= 1]
        self.assertEqual(len(covered), 2)
        # Next task must target uncovered points only and use the next exam profile
        # from the topic's linked exams (offset by existing approved item count).
        second_task = self._enqueue()
        with mock.patch.object(tutor_harness, "pi_mcq_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_chunk",
                                        side_effect=lambda prompt, **kw: _point_reply(prompt)) as call2:
            out2 = catalog_supply.handle_refill_task({"task_id": second_task})
        self.assertEqual(int(out2.get("saved") or 0), 2, out2)
        prompt2 = call2.call_args[0][0]
        self.assertEqual(prompt2.count("point_id=p"), 2)
        uncovered_texts = [p["text"] for p in pts if p["covered_count"] == 0]
        for text in uncovered_texts[:2]:
            self.assertIn("TEXT: " + text, prompt2)
        self.assertNotEqual(out1.get("exam_profile"), out2.get("exam_profile"))

    def test_two_coverage_angles_finish_after_second_pass(self):
        os.environ["ZIVO_CATALOG_COVERAGE_ANGLES"] = "2"
        first_task = self._enqueue()
        with mock.patch.object(tutor_harness, "pi_mcq_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_chunk",
                               side_effect=lambda prompt, **kw: _point_reply(prompt)) as call1:
            out1 = catalog_supply.handle_refill_task({"task_id": first_task})
        self.assertEqual(int(out1.get("saved") or 0), 6, out1)
        self.assertFalse(out1.get("coverage_complete"))
        self.assertEqual(out1.get("coverage_covered_after"), 0)
        self.assertEqual(out1.get("coverage_remaining_after"), 6)
        # The next task asks for the same points with a different perspective format.
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute("DELETE FROM catalog.agent_tasks WHERE id = %s", (first_task,))
        second_task = self._enqueue()
        with mock.patch.object(tutor_harness, "pi_mcq_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_chunk",
                               side_effect=lambda prompt, **kw: _point_reply(prompt, variant="second")) as call2:
            out2 = catalog_supply.handle_refill_task({"task_id": second_task})
        self.assertEqual(int(out2.get("saved") or 0), 6, out2)
        self.assertTrue(out2.get("coverage_complete"), out2)
        self.assertEqual(out2.get("coverage_covered_after"), 6)
        prompt1 = call1.call_args[0][0]
        prompt2 = call2.call_args[0][0]
        self.assertIn("point_id=p1", prompt1)
        self.assertIn("point_id=p1", prompt2)

    def test_five_option_banking_item_and_statement_format_are_servable(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                catalog_supply.sync_topic_points(conn, self.topic_id)
            trow = conn.execute("SELECT id, slug, title, subject_id FROM catalog.topics WHERE id = %s",
                                (self.topic_id,)).fetchone()
            topic = dict(trow)
            doc = dict(conn.execute("SELECT * FROM catalog.source_docs WHERE id = %s", (self.doc_id,)).fetchone())
            pts = catalog_supply.coverage_points(conn, self.topic_id, angles=1)
        profile = catalog_supply._catalog_profile(topic, profile_id="banking-po-prelims")
        item5 = {
            "question": "Which blue pigment is found in the outer bark of Nimbu roots?",
            "options": ["Nimbin", "Chlorophyll", "Anthocyanin", "Carotene", "Xanthophyll"],
            "answer": 0,
            "explanation": (
                "Nimbin is the blue pigment in the outer bark of Nimbu roots. Chlorophyll is the green "
                "photosynthetic pigment, anthocyanin is a red-purple vacuolar pigment, carotene is an "
                "orange carotenoid pigment, and xanthophyll is a yellow carotenoid pigment."
            ),
            "question_format": "single_best",
            "cognitive_level": "conceptual",
            "difficulty": "medium",
            "source_quote": pts[1]["text"],
            "passage": (
                "Nimbu plants store water in bulbous roots during the dry season. Their outer root bark "
                "contains nimbin, a blue pigment that filters ultraviolet light. Nimbu flowers open at "
                "dusk and each produces a seed pod within nine days of pollination."
            ),
            "quality": 88,
            "_coverage_point_ids": [int(pts[1]["id"])],
        }
        statement_item = {
            "question": "Consider the following statements: 1. Nimbu flowers open only at dusk. 2. Nimbu leaves remain folded permanently after rain. Which of the statements given above is/are correct?",
            "options": ["1 only", "2 only", "Both 1 and 2", "Neither 1 nor 2", "Only Nimbu roots store water"],
            "answer": 0,
            "explanation": "Nimbu flowers open at dusk, while the leaves fold after rain and reopen after two hours, so only the first statement is correct.",
            "question_format": "statement_based",
            "cognitive_level": "conceptual",
            "difficulty": "medium",
            "source_quote": pts[2]["text"],
            "passage": (
                "Nimbu flowers open only at dusk and attract night moths. Each flower produces a small "
                "seed pod within nine days after pollination. Nimbu leaves fold inward when touched by "
                "rainwater and reopen after two hours."
            ),
            "quality": 86,
            "_coverage_point_ids": [int(pts[2]["id"])],
        }
        chunk = {"chunk_id": "cov-bank", "text": DB_SOURCE}
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                ids, dup = catalog_supply._publish_items(
                    conn, topic=topic, doc=doc, chunk=chunk, items=[item5, statement_item], profile=profile,
                )
        self.assertEqual(len(ids), 2, dup)
        with history_db._raw_connect("public") as conn:
            rows = conn.execute(
                "SELECT id, stem, format, options, answer FROM catalog.items WHERE id = ANY(%s::bigint[])",
                (ids,),
            ).fetchall()
            by_format = {r["format"]: dict(r) for r in rows}
        self.assertEqual(len(by_format["single_best"]["options"]), 5)
        self.assertEqual(by_format["statement_based"]["format"], "statement_based")
        slug5 = mcq_public.public_slug_for_item(by_format["single_best"]["stem"],
                                                by_format["single_best"]["options"])
        page5 = mcq_explainers.render_item_page(slug5, app_base="https://zivo.fyi", site_base="https://zivo.fyi")
        self.assertIsNotNone(page5, slug5)
        self.assertIn("Xanthophyll", page5)
        self.assertIn('data-index="4"', page5)
        slug_stmt = mcq_public.public_slug_for_item(by_format["statement_based"]["stem"],
                                                    by_format["statement_based"]["options"])
        page_stmt = mcq_explainers.render_item_page(slug_stmt, app_base="https://zivo.fyi", site_base="https://zivo.fyi")
        self.assertIsNotNone(page_stmt, slug_stmt)
        started = prep_service.start_session({"kind": "topic", "topic_id": self.topic_id}, 8)
        self.session_ids.append(started["session"]["id"])
        self.assertEqual(len(started["questions"]), 2)
        five_q = next(q for q in started["questions"] if q["format"] == "single_best")
        self.assertEqual(len(five_q["options"]), 5)
        # Answering the fifth option (index 4) is accepted and graded.
        ord_five = five_q["ord"]
        correct_idx = five_q["options"].index("Nimbin")
        wrong_idx = (correct_idx + 1) % 5
        res = prep_service.answer_question(started["session"]["id"], {"ord": ord_five, "choice": wrong_idx})
        self.assertFalse(res["correct"])
        self.assertEqual(res["chosen_index"], wrong_idx)
        self.assertEqual(res["correct_index"], correct_idx)


if __name__ == "__main__":
    unittest.main()
