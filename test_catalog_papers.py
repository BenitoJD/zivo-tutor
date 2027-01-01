#!/usr/bin/env python3
"""Tests for the previous-year question paper crawler, shelf API and UI."""
from __future__ import annotations

import json
import os
import unittest
import uuid
from unittest import mock

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import catalog_papers as cp
import catalog_seed
import feature_prep
import history_db
import mcq_explainers
import mcq_site
import mcq_surface
import prep_service
import schema_migrations
import tenant

SQP_URL = "https://cbseacademic.nic.in/web_material/SQP/ClassX_2025_26/Science-SQP.pdf"
MS_URL = "https://cbseacademic.nic.in/web_material/SQP/ClassX_2025_26/Science-MS.pdf"
INDEX_URL = "https://cbseacademic.nic.in/sqp_classx_2025-26.html"

SQP_TEXT = """SCIENCE SAMPLE QUESTION PAPER CLASS X 2025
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

3 What is the chemical formula of water?
A. CO2
B. H2O
C. O2
D. NaCl

4 Which of these is a scalar quantity?
A. Velocity
B. Acceleration
C. Force
D. Speed
"""

MS_TEXT = """SCIENCE MARKING SCHEME CLASS X 2025
1 B. Carbon dioxide is the gas absorbed for photosynthesis. Oxygen is released as a byproduct rather than absorbed, nitrogen is not used as a carbon source, and hydrogen is not absorbed as a gas. 1
2 C. Mitochondria is the powerhouse of the cell because it releases energy as ATP. Ribosomes build proteins, the nucleus stores genetic material, and the Golgi body packages proteins. 1
3 B. H2O is the chemical formula of water because it has two hydrogen atoms and one oxygen atom. CO2 contains carbon and oxygen, O2 is oxygen gas, and NaCl is sodium chloride. 1
4 D. Speed is a scalar quantity because it has magnitude only. Velocity, acceleration and force are vector quantities with direction, so they are not scalars. 1
"""


def _two_column_page(left_lines, right_lines):
    width = 46
    rows = []
    for idx in range(max(len(left_lines), len(right_lines))):
        left = left_lines[idx] if idx < len(left_lines) else ""
        right = right_lines[idx] if idx < len(right_lines) else ""
        if right:
            rows.append(left.ljust(width) + "    " + right)
        else:
            rows.append(left)
    return "\n".join(rows)


def _clean_tables():
    with history_db._raw_connect("public") as conn:
        with conn.transaction():
            conn.execute("DELETE FROM catalog.items WHERE source_ref->>'kind' = 'previous_year'")
            conn.execute("DELETE FROM catalog.previous_year_papers")
            conn.execute("DELETE FROM catalog.paper_sources")
            conn.execute("DELETE FROM catalog.paper_queries")
            conn.execute("DELETE FROM catalog.paper_answer_keys")
            conn.execute("DELETE FROM catalog.exam_syllabi")
            discovered = [str(r["slug"]) for r in conn.execute(
                "SELECT slug FROM catalog.exam_directory WHERE source = 'discovered'"
            ).fetchall()]
            if discovered:
                conn.execute("DELETE FROM catalog.exams WHERE slug = ANY(%s::text[])", (discovered,))
            discovered = [str(r["slug"]) for r in conn.execute(
                "SELECT slug FROM catalog.exam_directory WHERE source = 'discovered'"
            ).fetchall()]
            if discovered:
                conn.execute("DELETE FROM catalog.exams WHERE slug = ANY(%s::text[])", (discovered,))
            conn.execute("DELETE FROM catalog.exam_directory WHERE source = 'discovered'")
            conn.execute("DELETE FROM catalog.agent_tasks WHERE kind = %s", (cp.KIND_REFRESH,))
            conn.execute("DELETE FROM catalog.agent_tasks WHERE dedupe_key LIKE 'refill:exam:%%'")
            conn.execute("DELETE FROM catalog.pipeline_heartbeats WHERE pipeline = %s", (cp.PIPELINE_PAPERS,))
            conn.execute("DELETE FROM catalog.topics WHERE slug LIKE 'previous-year-%'")


def _fake_fetch_factory(docs):
    def _fetch(url):
        doc = docs.get(url)
        if doc is None:
            return {"ok": False, "error": "HTTP 404"}
        out = {"ok": True, "final_url": url, "links": [], "format": "html", "bytes": 500}
        out.update(doc)
        return out
    return _fetch


class FakeHandler:
    def __init__(self, path):
        self.path = path
        self.sent = []

    def _send(self, code, body, extra_headers=None):
        self.sent.append((code, body, extra_headers or {}))

    def last(self):
        return self.sent[-1][0], self.sent[-1][1]


class ParserTests(unittest.TestCase):
    def test_numbered_questions_options_and_embedded_answer(self):
        text = (
            "1. Which Article guarantees equality before the law?\n"
            "(a) Article 12\n(b) Article 14\n(c) Article 19\n(d) Article 21\n"
            "Ans. (b) Article 14 guarantees equality before the law.\n\n"
            "2. Which of the following is a prime number?\n"
            "A. 4\nB. 6\nC. 7\nD. 9\n"
            "Answer: C\n"
        )
        qs = cp.parse_questions_from_text(text)
        self.assertEqual(len(qs), 2)
        self.assertEqual(qs[0]["options"], ["Article 12", "Article 14", "Article 19", "Article 21"])
        self.assertEqual(qs[0]["answer"], 1)
        self.assertIn("Article 14 guarantees", qs[0]["explanation"])
        self.assertEqual(qs[1]["answer"], 2)

    def test_case_sensitive_options_are_not_collapsed(self):
        text = (
            "1 In a cross between black rabbit (B) and white rabbit (b), what is the parent genotype?\n"
            "A. BB X bb\nB. Bb X Bb\nC. Bb X bb\nD. bb X bb\n"
        )
        qs = cp.parse_questions_from_text(text)
        self.assertEqual(len(qs), 1)
        self.assertEqual(qs[0]["options"], ["BB X bb", "Bb X Bb", "Bb X bb", "bb X bb"])

    def test_five_option_banking_question_is_kept(self):
        text = (
            "1. Which of the following is a direct tax?\n"
            "(a) GST\n(b) Customs duty\n(c) Income tax\n(d) Excise duty\n(e) Service tax\n"
            "Ans: (c)\n"
        )
        qs = cp.parse_questions_from_text(text)
        self.assertEqual(len(qs), 1)
        self.assertEqual(len(qs[0]["options"]), 5)
        self.assertEqual(qs[0]["answer"], 2)
        options, idx = cp._normalize_options(qs[0]["options"], qs[0]["answer"])
        self.assertEqual(len(options), 5)
        self.assertEqual(idx, 2)

    def test_answer_key_explanations_are_parsed(self):
        notes = cp.parse_answer_key_explanations(MS_TEXT)
        self.assertEqual(len(notes), 4)
        self.assertIn("Mitochondria", notes[2])
        self.assertIn("carbon dioxide", notes[1].lower())
        self.assertNotIn("Among the given choices", " ".join(notes.values()))

    def test_numbered_option_scheme(self):
        text = (
            "1. Which is the largest planet in the solar system?\n"
            "(1) Mercury\n(2) Earth\n(3) Jupiter\n(4) Saturn\n"
            "Ans. (3)\n"
        )
        qs = cp.parse_questions_from_text(text)
        self.assertEqual(len(qs), 1)
        self.assertEqual(qs[0]["answer"], 2)

    def test_assertion_reason_reuses_shared_preamble_options(self):
        text = (
            "7 Which of the following is a non-biodegradable waste?\n"
            "A. Vegetable peel\nB. Plastic bag\nC. Paper\nD. Cotton cloth\n\n"
            "The following two questions consist of two statements - Assertion (A) and Reason (R).\n"
            "Answer these questions by selecting the appropriate option given below:\n"
            "A. Both A and R are true, and R is the correct explanation of A.\n"
            "B. Both A and R are true, and R is not the correct explanation of A.\n"
            "C. A is true but R is false.\n"
            "D. A is false but R is true.\n\n"
            "8 Assertion (A): Tallness of a pea plant is controlled by an enzyme.\n"
            "Reason (R): The gene for that enzyme makes proteins which help the plant to be tall.\n\n"
            "9 Assertion (A): Sound waves cannot travel in vacuum.\n"
            "Reason (R): Vacuum has no medium to propagate mechanical waves.\n"
        )
        qs = cp.parse_questions_from_text(text)
        by_num = {q["number"]: q for q in qs}
        self.assertIn(8, by_num)
        self.assertIn(9, by_num)
        self.assertEqual(by_num[8]["options"][0],
                         "Both A and R are true, and R is the correct explanation of A.")
        self.assertEqual(len(by_num[8]["options"]), 4)

    def test_answer_key_patterns(self):
        key_a = cp.parse_answer_key("1. (b) 2. (c) 3. (a) 4. (d)\n5. (b) 6. (c)")
        self.assertEqual(key_a, {1: 1, 2: 2, 3: 0, 4: 3, 5: 1, 6: 2})
        key_b = cp.parse_answer_key("1 C. Cuscuta, ticks 1\n2 B. Lactic acid 1\n3 D. Blood pressure 1\n4 A. Both 1")
        self.assertEqual(key_b, {1: 2, 2: 1, 3: 3, 4: 0})

    def test_two_column_pdf_layout_and_page_markers(self):
        left = [
            "1)How many states are there in India?",
            "(a) 25",
            "(b) 27",
            "(c) 28",
            "(d) 29",
            "2)The capital of Kerala is?",
            "(a) Kochi",
            "(b) Thiruvananthapuram",
            "(c) Kozhikode",
            "(d) Kollam",
        ]
        right = [
            "3)Which is the largest ocean?",
            "(a) Atlantic",
            "(b) Indian",
            "(c) Arctic",
            "(d) Pacific",
            "4)Which planet is nearest the Sun?",
            "(a) Venus",
            "(b) Mercury",
            "(c) Mars",
            "(d) Earth",
        ]
        page = "[Page 1]\n" + _two_column_page(left, right)
        norm = cp.normalize_document_text(page, "pdf")
        qs = cp.parse_questions_from_text(norm)
        self.assertEqual([q["number"] for q in qs], [1, 2, 3, 4])
        self.assertIn("How many states", qs[0]["stem"])
        self.assertEqual(qs[3]["options"][1], "Mercury")

    def test_bullet_question_blocks_with_reveal_answer(self):
        text = (
            "Analyse the situation and choose the right option.\n"
            "Consider the following statements:\nStatement-I: The sky is blue.\n"
            "Statement-II: Rayleigh scattering affects shorter wavelengths.\n"
            "Which one of the following is correct?\n"
            "- Both statements are true and II explains I\n"
            "- Both statements are true but II does not explain I\n"
            "- Statement I is true but II is false\n"
            "- Statement I is false but II is true\n"
            "Reveal answer\n"
            "Answer: (a) Both statements are true and II explains I\n"
            "Trap: Options often swap the explanation relation.\n"
            "Which of these is a noble gas?\n"
            "- Hydrogen\n- Helium\n- Oxygen\n- Nitrogen\n"
            "Reveal answer\n"
            "Answer: (b) Helium\n"
        )
        qs = cp.parse_questions_from_text(text)
        self.assertEqual(len(qs), 2)
        self.assertEqual(qs[0]["answer"], 0)
        self.assertIn("Consider the following statements", qs[0]["stem"])
        self.assertEqual(qs[1]["answer"], 1)
        self.assertEqual(qs[1]["options"], ["Hydrogen", "Helium", "Oxygen", "Nitrogen"])

    def test_subjective_subparts_are_rejected(self):
        text = (
            "15 Help her understand the steps in digestion.\n"
            "A. Which food item is rich in proteins?\n"
            "B. How is fat digested?\n"
            "C. How is starch digestion initiated?\n"
            "D. Which part absorbs digested food?\n\n"
            "16 Which of the following is a plant hormone?\n"
            "A. Insulin\nB. Auxin\nC. Thyroxine\nD. Adrenaline\n"
        )
        qs = cp.parse_questions_from_text(text)
        self.assertEqual([q["number"] for q in qs], [16])
        self.assertEqual(qs[0]["options"], ["Insulin", "Auxin", "Thyroxine", "Adrenaline"])

    def test_scoring_mark_is_stripped_and_sentence_parts_stay_in_stem(self):
        text = (
            "1. Parts of a sentence are given below in jumbled order. Arrange the parts in "
            "(+2, -0.5) the correct order to form a meaningful sentence:\n"
            "A. throughout the past century\n"
            "B. the use of animal research\n"
            "C. and it continues to be used to understand many diseases\n"
            "D. has been of considerable importance\n"
            "E. in the field of scientific and medical advancements\n"
            "a. aecdb b. ecdba c. adebc d. edcba\n"
            "Ans. (b) The order ecdba forms the meaningful sentence E-C-D-B-A: in the field of "
            "scientific and medical advancements, the use of animal research has been of considerable "
            "importance throughout the past century, and it continues to be used to understand many "
            "diseases. The code aecdb places the final parts first, adebc swaps the middle parts, and "
            "edcba reverses the ending, so those orderings are incorrect.\n"
        )
        qs = cp.parse_questions_from_text(text)
        self.assertEqual(len(qs), 1)
        question = qs[0]
        self.assertNotIn("(+2, -0.5)", question["stem"])
        self.assertIn("Arrange the parts in the correct order", question["stem"])
        self.assertIn("throughout the past century", question["stem"])
        self.assertIn("scientific and medical advancements", question["stem"])
        self.assertEqual(question["options"], ["aecdb", "ecdba", "adebc", "edcba"])
        self.assertEqual(question["answer"], 1)
        self.assertTrue(cp._is_objective_mcq({"stem": question["stem"], "options": question["options"]}))

    def test_scoring_mark_variants_are_stripped_without_touching_numeric_options(self):
        text = (
            "1. Simplify the expression (+2, -2/3) and choose the value (2 marks):\n"
            "A. 4\n"
            "B. (2, 3)\n"
            "C. CO2\n"
            "D. BB X bb\n"
            "Answer: A\n"
            "2. Find the value [1 mark] of the expression shown.\n"
            "A. 1\n"
            "B. 2\n"
            "C. 3\n"
            "D. 4\n"
            "Answer: B\n"
        )
        qs = cp.parse_questions_from_text(text)
        self.assertEqual(len(qs), 2)
        self.assertNotIn("+2", qs[0]["stem"])
        self.assertNotIn("2 marks", qs[0]["stem"])
        self.assertIn("Simplify the expression", qs[0]["stem"])
        self.assertEqual(qs[0]["options"], ["4", "(2, 3)", "CO2", "BB X bb"])
        self.assertNotIn("[1 mark]", qs[1]["stem"])
        self.assertIn("Find the value", qs[1]["stem"])

    def test_malformed_options_with_embedded_labels_are_rejected(self):
        question = {
            "stem": "Arrange the parts in the correct order to form a meaningful sentence.",
            "options": [
                "throughout the past century",
                "the use of animal research",
                "and it continues to be used",
                "in the field of scientific and medical advancements a. aecdb b. ecdba c. adebc d. edcba",
            ],
        }
        self.assertFalse(cp._is_objective_mcq(question))
        options, idx = cp._normalize_options(question["options"], 0)
        self.assertEqual(options, [])
        self.assertEqual(idx, -1)


class UrlAndDiscoveryTests(unittest.TestCase):
    def test_url_filters_and_trust(self):
        self.assertTrue(cp.acceptable_url(SQP_URL, title="Science SQP"))
        self.assertTrue(cp.acceptable_url("https://example.com/ssc-cgl-previous-year-question-paper", title="SSC CGL"))
        self.assertTrue(cp.acceptable_url("https://cbse.gov.in/CBSENEW/question-paper/2026/X/Science.zip", title="Science"))
        self.assertFalse(cp.acceptable_url("https://example.com/ssc-cgl-previous-year-question-paper.zip", title="x"))
        self.assertFalse(cp.acceptable_url("https://www.youtube.com/watch?v=abc", title="question paper"))
        self.assertFalse(cp.acceptable_url("https://example.com/logo.png", title="answer key"))
        self.assertFalse(cp.acceptable_url("https://example.com/login?next=question-paper", title="question paper"))
        self.assertGreater(cp.trust_rank(SQP_URL), cp.trust_rank("https://example.com/paper.pdf"))
        self.assertTrue(cp.looks_like_answer_key(MS_URL, "Science Marking Scheme"))

    def test_canonical_url_and_inference(self):
        self.assertEqual(
            cp.canonical_url("https://Example.com/paper/?utm_source=x&a=1#frag"),
            "https://example.com/paper?a=1",
        )
        self.assertEqual(cp.infer_year("CBSE Class 10 Science 2025-26 paper", "", None), 2025)
        self.assertEqual(cp.infer_exam("CBSE Class 10 Science paper", "", ""), "cbse-class-10")
        self.assertEqual(cp.infer_exam("CBSE Board Science paper", "", ""), "school-boards")
        self.assertEqual(cp.infer_exam("UPSC CSE Prelims 2024 GS Paper I", "", ""), "upsc-cse-prelims")
        self.assertEqual(cp.infer_exam("UPSC Civil Services Prelims 2024 CSAT Paper II", "", ""), "upsc-csat")
        self.assertEqual(cp.infer_exam("UPSC Civil Services Preliminary Examination 2024 Paper II", "", ""),
                         "upsc-csat")
        self.assertEqual(cp.infer_exam("JEE Main 2024 session 1", "", ""), "jee-main")
        self.assertEqual(cp.infer_exam("UPPSC PCS 2024 paper", "", ""), "uppsc")
        self.assertEqual(cp.infer_exam("A random material page", "", ""), "")

    def test_seed_queries_cover_every_exam_and_recent_year(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute("DELETE FROM catalog.paper_queries")
                conn.execute("DELETE FROM catalog.paper_sources")
                created = cp.seed_queries(conn, today="2026-07-01")
                index_created = cp.seed_index_sources(conn)
                rows = conn.execute("SELECT query, exam_slug, year, template FROM catalog.paper_queries").fetchall()
        self.assertGreater(created, 500)
        self.assertGreater(index_created, 0)
        exams = {r["exam_slug"] for r in rows if r["exam_slug"]}
        years = {int(r["year"]) for r in rows if r["year"]}
        self.assertEqual(exams, set(cp.EXAM_BY_SLUG))
        self.assertIn(2026, years)
        self.assertIn(2020, years)
        self.assertTrue(any("answer key" in str(r["query"]).lower() for r in rows))
        self.assertTrue(any(str(r["template"]) == "syllabus" for r in rows))
        self.assertTrue(any(str(r["template"]) == "exam_discovery" for r in rows))
        self.assertTrue(all("English" in str(r["query"]) or "English" in str(r["query"]) for r in rows if r["template"] == "previous_paper"))


class CrawlerPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")
        cls._old_agent = os.environ.get("ZIVO_CATALOG_AGENT")
        os.environ["ZIVO_CATALOG_AGENT"] = "1"
        tenant.activate("public", None)
        history_db.init_db()
        catalog_seed.ensure_catalog(force=True)

    @classmethod
    def tearDownClass(cls):
        if cls._old_agent is None:
            os.environ.pop("ZIVO_CATALOG_AGENT", None)
        else:
            os.environ["ZIVO_CATALOG_AGENT"] = cls._old_agent

    def setUp(self):
        os.environ["ZIVO_CATALOG_AGENT"] = "1"
        self._orig_seed_pages = cp.SEED_INDEX_PAGES
        cp.SEED_INDEX_PAGES = ()
        tenant.activate("public", None)
        history_db.init_db()
        catalog_seed.ensure_catalog(force=True)
        _clean_tables()

    def tearDown(self):
        cp.SEED_INDEX_PAGES = self._orig_seed_pages
        _clean_tables()

    def _publish_via_cycle(self, docs, search_urls, query_urls=None):
        fetcher = _fake_fetch_factory(docs)
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute("DELETE FROM catalog.paper_queries")
                conn.execute("DELETE FROM catalog.paper_sources")
                cp._upsert_query(
                    conn, '"CBSE Class 10" previous year question paper 2025 pdf with answer key',
                    exam_slug="school-boards", year=2025, template="previous_paper", cooldown=0,
                )
        searcher = lambda q, count=8: [{"url": u, "title": "Class X Science previous year paper"} for u in search_urls]
        cp.run_cycle(search_fn=searcher, fetch_fn=fetcher, query_limit=2, link_limit=0)
        cp.run_cycle(search_fn=searcher, fetch_fn=fetcher, query_limit=0, link_limit=6)
        cp.run_cycle(search_fn=searcher, fetch_fn=fetcher, query_limit=0, link_limit=6)

    def test_search_index_links_publish_items_with_answer_key(self):
        docs = {
            INDEX_URL: {
                "title": "CBSE Class X previous year question papers 2025",
                "text": "Download previous year question papers and marking schemes for 2025.",
                "links": [[SQP_URL, "Science SQP 2025"], [MS_URL, "Science Marking Scheme 2025"]],
            },
            SQP_URL: {"title": "Class X Science SQP 2025", "text": SQP_TEXT},
            MS_URL: {"title": "Class X Science Marking Scheme 2025", "text": MS_TEXT},
        }
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute("DELETE FROM catalog.paper_queries")
                conn.execute("DELETE FROM catalog.paper_sources")
                cp.seed_queries(conn)
                conn.execute("UPDATE catalog.paper_queries SET next_run_at = now() + interval '1 day'")
                conn.execute(
                    "UPDATE catalog.paper_queries SET next_run_at = now() - interval '1 minute' "
                    "WHERE template = 'previous_paper' AND exam_slug = 'school-boards' AND year = 2025"
                )
        fetcher = _fake_fetch_factory(docs)
        searcher = lambda q, count=8: [{"url": INDEX_URL, "title": "Class X Science previous year paper"}]
        cp.run_cycle(search_fn=searcher, fetch_fn=fetcher, query_limit=2, link_limit=0)
        with history_db._raw_connect("public") as conn:
            candidates = conn.execute(
                "SELECT url, kind FROM catalog.paper_sources WHERE url = %s", (INDEX_URL,)
            ).fetchall()
        self.assertEqual(len(candidates), 1, "search result should queue the index/paper link")
        cp.run_cycle(search_fn=searcher, fetch_fn=fetcher, query_limit=0, link_limit=1)
        with history_db._raw_connect("public") as conn:
            discovered = {r["url"]: r["kind"] for r in conn.execute(
                "SELECT url, kind FROM catalog.paper_sources WHERE url IN (%s, %s)", (SQP_URL, MS_URL)
            ).fetchall()}
        self.assertIn(SQP_URL, discovered)
        self.assertIn(MS_URL, discovered)
        self.assertEqual(discovered[MS_URL], "answer_key")
        cp.run_cycle(search_fn=searcher, fetch_fn=fetcher, query_limit=0, link_limit=4)
        with history_db._raw_connect("public") as conn:
            papers = [dict(r) for r in conn.execute(
                "SELECT slug, exam_slug, year, status, item_count, question_count, source_url, answer_key_url, metadata "
                "FROM catalog.previous_year_papers"
            ).fetchall()]
            items = [dict(r) for r in conn.execute(
                "SELECT id, stem, options, answer, explanation, source_ref, payload, topic_id "
                "FROM catalog.items WHERE source_ref->>'kind' = 'previous_year' ORDER BY id"
            ).fetchall()]
            topics = {int(r["id"]): r for r in conn.execute(
                "SELECT t.id, t.slug, t.title, s.slug AS subject_slug FROM catalog.topics t "
                "JOIN catalog.subjects s ON s.id = t.subject_id"
            ).fetchall()}
        self.assertEqual(len(papers), 1)
        paper = papers[0]
        self.assertEqual(paper["exam_slug"], "school-boards")
        self.assertEqual(paper["year"], 2025)
        self.assertEqual(paper["status"], "published")
        self.assertEqual(paper["item_count"], 4)
        self.assertEqual(paper["question_count"], 4)
        self.assertIn("Science-MS.pdf", paper["answer_key_url"])
        self.assertEqual(len(items), 4)
        answers = {int(it["source_ref"]["question_no"]): int(it["answer"]) for it in items}
        self.assertEqual(answers, {1: 1, 2: 2, 3: 1, 4: 3})
        for it in items:
            self.assertEqual(len(it["options"]), 4)
            self.assertEqual(it["source_ref"]["kind"], "previous_year")
            self.assertEqual(it["source_ref"]["exam_slug"], "school-boards")
            self.assertEqual(it["source_ref"]["year"], 2025)
            self.assertEqual(it["payload"]["previous_year"]["paper_slug"], paper["slug"])
            self.assertEqual(it["payload"]["previous_year"]["question_no"] in (1, 2, 3, 4), True)
            self.assertIn("option_notes", it["explanation"])
            self.assertTrue(it["explanation"]["core"])
            assigned_topic = topics.get(int(it["topic_id"]))
            self.assertIsNotNone(assigned_topic)
            self.assertIn(assigned_topic["subject_slug"], ("science", "mathematics"))
        # Re-crawling the same paper must not duplicate questions.
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute("UPDATE catalog.paper_sources SET status = 'queued', next_check_at = now() WHERE url = %s",
                             (SQP_URL,))
                conn.execute("UPDATE catalog.paper_sources SET status = 'queued', next_check_at = now() WHERE url = %s",
                             (MS_URL,))
        cp.run_cycle(search_fn=searcher, fetch_fn=fetcher, query_limit=0, link_limit=4)
        with history_db._raw_connect("public") as conn:
            again = conn.execute(
                "SELECT count(*) AS c FROM catalog.items WHERE source_ref->>'kind' = 'previous_year'"
            ).fetchone()
            stats = conn.execute(
                "SELECT status, item_count FROM catalog.previous_year_papers WHERE slug = %s", (paper["slug"],)
            ).fetchone()
        self.assertEqual(int(again["c"]), 4)
        self.assertEqual(stats["status"], "published")
        self.assertEqual(int(stats["item_count"]), 4)

    def test_verbal_sentence_rearrangement_paper_publishes_four_code_options(self):
        url = "https://upsc.gov.in/sites/default/files/upsc-prelims-2024-paper.pdf"
        text = (
            "UPSC Civil Services Prelims 2024\n"
            "1. Parts of a sentence are given below in jumbled order. Arrange the parts in "
            "(+2, -0.5) the correct order to form a meaningful sentence:\n"
            "A. throughout the past century\n"
            "B. the use of animal research\n"
            "C. and it continues to be used to understand many diseases\n"
            "D. has been of considerable importance\n"
            "E. in the field of scientific and medical advancements\n"
            "a. aecdb b. ecdba c. adebc d. edcba\n"
            "Ans. (b) The order ecdba forms the meaningful sentence E-C-D-B-A: in the field of "
            "scientific and medical advancements, the use of animal research has been of considerable "
            "importance throughout the past century, and it continues to be used to understand many "
            "diseases. The code aecdb places the final parts first, adebc swaps the middle parts, and "
            "edcba reverses the ending, so those orderings are incorrect.\n"
        )
        docs = {url: {"title": "UPSC Civil Services Prelims 2024 previous year paper", "text": text}}
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute("DELETE FROM catalog.paper_queries")
                conn.execute("DELETE FROM catalog.paper_sources")
                cp._enqueue_source(conn, url, kind="paper", exam_slug="upsc-cse-prelims",
                                   year=2024, title="UPSC Civil Services Prelims 2024 paper")
        cp.run_cycle(search_fn=lambda q, count=8: [], fetch_fn=_fake_fetch_factory(docs),
                     query_limit=0, link_limit=1)
        with history_db._raw_connect("public") as conn:
            items = [dict(r) for r in conn.execute(
                "SELECT stem, options, answer, topic_id FROM catalog.items "
                "WHERE source_ref->>'kind' = 'previous_year' ORDER BY id"
            ).fetchall()]
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["options"], ["aecdb", "ecdba", "adebc", "edcba"])
        self.assertEqual(int(item["answer"]), 1)
        self.assertNotIn("(+2, -0.5)", item["stem"])
        self.assertIn("throughout the past century", item["stem"])
        self.assertIn("scientific and medical advancements", item["stem"])
        with history_db._raw_connect("public") as conn:
            topic = dict(conn.execute(
                "SELECT t.slug, s.slug AS subject_slug FROM catalog.topics t "
                "JOIN catalog.subjects s ON s.id = t.subject_id WHERE t.id = %s",
                (int(item["topic_id"]),),
            ).fetchone())
        self.assertEqual(topic["subject_slug"], "verbal-ability")
        self.assertEqual(topic["slug"], "previous-year-verbal-ability")

    def test_needs_key_then_separate_answer_key_publishes(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute("DELETE FROM catalog.paper_queries")
                conn.execute("DELETE FROM catalog.paper_sources")
                cp._enqueue_source(conn, SQP_URL, kind="paper", exam_slug="school-boards", year=2025,
                                   title="Science SQP 2025")
        fetcher = _fake_fetch_factory({SQP_URL: {"title": "Science SQP 2025", "text": SQP_TEXT}})
        cp.run_cycle(search_fn=lambda q, count=8: [], fetch_fn=fetcher, query_limit=0, link_limit=1)
        with history_db._raw_connect("public") as conn:
            paper = conn.execute("SELECT * FROM catalog.previous_year_papers").fetchone()
            items = conn.execute(
                "SELECT count(*) AS c FROM catalog.items WHERE source_ref->>'kind' = 'previous_year'"
            ).fetchone()
            followup = conn.execute(
                "SELECT query, template FROM catalog.paper_queries WHERE template = 'followup'"
            ).fetchone()
        self.assertIsNotNone(paper)
        self.assertEqual(paper["status"], "needs_key")
        self.assertEqual(int(items["c"]), 0)
        self.assertEqual(int(paper["item_count"]), 0)
        self.assertTrue(len(paper["metadata"]["pending_questions"]) == 4)
        self.assertIsNotNone(followup)
        # A second source queues the matching marking scheme and publishes now.
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                cp._enqueue_source(conn, MS_URL, kind="answer_key", exam_slug="school-boards", year=2025,
                                   title="Science Marking Scheme 2025")
        fetcher2 = _fake_fetch_factory({MS_URL: {"title": "Science Marking Scheme 2025", "text": MS_TEXT}})
        cp.run_cycle(search_fn=lambda q, count=8: [], fetch_fn=fetcher2, query_limit=0, link_limit=1)
        with history_db._raw_connect("public") as conn:
            paper2 = conn.execute("SELECT status, item_count, answer_key_url FROM catalog.previous_year_papers").fetchone()
            items2 = conn.execute(
                "SELECT stem, answer, explanation FROM catalog.items "
                "WHERE source_ref->>'kind' = 'previous_year' ORDER BY id"
            ).fetchall()
        self.assertEqual(paper2["status"], "published")
        self.assertEqual(int(paper2["item_count"]), 4)
        self.assertEqual(len(items2), 4)
        self.assertIn("Science-MS.pdf", paper2["answer_key_url"])
        self.assertTrue(all("Among the given choices" not in str(it["explanation"]) for it in items2))

    def test_answer_key_before_paper_is_stored_and_applied(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute("DELETE FROM catalog.paper_sources")
                cp._enqueue_source(conn, MS_URL, kind="answer_key", exam_slug="school-boards", year=2025,
                                   title="Science Marking Scheme 2025")
                cp._enqueue_source(conn, SQP_URL, kind="paper", exam_slug="school-boards", year=2025,
                                   title="Science SQP 2025")
                # Give the answer key doc a higher priority so it is fetched first.
                conn.execute("UPDATE catalog.paper_sources SET priority = 99 WHERE url = %s", (MS_URL,))
                conn.execute("UPDATE catalog.paper_sources SET priority = 1 WHERE url = %s", (SQP_URL,))
        docs = {
            MS_URL: {"title": "Science Marking Scheme 2025", "text": MS_TEXT},
            SQP_URL: {"title": "Science SQP 2025", "text": SQP_TEXT},
        }
        cp.run_cycle(search_fn=lambda q, count=8: [], fetch_fn=_fake_fetch_factory(docs), query_limit=0, link_limit=2)
        with history_db._raw_connect("public") as conn:
            paper = conn.execute("SELECT status, item_count FROM catalog.previous_year_papers").fetchone()
            keys = conn.execute("SELECT count(*) AS c FROM catalog.paper_answer_keys").fetchone()
        self.assertEqual(int(keys["c"]), 1)
        self.assertEqual(paper["status"], "published")
        self.assertEqual(int(paper["item_count"]), 4)

    def test_planner_enqueues_one_task_and_handler_runs_cycle(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                plan = cp.plan_paper_refresh(conn)
                again = cp.plan_paper_refresh(conn)
        self.assertTrue(plan["enabled"])
        self.assertEqual(int(plan["created"]), 1)
        self.assertGreater(int(plan["due_queries"]), 0)
        self.assertEqual(int(again["created"]), 0)
        with history_db._raw_connect("public") as conn:
            task = conn.execute(
                "SELECT id, status FROM catalog.agent_tasks WHERE kind = %s ORDER BY id DESC LIMIT 1",
                (cp.KIND_REFRESH,),
            ).fetchone()
        self.assertIsNotNone(task)
        self.assertEqual(task["status"], "queued")
        fake_result = {
            "ok": True, "task_id": int(task["id"]), "date": "2026-07-01",
            "queries_done": 1, "sources_fetched": 2, "papers_published": 1, "items_inserted": 4,
            "source_errors": [], "query_errors": [],
        }
        with mock.patch.object(cp, "run_cycle", return_value=dict(fake_result)):
            result = cp.handle_papers_refresh_task({"task_id": int(task["id"])})
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "done")
        with history_db._raw_connect("public") as conn:
            row = conn.execute("SELECT status, result FROM catalog.agent_tasks WHERE id = %s", (int(task["id"]),)).fetchone()
            heartbeat = conn.execute(
                "SELECT detail FROM catalog.pipeline_heartbeats WHERE pipeline = %s", (cp.PIPELINE_PAPERS,)
            ).fetchone()
        self.assertEqual(row["status"], "done")
        self.assertEqual(int(row["result"]["items_inserted"]), 4)
        self.assertIsNotNone(heartbeat)
        self.assertEqual(int(heartbeat["detail"]["papers_published"]), 1)
        # Completed handler replay returns the stored result without re-running.
        with mock.patch.object(cp, "run_cycle") as runner:
            replay = cp.handle_papers_refresh_task({"task_id": int(task["id"])})
        runner.assert_not_called()
        self.assertEqual(int(replay["items_inserted"]), 4)

    def test_eta_handler_registered(self):
        import eta.handlers.io  # noqa: F401
        from eta.registry import get_handler

        self.assertIsNotNone(get_handler(cp.NODE_PAPERS_REFRESH))

    def test_verbal_question_routes_to_verbal_ability_not_polity(self):
        stem = (
            "Parts of a sentence are given below in jumbled order. Arrange the parts in "
            "the correct order to form a meaningful sentence: A. throughout the past century "
            "B. the use of animal research C. and it continues to be used to understand many "
            "diseases D. has been of considerable importance E. in the field of scientific and "
            "medical advancements"
        )
        options = ["aecdb", "ecdba", "adebc", "edcba"]
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                catalog = cp._load_topic_catalog(conn)
                topic = cp._resolve_topic(
                    conn, catalog, "upsc-cse-prelims", stem, options,
                    "UPSC Civil Services Prelims previous year paper",
                )
        self.assertIsNotNone(topic)
        self.assertEqual(topic["subject_slug"], "verbal-ability")
        self.assertEqual(topic["slug"], "previous-year-verbal-ability")
        self.assertEqual(topic["title"], "Verbal Ability Previous Year Questions")
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                self.assertIsNone(conn.execute(
                    "SELECT 1 AS hit FROM catalog.topics WHERE slug = 'previous-year-polity'"
                ).fetchone())


class PreviousYearShelfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")
        cls._old_agent = os.environ.get("ZIVO_CATALOG_AGENT")
        os.environ["ZIVO_CATALOG_AGENT"] = "1"
        tenant.activate("public", None)
        history_db.init_db()
        catalog_seed.ensure_catalog(force=True)

    @classmethod
    def tearDownClass(cls):
        if cls._old_agent is None:
            os.environ.pop("ZIVO_CATALOG_AGENT", None)
        else:
            os.environ["ZIVO_CATALOG_AGENT"] = cls._old_agent

    def setUp(self):
        self._orig_seed_pages = cp.SEED_INDEX_PAGES
        cp.SEED_INDEX_PAGES = ()
        tenant.activate("public", None)
        history_db.init_db()
        catalog_seed.ensure_catalog(force=True)
        _clean_tables()
        self.schema = "pyq_qa_" + uuid.uuid4().hex[:10]
        self.tokens = None

    def tearDown(self):
        cp.SEED_INDEX_PAGES = self._orig_seed_pages
        if self.tokens is not None:
            tenant.reset(self.tokens)
            self.tokens = None
        tenant.activate("public", None)
        _clean_tables()
        try:
            with history_db._raw_connect("public") as conn:
                conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % self.schema)
                conn.commit()
        except Exception:
            pass

    def _publish_fixture(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute("DELETE FROM catalog.paper_queries")
                conn.execute("DELETE FROM catalog.paper_sources")
                cp._enqueue_source(conn, SQP_URL, kind="paper", exam_slug="school-boards", year=2025,
                                   title="Science SQP 2025")
                cp._enqueue_source(conn, MS_URL, kind="answer_key", exam_slug="school-boards", year=2025,
                                   title="Science Marking Scheme 2025")
        docs = {
            SQP_URL: {"title": "Science SQP 2025", "text": SQP_TEXT},
            MS_URL: {"title": "Science Marking Scheme 2025", "text": MS_TEXT},
        }
        cp.run_cycle(search_fn=lambda q, count=8: [], fetch_fn=_fake_fetch_factory(docs),
                     query_limit=0, link_limit=4)

    def test_overview_api_filters_and_no_answer_leak(self):
        self._publish_fixture()
        view = prep_service.previous_year_overview()
        self.assertTrue(view["ok"])
        self.assertEqual(view["totals"], {"exams": 1, "papers": 1, "questions": 4, "years": 1})
        self.assertEqual(view["exams"][0]["slug"], "school-boards")
        self.assertEqual(view["exams"][0]["years"][0]["year"], "2025")
        paper = view["exams"][0]["years"][0]["papers"][0]
        self.assertEqual(paper["question_count"], 4)
        self.assertEqual(len(view["items"]), 4)
        self.assertTrue(all("answer" not in it and "explanation" not in it for it in view["items"]))
        filtered = prep_service.previous_year_overview({"exam_slug": "school-boards", "year": "2025"})
        self.assertEqual(filtered["totals"]["questions"], 4)
        missing = prep_service.previous_year_overview({"exam_slug": "neet-ug"})
        self.assertEqual(missing["totals"]["questions"], 0)
        with self.assertRaises(prep_service.PrepError):
            prep_service.previous_year_overview({"year": "abcd"})
        h = FakeHandler("/api/prep/previous-year")
        self.assertTrue(feature_prep.handle_get(h, "/api/prep/previous-year"))
        code, body = h.last()
        self.assertEqual(code, 200)
        self.assertEqual(body["totals"]["questions"], 4)
        h2 = FakeHandler("/api/prep/previous-year?year=bad")
        feature_prep.handle_get(h2, "/api/prep/previous-year")
        self.assertEqual(h2.last()[0], 400)

    def test_previous_year_source_links_use_paper_writeup(self):
        self._publish_fixture()
        with history_db._raw_connect("public") as conn:
            paper = dict(conn.execute(
                "SELECT slug, paper_title, source_url FROM catalog.previous_year_papers LIMIT 1"
            ).fetchone())
            item = dict(conn.execute(
                "SELECT source_ref FROM catalog.items WHERE source_ref->>'kind' = 'previous_year' "
                "ORDER BY id LIMIT 1"
            ).fetchone())
        page = mcq_explainers.render_previous_year_paper_page(
            paper["slug"], app_base="https://zivo.fyi", site_base="https://zivo.fyi/site")
        self.assertIsNotNone(page)
        self.assertIn(paper["paper_title"], page)
        self.assertIn("Paper write-up", page)
        self.assertIn(paper["source_url"], page)
        self.assertIn("Which gas do plants absorb during photosynthesis?", page)
        self.assertIn("Carbon dioxide", page)
        self.assertIn('href="../../', page)
        self.assertNotIn("{{", page)
        self.assertNotIn(chr(0x2014), page)
        self.assertIsNone(mcq_explainers.render_previous_year_paper_page(
            "missing-paper", app_base="https://zivo.fyi", site_base="https://zivo.fyi/site"))
        import mcq_public
        info = mcq_public.build_source_info(item["source_ref"], None)
        self.assertEqual(info["path"], "/mcq/previous-year/%s/" % paper["slug"])
        self.assertEqual(info["url"], paper["source_url"])
        source = prep_service._source_public(item["source_ref"], "")
        self.assertEqual(source["url"], "/site/mcq/previous-year/%s/" % paper["slug"])
        self.assertEqual(source["external_url"], paper["source_url"])
        self.assertIn("../previous-year/%s/" % paper["slug"], mcq_site._source_read_link(info))
        view = prep_service.previous_year_overview()
        self.assertEqual(view["papers"][0]["writeup_url"], "/site/mcq/previous-year/%s/" % paper["slug"])

    def test_previous_year_scope_starts_session_and_filters(self):
        self._publish_fixture()
        schema_migrations.ensure_tenant_schema(self.schema)
        self.tokens = tenant.activate(self.schema, None)
        history_db.init_db()
        with history_db._connect() as conn:
            scope = prep_service._resolve_scope(conn, {"kind": "previous_year"})
            self.assertEqual(scope["title"], "Previous year question papers")
            self.assertEqual(len(prep_service._candidate_ids(conn, scope, 100)), 4)
            by_year = prep_service._resolve_scope(conn, {"kind": "pyq", "year": "2025"})
            self.assertIn("2025", by_year["title"])
            self.assertEqual(len(prep_service._candidate_ids(conn, by_year, 100)), 4)
            other_year = prep_service._resolve_scope(conn, {"kind": "previous_year", "year": "2024"})
            self.assertEqual(len(prep_service._candidate_ids(conn, other_year, 100)), 0)
            by_exam = prep_service._resolve_scope(conn, {"kind": "previous_year", "exam_slug": "gate"})
            self.assertEqual(len(prep_service._candidate_ids(conn, by_exam, 100)), 0)
        started = prep_service.start_session({"kind": "previous_year", "exam_slug": "school-boards", "year": "2025"}, 3)
        self.assertEqual(started["session"]["scope_kind"], "previous_year")
        self.assertEqual(len(started["questions"]), 3)
        self.assertTrue(all("answer" not in q for q in started["questions"]))
        self.assertTrue(all(len(q["options"]) == 4 for q in started["questions"]))
        with self.assertRaises(prep_service.PrepError):
            prep_service.start_session({"kind": "previous_year", "year": "not-a-year"}, 2)

    def test_public_page_and_app_surface(self):
        self._publish_fixture()
        html = mcq_explainers.render_previous_year_page(
            app_base="https://zivo.fyi", site_base="https://zivo.fyi/site"
        )
        self.assertIn("Previous year question papers with answers", html)
        self.assertIn("School Boards (6-12)", html)
        self.assertIn("Which gas do plants absorb during photosynthesis?", html)
        self.assertIn("CollectionPage", html)
        self.assertNotIn("{{", html)
        self.assertNotIn(chr(0x2014), html)
        app = mcq_surface.render_app(app_base="https://zivo.fyi", site_base="https://zivo.fyi/site",
                                     previous_year=True)
        self.assertIn('data-mcq-view="previous-year"', app)
        self.assertIn("<title>Previous year papers | Zivo MCQ</title>", app)
        self.assertIn('href="/mcq/previous-year/" class="is-current" aria-current="page"', app)
        self.assertIn("Previous year question papers", app)
        landing = mcq_surface.render_landing(app_base="https://zivo.fyi", site_base="https://zivo.fyi/site")
        self.assertIn('href="/mcq/previous-year/"', landing)


class PreviousYearHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import http.client
        import threading

        import tutor_app
        from test_public_site import _QuietHandler as QuietHandler

        os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")
        tenant.activate("public", None)
        history_db.init_db()
        catalog_seed.ensure_catalog(force=True)
        cls.http_client = http.client
        cls.server = tutor_app.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        cls.server.daemon_threads = True
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def _get(self, path):
        conn = self.http_client.HTTPConnection("127.0.0.1", self.port, timeout=8)
        try:
            conn.request("GET", path, headers={"Connection": "close"})
            resp = conn.getresponse()
            body = resp.read().decode("utf-8", "replace")
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
        finally:
            conn.close()

    def test_previous_year_app_surface_redirects_and_public_page(self):
        status, headers, body = self._get("/mcq/previous-year/")
        self.assertEqual(status, 200)
        self.assertIn("Previous year papers | Zivo MCQ", body)
        self.assertIn('data-mcq-view="previous-year"', body)
        self.assertIn("Previous year question papers", body)
        status, headers, _ = self._get("/mcq/previous-year")
        self.assertIn(status, (301, 302))
        self.assertEqual(headers.get("location"), "/mcq/previous-year/")
        status, headers, body = self._get("/site/mcq/previous-year/")
        self.assertEqual(status, 200)
        self.assertIn("Previous Year Question Papers MCQs with Answers", body)
        self.assertIn('class="mcq-public"', body)

    def test_previous_year_paper_writeup_route(self):
        slug = "pyq-route-qa-" + uuid.uuid4().hex[:8]
        fp = "qa-paper-route-" + uuid.uuid4().hex[:12]
        source_url = "https://example.edu/papers/qa-paper.pdf"
        with history_db._raw_connect("public") as conn:
            topic = conn.execute("SELECT id, slug FROM catalog.topics ORDER BY id LIMIT 1").fetchone()
            conn.execute(
                "INSERT INTO catalog.previous_year_papers (slug, exam_slug, exam_title, year, "
                "paper_title, source_url, source_site, status, item_count, question_count) "
                "VALUES (%s, 'school-boards', 'School Boards (6-12)', 2025, 'QA Route Paper', %s, "
                "'example.edu', 'published', 1, 1)",
                (slug, source_url),
            )
            conn.execute(
                "INSERT INTO catalog.items (fingerprint, topic_id, format, stem, options, answer, "
                "explanation, payload, source_ref, difficulty, cognitive, status, quality) "
                "VALUES (%s, %s, 'single_best', 'Which gas do plants absorb for photosynthesis?', %s, %s, %s, "
                "%s, %s, 'easy', 'recall', 'approved', 80)",
                (
                    fp, int(topic["id"]),
                    history_db._jsonb(["Oxygen", "Carbon dioxide", "Nitrogen", "Hydrogen"]),
                    history_db._jsonb(1),
                    history_db._jsonb({"core": "Plants absorb carbon dioxide for photosynthesis.", "option_notes": [], "takeaway": "Carbon dioxide enters through stomata."}),
                    history_db._jsonb({"previous_year": {
                        "exam_slug": "school-boards", "exam_title": "School Boards (6-12)",
                        "year": 2025, "paper_slug": slug, "paper_title": "QA Route Paper",
                        "question_no": 1, "source_url": source_url, "source_site": "example.edu",
                    }}),
                    history_db._jsonb({
                        "kind": "previous_year", "paper_slug": slug, "paper_title": "QA Route Paper",
                        "exam_slug": "school-boards", "exam_title": "School Boards (6-12)", "year": 2025,
                        "question_no": 1, "source_url": source_url, "source_site": "example.edu",
                        "label": "School Boards (6-12) 2025 previous year paper (QA Route Paper)",
                    }),
                ),
            )
            conn.commit()
        try:
            status, headers, body = self._get("/site/mcq/previous-year/%s/" % slug)
            self.assertEqual(status, 200)
            self.assertIn("QA Route Paper", body)
            self.assertIn("Paper write-up", body)
            self.assertIn(source_url, body)
            self.assertIn("Which gas do plants absorb for photosynthesis?", body)
            self.assertIn("Carbon dioxide", body)
            self.assertIn("../../", body)
            self.assertNotIn("{{", body)
            status, headers, _ = self._get("/site/mcq/previous-year/%s" % slug)
            self.assertIn(status, (301, 302))
            self.assertEqual(headers.get("location"), "/site/mcq/previous-year/%s/" % slug)
            status, headers, _ = self._get("/site/mcq/previous-year/does-not-exist/")
            self.assertEqual(status, 404)
        finally:
            with history_db._raw_connect("public") as conn:
                conn.execute("DELETE FROM catalog.items WHERE fingerprint = %s", (fp,))
                conn.execute("DELETE FROM catalog.previous_year_papers WHERE slug = %s", (slug,))
                conn.commit()


if __name__ == "__main__":
    unittest.main()
