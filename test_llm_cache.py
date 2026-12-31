#!/usr/bin/env python3
"""Unit tests for prompt-cache identity and AMR Link prompt-cache wiring."""
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import diagram_harness as dh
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
