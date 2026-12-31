#!/usr/bin/env python3
"""Unit tests for LLM provider/model selection and Command Code wiring."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import llm_models


class _FakeCtx:
    def __init__(self, values=None, clear=()):
        self.values = values or {}
        self.clear = tuple(clear)
        self.old = None

    def __enter__(self):
        self.old = dict(os.environ)
        for k in self.clear:
            os.environ.pop(k, None)
        os.environ.update(self.values)
        return self

    def __exit__(self, *a):
        os.environ.clear()
        os.environ.update(self.old)
        return False


_ENV_KEYS = ("ZIVO_LLM_PROVIDER", "ZIVO_LLM_MODEL", "ZIVO_PI_PROVIDER", "ZIVO_PI_MODEL",
             "CMD_API_KEY", "COMMANDCODE_API_KEY", "ZIVO_CMD_API_KEY", "OPENCODE_API_KEY",
             "AMR_LINK_API_KEY", "AMR_API_KEY", "ZIVO_AMR_API_KEY")


class LlmSelectionTests(unittest.TestCase):
    def setUp(self):
        llm_models.invalidate()
        self._tmp = tempfile.TemporaryDirectory()
        self.auth_file = Path(self._tmp.name) / "auth.json"
        self.auth_file.write_text(json.dumps({"opencode-go": {"type": "api", "key": "test-oc-key"}}), encoding="utf-8")
        self.auth_patch = mock.patch.object(llm_models, "AUTH_FILE", self.auth_file)
        self.auth_patch.start()

    def tearDown(self):
        self.auth_patch.stop()
        self._tmp.cleanup()
        llm_models.invalidate()

    def test_catalog_has_command_code_and_opencode_go(self):
        with _FakeCtx({"CMD_API_KEY": "test-cmd-key", "AMR_LINK_API_KEY": "test-amr-key"}, clear=_ENV_KEYS):
            llm_models.invalidate()
            active, options = llm_models.catalog_public()
            self.assertEqual(active["provider"], "opencode-go")
            self.assertEqual(active["model"], "deepseek-v4.1-flash")
            by_provider = {o["provider"]: o for o in options}
            self.assertIn("command-code", by_provider)
            self.assertIn("opencode-go", by_provider)
            self.assertIn("amr-link", by_provider)
            self.assertEqual(by_provider["command-code"]["model"], "deepseek/deepseek-v4.1-flash")
            self.assertTrue(by_provider["command-code"]["available"])
            self.assertIn("Command Code plan", by_provider["command-code"]["title"])
            self.assertEqual(by_provider["amr-link"]["model"], "deepseek-v4.1-flash-eco-1214")
            self.assertTrue(by_provider["amr-link"]["available"])
            self.assertIn("AMR Link", by_provider["amr-link"]["title"])
            self.assertNotIn("test-cmd-key", json.dumps(options))
            self.assertNotIn("test-amr-key", json.dumps(options))

    def test_amr_link_env_default_and_key_aliases(self):
        with _FakeCtx({"AMR_API_KEY": "test-amr-alias", "ZIVO_LLM_PROVIDER": "amr-link",
                       "ZIVO_LLM_MODEL": "deepseek-v4.1-flash-eco-1214"}, clear=_ENV_KEYS):
            llm_models.invalidate()
            sel = llm_models.active_selection()
            self.assertEqual((sel["provider"], sel["model"]), ("amr-link", "deepseek-v4.1-flash-eco-1214"))
            self.assertEqual(llm_models.api_key_for("amr-link"), "test-amr-alias")
            self.assertEqual(llm_models.selection_dict("amr-link")["id"],
                             "amr-link|deepseek-v4.1-flash-eco-1214")

    def test_load_env_file_does_not_override_existing_env(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "llm.env"
            p.write_text("ZIVO_LLM_PROVIDER=amr-link\nAMR_LINK_API_KEY=file-key\n", encoding="utf-8")
            with _FakeCtx({"AMR_LINK_API_KEY": "already-set"}, clear=_ENV_KEYS):
                loaded = llm_models.load_env_file(p)
                self.assertEqual(os.environ.get("AMR_LINK_API_KEY"), "already-set")
                self.assertEqual(os.environ.get("ZIVO_LLM_PROVIDER"), "amr-link")
                self.assertGreaterEqual(loaded, 1)

    def test_env_default_selects_command_code(self):
        with _FakeCtx({"CMD_API_KEY": "test-cmd-key", "ZIVO_LLM_PROVIDER": "command-code",
                       "ZIVO_LLM_MODEL": "deepseek/deepseek-v4.1-flash"}, clear=_ENV_KEYS):
            llm_models.invalidate()
            sel = llm_models.active_selection()
            self.assertEqual(sel["provider"], "command-code")
            self.assertEqual(sel["model"], "deepseek/deepseek-v4.1-flash")
            self.assertEqual((llm_models.api_key_for("command-code"), llm_models.provider_key("opencode-go")),
                             ("test-cmd-key", "test-oc-key"))
            self.assertEqual(llm_models.selection_dict("command-code")["id"],
                             "command-code|deepseek/deepseek-v4.1-flash")

    def test_legacy_env_and_unknown_fallback(self):
        with _FakeCtx({"ZIVO_PI_PROVIDER": "opencode-go", "ZIVO_PI_MODEL": "deepseek-v4.1-flash"}, clear=_ENV_KEYS):
            llm_models.invalidate()
            sel = llm_models.active_selection()
            self.assertEqual((sel["provider"], sel["model"]), ("opencode-go", "deepseek-v4.1-flash"))
        with _FakeCtx({"ZIVO_LLM_PROVIDER": "unknown-vendor", "ZIVO_LLM_MODEL": "x"}, clear=_ENV_KEYS):
            llm_models.invalidate()
            sel = llm_models.active_selection()
            self.assertEqual((sel["provider"], sel["model"]), ("opencode-go", "deepseek-v4.1-flash"))

    def test_normalize_validate_set_active_and_prefs(self):
        with _FakeCtx({"CMD_API_KEY": "test-cmd-key"}, clear=_ENV_KEYS):
            llm_models.invalidate()
            self.assertEqual(llm_models.normalize("command-code", "deepseek/deepseek-v4.1-flash"),
                             ("command-code", "deepseek/deepseek-v4.1-flash"))
            self.assertEqual(llm_models.normalize("command-code", None),
                             ("command-code", "deepseek/deepseek-v4.1-flash"))
            self.assertIsNone(llm_models.normalize("command-code", "wrong/model"))
            self.assertIsNone(llm_models.normalize("unknown", None))
            sel = llm_models.set_active("command-code", "deepseek/deepseek-v4.1-flash")
            self.assertEqual(sel["id"], "command-code|deepseek/deepseek-v4.1-flash")
            active, options = llm_models.catalog_public()
            self.assertEqual(active["provider"], "command-code")
            self.assertTrue([o for o in options if o["provider"] == "command-code"][0]["active"])
            llm_models.load_from_prefs({"llm_provider": "opencode-go", "llm_model": "deepseek-v4.1-flash"})
            self.assertEqual(llm_models.active_selection()["provider"], "opencode-go")
            llm_models.load_from_prefs({})
            self.assertEqual(llm_models.active_selection()["provider"], "opencode-go")
            llm_models.load_from_prefs({"llm_provider": "bogus"})
            self.assertEqual(llm_models.active_selection()["provider"], "opencode-go")

    def test_missing_key_errors_are_clear_and_do_not_leak(self):
        with _FakeCtx({}, clear=_ENV_KEYS):
            llm_models.invalidate()
            with self.assertRaises(RuntimeError) as cm:
                llm_models.api_key_for("command-code")
            self.assertIn("CMD_API_KEY", str(cm.exception))
            self.assertFalse(llm_models.provider_available("command-code"))
            self.assertTrue(llm_models.provider_available("opencode-go"))
            self.assertEqual(llm_models.provider_env("command-code", "k"), {"CMD_API_KEY": "k", "PI_CACHE_RETENTION": "long"})
            self.assertEqual(llm_models.provider_env("opencode-go", "k"), {"OPENCODE_API_KEY": "k"})
            self.assertEqual(llm_models.provider_env("amr-link", "k"),
                             {"AMR_LINK_API_KEY": "k", "PI_CACHE_RETENTION": "long"})
            with self.assertRaises(RuntimeError) as am:
                llm_models.api_key_for("amr-link")
            self.assertIn("AMR_LINK_API_KEY", str(am.exception))
            self.assertFalse(llm_models.provider_available("amr-link"))

    def test_history_db_prefs_validation_and_harness_env(self):
        import history_db
        with _FakeCtx({"CMD_API_KEY": "test-cmd-key"}, clear=_ENV_KEYS):
            out = history_db._clean_profile_prefs({
                "llm_provider": "command-code", "llm_model": "deepseek/deepseek-v4.1-flash",
                "reading_level": "simple"})
            self.assertEqual((out["llm_provider"], out["llm_model"]),
                             ("command-code", "deepseek/deepseek-v4.1-flash"))
            self.assertEqual(out["reading_level"], "simple")
            with self.assertRaises(ValueError):
                history_db._clean_profile_prefs({"llm_provider": "unknown", "llm_model": "x"})
            with self.assertRaises(ValueError):
                history_db._clean_profile_prefs({"llm_provider": "command-code", "llm_model": "wrong"})
            import tutor_harness as th
            import diagram_harness as dh
            env = {}
            th._apply_provider_env(env, "command-code", "zivo_session_abc")
            self.assertEqual(env["CMD_API_KEY"], "test-cmd-key")
            self.assertEqual(env["ZIVO_CMD_SESSION_ID"], "zivo_session_abc")
            self.assertEqual(env["PI_OFFLINE"], "1")
            self.assertNotIn("OPENCODE_API_KEY", env)
            env2 = {}
            dh._apply_provider_env(env2, "command-code", "zivo_diagram_abc")
            self.assertEqual(env2["CMD_API_KEY"], "test-cmd-key")
            self.assertEqual(env2["ZIVO_CMD_SESSION_ID"], "zivo_diagram_abc")

    def test_pi_models_json_defines_command_code_provider(self):
        root = Path(__file__).resolve().parent
        data = json.loads((root / "harness" / "agent" / "models.json").read_text(encoding="utf-8"))
        prov = data["providers"]["command-code"]
        self.assertEqual(prov["baseUrl"], "https://api.commandcode.ai/provider/v1")
        self.assertEqual(prov["api"], "openai-completions")
        self.assertEqual(prov["apiKey"], "$CMD_API_KEY")
        self.assertIn("CommandCode-Session-Id", prov["headers"])
        self.assertTrue(prov["compat"]["sendSessionAffinityHeaders"])
        models = prov["models"]
        self.assertTrue(any(m["id"] == "deepseek/deepseek-v4.1-flash" and m["reasoning"] for m in models))
        flash = next(m for m in models if m["id"] == "deepseek/deepseek-v4.1-flash")
        self.assertEqual((flash.get("thinkingLevelMap") or {}).get("minimal"), "off")
        self.assertIn("opencode-go", data["providers"])
        amr = data["providers"]["amr-link"]
        self.assertEqual(amr["baseUrl"], "https://amr-link.open-design.ai/v1")
        self.assertEqual(amr["api"], "openai-completions")
        self.assertEqual(amr["apiKey"], "$AMR_LINK_API_KEY")
        self.assertTrue(amr["compat"]["supportsReasoningEffort"])
        self.assertEqual(amr["compat"]["thinkingFormat"], "openai")
        self.assertEqual(amr["compat"]["promptCacheKeyMode"], "enabled")
        self.assertTrue(amr["compat"]["supportsLongCacheRetention"])
        amr_model = next(m for m in amr["models"] if m["id"] == "deepseek-v4.1-flash-eco-1214")
        self.assertTrue(amr_model["reasoning"])
        self.assertEqual(amr_model["thinkingLevelMap"]["off"], "none")
        self.assertEqual(amr_model["thinkingLevelMap"]["minimal"], "none")
        self.assertEqual(amr_model["thinkingLevelMap"]["max"], "high")


if __name__ == "__main__":
    unittest.main(verbosity=2)
