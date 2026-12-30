#!/usr/bin/env python3
"""Comprehensive tests for Zivo AGI-readiness upgrades:
- Phase 1 security/leak/integrity fixes
- Phase 2 llm_runtime, speech_adapters, verification_core (code, claim_citation, math_derivation)
- Phase 3 proof_crypto, proof_service, Schema v29 verifiable proofs & /verify/<token>
- Phase 4 MCP v2 & api_tokens scope parity
"""
from __future__ import annotations

import os
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from unittest import mock

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import api_tokens
import code_verify
import feature_learning_chat
import feature_practice
import history_db
import ledger_db
import llm_runtime
import oral_recall
import proof_crypto
import proof_service
import speech_adapters
import tenant
import tts_cache
import verification_core
import zivo_mcp


class _FakeHandler:
    def __init__(self, path="/"):
        self.path = path
        self.sent = None
        self.headers = {}

    def _send(self, code, body, ctype="application/json", extra_headers=None):
        self.sent = (code, body, ctype, extra_headers or {})


class Phase1IntegrityTests(unittest.TestCase):
    def test_code_verify_secret_screen_in_pending_paste_and_review(self):
        secret_snip = '```python\nAPI_KEY = "sk-1234567890abcdefghijklmnop"\n```'
        res = code_verify.classify_request(
            secret_snip, None, {}, {"verify": {"pending": {"kind": "paste", "task": "check"}}},
        )
        self.assertTrue(res.get("pasted_secret"))
        blk, msg = code_verify.review_pasted_code("check", 'TOKEN = "sk-1234567890abcdefghijklmnop"', "Python", {"level": "core"})
        self.assertIsNone(blk)
        self.assertIn("secret", msg.lower())

    def test_code_verify_preserves_stage1_confidence_and_include_trace_flag(self):
        block = {
            "type": "codereview", "task": "check", "language": "Python", "difficulty": "intro",
            "title": "Check", "prompt": "Check this.", "code": "def f(x):\n    return x",
            "verdict": "sound", "explanation": "Returns input.", "key_points": ["returns x", "no error"],
            "trace_cases": [{"input": "1", "steps": [{"line": 2, "vars": [{"name": "x", "value": "1"}], "note": "returns 1"}]}],
        }
        no_trace = code_verify.project_block(block, None, include_trace=False)
        self.assertNotIn("trace_cases", no_trace)
        with_trace = code_verify.project_block(block, None, include_trace=True)
        self.assertIn("trace_cases", with_trace)

    def test_feature_practice_block_projects_codereview_without_answer_leak(self):
        raw_block = {
            "type": "codereview", "task": "check", "language": "Python", "difficulty": "intro",
            "title": "Check last item", "prompt": "Does this return the last item?",
            "code": "def last(a):\n    return a[len(a)]",
            "verdict": "buggy", "line": 2, "line_end": 2, "fix": "return a[len(a)-1]",
            "explanation": "Off by one.", "key_points": ["len(a) is past end", "raises IndexError"],
            "checks": [{"input": "[1,2]", "expected": "2"}],
        }
        fake_msg = {"id": 42, "session_id": "s1", "role": "assistant", "quiz": None,
                    "quiz_answer": None, "blocks": [raw_block], "practice_states": {}, "code_reviews": {}}

        class _FakeCur:
            def fetchone(self_inner):
                return fake_msg

        class _FakeConn:
            def __enter__(self_inner):
                return self_inner

            def __exit__(self_inner, *args):
                return False

            def execute(self_inner, *args, **kwargs):
                return _FakeCur()

        h = _FakeHandler("/api/library/block?id=42-b0")
        with mock.patch.object(history_db, "_connect", return_value=_FakeConn()):
            handled = feature_practice.handle_get(h, "/api/library/block?id=42-b0")
        self.assertTrue(handled)
        self.assertEqual(h.sent[0], 200)
        returned_block = h.sent[1]["block"]
        for leaked in ("verdict", "line", "fix", "explanation", "key_points", "checks"):
            self.assertNotIn(leaked, returned_block)

    def test_tts_cache_key_varies_by_model_and_instruct(self):
        k_a = tts_cache.cache_key("Hi.", 1.0, "af_heart", model="m1", instruct="calm")
        k_b = tts_cache.cache_key("Hi.", 1.0, "af_heart", model="m2", instruct="calm")
        k_c = tts_cache.cache_key("Hi.", 1.0, "af_heart", model="m1", instruct="excited")
        self.assertNotEqual(k_a, k_b)
        self.assertNotEqual(k_a, k_c)

    def test_oral_recall_flags_percent_mismatch(self):
        rubric = [{"id": "p1", "label": "one"}, {"id": "p2", "label": "two"}]
        parsed = oral_recall.parse_pi_grade(
            '{"points":[{"id":"p1","covered":false},{"id":"p2","covered":false}],"percent":90}',
            rubric,
        )
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["rubric_percent"], 0.0)
        self.assertTrue(parsed["percent_mismatch"])

    def test_mcp_library_redacts_codereview_flashcards_mnemonic(self):
        for kind in ("quiz", "cloze", "shortanswer", "worked", "codereview", "flashcards", "mnemonic"):
            redacted = zivo_mcp._redact_library_item({"type": kind, "preview": "SECRET ANSWER"})
            self.assertTrue(redacted.get("spoiler_redacted"), kind)
            self.assertNotIn("SECRET ANSWER", redacted.get("preview", ""), kind)

    def test_proof_award_is_marked_unverified_self_report(self):
        prefs_box = {"data": {}}
        with mock.patch.object(feature_learning_chat, "_load_prefs", side_effect=lambda: dict(prefs_box["data"])), \
                mock.patch.object(feature_learning_chat, "_mutate_prefs",
                                  side_effect=lambda fn: prefs_box.__setitem__("data", fn(dict(prefs_box["data"]))) or dict(prefs_box["data"])):
            proof, awarded, _ = feature_learning_chat._add_proof(
                "Fractions", "Self note", "I know it",
                verified=False, trust_tier="self_report", origin="proof_award",
            )
        self.assertTrue(awarded)
        self.assertFalse(proof["verified"])
        self.assertEqual(proof["trust_tier"], "self_report")

    def test_carry_code_reviews_matches_by_fingerprint(self):
        import learning_blocks as lb
        b1 = {"type": "codereview", "task": "check", "language": "Python", "title": "T",
              "prompt": "P", "code": "x = 1", "verdict": "sound"}
        b2 = {"type": "codereview", "task": "check", "language": "Python", "title": "T2",
              "prompt": "P2", "code": "y = 2", "verdict": "sound"}
        st = {"0": {"status": "solved", "stage": "done"}}
        carried = history_db._carry_code_reviews([b1], st, [b2, b1])
        self.assertEqual(list(carried.keys()), ["1"])
        self.assertEqual((carried["1"]["status"], carried["1"]["stage"]), ("solved", "done"))
        self.assertEqual(history_db._carry_code_reviews([b1], st, [b2]), {})
        self.assertTrue(lb.code_review_fingerprint(b1))


class DailyLoopSimplificationTests(unittest.TestCase):
    def test_default_learning_actions_are_trimmed_to_core_twenty(self):
        env = {"ZIVO_EXTENDED_LEARNING_ACTIONS": "0"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(set(feature_learning_chat._ACTIONS.keys()), set(feature_learning_chat.CORE_ACTIONS))
            self.assertEqual(len(feature_learning_chat._ACTIONS), 20)
            self.assertFalse(feature_learning_chat._extended_actions_enabled())
        with mock.patch.dict(os.environ, {"ZIVO_EXTENDED_LEARNING_ACTIONS": "1"}):
            self.assertTrue(feature_learning_chat._extended_actions_enabled())

    def test_eta_is_the_single_production_job_runtime(self):
        from pathlib import Path
        root = Path(__file__).resolve().parent
        self.assertFalse((root / "job_runner.py").exists())
        self.assertFalse((root / "eta" / "handlers" / "zivo_bridge.py").exists())
        self.assertTrue((root / "job_service.py").exists())
        import history_db
        self.assertNotIn("jobs", history_db._EXPORT_TABLES)

    def test_daily_loop_frontend_navigation_and_focus_contract(self):
        from pathlib import Path
        root = Path(__file__).resolve().parent
        js = (root / "web" / "features" / "agi_verify.js").read_text(encoding="utf-8")
        css = (root / "web" / "features" / "agi_verify.css").read_text(encoding="utf-8")
        loader = (root / "web" / "features" / "loader.js").read_text(encoding="utf-8")
        for label in ("Learn", "Check the AI", "Defend out loud", "Review before you forget"):
            self.assertIn(label, js)
        self.assertIn("zavDailyLoop", js)
        self.assertNotIn("zivo-focus-loop", js)
        self.assertNotIn("zivo-focus-loop", css)
        self.assertNotIn("setFocusMode", js)
        self.assertNotIn("mountReviewLaunchers", js)
        self.assertIn("#zavDailyLoop #reviewOpenBtn", css)
        self.assertIn("mountDailyLoopNav", js)
        self.assertIn("Check answer", js)
        self.assertIn("Paste text", js)
        self.assertIn("agi_verify.js", loader)
        self.assertIn("agi_verify.css", loader)

    def test_visual_answer_derives_correctness_from_server_lesson(self):
        lesson = {
            "visual": {
                "kind": "whatif",
                "predict": {"question": "Q", "options": ["a", "b"], "answer": 0},
                "whatif": {"outcomes": ["low", "high"], "answer": 1},
                "steps": [{"label": "s1", "detail": "d1"}],
            }
        }
        fn = feature_learning_chat._visual_answer_correct
        self.assertTrue(fn(lesson, "predict", 0, "scrub"))
        self.assertFalse(fn(lesson, "predict", 1, "scrub"))
        self.assertTrue(fn(lesson, "whatif", 1, "x"))
        self.assertFalse(fn(lesson, "whatif", 0, "x"))
        self.assertTrue(fn(lesson, "scrub", "completed", ""))
        self.assertFalse(fn({}, "whatif", 1, "x"))

class Phase2ArchitectureTests(unittest.TestCase):
    def test_llm_runtime_circuit_breaker_and_fallback(self):
        breaker = llm_runtime.CircuitBreaker(failure_threshold=2, cooldown_sec=60.0)
        calls = []

        class _FlakyAdapter:
            name = "flaky"

            def is_available(self, spec):
                return True

            def run(self, spec, req):
                calls.append(spec.provider)
                if spec.provider == "bad":
                    raise RuntimeError("429 quota exceeded")
                return llm_runtime.RuntimeResult(
                    text='{"verdict": "sound"}',
                    provider=spec.provider, model=spec.model, latency_ms=12,
                    structured_json={"verdict": "sound"},
                )

        router = llm_runtime.ModelRouter(
            chains={"verify_verifier": [
                llm_runtime.ModelSpec("bad", "m1", "fake"),
                llm_runtime.ModelSpec("good", "m2", "fake"),
            ]},
            adapters={"fake": _FlakyAdapter()},
            breaker=breaker,
        )
        r1 = llm_runtime.run_json_role("verify_verifier", "sys", "prompt", router=router)
        self.assertEqual(r1["verdict"], "sound")
        self.assertEqual(r1["_verifier"], "good:m2")
        self.assertTrue(r1["_fallback_used"])
        # Second failure opens circuit on 'bad'.
        llm_runtime.run_json_role("verify_verifier", "sys", "prompt", router=router)
        self.assertIn("bad|m1", breaker.snapshot()["open"])
        # Third call skips 'bad' completely.
        calls.clear()
        llm_runtime.run_json_role("verify_verifier", "sys", "prompt", router=router)
        self.assertEqual(calls, ["good"])

    def test_speech_router_capabilities_contract(self):
        caps = speech_adapters.DEFAULT_SPEECH_ROUTER.capabilities()
        self.assertEqual(caps["asr"]["provider"], "tinyasr")
        self.assertEqual(caps["tts"]["provider"], "neutts")
        self.assertFalse(caps["realtime_s2s"]["configured"])

    def test_verification_core_schema_and_all_six_plugins(self):
        snap = verification_core.schema_snapshot()
        self.assertEqual(snap["schema"], "zivo.verify.v2")
        domains = {d["domain"] for d in snap["domains"]}
        self.assertEqual(domains, {"code", "claim_citation", "math_derivation", "chart_data", "contract_policy", "agent_output"})

        # Code deterministic AST + SQLite oracles
        code_p = verification_core.get_plugin("code")
        self.assertIs(code_p.deterministic_verify({"language": "Python", "code": "def f(x):\n    return x"}).ok, True)
        self.assertIs(code_p.deterministic_verify({"language": "Python", "code": "def f(:\n    pass"}).ok, False)
        self.assertIs(code_p.deterministic_verify({"language": "SQL", "code": "SELECT 1"}).ok, True)
        self.assertIs(code_p.deterministic_verify({"language": "SQL", "code": "SELEC *"}).ok, False)
        self.assertIs(code_p.deterministic_verify({"language": "SQL", "code": "SELECT 1; SELECT 2"}).ok, False)
        self.assertIs(code_p.deterministic_verify({"language": "SQL", "code": "ATTACH ':memory:' AS x"}).ok, False)

        # Claim citation plugin: grounded passes, wrong number fails
        claim_p = verification_core.get_plugin("claim_citation")
        grounded = claim_p.list_curated(verdict="sound")[0]
        self.assertIs(claim_p.deterministic_verify(grounded).ok, True)
        bad_num = dict(grounded, units=[{"id": 1, "text": "Backup retention lasts 90 days."}])
        self.assertIs(claim_p.deterministic_verify(bad_num).ok, False)

        # Claim grading + spoiler projection
        flawed_claim = claim_p.list_curated(verdict="flawed")[0]
        pub = verification_core.project_card(flawed_claim, None)
        self.assertNotIn("verdict", pub)
        self.assertNotIn("target_units", pub)
        solved = verification_core.evaluate_card(
            flawed_claim, action="check", verdict_choice="flawed", marked_units=[3],
            explanation="The source limits findings to short factual definitions and does not cover essays or doubling scores.",
            confidence="sure",
        )
        self.assertEqual((solved["status"], solved["stage"]), ("solved", "done"))
        revealed_pub = verification_core.project_card(flawed_claim, solved)
        self.assertEqual(revealed_pub["verdict"], "flawed")

        # Math derivation plugin with SymPy oracle
        math_p = verification_core.get_plugin("math_derivation")
        flawed_math = math_p.list_curated(verdict="flawed")[0]
        det_bad = math_p.deterministic_verify(flawed_math)
        self.assertIs(det_bad.ok, False)
        self.assertIn(2, det_bad.evidence["broken_steps"])
        sound_math = math_p.list_curated(verdict="sound")[0]
        self.assertIs(math_p.deterministic_verify(sound_math).ok, True)
        eq_ok, eq_reason = math_p.match_repair(flawed_math, "2*x - 2")
        self.assertTrue(eq_ok)
        self.assertEqual(eq_reason, "symbolic_equivalent")

        # Chart & data plugin with numeric_recompute oracle
        chart_p = verification_core.get_plugin("chart_data")
        self.assertIs(chart_p.deterministic_verify(chart_p.list_curated(verdict="flawed")[0]).ok, False)
        self.assertIs(chart_p.deterministic_verify(chart_p.list_curated(verdict="sound")[0]).ok, True)

        # Contract & policy plugin with clause_lint oracle
        contract_p = verification_core.get_plugin("contract_policy")
        self.assertIs(contract_p.deterministic_verify(contract_p.list_curated(verdict="flawed")[0]).ok, False)
        self.assertIs(contract_p.deterministic_verify(contract_p.list_curated(verdict="sound")[0]).ok, True)

        # Agent output plugin with dag_validator oracle
        agent_p = verification_core.get_plugin("agent_output")
        self.assertIs(agent_p.deterministic_verify(agent_p.list_curated(verdict="flawed")[0]).ok, False)
        self.assertIs(agent_p.deterministic_verify(agent_p.list_curated(verdict="sound")[0]).ok, True)

        # Every non-code domain has 4 curated cards (2 sound / 2 flawed = 50% sound share)
        # and deterministic oracle verdict matches card verdict.
        for dom in ("claim_citation", "math_derivation", "chart_data", "contract_policy", "agent_output"):
            p = verification_core.get_plugin(dom)
            deck = p.list_curated()
            self.assertEqual(len(deck), 4, dom)
            self.assertEqual(sum(1 for c in deck if c["verdict"] == "sound"), 2, dom)
            for card in deck:
                det = p.deterministic_verify(card)
                if card["verdict"] == "sound":
                    self.assertIs(det.ok, True, (dom, card["title"], det.reason))
                elif det.ok is not None and dom in ("math_derivation", "chart_data", "contract_policy", "agent_output"):
                    self.assertIs(det.ok, False, (dom, card["title"], det.reason))


class Phase3ProofCryptoTests(unittest.TestCase):
    def test_ed25519_jws_jwks_and_tamper_detection(self):
        proof_crypto.reset_key_cache()
        jwks = proof_crypto.jwks()
        self.assertEqual(jwks["keys"][0]["crv"], "Ed25519")
        token, kid = proof_crypto.sign_jws({"topic": "Algebra", "score": 92})
        ok, payload, reason = proof_crypto.verify_jws(token)
        self.assertTrue(ok, reason)
        self.assertEqual(payload["score"], 92)
        self.assertTrue(kid.startswith("ed25519-"))
        parts = token.split(".")
        tampered = parts[0] + "." + parts[1] + "." + ("A" if parts[2][0] != "A" else "B") + parts[2][1:]
        ok_bad, _, _ = proof_crypto.verify_jws(tampered)
        self.assertFalse(ok_bad)

    def test_attempt_hash_chain_and_fsrs_decay(self):
        h1 = proof_crypto.compute_attempt_hash(
            "", item_id=1, origin="quiz", is_correct=True, grade="good", confidence="sure",
            grader_type="deterministic", rubric_hash="r1", evidence_hash="e1", reviewed_at_iso="2026-12-01T00:00:00+00:00",
        )
        h2 = proof_crypto.compute_attempt_hash(
            h1, item_id=2, origin="say_back", is_correct=True, grade="good", confidence="sure",
            grader_type="pi", rubric_hash="r2", evidence_hash="e2", reviewed_at_iso="2026-12-02T00:00:00+00:00",
        )
        recs = [
            {"item_id": 1, "origin": "quiz", "is_correct": True, "grade": "good", "confidence": "sure",
             "grader_type": "deterministic", "rubric_hash": "r1", "evidence_hash": "e1",
             "reviewed_at": "2026-12-01T00:00:00+00:00", "prev_hash": "", "attempt_hash": h1},
            {"item_id": 2, "origin": "say_back", "is_correct": True, "grade": "good", "confidence": "sure",
             "grader_type": "pi", "rubric_hash": "r2", "evidence_hash": "e2",
             "reviewed_at": "2026-12-02T00:00:00+00:00", "prev_hash": h1, "attempt_hash": h2},
        ]
        self.assertEqual(proof_crypto.verify_attempt_chain(recs), (True, None))
        recs[0]["is_correct"] = False
        self.assertEqual(proof_crypto.verify_attempt_chain(recs), (False, 0))

        now = datetime(2026, 12, 28, tzinfo=timezone.utc)
        fresh = proof_crypto.proof_freshness(30.0, now - timedelta(days=1), now=now)
        stale = proof_crypto.proof_freshness(3.0, now - timedelta(days=30), now=now)
        self.assertEqual(fresh["status"], "fresh")
        self.assertEqual(stale["status"], "stale")
        self.assertGreater(fresh["retrievability"], stale["retrievability"])

        scrubbed = proof_crypto.redact_free_text("Email me at a@b.com or visit https://example.com key sk-1234567890abcdef")
        self.assertNotIn("a@b.com", scrubbed)
        self.assertNotIn("https://example.com", scrubbed)
        self.assertNotIn("sk-1234567890abcdef", scrubbed)


class Phase3ProofDbIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = "u_agi_" + uuid.uuid4().hex[:10]
        cls.user_sub = "minor-sub-" + uuid.uuid4().hex[:8]
        with history_db._raw_connect("public") as base:
            base.execute('CREATE SCHEMA "%s"' % cls.schema)
            base.commit()
        cls.tokens = tenant.activate(cls.schema, {"sub": cls.user_sub, "email": "test@example.com"})
        history_db._ensure_auth_tables()
        history_db._ensure_schema()

    @classmethod
    def tearDownClass(cls):
        tenant.reset(cls.tokens)
        with history_db._raw_connect("public") as base:
            base.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % cls.schema)
            base.execute("DELETE FROM public.share_registry WHERE user_schema = %s", (cls.schema,))
            base.execute("DELETE FROM public.auth_users WHERE google_sub = %s", (cls.user_sub,))
            base.commit()

    def test_end_to_end_challenge_signed_proof_verify_and_minor_gate(self):
        # Issue & consume challenge
        t0 = datetime(2026, 12, 28, 0, 0, 0, tzinfo=timezone.utc)
        ch = proof_service.issue_challenge(mode="closed_book", prompt_text="Explain osmosis", now=t0)
        consumed = proof_service.consume_challenge(ch["nonce"], now=t0 + timedelta(seconds=12))
        self.assertEqual(consumed["server_latency_ms"], 12000)
        self.assertIsNone(proof_service.consume_challenge(ch["nonce"], now=t0 + timedelta(seconds=15)))

        # Reject self_report grader for signed proof
        with self.assertRaises(ValueError):
            proof_service.mint_understanding_proof(topic="Bio", title="T", grader_type="self_report")

        # Mint signed proof
        prf = proof_service.mint_understanding_proof(
            topic="Biology", title="Explain osmosis", claim_kind="teachback",
            transcript_snapshot="Water moves across a membrane toward higher solute. contact me@x.org",
            score=88.0, grader_type="pi", stability_days=14.0, now=t0,
        )
        self.assertTrue(prf["verified"])
        self.assertEqual(prf["trust_tier"], "signed")

        # Minor without parental consent is blocked from creating public share
        with history_db._raw_connect("public") as pconn:
            with pconn.transaction():
                pconn.execute(
                    "INSERT INTO public.auth_users (google_sub, email, user_schema, is_minor, parental_consent_at) "
                    "VALUES (%s, %s, %s, TRUE, NULL) "
                    "ON CONFLICT (google_sub) DO UPDATE SET is_minor = TRUE, parental_consent_at = NULL",
                    (self.user_sub, "minor@example.com", self.schema),
                )
        with self.assertRaises(PermissionError):
            proof_service.create_proof_share(prf["id"], disclosure_level="summary", now=t0)

        # Grant consent -> frozen signed share link works & verifies
        with history_db._raw_connect("public") as pconn:
            with pconn.transaction():
                pconn.execute(
                    "UPDATE public.auth_users SET parental_consent_at = now() WHERE google_sub = %s",
                    (self.user_sub,),
                )
        share = proof_service.create_proof_share(prf["id"], disclosure_level="transcript", now=t0)
        self.assertEqual(share["kind"], "explain_back")
        verified = proof_service.verify_public_token(share["token"], client_ip="127.0.0.1", now=t0 + timedelta(days=1))
        self.assertTrue(verified["valid"])
        self.assertEqual(verified["freshness"]["status"], "fresh")
        self.assertNotIn("me@x.org", verified["snapshot"].get("transcript_snapshot", ""))
        page_html = proof_service.render_verify_html(verified)
        self.assertIn("Verified", page_html)

        # DB rate limiter
        d1 = proof_service.db_rate_allow("test_bucket_" + uuid.uuid4().hex[:6], "k", 1, 60)
        self.assertTrue(d1.allowed)

    def test_calibration_excludes_mark_known_and_computes_brier_ece(self):
        with history_db._connect() as conn:
            with conn.transaction():
                item = conn.execute(
                    "INSERT INTO review_items (item_key, kind, prompt) VALUES (%s, 'quiz', 'Q?') RETURNING id",
                    ("cal-test-" + uuid.uuid4().hex[:8],),
                ).fetchone()
                iid = int(item["id"])
                # Synthetic mark_known attempt MUST be excluded
                conn.execute(
                    "INSERT INTO review_attempts (item_id, item_kind, is_correct, grade, confidence, detail) "
                    "VALUES (%s, 'quiz', TRUE, 'easy', 'sure', %s)",
                    (iid, history_db._jsonb({"origin": "known", "known": True})),
                )
                # Real sure-but-wrong attempt
                conn.execute(
                    "INSERT INTO review_attempts (item_id, item_kind, is_correct, grade, confidence, detail) "
                    "VALUES (%s, 'quiz', FALSE, 'again', 'sure', '{}'::jsonb)",
                    (iid,),
                )
                cal = ledger_db._calibration_conn(conn)
        self.assertEqual(cal["sure"]["attempts"], 1)
        self.assertEqual(cal["sure"]["correct"], 0)
        self.assertEqual(cal["sure_but_wrong_count"], 1)
        self.assertAlmostEqual(cal["brier_score"], 0.81, places=4)
        self.assertAlmostEqual(cal["ece"], 0.9, places=4)

    def test_verify_check_endpoint_mints_signed_proof_and_chain_is_live(self):
        h = _FakeHandler("/api/learning/verify_check")
        handled = feature_learning_chat.handle_post_json(h, "/api/learning/verify_check", {
            "domain": "chart_data",
            "card_index": 0,
            "action": "check",
            "verdict_choice": "flawed",
            "marked_units": [3],
            "explanation": "Going from 10% to 15% is a 50% relative increase not 5%, confusing percentage points with relative percent change.",
            "confidence": "sure",
        })
        self.assertTrue(handled)
        self.assertEqual(h.sent[0], 200)
        body = h.sent[1]
        self.assertEqual(body["state"]["status"], "solved")
        self.assertEqual(body["oracle"]["method"], "numeric_recompute")
        self.assertIs(body["oracle"]["ok"], False)
        self.assertIsNotNone(body["signed_proof"])
        self.assertEqual(body["signed_proof"]["grader_type"], "numeric_recompute")

        # Verify live attempt hash chain & FSRS stability via ledger_db.attempt
        with history_db._connect() as conn:
            with conn.transaction():
                row = conn.execute(
                    "INSERT INTO review_items (item_key, kind, prompt, options, answer) "
                    "VALUES (%s, 'quiz', '2+2?', %s, 1) RETURNING id",
                    ("chain-live-" + uuid.uuid4().hex[:8], history_db._jsonb(["3", "4", "5", "6"])),
                ).fetchone()
                iid = int(row["id"])
        res1 = ledger_db.attempt(iid, 1, confidence="sure")
        res2 = ledger_db.attempt(iid, 1, confidence="sure")
        self.assertTrue(res1["correct"] and res2["correct"])
        with history_db._connect() as conn:
            item_row = conn.execute("SELECT fsrs_stability FROM review_items WHERE id = %s", (iid,)).fetchone()
        self.assertIsNotNone(item_row["fsrs_stability"])
        self.assertGreater(float(item_row["fsrs_stability"]), 1.0)
        chain = proof_service.check_attempt_chain()
        self.assertTrue(chain["ok"], chain)
        self.assertGreaterEqual(chain["checked"], 2)

        # DB immutability trigger blocks tampering with verdict/hash fields
        with self.assertRaises(Exception):
            with history_db._connect() as conn:
                with conn.transaction():
                    conn.execute(
                        "UPDATE review_attempts SET is_correct = FALSE WHERE item_id = %s",
                        (iid,),
                    )

        # Verify pre-lock trace_cases spoiler note sanitization
        raw_cr = {
            "type": "codereview", "task": "check", "language": "Python", "difficulty": "intro",
            "title": "T", "prompt": "P", "code": "def f(a):\n    return a[len(a)]",
            "verdict": "buggy", "line": 2, "line_end": 2, "explanation": "Off by one.",
            "key_points": ["past end", "IndexError"],
            "trace_cases": [{"input": "[1, 2]", "steps": [{"line": 2, "vars": [{"name": "i", "value": "2"}], "note": "Index 2 is past the end and raises IndexError."}]}],
        }
        proj_pre = code_verify.project_block(raw_cr, None)
        self.assertNotIn("past the end", proj_pre["trace_cases"][0]["steps"][0]["note"].lower())
        self.assertEqual(proj_pre["trace_cases"][0]["input"], "[1, 2]")

        # Verify pre-auth /.well-known/jwks.json and /verify/<token>?format=json routes
        import feature_sharing
        jh = _FakeHandler("/.well-known/jwks.json")
        self.assertTrue(feature_sharing.handle_pre_auth_get(jh, "/.well-known/jwks.json"))
        self.assertEqual(jh.sent[0], 200)
        self.assertEqual(jh.sent[1]["keys"][0]["crv"], "Ed25519")
        sh = proof_service.create_proof_share(body["signed_proof"]["id"], disclosure_level="summary")
        vh = _FakeHandler("/verify/" + sh["token"] + "?format=json")
        self.assertTrue(feature_sharing.handle_pre_auth_get(vh, "/verify/" + sh["token"]))
        self.assertEqual(vh.sent[0], 200)
        self.assertTrue(vh.sent[1]["valid"])

        # Verify revocation flips /verify/<token> to invalid (404)
        import sharing
        self.assertTrue(sharing.revoke_artifact_share(sh["id"]))
        rev_res = proof_service.verify_public_token(sh["token"])
        self.assertFalse(rev_res["valid"])
        self.assertEqual(rev_res["status"], "revoked")

    def test_mcp_source_audit_against_api_tokens(self):
        """Parse every static API route literal in zivo_mcp.py and assert api_tokens allows it."""
        import re
        from pathlib import Path
        src = Path(__file__).with_name("zivo_mcp.py").read_text(encoding="utf-8")
        # Known intentionally cookie-only route (documented in api_tokens.py:550).
        known_cookie_only = {("POST", "/api/ops/async"), ("POST", "/api/data/backup")}
        pat = re.compile(r'_(?:tool_api|tool_background|resource_api)\(\s*"(GET|POST|PATCH|DELETE)"\s*,\s*"(/api/[^"?]+)')
        checked = 0
        for method, path in pat.findall(src):
            if (method, path) in known_cookie_only or "%" in path or path.endswith("/"):
                continue
            allowed = api_tokens.scope_allows(method, path, list(api_tokens.ALLOWED_SCOPES))
            self.assertTrue(allowed, f"MCP route denied by api_tokens: {method} {path}")
            checked += 1
        self.assertGreaterEqual(checked, 20)


class Phase4McpScopeParityTests(unittest.TestCase):
    def test_audit_artifact_all_domains_and_jwks_verification(self):
        # Math derivation audit catches broken step 2 via SymPy
        m = verification_core.audit_artifact("math_derivation", "2*(x + 3)\n2*x + 3\n2*x + 3")
        self.assertIs(m["oracle"]["ok"], False)
        self.assertEqual(m["card"]["target_units"], [2])

        # Claim audit catches ungrounded number
        cl = verification_core.audit_artifact(
            "claim_citation",
            "Retention lasted 90 days.",
            source_text="Backups are retained for 30 days.",
        )
        self.assertIs(cl["oracle"]["ok"], False)
        self.assertEqual(cl["card"]["target_units"], [1])

        # Chart CSV audit catches wrong total
        ch = verification_core.audit_artifact(
            "chart_data",
            "Total revenue is 999.",
            source_text="Q1,100\nQ2,200\nQ3,300",
        )
        self.assertIs(ch["oracle"]["ok"], False)
        self.assertEqual(ch["card"]["target_units"], [1])

        # Contract audit catches conflicting refund windows
        ct = verification_core.audit_artifact(
            "contract_policy",
            "Full refund within 30 days.\nNo refunds after 7 days.",
        )
        self.assertIs(ct["oracle"]["ok"], False)

        # Agent audit catches hallucinated tool + scope violation
        ag = verification_core.audit_artifact(
            "agent_output",
            '[{"id": 1, "tool": "drop_db", "args": {}, "depends_on": []}]',
            source_text='{"allowed_tools": {"read_doc": {"required_args": ["id"], "scope": "read"}}, "granted_scopes": ["read"]}',
        )
        self.assertIs(ag["oracle"]["ok"], False)
        self.assertEqual(ag["card"]["target_units"], [1])

        # Secret rejection
        with self.assertRaises(ValueError):
            verification_core.audit_artifact("code", 'KEY = "sk-1234567890abcdefghijklmnop"')

        # SymPy AST whitelist rejects code-injection payloads and exponent bombs
        rce = verification_core.audit_artifact("math_derivation", "x\n().__class__.__base__")
        self.assertIsNone(rce["oracle"]["ok"])
        self.assertIn("disallowed", rce["oracle"]["reason"].lower())
        bomb = verification_core.audit_artifact("math_derivation", "x\n9**9**9")
        self.assertIsNone(bomb["oracle"]["ok"])

        # External third-party JWKS verification (zero private key needed)
        token, _kid = proof_crypto.sign_jws({"topic": "Math", "score": 95})
        ok, payload, reason = proof_crypto.verify_jws_with_jwks(token, proof_crypto.jwks())
        self.assertTrue(ok, reason)
        self.assertEqual(payload["score"], 95)
        ok_bad, _, _ = proof_crypto.verify_jws_with_jwks(token, {"keys": []})
        self.assertFalse(ok_bad)

    def test_new_mcp_v2_routes_pass_api_token_scopes(self):
        checks = [
            ("GET", "/api/learning/state?session_id=abc123", ["read"]),
            ("GET", "/api/learning/spine?session_id=abc123", ["read"]),
            ("GET", "/api/learning/proofs", ["read"]),
            ("GET", "/api/learning/verify_schema", ["read"]),
            ("GET", "/api/learning/verify_deck?domain=math_derivation", ["read"]),
            ("POST", "/api/learning/verify_check", ["review"]),
            ("GET", "/api/learning/code_languages", ["read"]),
            ("GET", "/api/proofs", ["read"]),
            ("GET", "/api/proofs/chain", ["read"]),
            ("POST", "/api/proofs/challenge", ["review"]),
            ("POST", "/api/proofs/7/share", ["write"]),
            ("GET", "/api/review/insights", ["read"]),
            ("GET", "/api/review/forecast", ["review"]),
            ("POST", "/api/review/attempt", ["review"]),
            ("POST", "/api/review/say_back/attempt", ["review"]),
            ("POST", "/api/exams/5/review-misses", ["review"]),
            ("POST", "/api/code_review", ["review"]),
            ("POST", "/api/oral_recall/grade/async", ["review"]),
            ("POST", "/api/learning/action/async", ["chat"]),
            ("GET", "/api/ingest/jobs/" + "a" * 32, ["read"]),
            ("POST", "/api/ops/backup", ["automation"]),
        ]
        for method, path, scopes in checks:
            self.assertTrue(api_tokens.scope_allows(method, path, scopes), (method, path, scopes))


if __name__ == "__main__":
    unittest.main()
