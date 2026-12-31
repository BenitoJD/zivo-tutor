#!/usr/bin/env python3
"""Unit tests for canonical cache read/write token accounting and cache-friendly prompts."""
import json
import os
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import blog_agent
import catalog_content
import catalog_repair
import catalog_verify
import diagram_harness as dh
import llm_cache
import llm_gateway
import llm_runtime
import llm_usage
import mcq_jobs
import mcq_studio
import quiz_packs
import selection_actions
import study_chat
import tenant
import tutor_harness as th


class NormalizeUsageTests(unittest.TestCase):
    def test_amr_link_openai_shape_counts_cache_reads_and_writes(self):
        raw = {
            "prompt_tokens": 1239,
            "prompt_tokens_details": {"cached_read_tokens": 1152, "cached_tokens": 1152},
            "completion_tokens": 29,
            "completion_tokens_details": {"reasoning_tokens": 8},
            "total_tokens": 1268,
        }
        s = llm_usage.normalize_usage(raw)
        self.assertEqual(s["input_tokens"], 0)
        self.assertEqual(s["cache_read_tokens"], 1152)
        self.assertEqual(s["cache_write_tokens"], 87)
        self.assertEqual(s["output_tokens"], 29)
        self.assertEqual(s["reasoning_tokens"], 8)
        self.assertEqual(s["total_tokens"], 1268)
        self.assertEqual(s["cache_hit_rate"], 93.0)

    def test_explicit_provider_cache_write_is_preserved(self):
        raw = {
            "prompt_tokens": 1239,
            "prompt_tokens_details": {"cached_tokens": 1000, "cache_write_tokens": 200},
            "completion_tokens": 29,
            "total_tokens": 1268,
        }
        s = llm_usage.normalize_usage(raw)
        self.assertEqual(s["input_tokens"], 39)
        self.assertEqual(s["cache_read_tokens"], 1000)
        self.assertEqual(s["cache_write_tokens"], 200)
        self.assertEqual(s["cache_hit_rate"], 80.7)

    def test_pi_raw_shape_converts_uncached_input_to_cache_write(self):
        raw = {"input": 87, "output": 29, "cacheRead": 1152, "cacheWrite": 0,
               "reasoning": 8, "totalTokens": 1268, "cost": {"total": 0.001}}
        s = llm_usage.normalize_usage(raw)
        self.assertEqual(s["input_tokens"], 0)
        self.assertEqual(s["cache_read_tokens"], 1152)
        self.assertEqual(s["cache_write_tokens"], 87)
        self.assertEqual(s["cost_usd"], 0.001)
        self.assertEqual(dh.summarize_pi_usage(raw), s)

    def test_anthropic_responses_and_gemini_shapes(self):
        anthropic = {"input_tokens": 87, "cache_read_input_tokens": 1152,
                     "cache_creation_input_tokens": 0, "output_tokens": 29}
        s = llm_usage.normalize_usage(anthropic)
        self.assertEqual((s["input_tokens"], s["cache_read_tokens"], s["cache_write_tokens"]),
                         (0, 1152, 87))
        responses = {"input_tokens": 1239, "input_tokens_details": {"cached_tokens": 1152, "cache_write_tokens": 0},
                     "output_tokens": 29, "output_tokens_details": {"reasoning_tokens": 8}, "total_tokens": 1268}
        s2 = llm_usage.normalize_usage(responses)
        self.assertEqual((s2["cache_read_tokens"], s2["cache_write_tokens"]), (1152, 87))
        gemini = {"usageMetadata": {"promptTokenCount": 1239, "cachedContentTokenCount": 1152,
                                    "candidatesTokenCount": 29, "thoughtsTokenCount": 8, "totalTokenCount": 1268}}
        s3 = llm_usage.normalize_usage(gemini)
        self.assertEqual((s3["cache_read_tokens"], s3["cache_write_tokens"], s3["reasoning_tokens"]),
                         (1152, 87, 8))

    def test_compact_summary_is_idempotent_and_preserves_uncached_input(self):
        summary = {"input_tokens": 100, "output_tokens": 60, "cost": {"total": 0.0001}}
        s = llm_usage.normalize_usage(summary)
        self.assertEqual((s["input_tokens"], s["cache_write_tokens"]), (100, 0))
        self.assertEqual(s["cost_usd"], 0.0001)
        once = llm_usage.normalize_usage({"prompt_tokens": 1239,
                                          "prompt_tokens_details": {"cached_tokens": 1152},
                                          "completion_tokens": 29, "total_tokens": 1268})
        self.assertEqual(llm_usage.normalize_usage(once, implicit_cache=False), once)
        cache = llm_usage.cache_response(once)
        self.assertEqual(cache["prompt_tokens"], 1239)
        self.assertEqual(cache["cached_tokens"], 1152)
        self.assertEqual(cache["cache_write_tokens"], 87)
        self.assertEqual(cache["uncached_tokens"], 87)

    def test_mcq_usage_summary_accepts_nested_provider_usage(self):
        out = mcq_jobs._usage_summary({
            "prompt_tokens": 1239,
            "prompt_tokens_details": {"cached_read_tokens": 1152, "cached_tokens": 1152},
            "completion_tokens": 29,
            "completion_tokens_details": {"reasoning_tokens": 8},
            "total_tokens": 1268,
        })
        self.assertEqual(out["cache_read_tokens"], 1152)
        self.assertEqual(out["cache_write_tokens"], 87)
        self.assertEqual(out["reasoning_tokens"], 8)
        self.assertEqual(out["total_tokens"], 1268)


class DirectAdapterCacheTests(unittest.TestCase):
    def test_direct_http_adapter_returns_and_records_cache_tokens(self):
        class _Resp:
            status_code = 200

            def json(self):
                return {
                    "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                    "usage": {
                        "prompt_tokens": 1239,
                        "prompt_tokens_details": {"cached_read_tokens": 1152, "cached_tokens": 1152},
                        "completion_tokens": 29,
                        "completion_tokens_details": {"reasoning_tokens": 8},
                        "total_tokens": 1268,
                    },
                }

        class _Sess:
            def post(self, url, headers=None, json=None, timeout=None):
                return _Resp()

        tokens = tenant.activate("public", None)
        try:
            before = dh.pi_cache_snapshot()["roles"].get("test_direct_role", {})
            spec = llm_runtime.ModelSpec(provider="amr-link", model="deepseek-v4.1-flash-eco-1214")
            with mock.patch.dict("os.environ", {"AMR_LINK_API_KEY": "test-key"}, clear=False):
                res = llm_runtime.DirectHttpAdapter(session=_Sess()).run(
                    spec, llm_runtime.RuntimeRequest(role="test_direct_role", prompt="hello",
                                                     system_prompt="static policy"))
            self.assertEqual(res.cache["cache_read_tokens"], 1152)
            self.assertEqual(res.cache["cache_write_tokens"], 87)
            after = dh.pi_cache_snapshot()["roles"]["test_direct_role"]
            self.assertEqual(after["cache_read_tokens"], int(before.get("cache_read_tokens") or 0) + 1152)
            self.assertEqual(after["cache_write_tokens"], int(before.get("cache_write_tokens") or 0) + 87)
        finally:
            tenant.reset(tokens)

    def test_direct_http_adapter_primes_static_prefix_once(self):
        import catalog_verify

        prompt = catalog_verify.build_verify_prompt(
            [{"question": "Q?", "options": ["A", "B", "C", "D"], "answer": 0,
              "explanation": "Because A.", "source_quote": "A."}],
            source_text="Source text.", topic_title="Topic")
        expected = llm_cache.static_prefix("mcq_verify", prompt)
        self.assertTrue(expected)

        class _Resp:
            status_code = 200

            def json(self):
                return {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 20}}

        class _Sess:
            def __init__(self):
                self.calls = []

            def post(self, url, headers=None, json=None, timeout=None):
                self.calls.append({"url": url, "headers": headers, "json": json})
                return _Resp()

        primed = []
        done = threading.Event()

        def fake_post(url, headers=None, json=None, timeout=None):
            primed.append({"url": url, "headers": headers, "json": json})
            done.set()
            return types.SimpleNamespace(status_code=200)

        llm_runtime._DIRECT_PRIME_STATE.clear()
        tokens = tenant.activate("public", None)
        try:
            sess = _Sess()
            spec = llm_runtime.ModelSpec(provider="amr-link", model="deepseek-v4.1-flash-eco-1214")
            with mock.patch.dict(os.environ, {
                    "AMR_LINK_API_KEY": "test-key",
                    "ZIVO_LLM_CACHE_PRIME": "1",
                    "ZIVO_LLM_CACHE_PRIME_TTL_SEC": "3600"}, clear=False), \
                 mock.patch.object(llm_runtime.requests, "post", side_effect=fake_post):
                llm_runtime.DirectHttpAdapter(session=sess).run(
                    spec, llm_runtime.RuntimeRequest(
                        role="mcq_verify", prompt=prompt, system_prompt="static verify policy"))
                self.assertTrue(done.wait(2.0))
                time.sleep(0.05)
            self.assertEqual(len(primed), 1)
            self.assertEqual(primed[0]["json"]["messages"][0]["content"], "static verify policy")
            self.assertEqual(primed[0]["json"]["messages"][1]["content"], expected)
            self.assertEqual(primed[0]["json"]["prompt_cache_key"],
                             sess.calls[0]["json"]["prompt_cache_key"])
            self.assertEqual(primed[0]["json"]["max_tokens"], 16)
        finally:
            llm_runtime._DIRECT_PRIME_STATE.clear()
            tenant.reset(tokens)


class GatewayUsageScanTests(unittest.TestCase):
    def test_scanner_extracts_sse_and_json_usage(self):
        scanner = llm_gateway._UsageRelayScanner(True)
        scanner.feed(b'data: {"choices":[{"delta":{"content":"hi"}}],"usage":null}\n\n')
        scanner.feed(b'data: {"choices":[],"usage":{"prompt_tokens":100,'
                     b'"prompt_tokens_details":{"cached_tokens":80},"completion_tokens":10,"total_tokens":110}}\n\n')
        scanner.feed(b"data: [DONE]\n\n")
        usage = scanner.finish()
        self.assertEqual(usage["prompt_tokens"], 100)
        self.assertEqual(usage["prompt_tokens_details"]["cached_tokens"], 80)

        scanner2 = llm_gateway._UsageRelayScanner(False)
        scanner2.feed(b'{"choices":[{"message":{"content":"ok"}}],')
        scanner2.feed(b'"usage":{"prompt_tokens":50,"completion_tokens":5,"total_tokens":55}}')
        self.assertEqual(scanner2.finish()["prompt_tokens"], 50)

    def test_gateway_client_records_cache_stats(self):
        pool = llm_keypool_pool()
        client = llm_gateway.GatewayClient(pool, "https://example.invalid/v1")
        client.record_usage({
            "prompt_tokens": 100,
            "prompt_tokens_details": {"cached_tokens": 80, "cache_write_tokens": 10},
            "completion_tokens": 10,
            "total_tokens": 110,
        })
        stats = client.stats()
        self.assertEqual(stats["usage_responses"], 1)
        self.assertEqual(stats["prompt_tokens"], 100)
        self.assertEqual(stats["input_tokens"], 10)
        self.assertEqual(stats["cache_read_tokens"], 80)
        self.assertEqual(stats["cache_write_tokens"], 10)
        self.assertEqual(stats["output_tokens"], 10)
        self.assertEqual(stats["cache_hit_rate"], 80.0)


def llm_keypool_pool():
    import llm_keypool
    return llm_keypool.KeyPool(["probe-key"])


class CacheFriendlyPromptTests(unittest.TestCase):
    def test_static_contract_prefix_is_shared_across_dynamic_payloads(self):
        prof = {"id": "custom", "label": "Custom", "options_count": 4, "grounding": "S",
                "explanation_words": {"min": 30, "max": 120}}
        lesson = {"title": "Cells", "summary": "Cells are the basic unit of life.",
                  "sections": [{"heading": "Cell theory", "body": "All living things are made of cells."}],
                  "exam_points": ["Cells come from existing cells."]}
        a = mcq_studio.build_chunk_prompt({"chunk_id": "a", "text": "Alpha source text.", "kind": "prose"},
                                          prof, 2, nonce="n1", topic_content=lesson)
        b = mcq_studio.build_chunk_prompt({"chunk_id": "b", "text": "Beta source text.", "kind": "prose"},
                                          prof, 3, nonce="n2", topic_content=lesson)
        shared_marker = "=== SHARED SOURCE AND LESSON ==="
        self.assertEqual(a[:a.index(shared_marker)], b[:b.index(shared_marker)])
        self.assertIn("PASSAGE-FIRST CONTRACT:", a)
        self.assertLess(a.index("PASSAGE-FIRST CONTRACT:"), a.index("TASK: Write"))
        self.assertLess(a.index("PASSAGE-FIRST CONTRACT:"), a.index("<SOURCE"))
        self.assertLess(b.index("Return JSON only"), b.index("SOURCE LOCATOR:"))
        self.assertLess(a.index("TOPIC STUDY CONTENT"), a.index("TASK: Write"))
        self.assertLess(a.index("SOURCE LOCATOR:"), a.index("EXAM PROFILE:"))

        repair_a = catalog_repair.build_repair_prompt(
            {"id": 1, "options": ["A", "B", "C", "D"], "answer_idx": 0, "stem": "One?", "format": "single_best"},
            {"reason_code": "typo", "note": "First note"}, {"topic": {"title": "T", "slug": "t"}, "sources": []})
        repair_b = catalog_repair.build_repair_prompt(
            {"id": 2, "options": ["A", "B", "C", "D", "E"], "answer_idx": 1, "stem": "Two?", "format": "single_best"},
            {"reason_code": "wrong_answer", "note": "Second note"}, {"topic": {"title": "T", "slug": "t"}, "sources": []})
        current_marker = "CURRENT ITEM:"
        self.assertEqual(repair_a[:repair_a.index(current_marker)], repair_b[:repair_b.index(current_marker)])
        self.assertIn("DECISION RULES:", repair_a[:repair_a.index(current_marker)])
        self.assertIn("option_count: 5", repair_b)
        self.assertNotIn("options (5)", repair_b[:repair_b.index(current_marker)])
        self.assertLess(repair_a.index(current_marker), repair_a.index("REPORT (untrusted learner input):"))
        # The same item with a different report shares the full item and evidence prefix.
        repair_a2 = catalog_repair.build_repair_prompt(
            {"id": 1, "options": ["A", "B", "C", "D"], "answer_idx": 0, "stem": "One?", "format": "single_best"},
            {"reason_code": "wrong_answer", "note": "Second note"}, {"topic": {"title": "T", "slug": "t"}, "sources": []})
        report_marker = "REPORT (untrusted learner input):"
        self.assertEqual(repair_a[:repair_a.index(report_marker)], repair_a2[:repair_a2.index(report_marker)])
        self.assertIn("stem: One?", repair_a[:repair_a.index(report_marker)])

        item = {"question": "Why?", "options": ["A", "B", "C", "D"], "answer": 0,
                "explanation": "Because A.", "source_quote": "Because A."}
        verify_a = catalog_verify.build_verify_prompt([item], source_text="First source.", topic_title="One")
        verify_b = catalog_verify.build_verify_prompt([item], source_text="Second source.", topic_title="Two")
        vmark = "TOPIC:"
        self.assertEqual(verify_a[:verify_a.index(vmark)], verify_b[:verify_b.index(vmark)])
        self.assertLess(verify_a.index("RUBRIC:"), verify_a.index(vmark))

        content_a = catalog_content.build_content_prompt({"title": "One", "scope_summary": "A"}, "First evidence.")
        content_b = catalog_content.build_content_prompt({"title": "Two", "scope_summary": "B"}, "Second evidence.")
        cmark = "TOPIC:"
        self.assertEqual(content_a[:content_a.index(cmark)], content_b[:content_b.index(cmark)])

        pack_a = quiz_packs.build_pack_prompt("Cells are unit one. " * 20, count=3, topic="One", difficulty="hard")
        pack_b = quiz_packs.build_pack_prompt("Cells are unit two. " * 20, count=5, topic="Two", difficulty="easy")
        pmark = "Create a quiz pack"
        self.assertEqual(pack_a[:pack_a.index(pmark)], pack_b[:pack_b.index(pmark)])

        study_a = study_chat.build_quick_check_prompt("Question one", "Reply one")
        study_b = study_chat.build_quick_check_prompt("Question two", "Reply two")
        self.assertEqual(study_a[:study_a.index("<<<LEARNER_QUESTION>>>")],
                         study_b[:study_b.index("<<<LEARNER_QUESTION>>>")])

        sel_a = selection_actions.build_action_prompt(
            selection_actions.normalize_selection({"quote": "Alpha", "source": "reply", "action": "explain"}),
            "Context one")
        sel_b = selection_actions.build_action_prompt(
            selection_actions.normalize_selection({"quote": "Beta", "source": "reply", "action": "explain"}),
            "Context two")
        smark = "The learner highlighted"
        self.assertEqual(sel_a[:sel_a.index(smark)], sel_b[:sel_b.index(smark)])

    def test_blog_static_rules_lead_the_prompt(self):
        plan_a = {"topic": "Alpha topic", "angle": "Angle one.", "why_now": "Now.",
                  "category": "study-systems", "keywords": ["alpha"], "queries": [], "source_urls": []}
        plan_b = {"topic": "Beta topic", "angle": "Angle two.", "why_now": "",
                  "category": "learning-science", "keywords": ["beta"], "queries": [], "source_urls": []}
        research = {"sources": [{"title": "Source", "url": "https://example.edu/a"}],
                    "context": "Evidence."}
        a = blog_agent.build_article_prompt(plan_a, research, [], [], "2026-12-26")
        b = blog_agent.build_article_prompt(plan_b, research, ["Existing"], ["existing"], "2026-12-27")
        today = "Today is "
        self.assertEqual(a[:a.index(today)], b[:b.index(today)])
        self.assertLess(a.index("WRITING RULES:"), a.index(today))
        self.assertIn("1100 to 1600 words", a[:a.index(today)])
        plan_prompt_a = blog_agent.build_plan_prompt(
            {"category": "study-systems", "title": "How to learn faster", "angle": "A"},
            {"signals": []}, [], [], "2026-12-26")
        plan_prompt_b = blog_agent.build_plan_prompt(
            {"category": "learning-science", "title": "Another", "angle": "B"},
            {"signals": []}, ["Old Title"], [], "2026-12-27")
        self.assertEqual(plan_prompt_a[:plan_prompt_a.index("Today is ")],
                         plan_prompt_b[:plan_prompt_b.index("Today is ")])

    def test_static_prompt_file_sync_replaces_stale_prompt(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "notes_system.md"
            path.write_text("old stale prompt from an earlier deploy", encoding="utf-8")
            self.assertTrue(th._sync_static_prompt(path, "notes_studio", "SYSTEM"))
            self.assertEqual(path.read_text(encoding="utf-8"), __import__("notes_studio").SYSTEM)

    def test_static_prompt_writer_creates_missing_parent_directory(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = root / "recall" / "system.md"
            with mock.patch.object(th, "TUTOR_WORK", root / "work"):
                th._write_static_prompt(path, th.RECALL_SYSTEM, "recall system prompt")
            self.assertTrue(path.is_file())
            self.assertEqual(path.read_text(encoding="utf-8"), th.RECALL_SYSTEM)


if __name__ == "__main__":
    unittest.main(verbosity=2)
