#!/usr/bin/env python3
"""Tests for daily current-affairs web source refresh and its supply wiring."""
from __future__ import annotations

import json
import os
import unittest
import uuid
from unittest import mock

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import catalog_news  # noqa: E402
import catalog_ops  # noqa: E402
import catalog_seed  # noqa: E402
import catalog_supply  # noqa: E402
import history_db  # noqa: E402
import tenant  # noqa: E402
import tutor_harness  # noqa: E402

ARTICLE_TEXT = (
    "The Union Cabinet approved a new renewable energy scheme on Tuesday. The scheme adds 500 megawatts "
    "of solar capacity across three states and offers rooftop subsidies to households. The Ministry of New "
    "and Renewable Energy said the programme will run for five years and will be reviewed every year. "
    "Officials said the scheme is expected to reduce carbon emissions and create local jobs. The Cabinet "
    "also approved a separate mission for battery storage and grid modernisation. Under the plan, public "
    "sector undertakings will set up storage projects and state utilities will publish quarterly progress "
    "reports. The Finance Ministry will provide interest subvention for eligible projects and a single "
    "window portal will process approvals. The government said the mission supports India's target of "
    "installing 500 gigawatts of non-fossil energy capacity by 2030. "
)

ARTICLE_TWO = (
    "The Reserve Bank of India kept the policy repo rate unchanged in its latest monetary policy review. "
    "The Monetary Policy Committee voted to maintain the repo rate and retained its stance of withdrawal "
    "of accommodation. The RBI said food inflation remained a risk and that it would continue to monitor "
    "liquidity conditions. The central bank raised its growth projection for the next financial year and "
    "said rural demand had improved. It also announced a pilot programme for digital rupee settlement "
    "in government securities and expanded the scope of its regulatory sandbox for fintech companies. "
    "The Governor said the central bank would publish a framework for climate risk disclosure by banks "
    "and that gross non-performing assets had fallen to a multi-year low. Economists said the decision "
    "was on expected lines and that the RBI was likely to keep rates steady until inflation moves closer "
    "to the four percent target. "
)

VALID_ITEM = {
    "concept_id": "c1",
    "question": "How much new solar capacity does the Union Cabinet approved renewable energy scheme add?",
    "options": ["100 megawatts", "500 megawatts", "1,000 megawatts", "5,000 megawatts"],
    "answer": 1,
    "explanation": (
        "The scheme adds 500 megawatts of solar capacity across three states and offers rooftop "
        "subsidies, while 100 megawatts, 1,000 megawatts and 5,000 megawatts are other capacity "
        "figures that do not match the scheme."
    ),
    "topic": "Daily Current Affairs",
    "difficulty": "medium",
    "question_format": "single_best",
    "cognitive_level": "recall",
    "source_quote": "The scheme adds 500 megawatts of solar capacity across three states",
    "passage": (
        "The Union Cabinet approved a renewable energy scheme that adds 500 megawatts of solar "
        "capacity across three states. The plan supports rooftop solar and includes battery storage "
        "and grid modernisation measures. Officials expect the scheme to reduce carbon emissions and "
        "create local jobs."
    ),
}


def _reply(item=VALID_ITEM):
    data = {
        "concepts": [{"id": "c1", "label": "Renewable energy scheme"}],
        "items": [dict(item)],
    }
    return {"text": json.dumps(data), "usage": {"input_tokens": 100, "output_tokens": 60, "cost": {"total": 0.0}}}


class CatalogNewsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")
        cls._env_backup = {k: os.environ.get(k) for k in (
            "ZIVO_CATALOG_AGENT", "ZIVO_CATALOG_NEWS", "ZIVO_CATALOG_NEWS_TODAY",
            "ZIVO_CATALOG_NEWS_MAX_DOCS", "ZIVO_CATALOG_NEWS_RETRY_COOLDOWN_SEC",
            "ZIVO_CATALOG_REFILL_RETRY_SEC", "ZIVO_CATALOG_COVERAGE",
            "ZIVO_CATALOG_COVERAGE_ANGLES", "ZIVO_CATALOG_REFILL_BATCH",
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
        os.environ["ZIVO_CATALOG_AGENT"] = "1"
        os.environ["ZIVO_CATALOG_NEWS"] = "1"
        os.environ["ZIVO_CATALOG_REFILL_RETRY_SEC"] = "2"
        os.environ.pop("ZIVO_CATALOG_NEWS_TODAY", None)
        os.environ["ZIVO_CATALOG_NEWS_MAX_DOCS"] = "4"
        os.environ["ZIVO_CATALOG_COVERAGE"] = "0"
        os.environ["ZIVO_CATALOG_COVERAGE_ANGLES"] = "1"
        self.slug = "qa-news-" + uuid.uuid4().hex[:10]
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                row = conn.execute(
                    "INSERT INTO catalog.topics (slug, title, subject_id, scope_summary, status, ord) "
                    "VALUES (%s, %s, (SELECT id FROM catalog.subjects WHERE slug = 'current-affairs' LIMIT 1), "
                    "'QA news topic', 'active', 998) RETURNING id",
                    (self.slug, "QA News " + self.slug[-4:]),
                ).fetchone()
                self.topic_id = int(row["id"])
        self.patcher = mock.patch.object(catalog_news, "TOPIC_SLUG", self.slug)
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "DELETE FROM catalog.agent_tasks WHERE kind = %s AND (target->>'date') LIKE '2099-%%'",
                    (catalog_news.KIND_REFRESH,),
                )
                conn.execute("DELETE FROM catalog.items WHERE topic_id = %s", (self.topic_id,))
                conn.execute("DELETE FROM catalog.source_docs WHERE topic_id = %s", (self.topic_id,))
                conn.execute("DELETE FROM catalog.topics WHERE id = %s", (self.topic_id,))
        for key in ("ZIVO_CATALOG_NEWS_TODAY", "ZIVO_CATALOG_NEWS_MAX_DOCS", "ZIVO_CATALOG_NEWS_RETRY_COOLDOWN_SEC",
                    "ZIVO_CATALOG_COVERAGE", "ZIVO_CATALOG_COVERAGE_ANGLES", "ZIVO_CATALOG_REFILL_BATCH"):
            os.environ.pop(key, None)
        os.environ["ZIVO_CATALOG_AGENT"] = "0"
        os.environ["ZIVO_CATALOG_NEWS"] = "0"

    # ── helpers ───────────────────────────────────────────────────────────

    def _mock_web(self, articles=None, search_results=None, query_count=None):
        """Patch web_research.search_web/fetch_url with deterministic articles."""
        import web_research

        articles = articles if articles is not None else [
            ("https://www.thehindu.com/news/national/article123456.ece", "Cabinet approves renewable energy scheme", ARTICLE_TEXT),
            ("https://pib.gov.in/PressReleasePage.aspx?PRID=12345", "PIB press release on solar mission", ARTICLE_TWO),
        ]
        pages = {}
        results = []
        for url, title, text in articles:
            pages[url] = {
                "ok": True, "url": url, "final_url": url, "title": title,
                "site": catalog_news._host(url), "published": "", "format": "html",
                "text": text, "chars": len(text),
            }
            results.append({
                "title": title, "url": url, "snippet": title,
                "score": 4.0, "source": "mock",
            })
        if search_results is not None:
            results = search_results

        def fake_search(query, count=10):
            if query_count is not None:
                query_count.append(query)
            return list(results), "mock", []

        def fake_fetch(url, *args, **kwargs):
            if url in pages:
                return dict(pages[url])
            return {"ok": False, "url": url, "error": "HTTP 404"}

        self._search_patch = mock.patch.object(web_research, "search_web", side_effect=fake_search)
        self._fetch_patch = mock.patch.object(web_research, "fetch_url", side_effect=fake_fetch)
        self._feed_patch = mock.patch.object(catalog_news, "feed_candidates", return_value=[])
        self._search_patch.start()
        self._fetch_patch.start()
        self._feed_patch.start()
        self.addCleanup(self._search_patch.stop)
        self.addCleanup(self._fetch_patch.stop)
        self.addCleanup(self._feed_patch.stop)

    # ── pure filtering tests ──────────────────────────────────────────────

    def test_trusted_domain_and_article_url_filters(self):
        self.assertTrue(catalog_news.trusted_url("https://www.thehindu.com/news/national/article1.ece"))
        self.assertTrue(catalog_news.trusted_url("https://pib.gov.in/PressReleasePage.aspx?PRID=1"))
        self.assertTrue(catalog_news.trusted_url("https://www.mea.gov.in/press-releases.htm"))
        self.assertTrue(catalog_news.trusted_url("https://www.drishtiias.com/current-affairs-news-analysis-editorials/news-analysis/12-12-2026"))
        self.assertFalse(catalog_news.trusted_url("https://randomblog123.blogspot.com/2026/12/news.html"))
        self.assertFalse(catalog_news.trusted_url("https://twitter.com/someone/status/123"))
        self.assertFalse(catalog_news.trusted_url("https://www.reddit.com/r/india/comments/abc"))
        self.assertFalse(catalog_news.trusted_url("ftp://pib.gov.in/file"))
        # Homepages, section pages and quiz dumps are rejected as sources.
        self.assertFalse(catalog_news.article_like("https://www.thehindu.com/"))
        self.assertFalse(catalog_news.article_like("https://www.thehindu.com/news/national/"))
        self.assertFalse(catalog_news.article_like("https://www.indianexpress.com/section/india/"))
        self.assertFalse(catalog_news.article_like("https://www.drishtiias.com/current-affairs-quiz/quiz-123"))
        self.assertFalse(catalog_news.article_like("https://www.thehindu.com/news/national/article123456.ece/quiz"))
        self.assertTrue(catalog_news.article_like("https://www.thehindu.com/news/national/article123456.ece"))
        self.assertTrue(catalog_news.article_like("https://pib.gov.in/PressReleasePage.aspx?PRID=12345"))
        self.assertTrue(catalog_news.acceptable_result("https://www.indianexpress.com/article/explained/india-economy-2026/"))
        self.assertFalse(catalog_news.acceptable_result("https://randomblog123.blogspot.com/2026/12/news.html"))

    def test_query_list_uses_india_daily_current_affairs_categories(self):
        import datetime

        queries = catalog_news.query_list(datetime.date(2026, 12, 31))
        self.assertGreaterEqual(len(queries), 6)
        joined = " ".join(queries).lower()
        self.assertIn("december 2026", joined)
        for term in ("current affairs", "pib", "economy", "science", "international", "sports", "environment"):
            self.assertIn(term, joined)

    # ── refresh tests ─────────────────────────────────────────────────────

    def test_refresh_publishes_trusted_docs_idempotently_and_retires_old(self):
        queries = []
        self._mock_web(query_count=queries)
        result = catalog_news.refresh_current_affairs(today="2026-12-31")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["date"], "2026-12-31")
        self.assertEqual(result["fetched"], 2)
        self.assertGreaterEqual(len(queries), 6)
        with history_db._raw_connect("public") as conn:
            docs = conn.execute(
                "SELECT * FROM catalog.source_docs WHERE topic_id = %s AND active ORDER BY id", (self.topic_id,),
            ).fetchall()
            docs = [dict(d) for d in docs]
        self.assertEqual(len(docs), 2)
        urls = {d["source_url"] for d in docs}
        self.assertIn("https://www.thehindu.com/news/national/article123456.ece", urls)
        self.assertIn("https://pib.gov.in/PressReleasePage.aspx?PRID=12345", urls)
        for doc in docs:
            self.assertEqual(doc["metadata"]["kind"], catalog_news.SOURCE_KIND)
            self.assertEqual(doc["metadata"]["date"], "2026-12-31")
            self.assertIn("Public news", doc["license"])
            self.assertTrue(doc["text"])
            self.assertTrue(doc["checksum"])
        # Re-running the same day is idempotent (no duplicate source docs).
        result2 = catalog_news.refresh_current_affairs(today="2026-12-31")
        self.assertTrue(result2["ok"])
        with history_db._raw_connect("public") as conn:
            n = conn.execute(
                "SELECT count(*) AS c FROM catalog.source_docs WHERE topic_id = %s AND active", (self.topic_id,),
            ).fetchone()["c"]
        self.assertEqual(int(n), 2)
        # Add an old-day source + approved item; next day's refresh stops writing
        # from the old doc but keeps the item in the current-affairs archive.
        old_text = "An older current affairs note about an earlier cabinet decision and its implementation."
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                old_doc = conn.execute(
                    "INSERT INTO catalog.source_docs (slug, topic_id, title, text, source_label, source_url, "
                    "license, checksum, active, metadata) VALUES (%s, %s, 'Old note', %s, 'old', "
                    "'https://www.thehindu.com/news/national/article-old.ece', 'test', %s, TRUE, %s) RETURNING id",
                    (
                        "ca-" + self.slug + "-old", self.topic_id, old_text,
                        catalog_seed.source_checksum(old_text),
                        json.dumps({"kind": catalog_news.SOURCE_KIND, "date": "2026-12-30"}),
                    ),
                ).fetchone()
                old_id = int(old_doc["id"])
                item_row = conn.execute(
                    "INSERT INTO catalog.items (fingerprint, topic_id, stem, options, answer, "
                    "explanation, source_ref, status) VALUES (%s, %s, 'Old news question?', %s, '1'::jsonb, %s, %s, 'approved') "
                    "RETURNING id",
                    (
                        "qa-old-" + uuid.uuid4().hex, self.topic_id,
                        json.dumps(["A", "B", "C", "D"]), json.dumps({"core": "old"}),
                        json.dumps({"source_doc_id": old_id}),
                    ),
                ).fetchone()
                old_item_id = int(item_row["id"])
        result3 = catalog_news.refresh_current_affairs(today="2027-01-01")
        self.assertTrue(result3["ok"], result3)
        self.assertGreaterEqual(int(result3["old_docs_deactivated"]), 1)
        self.assertEqual(int(result3["retired_items"]), 0)
        self.assertEqual(int(result3["archived_items"]), 1)
        with history_db._raw_connect("public") as conn:
            old_row = conn.execute(
                "SELECT active FROM catalog.source_docs WHERE id = %s", (old_id,),
            ).fetchone()
            old_item = conn.execute(
                "SELECT status FROM catalog.items WHERE id = %s", (old_item_id,),
            ).fetchone()
            active_dates = {
                r["metadata"].get("date")
                for r in conn.execute(
                    "SELECT metadata FROM catalog.source_docs WHERE topic_id = %s AND active", (self.topic_id,),
                ).fetchall()
            }
        self.assertFalse(old_row["active"])
        self.assertEqual(old_item["status"], "approved")
        self.assertEqual(active_dates, {"2027-01-01"})

    def test_refresh_rejects_untrusted_and_stale_pages_and_raises_retryable(self):
        self._mock_web(articles=[
            ("https://randomblog123.blogspot.com/2026/12/news.html", "Blog post", ARTICLE_TEXT),
            ("https://www.thehindu.com/news/national/article-old.ece", "Old news", ARTICLE_TEXT),
        ])
        # The untrusted URL is filtered at search; the trusted page is stale.
        import web_research

        orig_fetch = web_research.fetch_url

        def stale_fetch(url, *args, **kwargs):
            res = orig_fetch(url, *args, **kwargs)
            res["published"] = "2020-01-01"
            return res

        with mock.patch.object(web_research, "fetch_url", side_effect=stale_fetch):
            with self.assertRaises(catalog_news.NewsRefreshError):
                catalog_news.refresh_current_affairs(today="2026-12-31")
        with history_db._raw_connect("public") as conn:
            n = conn.execute(
                "SELECT count(*) AS c FROM catalog.source_docs WHERE topic_id = %s", (self.topic_id,),
            ).fetchone()["c"]
        self.assertEqual(int(n), 0)

    def test_search_failure_raises_retryable_error(self):
        import web_research

        with mock.patch.object(catalog_news, "feed_candidates", return_value=[]), \
             mock.patch.object(web_research, "search_web", side_effect=RuntimeError("search down")):
            with self.assertRaises(catalog_news.NewsRefreshError):
                catalog_news.refresh_current_affairs(today="2026-12-31")

    def test_rss_feeds_supply_fresh_trusted_english_candidates(self):
        feed_xml = (
            '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
            '<title>Test feed</title>'
            '<item><title>Cabinet approves new solar scheme</title>'
            '<link>https://www.thehindu.com/news/national/article-new.ece?utm_source=rss</link>'
            '<pubDate>Thu, 31 Dec 2026 08:00:00 +0530</pubDate>'
            '<description>Cabinet approved a solar scheme.</description></item>'
            '<item><title>Old news item</title>'
            '<link>https://www.thehindu.com/news/national/article-old.ece</link>'
            '<pubDate>Mon, 01 Jan 2024 08:00:00 +0530</pubDate></item>'
            '<item><title>Current affairs quiz answers</title>'
            '<link>https://www.thehindu.com/news/national/quiz/article-quiz.ece</link>'
            '<pubDate>Thu, 31 Dec 2026 08:00:00 +0530</pubDate></item>'
            '<item><title>Untrusted blog item</title>'
            '<link>https://randomblog123.blogspot.com/2026/12/post.html</link>'
            '<pubDate>Thu, 31 Dec 2026 08:00:00 +0530</pubDate></item>'
            '<item><title>PIB English press release on scheme</title>'
            '<link>https://pib.gov.in/PressReleasePage.aspx?PRID=999</link>'
            '<pubDate>Thu, 31 Dec 2026 09:00:00 +0530</pubDate></item>'
            '</channel></rss>'
        )
        import feed_fetch

        errors = []
        with mock.patch.object(catalog_news, "NEWS_FEEDS", (("https://www.thehindu.com/news/national/feeder/default.rss", "national"),)), \
             mock.patch.object(feed_fetch, "fetch_feed_text", return_value={"ok": True, "text": feed_xml}):
            import datetime

            candidates = catalog_news.feed_candidates(datetime.date(2026, 12, 31), errors=errors)
        urls = [c["url"] for c in candidates]
        self.assertIn("https://www.thehindu.com/news/national/article-new.ece", urls)
        self.assertIn("https://pib.gov.in/PressReleasePage.aspx?PRID=999", urls)
        self.assertEqual(len(urls), 2, candidates)
        self.assertEqual(errors, [])

    def test_refresh_prefers_rss_and_skips_web_search_when_enough_feeds(self):
        import web_research

        candidates = [
            {"url": "https://www.thehindu.com/news/national/article123456.ece",
             "title": "Cabinet approves renewable energy scheme", "snippet": "", "source": "rss",
             "query": "rss:national", "rank": 0},
        ]
        pages = {
            "https://www.thehindu.com/news/national/article123456.ece": {
                "ok": True, "url": "https://www.thehindu.com/news/national/article123456.ece",
                "final_url": "https://www.thehindu.com/news/national/article123456.ece",
                "title": "Cabinet approves renewable energy scheme", "site": "thehindu.com",
                "published": "2026-12-31", "format": "html", "text": ARTICLE_TEXT, "chars": len(ARTICLE_TEXT),
            }
        }
        os.environ["ZIVO_CATALOG_NEWS_MAX_DOCS"] = "1"
        with mock.patch.object(catalog_news, "feed_candidates", return_value=candidates), \
             mock.patch.object(web_research, "fetch_url", side_effect=lambda url, *a, **k: pages.get(url, {"ok": False, "error": "missing"})), \
             mock.patch.object(web_research, "search_web") as search:
            result = catalog_news.refresh_current_affairs(today="2026-12-31")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["candidate_sources"], ["rss"])
        self.assertEqual(result["fetched"], 1)
        self.assertEqual(search.call_count, 0)

    def test_refresh_docs_flow_into_grounded_refill_with_as_of_date(self):
        self._mock_web(articles=[
            ("https://www.thehindu.com/news/national/article123456.ece", "Cabinet approves renewable energy scheme", ARTICLE_TEXT),
        ])
        result = catalog_news.refresh_current_affairs(today="2026-12-31")
        self.assertTrue(result["ok"], result)
        task = catalog_ops.enqueue_task(
            kind="refill",
            target={"scope": {"kind": "topic", "topic_id": self.topic_id}, "topic_id": self.topic_id, "requested": 1},
            priority=90,
            dedupe_key="refill:topic:%d" % self.topic_id,
        )
        task_id = int(task["id"])
        try:
            with mock.patch.object(tutor_harness, "pi_mcq_available", return_value=True), \
                 mock.patch.object(tutor_harness, "run_mcq_chunk", return_value=_reply()) as call:
                out = catalog_supply.handle_refill_task({"task_id": task_id})
            self.assertEqual(call.call_count, 1)
            self.assertEqual(int(out.get("saved") or 0), 1, out)
            with history_db._raw_connect("public") as conn:
                item = conn.execute(
                    "SELECT * FROM catalog.items WHERE topic_id = %s ORDER BY id DESC LIMIT 1", (self.topic_id,),
                ).fetchone()
                item = dict(item)
            self.assertEqual(item["status"], "approved")
            self.assertEqual(str(item["as_of_date"]), "2026-12-31")
            with history_db._raw_connect("public") as conn:
                doc_id = int(conn.execute(
                    "SELECT id FROM catalog.source_docs WHERE topic_id = %s LIMIT 1", (self.topic_id,),
                ).fetchone()["id"])
            self.assertEqual(int(item["source_ref"]["source_doc_id"]), doc_id)
            self.assertTrue(item["source_ref"]["source_url"].startswith("https://www.thehindu.com/"))
            self.assertIn("500 megawatts", item["source_ref"]["quote"])
        finally:
            with history_db._raw_connect("public") as conn:
                with conn.transaction():
                    conn.execute("DELETE FROM catalog.agent_tasks WHERE id = %s", (task_id,))
                    conn.execute("DELETE FROM catalog.items WHERE topic_id = %s", (self.topic_id,))

    def test_current_affairs_coverage_refill_links_points_and_as_of_date(self):
        import re

        os.environ["ZIVO_CATALOG_COVERAGE"] = "1"
        os.environ["ZIVO_CATALOG_REFILL_BATCH"] = "12"
        os.environ["ZIVO_CATALOG_NEWS_TODAY"] = "2026-12-31"
        self._mock_web(articles=[
            ("https://www.thehindu.com/news/national/article123456.ece", "Cabinet approves renewable energy scheme", ARTICLE_TEXT),
        ])
        result = catalog_news.refresh_current_affairs(today="2026-12-31")
        self.assertTrue(result["ok"], result)

        def coverage_reply(prompt, **kwargs):
            items = []
            for match in re.finditer(
                r"point_id=(\S+) \| format=(\S+) \| cognitive=(\S+) \| difficulty=(\S+) \| TEXT: (.+)",
                prompt,
            ):
                pid, _fmt, cog, diff, text = match.groups()
                text = text.strip()
                words = text.split()
                avg = max(4, len(text) // max(1, len(words)))
                filler_x = " ".join("fx%02d%s" % (i, "x" * max(0, avg - 4)) for i in range(len(words) + 1))
                filler_y = " ".join("fy%02d%s" % (i, "y" * max(0, avg - 4)) for i in range(len(words) + 1))
                filler_z = " ".join("fz%02d%s" % (i, "z" * max(0, avg - 4)) for i in range(len(words) + 1))
                options = [
                    text,
                    "A different unsupported claim about %s." % filler_x,
                    "Another unrelated claim about %s." % filler_y,
                    "A made-up detail about %s." % filler_z,
                ]
                items.append({
                    "point_id": pid,
                    "question": "Which option restates this fact: %s" % text,
                    "options": options,
                    "answer": 0,
                    "explanation": (
                        "The claim that %s is correct because it restates the stated fact. A different "
                        "unsupported claim is incorrect. An unrelated claim is incorrect. A made-up "
                        "detail is incorrect." % text.rstrip(".")
                    ),
                    "topic": "Daily Current Affairs",
                    "difficulty": diff,
                    "question_format": "single_best",
                    "cognitive_level": cog,
                    "source_quote": text,
                    "passage": (
                        "The Union Cabinet approved a renewable energy scheme that adds 500 megawatts of solar "
                        "capacity across three states. The plan supports rooftop solar and includes battery storage "
                        "and grid modernisation measures. Officials expect the scheme to reduce carbon emissions and "
                        "create local jobs."
    ),
                })
            return {"text": json.dumps({"concepts": [{"id": "c1", "label": "news"}], "items": items}),
                    "usage": {"input_tokens": 100, "output_tokens": 60, "cost": {"total": 0.0}}}

        task = catalog_ops.enqueue_task(
            kind="refill",
            target={"scope": {"kind": "topic", "topic_id": self.topic_id}, "topic_id": self.topic_id, "requested": 12},
            priority=90,
            dedupe_key="refill:topic:%d" % self.topic_id,
        )
        task_id = int(task["id"])
        try:
            with mock.patch.object(tutor_harness, "pi_mcq_available", return_value=True), \
                 mock.patch.object(tutor_harness, "run_mcq_chunk", side_effect=coverage_reply) as call:
                out = catalog_supply.handle_refill_task({"task_id": task_id})
            self.assertEqual(call.call_count, 1)
            self.assertGreaterEqual(int(out.get("saved") or 0), 8, out)
            self.assertEqual(out.get("coverage_covered_after"), out.get("coverage_total"))
            self.assertTrue(out.get("coverage_complete"), out)
            with history_db._raw_connect("public") as conn:
                items = conn.execute(
                    "SELECT id, as_of_date FROM catalog.items WHERE topic_id = %s", (self.topic_id,),
                ).fetchall()
                links = conn.execute(
                    "SELECT count(*)::int AS c FROM catalog.item_points ip "
                    "JOIN catalog.items i ON i.id = ip.item_id WHERE i.topic_id = %s", (self.topic_id,),
                ).fetchone()["c"]
            self.assertEqual(len(items), int(out.get("saved")))
            self.assertTrue(all(str(row["as_of_date"]) == "2026-12-31" for row in items))
            self.assertEqual(int(links), len(items))
        finally:
            with history_db._raw_connect("public") as conn:
                with conn.transaction():
                    conn.execute("DELETE FROM catalog.agent_tasks WHERE id = %s", (task_id,))
                    conn.execute("DELETE FROM catalog.items WHERE topic_id = %s", (self.topic_id,))
                    conn.execute("DELETE FROM catalog.source_points WHERE topic_id = %s", (self.topic_id,))

    # ── planner and task handler tests ────────────────────────────────────

    def test_planner_enqueues_one_task_per_day_and_respects_failure_cooldown(self):
        date_iso = "2099-05-05"
        os.environ["ZIVO_CATALOG_NEWS_TODAY"] = date_iso
        os.environ["ZIVO_CATALOG_NEWS_RETRY_COOLDOWN_SEC"] = "1800"
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                first = catalog_news.plan_news_refresh(conn)
                second = catalog_news.plan_news_refresh(conn)
        self.assertEqual(int(first["created"]), 1, first)
        self.assertEqual(int(second["created"]), 0, second)
        with history_db._raw_connect("public") as conn:
            row = conn.execute(
                "SELECT id, status FROM catalog.agent_tasks WHERE kind = %s AND dedupe_key = %s",
                (catalog_news.KIND_REFRESH, "news-refresh:%s" % date_iso),
            ).fetchone()
            task_id = int(row["id"])
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'failed', updated_at = now() WHERE id = %s",
                    (task_id,),
                )
                during_cooldown = catalog_news.plan_news_refresh(conn)
                conn.execute(
                    "UPDATE catalog.agent_tasks SET updated_at = now() - interval '1 hour' WHERE id = %s",
                    (task_id,),
                )
                after_cooldown = catalog_news.plan_news_refresh(conn)
        self.assertEqual(int(during_cooldown["created"]), 0, during_cooldown)
        self.assertEqual(int(after_cooldown["created"]), 1, after_cooldown)

    def test_news_task_handler_skips_reentry_and_retries_then_fails(self):
        date_iso = "2099-06-06"
        os.environ["ZIVO_CATALOG_NEWS_TODAY"] = date_iso
        task = catalog_ops.enqueue_task(
            kind=catalog_news.KIND_REFRESH,
            target={"date": date_iso},
            priority=60,
            dedupe_key="news-refresh:%s" % date_iso,
        )
        task_id = int(task["id"])
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'running', attempts = 1, updated_at = now() WHERE id = %s",
                    (task_id,),
                )
        with mock.patch.object(catalog_news, "refresh_current_affairs") as refresh:
            skipped = catalog_news.handle_news_refresh_task({"task_id": task_id})
        self.assertTrue(skipped.get("skipped"))
        self.assertTrue(skipped.get("already_running"))
        self.assertEqual(refresh.call_count, 0)
        with history_db._raw_connect("public") as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE catalog.agent_tasks SET status = 'queued', attempts = 0, max_attempts = 2, "
                    "updated_at = now() WHERE id = %s",
                    (task_id,),
                )
        with mock.patch.object(catalog_news, "refresh_current_affairs",
                               side_effect=catalog_news.NewsRefreshError("web down")):
            with self.assertRaises(catalog_news.NewsRefreshError):
                catalog_news.handle_news_refresh_task({"task_id": task_id})
            with history_db._raw_connect("public") as conn:
                row = dict(conn.execute(
                    "SELECT status, attempts, last_error, available_at > now() AS delayed "
                    "FROM catalog.agent_tasks WHERE id = %s", (task_id,),
                ).fetchone())
            self.assertEqual(row["status"], "queued")
            self.assertEqual(int(row["attempts"]), 1)
            self.assertIn("web down", row["last_error"])
            self.assertTrue(row["delayed"])
            with self.assertRaises(catalog_news.NewsRefreshError):
                catalog_news.handle_news_refresh_task({"task_id": task_id})
        with history_db._raw_connect("public") as conn:
            row = dict(conn.execute(
                "SELECT status, attempts, result FROM catalog.agent_tasks WHERE id = %s", (task_id,),
            ).fetchone())
        self.assertEqual(row["status"], "failed")
        self.assertEqual(int(row["attempts"]), 2)
        self.assertEqual((row["result"] or {}).get("error_code"), "news_refresh_failed")


if __name__ == "__main__":
    unittest.main()
