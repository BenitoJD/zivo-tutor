#!/usr/bin/env python3
"""Tests for per-question previous-year MCQ web research and publication."""
from __future__ import annotations

import json
import os
import unittest
import uuid
from unittest import mock

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import catalog_ops  # noqa: E402
import catalog_papers as cp  # noqa: E402
import catalog_seed  # noqa: E402
import history_db  # noqa: E402
import item_content  # noqa: E402
import mcq_eval  # noqa: E402
import pyq_research  # noqa: E402
import tenant  # noqa: E402

QUESTION_PAPER = """JEE MAIN 2025 QUESTION PAPER SHIFT 1
1 Which gas do plants absorb during photosynthesis?
A. Oxygen
B. Carbon dioxide
C. Nitrogen
D. Hydrogen

2 Which organelle is called the powerhouse of the cell?
A. Ribosome
B. Nucleus
C. Mitochondria
D. Golgi body
"""

PASSAGE = (
    "Plants carry out photosynthesis in chloroplasts, using light energy to build glucose. "
    "Carbon dioxide enters the leaf through stomata and is used in the Calvin cycle. "
    "Oxygen is released as a byproduct of the light reactions, not absorbed as a reactant. "
    "Nitrogen and hydrogen are not absorbed as gaseous carbon sources by plants."
)

SOLUTION = (
    "Carbon dioxide is the gas that plants absorb during photosynthesis, making it the correct answer. "
    "Oxygen is released as a byproduct rather than absorbed, nitrogen is not used as a carbon source, "
    "and hydrogen is not absorbed as a gas by plants."
)


def _clean_pyq():
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            conn.execute("DELETE FROM catalog.previous_year_questions")
            conn.execute("DELETE FROM catalog.items WHERE source_ref->>'kind' = 'previous_year'")
            conn.execute("DELETE FROM catalog.items WHERE fingerprint LIKE 'pyqtest-%'")
            conn.execute("DELETE FROM catalog.previous_year_papers")
            conn.execute("DELETE FROM catalog.paper_sources")
            conn.execute("DELETE FROM catalog.paper_queries")
            conn.execute("DELETE FROM catalog.paper_answer_keys")
            conn.execute("DELETE FROM catalog.agent_tasks WHERE kind = %s", (pyq_research.KIND_RESEARCH,))


class PreviousYearResearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._env_backup = {k: os.environ.get(k) for k in (
            "ZIVO_CATALOG_AGENT", "ZIVO_CATALOG_PYQ_RESEARCH", "ZIVO_CATALOG_PASSAGES",
            "ZIVO_CATALOG_PYQ_RESEARCH_PER_TICK", "ZIVO_CATALOG_PYQ_RESEARCH_MAX_ACTIVE",
            "ZIVO_CATALOG_PYQ_RESEARCH_MAX_ATTEMPTS", "ZIVO_CATALOG_PYQ_RESEARCH_MIN_CONFIDENCE",
        )}
        tenant.activate("public", None)
        history_db.init_db()
        catalog_seed.ensure_catalog(force=True)

    @classmethod
    def tearDownClass(cls):
        for key, value in (cls._env_backup or {}).items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def setUp(self):
        tenant.activate("public", None)
        history_db.init_db()
        catalog_seed.ensure_catalog(force=True)
        os.environ["ZIVO_CATALOG_AGENT"] = "1"
        os.environ["ZIVO_CATALOG_PYQ_RESEARCH"] = "1"
        os.environ["ZIVO_CATALOG_PASSAGES"] = "0"
        os.environ["ZIVO_CATALOG_PYQ_RESEARCH_PER_TICK"] = "4"
        os.environ["ZIVO_CATALOG_PYQ_RESEARCH_MAX_ACTIVE"] = "8"
        os.environ["ZIVO_CATALOG_PYQ_RESEARCH_MAX_ATTEMPTS"] = "3"
        os.environ["ZIVO_CATALOG_PYQ_RESEARCH_MIN_CONFIDENCE"] = "0.80"
        _clean_pyq()

    def tearDown(self):
        _clean_pyq()

    def _process_paper(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                outcome = cp._process_document(
                    conn,
                    {"url": "https://nta.ac.in/jee-main-2025-shift-1-question-paper.pdf",
                     "kind": "paper", "exam_slug": "jee-main", "year": 2025},
                    {"ok": True, "final_url": "https://nta.ac.in/jee-main-2025-shift-1-question-paper.pdf",
                     "title": "JEE Main 2025 Question Paper Shift 1", "format": "html",
                     "text": QUESTION_PAPER, "bytes": 1200},
                )
                paper = dict(conn.execute(
                    "SELECT * FROM catalog.previous_year_papers ORDER BY id DESC LIMIT 1"
                ).fetchone())
                questions = [dict(r) for r in conn.execute(
                    "SELECT * FROM catalog.previous_year_questions WHERE paper_id = %s ORDER BY question_no",
                    (int(paper["id"]),),
                ).fetchall()]
        return outcome, paper, questions

    def _evidence(self):
        return {
            "ok": True,
            "queries": ["jee main 2025 gas absorbed photosynthesis answer"],
            "sources": [{
                "n": 1, "title": "JEE Main 2025 answer key and solutions",
                "url": "https://nta.ac.in/jee-main-2025-answer-key.pdf",
                "site": "nta.ac.in", "tier": 3, "snippet": "1. B Carbon dioxide",
                "excerpt": "Question 1: Which gas do plants absorb during photosynthesis? Answer: B. Carbon dioxide.",
                "answer_hint": 1, "fetched": True,
            }],
            "evidence_text": (
                "[Source 1] JEE Main 2025 answer key and solutions\n"
                "URL: https://nta.ac.in/jee-main-2025-answer-key.pdf\n"
                "SITE: nta.ac.in\nTRUST: official\n"
                "EXCERPT: Question 1: Which gas do plants absorb during photosynthesis? "
                "Answer: B. Carbon dioxide."
            ),
            "errors": [],
        }

    def _research_reply(self, **overrides):
        data = {
            "answer": 1,
            "confidence": 0.94,
            "answer_origin": "official_key",
            "solution": SOLUTION,
            "citations": [{
                "source": 1,
                "quote": "Answer: B. Carbon dioxide.",
                "basis": "The official answer key marks option B, carbon dioxide.",
            }],
            "issues": [],
            "needs_review": False,
        }
        data.update(overrides)
        return {"text": json.dumps(data), "usage": {"prompt_tokens": 100, "completion_tokens": 50}}

    def test_paper_source_validation_rejects_fake_and_garbled_papers(self):
        with history_db._raw_connect("public") as conn:
            self.assertEqual(
                cp.paper_source_issue(
                    conn, "jee-main", "Class 12 Biology NCERT Solutions",
                    "https://www.vedantu.com/textbook-solutions/ncert-exemplar-solutions-class-12-biology-chapter-6",
                    "Question 1 ... A. ... B. ...",
                ),
                "solution_page",
            )
            self.assertIn(
                cp.paper_source_issue(
                    conn, "bpsc", "BPSC 2024 question paper",
                    "https://example.org/bpsc-2024-paper.pdf",
                    "h[aV H«$mpÝV go VmËn`© A{YH$ \\$gb| CJmZm A{YH$ CnO XoZo dmbo amoJ à{VamoYr nm¡Ym| H$m {dH$mg " * 8,
                ),
                ("non_english_or_garbled", "garbled_text"),
            )
            self.assertEqual(
                cp.paper_source_issue(
                    conn, "jee-main", "Class 10 Science sample paper",
                    "https://example.org/class-10-science.pdf",
                    "This is a class ten science sample paper with general science questions.",
                ),
                "exam_mismatch",
            )
            self.assertIsNone(cp.paper_source_issue(
                conn, "school-boards", "CBSE Class X Science sample paper 2025",
                "https://cbseacademic.nic.in/web_material/SQP/ClassX_2025_26/Science-SQP.pdf",
                "CBSE Class X Science sample question paper 2025 with four options per question.",
            ))

    def test_question_only_paper_is_stored_one_by_one_without_answer_key(self):
        outcome, paper, questions = self._process_paper()
        self.assertEqual(outcome["kind"], "paper")
        self.assertTrue(outcome.get("research"))
        self.assertEqual(outcome.get("questions_synced"), 2)
        self.assertEqual(paper["status"], "researching")
        self.assertEqual(int(paper["item_count"]), 0)
        self.assertEqual(int(paper["question_count"]), 2)
        self.assertEqual(len(questions), 2)
        self.assertEqual([q["question_no"] for q in questions], [1, 2])
        self.assertTrue(all(q["status"] == "queued" for q in questions))
        self.assertTrue(all(q["source_answer"] is None for q in questions))
        # No item is published before research and verification.
        with history_db._raw_connect("public") as conn:
            self.assertEqual(int(conn.execute(
                "SELECT count(*) AS c FROM catalog.items WHERE source_ref->>'kind' = 'previous_year'"
            ).fetchone()["c"]), 0)

    def test_candidate_answer_key_is_only_an_untrusted_hint(self):
        _outcome, paper, questions = self._process_paper()
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                applied = pyq_research.apply_answer_key_to_paper_questions(
                    conn, paper, {1: 1, 2: 2},
                    "https://nta.ac.in/jee-main-2025-answer-key.pdf",
                    {1: "Carbon dioxide is absorbed by plants during photosynthesis."},
                )
                q1 = dict(conn.execute(
                    "SELECT * FROM catalog.previous_year_questions WHERE id = %s",
                    (int(questions[0]["id"]),),
                ).fetchone())
        self.assertEqual(applied["questions_updated"], 2)
        self.assertEqual(q1["source_answer"], 1)
        self.assertEqual(q1["status"], "queued")
        self.assertIn("photosynthesis", q1["source_explanation"])

    def test_evidence_gathering_ranks_official_sources_and_keeps_trusted_only(self):
        def search(_query):
            return [
                {"url": "https://www.facebook.com/random/answer", "title": "Facebook answer", "snippet": "B"},
                {"url": "https://www.examside.com/jee-main-2025-question-1", "title": "ExamSide solution",
                 "snippet": "Question 1 answer: B. Carbon dioxide"},
                {"url": "https://nta.ac.in/jee-main-2025-answer-key.pdf", "title": "Official answer key",
                 "snippet": "1. B"},
            ]

        def fetch(url):
            return {
                "ok": True, "final_url": url, "title": "JEE Main 2025 answer key",
                "text": "JEE Main 2025 answer key. 1. Which gas do plants absorb during photosynthesis? "
                        "Answer: B. Carbon dioxide. 2. Mitochondria.",
            }

        evidence = pyq_research.gather_question_evidence(
            {"stem": "Which gas do plants absorb during photosynthesis?",
             "options": ["Oxygen", "Carbon dioxide", "Nitrogen", "Hydrogen"], "question_no": 1},
            {"exam_slug": "jee-main", "exam_title": "JEE Main", "year": 2025,
             "paper_title": "JEE Main 2025 Shift 1", "source_url": "https://nta.ac.in/paper.pdf"},
            search_fn=search, fetch_fn=fetch, max_queries=1, max_pages=4,
        )
        self.assertTrue(evidence["ok"], evidence)
        urls = [s["url"] for s in evidence["sources"]]
        self.assertTrue(any("nta.ac.in" in u for u in urls))
        self.assertFalse(any("facebook.com" in u for u in urls))
        self.assertTrue(any(s["tier"] == 3 for s in evidence["sources"]))
        self.assertTrue(evidence["sources"][0]["answer_hint"] == 1)
        self.assertIn("Answer: B. Carbon dioxide", evidence["evidence_text"])

    def test_answer_hint_reads_letter_and_numeric_answer_forms(self):
        self.assertEqual(pyq_research._answer_hint("Answer: B. Carbon dioxide.", 4), 1)
        self.assertEqual(pyq_research._answer_hint("Answer (3) Sol. ...", 4), 2)
        self.assertEqual(pyq_research._answer_hint("Official Ans. by NTA (1) 6.", 4), 0)
        self.assertEqual(pyq_research._answer_hint("correct option (4)", 4), 3)
        self.assertIsNone(pyq_research._answer_hint("Answer (7)", 4))
        self.assertIsNone(pyq_research._answer_hint("Answer (4) other column ... Answer (3) this question", 4))
        self.assertEqual(
            pyq_research._answer_hints("Answer (4) other column ... Answer (3) this question", 4),
            [3, 2],
        )

    def test_evidence_excerpt_starts_at_the_question_not_previous_answer(self):
        page = (
            "5. Previous question about geometry? Answer (4) Sol. Previous worked solution. "
            "1. The straight lines l1 and l2 pass through the origin and trisect the line segment "
            "of the line L : 9x + 5y = 45 between the axes. Answer (3) Sol. Working gives option 3. "
            "2. Next question about probability? Answer (1) Sol. Next solution."
        )
        question = {
            "stem": "The straight lines l1 and l2 pass through the origin and trisect the line segment of the line L : 9x + 5y = 45",
            "options": ["a", "b", "c", "d"],
        }
        excerpt = pyq_research._evidence_excerpt(page, question)
        self.assertTrue(excerpt.startswith("1. The straight lines"), excerpt)
        self.assertEqual(pyq_research._answer_hint(excerpt, 4), 2)
        self.assertNotIn("Answer (4)", excerpt)

    def test_paper_source_is_fetched_before_generic_exam_pages(self):
        def search(_query):
            return [
                {"url": "https://nta.ac.in/", "title": "NTA home", "snippet": "Official site",
                 "score": 1.2, "coverage": 0.8},
                {"url": "https://www.examside.com/q1-solution", "title": "Q1 solution",
                 "snippet": "Which gas do plants absorb? Answer B", "score": 1.1, "coverage": 0.7},
            ]

        def fetch(url):
            if url.endswith(".pdf"):
                return {"ok": True, "final_url": url, "title": "JEE Main 2025 solutions",
                        "text": "1. Which gas do plants absorb during photosynthesis? "
                                "Answer (2) Sol. Carbon dioxide is absorbed."}
            if url == "https://nta.ac.in/":
                return {"ok": True, "final_url": url, "title": "NTA home",
                        "text": "National Testing Agency home page with general information."}
            return {"ok": True, "final_url": url, "title": "Q1 solution",
                    "text": "Which gas do plants absorb during photosynthesis? Answer: B. Carbon dioxide."}

        evidence = pyq_research.gather_question_evidence(
            {"stem": "Which gas do plants absorb during photosynthesis?",
             "options": ["Oxygen", "Carbon dioxide", "Nitrogen", "Hydrogen"], "question_no": 1},
            {"exam_slug": "jee-main", "exam_title": "JEE Main", "year": 2025,
             "paper_title": "JEE Main 2025 Shift 1", "source_url": "https://byjus.com/paper-solutions.pdf"},
            search_fn=search, fetch_fn=fetch, max_queries=1, max_pages=4,
        )
        self.assertTrue(evidence["ok"], evidence)
        self.assertEqual(evidence["sources"][0]["url"], "https://byjus.com/paper-solutions.pdf")
        self.assertEqual(evidence["sources"][0]["answer_hint"], 1)
        self.assertIn("EXTRACTED ANSWER HINT (zero-based; verify): 1", evidence["evidence_text"])

    def test_question_precheck_accepts_clean_math_and_rejects_garble(self):
        clean = {
            "stem": "If C(2n, 3) : C(n, 3) = 10 : 1, then the ratio (n^2 + 3n) : (n^2 - 3n + 4) is",
            "options": ["5:4", "4:5", "3:4", "4:3"],
        }
        self.assertEqual(pyq_research.question_precheck(clean), "")
        redacted = dict(clean, stem="The sum of all the ***s of the equation is")
        self.assertEqual(pyq_research.question_precheck(redacted), "redacted_or_garbled")
        garbled = {
            "stem": "h[aV H«$mpÝV go VmËn`© A{YH$ $gb| CJmZm A{YH$ CnO XoZo dmbo amoJ à{VamoYr nm¡Ym| H$m {dH$mg",
            "options": ["A{YH$ $gb| CJmZm", "A{YH$ CnO XoZo dmbo amoJ", "H$_ bmJV H$s IoVr", "O¡{dH$ IoVr"],
        }
        self.assertTrue(pyq_research.question_precheck(garbled))

    def test_paper_time_phrase_extracts_date_and_session_for_queries(self):
        phrase = pyq_research._paper_time_phrase({
            "paper_title": "AnsSol JEEMain 2023 Ph 2 06 04 2023 Morning Paper",
            "source_url": "https://cdn.example.com/AnsSol_06-04-2023_Morning-Paper.pdf",
        })
        self.assertIn("6 April 2023", phrase)
        self.assertIn("Morning", phrase)
        queries = pyq_research.build_search_queries(
            {"stem": "The straight lines l1 and l2 pass through the origin and trisect the line segment",
             "question_no": 1},
            {"exam_title": "JEE Main", "year": 2023, "paper_code": "", "paper_title": "06 04 2023 Morning"},
            limit=4,
        )
        self.assertTrue(any("6 April 2023" in q and "question 1" in q for q in queries))

    def test_research_reply_validation_rejects_low_confidence_missing_citations_and_unresolved(self):
        question = {"stem": "Which gas do plants absorb during photosynthesis?",
                    "options": ["Oxygen", "Carbon dioxide", "Nitrogen", "Hydrogen"], "question_no": 1}
        evidence = self._evidence()
        good = pyq_research.parse_research_reply(self._research_reply()["text"], question, evidence)
        self.assertTrue(good["ok"], good)
        self.assertEqual(good["answer"], 1)
        low = json.loads(self._research_reply(confidence=0.3)["text"])
        self.assertFalse(pyq_research.parse_research_reply(low, question, evidence)["ok"])
        no_cite = json.loads(self._research_reply(citations=[])["text"])
        self.assertEqual(
            pyq_research.parse_research_reply(no_cite, question, evidence)["reason"],
            "research_no_valid_citation",
        )
        unresolved = json.loads(self._research_reply(answer=-1, needs_review=True, citations=[])["text"])
        self.assertFalse(pyq_research.parse_research_reply(unresolved, question, evidence)["ok"])
        fake_quote = json.loads(self._research_reply(citations=[{
            "source": 1, "quote": "A quote that never appears in the cited page.",
            "basis": "Fabricated support.",
        }])["text"])
        self.assertEqual(
            pyq_research.parse_research_reply(fake_quote, question, evidence)["reason"],
            "research_no_valid_citation",
        )
        tier2 = {
            "ok": True, "queries": ["q"],
            "sources": [{
                "n": 1, "title": "Prep solution", "url": "https://www.examside.com/q1",
                "site": "examside.com", "tier": 2, "snippet": "Photosynthesis notes.",
                "excerpt": "Which gas do plants absorb? The answer is not printed explicitly here.",
                "answer_hint": None, "fetched": True,
            }],
            "evidence_text": "[Source 1] Prep solution\nWhich gas do plants absorb? "
                            "The answer is not printed explicitly here.",
            "errors": [],
        }
        single_tier2 = json.loads(self._research_reply(citations=[{
            "source": 1, "quote": "The answer is not printed explicitly here.",
            "basis": "One prep site explains the fact.",
        }])["text"])
        self.assertEqual(
            pyq_research.parse_research_reply(single_tier2, question, tier2)["reason"],
            "research_needs_corroboration",
        )
        high_conf = json.loads(self._research_reply(confidence=0.99, citations=[{
            "source": 1, "quote": "The answer is not printed explicitly here.",
            "basis": "One prep site explains the fact.",
        }])["text"])
        self.assertTrue(pyq_research.parse_research_reply(high_conf, question, tier2)["ok"])
        explicit_hint = dict(tier2)
        explicit_hint["sources"] = [dict(tier2["sources"][0], answer_hint=1,
                                         excerpt="Which gas do plants absorb? Answer: B. Carbon dioxide.")]
        single_hint = json.loads(self._research_reply(citations=[{
            "source": 1, "quote": "Answer: B. Carbon dioxide.", "basis": "Explicit answer on a trusted site.",
        }])["text"])
        self.assertTrue(pyq_research.parse_research_reply(single_hint, question, explicit_hint)["ok"])
        numeric_hint = dict(tier2)
        numeric_hint["sources"] = [dict(tier2["sources"][0], answer_hint=1,
                                        excerpt="Which gas do plants absorb during photosynthesis? Answer (2) Sol.")]
        numeric_reply = json.loads(self._research_reply(citations=[{
            "source": 1, "quote": "Answer (2)", "basis": "Numeric answer from a trusted solution page.",
        }])["text"])
        self.assertTrue(pyq_research.parse_research_reply(numeric_reply, question, numeric_hint)["ok"])
        conflicting = dict(explicit_hint)
        conflicting["sources"] = [dict(tier2["sources"][0], answer_hint=0,
                                       excerpt="Which gas do plants absorb? Answer: A. Oxygen.")]
        conflict_reply = json.loads(self._research_reply(citations=[{
            "source": 1, "quote": "Answer: A. Oxygen.", "basis": "Conflicting hint.",
        }])["text"])
        self.assertEqual(
            pyq_research.parse_research_reply(conflict_reply, question, conflicting)["reason"],
            "research_no_valid_citation",
        )
        trivial_quote = json.loads(self._research_reply(citations=[{
            "source": 1, "quote": "the", "basis": "Trivial word.",
        }])["text"])
        self.assertEqual(
            pyq_research.parse_research_reply(trivial_quote, question, evidence)["reason"],
            "research_no_valid_citation",
        )
        snippet_quote = json.loads(self._research_reply(citations=[{
            "source": 1, "quote": "1. B Carbon dioxide", "basis": "Only in search snippet.",
        }])["text"])
        self.assertEqual(
            pyq_research.parse_research_reply(snippet_quote, question, evidence)["reason"],
            "research_no_valid_citation",
        )
        unbasis = json.loads(self._research_reply(citations=[{
            "source": 1, "quote": "Answer: B. Carbon dioxide.", "basis": "",
        }])["text"])
        self.assertEqual(
            pyq_research.parse_research_reply(unbasis, question, evidence)["reason"],
            "research_no_valid_citation",
        )

    def test_run_research_uses_web_evidence_and_llm(self):
        with history_db._raw_connect("public") as conn:
            _outcome, _paper, questions = self._process_paper()
            qrow = questions[0]
        paper = {
            "exam_slug": "jee-main", "exam_title": "JEE Main", "year": 2025,
            "paper_title": "JEE Main 2025 Shift 1", "paper_code": "",
            "source_url": "https://nta.ac.in/jee-main-2025-shift-1-question-paper.pdf",
        }
        question = {
            "id": int(qrow["id"]), "question_no": 1, "stem": qrow["stem"], "options": qrow["options"],
            "source_answer": None, "source_explanation": "", "source_kind": "paper",
        }
        seen = {}

        def runner(prompt, timeout=None):
            seen["prompt"] = prompt
            return self._research_reply()

        with mock.patch.object(pyq_research, "gather_question_evidence", return_value=self._evidence()):
            result = pyq_research.run_question_research(
                question, paper, search_fn=lambda q: [], fetch_fn=lambda u: {}, runner=runner,
            )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["answer"], 1)
        self.assertIn("WEB_EVIDENCE", seen["prompt"])
        self.assertIn("CANDIDATE ANSWER FROM PAPER OR KEY (untrusted", seen["prompt"])

    def test_apply_research_result_publishes_verified_item_and_updates_paper(self):
        _outcome, paper, questions = self._process_paper()
        qrow = questions[0]
        research = {
            "ok": True, "answer": 1, "confidence": 0.94, "solution": SOLUTION,
            "citations": [{"source": 1, "url": "https://nta.ac.in/jee-main-2025-answer-key.pdf",
                           "title": "Official answer key", "site": "nta.ac.in", "tier": 3,
                           "quote": "Answer: B. Carbon dioxide.", "basis": "Official key."}],
            "issues": [], "answer_origin": "official_key",
            "queries": ["jee main 2025 gas answer"], "_evidence_text": self._evidence()["evidence_text"],
        }
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                qrow_live = dict(conn.execute(
                    "SELECT * FROM catalog.previous_year_questions WHERE id = %s", (int(qrow["id"]),),
                ).fetchone())
                paper_live = dict(conn.execute(
                    "SELECT * FROM catalog.previous_year_papers WHERE id = %s", (int(paper["id"]),),
                ).fetchone())
                outcome = pyq_research.apply_research_result(
                    conn, qrow_live, paper_live, research,
                    passage_fn=lambda item, ev: {"passage": PASSAGE},
                )
                item = dict(conn.execute(
                    "SELECT * FROM catalog.items WHERE id = %s", (int(outcome["item_id"]),),
                ).fetchone())
                q_after = dict(conn.execute(
                    "SELECT * FROM catalog.previous_year_questions WHERE id = %s", (int(qrow["id"]),),
                ).fetchone())
                paper_after = dict(conn.execute(
                    "SELECT * FROM catalog.previous_year_papers WHERE id = %s", (int(paper["id"]),),
                ).fetchone())
        self.assertEqual(outcome["status"], "published")
        self.assertEqual(item["status"], "approved")
        self.assertEqual(item["answer"], 1)
        self.assertEqual(item["options"][1], "Carbon dioxide")
        self.assertTrue((item["payload"] or {}).get("passage"))
        self.assertEqual((item["payload"] or {}).get("pyq_research", {}).get("answer_origin"), "official_key")
        self.assertEqual((item["source_ref"] or {}).get("research", {}).get("confidence"), 0.94)
        self.assertEqual(q_after["status"], "published")
        self.assertEqual(int(q_after["item_id"]), int(item["id"]))
        self.assertEqual(paper_after["status"], "researching")
        self.assertEqual(int(paper_after["item_count"]), 1)
        checked = mcq_eval.evaluate_item({
            "question": item["stem"], "options": item["options"], "answer": item["answer"],
            "explanation": item["explanation"], "question_format": item["format"],
            "passage": (item["payload"] or {}).get("passage") or "",
        }, require_passage=True)
        self.assertTrue(checked["ready"], checked)

    def test_passage_failure_keeps_verified_research_without_burning_attempts(self):
        _outcome, paper, questions = self._process_paper()
        qrow = questions[0]
        research = {
            "ok": True, "answer": 1, "confidence": 0.94, "solution": SOLUTION,
            "citations": [{"source": 1, "url": "https://nta.ac.in/key.pdf", "tier": 3,
                           "quote": "Answer: B. Carbon dioxide.", "basis": "Official key."}],
            "issues": [], "answer_origin": "official_key", "queries": [],
            "_evidence_text": self._evidence()["evidence_text"],
        }
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                q = dict(conn.execute(
                    "SELECT * FROM catalog.previous_year_questions WHERE id = %s", (int(qrow["id"]),),
                ).fetchone())
                p = dict(conn.execute(
                    "SELECT * FROM catalog.previous_year_papers WHERE id = %s", (int(paper["id"]),),
                ).fetchone())
                result = pyq_research.apply_research_result(
                    conn, q, p, research, passage_fn=lambda item, ev: {"passage": ""},
                )
                after = dict(conn.execute(
                    "SELECT * FROM catalog.previous_year_questions "
                    "WHERE id = %s", (int(qrow["id"]),),
                ).fetchone())
                items = int(conn.execute(
                    "SELECT count(*) AS c FROM catalog.items WHERE source_ref->>'kind' = 'previous_year'"
                ).fetchone()["c"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "queued")
        self.assertEqual(after["status"], "queued")
        self.assertEqual(int(after["attempts"]), 0)
        self.assertIsNone(after["answer"])
        self.assertEqual(after["research"]["status"], "candidate_pending")
        self.assertEqual(after["research"]["answer"], 1)
        self.assertIn("Carbon dioxide", after["research"]["solution"])
        cached = pyq_research._cached_verified_research(after)
        self.assertIsNotNone(cached)
        self.assertTrue(cached["ok"])
        self.assertEqual(items, 0)

    def test_unresolved_research_retries_then_quarantines_without_publishing(self):
        _outcome, paper, questions = self._process_paper()
        qrow = questions[0]
        for attempt in range(1, 4):
            with history_db._raw_connect("public") as conn:
                with conn.transaction():
                    current = dict(conn.execute(
                        "SELECT * FROM catalog.previous_year_questions WHERE id = %s", (int(qrow["id"]),),
                    ).fetchone())
                    paper_live = dict(conn.execute(
                        "SELECT * FROM catalog.previous_year_papers WHERE id = %s", (int(paper["id"]),),
                    ).fetchone())
                    outcome = pyq_research.apply_research_result(
                        conn, current, paper_live,
                        {"ok": False, "reason": "research_no_valid_citation", "confidence": 0.4,
                         "issues": ["missing_evidence"], "citations": []},
                    )
                    row = dict(conn.execute(
                        "SELECT status, attempts FROM catalog.previous_year_questions WHERE id = %s",
                        (int(qrow["id"]),),
                    ).fetchone())
            self.assertFalse(outcome["ok"])
            self.assertEqual(row["attempts"], attempt)
            if attempt < 3:
                self.assertEqual(row["status"], "queued")
                with history_db._raw_connect("public") as conn:
                    with conn.transaction():
                        conn.execute(
                            "UPDATE catalog.previous_year_questions SET next_research_at = now() "
                            "WHERE id = %s", (int(qrow["id"]),),
                        )
            else:
                self.assertEqual(row["status"], "quarantined")
        with history_db._raw_connect("public") as conn:
            self.assertEqual(int(conn.execute(
                "SELECT count(*) AS c FROM catalog.items WHERE source_ref->>'kind' = 'previous_year'"
            ).fetchone()["c"]), 0)

    def test_planner_task_handler_researches_one_question_and_is_idempotent(self):
        _outcome, paper, questions = self._process_paper()
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                plan = pyq_research.plan_question_research(conn)
                task = conn.execute(
                    "SELECT * FROM catalog.agent_tasks WHERE kind = %s AND status = 'queued' ORDER BY id LIMIT 1",
                    (pyq_research.KIND_RESEARCH,),
                ).fetchone()
        self.assertEqual(int(plan.get("enqueued") or 0), 2)
        self.assertIsNotNone(task)
        task = dict(task)
        with mock.patch.object(pyq_research, "gather_question_evidence", return_value=self._evidence()), \
             mock.patch.object(pyq_research, "research_timeout_seconds", return_value=30.0), \
             mock.patch("tutor_harness.pi_pyq_research_available", return_value=True), \
             mock.patch("tutor_harness.run_mcq_pyq_research", return_value=self._research_reply()), \
             mock.patch.object(item_content, "generate_passage", return_value={"passage": PASSAGE, "usage": {}}):
            result = pyq_research.handle_question_research_task({"task_id": int(task["id"])})
            again = pyq_research.handle_question_research_task({"task_id": int(task["id"])})
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(result.get("question_status"), "published", result)
        self.assertEqual(again.get("task_id"), task["id"])
        with history_db._raw_connect("public") as conn:
            task_after = dict(conn.execute(
                "SELECT status, result FROM catalog.agent_tasks WHERE id = %s", (int(task["id"]),),
            ).fetchone())
            proc = dict(conn.execute(
                "SELECT status, result FROM catalog.agent_tasks WHERE id = %s", (int(task["id"]),),
            ).fetchone())
            approved = int(conn.execute(
                "SELECT count(*) AS c FROM catalog.items WHERE status = 'approved' "
                "AND source_ref->>'kind' = 'previous_year'"
            ).fetchone()["c"])
        self.assertEqual(task_after["status"], "done")
        self.assertEqual(proc["status"], "done")
        self.assertEqual(approved, 1)

    def test_duplicate_question_is_linked_not_published_twice(self):
        _outcome, paper, questions = self._process_paper()
        qrow = questions[0]
        research = {
            "ok": True, "answer": 1, "confidence": 0.94, "solution": SOLUTION,
            "citations": [{"source": 1, "url": "https://nta.ac.in/key.pdf", "tier": 3,
                           "quote": "Answer: B. Carbon dioxide.", "basis": "Official key."}],
            "issues": [], "answer_origin": "official_key", "queries": [],
            "_evidence_text": self._evidence()["evidence_text"],
        }
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                q = dict(conn.execute(
                    "SELECT * FROM catalog.previous_year_questions WHERE id = %s", (int(qrow["id"]),),
                ).fetchone())
                p = dict(conn.execute(
                    "SELECT * FROM catalog.previous_year_papers WHERE id = %s", (int(paper["id"]),),
                ).fetchone())
                first = pyq_research.apply_research_result(
                    conn, q, p, research, passage_fn=lambda item, ev: {"passage": PASSAGE},
                )
                # A second question with the same stem and options is a duplicate.
                conn.execute(
                    "INSERT INTO catalog.previous_year_questions (paper_id, question_no, stem, options, status) "
                    "VALUES (%s, 99, %s, %s, 'queued')",
                    (int(paper["id"]), q["stem"], history_db._jsonb(q["options"])),
                )
                q2 = dict(conn.execute(
                    "SELECT * FROM catalog.previous_year_questions WHERE paper_id = %s AND question_no = 99",
                    (int(paper["id"]),),
                ).fetchone())
                second = pyq_research.apply_research_result(
                    conn, q2, p, research, passage_fn=lambda item, ev: {"passage": PASSAGE},
                )
                after = dict(conn.execute(
                    "SELECT status, item_id FROM catalog.previous_year_questions WHERE id = %s",
                    (int(q2["id"]),),
                ).fetchone())
                count = int(conn.execute(
                    "SELECT count(*) AS c FROM catalog.items WHERE source_ref->>'kind' = 'previous_year'"
                ).fetchone()["c"])
        self.assertEqual(first["status"], "published")
        self.assertEqual(second["status"], "duplicate")
        self.assertEqual(after["status"], "duplicate")
        self.assertEqual(int(after["item_id"]), int(first["item_id"]))
        self.assertEqual(count, 1)

    def test_infrastructure_failures_do_not_consume_attempts_or_quarantine(self):
        _outcome, paper, questions = self._process_paper()
        qrow = questions[0]
        self.assertTrue(pyq_research.is_infrastructure_failure(
            "research_writer_failed: Pi failed: 429 all_keys_cooling"))
        self.assertTrue(pyq_research.is_infrastructure_failure(
            "research_writer_failed: 402 insufficient_balance"))
        self.assertFalse(pyq_research.is_infrastructure_failure("research_unresolved"))
        self.assertFalse(pyq_research.is_infrastructure_failure("research_needs_corroboration"))
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                for attempt in range(5):
                    q = dict(conn.execute(
                        "SELECT * FROM catalog.previous_year_questions WHERE id = %s",
                        (int(qrow["id"]),),
                    ).fetchone())
                    p = dict(conn.execute(
                        "SELECT * FROM catalog.previous_year_papers WHERE id = %s",
                        (int(paper["id"]),),
                    ).fetchone())
                    result = pyq_research.apply_research_result(conn, q, p, {
                        "ok": False,
                        "reason": "research_writer_failed: 429 all_keys_cooling",
                    })
                after = dict(conn.execute(
                    "SELECT status, attempts, next_research_at, last_error FROM catalog.previous_year_questions "
                    "WHERE id = %s", (int(qrow["id"]),),
                ).fetchone())
                due = conn.execute(
                    "SELECT next_research_at > now() AS delayed FROM catalog.previous_year_questions WHERE id = %s",
                    (int(qrow["id"]),),
                ).fetchone()["delayed"]
        self.assertTrue(result.get("transient"))
        self.assertEqual(result["status"], "queued")
        self.assertEqual(after["status"], "queued")
        self.assertEqual(int(after["attempts"]), 0)
        self.assertIn("all_keys_cooling", after["last_error"])
        self.assertTrue(due)

    def test_handler_requeues_provider_failure_without_quarantine(self):
        _outcome, paper, questions = self._process_paper()
        qrow = questions[0]
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                task = catalog_ops.enqueue_task(
                    kind=pyq_research.KIND_RESEARCH, target={"question_id": int(qrow["id"])},
                    priority=65, dedupe_key="pyq_research:question:%d" % int(qrow["id"]), conn=conn,
                )
        with mock.patch.object(
            pyq_research, "run_question_research",
            return_value={"ok": False, "reason": "research_writer_failed: 429 all_keys_cooling"},
        ):
            result = pyq_research.handle_question_research_task({"task_id": int(task["id"])})
        with history_db._raw_connect("public") as conn:
            after = dict(conn.execute(
                "SELECT status, attempts, last_error FROM catalog.previous_year_questions WHERE id = %s",
                (int(qrow["id"]),),
            ).fetchone())
        self.assertTrue(result.get("transient"))
        self.assertEqual(after["status"], "queued")
        self.assertEqual(int(after["attempts"]), 0)
        self.assertIn("all_keys_cooling", after["last_error"])

    def test_planner_recovers_wrongly_quarantined_questions_and_pauses_outage(self):
        _outcome, paper, questions = self._process_paper()
        qrow = questions[0]
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.previous_year_questions SET status = 'quarantined', attempts = 3, "
                    "last_error = 'research_writer_failed: 429 all_keys_cooling' WHERE id = %s",
                    (int(qrow["id"]),),
                )
                for idx in range(6):
                    conn.execute(
                        "INSERT INTO catalog.agent_tasks (kind, target, status, result, dedupe_key) "
                        "VALUES (%s, %s, 'done', %s, %s)",
                        (pyq_research.KIND_RESEARCH, history_db._jsonb({"question_id": 91000 + idx}),
                         history_db._jsonb({"ok": False, "reason": "research_writer_failed: 429 all_keys_cooling"}),
                         "outage-test-%d-%s" % (idx, uuid.uuid4().hex[:6])),
                    )
                paused_plan = pyq_research.plan_question_research(conn)
                after_reset = dict(conn.execute(
                    "SELECT status, attempts, last_error FROM catalog.previous_year_questions WHERE id = %s",
                    (int(qrow["id"]),),
                ).fetchone())
                # After the breaker window ages out the planner resumes and enqueues it.
                conn.execute(
                    "UPDATE catalog.agent_tasks SET updated_at = now() - interval '2 hours' "
                    "WHERE dedupe_key LIKE 'outage-test-%'"
                )
                resumed = pyq_research.plan_question_research(conn)
                task_count = int(conn.execute(
                    "SELECT count(*) AS c FROM catalog.agent_tasks WHERE kind = %s AND status = 'queued'",
                    (pyq_research.KIND_RESEARCH,),
                ).fetchone()["c"])
        self.assertEqual(paused_plan.get("paused"), "provider_unhealthy")
        self.assertEqual(after_reset["status"], "queued")
        self.assertEqual(int(after_reset["attempts"]), 0)
        self.assertEqual(after_reset["last_error"], "")
        self.assertNotEqual(resumed.get("paused"), "provider_unhealthy")
        self.assertGreaterEqual(int(resumed.get("enqueued") or 0), 1)
        self.assertGreaterEqual(task_count, 1)

    def test_planner_breaker_ignores_normal_unresolved_results(self):
        _outcome, paper, questions = self._process_paper()
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                for idx in range(6):
                    conn.execute(
                        "INSERT INTO catalog.agent_tasks (kind, target, status, result, dedupe_key) "
                        "VALUES (%s, %s, 'done', %s, %s)",
                        (pyq_research.KIND_RESEARCH, history_db._jsonb({"question_id": 90000 + idx}),
                         history_db._jsonb({"ok": False, "reason": "research_unresolved"}),
                         "unresolved-test-%d-%s" % (idx, uuid.uuid4().hex[:6])),
                    )
                plan = pyq_research.plan_question_research(conn)
                tasks = int(conn.execute(
                    "SELECT count(*) AS c FROM catalog.agent_tasks WHERE kind = %s AND status = 'queued'",
                    (pyq_research.KIND_RESEARCH,),
                ).fetchone()["c"])
        self.assertNotEqual(plan.get("paused"), "provider_unhealthy", plan)
        self.assertGreaterEqual(tasks, 1)
        self.assertGreaterEqual(int(plan.get("enqueued") or 0), 1)

    def test_passage_provider_outage_keeps_cached_research_and_attempt_budget(self):
        _outcome, paper, questions = self._process_paper()
        qrow = questions[0]
        research = {
            "ok": True, "answer": 1, "confidence": 0.94, "solution": SOLUTION,
            "citations": [{"source": 1, "url": "https://nta.ac.in/key.pdf", "tier": 3,
                           "quote": "Answer: B. Carbon dioxide.", "basis": "Official key."}],
            "issues": [], "answer_origin": "official_key", "queries": [],
            "_evidence_text": self._evidence()["evidence_text"],
        }
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                for _ in range(6):
                    q = dict(conn.execute(
                        "SELECT * FROM catalog.previous_year_questions WHERE id = %s",
                        (int(qrow["id"]),),
                    ).fetchone())
                    p = dict(conn.execute(
                        "SELECT * FROM catalog.previous_year_papers WHERE id = %s",
                        (int(paper["id"]),),
                    ).fetchone())
                    failed = pyq_research.apply_research_result(
                        conn, q, p, research,
                        passage_fn=lambda item, ev: (_ for _ in ()).throw(
                            RuntimeError("429 all_keys_cooling")),
                    )
                after = dict(conn.execute(
                    "SELECT * FROM catalog.previous_year_questions WHERE id = %s",
                    (int(qrow["id"]),),
                ).fetchone())
                cached = pyq_research._cached_verified_research(after)
                self.assertEqual(after["status"], "queued")
                self.assertEqual(int(after["attempts"]), 0)
                self.assertEqual(int(after["research"].get("candidate_attempts") or 0), 0)
                self.assertIsNotNone(cached)
                self.assertEqual(cached["answer"], 1)
                self.assertTrue(failed.get("transient"))
                # When the provider returns, cached research publishes without new web/LLM work.
                published = pyq_research.apply_research_result(
                    conn, after, p, cached,
                    passage_fn=lambda item, ev: {"passage": PASSAGE},
                )
        self.assertEqual(published["status"], "published", published)
        self.assertEqual(published["answer"], 1)

    def test_handler_rejects_garbled_question_without_llm_or_search(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                paper = dict(conn.execute(
                    "INSERT INTO catalog.previous_year_papers (slug, exam_slug, exam_title, year, "
                    "paper_title, source_url, source_site, status, question_count) "
                    "VALUES (%s, 'bpsc', 'Bihar PSC', 2024, 'BPSC 2024 paper', "
                    "'https://example.org/bpsc-2024.pdf', 'example.org', 'researching', 1) RETURNING *",
                    ("test-garbled-" + uuid.uuid4().hex[:8],),
                ).fetchone())
                q = dict(conn.execute(
                    "INSERT INTO catalog.previous_year_questions (paper_id, question_no, stem, options, status) "
                    "VALUES (%s, 1, %s, %s, 'queued') RETURNING *",
                    (int(paper["id"]),
                     "h[aV H«$mpÝV go VmËn`© A{YH$ \\$gb| CJmZm A{YH$ CnO XoZo dmbo amoJ à{VamoYr nm¡Ym| H$m {dH$mg",
                     history_db._jsonb(["A{YH$ \\$gb| CJmZm", "A{YH$ CnO XoZo dmbo amoJ",
                                        "H$_ bmJV H$s IoVr", "O¡{dH$ IoVr"])),
                ).fetchone())
                task = catalog_ops.enqueue_task(
                    kind=pyq_research.KIND_RESEARCH, target={"question_id": int(q["id"])},
                    priority=65, dedupe_key="pyq_research:question:%d" % int(q["id"]), conn=conn,
                )
        with mock.patch("tutor_harness.pi_pyq_research_available", side_effect=AssertionError("should not call LLM")):
            result = pyq_research.handle_question_research_task({"task_id": int(task["id"])})
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(result.get("question_status"), "rejected")
        with history_db._raw_connect("public") as conn:
            row = dict(conn.execute(
                "SELECT status, last_error FROM catalog.previous_year_questions WHERE id = %s",
                (int(q["id"]),),
            ).fetchone())
            items = int(conn.execute(
                "SELECT count(*) AS c FROM catalog.items WHERE source_ref->>'paper_slug' = %s",
                (paper["slug"],),
            ).fetchone()["c"])
        self.assertEqual(row["status"], "rejected")
        self.assertIn("invalid_question", row["last_error"])
        self.assertEqual(items, 0)

    def test_redirected_duplicate_and_snippet_only_sources_are_not_counted(self):
        _outcome, paper, questions = self._process_paper()
        question = dict(questions[0])
        question["options"] = pyq_research._json_load(question.get("options"), [])
        search_results = [
            {"url": "https://www.examside.com/q1", "title": "Q1", "snippet": "Answer B"},
            {"url": "https://www.examside.com/q1-amp", "title": "Q1 amp", "snippet": "Answer B"},
            {"url": "https://www.examside.com/unrelated", "title": "Other", "snippet": "Answer: B. Carbon dioxide."},
        ]

        def _fetch(url):
            if url.endswith("unrelated"):
                return {"ok": True, "final_url": url, "title": "Other",
                        "text": "Unrelated page body about something else entirely."}
            return {"ok": True, "final_url": "https://www.examside.com/q1",
                    "title": "Solution", "snippet": "Answer B",
                    "text": "Which gas do plants absorb during photosynthesis? Answer: B. Carbon dioxide."}

        real_excerpt = pyq_research._evidence_excerpt
        with mock.patch.object(
            pyq_research, "_evidence_excerpt",
            side_effect=lambda text, q: "" if "Unrelated page body" in text else real_excerpt(text, q),
        ):
            evidence = pyq_research.gather_question_evidence(
                question, paper,
                search_fn=lambda query: {"results": search_results},
                fetch_fn=_fetch, max_pages=6,
            )
        self.assertTrue(evidence["ok"], evidence)
        self.assertEqual(len(evidence["sources"]), 1)
        self.assertEqual(evidence["sources"][0]["url"], "https://www.examside.com/q1")

    def test_semantic_duplicate_does_not_upgrade_quarantined_item(self):
        _outcome, paper, questions = self._process_paper()
        qrow = questions[0]
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                topic_id = int(conn.execute(
                    "SELECT id FROM catalog.topics ORDER BY id LIMIT 1"
                ).fetchone()["id"])
                other = conn.execute(
                    "INSERT INTO catalog.items (fingerprint, topic_id, format, stem, options, answer, "
                    "explanation, payload, source_ref, status, quality) "
                    "VALUES (%s, %s, 'single_best', %s, %s, %s, %s, '{}'::jsonb, '{}'::jsonb, 'approved', 90) "
                    "RETURNING id",
                    ("pyqtest-sem-" + uuid.uuid4().hex, topic_id,
                     "Another wording of the photosynthesis gas question?",
                     history_db._jsonb(qrow["options"]), history_db._jsonb(1),
                     history_db._jsonb({"core": "Existing approved explanation.", "option_notes": [], "takeaway": ""})),
                ).fetchone()
                other_id = int(other["id"])
                old = conn.execute(
                    "INSERT INTO catalog.items (fingerprint, topic_id, format, stem, options, answer, "
                    "explanation, payload, source_ref, status, quality) "
                    "VALUES (%s, %s, 'single_best', %s, %s, %s, %s, '{}'::jsonb, %s, 'quarantined', 50) "
                    "RETURNING id",
                    ("pyqtest-q-" + uuid.uuid4().hex, topic_id, qrow["stem"],
                     history_db._jsonb(qrow["options"]), history_db._jsonb(0),
                     history_db._jsonb({"core": "Old explanation sufficient length.", "option_notes": [], "takeaway": ""}),
                     history_db._jsonb({"kind": "previous_year", "paper_slug": paper["slug"]})),
                ).fetchone()
                old_id = int(old["id"])
                conn.execute(
                    "UPDATE catalog.previous_year_questions SET item_id = %s WHERE id = %s",
                    (old_id, int(qrow["id"])),
                )
                q = dict(conn.execute(
                    "SELECT * FROM catalog.previous_year_questions WHERE id = %s", (int(qrow["id"]),),
                ).fetchone())
                p = dict(conn.execute(
                    "SELECT * FROM catalog.previous_year_papers WHERE id = %s", (int(paper["id"]),),
                ).fetchone())
                research = {
                    "ok": True, "answer": 1, "confidence": 0.94, "solution": SOLUTION,
                    "citations": [{"source": 1, "url": "https://nta.ac.in/key.pdf", "tier": 3,
                                   "quote": "Answer: B. Carbon dioxide.", "basis": "Official key."}],
                    "issues": [], "answer_origin": "official_key", "queries": [],
                    "_evidence_text": self._evidence()["evidence_text"],
                }
                fake_result = {
                    "accepted": [],
                    "rejected": [{
                        "primary_reason": "same_fact_same_perspective",
                        "reasons": ["same_fact_same_perspective"],
                        "matches": [{"matched_item_id": other_id,
                                     "matched_question": "Another wording..."}],
                    }],
                }
                with mock.patch.object(
                    pyq_research.mcq_uniqueness, "filter_candidates", return_value=fake_result,
                ):
                    outcome = pyq_research.apply_research_result(
                        conn, q, p, research,
                        passage_fn=lambda item, ev: {"passage": PASSAGE},
                    )
                old_status = conn.execute(
                    "SELECT status FROM catalog.items WHERE id = %s", (old_id,),
                ).fetchone()["status"]
                linked = dict(conn.execute(
                    "SELECT status, item_id, research, source_answer FROM catalog.previous_year_questions "
                    "WHERE id = %s", (int(qrow["id"]),),
                ).fetchone())
        self.assertEqual(outcome["status"], "duplicate")
        self.assertEqual(outcome["item_id"], other_id)
        self.assertEqual(old_status, "quarantined")
        self.assertEqual(linked["status"], "duplicate")
        self.assertEqual(int(linked["item_id"]), other_id)
        self.assertEqual(linked["research"]["duplicate"]["reason"], "same_fact_same_perspective")

    def test_answer_key_update_during_research_persists_and_clears_cache(self):
        _outcome, paper, questions = self._process_paper()
        q1 = questions[0]
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.previous_year_questions SET status = 'researching', "
                    "research = %s WHERE id = %s",
                    (history_db._jsonb({"status": "candidate_pending", "answer": 0,
                                        "solution": SOLUTION, "confidence": 0.9,
                                        "citations": [{"source": 1}],
                                        "question_hash": "stale"}), int(q1["id"])),
                )
                applied = pyq_research.apply_answer_key_to_paper_questions(
                    conn, paper, {1: 1}, "https://nta.ac.in/jee-main-2025-answer-key.pdf",
                    {1: "New explanation from the key update for photosynthesis."},
                )
                after = dict(conn.execute(
                    "SELECT * FROM catalog.previous_year_questions WHERE id = %s", (int(q1["id"]),),
                ).fetchone())
        self.assertEqual(int(after["status"] == "researching"), 1)
        self.assertEqual(after["source_answer"], 1)
        self.assertEqual(after["research"], {})
        self.assertIsNone(pyq_research._cached_verified_research(after))
        self.assertGreaterEqual(applied["questions_updated"], 1)

    def test_existing_quarantined_item_is_upgraded_in_place(self):
        _outcome, paper, questions = self._process_paper()
        qrow = questions[0]
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                fp = "pyq-test-" + uuid.uuid4().hex
                old = conn.execute(
                    "INSERT INTO catalog.items (fingerprint, topic_id, format, stem, options, answer, "
                    "explanation, payload, source_ref, status, quality) "
                    "SELECT %s, id, 'single_best', %s, %s, %s, %s, %s, %s, 'quarantined', 50 "
                    "FROM catalog.topics ORDER BY id LIMIT 1 RETURNING id",
                    (fp, qrow["stem"], history_db._jsonb(qrow["options"]),
                     history_db._jsonb(0),
                     history_db._jsonb({"core": "Old explanation.", "option_notes": [], "takeaway": ""}),
                     history_db._jsonb({"previous_year": {"paper_slug": paper["slug"]}}),
                     history_db._jsonb(cp._base_paper_ref(paper, {"question_no": 1}, "JEE Main 2025", ""))
                     if hasattr(cp, "_base_paper_ref") else history_db._jsonb({"kind": "previous_year"})),
                ).fetchone()
                old_id = int(old["id"])
                conn.execute(
                    "UPDATE catalog.previous_year_questions SET item_id = %s WHERE id = %s",
                    (old_id, int(qrow["id"])),
                )
                qlive = dict(conn.execute(
                    "SELECT * FROM catalog.previous_year_questions WHERE id = %s", (int(qrow["id"]),),
                ).fetchone())
                plive = dict(conn.execute(
                    "SELECT * FROM catalog.previous_year_papers WHERE id = %s", (int(paper["id"]),),
                ).fetchone())
                research = {
                    "ok": True, "answer": 1, "confidence": 0.94, "solution": SOLUTION,
                    "citations": [{"source": 1, "url": "https://nta.ac.in/key.pdf", "tier": 3,
                                   "quote": "Answer: B. Carbon dioxide.", "basis": "Official key."}],
                    "issues": [], "answer_origin": "official_key", "queries": [],
                    "_evidence_text": self._evidence()["evidence_text"],
                }
                outcome = pyq_research.apply_research_result(
                    conn, qlive, plive, research,
                    passage_fn=lambda item, ev: {"passage": PASSAGE},
                )
                row = dict(conn.execute(
                    "SELECT status, answer, stem, payload FROM catalog.items WHERE id = %s",
                    (old_id,),
                ).fetchone())
                total = int(conn.execute(
                    "SELECT count(*) AS c FROM catalog.items WHERE source_ref->>'kind' = 'previous_year'",
                ).fetchone()["c"])
                fp_after = conn.execute(
                    "SELECT fingerprint FROM catalog.items WHERE id = %s", (old_id,),
                ).fetchone()["fingerprint"]
        self.assertEqual(outcome["status"], "published")
        self.assertEqual(outcome["item_id"], old_id)
        self.assertEqual(row["status"], "approved")
        self.assertEqual(row["answer"], 1)
        self.assertTrue((row["payload"] or {}).get("pyq_research"))
        self.assertNotEqual(fp_after, fp)
        self.assertEqual(total, 1)


if __name__ == "__main__":
    unittest.main()
