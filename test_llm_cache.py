#!/usr/bin/env python3
"""Unit tests for prompt-cache identity and AMR Link prompt-cache wiring."""
import json
import os
import re
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import catalog_content
import catalog_repair
import catalog_verify
import diagram_harness as dh
import item_content
import llm_cache
import prep_coach
import llm_models
import tenant
import tutor_harness as th

ROOT = Path(__file__).resolve().parent
PI_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?$")


class CacheSessionIdTests(unittest.TestCase):
    def test_stable_per_tenant_role_provider_model_and_prompt(self):
        tokens = tenant.activate("public", None)
        try:
            a = llm_models.cache_session_id("review", provider="amr-link", model="deepseek-v4.1-flash-eco-1214", system="writing_system.md")
            b = llm_models.cache_session_id("review", provider="amr-link", model="deepseek-v4.1-flash-eco-1214", system="writing_system.md")
            self.assertEqual(a, b)
            self.assertTrue(a.startswith("review_"))
            self.assertRegex(a, PI_SESSION_ID_RE)
            self.assertNotEqual(a, llm_models.cache_session_id("notes", provider="amr-link", model="deepseek-v4.1-flash-eco-1214", system="writing_system.md"))
            self.assertNotEqual(a, llm_models.cache_session_id("review", provider="other-provider", model="deepseek-v4.1-flash-eco-1214", system="writing_system.md"))
            self.assertNotEqual(a, llm_models.cache_session_id("review", provider="amr-link", model="other-model", system="writing_system.md"))
            self.assertNotEqual(a, llm_models.cache_session_id("review", provider="amr-link", model="deepseek-v4.1-flash-eco-1214", system="notes_system.md"))
        finally:
            tenant.reset(tokens)

    def test_tenant_scoping_changes_the_id(self):
        tokens = tenant.activate("public", None)
        try:
            pub = llm_models.cache_session_id("hint", provider="amr-link", model="deepseek-v4.1-flash-eco-1214", system="hint_system.md")
        finally:
            tenant.reset(tokens)
        tokens = tenant.activate("u_0123456789abcdef", None)
        try:
            other = llm_models.cache_session_id("hint", provider="amr-link", model="deepseek-v4.1-flash-eco-1214", system="hint_system.md")
            again = llm_models.cache_session_id("hint", provider="amr-link", model="deepseek-v4.1-flash-eco-1214", system="hint_system.md")
        finally:
            tenant.reset(tokens)
        self.assertEqual(other, again)
        self.assertNotEqual(pub, other)
        self.assertTrue(other.startswith("hint_"))
        self.assertRegex(other, PI_SESSION_ID_RE)

    def test_amr_link_models_config_enables_verified_prompt_cache_key(self):
        data = json.loads((ROOT / "harness" / "agent" / "models.json").read_text(encoding="utf-8"))
        self.assertEqual(set(data["providers"].keys()), {"amr-link"})
        prov = data["providers"]["amr-link"]
        self.assertEqual(prov["baseUrl"], "https://amr-link.open-design.ai/v1")
        self.assertIs(prov["compat"].get("supportsStore"), False)
        self.assertEqual(prov["compat"]["promptCacheKeyMode"], "enabled")
        self.assertTrue(prov["compat"]["supportsLongCacheRetention"])
        self.assertEqual(llm_models.provider_env("amr-link", "k"),
                         {"AMR_LINK_API_KEY": "k", "PI_CACHE_RETENTION": "long"})
        self.assertEqual(prov.get("headers") or {}, {})
        model = next(m for m in prov["models"] if m["id"] == "deepseek-v4.1-flash-eco-1214")
        self.assertTrue(model["reasoning"])


class _FakeStdin:
    def __init__(self):
        self.lines = []
        self.closed = False

    def write(self, data):
        self.lines.append(data.decode("utf-8") if isinstance(data, (bytes, bytearray)) else str(data))

    def flush(self):
        pass

    def close(self):
        self.closed = True


class _FakeProc:
    def __init__(self, events):
        payload = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events).encode("utf-8")
        import io
        self.stdout = io.BytesIO(payload)
        self.stderr = io.BytesIO(b"")
        self.stdin = _FakeStdin()
        self.pid = 4242
        self.returncode = 0

    def wait(self, timeout=None):
        return 0

    def poll(self):
        return 0

    def terminate(self):
        pass

    def kill(self):
        pass


def _ok_events(text="{}"):
    return [
        {"type": "response", "id": "prompt", "command": "prompt", "success": True},
        {"type": "message_start", "message": {"role": "assistant"}},
        {"type": "message_update", "assistantMessageEvent": {"type": "text_start"}},
        {"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": text}},
        {"type": "message_end", "message": {"role": "assistant", "stopReason": "stop",
                                           "content": [{"type": "text", "text": text}], "usage": {}}},
        {"type": "agent_settled", "aborted": False},
    ]


class IsolatedRoleCacheIdTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.work = self.root / "work"
        self.system = self.root / "writing_system.md"
        self.system.write_text("A static writing coach policy that is long enough.", encoding="utf-8")
        self.patches = [
            mock.patch.object(th, "TUTOR_WORK", self.work),
            mock.patch.object(th, "TUTOR_SESSIONS", self.work / "sessions"),
            mock.patch.object(th, "WRITING_SYSTEM_FILE", self.system),
            mock.patch.object(th, "pi_writing_available", return_value=True),
            mock.patch.object(th, "_api_key", return_value="amr-test-key"),
            mock.patch.object(th, "_record_pi_usage"),
            mock.patch.object(th.llm_models, "active_selection", return_value={
                "provider": "amr-link", "model": "deepseek-v4.1-flash-eco-1214"}),
        ]
        for p in self.patches:
            p.start()
        self.tokens = tenant.activate("public", None)

    def tearDown(self):
        tenant.reset(self.tokens)
        for p in reversed(self.patches):
            p.stop()
        self.td.cleanup()

    def test_repeated_isolated_role_runs_reuse_stable_session_identity_and_fresh_dirs(self):
        calls = []

        def fake_popen(cmd, **kw):
            calls.append((list(cmd), dict(kw.get("env") or {})))
            return _FakeProc(_ok_events())

        with mock.patch.dict(os.environ, {"AMR_LINK_API_KEY": "amr-test-key"}), \
             mock.patch.object(th.subprocess, "Popen", side_effect=fake_popen):
            r1 = th.run_writing_review("Review message one.")
            r2 = th.run_writing_review("Review message two.")
        self.assertEqual(r1["text"], "{}")
        self.assertEqual(r2["text"], "{}")
        self.assertEqual(len(calls), 2)
        sid1 = calls[0][0][calls[0][0].index("--session-id") + 1]
        sid2 = calls[1][0][calls[1][0].index("--session-id") + 1]
        self.assertEqual(sid1, sid2)
        self.assertTrue(sid1.startswith("review_"))
        self.assertRegex(sid1, PI_SESSION_ID_RE)
        self.assertEqual(calls[0][1]["PI_CACHE_RETENTION"], "long")
        self.assertEqual(calls[0][1]["AMR_LINK_API_KEY"], "amr-test-key")
        self.assertNotIn("CMD_API_KEY", calls[0][1])
        self.assertNotIn("OPENCODE_API_KEY", calls[0][1])
        dir1 = calls[0][0][calls[0][0].index("--session-dir") + 1]
        dir2 = calls[1][0][calls[1][0].index("--session-dir") + 1]
        self.assertNotEqual(dir1, dir2)
        self.assertFalse(Path(dir1).exists())
        self.assertFalse(Path(dir2).exists())

        tokens2 = tenant.activate("u_0123456789abcdef", None)
        try:
            with mock.patch.dict(os.environ, {"AMR_LINK_API_KEY": "amr-test-key"}), \
                 mock.patch.object(th.subprocess, "Popen", side_effect=fake_popen):
                th.run_writing_review("Review message three.")
        finally:
            tenant.reset(tokens2)
        sid3 = calls[2][0][calls[2][0].index("--session-id") + 1]
        self.assertNotEqual(sid1, sid3)


class CachePreflightPolicyTests(unittest.TestCase):
    def test_full_prompt_preflight_is_opt_in_by_default(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ZIVO_LLM_CACHE_PREFLIGHT", None)
            self.assertFalse(llm_cache.preflight_enabled())
        with mock.patch.dict(os.environ, {"ZIVO_LLM_CACHE_PREFLIGHT": "1"}, clear=False):
            self.assertTrue(llm_cache.preflight_enabled())


class ResponseCacheTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.cache_dir = Path(self.td.name) / "response-cache"

    def tearDown(self):
        self.td.cleanup()

    def test_response_cache_key_is_tenant_and_prompt_sensitive_and_ttl_expires(self):
        env = {
            "ZIVO_LLM_RESPONSE_CACHE": "1",
            "ZIVO_LLM_RESPONSE_CACHE_DIR": str(self.cache_dir),
            "ZIVO_LLM_RESPONSE_CACHE_TTL_SEC": "120",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            key = llm_cache.response_cache_key(
                role="mcq", prompt="Prompt A", system_text="system rules",
                system_file="mcq_studio_system.md", provider="amr-link", model="m",
                thinking="medium", schema="public",
            )
            other_prompt = llm_cache.response_cache_key(
                role="mcq", prompt="Prompt B", system_text="system rules",
                system_file="mcq_studio_system.md", provider="amr-link", model="m",
                thinking="medium", schema="public",
            )
            other_tenant = llm_cache.response_cache_key(
                role="mcq", prompt="Prompt A", system_text="system rules",
                system_file="mcq_studio_system.md", provider="amr-link", model="m",
                thinking="medium", schema="u_other",
            )
            self.assertEqual(len(key), 64)
            self.assertNotEqual(key, other_prompt)
            self.assertNotEqual(key, other_tenant)
            self.assertTrue(llm_cache.put_response_cache(
                key, text='{"items":[]}', stop_reason="stop", schema="public", now=1000.0))
            hit = llm_cache.get_response_cache(key, schema="public", now=1060.0)
            self.assertIsNotNone(hit)
            self.assertEqual(hit["text"], '{"items":[]}')
            self.assertIsNone(llm_cache.get_response_cache(key, schema="public", now=1201.0))
            self.assertIsNone(llm_cache.get_response_cache(key, schema="public", now=1060.0))

    def test_only_catalog_roles_use_response_cache(self):
        self.assertTrue(llm_cache.response_cache_role("mcq"))
        self.assertTrue(llm_cache.response_cache_role("mcq_verify"))
        self.assertTrue(llm_cache.response_cache_role("pyq_research"))
        self.assertFalse(llm_cache.response_cache_role("writing"))
        self.assertFalse(llm_cache.response_cache_role("hints"))
        self.assertFalse(llm_cache.response_cache_role("reading"))

    def test_isolated_pi_turn_reuses_cached_reply_without_starting_pi(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name)
        work = root / "work"
        work.mkdir()
        system = root / "mcq_review_system.md"
        system.write_text("Static review policy long enough for the cache key.", encoding="utf-8")
        calls = []

        def fake_popen(cmd, **kw):
            calls.append(list(cmd))
            return _FakeProc(_ok_events("CACHED_REVIEW"))

        env = {
            "ZIVO_LLM_RESPONSE_CACHE": "1",
            "ZIVO_LLM_RESPONSE_CACHE_DIR": str(root / "response-cache"),
        }
        tokens = tenant.activate("public", None)
        try:
            with mock.patch.dict(os.environ, env, clear=False), \
                 mock.patch.object(th, "TUTOR_WORK", work), \
                 mock.patch.object(th.llm_models, "active_selection", return_value={
                     "provider": "amr-link", "model": "deepseek-v4.1-flash-eco-1214"}), \
                 mock.patch.object(th.subprocess, "Popen", side_effect=fake_popen):
                first = th._run_isolated_pi_turn(
                    system, "Review this exact payload.", "low", prefix="mcqreview",
                    session_prefix="mcqreview", role="mcq_review", label="review",
                    default_thinking="low", require_available=lambda: True,
                    cache_prime=False,
                )
                second = th._run_isolated_pi_turn(
                    system, "Review this exact payload.", "low", prefix="mcqreview",
                    session_prefix="mcqreview", role="mcq_review", label="review",
                    default_thinking="low", require_available=lambda: True,
                    cache_prime=False,
                )
        finally:
            tenant.reset(tokens)
        self.assertEqual(first["text"], "CACHED_REVIEW")
        self.assertEqual(second["text"], "CACHED_REVIEW")
        self.assertTrue(second.get("cached_reply"))
        self.assertEqual(len(calls), 1)
        self.assertEqual(int(second["usage"]["totalTokens"]), 0)


class DiagramCacheIdTests(unittest.TestCase):
    def test_diagram_runs_pass_stable_cache_session_id_and_keep_in_memory_session(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            fake_bin = tmp / "pi"
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            calls = []

            class FakeProc:
                returncode = 0
                pid = 4321
                stdout = None
                stderr = None

                def communicate(self, timeout=None):
                    return ("", "")

            def fake_popen(cmd, **kw):
                calls.append((list(cmd), dict(kw.get("env") or {})))
                return FakeProc()

            tokens = tenant.activate("public", None)
            try:
                with mock.patch.object(dh, "PI_BIN", fake_bin), \
                     mock.patch.object(dh, "AGENT_DIR", tmp / "agent"), \
                     mock.patch.object(dh, "_record_pi_usage"), \
                     mock.patch.object(dh, "_api_key", return_value="amr-test-key"), \
                     mock.patch.object(dh.llm_models, "active_selection", return_value={
                         "provider": "amr-link", "model": "deepseek-v4.1-flash-eco-1214"}), \
                     mock.patch.object(dh.tenant, "safe_child_env", return_value={}), \
                     mock.patch.object(dh.subprocess, "Popen", side_effect=fake_popen):
                    self.assertTrue(dh._run_pi(tmp, timeout=5, style="clean")["ok"])
                    self.assertTrue(dh._run_pi(tmp, timeout=5, style="clean")["ok"])
                    self.assertTrue(dh._run_pi(tmp, timeout=5, style="cartoon")["ok"])
            finally:
                tenant.reset(tokens)
            self.assertEqual(len(calls), 3)
            sid_clean_1 = calls[0][0][calls[0][0].index("--session-id") + 1]
            sid_clean_2 = calls[1][0][calls[1][0].index("--session-id") + 1]
            sid_cartoon = calls[2][0][calls[2][0].index("--session-id") + 1]
            self.assertEqual(sid_clean_1, sid_clean_2)
            self.assertNotEqual(sid_clean_1, sid_cartoon)
            self.assertTrue(sid_clean_1.startswith("zivo_diagram_clean_"))
            self.assertTrue(sid_cartoon.startswith("zivo_diagram_cartoon_"))
            self.assertRegex(sid_clean_1, PI_SESSION_ID_RE)
            self.assertRegex(sid_cartoon, PI_SESSION_ID_RE)
            for idx, expected in ((0, sid_clean_1), (1, sid_clean_2), (2, sid_cartoon)):
                cmd, env = calls[idx]
                self.assertIn("--no-session", cmd)
                self.assertEqual(cmd[cmd.index("--session-id") + 1], expected)
                self.assertEqual(env["AMR_LINK_API_KEY"], "amr-test-key")
                self.assertEqual(env["PI_CACHE_RETENTION"], "long")
                self.assertNotIn("CMD_API_KEY", env)
                self.assertNotIn("OPENCODE_API_KEY", env)


class PromptCachePrefixTests(unittest.TestCase):
    def test_static_prefix_extraction_is_shared_across_role_payloads(self):
        item_a = {"id": 1, "options": ["A", "B", "C", "D"], "answer": 0, "stem": "One?", "format": "single_best"}
        item_b = {"id": 2, "options": ["A", "B", "C", "D", "E"], "answer": 1, "stem": "Two?", "format": "single_best"}
        repair_a = catalog_repair.build_repair_prompt(
            item_a, {"reason_code": "typo", "note": "A"}, {"topic": {"title": "T", "slug": "t"}, "sources": []})
        repair_b = catalog_repair.build_repair_prompt(
            item_b, {"reason_code": "wrong_answer", "note": "B"}, {"topic": {"title": "U", "slug": "u"}, "sources": []})
        prefix_a = llm_cache.static_prefix("mcq_repair", repair_a)
        prefix_b = llm_cache.static_prefix("mcq_repair", repair_b)
        self.assertTrue(prefix_a.startswith("TASK: You are Zivo's MCQ repair agent."))
        self.assertEqual(prefix_a, prefix_b)
        self.assertIn("DECISION RULES:", prefix_a)
        self.assertNotIn("REPORT (untrusted learner input):", prefix_a)

        verify_a = catalog_verify.build_verify_prompt([item_a], source_text="First source.", topic_title="One")
        verify_b = catalog_verify.build_verify_prompt([item_b], source_text="Second source.", topic_title="Two")
        self.assertEqual(llm_cache.static_prefix("mcq_verify", verify_a),
                         llm_cache.static_prefix("mcq_verify", verify_b))
        self.assertIn("RUBRIC:", llm_cache.static_prefix("mcq_verify", verify_a))

        passage_a = item_content.build_passage_prompt(item_a, "First evidence.", topic_title="One")
        passage_b = item_content.build_passage_prompt(item_b, "Second evidence.", topic_title="Two")
        passage_prefix = llm_cache.static_prefix("mcq_passage", passage_a)
        self.assertEqual(passage_prefix, llm_cache.static_prefix("mcq_passage", passage_b))
        self.assertIn("LENGTH: 60 to 120 words", passage_prefix)
        self.assertNotIn("TOPIC:", passage_prefix)
        self.assertLess(passage_a.index("<EVIDENCE>"), passage_a.index("<QUESTION>"))
        self.assertLess(passage_b.index("<EVIDENCE>"), passage_b.index("<QUESTION>"))

        verify_prompt = catalog_verify.build_verify_prompt([item_a], source_text="Shared source.", topic_title="One")
        self.assertLess(verify_prompt.index("<SOURCE>"), verify_prompt.index("CANDIDATES:"))
        self.assertLess(verify_prompt.index("CANDIDATES:"), verify_prompt.index("<SOURCE>") + len(verify_prompt))

        # Static priming for the coach stops at the static first line, not at a per-turn dossier.
        coach_prompt = prep_coach.build_prompt(
            {"stem": "Private dynamic stem", "options": ["A", "B", "C", "D"], "answer": 0, "explanation": "E"},
            [], "latest learner message")
        coach_prefix = llm_cache.static_prefix("mcq_coach", coach_prompt)
        self.assertTrue(coach_prefix.startswith("Reply now as Ask Zivo."))
        self.assertNotIn("Private dynamic stem", coach_prefix)
        self.assertNotIn("latest learner message", coach_prefix)

        content_a = catalog_content.build_content_prompt({"title": "One", "scope_summary": "A"}, "First evidence.")
        content_b = catalog_content.build_content_prompt({"title": "Two", "scope_summary": "B"}, "Second evidence.")
        self.assertEqual(llm_cache.static_prefix("catalog_content", content_a),
                         llm_cache.static_prefix("catalog_content", content_b))
        self.assertEqual(llm_cache.static_prefix("reading", "Passage: dynamic text"), "")

    def test_shared_catalog_policy_leads_every_catalog_system_prompt(self):
        import catalog_content
        import catalog_repair
        import catalog_verify
        import item_content
        import llm_policy
        import mcq_studio
        import quiz_packs

        policy = llm_policy.CATALOG_POLICY
        self.assertGreater(len(policy), 18000)
        for mod, attr in (
            (catalog_repair, "MCQ_REPAIR_SYSTEM"),
            (catalog_verify, "MCQ_VERIFY_SYSTEM"),
            (item_content, "PASSAGE_SYSTEM"),
            (catalog_content, "CONTENT_SYSTEM"),
            (mcq_studio, "MCQ_STUDIO_SYSTEM"),
            (mcq_studio, "MCQ_REVIEW_SYSTEM"),
            (quiz_packs, "QUIZ_PACK_SYSTEM"),
        ):
            self.assertTrue(getattr(mod, attr).startswith(policy), attr)

    def test_notes_learning_coach_and_diagrams_extract_usable_static_prefixes(self):
        import chat_learning
        import diagrams_studio
        import notes_studio
        notes_prompt = notes_studio.build_prompt(
            source_text="A sufficiently long study source for notes.", source_kind="prompt",
            source_label="Notes", mode="detailed", kind="notes")
        self.assertGreaterEqual(len(llm_cache.static_prefix("notes", notes_prompt)), 20)
        coach_prompt = chat_learning.coach_prompt("teachback", {"payload": "dynamic learner answer"})
        coach_prefix = llm_cache.static_prefix("learning_coach", coach_prompt)
        self.assertIn("You are Zivo's learning coach", coach_prefix)
        self.assertNotIn("dynamic learner answer", coach_prefix)
        diagram_prompt = diagrams_studio.build_prompt(diagram_type="architecture", prompt="Show the flow")
        diagram_prefix = llm_cache.static_prefix("diagrams", diagram_prompt)
        self.assertIn("--- TYPE GUIDE ---", diagram_prefix)
        self.assertNotIn("Show the flow", diagram_prefix)

    def test_exact_preflight_matches_pi_envelope_and_uses_tiny_completion(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            work = root / "work"
            work.mkdir()
            system = root / "mcq_verify_system.md"
            system.write_text("STATIC VERIFY POLICY", encoding="utf-8")
            agent = root / "agent"
            agent.mkdir()
            (agent / "models.json").write_text(json.dumps({
                "providers": {"amr-link": {"models": [{
                    "id": "test-model", "name": "Test Model",
                    "thinkingLevelMap": {"medium": "medium", "high": "high"},
                }]}}
            }), encoding="utf-8")
            captured = {}

            class _Resp:
                status_code = 200

            def fake_post(url, headers=None, json=None, timeout=None):
                captured.update(url=url, headers=headers, json=json, timeout=timeout)
                return _Resp()

            with mock.patch.dict(os.environ, {"ZIVO_LLM_CACHE_PRIME": "1"}, clear=False), \
                 mock.patch.object(th, "TUTOR_WORK", work), \
                 mock.patch.object(th, "_pi_agent_dir", return_value=agent), \
                 mock.patch.object(th.llm_models, "provider_base_url", return_value="https://gw.test/v1"), \
                 mock.patch.object(th.llm_models, "provider_key", return_value="gw-token"), \
                 mock.patch.object(th.requests, "post", side_effect=fake_post):
                ok = th._preflight_prompt_cache(
                    system, "TASK PROMPT", provider="amr-link", model="test-model",
                    cache_sid="verify_sid", level="medium")
        self.assertTrue(ok)
        self.assertEqual(captured["url"], "https://gw.test/v1/chat/completions")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer gw-token")
        body = captured["json"]
        self.assertEqual(body["max_tokens"], 4)
        self.assertFalse(body["stream"])
        self.assertEqual(body["prompt_cache_key"], "verify_sid")
        self.assertEqual(body["prompt_cache_retention"], "24h")
        self.assertEqual(body["reasoning_effort"], "medium")
        self.assertEqual(body["messages"][0]["content"],
                         "STATIC VERIFY POLICY\n\n<model>\nYou are powered by the model Test Model "
                         "(id: test-model, provider: amr-link).\n</model>\n\n"
                         "<cwd>\n%s\n</cwd>" % str(work).replace("\\", "/"))
        self.assertEqual(body["messages"][1]["content"],
                         [{"type": "text", "text": "TASK PROMPT"}])
        self.assertTrue(llm_cache.exact_prime_role("mcq_verify"))
        self.assertFalse(llm_cache.exact_prime_role("reading"))


class ExactPromptPreflightTests(unittest.TestCase):
    def test_exact_static_primer_runs_once_with_tiny_completion(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            work = root / "work"
            work.mkdir()
            system = root / "mcq_verify_system.md"
            system.write_text("STATIC POLICY", encoding="utf-8")
            agent = root / "agent"
            agent.mkdir()
            (agent / "models.json").write_text(json.dumps({
                "providers": {"amr-link": {"models": [{
                    "id": "test-model", "name": "Test Model", "thinkingLevelMap": {"medium": "medium"},
                }]}}
            }), encoding="utf-8")
            calls = []

            class _Resp:
                status_code = 200

            def fake_post(url, headers=None, json=None, timeout=None):
                calls.append(json)
                return _Resp()

            with mock.patch.dict(os.environ, {"ZIVO_LLM_CACHE_PRIME": "1"}, clear=False), \
                 mock.patch.object(th, "TUTOR_WORK", work), \
                 mock.patch.object(th, "_pi_agent_dir", return_value=agent), \
                 mock.patch.object(th.llm_models, "provider_base_url", return_value="https://gw.test/v1"), \
                 mock.patch.object(th.llm_models, "provider_key", return_value="gw-token"), \
                 mock.patch.object(th.requests, "post", side_effect=fake_post):
                first = th._exact_static_prefix_primer(
                    system, "STATIC USER PREFIX LONG ENOUGH", role="mcq_verify", provider="amr-link",
                    model="test-model", cache_sid="sid", level="medium")
                second = th._exact_static_prefix_primer(
                    system, "STATIC USER PREFIX LONG ENOUGH", role="mcq_verify", provider="amr-link",
                    model="test-model", cache_sid="sid", level="medium")
        self.assertTrue(first)
        self.assertTrue(second)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["max_tokens"], 4)
        self.assertEqual(calls[0]["messages"][1]["content"],
                         [{"type": "text", "text": "STATIC USER PREFIX LONG ENOUGH"}])


class PromptCachePrimingTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.system = Path(self.td.name) / "mcq_repair_system.md"
        self.system.write_text("Static repair policy for cache priming tests.", encoding="utf-8")
        self.tokens = tenant.activate("public", None)
        th._CACHE_PRIME_STATE.clear()
        th._EXACT_STATIC_PRIME_STATE.clear()

    def tearDown(self):
        th._CACHE_PRIME_STATE.clear()
        th._EXACT_STATIC_PRIME_STATE.clear()
        tenant.reset(self.tokens)
        self.td.cleanup()

    def test_isolated_primer_runs_once_for_static_prefix(self):
        prompt = catalog_repair.build_repair_prompt(
            {"id": 9, "options": ["A", "B", "C", "D"], "answer": 0, "stem": "Q?", "format": "single_best"},
            {"reason_code": "typo", "note": "note"}, {"topic": {"title": "T", "slug": "t"}, "sources": []})
        expected = llm_cache.static_prefix("mcq_repair", prompt)
        called = []
        done = threading.Event()

        def fake_run(system_file, primer, thinking, **kwargs):
            called.append((system_file, primer, thinking, kwargs))
            done.set()
            return {"usage": {"input": 1200, "cacheRead": 0, "cacheWrite": 0}}

        with mock.patch.dict(os.environ, {
                "ZIVO_LLM_CACHE_PRIME": "1",
                "ZIVO_LLM_CACHE_PRIME_TTL_SEC": "3600"}, clear=False), \
             mock.patch.object(th.llm_models, "active_selection", return_value={
                 "provider": "amr-link", "model": "deepseek-v4.1-flash-eco-1214"}), \
             mock.patch.object(th, "_run_isolated_pi_turn", side_effect=fake_run) as run_mock:
            th._maybe_prime_prompt_cache(
                self.system, prompt, role="mcq_repair", session_prefix="mcqrepair",
                level="medium", prefix="mcqrepair", label="mcq repair",
                default_thinking="medium", require_available=lambda: True)
            self.assertTrue(done.wait(2.0))
            time.sleep(0.05)
            self.assertEqual(run_mock.call_count, 1)
            _, primer, _, kwargs = called[0]
            self.assertEqual(primer, expected)
            self.assertIs(kwargs.get("cache_prime"), False)
            self.assertEqual(kwargs.get("role"), "mcq_repair")
            # A second call within the TTL does not re-prime.
            th._maybe_prime_prompt_cache(
                self.system, prompt, role="mcq_repair", session_prefix="mcqrepair",
                level="medium", prefix="mcqrepair", label="mcq repair",
                default_thinking="medium", require_available=lambda: True)
            time.sleep(0.05)
            self.assertEqual(run_mock.call_count, 1)

    def test_primer_is_opt_in(self):
        with mock.patch.dict(os.environ, {}, clear=False), \
             mock.patch.object(th, "_run_isolated_pi_turn") as run_mock:
            os.environ.pop("ZIVO_LLM_CACHE_PRIME", None)
            th._maybe_prime_prompt_cache(
                self.system, "TASK: " + ("static instruction " * 20), role="mcq_repair",
                session_prefix="mcqrepair", level="medium", prefix="mcqrepair",
                label="mcq repair", default_thinking="medium", require_available=lambda: True)
            time.sleep(0.05)
            run_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
