#!/usr/bin/env python3
"""Tests for the India exam directory, discovery, syllabus analysis and cooking."""
from __future__ import annotations

import os
import unittest
import uuid

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import catalog_papers as cp
import catalog_seed
import catalog_supply
import exam_analysis
import exam_directory
import exam_profiles
import feature_prep
import history_db
import prep_service
import tenant
from test_catalog_papers import FakeHandler, MS_TEXT, MS_URL, SQP_TEXT, SQP_URL, _fake_fetch_factory

SYLLABUS_TEXT = """UPPSC PCS Syllabus 2025 English Medium
Section A: General Studies
Indian Constitution and Polity
Modern Indian History and freedom struggle
Indian and World Geography
Indian Economy and fiscal policy
Environment and Ecology
Science and Technology
Section B: General Hindi and English
Comprehension and grammar usage
Section C: General Intelligence and Reasoning
Logical reasoning and decision making
"""

HINDI_SYLLABUS = (
    "\u0938\u093e\u092e\u093e\u0928\u094d\u092f \u0905\u0927\u094d\u092f\u092f\u0928 "
    "\u0938\u093f\u0932\u0947\u092c\u0938 \u0939\u093f\u0902\u0926\u0940 \u092e\u093e\u0927\u094d\u092f\u092e "
    * 12
)


def _clean_all():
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
            conn.execute("DELETE FROM catalog.exam_directory WHERE source = 'discovered'")
            conn.execute("DELETE FROM catalog.agent_tasks WHERE kind = %s", (cp.KIND_REFRESH,))
            conn.execute("DELETE FROM catalog.agent_tasks WHERE dedupe_key LIKE 'refill:exam:%%'")
            conn.execute("DELETE FROM catalog.topics WHERE slug LIKE 'previous-year-%'")


class ExamDirectoryTests(unittest.TestCase):
    def test_curated_directory_is_broad_india_english_and_valid(self):
        exams = exam_directory.CURATED_EXAMS
        self.assertGreaterEqual(len(exams), 100)
        slugs = [e["slug"] for e in exams]
        self.assertEqual(len(slugs), len(set(slugs)))
        for exam in exams:
            self.assertEqual(exam["language"], "en", exam["slug"])
            self.assertTrue(exam["subjects"], exam["slug"])
            self.assertTrue(exam["aliases"], exam["slug"])
            profile = exam_profiles.load_profile(exam["profile_id"])
            self.assertTrue(profile["id"], exam["slug"])
        by_slug = {e["slug"]: e for e in exams}
        for slug in (
            "upsc-cse-prelims", "uppsc", "bpsc", "mppsc", "rpsc", "mpsc", "wbpsc", "tnpsc",
            "ssc-cgl", "ssc-chsl", "ssc-gd", "ibps-clerk", "sbi-po", "rbi-grade-b",
            "rrb-group-d", "rrb-alp", "upsc-cds", "upsc-nda", "ctet-tet", "ugc-net",
            "jee-advanced", "neet-pg", "cuet-pg", "clat", "cat", "gate",
            "cbse-class-10", "cbse-class-12", "icse-class-10", "up-board", "bihar-board",
            "up-police", "ca-foundation",
        ):
            self.assertIn(slug, by_slug, slug)
        self.assertEqual(by_slug["cbse-class-10"]["kind"], "board")
        self.assertEqual(by_slug["banking-po"]["profile_id"], "banking-po-prelims")
        for subject in ("verbal-ability", "reasoning", "mathematics"):
            self.assertIn(subject, by_slug["upsc-cse-prelims"]["subjects"])

    def test_profile_map_and_group_boundaries(self):
        self.assertEqual(exam_directory.infer_group("UP Police Constable exam"), "defence")
        self.assertEqual(exam_directory.infer_group("UPPSC PCS prelims"), "civil")
        self.assertEqual(exam_directory.infer_group("SSC CGL tier 1"), "ssc")
        self.assertEqual(exam_directory.infer_group("random material page"), "")
        self.assertEqual(exam_directory.profile_for_group("civil"), "psc-general")
        mapping = exam_directory.profile_map()
        self.assertEqual(mapping["uppsc"], "psc-general")
        self.assertEqual(mapping["rbi-grade-b"], "rbi-grade-b")
        self.assertEqual(mapping["cbse-class-12"], "school-11-12")

    def test_discover_candidates_filters_noise_and_extracts_exam_names(self):
        results = [
            {"title": "Previous Year Question Paper PDF Download Answer Key", "url": "https://example.com/a", "snippet": ""},
            {"title": "Jharkhand SSC CGL Previous Year Question Paper 2025 English", "url": "https://example.com/b", "snippet": ""},
            {"title": "SSC", "url": "https://example.com/c", "snippet": ""},
            {"title": "Odisha Mining Corporation Recruitment Exam Syllabus", "url": "https://example.com/d", "snippet": ""},
        ]
        cands = exam_directory.extract_exam_candidates(results)
        names = " | ".join(c["name"] for c in cands)
        self.assertTrue(cands)
        self.assertTrue(any("SSC CGL" in c["name"] or "Jharkhand" in c["name"] for c in cands), names)
        self.assertFalse(any(c["name"].strip().lower() == "ssc" for c in cands))
        self.assertFalse(any("previous year" in c["name"].lower() for c in cands))


class ExamDirectoryIntegrationTests(unittest.TestCase):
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
        tenant.activate("public", None)
        history_db.init_db()
        catalog_seed.ensure_catalog(force=True)
        self._orig_seed_pages = cp.SEED_INDEX_PAGES
        cp.SEED_INDEX_PAGES = ()
        _clean_all()

    def tearDown(self):
        cp.SEED_INDEX_PAGES = self._orig_seed_pages
        _clean_all()

    def _publish_fixture(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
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

    def test_sync_directory_into_catalog_and_home(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                result = exam_directory.sync_static_exams(conn, force=True)
        self.assertGreaterEqual(result["exams"], 100)
        with history_db._raw_connect("public") as conn:
            n_dir = conn.execute("SELECT count(*) AS c FROM catalog.exam_directory WHERE status = 'active'").fetchone()["c"]
            n_exams = conn.execute("SELECT count(*) AS c FROM catalog.exams").fetchone()["c"]
            n_links = conn.execute(
                "SELECT count(*) AS c FROM catalog.exam_subjects es JOIN catalog.exams e ON e.id = es.exam_id "
                "WHERE e.slug = 'uppsc'"
            ).fetchone()["c"]
        self.assertGreaterEqual(int(n_dir), 100)
        self.assertGreaterEqual(int(n_exams), int(n_dir))
        self.assertGreaterEqual(int(n_links), 4)
        home = prep_service.home()
        self.assertGreaterEqual(len(home["exams"]), 100)
        uppsc = next(e for e in home["exams"] if e["slug"] == "uppsc")
        self.assertIn("paper_count", uppsc)
        self.assertIn("syllabus_count", uppsc)
        self.assertIn("has_syllabus", uppsc)

    def test_syllabus_storage_english_only_and_analysis(self):
        self.assertTrue(cp._text_is_english(SYLLABUS_TEXT))
        self.assertFalse(cp._text_is_english(HINDI_SYLLABUS))
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                stored = exam_analysis.store_syllabus(
                    conn, exam_slug="uppsc", source_url="https://uppsc.up.nic.in/syllabus.pdf",
                    title="UPPSC PCS Syllabus 2025", text=SYLLABUS_TEXT,
                )
                again = exam_analysis.store_syllabus(
                    conn, exam_slug="uppsc", source_url="https://uppsc.up.nic.in/syllabus.pdf",
                    title="UPPSC PCS Syllabus 2025", text=SYLLABUS_TEXT,
                )
        self.assertTrue(stored["ok"])
        self.assertTrue(stored["stored"])
        self.assertFalse(again["stored"])
        with history_db._raw_connect("public") as conn:
            row = conn.execute("SELECT * FROM catalog.exam_syllabi WHERE exam_slug = 'uppsc'").fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["language"], "en")
        self.assertGreaterEqual(len(row["sections"]), 2)
        self.assertIn("polity", row["subject_hints"])
        self.assertGreater(row["subject_hints"]["polity"], 0)
        self._publish_fixture()
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                exam_analysis.store_syllabus(
                    conn, exam_slug="school-boards", source_url="https://cbseacademic.nic.in/science-syllabus.pdf",
                    title="CBSE Class 10 Science Syllabus", text=SYLLABUS_TEXT,
                )
            analysis = exam_analysis.analyze_exam(conn, "school-boards")
        self.assertIsNotNone(analysis)
        self.assertEqual(analysis["exam"]["slug"], "school-boards")
        self.assertEqual(analysis["exam"]["language"], "en")
        self.assertEqual(analysis["papers"]["published"], 1)
        self.assertEqual(analysis["papers"]["question_total"], 4)
        self.assertEqual(analysis["papers"]["years"], [2025])
        qp = analysis["question_paper_analysis"]
        self.assertEqual(qp["total_questions"], 4)
        self.assertTrue(qp["subjects"])
        self.assertTrue(qp["topics"])
        self.assertEqual(qp["formats"][0]["format"], "single_best")
        self.assertTrue(qp["recurring_keywords"])
        sy = analysis["syllabus_analysis"]
        self.assertEqual(len(sy["sources"]), 1)
        self.assertTrue(sy["sections"])
        self.assertIn("science", sy["subject_hints"])
        self.assertTrue(sy["match"]["paper_subjects"])
        self.assertIn("score", analysis["readiness"])
        self.assertIn(analysis["readiness"]["status"], ("strong", "developing", "early"))

    def test_syllabus_crawl_query_and_reject_non_english(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute("DELETE FROM catalog.paper_queries")
                cp.seed_queries(conn)
                conn.execute("UPDATE catalog.paper_queries SET next_run_at = now() + interval '1 day'")
                conn.execute(
                    "UPDATE catalog.paper_queries SET next_run_at = now() - interval '1 minute' "
                    "WHERE id = (SELECT id FROM catalog.paper_queries "
                    "WHERE template = 'syllabus' AND exam_slug = 'uppsc' ORDER BY id LIMIT 1)"
                )
        url = "https://uppsc.up.nic.in/Upload_QuestionPaper/uppsc-pcs-syllabus-2025.pdf"
        searcher = lambda q, count=8: [{"url": url, "title": "UPPSC PCS Syllabus 2025 English medium PDF"}]
        fetcher = _fake_fetch_factory({
            url: {"title": "UPPSC PCS Syllabus 2025 English", "text": SYLLABUS_TEXT, "format": "html"},
        })
        r1 = cp.run_cycle(search_fn=searcher, fetch_fn=fetcher, query_limit=1, link_limit=0)
        self.assertEqual(r1["syllabus_queued"], 1)
        with history_db._raw_connect("public") as conn:
            src = conn.execute("SELECT * FROM catalog.paper_sources WHERE url = %s", (url,)).fetchone()
        self.assertIsNotNone(src)
        self.assertEqual(src["kind"], "syllabus")
        self.assertEqual(src["exam_slug"], "uppsc")
        r2 = cp.run_cycle(search_fn=searcher, fetch_fn=fetcher, query_limit=0, link_limit=1)
        self.assertEqual(r2["syllabus_stored"], 1)
        with history_db._raw_connect("public") as conn:
            syll = conn.execute("SELECT * FROM catalog.exam_syllabi WHERE exam_slug = 'uppsc'").fetchone()
        self.assertIsNotNone(syll)
        self.assertGreaterEqual(len(syll["sections"]), 2)
        # A non-English syllabus document is rejected and not stored.
        _clean_all()
        hindi_url = "https://uppsc.up.nic.in/Upload_QuestionPaper/uppsc-hindi-syllabus.pdf"
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                cp._enqueue_source(conn, hindi_url, kind="syllabus", exam_slug="uppsc", title="UPPSC syllabus Hindi")
        fetcher_hi = _fake_fetch_factory({
            hindi_url: {"title": "UPPSC Hindi Syllabus", "text": HINDI_SYLLABUS, "format": "html"},
        })
        cp.run_cycle(search_fn=lambda q, count=8: [], fetch_fn=fetcher_hi, query_limit=0, link_limit=1)
        with history_db._raw_connect("public") as conn:
            n = conn.execute("SELECT count(*) AS c FROM catalog.exam_syllabi").fetchone()["c"]
        self.assertEqual(int(n), 0)

    def test_discovery_query_promotes_repeated_exam_candidate(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute("DELETE FROM catalog.paper_queries")
                cp.seed_queries(conn)
                conn.execute("UPDATE catalog.paper_queries SET next_run_at = now() + interval '1 day'")
                conn.execute(
                    "UPDATE catalog.paper_queries SET next_run_at = now() - interval '1 minute' "
                    "WHERE id = (SELECT id FROM catalog.paper_queries "
                    "WHERE template = 'exam_discovery' ORDER BY id LIMIT 1)"
                )
        results = [
            {"title": "JSSC CGL Previous Year Question Paper 2025 English medium PDF",
             "url": "https://example.com/jssc-cgl-paper", "snippet": "JSSC CGL exam paper"},
            {"title": "JSSC CGL Answer Key 2025 English",
             "url": "https://example.com/jssc-cgl-key", "snippet": "JSSC CGL answer key"},
        ]
        searcher = lambda q, count=8: results
        r1 = cp.run_cycle(search_fn=searcher, fetch_fn=lambda u: {"ok": False}, query_limit=1, link_limit=0)
        self.assertEqual(r1["exam_candidates"], 1)
        with history_db._raw_connect("public") as conn:
            cand = conn.execute(
                "SELECT * FROM catalog.exam_directory WHERE source = 'discovered'"
            ).fetchall()
        self.assertEqual(len(cand), 1)
        self.assertEqual(cand[0]["status"], "candidate")
        self.assertEqual(cand[0]["language"], "en")
        # Make the discovery query due again; the second sighting promotes it.
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.paper_queries SET next_run_at = now() - interval '1 minute' "
                    "WHERE id = (SELECT id FROM catalog.paper_queries "
                    "WHERE template = 'exam_discovery' ORDER BY id LIMIT 1)"
                )
        r2 = cp.run_cycle(search_fn=searcher, fetch_fn=lambda u: {"ok": False}, query_limit=1, link_limit=0)
        self.assertEqual(r2["exams_promoted"], 1)
        with history_db._raw_connect("public") as conn:
            promoted = conn.execute(
                "SELECT * FROM catalog.exam_directory WHERE source = 'discovered' AND status = 'active'"
            ).fetchall()
            exam_row = conn.execute(
                "SELECT * FROM catalog.exams WHERE slug = %s", (promoted[0]["slug"],)
            ).fetchone() if promoted else None
        self.assertEqual(len(promoted), 1)
        self.assertIsNotNone(exam_row)
        self.assertEqual(promoted[0]["language"], "en")
        # New exam gets its own seeded queries on the next seed pass.
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                cp.seed_queries(conn)
            q = conn.execute(
                "SELECT count(*) AS c FROM catalog.paper_queries WHERE exam_slug = %s",
                (promoted[0]["slug"],),
            ).fetchone()
        self.assertGreater(int(q["c"]), 0)

    def test_exam_detail_analysis_api_and_previous_year_insight(self):
        self._publish_fixture()
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                exam_analysis.store_syllabus(
                    conn, exam_slug="school-boards", source_url="https://cbseacademic.nic.in/science-syllabus.pdf",
                    title="CBSE Class 10 Science Syllabus", text=SYLLABUS_TEXT,
                )
        detail = prep_service.exam_detail("school-boards")
        self.assertIn("analysis", detail["exam"])
        self.assertEqual(detail["exam"]["analysis"]["papers"]["published"], 1)
        h = FakeHandler("/api/prep/exams/school-boards/analysis")
        self.assertTrue(feature_prep.handle_get(h, "/api/prep/exams/school-boards/analysis"))
        code, body = h.last()
        self.assertEqual(code, 200)
        self.assertEqual(body["exam"]["slug"], "school-boards")
        self.assertEqual(body["papers"]["question_total"], 4)
        h2 = FakeHandler("/api/prep/exams/unknown-exam/analysis")
        feature_prep.handle_get(h2, "/api/prep/exams/unknown-exam/analysis")
        self.assertEqual(h2.last()[0], 404)
        overview = prep_service.previous_year_overview()
        exam_entry = overview["exams"][0]
        self.assertIn("insight", exam_entry)
        insight = exam_entry["insight"]
        self.assertTrue(insight["has_syllabus"])
        self.assertEqual(insight["questions"], 4)
        self.assertTrue(insight["top_topics"])
        self.assertIn("readiness", insight)

    def test_exam_cooking_planner_and_profile_resolution(self):
        self._publish_fixture()
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute("DELETE FROM catalog.agent_tasks WHERE dedupe_key LIKE 'refill:exam:%%'")
                plan = exam_analysis.plan_exam_cooking(conn, limit=2)
                again = exam_analysis.plan_exam_cooking(conn, limit=2)
                tasks = conn.execute(
                    "SELECT * FROM catalog.agent_tasks WHERE kind = %s AND dedupe_key LIKE 'refill:exam:%%'",
                    (catalog_supply.REFILL_KIND,),
                ).fetchall()
                published = conn.execute(
                    "SELECT id, subject_id FROM catalog.topics WHERE slug = 'indian-constitution'"
                ).fetchone()
                profile = catalog_supply._resolve_exam_profile_id(
                    conn, dict(published) if published else {"subject_id": 1}, preferred_exam="uppsc"
                )
                linked = catalog_supply._linked_exam_profiles(
                    conn, dict(published) if published else {"subject_id": 1}
                )
        self.assertEqual(plan["created"], 1)
        self.assertEqual(plan["exams"], ["school-boards"])
        self.assertEqual(again["created"], 0)
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["target"]["scope"]["kind"], "exam")
        self.assertEqual(tasks[0]["target"]["scope"]["exam_slug"], "school-boards")
        self.assertEqual(profile, "psc-general")
        self.assertIn("psc-general", linked)
        self.assertIn("defence-cds-nda", linked)


if __name__ == "__main__":
    unittest.main()
