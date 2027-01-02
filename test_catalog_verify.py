#!/usr/bin/env python3
"""Tests for MCQ web-research fallback, final correctness verification and audit."""
from __future__ import annotations

import json
import os
import unittest
import uuid
from unittest import mock

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import catalog_ops  # noqa: E402
import catalog_research  # noqa: E402
import catalog_seed  # noqa: E402
import catalog_supply  # noqa: E402
import catalog_verify  # noqa: E402
import history_db  # noqa: E402
import tenant  # noqa: E402
import tutor_harness  # noqa: E402

SOURCE_TEXT = (
    "Photosynthesis takes place in the chloroplasts of plant cells, where the green pigment chlorophyll "
    "absorbs light energy. The light-dependent reactions occur on the thylakoid membranes and split water "
    "molecules, releasing oxygen gas as a byproduct. These reactions produce ATP and NADPH, which carry "
    "energy to the Calvin cycle in the stroma. The Calvin cycle uses carbon dioxide to build glucose. "
    "Stomata on the leaf surface let carbon dioxide enter and oxygen leave the leaf. Photosynthesis stores "
    "light energy as chemical energy in glucose and releases oxygen for respiration."
)

WEB_TEXT = (
    "Photosynthesis takes place in the chloroplasts of plant cells, where the green pigment chlorophyll "
    "absorbs light energy. The light-dependent reactions occur on the thylakoid membranes and split water "
    "molecules, releasing oxygen gas as a byproduct. These reactions produce ATP and NADPH, which carry "
    "energy to the Calvin cycle in the stroma. The Calvin cycle uses carbon dioxide to build glucose. "
    "Stomata on the leaf surface let carbon dioxide enter and oxygen leave the leaf. Photosynthesis stores "
    "light energy as chemical energy in glucose and releases oxygen for respiration. The overall balanced "
    "equation for photosynthesis is six carbon dioxide plus six water molecules producing one glucose "
    "molecule and six oxygen molecules using light energy captured by chlorophyll."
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

WRONG_ITEM = dict(VALID_ITEM)
WRONG_ITEM.update({
    "question": "Which molecules carry energy to the Calvin cycle during photosynthesis?",
    "answer": 1,
    "explanation": (
        "Glucose and oxygen carry energy to the Calvin cycle in the stroma. ATP and NADPH are products "
        "of the light reactions rather than carriers. Carbon dioxide and water are inputs used to build "
        "glucose. Chlorophyll and stroma are structures and pigments, not energy carriers."
    ),
})

FIXED_ITEM = {
    "question": VALID_ITEM["question"],
    "options": list(VALID_ITEM["options"]),
    "answer": 0,
    "explanation": VALID_ITEM["explanation"],
    "source_quote": VALID_ITEM["source_quote"],
    "passage": VALID_ITEM["passage"],
}


def _reply(item=None):
    data = {
        "concepts": [{"id": "c1", "label": "Light reactions of photosynthesis"}],
        "items": [dict(item or VALID_ITEM)],
    }
    return {"text": json.dumps(data), "usage": {"input_tokens": 120, "output_tokens": 80, "cost": {"total": 0.0002}}}


def _verify_reply(entries):
    return {
        "text": json.dumps({"verifications": entries}),
        "usage": {"input_tokens": 150, "output_tokens": 90, "cost": {"total": 0.0003}},
    }


def _verify_entry(index, verdict, *, score=92, issues=None, fixed=None, evidence="Checked against trusted evidence."):
    entry = {
        "index": index,
        "verdict": verdict,
        "issues": list(issues or []),
        "confidence": 0.95,
        "score": score,
        "evidence": evidence,
    }
    if fixed is not None:
        entry["fixed"] = fixed
        entry["fix_summary"] = "Corrected the item after verification."
    return entry


ENV_KEYS = (
    "ZIVO_CATALOG_AGENT", "ZIVO_CATALOG_NEWS", "ZIVO_CATALOG_REFILL_TARGET",
    "ZIVO_CATALOG_REFILL_BATCH", "ZIVO_CATALOG_REFILL_PER_TICK", "ZIVO_CATALOG_REFILL_DAILY",
    "ZIVO_CATALOG_REFILL_MAX_ACTIVE", "ZIVO_CATALOG_REFILL_COOLDOWN_SEC",
    "ZIVO_CATALOG_REFILL_RETRY_SEC", "ZIVO_CATALOG_WORDS_PER_MCQ", "ZIVO_CATALOG_COVERAGE",
    "ZIVO_CATALOG_COVERAGE_ANGLES", "ZIVO_CATALOG_REVIEW", "ZIVO_CATALOG_VERIFY",
    "ZIVO_CATALOG_VERIFY_AUDIT", "ZIVO_CATALOG_VERIFY_WEB", "ZIVO_CATALOG_VERIFY_MIN_SCORE",
    "ZIVO_CATALOG_VERIFY_TIMEOUT", "ZIVO_CATALOG_VERIFY_BATCH", "ZIVO_CATALOG_VERIFY_PER_TICK",
    "ZIVO_CATALOG_VERIFY_MAX_ACTIVE", "ZIVO_CATALOG_VERIFY_BREAKER_FAILS",
    "ZIVO_CATALOG_VERIFY_BREAKER_WINDOW_SEC",
    "ZIVO_CATALOG_VERIFY_COOLDOWN_SEC", "ZIVO_CATALOG_WEB_RESEARCH",
    "ZIVO_CATALOG_WEB_RESEARCH_PAGES", "ZIVO_CATALOG_WEB_RESEARCH_CHARS",
    "ZIVO_CATALOG_WEB_RESEARCH_MIN_CHARS",
)


class CatalogVerifyTests(unittest.TestCase):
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
        os.environ["ZIVO_CATALOG_VERIFY_AUDIT"] = "0"
        os.environ["ZIVO_CATALOG_VERIFY_WEB"] = "0"
        os.environ["ZIVO_CATALOG_VERIFY_MIN_SCORE"] = "70"
        os.environ["ZIVO_CATALOG_VERIFY_TIMEOUT"] = "30"
        os.environ["ZIVO_CATALOG_VERIFY_BATCH"] = "3"
        os.environ["ZIVO_CATALOG_VERIFY_PER_TICK"] = "2"
        os.environ["ZIVO_CATALOG_VERIFY_MAX_ACTIVE"] = "8"
        os.environ["ZIVO_CATALOG_VERIFY_BREAKER_FAILS"] = "5"
        os.environ["ZIVO_CATALOG_VERIFY_BREAKER_WINDOW_SEC"] = "900"
        os.environ["ZIVO_CATALOG_VERIFY_COOLDOWN_SEC"] = "3600"
        os.environ["ZIVO_CATALOG_WEB_RESEARCH"] = "0"
        os.environ["ZIVO_CATALOG_WEB_RESEARCH_PAGES"] = "2"
        os.environ["ZIVO_CATALOG_WEB_RESEARCH_CHARS"] = "4000"
        os.environ["ZIVO_CATALOG_WEB_RESEARCH_MIN_CHARS"] = "200"
        self.slug = "qa-verify-" + uuid.uuid4().hex[:10]
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                row = conn.execute(
                    "INSERT INTO catalog.topics (slug, title, subject_id, scope_summary, status, ord) "
                    "VALUES (%s, %s, (SELECT id FROM catalog.subjects WHERE slug = 'science' LIMIT 1), "
                    "'QA verify topic', 'active', 999) RETURNING id",
                    (self.slug, "QA Verify " + self.slug[-4:]),
                ).fetchone()
                self.topic_id = int(row["id"])
        self.item_ids = []

    def tearDown(self):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                rows = conn.execute(
                    "SELECT id FROM catalog.items WHERE topic_id = %s", (self.topic_id,)
                ).fetchall()
                ids = [int(r["id"]) for r in rows] + list(self.item_ids)
                if ids:
                    conn.execute(
                        "DELETE FROM catalog.agent_tasks WHERE kind = 'report_triage' "
                        "AND (target->>'item_id')::bigint = ANY(%s::bigint[])", (ids,),
                    )
                conn.execute(
                    "DELETE FROM catalog.agent_tasks WHERE kind IN ('refill', 'item_verify') AND ("
                    "(target->>'topic_id')::bigint = %s "
                    "OR (target->'scope'->>'topic_id')::bigint = %s)",
                    (self.topic_id, self.topic_id),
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

    # ── helpers ───────────────────────────────────────────────────────────

    def _add_source(self, text=SOURCE_TEXT):
        checksum = catalog_seed.source_checksum(text)
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                row = conn.execute(
                    "INSERT INTO catalog.source_docs (slug, topic_id, title, text, source_label, license, "
                    "checksum, active, source_url) VALUES (%s, %s, 'QA Verify Notes', %s, 'QA source', "
                    "'test', %s, TRUE, 'https://en.wikipedia.org/wiki/Photosynthesis') RETURNING id",
                    (self.slug + "-doc", self.topic_id, text, checksum),
                ).fetchone()
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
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

    def _task(self, task_id):
        with history_db._raw_connect("public") as conn:
            row = conn.execute("SELECT * FROM catalog.agent_tasks WHERE id = %s", (task_id,)).fetchone()
            return dict(row) if row else None

    def _items(self):
        with history_db._raw_connect("public") as conn:
            rows = conn.execute(
                "SELECT * FROM catalog.items WHERE topic_id = %s ORDER BY id", (self.topic_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def _mock_web(self, results, pages):
        import web_research

        def fake_search(query, count=10):
            return list(results), "mock", []

        def fake_fetch(url, *args, **kwargs):
            if url in pages:
                return dict(pages[url])
            return {"ok": False, "url": url, "error": "HTTP 404"}

        patches = [
            mock.patch.object(web_research, "search_web", side_effect=fake_search),
            mock.patch.object(web_research, "fetch_url", side_effect=fake_fetch),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    # ── pure filtering and evidence tests ─────────────────────────────────

    def test_trusted_source_filter_blocks_quiz_dumps_blogs_and_social(self):
        self.assertTrue(catalog_research.trusted_source("https://en.wikipedia.org/wiki/Photosynthesis"))
        self.assertTrue(catalog_research.trusted_source("https://pib.gov.in/PressReleasePage.aspx?PRID=1"))
        self.assertTrue(catalog_research.trusted_source("https://ncert.nic.in/textbook/pdf/kech1.pdf"))
        self.assertTrue(catalog_research.trusted_source("https://www.bbc.com/news/science-environment-1234"))
        self.assertFalse(catalog_research.trusted_source("https://randomblog123.blogspot.com/2026/12/x.html"))
        self.assertFalse(catalog_research.trusted_source("https://example.com/quiz/answer-key"))
        self.assertFalse(catalog_research.trusted_source("https://twitter.com/someone/status/123"))
        self.assertFalse(catalog_research.trusted_source("https://www.sanfoundry.com/mcq-questions/"))
        self.assertFalse(catalog_research.trusted_source("ftp://en.wikipedia.org/wiki/Photosynthesis"))
        self.assertFalse(catalog_research.trusted_source("https://en.wikipedia.org/"))

    def test_collect_evidence_reads_only_trusted_sources(self):
        trusted_url = "https://en.wikipedia.org/wiki/Photosynthesis"
        blog_url = "https://randomblog123.blogspot.com/2026/12/photosynthesis.html"
        quiz_url = "https://example.com/quiz/answer-key-photosynthesis"
        results = [
            {"title": "Photosynthesis", "url": trusted_url, "snippet": "Plants make glucose.", "source": "mock"},
            {"title": "Blog answers", "url": blog_url, "snippet": "Wrong blog stuff.", "source": "mock"},
            {"title": "Quiz dump", "url": quiz_url, "snippet": "Quiz answer key.", "source": "mock"},
        ]
        pages = {
            trusted_url: {
                "ok": True, "url": trusted_url, "final_url": trusted_url, "title": "Photosynthesis",
                "site": "en.wikipedia.org", "published": "2026-01-01", "format": "html",
                "text": WEB_TEXT, "chars": len(WEB_TEXT),
            },
            blog_url: {
                "ok": True, "url": blog_url, "final_url": blog_url, "title": "Blog",
                "site": "randomblog123.blogspot.com", "text": "BLOG SECRET TEXT " * 40, "chars": 700,
            },
        }
        self._mock_web(results, pages)
        out = catalog_research.collect_evidence(["photosynthesis light reactions"])
        self.assertTrue(out.get("ok"), out)
        self.assertEqual(out.get("queries"), ["photosynthesis light reactions"])
        self.assertEqual([s["url"] for s in out["sources"]], [trusted_url])
        self.assertIn("chloroplasts", out["context"])
        self.assertNotIn("BLOG SECRET TEXT", out["context"])
        self.assertEqual(out["pages_read"], 1)

    def test_question_evidence_targets_exact_stems_and_filters_off_topic_pages(self):
        relevant = "https://en.wikipedia.org/wiki/English_grammar"
        unrelated = "https://en.wikipedia.org/wiki/Climate_of_Chennai"
        results = [
            {"title": "Climate of Chennai", "url": unrelated, "snippet": "Weather and monsoon.",
             "source": "mock", "coverage": 0.6},
            {"title": "English grammar", "url": relevant, "snippet": "Subject-verb agreement.",
             "source": "mock", "coverage": 0.8},
        ]
        pages = {
            unrelated: {
                "ok": True, "url": unrelated, "final_url": unrelated, "title": "Climate of Chennai",
                "site": "en.wikipedia.org", "format": "html",
                "text": ("The weather in Chennai is hot in summer. Monsoon rains arrive in June and "
                         "bring relief to the coast. Temperature stays high through most of the year. " * 4),
                "chars": 800,
            },
            relevant: {
                "ok": True, "url": relevant, "final_url": relevant, "title": "English grammar",
                "site": "en.wikipedia.org", "format": "html",
                "text": ("In English grammar, words such as each, every and everyone take a singular "
                         "verb. A plural verb is used with plural subjects. " * 4),
                "chars": 800,
            },
        }
        self._mock_web(results, pages)
        topic = {"title": "English Grammar and Usage"}
        item = {
            "question": "Which verb do words such as each, every and everyone take?",
            "options": ["A singular verb", "A plural verb", "A past participle verb", "A future verb"],
        }
        out = catalog_research.collect_question_evidence(topic, [item])
        self.assertTrue(out.get("ok"), out)
        self.assertEqual([s["url"] for s in out["sources"]], [relevant])
        self.assertIn("singular verb", out["context"])
        self.assertNotIn("Monsoon", out["context"])
        self.assertIn('"Which verb do words such as each, every and everyone take"', out["query"])
        self.assertIn("English Grammar and Usage", out["query"])

    def test_collect_evidence_returns_failure_when_no_trusted_source(self):
        self._mock_web([
            {"title": "Blog", "url": "https://randomblog123.blogspot.com/2026/12/x.html", "snippet": "x", "source": "mock"},
        ], {})
        out = catalog_research.collect_evidence(["photosynthesis"])
        self.assertFalse(out.get("ok"))
        self.assertEqual(out.get("sources"), [])

    # ── prompt / apply verification tests ─────────────────────────────────

    def test_verify_prompt_includes_source_and_web_evidence(self):
        item = dict(VALID_ITEM)
        item["answer"] = 0
        prompt = catalog_verify.build_verify_prompt(
            [item], source_text=SOURCE_TEXT, web_context="WEB EVIDENCE HERE",
            topic_title="Photosynthesis",
        )
        self.assertIn("<SOURCE>", prompt)
        self.assertIn("<WEB_EVIDENCE>", prompt)
        self.assertIn("WEB EVIDENCE HERE", prompt)
        self.assertIn("wrong_answer", catalog_verify.MCQ_VERIFY_SYSTEM)
        self.assertIn(VALID_ITEM["question"], prompt)
        no_source = catalog_verify.build_verify_prompt([item], topic_title="Photosynthesis")
        self.assertIn("EVIDENCE NOTE", no_source)

    def test_apply_verify_reply_pass_fix_reject_and_rejections(self):
        item = dict(VALID_ITEM)
        item["answer"] = 0
        item["explanation"] = VALID_ITEM["explanation"]
        item["source_quote"] = VALID_ITEM["source_quote"]
        item["format"] = "single_best"
        prof = {"id": "custom", "options_count": 4, "min_quality": 45}
        # Pass
        res = catalog_verify.apply_verify_reply(
            json.dumps({"verifications": [_verify_entry(0, "pass", score=95)]}),
            [item], source_text=SOURCE_TEXT, profile=prof,
        )
        self.assertEqual(len(res["items"]), 1)
        self.assertEqual(res["items"][0]["verification"]["status"], "verified")
        self.assertIn("verified", res["items"][0]["flags"])
        # A pass verdict cannot approve an item without its required reading passage.
        no_passage = dict(item)
        no_passage["passage"] = ""
        res = catalog_verify.apply_verify_reply(
            json.dumps({"verifications": [_verify_entry(0, "pass", score=95)]}),
            [no_passage], source_text=SOURCE_TEXT, profile=prof,
        )
        self.assertEqual(res["items"], [])
        self.assertEqual(res["rejected"][0]["reason"], "verify_passage_missing")
        # Pass with a critical issue is never accepted.
        res = catalog_verify.apply_verify_reply(
            json.dumps({"verifications": [_verify_entry(0, "pass", score=95, issues=["wrong_answer"])]}),
            [item], source_text=SOURCE_TEXT, profile=prof,
        )
        self.assertEqual(res["items"], [])
        self.assertEqual(res["rejected"][0]["reason"], "verify_wrong_answer")
        # A pass verdict cannot bypass deterministic exam-paper artifact gates.
        marked = dict(item, question=item["question"] + " (+2, -0.5)")
        res = catalog_verify.apply_verify_reply(
            json.dumps({"verifications": [_verify_entry(0, "pass", score=95)]}),
            [marked], source_text=SOURCE_TEXT, profile=prof,
        )
        self.assertEqual(res["items"], [])
        self.assertEqual(res["rejected"][0]["reason"], "verify_scoring_artifact")
        embedded = dict(item, options=[
            "ATP and NADPH", "Glucose and oxygen", "Carbon dioxide and water",
            "Chlorophyll and stroma a. one b. two c. three d. four",
        ])
        res = catalog_verify.apply_verify_reply(
            json.dumps({"verifications": [_verify_entry(0, "pass", score=95)]}),
            [embedded], source_text=SOURCE_TEXT, profile=prof,
        )
        self.assertEqual(res["items"], [])
        self.assertEqual(res["rejected"][0]["reason"], "verify_embedded_options")
        misplaced = dict(
            item,
            question=(
                "Parts of a sentence are given below in jumbled order. Arrange the parts in "
                "the correct order to form a meaningful sentence."
            ),
            options=["beginning in the 19th century", "was long a mystery, and",
                     "the origin of the Moon", "three competing theories emerged to solve it"],
        )
        res = catalog_verify.apply_verify_reply(
            json.dumps({"verifications": [_verify_entry(0, "pass", score=95)]}),
            [misplaced], source_text=SOURCE_TEXT, profile=prof,
        )
        self.assertEqual(res["items"], [])
        self.assertEqual(res["rejected"][0]["reason"], "verify_misplaced_rearrangement_parts")
        # Low score is rejected.
        res = catalog_verify.apply_verify_reply(
            json.dumps({"verifications": [_verify_entry(0, "pass", score=40)]}),
            [item], source_text=SOURCE_TEXT, profile=prof,
        )
        self.assertEqual(res["rejected"][0]["reason"], "verify_low_score")
        # Explicit reject.
        res = catalog_verify.apply_verify_reply(
            json.dumps({"verifications": [_verify_entry(0, "reject", score=10, issues=["multiple_correct"])]}),
            [item], source_text=SOURCE_TEXT, profile=prof,
        )
        self.assertEqual(res["items"], [])
        self.assertEqual(res["rejected"][0]["reason"], "verify_reject")
        # Missing verdict.
        res = catalog_verify.apply_verify_reply(json.dumps({"verifications": []}), [item],
                                                source_text=SOURCE_TEXT, profile=prof)
        self.assertEqual(res["rejected"][0]["reason"], "verify_missing")
        # Fix rewrites the key and explanation after all gates.
        wrong = dict(WRONG_ITEM)
        wrong["format"] = "single_best"
        res = catalog_verify.apply_verify_reply(
            json.dumps({"verifications": [_verify_entry(0, "fix", score=90, issues=["wrong_answer"], fixed=FIXED_ITEM)]}),
            [wrong], source_text=SOURCE_TEXT, profile=prof,
        )
        self.assertEqual(len(res["items"]), 1, res)
        self.assertEqual(res["items"][0]["answer"], 0)
        self.assertEqual(res["items"][0]["explanation"], FIXED_ITEM["explanation"])
        self.assertEqual(res["items"][0]["verification"]["verdict"], "fix")
        # Ungrounded fixed quote is rejected.
        bad_fixed = dict(FIXED_ITEM, source_quote="This quote is not present in the source text at all.")
        res = catalog_verify.apply_verify_reply(
            json.dumps({"verifications": [_verify_entry(0, "fix", score=90, issues=["wrong_answer"], fixed=bad_fixed)]}),
            [wrong], source_text=SOURCE_TEXT, profile=prof,
        )
        self.assertEqual(res["rejected"][0]["reason"], "verify_fix_ungrounded")
        # A fix that changes nothing despite critical issues is rejected.
        same_fixed = dict(FIXED_ITEM, question=wrong["question"], options=wrong["options"],
                          answer=wrong["answer"], explanation=wrong["explanation"])
        res = catalog_verify.apply_verify_reply(
            json.dumps({"verifications": [_verify_entry(0, "fix", score=90, issues=["wrong_answer"], fixed=same_fixed)]}),
            [wrong], source_text=SOURCE_TEXT, profile=prof,
        )
        self.assertEqual(res["rejected"][0]["reason"], "verify_fix_unchanged")

    def test_apply_verify_reply_supports_multi_select_and_numeric_entry(self):
        import catalog_supply

        multi_item = {
            "question": "Which molecules are produced by the light-dependent reactions?",
            "options": ["ATP", "NADPH", "Glucose", "Oxygen"],
            "answer": [0, 1, 3],
            "format": "multi_select",
            "explanation": (
                "ATP, NADPH and oxygen are produced by the light-dependent reactions, while glucose is "
                "incorrect because it is built later in the Calvin cycle from carbon dioxide."
            ),
            "source_quote": "These reactions produce ATP and NADPH, which carry energy to the Calvin cycle in the stroma.",
            "passage": VALID_ITEM["passage"],
        }
        numeric_item = {
            "question": "The balanced equation uses 6 carbon dioxide molecules and 6 water molecules. How many oxygen molecules are produced?",
            "options": [],
            "answer": {"value": 6.0, "tolerance": 0.0},
            "format": "numerical_entry",
            "explanation": (
                "The balanced equation produces six oxygen molecules together with one glucose molecule, "
                "so six is the correct numeric answer and other counts do not balance the printed equation."
            ),
            "source_quote": "six carbon dioxide plus six water molecules producing one glucose molecule and six oxygen molecules",
            "passage": VALID_ITEM["passage"],
        }
        prof = {"id": "custom", "options_count": 4, "min_quality": 45}
        prompt = catalog_verify.build_verify_prompt(
            [multi_item, numeric_item], source_text=WEB_TEXT, profile=prof,
        )
        self.assertIn('"answer": [0, 1, 3]', prompt)
        self.assertIn('"answer": {"value": 6.0, "tolerance": 0.0}', prompt)
        self.assertIn('"tolerance": 0.0', prompt)
        res = catalog_verify.apply_verify_reply(
            json.dumps({"verifications": [
                _verify_entry(0, "pass", score=95),
                _verify_entry(1, "pass", score=95),
            ]}),
            [multi_item, numeric_item], source_text=WEB_TEXT, profile=prof,
        )
        self.assertEqual(len(res["items"]), 2, res)
        self.assertEqual(res["items"][0]["answer"], [0, 1, 3])
        self.assertEqual(res["items"][1]["answer"], {"value": 6.0, "tolerance": 0.0})
        fixed_multi = {
            "question": multi_item["question"],
            "options": multi_item["options"],
            "answer": [0, 1, 3],
            "explanation": (
                "ATP, NADPH and oxygen are produced by the light-dependent reactions, while glucose is "
                "incorrect because it is built later in the Calvin cycle during carbon fixation."
            ),
            "source_quote": multi_item["source_quote"],
            "passage": multi_item["passage"],
        }
        fixed_numeric = {
            "question": numeric_item["question"],
            "options": [],
            "answer": 6,
            "explanation": (
                "The balanced equation yields 6 oxygen molecules together with one glucose molecule, "
                "so 6 is the correct numeric answer and other counts do not balance the printed equation."
            ),
            "source_quote": numeric_item["source_quote"],
            "passage": numeric_item["passage"],
        }
        res = catalog_verify.apply_verify_reply(
            json.dumps({"verifications": [
                _verify_entry(0, "fix", score=92, issues=["explanation_wrong"], fixed=fixed_multi),
                _verify_entry(1, "fix", score=92, issues=["explanation_wrong"], fixed=fixed_numeric),
            ]}),
            [multi_item, numeric_item], source_text=WEB_TEXT, profile=prof,
        )
        self.assertEqual(len(res["items"]), 2, res)
        self.assertEqual(res["items"][0]["answer"], [0, 1, 3])
        self.assertEqual(res["items"][0]["options"], multi_item["options"])
        self.assertEqual(res["items"][1]["answer"], {"value": 6.0, "tolerance": 0.0})
        self.assertEqual(res["items"][1]["options"], [])
        full_expl = catalog_supply._explanation_for_catalog(
            "The value is 6 from the printed data.", [], {"value": 6.0, "tolerance": 0.0},
        )
        self.assertEqual(full_expl["option_notes"], [])
        self.assertIn("6", full_expl["core"])

    # ── web research source fallback tests ────────────────────────────────

    def test_web_research_fallback_creates_source_and_publishes_item(self):
        os.environ["ZIVO_CATALOG_WEB_RESEARCH"] = "1"
        trusted_url = "https://en.wikipedia.org/wiki/Photosynthesis"
        self._mock_web(
            [{"title": "Photosynthesis", "url": trusted_url, "snippet": "Plants make glucose.", "source": "mock"}],
            {trusted_url: {
                "ok": True, "url": trusted_url, "final_url": trusted_url, "title": "Photosynthesis",
                "site": "en.wikipedia.org", "published": "2026-01-01", "format": "html",
                "text": WEB_TEXT, "chars": len(WEB_TEXT),
            }},
        )
        task_id = self._enqueue_refill()
        with mock.patch.object(tutor_harness, "pi_mcq_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_chunk", return_value=_reply()):
            result = catalog_supply.handle_refill_task({"task_id": task_id})
        self.assertEqual(int(result.get("saved") or 0), 1, result)
        self.assertEqual((result.get("web_research") or {}).get("status"), "created", result)
        with history_db._raw_connect("public") as conn:
            doc = conn.execute(
                "SELECT * FROM catalog.source_docs WHERE topic_id = %s AND active", (self.topic_id,),
            ).fetchone()
            self.assertIsNotNone(doc)
            doc = dict(doc)
            self.assertEqual(doc["metadata"].get("source"), "web_research")
            self.assertEqual(doc["source_url"], trusted_url)
            self.assertTrue(doc["metadata"].get("sources"))
        items = self._items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source_ref"].get("source_kind"), "web_research")
        self.assertEqual(int(items[0]["source_ref"].get("source_doc_id")), int(doc["id"]))

    def test_planner_includes_topics_without_sources_when_web_research_enabled(self):
        os.environ["ZIVO_CATALOG_WEB_RESEARCH"] = "1"
        os.environ["ZIVO_CATALOG_AGENT"] = "1"
        os.environ["ZIVO_CATALOG_REFILL_PER_TICK"] = "1"
        os.environ["ZIVO_CATALOG_REFILL_MAX_ACTIVE"] = "50"
        os.environ["ZIVO_CATALOG_REFILL_DAILY"] = "5000"
        with history_db._raw_connect("public") as conn:
            out = catalog_supply.plan_refills(conn)
        self.assertTrue(out.get("web_research"))
        self.assertGreaterEqual(int(out.get("created") or 0), 1, out)
        # A single per-tick slot still goes to the source-less topic because
        # research-needed topics are interleaved ahead of sourced backlog.
        self.assertIn(self.topic_id, out.get("topics") or [], out)

    def test_verification_planner_respects_max_active_and_breaker(self):
        doc_id = self._add_source()
        item = dict(VALID_ITEM)
        item["format"] = "single_best"
        item_id = self._insert_item(item, doc_id, item["source_quote"])
        os.environ["ZIVO_CATALOG_VERIFY"] = "1"
        os.environ["ZIVO_CATALOG_VERIFY_AUDIT"] = "1"
        os.environ["ZIVO_CATALOG_VERIFY_WEB"] = "0"
        os.environ["ZIVO_CATALOG_VERIFY_PER_TICK"] = "5"
        os.environ["ZIVO_CATALOG_VERIFY_BATCH"] = "1"
        os.environ["ZIVO_CATALOG_VERIFY_MAX_ACTIVE"] = "1"
        os.environ["ZIVO_CATALOG_VERIFY_BREAKER_FAILS"] = "5"
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.items SET payload = payload || '{\"verification\":{\"status\":\"verified\"}}'::jsonb "
                    "WHERE status = 'approved' AND payload->'verification' IS NULL AND topic_id <> %s",
                    (self.topic_id,),
                )
        try:
            with history_db._raw_connect("public") as conn:
                plan1 = catalog_verify.plan_verification(conn)
            self.assertEqual(int(plan1.get("enqueued") or 0), 1, plan1)
            self.assertEqual(plan1.get("paused"), "", plan1)
            with history_db._raw_connect("public") as conn:
                plan2 = catalog_verify.plan_verification(conn)
            self.assertEqual(int(plan2.get("enqueued") or 0), 0, plan2)
            self.assertEqual(plan2.get("paused"), "max_active", plan2)
            with history_db._raw_connect("public") as conn:
                with conn.transaction():
                    conn.execute(
                        "DELETE FROM catalog.agent_tasks WHERE kind = %s AND target->>'topic_id' = %s",
                        (catalog_verify.VERIFY_KIND, str(self.topic_id)),
                    )
                    for i in range(5):
                        conn.execute(
                            "INSERT INTO catalog.agent_tasks (kind, target, priority, status, dedupe_key, "
                            "attempts, max_attempts, last_error, result) "
                            "VALUES (%s, %s::jsonb, 35, 'failed', %s, 3, 3, 'verifier down', "
                            "'{\"ok\":false,\"error_code\":\"verify_failed\"}'::jsonb)",
                            (
                                catalog_verify.VERIFY_KIND,
                                json.dumps({"item_ids": [item_id], "topic_id": self.topic_id}),
                                "verify:test-breaker:%d" % i,
                            ),
                        )
                plan3 = catalog_verify.plan_verification(conn)
            self.assertEqual(int(plan3.get("enqueued") or 0), 0, plan3)
            self.assertEqual(plan3.get("paused"), "provider_unhealthy", plan3)
        finally:
            with history_db._raw_connect("public") as conn:
                with conn.transaction():
                    conn.execute(
                        "UPDATE catalog.items SET payload = payload - 'verification' "
                        "WHERE status = 'approved' AND payload->'verification'->>'status' = 'verified' "
                        "AND topic_id <> %s",
                        (self.topic_id,),
                    )

    # ── pre-publish verification gate tests ───────────────────────────────

    def test_pre_publish_verification_fixes_wrong_answer_before_publish(self):
        self._add_source()
        os.environ["ZIVO_CATALOG_VERIFY"] = "1"
        task_id = self._enqueue_refill()
        with mock.patch.object(tutor_harness, "pi_mcq_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_chunk", return_value=_reply(WRONG_ITEM)), \
             mock.patch.object(tutor_harness, "pi_mcq_verify_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_verify", return_value=_verify_reply([
                 _verify_entry(0, "fix", score=94, issues=["wrong_answer"], fixed=FIXED_ITEM),
             ])):
            result = catalog_supply.handle_refill_task({"task_id": task_id})
        self.assertEqual(int(result.get("saved") or 0), 1, result)
        verify_stats = result.get("verify") or {}
        self.assertEqual(verify_stats.get("verify"), "ran")
        self.assertEqual(int(verify_stats.get("fixed") or 0), 1)
        items = self._items()
        self.assertEqual(len(items), 1)
        self.assertEqual(
            items[0]["options"][int(items[0]["answer"])],
            FIXED_ITEM["options"][int(FIXED_ITEM["answer"])],
        )
        self.assertEqual(items[0]["stem"], FIXED_ITEM["question"])
        payload = items[0]["payload"] if isinstance(items[0]["payload"], dict) else {}
        self.assertEqual((payload.get("verification") or {}).get("status"), "verified")
        self.assertEqual((payload.get("verification") or {}).get("verdict"), "fix")

    def test_pre_publish_verification_rejects_all_candidates_without_publish(self):
        self._add_source()
        os.environ["ZIVO_CATALOG_VERIFY"] = "1"
        task_id = self._enqueue_refill()
        with mock.patch.object(tutor_harness, "pi_mcq_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_chunk", return_value=_reply(WRONG_ITEM)), \
             mock.patch.object(tutor_harness, "pi_mcq_verify_available", return_value=True), \
             mock.patch.object(tutor_harness, "run_mcq_verify", return_value=_verify_reply([
                 _verify_entry(0, "reject", score=10, issues=["wrong_answer"]),
             ])):
            with self.assertRaises(catalog_supply.SupplyError):
                catalog_supply.handle_refill_task({"task_id": task_id})
        self.assertEqual(self._items(), [])
        task = self._task(task_id)
        self.assertEqual(task["status"], "queued")

    # ── durable verification audit tests ──────────────────────────────────

    def _insert_item(self, item, doc_id, quote, *, payload=None):
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                fp = "%s-%s" % (self.slug, uuid.uuid4().hex[:12])
                row = conn.execute(
                    "INSERT INTO catalog.items (fingerprint, topic_id, format, stem, options, answer, "
                    "explanation, payload, source_ref, difficulty, cognitive, status, quality) "
                    "VALUES (%s, %s, 'single_best', %s, %s, %s, %s, %s::jsonb, %s::jsonb, 'medium', "
                    "'conceptual', 'approved', 80) RETURNING id",
                    (
                        fp, self.topic_id, item["question"], json.dumps(item["options"]),
                        history_db._jsonb(int(item["answer"])),
                        json.dumps({"core": item["explanation"], "option_notes": [],
                                    "takeaway": item["explanation"][:120]}),
                        json.dumps(payload if payload is not None else {"passage": VALID_ITEM["passage"]}),
                        json.dumps({"source_doc_id": int(doc_id), "quote": quote,
                                    "label": "QA source", "citation": "QA source"}),
                    ),
                ).fetchone()
        item_id = int(row["id"])
        self.item_ids.append(item_id)
        return item_id

    def test_verification_audit_verifies_fixes_and_flags_approved_items(self):
        doc_id = self._add_source()
        good_item = {
            "question": "Through which structures does carbon dioxide enter a leaf for photosynthesis?",
            "options": ["Stomata", "Thylakoids", "Stroma", "Chloroplasts"],
            "answer": 0,
            "explanation": (
                "Carbon dioxide enters the leaf through stomata, while thylakoids, stroma and "
                "chloroplasts are internal photosynthetic structures, so the other options are incorrect."
            ),
            "source_quote": "Stomata on the leaf surface let carbon dioxide enter and oxygen leave the leaf.",
        }
        good_id = self._insert_item(good_item, doc_id, good_item["source_quote"])
        wrong_id = self._insert_item(WRONG_ITEM, doc_id, WRONG_ITEM["source_quote"])
        third = dict(VALID_ITEM)
        third.update({
            "question": "Where do the light-dependent reactions of photosynthesis take place?",
            "options": ["Thylakoid membranes", "Stroma", "Stomata", "Cytoplasm"],
            "answer": 2,
            "explanation": "Stomata host the light-dependent reactions, while the other options are incorrect.",
            "source_quote": "The light-dependent reactions occur on the thylakoid membranes and split water molecules",
        })
        reject_id = self._insert_item(third, doc_id, third["source_quote"])
        os.environ["ZIVO_CATALOG_VERIFY"] = "1"
        os.environ["ZIVO_CATALOG_VERIFY_AUDIT"] = "1"
        os.environ["ZIVO_CATALOG_VERIFY_WEB"] = "0"
        os.environ["ZIVO_CATALOG_VERIFY_PER_TICK"] = "5"
        os.environ["ZIVO_CATALOG_VERIFY_BATCH"] = "5"
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.items SET payload = payload || '{\"verification\":{\"status\":\"verified\"}}'::jsonb "
                    "WHERE status = 'approved' AND payload->'verification' IS NULL AND topic_id <> %s",
                    (self.topic_id,),
                )
        try:
            with history_db._raw_connect("public") as conn:
                plan = catalog_verify.plan_verification(conn)
            self.assertGreaterEqual(int(plan.get("enqueued") or 0), 1, plan)
            with history_db._raw_connect("public") as conn:
                task_row = conn.execute(
                    "SELECT * FROM catalog.agent_tasks WHERE kind = %s AND target->'item_ids' @> %s::jsonb "
                    "ORDER BY id DESC LIMIT 1",
                    (catalog_verify.VERIFY_KIND, json.dumps([good_id])),
                ).fetchone()
            self.assertIsNotNone(task_row, plan)
            task = dict(task_row)
            ordered = [good_id, wrong_id, reject_id]
            self.assertEqual([int(x) for x in task["target"].get("item_ids") or []], ordered)
            verify_payload = _verify_reply([
                _verify_entry(0, "pass", score=96),
                _verify_entry(1, "fix", score=93, issues=["wrong_answer"], fixed=FIXED_ITEM),
                _verify_entry(2, "reject", score=12, issues=["wrong_answer"]),
            ])
            with mock.patch.object(tutor_harness, "pi_mcq_verify_available", return_value=True), \
                 mock.patch.object(tutor_harness, "run_mcq_verify", return_value=verify_payload):
                result = catalog_verify.handle_item_verify_task({"task_id": int(task["id"])})
            self.assertEqual(int(result.get("verified") or 0), 1, result)
            self.assertEqual(int(result.get("fixed") or 0), 1, result)
            self.assertEqual(int(result.get("flagged") or 0), 1, result)
            with history_db._raw_connect("public") as conn:
                good = conn.execute("SELECT * FROM catalog.items WHERE id = %s", (good_id,)).fetchone()
                fixed = conn.execute("SELECT * FROM catalog.items WHERE id = %s", (wrong_id,)).fetchone()
                flagged = conn.execute("SELECT * FROM catalog.items WHERE id = %s", (reject_id,)).fetchone()
                report = conn.execute(
                    "SELECT * FROM catalog.item_reports WHERE item_id = %s ORDER BY id DESC LIMIT 1",
                    (reject_id,),
                ).fetchone()
                triage = conn.execute(
                    "SELECT * FROM catalog.agent_tasks WHERE kind = 'report_triage' "
                    "AND (target->>'item_id')::bigint = %s ORDER BY id DESC LIMIT 1",
                    (reject_id,),
                ).fetchone()
                revisions = conn.execute(
                    "SELECT item_id, action FROM catalog.item_revisions WHERE item_id = ANY(%s::bigint[]) "
                    "ORDER BY id", ([good_id, wrong_id, reject_id],),
                ).fetchall()
            self.assertEqual((good["payload"].get("verification") or {}).get("status"), "verified")
            self.assertEqual(int(good["answer"]), 0)
            self.assertEqual(fixed["status"], "approved")
            self.assertEqual(int(fixed["answer"]), 0)
            self.assertEqual((fixed["payload"].get("verification") or {}).get("verdict"), "fix")
            self.assertEqual(flagged["status"], "quarantined")
            self.assertIsNotNone(report)
            self.assertEqual(report["status"], "open")
            self.assertEqual(report["reporter_ref"], catalog_verify.AUDIT_REPORTER)
            self.assertIsNotNone(triage)
            actions = {(int(r["item_id"]), str(r["action"])) for r in revisions}
            self.assertIn((good_id, "verified"), actions)
            self.assertIn((wrong_id, "fixed"), actions)
            self.assertIn((reject_id, "flagged"), actions)
            # Running the same task again is idempotent and makes no second verifier call.
            with mock.patch.object(tutor_harness, "run_mcq_verify", side_effect=AssertionError("should not run")):
                again = catalog_verify.handle_item_verify_task({"task_id": int(task["id"])})
            self.assertEqual(again.get("status"), "done")
        finally:
            with history_db._raw_connect("public") as conn:
                with conn.transaction():
                    conn.execute(
                        "UPDATE catalog.items SET payload = payload - 'verification' "
                        "WHERE status = 'approved' AND payload->'verification'->>'status' = 'verified' "
                        "AND topic_id <> %s",
                        (self.topic_id,),
                    )

    def test_verify_prompt_files_and_handler_registration(self):
        import eta
        import eta.handlers.io  # noqa: F401

        self.assertIn(catalog_verify.NODE_VERIFY, eta.list_handlers())
        tutor_harness.set_mcq_verify_system_prompt(catalog_verify.MCQ_VERIFY_SYSTEM)
        self.assertTrue(tutor_harness._ensure_mcq_verify_system_file())


if __name__ == "__main__":
    unittest.main()
