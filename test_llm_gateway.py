#!/usr/bin/env python3
"""Unit and integration tests for the LLM key-failover gateway."""
import json
import os
import stat
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import requests

import llm_gateway
import llm_keypool
import llm_models
import llm_runtime
from llm_keypool import KeyPool, load_keys_from_env, parse_keys

ROOT = Path(__file__).resolve().parent


class _Clock:
    def __init__(self, start=1000.0):
        self.now = float(start)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += float(seconds)


class KeyPoolTests(unittest.TestCase):
    def test_parse_keys_and_load_from_env(self):
        self.assertEqual(parse_keys("k-one, k-two\nk-three;k-one"), ["k-one", "k-two", "k-three"])
        self.assertEqual(parse_keys(["", "  ", "REPLACE_AMR_LINK_API_KEY", "valid-key"]), ["valid-key"])
        self.assertEqual(parse_keys(None), [])
        with tempfile.TemporaryDirectory() as td:
            key_file = Path(td) / "keys.txt"
            key_file.write_text("# operator keys\nfile-key-1\nfile-key-2, file-key-1\n", encoding="utf-8")
            keys = load_keys_from_env({
                "AMR_LINK_API_KEYS": "pool-key-1,pool-key-2",
                "AMR_LINK_API_KEY": "pool-key-2",
                "AMR_API_KEY": "alias-key",
                "ZIVO_LLM_KEYS_FILE": str(key_file),
            })
        self.assertEqual(keys, ["pool-key-1", "pool-key-2", "alias-key", "file-key-1", "file-key-2"])

    def test_sticky_failover_cools_rate_limited_and_quota_keys_then_recovers(self):
        clock = _Clock()
        pool = KeyPool(
            ["first-secret-key", "second-secret-key", "third-secret-key"],
            clock=clock, wall_clock=lambda: 1_700_000_000.0,
        )
        first = pool.acquire()
        self.assertEqual(first.index, 0)
        info = pool.record_failure(first.label, 429, {"Retry-After": "30"}, '{"error":{"message":"rate limit reached"}}')
        self.assertEqual(info["kind"], "rate_limit")
        self.assertEqual(info["cooldown_sec"], 30.0)
        second = pool.acquire()
        self.assertEqual(second.index, 1)
        info = pool.record_failure(
            second.label, 429, {},
            '{"error":{"message":"You exceeded your current quota, check your plan and billing details"}}',
        )
        self.assertEqual(info["kind"], "quota")
        self.assertEqual(info["cooldown_sec"], 3600.0)
        third = pool.acquire()
        self.assertEqual(third.index, 2)
        pool.record_success(third.label, status=200)
        # Sticky never reuses key 1 before its 30s Retry-After, then prefers it again.
        self.assertIsNone(pool.acquire(exclude={second.label, third.label}))
        clock.advance(29.5)
        self.assertIsNone(pool.acquire(exclude={third.label}))
        clock.advance(1.0)
        recovered = pool.acquire()
        self.assertEqual(recovered.index, 0)
        pool.record_success(recovered.label)
        snap = pool.snapshot()
        self.assertEqual(snap["total"], 3)
        self.assertEqual(snap["available"], 2)
        self.assertEqual(snap["cooling"], 1)
        self.assertEqual(snap["keys"][0]["state"], "healthy")
        self.assertEqual(snap["keys"][1]["state"], "cooldown")
        self.assertEqual(snap["keys"][1]["reason"], "quota")
        self.assertEqual(snap["keys"][1]["last_error"], "HTTP 429 quota: You exceeded your current quota check your plan and billing details")
        blob = json.dumps(snap)
        for secret in ("first-secret-key", "second-secret-key", "third-secret-key"):
            self.assertNotIn(secret, blob)

    def test_auth_quota_and_transient_classification(self):
        clock = _Clock()
        pool = KeyPool(
            ["key-aaaa", "key-bbbb", "key-cccc", "key-dddd"],
            clock=clock, wall_clock=lambda: 1_700_000_000.0,
            rate_limit_cooldown=45, quota_cooldown=100, auth_cooldown=200, transient_cooldown=5,
        )
        e = pool.acquire()
        info = pool.record_failure(e.label, 401, {}, '{"error":"invalid api key"}')
        self.assertEqual((info["kind"], info["cooldown_sec"]), ("auth", 200.0))
        e = pool.acquire(exclude={e.label})
        info = pool.record_failure(e.label, 402, {}, '{"error":"payment required"}')
        self.assertEqual((info["kind"], info["cooldown_sec"]), ("quota", 100.0))
        e = pool.acquire(exclude={e.label})
        info = pool.record_failure(e.label, 503, {"Retry-After": "7"}, "upstream unavailable")
        self.assertEqual((info["kind"], info["cooldown_sec"]), ("transient", 7.0))
        e = pool.acquire(exclude={e.label})
        info = pool.record_failure(e.label, 429, {}, "slow down")
        self.assertEqual((info["kind"], info["cooldown_sec"]), ("rate_limit", 45.0))
        self.assertIsNone(pool.record_failure(e.label, 400, {}, "bad request"))
        self.assertEqual(pool.reset_cooldowns(), 4)
        self.assertEqual(pool.snapshot()["available"], 4)

    def test_round_robin_and_cooling_retry_after(self):
        clock = _Clock()
        pool = KeyPool(["key-rr-1", "key-rr-2", "key-rr-3"], strategy="round_robin", clock=clock)
        picks = [pool.acquire().index for _ in range(4)]
        self.assertEqual(picks, [0, 1, 2, 0])
        entry = pool.acquire()  # index 1
        self.assertEqual(entry.index, 1)
        pool.record_failure(entry.label, 429, {"Retry-After": "12"}, "rate limited")
        self.assertEqual(pool.next_available_in(), 0.0)  # keys 0 and 2 still healthy
        clock.advance(1)
        self.assertEqual(pool.next_available_in(), 0.0)
        pool.record_failure(pool.acquire().label, 429, {"Retry-After": "12"}, "rate limited")
        pool.record_failure(pool.acquire().label, 429, {"Retry-After": "12"}, "rate limited")
        self.assertIsNone(pool.acquire())
        self.assertAlmostEqual(pool.next_available_in(), 11.0, places=3)

    def test_from_env_reads_strategy_and_cooldowns(self):
        env = {
            "AMR_LINK_API_KEYS": "e-one,e-two",
            "ZIVO_LLM_KEY_STRATEGY": "round_robin",
            "ZIVO_LLM_KEY_RATE_LIMIT_COOLDOWN": "9",
            "ZIVO_LLM_KEY_QUOTA_COOLDOWN": "99",
            "ZIVO_LLM_KEY_AUTH_COOLDOWN": "88",
            "ZIVO_LLM_KEY_TRANSIENT_COOLDOWN": "7",
            "ZIVO_LLM_KEY_MAX_COOLDOWN": "500",
        }
        pool = KeyPool.from_env(env)
        self.assertEqual(pool.strategy, "round_robin")
        self.assertEqual(len(pool), 2)
        e = pool.acquire()
        info = pool.record_failure(e.label, 429, {}, "rate limit")
        self.assertEqual(info["cooldown_sec"], 9.0)
        e2 = pool.acquire()
        info2 = pool.record_failure(e2.label, 402, {}, "")
        self.assertEqual(info2["cooldown_sec"], 99.0)

    def test_retry_after_parsing(self):
        self.assertEqual(llm_keypool.parse_retry_after({"retry-after": "1m30s"}, 0), 90.0)
        self.assertEqual(llm_keypool.parse_retry_after({"x-ratelimit-reset-requests": "6m0s"}, 0), 360.0)
        self.assertAlmostEqual(
            llm_keypool.parse_retry_after({"x-ratelimit-reset": "1000000025"}, 1_000_000_000) or 0, 25.0, places=2)


class _FakeResponse:
    def __init__(self, status=200, headers=None, content=b"", chunks=None):
        self.status_code = status
        self.headers = headers or {"Content-Type": "application/json"}
        self.content = content
        self._chunks = chunks if chunks is not None else ([content] if content else [])
        self.closed = False

    def iter_content(self, chunk_size=8192):
        for chunk in self._chunks:
            yield chunk

    def close(self):
        self.closed = True


class _FakeSession:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def request(self, method, url, headers=None, data=None, stream=False, timeout=None):
        self.calls.append({"method": method, "url": url, "headers": dict(headers or {}), "data": data, "stream": stream})
        return self.handler(self, method, url, headers or {}, data)


class GatewayClientTests(unittest.TestCase):
    def test_network_error_rotates_without_cooling_key(self):
        def handler(session, method, url, headers, data):
            if headers.get("Authorization") == "Bearer key-one":
                raise requests.ConnectionError("connection reset")
            return _FakeResponse(200, content=b'{"ok":true}', chunks=[b'{"ok":true}'])

        session = _FakeSession(handler)
        pool = KeyPool(["key-one", "key-two"])
        client = llm_gateway.GatewayClient(pool, "http://upstream.test/v1", session_factory=lambda: session)
        res = client.forward("POST", "/v1/chat/completions", {"Content-Type": "application/json"}, b'{"x":1}')
        self.assertEqual(res.status, 200)
        self.assertEqual(res.key_label, "key-2-" + llm_keypool._fingerprint("key-two"))
        self.assertEqual(res.attempts, 2)
        self.assertEqual(res.stream.status_code, 200)
        self.assertEqual(session.calls[1]["url"], "http://upstream.test/v1/chat/completions")
        self.assertEqual(session.calls[1]["headers"]["Authorization"], "Bearer key-two")
        snap = pool.snapshot()
        self.assertEqual(snap["available"], 2)
        self.assertEqual(snap["keys"][0]["transient_failures"], 0)
        self.assertEqual(client.stats()["failovers"], 1)
        self.assertEqual(client.stats()["attempts"], 2)

    def test_all_network_failures_return_502(self):
        def handler(session, method, url, headers, data):
            raise requests.Timeout("timed out")

        session = _FakeSession(handler)
        client = llm_gateway.GatewayClient(KeyPool(["key-one", "key-two"]), "http://upstream.test/v1",
                                           session_factory=lambda: session)
        res = client.forward("POST", "/v1/chat/completions", {}, b"{}")
        self.assertEqual(res.status, 502)
        self.assertEqual(res.attempts, 2)
        self.assertEqual(len(session.calls), 2)
        self.assertEqual(client.stats()["upstream_errors"], 1)

    def test_no_keys_and_all_cooling(self):
        empty = llm_gateway.GatewayClient(KeyPool([]), "http://upstream.test/v1")
        res = empty.forward("POST", "/v1/chat/completions", {}, b"{}")
        self.assertEqual(res.status, 503)
        self.assertEqual(json.loads(res.body)["error"]["code"], "no_keys")

        clock = _Clock()
        pool = KeyPool(["key-one"], clock=clock)
        client = llm_gateway.GatewayClient(
            pool, "http://upstream.test/v1",
            session_factory=lambda: _FakeSession(lambda *a: _FakeResponse(
                429, {"Content-Type": "application/json", "Retry-After": "20"},
                b'{"error":{"message":"rate limit reached"}}')),
        )
        first = client.forward("POST", "/v1/chat/completions", {}, b"{}")
        self.assertEqual(first.status, 429)
        self.assertEqual(first.attempts, 1)
        second = client.forward("POST", "/v1/chat/completions", {}, b"{}")
        self.assertEqual(second.status, 429)
        self.assertEqual(second.attempts, 0)
        self.assertEqual(json.loads(second.body)["error"]["code"], "all_keys_cooling")
        self.assertEqual(second.headers.get("Retry-After"), "20")

    def test_client_error_passes_through_without_penalty(self):
        session = _FakeSession(lambda *a: _FakeResponse(400, content=b'{"error":"bad payload"}'))
        pool = KeyPool(["key-one", "key-two"])
        client = llm_gateway.GatewayClient(pool, "http://upstream.test/v1", session_factory=lambda: session)
        res = client.forward("POST", "/v1/chat/completions", {}, b"{}")
        self.assertEqual(res.status, 400)
        self.assertEqual(res.attempts, 1)
        self.assertEqual(len(session.calls), 1)
        self.assertEqual(pool.snapshot()["available"], 2)
        self.assertEqual(pool.acquire().index, 0)


class _FakeUpstream:
    """Scripted OpenAI-compatible upstream recording Authorization headers."""

    def __init__(self, responder):
        self.responder = responder
        self.calls = []
        self.lock = threading.Lock()
        parent = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                call = {
                    "path": self.path,
                    "auth": self.headers.get("Authorization", ""),
                    "body": body,
                    "content_type": self.headers.get("Content-Type", ""),
                    "accept_encoding": self.headers.get("Accept-Encoding", ""),
                }
                with parent.lock:
                    parent.calls.append(call)
                parent.responder(self, call)

            def do_GET(self):
                call = {"path": self.path, "auth": self.headers.get("Authorization", ""), "method": "GET"}
                with parent.lock:
                    parent.calls.append(call)
                parent.responder(self, call)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return "http://127.0.0.1:%d/v1" % self.server.server_address[1]

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def reset(self):
        with self.lock:
            self.calls.clear()


def _send_json(handler, status, payload, headers=None):
    body = json.dumps(payload).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    for k, v in (headers or {}).items():
        handler.send_header(k, v)
    handler.end_headers()
    handler.wfile.write(body)


class GatewayIntegrationTests(unittest.TestCase):
    def setUp(self):
        self._servers = []
        self._gateways = []

    def tearDown(self):
        for gw in self._gateways:
            gw.shutdown()
            gw.server_close()
        for up in self._servers:
            up.close()

    def _start_gateway(self, pool, upstream_url, *, token="", session_factory=None):
        state = llm_gateway.GatewayState(
            pool, upstream_url, token=token, timeout=10, connect_timeout=5,
            session_factory=session_factory,
        )
        server = llm_gateway.make_server(state, "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self._gateways.append(server)
        return server, "http://127.0.0.1:%d" % server.server_address[1]

    def _fake_upstream(self, responder):
        up = _FakeUpstream(responder)
        self._servers.append(up)
        return up

    def test_failover_rotates_on_rate_limit_and_streams_sse(self):
        def responder(handler, call):
            if call["auth"] == "Bearer key-one":
                _send_json(handler, 429, {"error": {"message": "Rate limit reached for requests"}}, {"Retry-After": "20"})
                return
            payload = json.loads(call["body"] or b"{}")
            if payload.get("stream"):
                handler.send_response(200)
                handler.send_header("Content-Type", "text/event-stream")
                handler.send_header("Connection", "close")
                handler.end_headers()
                for part in (b"data: {\"delta\":\"hel\"}\n\n", b"data: {\"delta\":\"lo\"}\n\n", b"data: [DONE]\n\n"):
                    handler.wfile.write(part)
                    handler.wfile.flush()
                handler.close_connection = True
                return
            _send_json(handler, 200, {"choices": [{"message": {"content": "from key two"}}], "usage": {"prompt_tokens": 3}})

        up = self._fake_upstream(responder)
        pool = KeyPool(["key-one", "key-two"])
        server, base = self._start_gateway(pool, up.url)
        resp = requests.post(base + "/v1/chat/completions?trace=1", json={"model": "m", "messages": []}, timeout=5)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["choices"][0]["message"]["content"], "from key two")
        self.assertEqual(resp.headers.get("X-Zivo-LLM-Key"), "key-2-" + llm_keypool._fingerprint("key-two"))
        self.assertEqual(resp.headers.get("X-Zivo-LLM-Attempts"), "2")
        self.assertEqual([c["auth"] for c in up.calls], ["Bearer key-one", "Bearer key-two"])
        self.assertEqual(up.calls[1]["path"], "/v1/chat/completions?trace=1")
        self.assertEqual(up.calls[1]["accept_encoding"], "identity")

        # key-one is cooling, so the next request goes straight to key-two.
        stream = requests.post(base + "/v1/chat/completions", json={"model": "m", "stream": True}, stream=True, timeout=5)
        self.assertEqual(stream.status_code, 200)
        self.assertIn("text/event-stream", stream.headers.get("Content-Type", ""))
        lines = [line for line in stream.iter_lines(decode_unicode=True) if line]
        stream.close()
        self.assertEqual(lines, ['data: {"delta":"hel"}', 'data: {"delta":"lo"}', "data: [DONE]"])
        self.assertEqual(len(up.calls), 3)
        self.assertEqual(up.calls[2]["auth"], "Bearer key-two")
        snap = pool.snapshot()
        self.assertEqual(snap["keys"][0]["state"], "cooldown")
        self.assertEqual(snap["keys"][0]["reason"], "rate_limit")
        self.assertEqual(snap["keys"][1]["state"], "healthy")

    def test_gateway_counts_buffered_and_streaming_usage(self):
        usage = {
            "prompt_tokens": 100,
            "prompt_tokens_details": {"cached_tokens": 80},
            "completion_tokens": 10,
            "total_tokens": 110,
        }

        def responder(handler, call):
            payload = json.loads(call["body"] or b"{}")
            if payload.get("stream"):
                handler.send_response(200)
                handler.send_header("Content-Type", "text/event-stream")
                handler.send_header("Connection", "close")
                handler.end_headers()
                chunk = {"choices": [{"index": 0, "finish_reason": "stop", "delta": {}}], "usage": usage}
                handler.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
                handler.wfile.write(b"data: [DONE]\n\n")
                handler.wfile.flush()
                handler.close_connection = True
                return
            _send_json(handler, 200, {"choices": [{"message": {"content": "ok"}}], "usage": usage})

        up = self._fake_upstream(responder)
        _, base = self._start_gateway(KeyPool(["key-one"]), up.url)
        buffered = requests.post(base + "/v1/chat/completions", json={"model": "m"}, timeout=5)
        self.assertEqual(buffered.status_code, 200)
        stream = requests.post(base + "/v1/chat/completions", json={"model": "m", "stream": True},
                               stream=True, timeout=5)
        self.assertEqual(stream.status_code, 200)
        body = stream.text
        stream.close()
        self.assertIn('"cached_tokens": 80', body)
        stats = requests.get(base + "/status", timeout=5).json()["stats"]
        self.assertEqual(stats["usage_responses"], 2)
        self.assertEqual(stats["prompt_tokens"], 200)
        self.assertEqual(stats["input_tokens"], 0)
        self.assertEqual(stats["cache_read_tokens"], 160)
        self.assertEqual(stats["cache_write_tokens"], 40)
        self.assertEqual(stats["output_tokens"], 20)
        self.assertEqual(stats["cache_hit_rate"], 80.0)

    def test_quota_failover_then_all_cooling_retry_after(self):
        def responder(handler, call):
            if call["auth"] == "Bearer key-one":
                _send_json(handler, 429, {"error": {"message": "You exceeded your current quota, check billing"}})
            else:
                _send_json(handler, 402, {"error": {"message": "payment required"}})

        up = self._fake_upstream(responder)
        pool = KeyPool(["key-one", "key-two"], quota_cooldown=120, rate_limit_cooldown=30)
        _, base = self._start_gateway(pool, up.url)
        first = requests.post(base + "/v1/chat/completions", json={"model": "m"}, timeout=5)
        self.assertEqual(first.status_code, 402)
        self.assertEqual(len(up.calls), 2)
        snap = pool.snapshot()
        self.assertEqual([k["reason"] for k in snap["keys"]], ["quota", "quota"])
        second = requests.post(base + "/v1/chat/completions", json={"model": "m"}, timeout=5)
        self.assertEqual(second.status_code, 429)
        self.assertEqual(second.json()["error"]["code"], "all_keys_cooling")
        self.assertEqual(second.headers.get("Retry-After"), "120")
        self.assertEqual(len(up.calls), 2)

    def test_client_error_is_not_retried(self):
        def responder(handler, call):
            _send_json(handler, 400, {"error": {"message": "bad request"}})

        up = self._fake_upstream(responder)
        pool = KeyPool(["key-one", "key-two"])
        _, base = self._start_gateway(pool, up.url)
        resp = requests.post(base + "/chat/completions", json={"model": "m"}, timeout=5)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.headers.get("X-Zivo-LLM-Attempts"), "1")
        self.assertEqual(len(up.calls), 1)
        self.assertEqual(up.calls[0]["path"], "/v1/chat/completions")
        self.assertEqual(pool.snapshot()["available"], 2)

    def test_gateway_token_and_status_endpoints(self):
        up = self._fake_upstream(lambda handler, call: _send_json(handler, 200, {"ok": True}))
        pool = KeyPool(["key-secret-one", "key-secret-two"])
        state = llm_gateway.GatewayState(pool, up.url, token="gateway-shared-token")
        server = llm_gateway.make_server(state, "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self._gateways.append(server)
        base = "http://127.0.0.1:%d" % server.server_address[1]

        self.assertEqual(requests.get(base + "/healthz", timeout=5).status_code, 200)
        ready = requests.get(base + "/readyz", timeout=5)
        self.assertEqual(ready.status_code, 200)
        self.assertEqual(ready.json()["keys_total"], 2)

        missing = requests.post(base + "/v1/chat/completions", json={"model": "m"}, timeout=5)
        self.assertEqual(missing.status_code, 401)
        wrong = requests.post(base + "/v1/chat/completions", json={"model": "m"},
                              headers={"Authorization": "Bearer nope"}, timeout=5)
        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(len(up.calls), 0)

        good = requests.post(base + "/v1/chat/completions", json={"model": "m"},
                             headers={"Authorization": "Bearer gateway-shared-token"}, timeout=5)
        self.assertEqual(good.status_code, 200)
        self.assertEqual(len(up.calls), 1)
        self.assertEqual(up.calls[0]["auth"], "Bearer key-secret-one")

        status = requests.get(base + "/status", timeout=5)
        self.assertEqual(status.status_code, 200)
        data = status.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["pool"]["total"], 2)
        self.assertEqual(data["pool"]["available"], 2)
        self.assertEqual(data["stats"]["requests"], 1)
        self.assertTrue(data["token_required"])
        blob = json.dumps(data)
        self.assertNotIn("key-secret-one", blob)
        self.assertNotIn("key-secret-two", blob)
        self.assertNotIn("gateway-shared-token", blob)
        for key in data["pool"]["keys"]:
            self.assertRegex(key["id"], r"^key-\d+-[0-9a-f]{8}$")

        reset = requests.post(base + "/admin/reset", headers={"Authorization": "Bearer gateway-shared-token"}, timeout=5)
        self.assertEqual(reset.status_code, 200)
        denied = requests.post(base + "/admin/reset", timeout=5)
        self.assertEqual(denied.status_code, 401)

        empty_server, empty_base = self._start_gateway(KeyPool([]), up.url)
        self.assertEqual(requests.get(empty_base + "/readyz", timeout=5).status_code, 503)
        no_keys = requests.post(empty_base + "/v1/chat/completions", json={"model": "m"}, timeout=5)
        self.assertEqual(no_keys.status_code, 503)
        self.assertEqual(no_keys.json()["error"]["code"], "no_keys")

    def test_network_failure_falls_back_to_next_key_end_to_end(self):
        session = _FakeSession(lambda session, method, url, headers, data: (
            (_ for _ in ()).throw(requests.ConnectionError("refused"))
            if headers.get("Authorization") == "Bearer key-one"
            else _FakeResponse(200, content=b'{"choices":[{"message":{"content":"ok"}}]}',
                               chunks=[b'{"choices":[{"message":{"content":"ok"}}]}'])
        ))
        pool = KeyPool(["key-one", "key-two"])
        _, base = self._start_gateway(pool, "http://127.0.0.1:9/v1", session_factory=lambda: session)
        resp = requests.post(base + "/v1/chat/completions", json={"model": "m"}, timeout=5)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["choices"][0]["message"]["content"], "ok")
        self.assertEqual(resp.headers.get("X-Zivo-LLM-Attempts"), "2")
        self.assertEqual(resp.headers.get("X-Zivo-LLM-Key"), "key-2-" + llm_keypool._fingerprint("key-two"))


class GatewayWiringTests(unittest.TestCase):
    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in (
            "ZIVO_LLM_GATEWAY_URL", "ZIVO_LLM_GATEWAY_TOKEN", "AMR_LINK_API_KEY",
            "AMR_API_KEY", "ZIVO_AMR_API_KEY", "AMR_LINK_API_KEYS",
        )}
        for k in self._saved:
            os.environ.pop(k, None)
        llm_models.invalidate()

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        llm_models.invalidate()

    def test_gateway_env_routes_provider_key_base_url_and_pi_agent_dir(self):
        env = {
            "ZIVO_LLM_GATEWAY_URL": "http://llm-gateway:8788/v1/",
            "ZIVO_LLM_GATEWAY_TOKEN": "gateway-token",
            "AMR_LINK_API_KEY": "upstream-secret",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            for k in ("AMR_API_KEY", "ZIVO_AMR_API_KEY", "AMR_LINK_API_KEYS"):
                os.environ.pop(k, None)
            llm_models.invalidate()
            self.assertTrue(llm_models.gateway_enabled())
            self.assertEqual(llm_models.gateway_url(), "http://llm-gateway:8788/v1")
            self.assertEqual(llm_models.provider_key("amr-link"), "gateway-token")
            self.assertTrue(llm_models.provider_available("amr-link"))
            self.assertEqual(llm_models.provider_base_url("amr-link"), "http://llm-gateway:8788/v1")
            self.assertEqual(llm_models.provider_env("amr-link", "k"),
                             {"AMR_LINK_API_KEY": "k", "PI_CACHE_RETENTION": "long"})

            with tempfile.TemporaryDirectory() as td:
                base = Path(td) / "agent"
                base.mkdir()
                (base / "models.json").write_text(
                    (ROOT / "harness" / "agent" / "models.json").read_text(encoding="utf-8"), encoding="utf-8")
                (base / "settings.json").write_text('{"compaction": {"enabled": true}}', encoding="utf-8")
                (base / "auth.json").write_text("{}", encoding="utf-8")
                target = llm_models.pi_agent_dir(base)
                self.assertNotEqual(target, base)
                # The cache directory is scoped to the current uid so a
                # root-run check can never leave a 0700 directory that blocks
                # the unprivileged worker and makes Pi fall back to the direct
                # provider URL.
                self.assertEqual(target.name.split("-")[:4],
                                 ["zivo", "pi", "agent", str(os.getuid())])
                self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o755)
                self.assertEqual(stat.S_IMODE((target / "models.json").stat().st_mode), 0o644)
                rewritten = json.loads((target / "models.json").read_text(encoding="utf-8"))
                self.assertEqual(rewritten["providers"]["amr-link"]["baseUrl"], "http://llm-gateway:8788/v1")
                self.assertEqual(rewritten["providers"]["amr-link"]["apiKey"], "$AMR_LINK_API_KEY")
                self.assertIs(rewritten["providers"]["amr-link"]["compat"].get("supportsStore"), False)
                self.assertTrue(rewritten["providers"]["amr-link"]["compat"]["promptCacheKeyMode"] == "enabled")
                self.assertTrue((target / "settings.json").is_file())
                self.assertTrue((target / "auth.json").is_file())
                original = json.loads((base / "models.json").read_text(encoding="utf-8"))
                self.assertEqual(original["providers"]["amr-link"]["baseUrl"],
                                 "https://amr-link.open-design.ai/v1")
                self.assertEqual(llm_models.pi_agent_dir(base), target)

            spec = llm_runtime.ModelSpec(provider="amr-link", model="deepseek-v4.1-flash-eco-1214")
            self.assertEqual(llm_runtime._resolve_base_url(spec), "http://llm-gateway:8788/v1")
            self.assertEqual(llm_runtime._resolve_api_key(spec), "gateway-token")
        llm_models.invalidate()

    def test_pi_agent_dir_cache_is_isolated_per_uid(self):
        env = {
            "ZIVO_LLM_GATEWAY_URL": "http://llm-gateway:8788/v1",
            "AMR_LINK_API_KEY": "upstream-secret",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            for k in ("ZIVO_LLM_GATEWAY_TOKEN", "AMR_API_KEY", "ZIVO_AMR_API_KEY", "AMR_LINK_API_KEYS"):
                os.environ.pop(k, None)
            llm_models.invalidate()
            with tempfile.TemporaryDirectory() as td:
                base = Path(td) / "agent"
                base.mkdir()
                (base / "models.json").write_text(
                    (ROOT / "harness" / "agent" / "models.json").read_text(encoding="utf-8"),
                    encoding="utf-8",
                )
                with mock.patch.object(llm_models.os, "getuid", return_value=4242):
                    root_target = llm_models.pi_agent_dir(base)
                worker_target = llm_models.pi_agent_dir(base)
                self.assertNotEqual(root_target, worker_target)
                self.assertIn("-4242-", root_target.name)
                self.assertIn("-%d-" % os.getuid(), worker_target.name)
                self.assertTrue((worker_target / "models.json").is_file())
        llm_models.invalidate()

    def test_pi_agent_dir_recovers_when_cache_target_is_unusable(self):
        env = {
            "ZIVO_LLM_GATEWAY_URL": "http://llm-gateway:8788/v1",
            "AMR_LINK_API_KEY": "upstream-secret",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            for k in ("ZIVO_LLM_GATEWAY_TOKEN", "AMR_API_KEY", "ZIVO_AMR_API_KEY", "AMR_LINK_API_KEYS"):
                os.environ.pop(k, None)
            llm_models.invalidate()
            with tempfile.TemporaryDirectory() as td:
                base = Path(td) / "agent"
                base.mkdir()
                (base / "models.json").write_text(
                    (ROOT / "harness" / "agent" / "models.json").read_text(encoding="utf-8"),
                    encoding="utf-8",
                )
                # Simulate a shared cache path that another uid owns or blocks:
                # the cache cannot be renamed into place, but the worker must
                # still get a gateway-routed directory, never the direct base.
                with mock.patch.object(llm_models.os, "rename", side_effect=PermissionError("root-owned cache")):
                    target = llm_models.pi_agent_dir(base)
                try:
                    self.assertNotEqual(target, base)
                    self.assertTrue(llm_models._agent_dir_uses_gateway(target, "http://llm-gateway:8788/v1"))
                    rewritten = json.loads((target / "models.json").read_text(encoding="utf-8"))
                    self.assertEqual(rewritten["providers"]["amr-link"]["baseUrl"], "http://llm-gateway:8788/v1")
                    self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o755)
                    self.assertEqual(stat.S_IMODE((target / "models.json").stat().st_mode), 0o644)
                finally:
                    import shutil
                    shutil.rmtree(target, ignore_errors=True)

                # A corrupt cached models.json pointing at the direct provider is
                # never trusted as gateway-ready.
                good = llm_models.pi_agent_dir(base)
                try:
                    self.assertTrue(llm_models._agent_dir_uses_gateway(good, "http://llm-gateway:8788/v1"))
                    (good / "models.json").write_text(
                        json.dumps({"providers": {"amr-link": {"baseUrl": "https://amr-link.open-design.ai/v1"}}}),
                        encoding="utf-8",
                    )
                    self.assertFalse(llm_models._agent_dir_uses_gateway(good, "http://llm-gateway:8788/v1"))
                    with mock.patch.object(llm_models.os, "rename", side_effect=PermissionError("target busy")):
                        repaired = llm_models.pi_agent_dir(base)
                    try:
                        self.assertNotEqual(repaired, base)
                        self.assertNotEqual(repaired, good)
                        self.assertTrue(llm_models._agent_dir_uses_gateway(repaired, "http://llm-gateway:8788/v1"))
                    finally:
                        if repaired != good:
                            import shutil
                            shutil.rmtree(repaired, ignore_errors=True)
                finally:
                    import shutil
                    shutil.rmtree(good, ignore_errors=True)
        llm_models.invalidate()

    def test_tutor_harness_never_falls_back_to_direct_agent_dir(self):
        import tutor_harness
        with mock.patch.object(tutor_harness.llm_models, "pi_agent_dir",
                               side_effect=RuntimeError("gateway cache unavailable")):
            with self.assertRaises(RuntimeError):
                tutor_harness._pi_agent_dir()

    def test_gateway_without_token_uses_placeholder_and_direct_mode_unchanged(self):
        with mock.patch.dict(os.environ, {"ZIVO_LLM_GATEWAY_URL": "http://gw:8788/v1"}, clear=False):
            for k in ("ZIVO_LLM_GATEWAY_TOKEN", "AMR_LINK_API_KEY", "AMR_API_KEY", "ZIVO_AMR_API_KEY"):
                os.environ.pop(k, None)
            llm_models.invalidate()
            self.assertEqual(llm_models.provider_key("amr-link"), llm_models.GATEWAY_PLACEHOLDER_KEY)
            self.assertTrue(llm_models.provider_available("amr-link"))
        for k in ("ZIVO_LLM_GATEWAY_URL", "ZIVO_LLM_GATEWAY_TOKEN"):
            os.environ.pop(k, None)
        with mock.patch.dict(os.environ, {"AMR_LINK_API_KEY": "direct-secret"}, clear=False):
            llm_models.invalidate()
            self.assertFalse(llm_models.gateway_enabled())
            self.assertEqual(llm_models.provider_key("amr-link"), "direct-secret")
            self.assertEqual(llm_models.provider_base_url("amr-link"), "https://amr-link.open-design.ai/v1")
            spec = llm_runtime.ModelSpec(provider="amr-link", model="deepseek-v4.1-flash-eco-1214")
            self.assertEqual(llm_runtime._resolve_base_url(spec), "https://amr-link.open-design.ai/v1")
            self.assertEqual(llm_runtime._resolve_api_key(spec), "direct-secret")
            with tempfile.TemporaryDirectory() as td:
                base = Path(td)
                (base / "models.json").write_text('{"providers": {}}', encoding="utf-8")
                self.assertEqual(llm_models.pi_agent_dir(base), base)
        llm_models.invalidate()

    def test_direct_http_adapter_posts_to_gateway_when_configured(self):
        captured = {}

        class _Resp:
            status_code = 200

            def json(self):
                return {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1}}

        class _Sess:
            def post(self, url, headers=None, json=None, timeout=None):
                captured.update(url=url, headers=headers, json=json)
                return _Resp()

        with mock.patch.dict(os.environ, {
            "ZIVO_LLM_GATEWAY_URL": "http://llm-gateway:8788/v1",
            "ZIVO_LLM_GATEWAY_TOKEN": "gw-token",
            "AMR_LINK_API_KEY": "upstream-secret",
        }, clear=False):
            llm_models.invalidate()
            spec = llm_runtime.ModelSpec(provider="amr-link", model="deepseek-v4.1-flash-eco-1214")
            llm_runtime.DirectHttpAdapter(session=_Sess()).run(
                spec, llm_runtime.RuntimeRequest(role="verify_core", prompt="hello"))
        self.assertEqual(captured["url"], "http://llm-gateway:8788/v1/chat/completions")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer gw-token")
        self.assertNotIn("upstream-secret", json.dumps(captured))
        llm_models.invalidate()

    def test_build_state_from_env_and_deploy_configs_wire_gateway(self):
        state = llm_gateway.build_state_from_env({
            "ZIVO_LLM_UPSTREAM_URL": "https://upstream.example/v1",
            "ZIVO_LLM_GATEWAY_TOKEN": "tok",
            "AMR_LINK_API_KEYS": "alpha-key,beta-key",
        })
        self.assertEqual(state.upstream_url, "https://upstream.example/v1")
        self.assertEqual(state.token, "tok")
        self.assertEqual(state.pool.snapshot()["total"], 2)
        self.assertTrue(state.authorized("Bearer tok"))
        self.assertFalse(state.authorized("Bearer other"))

        compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("llm-gateway:", compose)
        self.assertIn("llm_gateway.py", compose)
        self.assertIn("ZIVO_LLM_GATEWAY_URL: 'http://llm-gateway:8788/v1'", compose)
        self.assertGreaterEqual(compose.count("ZIVO_LLM_GATEWAY_URL: 'http://llm-gateway:8788/v1'"), 4)
        self.assertGreaterEqual(compose.count("llm-gateway:\n        condition: service_healthy"), 4)
        workflow = (ROOT / ".github" / "workflows" / "deploy-vps.yml").read_text(encoding="utf-8")
        self.assertIn("AMR_LINK_API_KEYS", workflow)
        self.assertIn("zivo-llm-gateway", workflow)
        self.assertIn("llm gateway verified", workflow)
        self.assertIn("llm gateway wiring verified", workflow)
        self.assertIn("docker compose up -d --no-build --no-deps --remove-orphans llm-gateway", workflow)

        k8s = ROOT / "k8s"
        gateway_values = (k8s / "environments" / "prod" / "llm-gateway-values.yaml").read_text(encoding="utf-8")
        self.assertIn("/app/llm_gateway.py", gateway_values)
        self.assertIn('containerPort: 8788', gateway_values)
        self.assertIn('ZIVO_LLM_GATEWAY_HOST: "0.0.0.0"', gateway_values)
        common = (k8s / "environments" / "prod" / "common-values.yaml").read_text(encoding="utf-8")
        self.assertIn("ZIVO_LLM_GATEWAY_URL: \"http://zivo-llm-gateway.zivo.svc.cluster.local:8788/v1\"", common)
        appset = (k8s / "argocd" / "prod" / "zivo-appset.yaml").read_text(encoding="utf-8")
        self.assertIn("app_name: zivo-llm-gateway", appset)
        self.assertIn("llm-gateway-values.yaml", appset)
        self.assertLess(appset.index("app_name: zivo-llm-gateway"), appset.index("app_name: zivo-app"))
        self.assertLess(appset.index("                - gateway"), appset.index("                - app\n"))
        policies = (k8s / "platform" / "network-policies" / "policies.yaml").read_text(encoding="utf-8")
        self.assertIn("allow-zivo-to-llm-gateway", policies)
        self.assertIn("port: 8788", policies)
        secret = (k8s / "secrets" / "zivo-app-secrets.example.yaml").read_text(encoding="utf-8")
        self.assertIn("AMR_LINK_API_KEYS", secret)
        self.assertIn("ZIVO_LLM_GATEWAY_TOKEN", secret)


if __name__ == "__main__":
    unittest.main(verbosity=2)
