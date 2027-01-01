#!/usr/bin/env python3
"""Tests for MCQ Studio core: profiles, formats, capacity, content map, persistence, API/job flow."""
import hashlib
import io
import json
import os
import time
import unittest
import uuid
from pathlib import Path

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_ws_i")

import content_map
import eta_test_support
import exam_profiles
import feature_mcq
import history_db
import job_service
import mcq_formats
import mcq_jobs
import mcq_studio
import sharing
import tenant
import tutor_harness


ROOT = Path(__file__).resolve().parent
GOOD_QUOTE = "Photosynthesis converts light energy into chemical energy in chloroplasts."
GOOD_TEXT = "[Page 1]\n" + (GOOD_QUOTE + " Mitochondria produce ATP through cellular respiration. "
                            "Cells are the basic unit of life and all living things are made of cells. ") * 30


def _reply(count=2, option_count=4):
    items = []
    questions = [
        ("What does photosynthesis convert light energy into?", {"question": "What does photosynthesis convert light energy into?", "options": ["Chemical energy", "Sound energy", "Nuclear energy", "Kinetic energy", "Thermal energy"], "answer": 0, "explanation": "Photosynthesis converts light energy into chemical energy in chloroplasts, while the other options name other energy forms."}),
        ("Which organelle produces ATP?", {"question": "Which organelle produces ATP through cellular respiration?", "options": ["Chloroplast", "Mitochondria", "Nucleus", "Ribosome", "Golgi body"], "answer": 1, "explanation": "Mitochondria produce ATP through cellular respiration, while the other organelles do not perform this role."}),
        ("What is the basic unit of life?", {"question": "What is the basic unit of life?", "options": ["The cell", "The atom", "The organ", "The tissue", "The molecule"], "answer": 0, "explanation": "Cells are the basic unit of life; atoms, organs, tissues and molecules are not the basic unit."}),
    ]
    for i in range(max(1, min(int(count), len(questions)))):
        q = dict(questions[i][1])
        q["options"] = list(q["options"])[:int(option_count)]
        q["concept_id"] = "c%d" % (i + 1)
        q["topic"] = "Biology"
        q["difficulty"] = "medium"
        q["question_format"] = "single_best"
        q["cognitive_level"] = "recall"
        q["source_quote"] = GOOD_QUOTE if i < 2 else "Cells are the basic unit of life"
        items.append(q)
    return json.dumps({"concepts": [{"id": "c1", "label": "photosynthesis"}, {"id": "c2", "label": "respiration"}], "items": items})


class FakeHandler:
    def __init__(self, path, body=None, headers=None):
        self.path = path
        self.headers = dict(headers or {})
        raw = b"" if body is None else json.dumps(body).encode("utf-8")
        self.headers.setdefault("Content-Length", str(len(raw)))
        self.rfile = io.BytesIO(raw)
        self.sent = []
        self.close_connection = False

    def _send(self, code, body, ctype="application/json", extra_headers=None):
        self.sent.append({"code": code, "body": body, "headers": extra_headers or {}})


class MCQStudioFrontendTests(unittest.TestCase):
    def test_map_next_button_tracks_selection_and_zero_item_result_offers_resume(self):
        src = (ROOT / "web" / "features" / "mcq_studio.js").read_text(encoding="utf-8")
        self.assertIn("if (next) next.disabled = !!S.analysisStale || selectedCount() < 1;", src)
        self.assertIn("S.selectedUnits[did][sid] = cb.checked; updateSummary();", src)
        self.assertIn("if (pid && status !== 'ready') {", src)
        self.assertNotIn("if (pid && saved > 0 && status !== 'ready') {", src)


class PureCoreTests(unittest.TestCase):
    def test_profiles_and_formats(self):
        profiles = exam_profiles.catalog()
        self.assertGreaterEqual(len(profiles), 20)
        ids = {p["id"] for p in profiles}
        for needed in ("upsc-cse-prelims", "neet-ug", "jee-main", "banking-po-prelims",
                       "school-9-10", "defence-cds-nda", "teaching-ctet-tet", "custom"):
            self.assertIn(needed, ids)
        banking = exam_profiles.load_profile("banking-po-prelims")
        self.assertEqual(banking["options_count"], 5)
        self.assertEqual(len(banking["digest"]), 64)
        with self.assertRaises(exam_profiles.ProfileError):
            exam_profiles.load_profile("does-not-exist")
        clean, err = mcq_formats.validate_item(
            {"question": "Q?", "options": ["A", "B", "C", "D", "E"], "answer": "E", "explanation": "Because."},
            "single_best", option_count=5)
        self.assertIsNone(err)
        self.assertEqual(clean["answer"], 4)
        clean_m, err_m = mcq_formats.validate_item(
            {"question": "Which of these are prime numbers?", "options": ["2", "4", "5", "9"],
             "answer": [0, 2], "explanation": "2 and 5 are prime."},
            "multi_select", option_count=4)
        self.assertIsNone(err_m)
        self.assertEqual(clean_m["answer"], [0, 2])
        bad_m, err_bad_m = mcq_formats.validate_item(
            {"question": "Which are prime?", "options": ["2", "4", "5", "9"],
             "answer": [], "explanation": "None chosen."},
            "multi_select", option_count=4)
        self.assertIsNone(bad_m)
        self.assertEqual(err_bad_m, "invalid_answer")
        clean_n, err_n = mcq_formats.validate_item(
            {"question": "A body travels 120 m in 6 s. What is its speed in m/s?", "options": [],
             "answer": 20, "explanation": "Speed equals 120 divided by 6, which is 20 m/s."},
            "numerical_entry", option_count=4)
        self.assertIsNone(err_n)
        self.assertEqual(clean_n["options"], [])
        self.assertEqual(clean_n["answer"], {"value": 20.0, "tolerance": 0.0})
        clean_nt, err_nt = mcq_formats.validate_item(
            {"question": "A circle has radius 7 cm. What is its area in square cm rounded to two decimals?", "options": [],
             "answer": 153.94, "tolerance": 0.05,
             "explanation": "The area is 22/7 times 49, which rounds to 153.94 square cm."},
            "numerical_entry", option_count=4)
        self.assertIsNone(err_nt)
        self.assertEqual(clean_nt["answer"], {"value": 153.94, "tolerance": 0.05})
        bad_n, err_bad_n = mcq_formats.validate_item(
            {"question": "What is 2 plus 2?", "options": ["1", "2", "3", "4"],
             "answer": 4, "explanation": "2 plus 2 equals 4."},
            "numerical_entry", option_count=4)
        self.assertIsNone(bad_n)
        self.assertEqual(err_bad_n, "options_not_allowed")
        # Real paper formats used by government exams and school boards are enabled.
        for fid in ("statement_based", "match_list", "sequence_order", "exception_negative",
                    "case_passage", "numerical_calculation", "data_interpretation",
                    "fill_blank", "error_spotting", "sentence_rearrangement", "logical_puzzle",
                    "multi_select", "numerical_entry"):
            self.assertTrue(mcq_formats.get_format(fid).enabled, fid)
        clean_fb, err_fb = mcq_formats.validate_item(
            {"question": "The capital of France is ____.",
             "options": ["Paris", "Rome", "Berlin", "Madrid"], "answer": 0, "explanation": "Paris is correct."},
            "fill_blank", option_count=4)
        self.assertIsNone(err_fb)
        self.assertEqual(clean_fb["answer"], 0)
        clean_ar5, err_ar5 = mcq_formats.validate_item(
            {"question": "Assertion (A): A. Reason (R): R.",
             "options": ["Both A and R are true and R is the correct explanation of A",
                         "Both A and R are true but R is not the correct explanation of A",
                         "A is true but R is false", "A is false but R is true", "Answer not known"],
             "answer": 0, "explanation": "Because."},
            "assertion_reason", option_count=5)
        self.assertIsNone(err_ar5)
        self.assertEqual(len(clean_ar5["options"]), 5)
        upsc = exam_profiles.load_profile("upsc-cse-prelims")
        self.assertGreaterEqual(upsc["formats"]["statement_based"], 0.5)
        self.assertEqual(upsc["paper"]["questions"], 100)
        self.assertEqual(upsc["paper"]["marks"], 200)
        jee_adv = exam_profiles.load_profile("jee-advanced")
        self.assertGreater(jee_adv["formats"].get("multi_select", 0), 0)
        self.assertGreater(jee_adv["formats"].get("numerical_entry", 0), 0)
        gate = exam_profiles.load_profile("gate")
        self.assertGreater(gate["formats"].get("multi_select", 0), 0)
        self.assertGreater(gate["formats"].get("numerical_entry", 0), 0)
        tnpsc = exam_profiles.load_profile("tnpsc-prelims")
        self.assertEqual(tnpsc["options_count"], 5)
        self.assertIn("assertion_reason", tnpsc["formats"])
        self.assertGreaterEqual(len(exam_profiles.catalog()), 60)
        long_stem = (
            "Consider the following statements: "
            + ("1. Photosynthesis converts light energy into chemical energy in chloroplasts. " * 5)
            + "Which of the statements given above is/are correct?"
        )
        self.assertGreater(len(long_stem), 400)
        clean_long, err = mcq_formats.validate_item(
            {"question": long_stem, "options": ["1 only", "2 only", "Both 1 and 2", "Neither 1 nor 2"],
             "answer": 0, "explanation": "Statement 1 is correct because photosynthesis converts light energy into chemical energy."},
            "statement_based", option_count=4)
        self.assertIsNone(err)
        self.assertEqual(len(clean_long["question"]), len(long_stem))
        clean_ar, err = mcq_formats.validate_item(
            {"question": "Assertion (A): A. Reason (R): R.",
             "options": [
                 "Both A and R are true and R is the correct explanation of A",
                 "Both A and R are true but R is not the correct explanation of A",
                 "A is true but R is false", "A is false but R is true"],
             "answer": 0, "explanation": "Because."},
            "assertion_reason", option_count=4)
        self.assertIsNone(err)
        self.assertEqual(len(clean_ar["options"]), 4)

    def test_multi_select_and_numeric_entry_generation_and_selection(self):
        gate = exam_profiles.load_profile("gate")
        chunk = {
            "chunk_id": "c1",
            "text": (
                "Two and five are prime numbers, while four and nine are composite. "
                "A body that travels 120 metres in 6 seconds moves at 20 metres per second."
            ),
            "kind": "prose",
        }
        prompt = mcq_studio.build_chunk_prompt(
            chunk, gate, 2, nonce="nonce-fmt",
            blueprint={
                "formats": {"multi_select": 1, "numerical_entry": 1},
                "cognitive": {"application": 2},
                "difficulty": {"medium": 2},
            },
        )
        self.assertIn("multi_select:", prompt)
        self.assertIn("numerical_entry:", prompt)
        self.assertIn("ANSWER FORMATS:", prompt)
        self.assertIn("JSON array of ALL correct", prompt)
        self.assertIn("numeric value", prompt)
        reply = {
            "concepts": [{"id": "c1", "label": "formats"}],
            "items": [
                {
                    "concept_id": "c1",
                    "question": "Which of these numbers are prime?",
                    "options": ["2", "4", "5", "9"],
                    "answer": [0, 2],
                    "explanation": (
                        "Two and five are prime numbers because each has only two positive factors, while "
                        "four and nine are incorrect because each has additional factors beyond one and itself."
                    ),
                    "topic": "Number theory",
                    "difficulty": "medium",
                    "question_format": "multi_select",
                    "cognitive_level": "application",
                    "source_quote": "Two and five are prime numbers, while four and nine are composite.",
                },
                {
                    "concept_id": "c1",
                    "question": "A body travels 120 metres in 6 seconds. What is its speed in metres per second?",
                    "options": [],
                    "answer": 20,
                    "explanation": (
                        "Speed equals distance divided by time, so 120 divided by 6 gives 20 metres per second. "
                        "The other common slips are incorrect because they add, subtract or invert the given quantities."
                    ),
                    "topic": "Motion",
                    "difficulty": "medium",
                    "question_format": "numerical_entry",
                    "cognitive_level": "application",
                    "source_quote": "A body that travels 120 metres in 6 seconds moves at 20 metres per second.",
                },
            ],
        }
        parsed = mcq_studio.parse_chunk_reply(json.dumps(reply), chunk, gate)
        self.assertEqual(len(parsed["items"]), 2, parsed)
        by_fmt = {item["question_format"]: item for item in parsed["items"]}
        self.assertEqual(by_fmt["multi_select"]["answer"], [0, 2])
        self.assertEqual(by_fmt["numerical_entry"]["options"], [])
        self.assertEqual(by_fmt["numerical_entry"]["answer"], {"value": 20.0, "tolerance": 0.0})
        selected = mcq_studio.select_items(parsed["items"], 2, gate, seed="fmt")
        self.assertEqual(len(selected["items"]), 2)
        self.assertEqual(selected["report"]["format_distribution"], {"multi_select": 1, "numerical_entry": 1})
        sel_multi = next(i for i in selected["items"] if i["question_format"] == "multi_select")
        correct_texts = sorted(sel_multi["options"][i] for i in sel_multi["answer"])
        self.assertEqual(correct_texts, ["2", "5"])
        sel_num = next(i for i in selected["items"] if i["question_format"] == "numerical_entry")
        self.assertEqual(sel_num["options"], [])
        self.assertEqual(sel_num["answer"], {"value": 20.0, "tolerance": 0.0})
        self.assertEqual(mcq_formats.answer_text("multi_select", sel_multi["answer"], sel_multi["options"]).count(" - "), 2)
        self.assertTrue(mcq_formats.answer_is_correct("numerical_entry", sel_num["answer"], 20.0))
        self.assertTrue(mcq_formats.answer_is_correct("numerical_entry", {"value": 20.0, "tolerance": 0.1}, 20.08))
        self.assertFalse(mcq_formats.answer_is_correct("numerical_entry", sel_num["answer"], 20.01))
        self.assertTrue(mcq_formats.answer_is_correct("multi_select", [0, 2], [2, 0]))
        self.assertFalse(mcq_formats.answer_is_correct("multi_select", [0, 2], [0]))

    def test_capacity_and_allocation(self):
        prof = exam_profiles.load_profile("neet-ug")
        chunks = [{"chunk_id": "c1", "text": "word " * 10000, "kind": "prose"}]
        cap = mcq_studio.estimate_capacity(chunks, prof)
        self.assertAlmostEqual(cap["raw"], 62.5, places=1)
        self.assertEqual(cap["plan"], 46)
        self.assertEqual(cap["target"], 46)
        tiny = mcq_studio.estimate_capacity([{"chunk_id": "c1", "text": "tiny text", "kind": "prose"}], prof)
        self.assertEqual(tiny["target"], 0)
        counts = mcq_studio.allocate_counts(chunks, 10)
        self.assertEqual(sum(counts), 10)
        batches = mcq_studio.build_batches(chunks, prof, [13])
        self.assertEqual([b["target"] for b in batches], [7, 6])
        self.assertEqual(sum(b["target"] for b in batches), 13)
        self.assertEqual(len(mcq_studio.blueprint_targets(prof, 10)["formats"]), 2)
        self.assertEqual(sum(mcq_studio.blueprint_targets(prof, 10)["formats"].values()), 10)
        # Salt rotates only tie-break order; dominant formats keep their share.
        teach = exam_profiles.load_profile("teaching-ctet-tet")
        for salt in ("live-teaching", "chunk-a", "chunk-b"):
            counts = mcq_studio.blueprint_targets(teach, 5, salt=salt)["formats"]
            self.assertEqual(sum(counts.values()), 5)
            self.assertGreaterEqual(counts["single_best"], 2)
            self.assertLessEqual(max(counts.values()), 3)

    def test_prompt_parse_grounding_and_selection(self):
        prof = exam_profiles.load_profile("custom")
        chunk = {"chunk_id": "c0001", "document_id": "d1", "filename": "bio.pdf",
                 "text": GOOD_TEXT, "kind": "prose",
                 "primary_locator": {"kind": "page", "page": 1, "label": "Page 1"},
                 "provenance": [{"unit_id": "page:1", "label": "Page 1", "locator": {"kind": "page", "page": 1}}]}
        prompt = mcq_studio.build_chunk_prompt(chunk, prof, 2, nonce="nonce123")
        self.assertIn("nonce123", prompt)
        self.assertIn("SOURCE", prompt)
        parsed = mcq_studio.parse_chunk_reply(_reply(2), chunk, prof)
        self.assertEqual(len(parsed["items"]), 2)
        self.assertEqual(parsed["dropped"], 0)
        self.assertEqual(parsed["items"][0]["provenance"]["page"], 1)
        # Ungrounded quote is rejected.
        bad = json.loads(_reply(1))
        bad["items"][0]["source_quote"] = "A sentence that is not in the source at all."
        bad_res = mcq_studio.parse_chunk_reply(json.dumps(bad), chunk, prof)
        self.assertEqual(bad_res["items"], [])
        self.assertIn("ungrounded_quote", bad_res["errors"])
        # Duplicate/near duplicate candidates dedupe and answers stay mapped after shuffling.
        dup = json.loads(_reply(2))["items"]
        dup.append(json.loads(json.dumps(dup[0])))
        sel = mcq_studio.select_items(parsed["items"] + parsed["items"], 2, prof, seed="test")
        self.assertEqual(len(sel["items"]), 2)
        self.assertEqual(sum(sel["report"]["answer_distribution"].values()), 2)
        expected_answer = {p["question"]: p["options"][p["answer"]] for p in parsed["items"]}
        for item in sel["items"]:
            self.assertEqual(item["options"][item["answer"]], expected_answer[item["question"]])
        # Prompt carries profile format notes and only positive quota keys.
        upsc = exam_profiles.load_profile("upsc-cse-prelims")
        upsc_prompt = mcq_studio.build_chunk_prompt(
            chunk, upsc, 4, nonce="nonce456",
            blueprint={"formats": {"single_best": 1, "statement_based": 2, "match_list": 1},
                       "cognitive": {"conceptual": 2, "application": 2},
                       "difficulty": {"medium": 2, "hard": 2}})
        self.assertIn("FORMAT NOTES:", upsc_prompt)
        self.assertIn("statement_based:", upsc_prompt)
        self.assertIn("match_list:", upsc_prompt)
        self.assertIn('"single_best": 1', upsc_prompt)
        self.assertIn("EXAM AUTHENTICITY:", upsc_prompt)
        self.assertIn("EXAM PAPER PATTERN:", upsc_prompt)
        self.assertIn("100 questions", upsc_prompt)
        self.assertIn("AUTHENTIC QUESTION TYPES:", upsc_prompt)
        self.assertIn("EXAM QUESTION STYLES", upsc_prompt)
        self.assertIn("Assertion (A) and Reason (R)", mcq_studio.MCQ_STUDIO_SYSTEM)
        self.assertIn("List-I/List-II", mcq_studio.MCQ_STUDIO_SYSTEM)
        # Statement, match and sequence items keep their authored option order.
        fixed_item = {
            "kind": "quiz", "question": "Which statement is correct?",
            "options": ["1 only", "2 only", "Both 1 and 2", "Neither 1 nor 2"],
            "answer": 1, "explanation": "Statement 2 is correct while statement 1 is false.",
            "question_format": "statement_based", "fingerprint": "fp-statement",
        }
        fixed = mcq_studio.select_items([fixed_item], 1, upsc, seed="fixed")
        self.assertEqual(fixed["items"][0]["options"],
                         ["1 only", "2 only", "Both 1 and 2", "Neither 1 nor 2"])
        self.assertEqual(fixed["items"][0]["answer"], 1)

    def test_select_items_randomizes_shuffleable_formats_without_balancing(self):
        prof = exam_profiles.load_profile("custom")
        item = {
            "kind": "quiz", "question": "Which number is prime?",
            "options": ["Two", "Four", "Six", "Eight"], "answer": 0,
            "explanation": "Two is prime while four, six and eight are even composite numbers.",
            "question_format": "single_best", "fingerprint": "fp-random-four",
        }
        seen = set()
        for _ in range(160):
            selected = mcq_studio.select_items([item], 1, prof, seed="same-seed")
            got = selected["items"][0]
            self.assertEqual(got["options"][got["answer"]], "Two")
            self.assertEqual(sorted(got["options"]), sorted(item["options"]))
            seen.add(got["answer"])
        self.assertEqual(seen, {0, 1, 2, 3})

        banking = exam_profiles.load_profile("banking-po-prelims")
        five = {
            "kind": "quiz", "question": "Which is the fifth option?",
            "options": ["One", "Two", "Three", "Four", "Five"], "answer": 4,
            "explanation": "Five is the fifth option while one through four are the earlier labels.",
            "question_format": "single_best", "fingerprint": "fp-random-five",
        }
        seen_five = set()
        for _ in range(200):
            got = mcq_studio.select_items([five], 1, banking, seed="same-seed")["items"][0]
            self.assertEqual(got["options"][got["answer"]], "Five")
            seen_five.add(got["answer"])
        self.assertEqual(seen_five, {0, 1, 2, 3, 4})

        fixed_formats = (
            "assertion_reason", "statement_based", "match_list", "sequence_order",
            "error_spotting", "sentence_rearrangement",
        )
        for fmt in fixed_formats:
            fixed = {
                "kind": "quiz", "question": "Which option is correct?",
                "options": ["1 only", "2 only", "Both 1 and 2", "Neither 1 nor 2"],
                "answer": 1, "explanation": "Statement 2 is correct while statement 1 is false.",
                "question_format": fmt, "fingerprint": "fp-fixed-" + fmt,
            }
            got = mcq_studio.select_items([fixed], 1, prof, seed="same-seed")["items"][0]
            self.assertEqual(got["options"], fixed["options"])
            self.assertEqual(got["answer"], 1)

    def test_shuffle_item_options_remaps_multi_and_parallel_notes(self):
        import random
        multi = {
            "question": "Which are prime?", "options": ["Two", "Four", "Five", "Nine"],
            "answer": [0, 2], "format": "multi_select",
            "explanation": {"core": "Two and five are prime.",
                            "option_notes": ["Correct two", "Wrong four", "Correct five", "Wrong nine"]},
        }
        shuffled = mcq_formats.shuffle_item_options(multi, rng=random.Random(5))
        self.assertEqual(sorted(shuffled["options"][i] for i in shuffled["answer"]), ["Five", "Two"])
        self.assertEqual(sorted(shuffled["explanation"]["option_notes"]), sorted(multi["explanation"]["option_notes"]))
        for i, option in enumerate(shuffled["options"]):
            note = shuffled["explanation"]["option_notes"][i]
            if option == "Two":
                self.assertEqual(note, "Correct two")
            elif option == "Five":
                self.assertEqual(note, "Correct five")
            elif option == "Four":
                self.assertEqual(note, "Wrong four")
            else:
                self.assertEqual(note, "Wrong nine")

    def test_exception_negative_format_allows_negative_stem(self):
        prof = exam_profiles.load_profile("professional-cert")
        chunk = {"chunk_id": "c1", "text": GOOD_TEXT, "kind": "prose",
                 "primary_locator": {"page": 1}, "provenance": []}
        item = {
            "concept_id": "c1",
            "question": "A cell converts light energy into chemical energy in its chloroplasts. Which of the following is NOT one of the two energy forms involved in this conversion?",
            "options": ["Light energy", "Chemical energy", "Light and chemical energy", "Sound energy"],
            "answer": 3,
            "explanation": "The cell converts light energy into chemical energy, so sound energy is not involved in this conversion.",
            "topic": "Biology", "difficulty": "easy", "question_format": "exception_negative",
            "cognitive_level": "recall", "source_quote": GOOD_QUOTE,
        }
        parsed = mcq_studio.parse_chunk_reply(json.dumps({"concepts": [], "items": [item]}), chunk, prof)
        self.assertEqual(len(parsed["items"]), 1, parsed)
        self.assertEqual(parsed["items"][0]["question_format"], "exception_negative")
        single_item = dict(item)
        single_item["question_format"] = "single_best"
        rejected = mcq_studio.parse_chunk_reply(json.dumps({"concepts": [], "items": [single_item]}), chunk, prof)
        self.assertEqual(rejected["items"], [])
        self.assertIn("negative_stem", rejected["errors"])
        labeled = dict(item)
        labeled["question_format"] = "single_best"
        labeled["question"] = "Which energy form is produced during photosynthesis?"
        labeled["explanation"] = "Option A is correct because light energy is transformed into chemical energy."
        labeled_res = mcq_studio.parse_chunk_reply(json.dumps({"concepts": [], "items": [labeled]}), chunk, prof)
        self.assertEqual(labeled_res["items"], [])
        self.assertIn("option_label_reference", labeled_res["errors"])


class ContentMapTests(unittest.TestCase):
    def test_pdf_pages_scope_and_chunks_are_exact_slices(self):
        text = ("Intro\n[Page 1]\n" + (GOOD_QUOTE + " Extra detail about cells and energy. ") * 20
                + "\n[Page 2]\n" + ("Mitochondria produce ATP through cellular respiration. " * 20))
        doc = {"id": "d1", "filename": "bio.pdf", "format": "pdf", "source": "upload", "text": text,
               "meta": {"pages": 3}, "truncated": False}
        cm = content_map.build_content_map(doc)
        self.assertEqual(cm["primary_axis"], "pages")
        self.assertEqual(cm["status"], "partial")
        self.assertIn(3, cm["coverage"]["missing_pages"])
        self.assertEqual([u["locator"].get("page") for u in cm["units"] if u["kind"] == "page"], [1, 2])
        res = content_map.resolve_scope([doc], {"documents": [{"document_id": "d1", "select": [{"kind": "page_ranges", "ranges": [[1, 2]]}]}]})
        self.assertEqual(res["status"], "ok")
        self.assertGreaterEqual(len(res["chunks"]), 1)
        for ch in res["chunks"]:
            self.assertEqual(ch["text"], text[ch["char_start"]:ch["char_end"]])
            self.assertLessEqual(len(ch["text"]), content_map.DEFAULT_MAX_CHARS)
        with self.assertRaises(content_map.ScopeError) as ctx:
            content_map.resolve_scope([doc], {"documents": [{"document_id": "d1", "select": [{"kind": "page_ranges", "ranges": [[3, 3]]}]}]})
        self.assertEqual(ctx.exception.code, "scope_unavailable")
        partial = content_map.resolve_scope([doc], {"documents": [{"document_id": "d1", "select": [{"kind": "page_ranges", "ranges": [[2, 3]]}]}], "allow_partial": True})
        self.assertEqual(partial["status"], "partial")
        self.assertIn("not_mapped", [i.get("code") for i in partial["issues"]])

    def test_marker_collisions_and_focus(self):
        txt = "Chapter notes mention [Page 99] literally inside the paragraph.\n" + (GOOD_QUOTE + " ") * 20
        doc = {"id": "t1", "filename": "notes.txt", "format": "txt", "source": "upload", "text": txt, "meta": {}}
        cm = content_map.build_content_map(doc)
        self.assertEqual(len(cm["units"]), 1)
        self.assertEqual(cm["units"][0]["kind"], "chunk")
        res = content_map.resolve_scope([doc], {"document_ids": ["t1"], "focus": "chloroplasts"})
        self.assertEqual(res["focus"]["status"], "matched")
        res2 = content_map.resolve_scope([doc], {"document_ids": ["t1"], "focus": "zzzznotfound"})
        self.assertEqual(res2["focus"]["status"], "no_match")
        self.assertIn("focus_no_match", [i.get("code") for i in res2["issues"]])

    def test_timestamp_and_slide_units(self):
        ttxt = "[00:00] Intro about cells and energy.\n[01:00] More about chloroplasts and ATP.\n[06:00] Next window about mitochondria.\n"
        tdoc = {"id": "a1", "filename": "lecture.txt", "format": "txt", "source": "audio", "text": ttxt, "meta": {}}
        tcm = content_map.build_content_map(tdoc)
        self.assertEqual(tcm["primary_axis"], "time")
        self.assertEqual(len([u for u in tcm["units"] if u["kind"] == "timestamp"]), 2)
        stxt = "[Slide 1]\nCells are basic units.\n[Slide 3]\nMitochondria make ATP.\n"
        sdoc = {"id": "s1", "filename": "deck.pptx", "format": "pptx", "source": "upload", "text": stxt, "meta": {}}
        scm = content_map.build_content_map(sdoc)
        self.assertEqual(scm["primary_axis"], "slides")
        self.assertEqual([u["locator"]["slide"] for u in scm["units"]], [1, 3])


class MCQIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.schema = "u_mcq_" + uuid.uuid4().hex[:10]
        self._worker_stop = None
        eta_test_support.clear_eta_tables()
        with history_db._raw_connect("public") as conn:
            conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % self.schema)
            conn.commit()
        tokens = tenant.activate(self.schema, None)
        try:
            history_db.ensure_user_schema(self.schema)
            self._saved = history_db.save_document(
                "bio.pdf", "pdf", GOOD_TEXT, sha256=hashlib.sha256(GOOD_TEXT.encode()).hexdigest(),
                bytes_len=len(GOOD_TEXT), mime="application/pdf", meta={"pages": 1})
            self.doc_id = self._saved["document"]["id"]
        finally:
            tenant.reset(tokens)
        self._orig_run = tutor_harness.run_mcq_chunk
        self._orig_avail = tutor_harness.pi_mcq_available
        self.calls = []

        def fake_run(prompt, thinking=None, timeout=None, cancel_event=None, **kw):
            self.calls.append(prompt)
            # Return enough items for the requested target and option count encoded in the prompt.
            want = 1
            opt_count = 4
            for line in prompt.splitlines():
                if line.startswith("TASK: Write up to "):
                    try:
                        want = int(line.split("up to ")[1].split()[0])
                    except Exception:
                        want = 1
                elif line.startswith("OPTION COUNT: exactly "):
                    try:
                        opt_count = int(line.split("exactly ")[1].split()[0])
                    except Exception:
                        opt_count = 4
            return {"text": _reply(max(1, min(3, want)), option_count=opt_count), "seconds": 0.02,
                    "usage": {"input": 100, "output": 60, "cost": {"total": 0.001}}}

        tutor_harness.run_mcq_chunk = fake_run
        tutor_harness.pi_mcq_available = lambda: True
        mcq_jobs.ensure_handlers()
        tokens = tenant.activate(self.schema, None)
        try:
            history_db.ensure_user_schema(self.schema)
        finally:
            tenant.reset(tokens)

    def tearDown(self):
        if self._worker_stop is not None:
            eta_test_support.stop_workers(self._worker_stop, getattr(self, "_worker_threads", []))
        tutor_harness.run_mcq_chunk = self._orig_run
        tutor_harness.pi_mcq_available = self._orig_avail
        eta_test_support.clear_eta_tables()
        with history_db._raw_connect("public") as conn:
            conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % self.schema)
            conn.commit()
        history_db._SCHEMA_READY.discard((history_db.database_url(), self.schema))
        try:
            tenant.activate("public", None)
        except Exception:
            pass

    def _start_workers(self):
        if self._worker_stop is None:
            self._worker_stop, self._worker_threads = eta_test_support.start_workers(clear_pending=False)

    def _as_scoped(self, fn):
        tokens = tenant.activate(self.schema, None)
        try:
            return fn()
        finally:
            tenant.reset(tokens)

    def _wait_job(self, job_id, timeout=8.0):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            def _get():
                h = FakeHandler("/api/mcq/jobs/" + job_id)
                self.assertTrue(feature_mcq.handle_get(h, "/api/mcq/jobs/" + job_id))
                return h.sent[0]
            sent = self._as_scoped(_get)
            last = sent
            if sent["code"] == 200:
                job = sent["body"]["job"]
                if job["status"] in ("ready", "failed", "cancelled"):
                    return sent["body"]
            time.sleep(0.05)
        self.fail("job did not finish: %r" % (last,))

    def test_analyze_create_run_idempotency_and_pack(self):
        self._start_workers()
        def analyze_call():
            h = FakeHandler("/api/mcq/analyze", {"document_ids": [self.doc_id]})
            self.assertTrue(feature_mcq.handle_post_raw(h, "/api/mcq/analyze"))
            return h.sent[0]
        sent = self._as_scoped(analyze_call)
        self.assertEqual(sent["code"], 200, sent)
        body = sent["body"]
        self.assertTrue(body["ok"])
        self.assertEqual(len(body["sources"]), 1)
        self.assertEqual(body["sources"][0]["document_id"], self.doc_id)
        self.assertGreaterEqual(len(body["sources"][0]["sections"]), 1)
        self.assertTrue(any(p["id"] == "neet-ug" for p in body["profiles"]))

        req_body = {
            "scope": {"documents": [{"document_id": self.doc_id, "select": [{"kind": "page_ranges", "ranges": [[1, 1]]}]}]},
            "profile_id": "neet-ug", "difficulty": "standard",
            "count": {"mode": "fixed", "n": 2}, "title": "Bio pack", "topic": "Biology",
            "client_request_id": "mcq-test-" + uuid.uuid4().hex[:10],
        }
        def create_call():
            h = FakeHandler("/api/mcq/jobs", req_body, {"Idempotency-Key": req_body["client_request_id"]})
            self.assertTrue(feature_mcq.handle_post_raw(h, "/api/mcq/jobs"))
            return h.sent[0]
        created = self._as_scoped(create_call)
        self.assertEqual(created["code"], 202, created)
        d = created["body"]
        self.assertTrue(d["ok"]); self.assertFalse(d["replayed"])
        job_id = d["job"]["id"]; pack_id = d["pack"]["id"]
        self.assertEqual(d["plan"]["target"], 2)
        final = self._wait_job(job_id)
        self.assertEqual(final["job"]["status"], "ready", final)
        self.assertEqual(final["job"]["result"]["saved"], 2)
        self.assertEqual(final["pack"]["item_count"], 2)
        self.assertGreaterEqual(len(self.calls), 1)
        # Replay same request key returns the same pack/job without a new job.
        replay = self._as_scoped(create_call)
        self.assertEqual(replay["code"], 202)
        self.assertTrue(replay["body"]["replayed"])
        self.assertEqual(replay["body"]["pack"]["id"], pack_id)
        self.assertEqual(replay["body"]["job"]["id"], job_id)
        def check_pack():
            pack = history_db.get_quiz_pack(pack_id, include_items=True)
            return pack
        pack = self._as_scoped(check_pack)
        self.assertEqual(pack["status"], "ready")
        self.assertEqual(len(pack["items"]), 2)
        self.assertEqual(pack["items"][0]["provenance"].get("page"), 1)
        self.assertTrue(pack["items"][0]["provenance"].get("source_quote"))
        def bank_call():
            return history_db.list_question_bank(kind="quiz", pack_id=pack_id)
        bank = self._as_scoped(bank_call)
        self.assertEqual(bank["total"], 2)
        def export_call():
            return sharing.export_quiz_pack(pack_id)
        exported = self._as_scoped(export_call)
        self.assertTrue(exported.get("bulk"))
        self.assertEqual(len(exported["items"]), 2)
        # Content-map endpoint returns the stored map.
        def cm_call():
            h = FakeHandler("/api/documents/%s/content-map" % self.doc_id)
            self.assertTrue(feature_mcq.handle_get(h, "/api/documents/%s/content-map" % self.doc_id))
            return h.sent[0]
        cm_sent = self._as_scoped(cm_call)
        self.assertEqual(cm_sent["code"], 200)
        self.assertEqual(cm_sent["body"]["content_map"]["primary_axis"], "pages")

    def test_formats_pack_export_import_round_trip(self):
        items = [
            {
                "question": "Which of these are prime numbers?",
                "options": ["2", "4", "5", "9"],
                "answer": [0, 2],
                "format": "multi_select",
                "explanation": "Two and five are prime while four and nine are composite.",
                "topic": "Math",
            },
            {
                "question": "A body travels 120 m in 6 s. What is its speed in m/s?",
                "options": [],
                "answer": {"value": 20.0, "tolerance": 0.0},
                "format": "numerical_entry",
                "explanation": "Speed equals 120 divided by 6, which is 20 m/s.",
                "topic": "Physics",
            },
        ]

        def create_pack():
            created = history_db.create_mcq_pack(
                "Formats mix", "Mix", "notes.txt", status="generating",
                exam_profile="gate", difficulty="standard",
            )
            pid = int(created["pack"]["id"])
            appended = history_db.append_quiz_pack_items(pid, items)
            history_db.finalize_mcq_pack(pid, status="ready")
            return pid, appended

        pid, appended = self._as_scoped(create_pack)
        self.assertEqual(int(appended.get("saved") or 0), 2, appended)
        stored = self._as_scoped(lambda: history_db.get_quiz_pack(pid, include_items=True))
        self.assertEqual(len(stored["items"]), 2)
        by_fmt = {item["format"]: item for item in stored["items"]}
        self.assertEqual(by_fmt["multi_select"]["answer"], [0, 2])
        self.assertEqual(by_fmt["multi_select"]["options"], ["2", "4", "5", "9"])
        self.assertEqual(by_fmt["numerical_entry"]["options"], [])
        self.assertEqual(by_fmt["numerical_entry"]["answer"], {"value": 20.0, "tolerance": 0.0})
        exported = self._as_scoped(lambda: sharing.export_quiz_pack(pid))
        self.assertTrue(exported.get("bulk"))
        exp_by_fmt = {item["format"]: item for item in exported["items"]}
        self.assertEqual(exp_by_fmt["multi_select"]["answer"], [0, 2])
        self.assertEqual(exp_by_fmt["numerical_entry"]["answer"], {"value": 20.0, "tolerance": 0.0})
        other = "u_mcq_fmt_" + uuid.uuid4().hex[:8]
        tokens = tenant.activate(other, None)
        try:
            history_db.ensure_user_schema(other)
            imported = sharing.import_quiz_pack(json.loads(json.dumps(exported)))
            self.assertTrue(imported["ok"])
            self.assertEqual(int(imported["added"]), 2, imported)
            self.assertEqual(int(imported["total_items"]), 2, imported)
            imported_pack = history_db.get_quiz_pack(imported["pack"]["id"], include_items=True)
            imp_by_fmt = {item["format"]: item for item in imported_pack["items"]}
            self.assertEqual(
                sorted(imp_by_fmt["multi_select"]["options"][i] for i in imp_by_fmt["multi_select"]["answer"]),
                ["2", "5"],
            )
            self.assertEqual(imp_by_fmt["numerical_entry"]["answer"], {"value": 20.0, "tolerance": 0.0})
        finally:
            tenant.reset(tokens)
            history_db._SCHEMA_READY.discard((history_db.database_url(), other))
            with history_db._raw_connect("public") as conn:
                conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % other)
                conn.commit()

    def test_cancel_pending_and_resume(self):
        body = {
            "scope": {"documents": [{"document_id": self.doc_id, "select": [{"kind": "page_ranges", "ranges": [[1, 1]]}]}]},
            "profile_id": "custom", "count": {"mode": "fixed", "n": 1},
            "client_request_id": "mcq-cancel-" + uuid.uuid4().hex[:10],
        }
        def create_call():
            h = FakeHandler("/api/mcq/jobs", body, {"Idempotency-Key": body["client_request_id"]})
            self.assertTrue(feature_mcq.handle_post_raw(h, "/api/mcq/jobs"))
            return h.sent[0]
        created = self._as_scoped(create_call)
        self.assertEqual(created["code"], 202, created)
        job_id = created["body"]["job"]["id"]; pack_id = created["body"]["pack"]["id"]
        def cancel_call():
            h = FakeHandler("/api/mcq/jobs/%s/cancel" % job_id, {})
            self.assertTrue(feature_mcq.handle_post_raw(h, "/api/mcq/jobs/%s/cancel" % job_id))
            return h.sent[0]
        cancelled = self._as_scoped(cancel_call)
        self.assertEqual(cancelled["code"], 200, cancelled)
        self.assertEqual(cancelled["body"]["status"], "cancelled")
        self.assertEqual(cancelled["body"]["pack"]["status"], "cancelled")
        def resume_call():
            h = FakeHandler("/api/mcq/packs/%d/resume" % pack_id, {})
            self.assertTrue(feature_mcq.handle_post_raw(h, "/api/mcq/packs/%d/resume" % pack_id))
            return h.sent[0]
        resumed = self._as_scoped(resume_call)
        self.assertEqual(resumed["code"], 202, resumed)
        self.assertEqual(resumed["body"]["pack"]["mcq"]["run_seq"], 2)
        self._start_workers()
        final = self._wait_job(resumed["body"]["job"]["id"])
        self.assertEqual(final["job"]["status"], "ready", final)
        self.assertEqual(final["pack"]["item_count"], 1)

    def test_pasted_text_and_banking_five_options(self):
        self._start_workers()
        body = {
            "scope": {"documents": [{"document_id": "text", "select": [{"kind": "all"}]}],
                      "text": GOOD_TEXT},
            "profile_id": "banking-po-prelims", "count": {"mode": "fixed", "n": 1},
            "client_request_id": "mcq-text-" + uuid.uuid4().hex[:10],
        }
        def create_call():
            h = FakeHandler("/api/mcq/jobs", body, {"Idempotency-Key": body["client_request_id"]})
            self.assertTrue(feature_mcq.handle_post_raw(h, "/api/mcq/jobs"))
            return h.sent[0]
        created = self._as_scoped(create_call)
        self.assertEqual(created["code"], 202, created)
        job_id = created["body"]["job"]["id"]
        final = self._wait_job(job_id)
        self.assertEqual(final["job"]["status"], "ready", final)
        pack_id = created["body"]["pack"]["id"]
        def load_pack():
            return history_db.get_quiz_pack(pack_id, include_items=True)
        pack = self._as_scoped(load_pack)
        self.assertEqual(len(pack["items"][0]["options"]), 5)

    def test_job_list_active_filter_and_cancel(self):
        body = {
            "scope": {"documents": [{"document_id": self.doc_id, "select": [{"kind": "page_ranges", "ranges": [[1, 1]]}]}]},
            "profile_id": "custom", "count": {"mode": "fixed", "n": 1},
            "client_request_id": "mcq-list-" + uuid.uuid4().hex[:10],
        }
        def create_call():
            h = FakeHandler("/api/mcq/jobs", body, {"Idempotency-Key": body["client_request_id"]})
            self.assertTrue(feature_mcq.handle_post_raw(h, "/api/mcq/jobs"))
            return h.sent[0]
        created = self._as_scoped(create_call)
        self.assertEqual(created["code"], 202, created)
        job_id = created["body"]["job"]["id"]
        self.assertRegex(job_id, r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
        def list_call():
            h = FakeHandler("/api/mcq/jobs?active=1&limit=5")
            self.assertTrue(feature_mcq.handle_get(h, "/api/mcq/jobs"))
            return h.sent[0]
        listed = self._as_scoped(list_call)
        self.assertEqual(listed["code"], 200)
        self.assertTrue(any(item["job"]["id"] == job_id for item in listed["body"]["jobs"]))
        def cancel_call():
            h = FakeHandler("/api/mcq/jobs/%s/cancel" % job_id, {})
            self.assertTrue(feature_mcq.handle_post_raw(h, "/api/mcq/jobs/%s/cancel" % job_id))
            return h.sent[0]
        cancelled = self._as_scoped(cancel_call)
        self.assertEqual(cancelled["code"], 200)
        self.assertTrue(cancelled["body"]["cancelled"])

    def test_token_scopes_and_worker_role(self):
        import api_tokens
        self.assertTrue(api_tokens.scope_allows("GET", "/api/mcq/jobs", ["read"]))
        self.assertTrue(api_tokens.scope_allows("GET", "/api/mcq/jobs/" + "a" * 32, ["read"]))
        self.assertTrue(api_tokens.scope_allows("POST", "/api/mcq/jobs", ["write"]))
        self.assertFalse(api_tokens.scope_allows("POST", "/api/mcq/jobs", ["read"]))
        self.assertTrue(api_tokens.scope_allows("POST", "/api/mcq/jobs/" + "a" * 32 + "/cancel", ["automation"]))
        self.assertTrue(api_tokens.scope_allows("POST", "/api/mcq/packs/12/resume", ["write"]))
        self.assertTrue(api_tokens.scope_allows("GET", "/api/documents/abcdef12/content-map", ["read"]))
        self.assertTrue(api_tokens.scope_allows("GET", "/api/jobs", ["read"]))
        self.assertFalse(api_tokens.scope_allows("GET", "/api/mcq/unknown", ["read"]))
        old_role = os.environ.get("ZIVO_ROLE")
        os.environ["ZIVO_ROLE"] = "web"
        try:
            self.assertTrue(feature_mcq._mcq_analyze_uses_eta())
        finally:
            if old_role is None:
                os.environ.pop("ZIVO_ROLE", None)
            else:
                os.environ["ZIVO_ROLE"] = old_role

    def test_quota_exceeded_blocks_create(self):
        old = os.environ.get("ZIVO_DAILY_MCQ_CALLS")
        os.environ["ZIVO_DAILY_MCQ_CALLS"] = "1"
        try:
            def seed_usage():
                with history_db._raw_connect("public") as conn:
                    conn.execute(
                        "INSERT INTO public.auth_usage (user_schema, day, mcq_calls) VALUES (%s, CURRENT_DATE, 1) "
                        "ON CONFLICT (user_schema, day) DO UPDATE SET mcq_calls = 1",
                        (self.schema,),
                    )
                    conn.commit()
            self._as_scoped(seed_usage)
            body = {
                "scope": {"documents": [{"document_id": self.doc_id, "select": [{"kind": "page_ranges", "ranges": [[1, 1]]}]}]},
                "profile_id": "custom", "count": {"mode": "fixed", "n": 1},
            }
            def call():
                h = FakeHandler("/api/mcq/jobs", body)
                self.assertTrue(feature_mcq.handle_post_raw(h, "/api/mcq/jobs"))
                return h.sent[0]
            sent = self._as_scoped(call)
            self.assertEqual(sent["code"], 429, sent)
            self.assertEqual(sent["body"]["error_code"], "quota_exceeded")
        finally:
            if old is None:
                os.environ.pop("ZIVO_DAILY_MCQ_CALLS", None)
            else:
                os.environ["ZIVO_DAILY_MCQ_CALLS"] = old


if __name__ == "__main__":
    unittest.main(verbosity=2)
