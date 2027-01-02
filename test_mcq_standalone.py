#!/usr/bin/env python3
"""Tests for complete, self-contained MCQ rules, gates, review and catalog audit."""
from __future__ import annotations

import json
import os
import unittest
import uuid
from unittest import mock

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import catalog_quality  # noqa: E402
import catalog_repair  # noqa: E402
import catalog_seed  # noqa: E402
import catalog_supply  # noqa: E402
import exam_profiles  # noqa: E402
import history_db  # noqa: E402
import mcq_eval  # noqa: E402
import mcq_formats  # noqa: E402
import mcq_public  # noqa: E402
import mcq_standalone  # noqa: E402
import mcq_studio  # noqa: E402
import quiz_packs  # noqa: E402
import tenant  # noqa: E402


def _item(**overrides):
    item = {
        "concept_id": "c1",
        "question": "Where do the light-dependent reactions of photosynthesis take place?",
        "options": ["Stroma", "Thylakoid membranes", "Cytoplasm", "Mitochondrial matrix"],
        "answer": 1,
        "explanation": (
            "The light-dependent reactions occur on the thylakoid membranes and split water, "
            "while the stroma hosts the Calvin cycle."
        ),
        "topic": "Biology",
        "difficulty": "medium",
        "question_format": "single_best",
        "cognitive_level": "recall",
        "source_quote": "The light-dependent reactions occur on the thylakoid membranes",
        "passage": (
            "Light-dependent reactions occur on the thylakoid membranes inside chloroplasts. "
            "They absorb light energy and split water, releasing oxygen. The reactions produce ATP "
            "and NADPH, which carry energy to the Calvin cycle in the stroma."
        ),
    }
    item.update(overrides)
    return item


class StandaloneDetectorTests(unittest.TestCase):
    def test_rejects_source_and_passage_references(self):
        bad = [
            "A trader imports refined copper alloys at the start of the year. What rate applies under the source?",
            "According to the passage, what do transition words such as however signal?",
            "How many test runs did Kane Williamson score, as stated in the passage?",
            "Which source-recommended control prevents broken access control?",
            "Which components does the JRE contain according to the source?",
            "In the reference book, which chapter explains this rule?",
            "The textbook states that the treaty was signed in 1995. Which treaty is it?",
            "The passage says the rate doubled. What was the new rate?",
            "Read the following passage and answer the question.",
            "The figure above shows a triangle. What is the value of x?",
            "The table below shows values. What is the sum?",
            "The source explicitly names the bill as the Connected Vehicle Security Act.",
            "Which mechanism does the source identify for hashing passwords?",
            "According to the chunk, what is the role of an API gateway?",
            "Consider the following statements:",
            "Which of the statements given above is correct?",
        ]
        for stem in bad:
            with self.subTest(stem=stem):
                self.assertIsNotNone(mcq_standalone.standalone_issue(stem, role="stem"))

    def test_allows_complete_and_subject_term_uses(self):
        good = [
            "What is the source of the Ganga?",
            "What does C# source code compile to before the runtime executes it?",
            "The passage of a bill requires which majority?",
            "Which Article of the Constitution guarantees equality before the law?",
            "Under Article 13, what is the effect of a law inconsistent with a Fundamental Right?",
            "In Article 21, which right is protected?",
            "When a table is joined to itself in a SELF JOIN, what is required to distinguish references?",
            "Which statement explains the algorithm choice for shortest paths on a graph with negative weights?",
            "What does the table of contents list in a book?",
            "The text of the Constitution is drafted in which language?",
            "With which composition did Rajashree Warrier begin her recital?",
            (
                "Consider the following statements: 1. Chlorophyll absorbs light energy in chloroplasts. "
                "2. Chlorophyll reflects all light energy. Which of the statements given above is/are correct?"
            ),
            (
                "The table below shows sales: 2020: 120, 2021: 150, 2022: 180, 2023: 210. "
                "What was the growth from 2022 to 2023?"
            ),
            (
                "Read the following passage and answer the question. Photosynthesis converts light "
                "energy into chemical energy in chloroplasts. Light reactions happen on thylakoid "
                "membranes while the Calvin cycle happens in the stroma. What captures light energy?"
            ),
        ]
        for stem in good:
            with self.subTest(stem=stem):
                self.assertIsNone(mcq_standalone.standalone_issue(stem, role="stem"))

    def test_explanation_and_option_gate(self):
        for text in (
            "The source states that copper tariffs double in the second year.",
            "Correct - this option is supported by the source passage.",
            "Incorrect - this option does not match the fact stated in the source.",
            "The passage states that photosynthesis happens in chloroplasts.",
        ):
            self.assertIsNotNone(mcq_standalone.standalone_issue(text, role="explanation"), text)
        self.assertIsNone(
            mcq_standalone.standalone_issue(
                "Source code is compiled to bytecode so the JVM can run it on any platform.",
                role="explanation",
            )
        )
        self.assertIsNotNone(mcq_standalone.standalone_issue("It is stated in the source", role="option"))

    def test_rejects_exam_paper_artifacts(self):
        for text in (
            "Arrange the parts in (+2, -0.5) the correct order to form a meaningful sentence.",
            "Arrange the parts in (+2, -2/3) the correct order.",
            "Choose the correct option (2 marks).",
            "Choose the correct option [1 mark].",
            "Marks: 4 Which option is correct?",
        ):
            self.assertEqual(
                mcq_standalone.standalone_issue(text, role="stem"), "scoring_artifact", text
            )
        self.assertEqual(
            mcq_standalone.standalone_issue(
                "in the field of scientific and medical advancements a. aecdb b. ecdba c. adebc d. edcba",
                role="option",
            ),
            "embedded_options",
        )
        self.assertEqual(
            mcq_standalone.standalone_issue("(a) one (b) two (c) three", role="option"),
            "embedded_options",
        )
        self.assertEqual(
            mcq_standalone.text_artifact_issue("(+2, -0.5)", role="option"),
            "scoring_artifact",
        )
        for text in ("CO2", "BB X bb", "(2, 3)", "What is +2 plus 3?"):
            self.assertIsNone(mcq_standalone.text_artifact_issue(text, role="option"), text)
        self.assertEqual(
            mcq_standalone.strip_scoring_annotations(
                "Arrange the parts in (+2, -0.5) the correct order (2 marks)."
            ),
            "Arrange the parts in the correct order.",
        )
        for value, expected in (
            ("Use (2, 3) as coordinates.", "Use (2, 3) as coordinates."),
            ("The value is +2 and -0.5.", "The value is +2 and -0.5."),
            ("Option BB X bb is correct.", "Option BB X bb is correct."),
        ):
            self.assertEqual(mcq_standalone.strip_scoring_annotations(value), expected)

    def test_misplaced_sentence_parts_are_a_structural_artifact(self):
        bad = {
            "stem": (
                "Parts of a sentence are given below in jumbled order. Arrange the parts in "
                "the correct order to form a meaningful sentence."
            ),
            "options": [
                "beginning in the 19th century",
                "was long a mystery, and",
                "the origin of the Moon",
                "three competing theories emerged to solve it",
            ],
        }
        self.assertEqual(
            mcq_standalone.item_structure_issue(bad), "misplaced_rearrangement_parts"
        )
        self.assertIn(
            "misplaced_rearrangement_parts",
            mcq_standalone.item_artifact_issue(bad),
        )
        clean, err = mcq_formats.validate_item(
            {
                "question": bad["stem"], "options": bad["options"],
                "answer": 0, "explanation": "The correct order is one of the given orders.",
            },
            "single_best", option_count=4,
        )
        self.assertIsNone(clean)
        self.assertEqual(err, "misplaced_rearrangement_parts")
        valid = {
            "question": (
                "Parts of a sentence are given below in jumbled order. Arrange the parts in "
                "the correct order to form a meaningful sentence: (O) as it was the last one "
                "(P) the city was quiet (Q) of the evening (R) when the bell rang (S) and everyone left"
            ),
            "options": ["SRPOQ", "PSORQ", "POQRS", "SROPQ"],
            "answer": 0,
            "explanation": "SRPOQ forms a meaningful sentence, while the other orders do not.",
        }
        valid["stem"] = valid["question"]
        self.assertIsNone(mcq_standalone.item_structure_issue(valid))
        clean2, err2 = mcq_formats.validate_item(valid, "single_best", option_count=4)
        self.assertIsNone(err2, err2)
        self.assertEqual(clean2["options"], valid["options"])

    def test_sentence_rearrangement_validator(self):
        stem = (
            "Parts of a sentence are given below in jumbled order. Arrange the parts in "
            "the correct order to form a meaningful sentence: A. throughout the past century "
            "B. the use of animal research C. and it continues to be used to understand many "
            "diseases D. has been of considerable importance E. in the field of scientific and "
            "medical advancements"
        )
        good = {
            "question": stem,
            "options": ["aecdb", "ecdba", "adebc", "edcba"],
            "answer": 0,
            "explanation": "The order aecdb forms the sentence, while the other orders are incorrect.",
        }
        clean, err = mcq_formats.validate_item(good, "sentence_rearrangement", option_count=4)
        self.assertIsNone(err, err)
        self.assertEqual(clean["options"], ["aecdb", "ecdba", "adebc", "edcba"])
        bad_options = dict(good, options=[
            "throughout the past century",
            "the use of animal research",
            "and it continues to be used to understand many diseases",
            "has been of considerable importance",
        ])
        self.assertEqual(
            mcq_formats.validate_item(bad_options, "sentence_rearrangement", option_count=4),
            (None, "misplaced_rearrangement_parts"),
        )
        missing_parts = dict(good, question="Arrange these sentences in the correct order.")
        self.assertEqual(
            mcq_formats.validate_item(missing_parts, "sentence_rearrangement", option_count=4),
            (None, "sentence_rearrangement_parts"),
        )
        scoring = dict(good, question=stem.replace("in the correct", "in (+2, -0.5) the correct"))
        self.assertEqual(
            mcq_formats.validate_item(scoring, "sentence_rearrangement", option_count=4),
            (None, "scoring_artifact"),
        )

    def test_format_payload_requirements(self):
        self.assertEqual(
            mcq_standalone.standalone_issue("Which of the statements given above is/are correct?",
                                            role="stem", format_id="statement_based"),
            "missing_statements",
        )
        self.assertEqual(
            mcq_standalone.standalone_issue("State every step of the process.",
                                            role="stem", format_id="numerical_calculation"),
            "missing_data",
        )
        self.assertIsNone(
            mcq_standalone.standalone_issue(
                "A ball is thrown upward at 20 m/s. Take g as 10 m/s squared. What maximum height does it reach?",
                role="stem", format_id="numerical_calculation",
            )
        )
        self.assertEqual(
            mcq_standalone.standalone_issue("What happens next?",
                                            role="stem", format_id="case_passage"),
            "missing_scenario",
        )

    def test_strip_source_attribution_keeps_fact(self):
        self.assertEqual(
            mcq_standalone.strip_source_attribution(
                "The source states that refined copper imports face a 15% tariff."
            ),
            "Refined copper imports face a 15% tariff.",
        )
        self.assertEqual(
            mcq_standalone.strip_source_attribution(
                "Correct - this option is supported by the source passage."
            ),
            "Correct - this option is accurate.",
        )

    def test_prompts_carry_standalone_contract(self):
        self.assertIn("Every item must include its own passage", mcq_studio.MCQ_STUDIO_SYSTEM)
        self.assertIn("source states", mcq_studio.MCQ_STUDIO_SYSTEM)
        for fid in ("single_best", "assertion_reason", "statement_based", "match_list",
                    "sequence_order", "exception_negative", "case_passage",
                    "numerical_calculation", "data_interpretation", "fill_blank",
                    "error_spotting", "sentence_rearrangement", "logical_puzzle"):
            self.assertIn("source", mcq_studio.FORMAT_GUIDANCE[fid].lower(), fid)
        profile = exam_profiles.load_profile("upsc-cse-prelims")
        chunk = {"chunk_id": "c1", "text": "Photosynthesis occurs in chloroplasts.", "kind": "prose"}
        prompt = mcq_studio.build_chunk_prompt(chunk, profile, 3)
        self.assertIn("PASSAGE-FIRST CONTRACT:", prompt)
        self.assertIn("own PASSAGE", prompt)
        self.assertIn("reading passage", catalog_repair.MCQ_REPAIR_SYSTEM.lower())
        self.assertIn("PASSAGE-FIRST REVIEW", mcq_studio.MCQ_REVIEW_SYSTEM)


class StandaloneGateTests(unittest.TestCase):
    def test_parse_rejects_incomplete_stem_and_explanation(self):
        profile = exam_profiles.load_profile("professional-cert")
        chunk = {"chunk_id": "c1", "text": "Photosynthesis converts light energy into chemical energy in chloroplasts.",
                 "kind": "prose"}
        bad_stem = _item(
            question="According to the passage, what does photosynthesis convert light energy into?",
            source_quote="Photosynthesis converts light energy into chemical energy in chloroplasts.",
        )
        parsed = mcq_studio.parse_chunk_reply(json.dumps({"items": [bad_stem]}), chunk, profile)
        self.assertEqual(parsed["items"], [])
        self.assertIn("source_reference", parsed["errors"])
        bad_exp = _item(
            explanation="The source says photosynthesis converts light energy into chemical energy.",
            source_quote="Photosynthesis converts light energy into chemical energy in chloroplasts.",
        )
        parsed2 = mcq_studio.parse_chunk_reply(json.dumps({"items": [bad_exp]}), chunk, profile)
        self.assertEqual(parsed2["items"], [])
        self.assertIn("explanation_source_reference", parsed2["errors"])
        bad_option = _item(
            options=["Stroma", "Thylakoid membranes", "Cytoplasm",
                     "Mitochondrial matrix a. one b. two c. three d. four"],
        )
        parsed3 = mcq_studio.parse_chunk_reply(json.dumps({"items": [bad_option]}), chunk, profile)
        self.assertEqual(parsed3["items"], [])
        self.assertIn("embedded_options", parsed3["errors"])
        bad_marks = _item(question="Where do the light reactions occur (+2, -0.5) in a plant cell?")
        parsed4 = mcq_studio.parse_chunk_reply(json.dumps({"items": [bad_marks]}), chunk, profile)
        self.assertEqual(parsed4["items"], [])
        self.assertIn("scoring_artifact", parsed4["errors"])
        self.assertEqual(
            mcq_standalone.text_artifact_issue("Which gas is used? (+1) mark the best option", role="stem"),
            "scoring_artifact",
        )
        self.assertEqual(
            mcq_standalone.text_artifact_issue(
                "Inculcate compassion. Question Number: 80 Question Id: 953357298684", role="stem",
            ),
            "exam_metadata_artifact",
        )
        self.assertEqual(
            mcq_standalone.text_artifact_issue("Option Shuffling: Yes Is Question Mandatory: No", role="stem"),
            "exam_metadata_artifact",
        )

    def test_catalog_explanation_builder_is_clean(self):
        payload = catalog_supply._explanation_for_catalog(
            "The source states that the light reactions occur on the thylakoid membranes and release oxygen.",
            ["Stroma", "Thylakoid membranes", "Cytoplasm", "Nucleus"],
            1,
        )
        parts = [payload["core"], payload["takeaway"]] + list(payload["option_notes"])
        for part in parts:
            self.assertIsNone(mcq_standalone.standalone_issue(part, role="explanation"), part)
        self.assertNotIn("source", " ".join(payload["option_notes"]).lower())
        self.assertNotIn("source passage", " ".join(parts).lower())

    def test_prepare_catalog_item_drops_non_standalone_items(self):
        doc = {"id": 9, "slug": "doc", "title": "Notes", "source_label": "Notes", "license": "test"}
        chunk = {"chunk_id": "c1", "text": "Photosynthesis converts light energy into chemical energy in chloroplasts."}
        profile = catalog_supply._catalog_profile({"id": 1, "title": "Biology", "slug": "biology"}, "school-9-10")
        clean = _item(
            question="What does photosynthesis convert light energy into?",
            options=["Chemical energy", "Sound energy", "Nuclear energy", "Kinetic energy"],
            answer=0,
            explanation=(
                "Photosynthesis converts light energy into chemical energy in chloroplasts, while sound, "
                "nuclear and kinetic energy are other energy forms that are not converted."
            ),
            source_quote="Photosynthesis converts light energy into chemical energy in chloroplasts.",
        )
        self.assertIsNotNone(catalog_supply._prepare_catalog_item(clean, doc=doc, chunk=chunk, profile=profile))
        bad = dict(clean, question="According to the passage, what does photosynthesis convert light energy into?")
        self.assertIsNone(catalog_supply._prepare_catalog_item(bad, doc=doc, chunk=chunk, profile=profile))
        marked = dict(clean, question=clean["question"] + " (+2, -0.5)")
        self.assertIsNone(catalog_supply._prepare_catalog_item(marked, doc=doc, chunk=chunk, profile=profile))
        embedded = dict(clean, options=[
            "Chemical energy", "Sound energy", "Nuclear energy",
            "Kinetic energy a. one b. two c. three d. four",
        ])
        self.assertIsNone(catalog_supply._prepare_catalog_item(embedded, doc=doc, chunk=chunk, profile=profile))

    def test_review_pass_rejects_exam_paper_artifacts(self):
        profile = {"id": "custom", "options_count": 4, "min_quality": 45,
                   "formats": {"single_best": 1.0}, "difficulty": {"medium": 1},
                   "cognitive": {"recall": 1}}
        chunk = {"chunk_id": "c1",
                 "text": "Photosynthesis converts light energy into chemical energy in chloroplasts."}
        item = _item(question="What does photosynthesis convert light energy into? (+2, -0.5)")
        pass_reply = {"reviews": [{"index": 0, "verdict": "pass", "score": 92, "issues": []}]}
        result = mcq_studio.apply_review_reply(json.dumps(pass_reply), [item], chunk, profile)
        self.assertEqual(result["items"], [])
        self.assertEqual(result["rejected"][0]["reason"], "review_scoring_artifact")

    def test_repair_validation_rejects_non_standalone_fix(self):
        item = {
            "id": 1, "format": "single_best", "stem": "Old stem?",
            "options": ["A", "B", "C", "D"], "answer": 0, "explanation": {"core": "Old."},
        }
        fixed = {
            "question": "According to the source, what is photosynthesis?",
            "options": ["Chemical energy", "Sound energy", "Nuclear energy", "Kinetic energy"],
            "answer": 0,
            "explanation": "Photosynthesis converts light energy into chemical energy.",
        }
        with self.assertRaises(catalog_repair.RepairError) as ctx:
            catalog_repair.validate_fixed_item(
                fixed, item=item,
                context={"sources": [], "points": [], "other_items": [], "existing_fps": set(),
                         "topic": {"id": 1, "title": "Biology", "slug": "biology"}},
            )
        self.assertEqual(ctx.exception.code, "not_self_contained")

    def test_fix_rejects_exam_paper_artifacts_in_corrected_item(self):
        item = {
            "id": 1, "format": "single_best", "stem": "Old stem?",
            "options": ["A", "B", "C", "D"], "answer": 0, "explanation": {"core": "Old."},
        }
        base_fixed = {
            "question": "What is photosynthesis?",
            "options": ["Chemical energy", "Sound energy", "Nuclear energy", "Kinetic energy"],
            "answer": 0,
            "explanation": "Photosynthesis converts light energy into chemical energy.",
        }
        context = {"sources": [], "points": [], "other_items": [], "existing_fps": set(),
                   "topic": {"id": 1, "title": "Biology", "slug": "biology"}}
        marked = dict(base_fixed, question="What is photosynthesis (+2, -0.5)?")
        with self.assertRaises(catalog_repair.RepairError) as ctx:
            catalog_repair.validate_fixed_item(marked, item=item, context=context)
        self.assertEqual(ctx.exception.code, "scoring_artifact")
        embedded = dict(base_fixed, options=[
            "Chemical energy", "Sound energy", "Nuclear energy",
            "Kinetic energy a. one b. two c. three d. four",
        ])
        with self.assertRaises(catalog_repair.RepairError) as ctx2:
            catalog_repair.validate_fixed_item(embedded, item=item, context=context)
        self.assertEqual(ctx2.exception.code, "embedded_options")
        arrangement = dict(base_fixed, question=(
            "Parts of a sentence are given below in jumbled order. Arrange the parts in "
            "the correct order to form a meaningful sentence."
        ), options=["beginning in the 19th century", "was long a mystery, and",
                    "the origin of the Moon", "three competing theories emerged to solve it"])
        with self.assertRaises(catalog_repair.RepairError) as ctx3:
            catalog_repair.validate_fixed_item(arrangement, item=item, context=context)
        self.assertEqual(ctx3.exception.code, "misplaced_rearrangement_parts")

    def test_review_rejects_incomplete_fix_and_accepts_complete_pass(self):
        profile = {"id": "custom", "options_count": 4, "min_quality": 45, "formats": {"single_best": 1.0},
                   "difficulty": {"medium": 1}, "cognitive": {"recall": 1}}
        chunk = {"chunk_id": "c1",
                 "text": "Photosynthesis converts light energy into chemical energy in chloroplasts."}
        item = _item(source_quote="Photosynthesis converts light energy into chemical energy in chloroplasts.")
        item["fingerprint"] = quiz_packs.fingerprint({"question": item["question"], "options": item["options"]})
        pass_reply = {"reviews": [{"index": 0, "verdict": "pass", "score": 92, "issues": []}]}
        kept = mcq_studio.apply_review_reply(json.dumps(pass_reply), [item], chunk, profile)
        self.assertEqual(len(kept["items"]), 1)
        self.assertIn("expert_reviewed", kept["items"][0]["flags"])
        bad_fix = {
            "reviews": [{
                "index": 0, "verdict": "fix", "score": 90, "issues": ["source_reference"],
                "fixed": {
                    "question": "According to the passage, what does photosynthesis convert light energy into?",
                    "options": ["Chemical energy", "Sound energy", "Nuclear energy", "Kinetic energy"],
                    "answer": 0,
                    "explanation": "Photosynthesis converts light energy into chemical energy in chloroplasts.",
                    "source_quote": "Photosynthesis converts light energy into chemical energy in chloroplasts.",
                },
            }]
        }
        out = mcq_studio.apply_review_reply(json.dumps(bad_fix), [item], chunk, profile)
        self.assertEqual(out["items"], [])
        self.assertTrue(any(r["reason"] == "review_fix_not_self_contained" for r in out["rejected"]))

    def test_public_slug_prefers_stored_slug(self):
        stem, options = "A fresh rewritten question?", ["A", "B", "C", "D"]
        fallback = mcq_public.fallback_slug(stem, options)
        self.assertEqual(mcq_public.public_slug_for_item(stem, options, stored_slug="old-question-slug"),
                         "old-question-slug")
        row = {"stem": stem, "options": options, "payload": {"public_slug": "old-question-slug"}}
        self.assertEqual(mcq_public.public_slug_for_row(row), "old-question-slug")
        self.assertEqual(mcq_public.public_slug_for_item(stem, options), fallback)


class CatalogQualityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")
        tenant.activate("public", None)
        history_db.init_db()
        catalog_seed.ensure_catalog(force=True)

    def setUp(self):
        tenant.activate("public", None)
        self._env = {k: os.environ.get(k) for k in (
            "ZIVO_CATALOG_QUALITY_AUDIT", "ZIVO_CATALOG_QUALITY_REPAIR_PER_TICK",
        )}
        os.environ["ZIVO_CATALOG_QUALITY_AUDIT"] = "1"
        os.environ["ZIVO_CATALOG_QUALITY_REPAIR_PER_TICK"] = "5"
        self.slug = "qa-standalone-" + uuid.uuid4().hex[:10]
        self.item_ids = []
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                srow = conn.execute("SELECT id FROM catalog.subjects WHERE slug = 'science' LIMIT 1").fetchone()
                if not srow:
                    srow = conn.execute(
                        "INSERT INTO catalog.subjects (slug, title, ord) VALUES ('science', 'Science', 99) RETURNING id"
                    ).fetchone()
                trow = conn.execute(
                    "INSERT INTO catalog.topics (slug, title, subject_id, scope_summary, status, ord) "
                    "VALUES (%s, 'QA Standalone', %s, 'QA topic', 'active', 999) RETURNING id",
                    (self.slug, int(srow["id"])),
                ).fetchone()
                self.topic_id = int(trow["id"])

    def tearDown(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                reps = conn.execute(
                    "SELECT id FROM catalog.item_reports WHERE item_id = ANY(%s::bigint[])",
                    (self.item_ids or [0],),
                ).fetchall()
                ids = [int(r["id"]) for r in reps]
                if ids:
                    tasks = conn.execute(
                        "SELECT id FROM catalog.agent_tasks WHERE kind = 'report_triage' "
                        "AND (target->>'report_id')::bigint = ANY(%s::bigint[])", (ids,),
                    ).fetchall()
                    tids = [int(t["id"]) for t in tasks]
                    if tids:
                        conn.execute("DELETE FROM public.eta_jobs WHERE dedupe_key = ANY(%s)",
                                     (["catalog_task:%d" % t for t in tids],))
                        conn.execute("DELETE FROM catalog.agent_tasks WHERE id = ANY(%s::bigint[])", (tids,))
                    try:
                        conn.execute("DELETE FROM catalog.item_revisions WHERE report_id = ANY(%s::bigint[])", (ids,))
                    except Exception:
                        pass
                    conn.execute("DELETE FROM catalog.item_reports WHERE id = ANY(%s::bigint[])", (ids,))
                conn.execute("DELETE FROM catalog.items WHERE topic_id = %s", (self.topic_id,))
                conn.execute("DELETE FROM catalog.topics WHERE id = %s", (self.topic_id,))
        for key, val in self._env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val

    def _make_item(self, *, stem, explanation, options=None, answer_idx=0):
        options = options or ["Chemical energy", "Sound energy", "Nuclear energy", "Kinetic energy"]
        fp = quiz_packs.fingerprint({"question": stem, "options": options})
        expl = {
            "core": explanation,
            "option_notes": [
                ("Correct - %s." if i == answer_idx else "Incorrect - %s.") % o
                for i, o in enumerate(options)
            ],
            "takeaway": explanation,
        }
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                row = conn.execute(
                    "INSERT INTO catalog.items (fingerprint, topic_id, format, stem, options, answer, "
                    "explanation, payload, source_ref, difficulty, cognitive, status, quality) "
                    "VALUES (%s, %s, 'single_best', %s, %s, %s, %s, %s, '{}'::jsonb, 'medium', 'recall', "
                    "'approved', 80) RETURNING id",
                    (fp, self.topic_id, stem, history_db._jsonb(options), history_db._jsonb(int(answer_idx)),
                     history_db._jsonb(expl), history_db._jsonb({"passage": _item()["passage"]})),
                ).fetchone()
        iid = int(row["id"])
        self.item_ids.append(iid)
        return iid

    def test_planner_fixes_explanation_deterministically_and_queues_stem_repairs(self):
        explain_id = self._make_item(
            stem="What does photosynthesis convert light energy into?",
            explanation="The source states that photosynthesis converts light energy into chemical energy.",
        )
        stem_id = self._make_item(
            stem="According to the passage, what is photosynthesis?",
            explanation="Photosynthesis converts light energy into chemical energy.",
        )
        with history_db._raw_connect("public") as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT id, topic_id, format, stem, options, answer, explanation, source_ref, "
                "payload, status, quality, fingerprint FROM catalog.items "
                "WHERE id = ANY(%s::bigint[])", ([explain_id, stem_id],),
            ).fetchall()]
            with conn.transaction():
                with mock.patch.object(
                    catalog_quality, "_coarse_candidates", return_value=rows,
                ):
                    plan = catalog_quality.plan_audit_repairs(conn)
        self.assertEqual(int(plan.get("fixed") or 0), 1, plan)
        self.assertEqual(int(plan.get("enqueued") or 0), 1, plan)
        with history_db._raw_connect("public") as conn:
            expl_row = dict(conn.execute("SELECT explanation, status FROM catalog.items WHERE id = %s",
                                         (explain_id,)).fetchone())
            stem_row = dict(conn.execute("SELECT status FROM catalog.items WHERE id = %s",
                                         (stem_id,)).fetchone())
            report = conn.execute(
                "SELECT * FROM catalog.item_reports WHERE item_id = %s AND reporter_ref = %s",
                (stem_id, catalog_quality.AUDIT_REPORTER),
            ).fetchone()
            task = conn.execute(
                "SELECT * FROM catalog.agent_tasks WHERE kind = 'report_triage' "
                "AND (target->>'item_id')::bigint = %s ORDER BY id DESC LIMIT 1", (stem_id,),
            ).fetchone()
        self.assertEqual(expl_row["status"], "approved")
        core = str(expl_row["explanation"].get("core") or "")
        self.assertNotIn("source", core.lower())
        self.assertIn("Photosynthesis converts light energy", core)
        self.assertEqual(stem_row["status"], "quarantined")
        self.assertIsNotNone(report)
        self.assertEqual(int(report["item_id"]), stem_id)
        self.assertIn("completeness", str(report["note"]))
        self.assertIsNotNone(task)
        self.assertEqual(str(task["status"]), "queued")

    def test_audit_report_repairs_in_place_and_preserves_public_slug(self):
        item_id = self._make_item(
            stem="According to the passage, what does photosynthesis convert light energy into?",
            explanation="Photosynthesis converts light energy into chemical energy in chloroplasts.",
        )
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.items SET payload = %s WHERE id = %s",
                    (history_db._jsonb({"public_slug": "old-photosynthesis-slug"}), item_id),
                )
        with history_db._raw_connect("public") as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT id, topic_id, format, stem, options, answer, explanation, source_ref, "
                "payload, status, quality, fingerprint FROM catalog.items WHERE id = %s", (item_id,),
            ).fetchall()]
            with conn.transaction():
                with mock.patch.object(catalog_quality, "_coarse_candidates", return_value=rows):
                    plan = catalog_quality.plan_audit_repairs(conn)
                task = conn.execute(
                    "SELECT id FROM catalog.agent_tasks WHERE kind = 'report_triage' "
                    "AND (target->>'item_id')::bigint = %s ORDER BY id DESC LIMIT 1", (item_id,),
                ).fetchone()
        self.assertEqual(int(plan.get("enqueued") or 0), 1, plan)
        reply = {
            "action": "fix",
            "issue": "source_reference",
            "confidence": 0.95,
            "reasoning": "The stem refers to a passage the learner cannot see.",
            "summary": "Rewrote the question as a complete standalone item.",
            "fixed": {
                "question": "What does photosynthesis convert light energy into?",
                "options": ["Chemical energy", "Sound energy", "Nuclear energy", "Kinetic energy"],
                "answer": 0,
                "explanation": (
                    "Photosynthesis converts light energy into chemical energy in chloroplasts, "
                    "while the other options name other energy forms."
                ),
                "source_quote": "",
                "passage": _item()["passage"],
            },
        }
        import tutor_harness
        with mock.patch.object(tutor_harness, "pi_mcq_repair_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_repair",
                               return_value={"text": json.dumps(reply), "usage": {}}):
            result = catalog_repair.handle_report_triage({"task_id": int(task["id"])})
        self.assertEqual(result.get("action"), "fixed", result)
        with history_db._raw_connect("public") as conn:
            row = dict(conn.execute(
                "SELECT stem, status, payload, explanation, source_ref, fingerprint "
                "FROM catalog.items WHERE id = %s", (item_id,),
            ).fetchone())
            report = dict(conn.execute(
                "SELECT status, resolution FROM catalog.item_reports WHERE item_id = %s "
                "AND reporter_ref = %s ORDER BY id DESC LIMIT 1",
                (item_id, catalog_quality.AUDIT_REPORTER),
            ).fetchone())
        self.assertEqual(row["status"], "approved")
        self.assertEqual(row["stem"], "What does photosynthesis convert light energy into?")
        self.assertIsNone(mcq_standalone.standalone_issue(row["stem"], role="stem"))
        self.assertEqual(row["payload"].get("public_slug"), "old-photosynthesis-slug")
        self.assertEqual(report["resolution"], "auto_fixed")

    def test_quality_goal_sweep_rebuilds_malformed_notes(self):
        item_id = self._make_item(
            stem="What does photosynthesis convert light energy into?",
            explanation=(
                "Photosynthesis converts light energy into chemical energy. Sound energy is not produced "
                "during photosynthesis. Nuclear energy is not released by photosynthesis. Kinetic energy "
                "is not the stored form of energy in glucose."
            ),
        )
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.items SET explanation = %s WHERE id = %s",
                    (history_db._jsonb({
                        "core": (
                            "Photosynthesis converts light energy into chemical energy. Sound energy is not "
                            "produced during photosynthesis. Nuclear energy is not released by photosynthesis. "
                            "Kinetic energy is not the stored form of energy in glucose."
                        ),
                        "takeaway": "S.P.",
                        "option_notes": [
                            "Incorrect - S.P.", "Correct - = 6 ways.",
                            "Incorrect - S.P.", "Correct - S.P.",
                        ],
                    }), item_id),
                )
        with history_db._raw_connect("public") as conn:
            before = catalog_quality.quality_goal_report(conn)
            self.assertFalse(before["achieved"])
            flagged = {row["id"] for row in before["flagged"]}
            self.assertIn(item_id, flagged)
            with conn.transaction():
                result = catalog_quality.plan_quality_goal_sweep(conn, batch=5000)
            self.assertGreaterEqual(int(result.get("fixed") or 0), 1, result)
            row = dict(conn.execute(
                "SELECT format, stem, options, answer, explanation, payload "
                "FROM catalog.items WHERE id = %s", (item_id,),
            ).fetchone())
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        checked = mcq_eval.evaluate_item({
            "question_format": row["format"], "question": row["stem"],
            "options": row["options"], "answer": row["answer"],
            "explanation": row["explanation"], "passage": payload.get("passage") or "",
        }, require_passage=True)
        self.assertTrue(checked["ready"], checked)
        with history_db._raw_connect("public") as conn:
            after = catalog_quality.quality_goal_report(conn)
        self.assertTrue(after["achieved"], after.get("flagged"))

    def test_artifact_items_are_audited_fixed_or_quarantined(self):
        marks_id = self._make_item(
            stem="What is the value of 2 + 2 (+2, -0.5) in this calculation?",
            explanation="2 + 2 equals 4, while the other options are incorrect.",
        )
        broken_id = self._make_item(
            stem="Arrange the parts in (+2, -0.5) the correct order to form a meaningful sentence.",
            options=[
                "throughout the past century",
                "the use of animal research",
                "and it continues to be used",
                "in the field of scientific and medical advancements a. aecdb b. ecdba c. adebc d. edcba",
            ],
            explanation="The correct order is aecdb, while the other orders are incorrect.",
        )
        with history_db._raw_connect("public") as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT id, topic_id, format, stem, options, answer, explanation, source_ref, "
                "payload, status, quality, fingerprint FROM catalog.items WHERE id = ANY(%s::bigint[]) "
                "ORDER BY id", ([marks_id, broken_id],),
            ).fetchall()]
            self.assertEqual(catalog_quality.audit_item(rows[0])["stem"], ["scoring_artifact"])
            self.assertTrue(any("embedded_options" in c for c in catalog_quality.audit_item(rows[1])["options"]))
            with conn.transaction():
                with mock.patch.object(catalog_quality, "_coarse_candidates", return_value=rows):
                    plan = catalog_quality.plan_audit_repairs(conn)
        self.assertEqual(int(plan.get("fixed") or 0), 1, plan)
        self.assertEqual(int(plan.get("enqueued") or 0), 1, plan)
        self.assertEqual(int(plan.get("flagged") or 0), 1, plan)
        with history_db._raw_connect("public") as conn:
            fixed_row = conn.execute("SELECT stem, status FROM catalog.items WHERE id = %s", (marks_id,)).fetchone()
            broken_row = conn.execute("SELECT status FROM catalog.items WHERE id = %s", (broken_id,)).fetchone()
        self.assertEqual(str(fixed_row["status"]), "approved")
        self.assertNotIn("(+2", str(fixed_row["stem"]))
        self.assertEqual(str(broken_row["status"]), "quarantined")

    def test_coarse_candidates_include_structural_artifacts(self):
        item_id = self._make_item(
            stem="Arrange the parts in (+2, -0.5) the correct order to form a meaningful sentence.",
            options=[
                "throughout the past century",
                "the use of animal research",
                "and it continues to be used",
                "in the field of scientific and medical advancements a. aecdb b. ecdba c. adebc d. edcba",
            ],
            explanation="The correct order is aecdb.",
        )
        parts_id = self._make_item(
            stem=(
                "Parts of a sentence are given below in jumbled order. Arrange the parts in "
                "the correct order to form a meaningful sentence."
            ),
            options=[
                "beginning in the 19th century",
                "was long a mystery, and",
                "the origin of the Moon",
                "three competing theories emerged to solve it",
            ],
            explanation="The parts must be arranged into a meaningful sentence.",
        )
        with history_db._raw_connect("public") as conn:
            rows = catalog_quality._coarse_candidates(conn, limit=200)
        ids = {int(r["id"]) for r in rows}
        self.assertIn(item_id, ids)
        self.assertIn(parts_id, ids)

    def test_misplaced_sentence_parts_are_quarantined_by_quality_audit(self):
        item_id = self._make_item(
            stem=(
                "Parts of a sentence are given below in jumbled order. Arrange the parts in "
                "the correct order to form a meaningful sentence."
            ),
            options=[
                "beginning in the 19th century",
                "was long a mystery, and",
                "the origin of the Moon",
                "three competing theories emerged to solve it",
            ],
            explanation="The parts must be arranged into a meaningful sentence.",
        )
        with history_db._raw_connect("public") as conn:
            row = dict(conn.execute(
                "SELECT id, topic_id, format, stem, options, explanation, source_ref, "
                "payload, status, quality, fingerprint FROM catalog.items WHERE id = %s", (item_id,)
            ).fetchone())
            audit = catalog_quality.audit_item(row)
            self.assertIn("structure:misplaced_rearrangement_parts", audit["options"])
            with conn.transaction():
                with mock.patch.object(catalog_quality, "_coarse_candidates", return_value=[row]):
                    plan = catalog_quality.plan_audit_repairs(conn)
            status = conn.execute(
                "SELECT status FROM catalog.items WHERE id = %s", (item_id,)
            ).fetchone()["status"]
        self.assertEqual(int(plan.get("enqueued") or 0), 1, plan)
        self.assertEqual(str(status), "quarantined")

    def test_valid_verbal_previous_year_item_is_retopiced(self):
        item_id = self._make_item(
            stem=(
                "Parts of a sentence are given below in jumbled order. Arrange the parts in "
                "the correct order to form a meaningful sentence: (O) as it was the last one "
                "(P) the city was quiet (Q) of the evening (R) when the bell rang (S) and everyone left"
            ),
            options=["SRPOQ", "PSORQ", "POQRS", "SROPQ"],
            explanation="SRPOQ forms a meaningful sentence, while the other orders are incorrect.",
        )
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.items SET source_ref = %s WHERE id = %s",
                    (history_db._jsonb({"kind": "previous_year"}), item_id),
                )
            with conn.transaction():
                with mock.patch.object(catalog_quality, "_coarse_candidates", return_value=[]):
                    plan = catalog_quality.plan_audit_repairs(conn)
            row = dict(conn.execute(
                "SELECT i.topic_id, t.slug, s.slug AS subject_slug FROM catalog.items i "
                "JOIN catalog.topics t ON t.id = i.topic_id "
                "JOIN catalog.subjects s ON s.id = t.subject_id WHERE i.id = %s", (item_id,)
            ).fetchone())
            revision = conn.execute(
                "SELECT issue FROM catalog.item_revisions WHERE item_id = %s ORDER BY id DESC LIMIT 1",
                (item_id,),
            ).fetchone()
            with conn.transaction():
                conn.execute("DELETE FROM catalog.items WHERE id = %s", (item_id,))
                conn.execute(
                    "DELETE FROM catalog.topics WHERE slug = 'previous-year-verbal-ability' "
                    "AND NOT EXISTS (SELECT 1 FROM catalog.items WHERE topic_id = catalog.topics.id)"
                )
                conn.execute("DELETE FROM catalog.item_revisions WHERE item_id = %s", (item_id,))
        self.assertEqual(int(plan.get("retopiced") or 0), 1, plan)
        self.assertEqual(row["slug"], "previous-year-verbal-ability")
        self.assertEqual(row["subject_slug"], "verbal-ability")
        self.assertIsNotNone(revision)
        self.assertEqual(revision["issue"], "verbal_topic_routing")

    def test_scan_reports_flagged_items_without_changing_them(self):
        bad_id = self._make_item(
            stem="The source states the answer. Which option is correct?",
            explanation="The source says the answer is chemical energy.",
        )
        with history_db._raw_connect("public") as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT id, topic_id, format, stem, options, answer, explanation, source_ref, "
                "payload, status, quality, fingerprint FROM catalog.items WHERE id = %s",
                (bad_id,),
            ).fetchall()]
            with mock.patch.object(
                catalog_quality, "_coarse_candidates", return_value=rows,
            ):
                scan = catalog_quality.scan_self_contained(conn, limit=1000)
        self.assertEqual(int(scan.get("flagged") or 0), 1)
        self.assertTrue(any(s["id"] == bad_id for s in scan["sample"]))
        with history_db._raw_connect("public") as conn:
            row = conn.execute("SELECT status FROM catalog.items WHERE id = %s", (bad_id,)).fetchone()
        self.assertEqual(str(row["status"]), "approved")


if __name__ == "__main__":
    unittest.main()
