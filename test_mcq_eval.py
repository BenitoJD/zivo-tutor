#!/usr/bin/env python3
"""Tests for the deterministic MCQ quality rubric, golden fixtures and pipeline gates."""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import catalog_repair  # noqa: E402
import catalog_supply  # noqa: E402
import catalog_verify  # noqa: E402
import exam_profiles  # noqa: E402
import mcq_eval  # noqa: E402
import mcq_formats  # noqa: E402
import mcq_studio  # noqa: E402
import mcq_standalone  # noqa: E402

ROOT = Path(__file__).resolve().parent
FIXTURE = ROOT / "qa_fixtures" / "mcq_quality_eval.json"


def _case(case_id):
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for case in data["cases"]:
        if case["id"] == case_id:
            return case
    raise KeyError(case_id)


class MCQEvaluationFixtureTests(unittest.TestCase):
    def test_golden_fixture_passes_all_expectations(self):
        data = json.loads(FIXTURE.read_text(encoding="utf-8"))
        report = mcq_eval.run_fixture(data["cases"])
        self.assertTrue(report["ok"], [
            (entry["id"], entry["mismatches"])
            for entry in report["cases"] if not entry["passed"]
        ])
        self.assertEqual(report["failed"], 0)
        self.assertGreaterEqual(report["passed"], 20)

    def test_good_items_are_ready_and_bad_items_are_blocked(self):
        data = json.loads(FIXTURE.read_text(encoding="utf-8"))
        for case in data["cases"]:
            result = mcq_eval.evaluate_item(
                case["item"], require_passage=bool(case.get("require_passage")),
            )
            if case["id"].startswith("good_"):
                self.assertTrue(result["ready"], (case["id"], result["issues"]))
                self.assertGreaterEqual(result["score"], 85, case["id"])
                self.assertIn(result["grade"], ("A", "B"), case["id"])
            else:
                self.assertFalse(result["ready"], (case["id"], result))
                self.assertTrue(result["blocking_issues"], case["id"])

    def test_dimensions_and_issue_codes_are_deterministic(self):
        case = _case("good_single_best")
        first = mcq_eval.evaluate_item(case["item"])
        second = mcq_eval.evaluate_item(case["item"])
        self.assertEqual(first, second)
        for key in ("validity", "clarity", "distractors", "explanation", "passage", "style"):
            self.assertIn(key, first["dimensions"])
            self.assertGreaterEqual(first["dimensions"][key], 0)
            self.assertLessEqual(first["dimensions"][key], 100)
        self.assertEqual(first["score"], 100)
        self.assertEqual(first["issues"], [])

    def test_batch_answer_balance_and_issue_aggregation(self):
        base = _case("good_single_best")["item"]
        balanced = []
        for pos in range(4):
            options = ["Stroma", "Thylakoid membranes", "Mitochondrial matrix", "Golgi apparatus"]
            options[0], options[pos] = options[pos], options[0]
            item = dict(base, answer=pos, options=options)
            balanced.append(item)
        summary = mcq_eval.evaluate_items(balanced * 2)
        self.assertTrue(summary["answer_balance"]["balanced"], summary["answer_balance"])
        self.assertEqual(summary["count"], 8)
        self.assertEqual(summary["ready"], 8)
        skewed = [dict(base, answer=0, options=["Stroma", "Thylakoid membranes",
                                                "Mitochondrial matrix", "Golgi apparatus"]) for _ in range(8)]
        skewed_summary = mcq_eval.evaluate_items(skewed)
        self.assertFalse(skewed_summary["answer_balance"]["balanced"])
        self.assertEqual(skewed_summary["count"], 8)

    def test_structural_artifacts_and_quality_flaws_are_distinct(self):
        expectations = {
            "bad_answer_length_cue": "answer_length_cue",
            "bad_overlapping_options": "overlapping_options",
            "bad_weak_explanation": "weak_explanation",
            "bad_unfocused_stem": "unfocused_stem",
            "bad_scoring_artifact": "scoring_artifact",
            "bad_embedded_options": "embedded_options",
            "bad_misplaced_sentence_parts": "misplaced_rearrangement_parts",
            "bad_negative_stem": "negative_stem",
            "bad_missing_distractor_analysis": "explanation_missing_distractor_analysis",
        }
        for case_id, issue in expectations.items():
            case = _case(case_id)
            result = mcq_eval.evaluate_item(case["item"])
            self.assertIn(issue, result["issues"], (case_id, result["issues"]))
            self.assertIn(issue, result["blocking_issues"], case_id)

    def test_evaluator_handles_invalid_shapes_without_crashing(self):
        result = mcq_eval.evaluate_item(None)
        self.assertFalse(result["ok"])
        self.assertEqual(result["issues"], ["item_not_object"])
        result2 = mcq_eval.evaluate_item({"question": "", "options": [], "answer": 0, "explanation": ""})
        self.assertFalse(result2["ready"])
        self.assertIn("validation_error", result2["issues"])

    def test_option_note_builder_creates_distinct_aligned_notes(self):
        core = (
            "The light-dependent reactions occur on the thylakoid membranes and release oxygen. "
            "The stroma hosts the Calvin cycle, the mitochondrial matrix produces ATP during respiration, "
            "and the Golgi apparatus packages proteins."
        )
        options = ["Stroma", "Thylakoid membranes", "Mitochondrial matrix", "Golgi apparatus"]
        payload = catalog_supply._explanation_for_catalog(core, options, 1)
        notes = payload["option_notes"]
        self.assertEqual(len(notes), 4)
        self.assertTrue(notes[1].startswith("Correct - "))
        for idx in (0, 2, 3):
            self.assertTrue(notes[idx].startswith("Incorrect - "), notes)
        bodies = [mcq_eval.note_body(note) for note in notes]
        self.assertEqual(len(set(bodies)), 4)
        evaluated = mcq_eval.evaluate_item({
            "question": "Where do the light-dependent reactions occur?",
            "options": options, "answer": 1, "explanation": payload,
            "question_format": "single_best",
        })
        self.assertTrue(evaluated["ready"], evaluated)
        self.assertEqual(evaluated["option_note_issues"], [])


    def test_structured_fixed_order_items_require_complete_option_notes(self):
        case = _case("good_statement_based")["item"]
        stem = case["question"]
        core = case["explanation"]
        broken = {
            "question": stem, "options": case["options"], "answer": 0,
            "question_format": "statement_based",
            "explanation": {
                "core": core, "takeaway": "Only statement 1 is correct.",
                "option_notes": ["Correct - Statement 1 is correct.", "", "", ""],
            },
        }
        result = mcq_eval.evaluate_item(broken)
        self.assertFalse(result["ready"])
        self.assertIn("missing_option_notes", result["blocking_issues"])
        payload = catalog_supply._explanation_for_catalog(
            core, case["options"], 0, fmt="statement_based", stem=stem,
        )
        self.assertEqual(len(payload["option_notes"]), 4)
        fixed = dict(broken, explanation=payload)
        checked = mcq_eval.evaluate_item(fixed)
        self.assertTrue(checked["ready"], checked)
        self.assertEqual(checked["option_note_issues"], [])

    def test_option_builder_preserves_initials_and_complete_sentences(self):
        core = (
            "S.P. Charan and Malavika performed on the main stage, so this is the correct pair. "
            "Kandula Durgesh and Vangalapudi Anitha were the ministers who declared the festival open, "
            "not main-stage performers. S.S. Rawat and M. Abhishikth Kishore were officials attending "
            "the opening ceremony. P.G.V.R. Naidu and K. Tanusha were an MLA and a visitor, respectively."
        )
        options = [
            "S.S. Rawat and M. Abhishikth Kishore",
            "S.P. Charan and Malavika",
            "P.G.V.R. Naidu and K. Tanusha",
            "Kandula Durgesh and Vangalapudi Anitha",
        ]
        payload = catalog_supply._explanation_for_catalog(core, options, 1)
        self.assertIn("S.P. Charan and Malavika performed on the main stage", payload["takeaway"])
        self.assertTrue(all(note.strip() for note in payload["option_notes"]))
        self.assertNotIn("Incorrect - S.P.", payload["option_notes"])
        evaluated = mcq_eval.evaluate_item({
            "question": "Which performers took the main stage on the opening day?",
            "options": options, "answer": 1, "explanation": payload,
            "question_format": "single_best",
        })
        self.assertTrue(evaluated["ready"], evaluated)
        self.assertEqual(evaluated["option_note_issues"], [])

    def test_style_fragments_and_missing_passage_are_blocking(self):
        base = dict(_case("good_single_best")["item"])
        notes = [
            "Correct - Thylakoid membranes host the light-dependent reactions.",
            "Incorrect - The stroma hosts the Calvin cycle.",
            "Incorrect - The mitochondrial matrix powers respiration.",
            "Incorrect - The Golgi apparatus packages proteins.",
        ]
        bad_notes = list(notes)
        bad_notes[0] = "Incorrect \u2014 it is not supported."
        bad_notes[1] = "Correct - = 6 ways."
        broken = dict(base, explanation={
            "core": base["explanation"],
            "takeaway": "S.P.",
            "option_notes": bad_notes,
        })
        result = mcq_eval.evaluate_item(broken, require_passage=True)
        self.assertIn("fragmented_option_notes", result["blocking_issues"])
        self.assertIn("markup_or_long_dash", result["blocking_issues"])
        self.assertIn("passage_missing", result["blocking_issues"])
        self.assertFalse(result["ready"])

    def test_match_list_builder_creates_specific_notes(self):
        core = (
            "Photosynthesis takes place in chloroplasts and aerobic respiration takes place in "
            "mitochondria, so A-1 and B-2 are correct while the other codes swap or misassign the organelles."
        )
        options = ["A-1, B-2", "A-2, B-1", "A-1, B-1", "A-2, B-2"]
        payload = catalog_supply._explanation_for_catalog(
            core, options, 0, fmt="match_list", stem="Match List-I with List-II: A. Photosynthesis, B. Respiration.",
        )
        self.assertTrue(payload["option_notes"][0].startswith("Correct - A matches 1"))
        self.assertIn("A is matched with 2 instead of 1", payload["option_notes"][1])
        evaluated = mcq_eval.evaluate_item({
            "question": "Match List-I with List-II: A. Photosynthesis, B. Respiration.",
            "options": options, "answer": 0, "explanation": payload,
            "question_format": "match_list",
        })
        self.assertTrue(evaluated["ready"], evaluated)


class PipelineQualityGateTests(unittest.TestCase):
    def _profile(self):
        profile = exam_profiles.load_profile("professional-cert")
        profile["min_quality"] = 45
        profile["formats"] = {"single_best": 1.0}
        return profile

    def _chunk(self):
        return {
            "chunk_id": "eval-chunk",
            "text": "ATP and NADPH carry energy to the Calvin cycle. Glucose and oxygen are not carriers.",
            "kind": "prose",
        }

    def _parse_item(self, case_id, source_quote):
        case = _case(case_id)
        item = dict(case["item"])
        item.update({
            "source_quote": source_quote,
            "topic": "Photosynthesis",
            "cognitive_level": "conceptual",
            "difficulty": "medium",
            "concept_id": "c1",
        })
        return item

    def test_generation_parse_rejects_harmful_item_writing_flaws(self):
        profile = self._profile()
        chunk = self._chunk()
        quote = "ATP and NADPH carry energy to the Calvin cycle."
        for case_id, expected in (
            ("bad_overlapping_options", "overlapping_options"),
            ("bad_unfocused_stem", "unfocused_stem"),
            ("bad_weak_explanation", "weak_explanation"),
        ):
            item = self._parse_item(case_id, quote)
            parsed = mcq_studio.parse_chunk_reply(
                json.dumps({"concepts": [{"id": "c1", "label": "Energy carriers"}], "items": [item]}),
                chunk, profile,
            )
            self.assertEqual(parsed["items"], [], case_id)
            self.assertIn(expected, parsed["errors"], (case_id, parsed))

    def test_review_and_verify_pass_paths_catch_deterministic_flaws(self):
        case = _case("bad_overlapping_options")
        base = _case("good_single_best")["item"]
        item = dict(case["item"], source_quote="ATP and NADPH carry energy to the Calvin cycle.",
                    passage="ATP and NADPH carry energy to the Calvin cycle. Glucose and oxygen are products, not carriers.")
        profile = self._profile()
        chunk = self._chunk()
        review_reply = {"reviews": [{"index": 0, "verdict": "pass", "score": 95, "issues": []}]}
        reviewed = mcq_studio.apply_review_reply(json.dumps(review_reply), [item], chunk, profile)
        self.assertEqual(reviewed["items"], [])
        self.assertEqual(reviewed["rejected"][0]["reason"], "review_overlapping_options")

        verify_item = dict(base, format="single_best", question=case["item"]["question"],
                           options=case["item"]["options"], answer=case["item"]["answer"],
                           explanation=case["item"]["explanation"], source_quote=item["source_quote"])
        verify_reply = {"verifications": [{
            "index": 0, "verdict": "pass", "issues": [], "confidence": 0.95, "score": 95,
            "rubric": {"answer": 95, "distractors": 90, "clarity": 95,
                       "explanation": 90, "format": 95, "passage": 90},
            "evidence": "Checked.",
        }]}
        verified = catalog_verify.apply_verify_reply(
            json.dumps(verify_reply), [verify_item],
            source_text="ATP and NADPH carry energy to the Calvin cycle. Glucose and oxygen are not carriers.",
            profile=profile,
        )
        self.assertEqual(verified["items"], [])
        self.assertTrue(verified["rejected"][0]["reason"].startswith("verify_"))

    def test_verify_rubric_scores_are_enforced_and_stored(self):
        base = dict(
            _case("good_single_best")["item"], format="single_best",
            passage=(
                "Light-dependent reactions take place on the thylakoid membranes inside chloroplasts. "
                "They absorb light energy and split water, releasing oxygen. The reactions produce ATP "
                "and NADPH, which carry energy to the Calvin cycle in the stroma."
            ),
        )
        profile = self._profile()
        source = "Light-dependent reactions take place on the thylakoid membranes inside chloroplasts."
        reply = {"verifications": [{
            "index": 0, "verdict": "pass", "issues": [], "confidence": 0.95, "score": 95,
            "rubric": {"answer": 98, "distractors": 92, "clarity": 95,
                       "explanation": 90, "format": 95, "passage": 90},
            "evidence": "Checked against the source.",
        }]}
        result = catalog_verify.apply_verify_reply(
            json.dumps(reply), [base], source_text=source, profile=profile,
        )
        self.assertEqual(len(result["items"]), 1, result)
        self.assertEqual(result["items"][0]["verification"]["rubric"]["answer"], 98)
        low = {"verifications": [{
            "index": 0, "verdict": "pass", "issues": [], "confidence": 0.95, "score": 95,
            "rubric": {"answer": 98, "distractors": 30, "clarity": 95,
                       "explanation": 90, "format": 95, "passage": 90},
            "evidence": "Checked against the source.",
        }]}
        rejected = catalog_verify.apply_verify_reply(
            json.dumps(low), [base], source_text=source, profile=profile,
        )
        self.assertEqual(rejected["items"], [])
        self.assertEqual(rejected["rejected"][0]["reason"], "verify_rubric_distractors")

    def test_supply_and_repair_gates_reject_deterministic_quality_flaws(self):
        doc = {"id": 9, "slug": "doc", "title": "ATP notes", "source_label": "ATP notes", "license": "test"}
        chunk = {"chunk_id": "c1", "text": "ATP and NADPH carry energy to the Calvin cycle."}
        profile = catalog_supply._catalog_profile({"id": 1, "title": "Biology", "slug": "biology"}, "professional-cert")
        passage = (
            "ATP and NADPH carry energy to the Calvin cycle. Glucose and oxygen are products "
            "of photosynthesis, while carbon dioxide and water are inputs used to build glucose. "
            "Chlorophyll absorbs light and the stroma is the fluid space around the thylakoids."
        )
        item = {
            "question": "Which molecules carry energy to the Calvin cycle?",
            "options": ["ATP and NADPH", "Glucose and oxygen", "Carbon dioxide and water", "Chlorophyll and stroma"],
            "answer": 0,
            "explanation": (
                "ATP and NADPH carry energy to the Calvin cycle, while glucose and oxygen are products, "
                "carbon dioxide and water are inputs, and chlorophyll and stroma are not energy carriers."
            ),
            "question_format": "single_best",
            "difficulty": "medium",
            "cognitive_level": "conceptual",
            "source_quote": "ATP and NADPH carry energy to the Calvin cycle.",
            "passage": passage,
        }
        self.assertIsNotNone(catalog_supply._prepare_catalog_item(item, doc=doc, chunk=chunk, profile=profile))
        overlapping = dict(item, options=[
            "ATP and NADPH", "ATP and NADPH only", "Carbon dioxide and water", "Chlorophyll and stroma",
        ])
        self.assertIsNone(catalog_supply._prepare_catalog_item(overlapping, doc=doc, chunk=chunk, profile=profile))
        weak = dict(item, explanation="The answer is ATP and NADPH.")
        self.assertIsNone(catalog_supply._prepare_catalog_item(weak, doc=doc, chunk=chunk, profile=profile))
        old_item = {
            "id": 1, "format": "single_best", "stem": "Old stem?",
            "options": ["A", "B", "C", "D"], "answer_idx": 0, "explanation": {"core": "Old."},
        }
        context = {"sources": [], "points": [], "other_items": [], "existing_fps": set(),
                   "topic": {"id": 1, "title": "Biology", "slug": "biology"}}
        fixed = {
            "question": item["question"], "options": overlapping["options"], "answer": 0,
            "explanation": item["explanation"], "source_quote": item["source_quote"],
            "passage": passage,
        }
        with self.assertRaises(catalog_repair.RepairError) as ctx:
            catalog_repair.validate_fixed_item(fixed, item=old_item, context=context)
        self.assertIn(ctx.exception.code, ("overlapping_options", "invalid_fixed_item"))

    def test_prompts_and_policy_carry_item_writing_rubric(self):
        self.assertIn("cover-the-options", mcq_studio.MCQ_STUDIO_SYSTEM.lower())
        self.assertIn("distractor test", mcq_studio.MCQ_STUDIO_SYSTEM.lower())
        self.assertIn("QUALITY SELF-CHECK", mcq_studio.build_chunk_prompt(
            {"chunk_id": "c", "text": "Photosynthesis occurs in chloroplasts.", "kind": "prose"},
            self._profile(), 1, nonce="n",
        ))
        self.assertIn("answer_length_cue", catalog_verify.MCQ_VERIFY_SYSTEM)
        self.assertIn("overlapping_options", catalog_verify.MCQ_VERIFY_SYSTEM)
        self.assertIn("missing_distractor_rationale", mcq_studio.MCQ_REVIEW_SYSTEM)
        self.assertIn("weak_explanation", catalog_verify.CRITICAL_ISSUES)
        self.assertIn("unfocused_stem", catalog_verify.CRITICAL_ISSUES)
        self.assertIn("rubric", catalog_verify.MCQ_VERIFY_SYSTEM.lower())

    def test_evaluation_script_fixture_mode(self):
        import subprocess
        import sys

        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "eval_mcq_quality.py"),
             "--fixture", str(FIXTURE), "--json"],
            cwd=str(ROOT), capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-500:])
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["failed"], 0)


if __name__ == "__main__":
    unittest.main()
