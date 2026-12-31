#!/usr/bin/env python3
"""Unit tests for AMR Link DeepSeek Eco everywhere and prompt-cache wiring."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import llm_models

ROOT = Path(__file__).resolve().parent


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


_ENV_KEYS = (
    "ZIVO_LLM_PROVIDER", "ZIVO_LLM_MODEL", "ZIVO_PI_PROVIDER", "ZIVO_PI_MODEL",
    "CMD_API_KEY", "COMMANDCODE_API_KEY", "ZIVO_CMD_API_KEY", "OPENCODE_API_KEY",
    "AMR_LINK_API_KEY", "AMR_API_KEY", "ZIVO_AMR_API_KEY", "PI_CACHE_RETENTION",
    "ZIVO_LLM_ENV_FILE",
)


class LlmSelectionTests(unittest.TestCase):
    def setUp(self):
        llm_models.invalidate()

    def tearDown(self):
        llm_models.invalidate()

    def test_catalog_is_amr_link_only_and_default(self):
        with _FakeCtx({"AMR_LINK_API_KEY": "test-amr-key"}, clear=_ENV_KEYS):
            llm_models.invalidate()
            active, options = llm_models.catalog_public()
            self.assertEqual(active["provider"], "amr-link")
            self.assertEqual(active["model"], "deepseek-v4.1-flash-eco-1214")
            self.assertEqual(len(options), 1)
            only = options[0]
            self.assertEqual(only["provider"], "amr-link")
            self.assertEqual(only["model"], "deepseek-v4.1-flash-eco-1214")
            self.assertTrue(only["available"])
            self.assertTrue(only["active"])
            self.assertIn("DeepSeek", only["title"])
            self.assertNotIn("test-amr-key", json.dumps(options))
            self.assertNotIn("command-code", json.dumps(options))
            self.assertNotIn("opencode-go", json.dumps(options))

    def test_amr_link_env_default_and_key_aliases(self):
        for env_key in ("AMR_LINK_API_KEY", "AMR_API_KEY", "ZIVO_AMR_API_KEY"):
            with _FakeCtx({env_key: "test-amr-alias"}, clear=_ENV_KEYS):
                llm_models.invalidate()
                sel = llm_models.active_selection()
                self.assertEqual((sel["provider"], sel["model"]),
                                 ("amr-link", "deepseek-v4.1-flash-eco-1214"))
                self.assertEqual(llm_models.api_key_for("amr-link"), "test-amr-alias")
                self.assertTrue(llm_models.provider_available("amr-link"))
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

    def test_legacy_env_values_resolve_to_amr_link(self):
        with _FakeCtx({"ZIVO_LLM_PROVIDER": "command-code",
                       "ZIVO_LLM_MODEL": "deepseek/deepseek-v4.1-flash",
                       "CMD_API_KEY": "test-cmd-key"}, clear=_ENV_KEYS):
            llm_models.invalidate()
            sel = llm_models.active_selection()
            self.assertEqual((sel["provider"], sel["model"]),
                             ("amr-link", "deepseek-v4.1-flash-eco-1214"))
        with _FakeCtx({"ZIVO_PI_PROVIDER": "opencode-go",
                       "ZIVO_PI_MODEL": "deepseek-v4.1-flash"}, clear=_ENV_KEYS):
            llm_models.invalidate()
            sel = llm_models.active_selection()
            self.assertEqual((sel["provider"], sel["model"]),
                             ("amr-link", "deepseek-v4.1-flash-eco-1214"))
        with _FakeCtx({"ZIVO_LLM_PROVIDER": "unknown-vendor", "ZIVO_LLM_MODEL": "x"}, clear=_ENV_KEYS):
            llm_models.invalidate()
            sel = llm_models.active_selection()
            self.assertEqual((sel["provider"], sel["model"]),
                             ("amr-link", "deepseek-v4.1-flash-eco-1214"))
        with _FakeCtx({"ZIVO_LLM_MODEL": "deepseek-v4.1-flash-eco-1214"}, clear=_ENV_KEYS):
            llm_models.invalidate()
            sel = llm_models.active_selection()
            self.assertEqual((sel["provider"], sel["model"]),
                             ("amr-link", "deepseek-v4.1-flash-eco-1214"))

    def test_normalize_set_active_and_legacy_prefs(self):
        with _FakeCtx({"AMR_LINK_API_KEY": "test-amr-key"}, clear=_ENV_KEYS):
            llm_models.invalidate()
            self.assertEqual(llm_models.normalize("amr-link", "deepseek-v4.1-flash-eco-1214"),
                             ("amr-link", "deepseek-v4.1-flash-eco-1214"))
            self.assertEqual(llm_models.normalize("amr-link", None),
                             ("amr-link", "deepseek-v4.1-flash-eco-1214"))
            self.assertIsNone(llm_models.normalize("command-code", "deepseek/deepseek-v4.1-flash"))
            self.assertIsNone(llm_models.normalize("opencode-go", "deepseek-v4.1-flash"))
            self.assertIsNone(llm_models.normalize("amr-link", "wrong/model"))
            self.assertIsNone(llm_models.normalize("unknown", None))
            sel = llm_models.set_active("amr-link", "deepseek-v4.1-flash-eco-1214")
            self.assertEqual(sel["id"], "amr-link|deepseek-v4.1-flash-eco-1214")
            with self.assertRaises(ValueError):
                llm_models.set_active("command-code", "deepseek/deepseek-v4.1-flash")
            active, options = llm_models.catalog_public()
            self.assertEqual(active["provider"], "amr-link")
            self.assertEqual(len(options), 1)
            self.assertTrue(options[0]["active"])
            llm_models.load_from_prefs({"llm_provider": "opencode-go", "llm_model": "deepseek-v4.1-flash"})
            self.assertEqual(llm_models.active_selection()["provider"], "amr-link")
            llm_models.load_from_prefs({})
            self.assertEqual(llm_models.active_selection()["provider"], "amr-link")
            llm_models.load_from_prefs({"llm_provider": "bogus"})
            self.assertEqual(llm_models.active_selection()["provider"], "amr-link")

    def test_missing_key_errors_are_clear_and_provider_env_uses_long_cache(self):
        with _FakeCtx({}, clear=_ENV_KEYS):
            llm_models.invalidate()
            for legacy in ("command-code", "opencode-go"):
                self.assertFalse(llm_models.provider_available(legacy))
                with self.assertRaises(RuntimeError) as cm:
                    llm_models.api_key_for(legacy)
                self.assertIn("AMR_LINK_API_KEY", str(cm.exception))
            with self.assertRaises(RuntimeError) as am:
                llm_models.api_key_for("amr-link")
            self.assertIn("AMR_LINK_API_KEY", str(am.exception))
            self.assertFalse(llm_models.provider_available("amr-link"))
            self.assertEqual(llm_models.provider_env("amr-link", "k"),
                             {"AMR_LINK_API_KEY": "k", "PI_CACHE_RETENTION": "long"})
            env = llm_models.provider_env("command-code", "k")
            self.assertEqual(env, {"AMR_LINK_API_KEY": "k", "PI_CACHE_RETENTION": "long"})
            self.assertNotIn("CMD_API_KEY", env)
            self.assertNotIn("OPENCODE_API_KEY", env)

    def test_history_db_prefs_and_harness_env_are_amr_link_only(self):
        import history_db
        with _FakeCtx({"AMR_LINK_API_KEY": "test-amr-key"}, clear=_ENV_KEYS):
            # Old saved provider prefs are migrated to AMR Link instead of preserving a legacy provider.
            out = history_db._clean_profile_prefs({
                "llm_provider": "command-code", "llm_model": "deepseek/deepseek-v4.1-flash",
                "reading_level": "simple"})
            self.assertEqual((out["llm_provider"], out["llm_model"]),
                             ("amr-link", "deepseek-v4.1-flash-eco-1214"))
            self.assertEqual(out["reading_level"], "simple")
            out2 = history_db._clean_profile_prefs({
                "llm_provider": "opencode-go", "llm_model": "deepseek-v4.1-flash"})
            self.assertEqual((out2["llm_provider"], out2["llm_model"]),
                             ("amr-link", "deepseek-v4.1-flash-eco-1214"))
            with self.assertRaises(ValueError):
                history_db._clean_profile_prefs({"llm_provider": "unknown", "llm_model": "x"})
            with self.assertRaises(ValueError):
                history_db._clean_profile_prefs({"llm_provider": "amr-link", "llm_model": "wrong"})
            import tutor_harness as th
            import diagram_harness as dh
            env = {}
            th._apply_provider_env(env, "amr-link", "zivo_session_abc")
            self.assertEqual(env["AMR_LINK_API_KEY"], "test-amr-key")
            self.assertEqual(env["PI_CACHE_RETENTION"], "long")
            self.assertEqual(env["PI_OFFLINE"], "1")
            self.assertNotIn("CMD_API_KEY", env)
            self.assertNotIn("OPENCODE_API_KEY", env)
            env2 = {}
            dh._apply_provider_env(env2, "amr-link", "zivo_diagram_abc")
            self.assertEqual(env2["AMR_LINK_API_KEY"], "test-amr-key")
            self.assertEqual(env2["PI_CACHE_RETENTION"], "long")
            self.assertNotIn("ONLY_LEGACY_KEY", env2)

    def test_pi_models_json_only_defines_amr_link_with_prompt_cache(self):
        data = json.loads((ROOT / "harness" / "agent" / "models.json").read_text(encoding="utf-8"))
        self.assertEqual(set(data["providers"].keys()), {"amr-link"})
        prov = data["providers"]["amr-link"]
        self.assertEqual(prov["baseUrl"], "https://amr-link.open-design.ai/v1")
        self.assertEqual(prov["api"], "openai-completions")
        self.assertEqual(prov["apiKey"], "$AMR_LINK_API_KEY")
        self.assertEqual(prov.get("headers") or {}, {})
        self.assertTrue(prov["compat"]["supportsReasoningEffort"])
        self.assertEqual(prov["compat"]["thinkingFormat"], "openai")
        self.assertIs(prov["compat"].get("supportsStore"), False)
        self.assertEqual(prov["compat"]["promptCacheKeyMode"], "enabled")
        self.assertTrue(prov["compat"]["supportsLongCacheRetention"])
        amr_model = next(m for m in prov["models"] if m["id"] == "deepseek-v4.1-flash-eco-1214")
        self.assertTrue(amr_model["reasoning"])
        self.assertEqual(amr_model["thinkingLevelMap"]["off"], "none")
        self.assertEqual(amr_model["thinkingLevelMap"]["minimal"], "none")
        self.assertEqual(amr_model["thinkingLevelMap"]["max"], "high")

    def test_llm_runtime_direct_adapter_adds_prompt_cache_fields(self):
        import llm_runtime
        captured = {}

        class _Resp:
            status_code = 200
            def json(self):
                return {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 12}}

        class _Sess:
            def post(self, url, headers=None, json=None, timeout=None):
                captured.update(url=url, headers=headers, json=json)
                return _Resp()

        spec = llm_runtime.ModelSpec(provider="amr-link", model="deepseek-v4.1-flash-eco-1214")
        with _FakeCtx({"AMR_LINK_API_KEY": "test-amr-key"}, clear=_ENV_KEYS):
            res = llm_runtime.DirectHttpAdapter(session=_Sess()).run(
                spec, llm_runtime.RuntimeRequest(role="verify_core", prompt="hello", system_prompt="static policy"))
        self.assertEqual(captured["url"], "https://amr-link.open-design.ai/v1/chat/completions")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer test-amr-key")
        payload = captured["json"]
        self.assertEqual(payload["model"], "deepseek-v4.1-flash-eco-1214")
        self.assertEqual(payload["prompt_cache_retention"], "24h")
        self.assertTrue(payload["prompt_cache_key"])
        self.assertEqual(res.text, "ok")

    def test_deployment_configs_force_amr_link(self):
        compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertGreaterEqual(compose.count("ZIVO_LLM_PROVIDER: 'amr-link'"), 4)
        self.assertGreaterEqual(compose.count("ZIVO_LLM_MODEL: 'deepseek-v4.1-flash-eco-1214'"), 4)
        common = (ROOT / "k8s" / "environments" / "prod" / "common-values.yaml").read_text(encoding="utf-8")
        self.assertIn('ZIVO_LLM_PROVIDER: "amr-link"', common)
        self.assertIn('ZIVO_LLM_MODEL: "deepseek-v4.1-flash-eco-1214"', common)
        secret = (ROOT / "k8s" / "secrets" / "zivo-app-secrets.example.yaml").read_text(encoding="utf-8")
        self.assertIn("AMR_LINK_API_KEY", secret)
        self.assertNotIn("OPENCODE_API_KEY", secret)
        self.assertNotIn("CMD_API_KEY", secret)
        workflow = (ROOT / ".github" / "workflows" / "deploy-vps.yml").read_text(encoding="utf-8")
        self.assertIn("ZIVO_LLM_PROVIDER: amr-link", workflow)
        self.assertIn("ZIVO_LLM_MODEL: deepseek-v4.1-flash-eco-1214", workflow)
        self.assertIn("llm cache wiring verified", workflow)
        self.assertIn("PI_CACHE_RETENTION", workflow)

    def test_runtime_direct_paths_force_amr_link(self):
        import llm_runtime
        with _FakeCtx({"AMR_LINK_API_KEY": "test-amr-key",
                       "ZIVO_VERIFY_VERIFIER_MODEL": "some-other-model",
                       "ZIVO_VERIFY_VERIFIER_PROVIDER": "openai",
                       "ZIVO_VERIFY_VERIFIER_BASE_URL": "https://api.openai.com/v1"}, clear=_ENV_KEYS):
            llm_models.invalidate()
            spec = llm_runtime.env_verifier_spec()
            self.assertIsNotNone(spec)
            self.assertEqual(spec.provider, "amr-link")
            self.assertEqual(spec.model, "deepseek-v4.1-flash-eco-1214")
            self.assertEqual(llm_runtime._resolve_base_url(spec), "https://amr-link.open-design.ai/v1")
            self.assertEqual(llm_runtime._resolve_api_key(spec), "test-amr-key")
            router = llm_runtime.default_router()
            default_spec = router.chain_for("default")[0]
            self.assertEqual((default_spec.provider, default_spec.model),
                             ("amr-link", "deepseek-v4.1-flash-eco-1214"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
