#!/usr/bin/env python3
"""Zivo LLM gateway: OpenAI-compatible reverse proxy with automatic key failover.

Every LLM client (Pi CLI children and direct HTTP adapters) points at this
gateway. The gateway holds the upstream API key pool, injects the selected key
into the upstream Authorization header, and transparently retries the same
request with the next key when the current key is rate-limited (429), out of
quota (402/429 quota body), rejected (401/403) or hitting transient upstream
errors (5xx/network). Cooling keys recover automatically after their cooldown.

Routes:
  POST /v1/chat/completions   (any /v1/* path) -> upstream with key rotation
  GET  /healthz | /livez      liveness
  GET  /readyz                readiness (503 when no keys are configured)
  GET  /status                pool snapshot, fingerprints and counters (no secrets)
  POST /admin/reset           clear all key cooldowns

Configuration:
  ZIVO_LLM_GATEWAY_HOST             bind host (default 127.0.0.1)
  ZIVO_LLM_GATEWAY_PORT             bind port (default 8788)
  ZIVO_LLM_UPSTREAM_URL             upstream base URL (default AMR Link /v1)
  ZIVO_LLM_GATEWAY_TOKEN            optional shared token clients must present
  ZIVO_LLM_GATEWAY_TIMEOUT_SEC      upstream read timeout in seconds (default 600)
  ZIVO_LLM_GATEWAY_CONNECT_TIMEOUT_SEC  upstream connect timeout (default 10)
  plus the key-pool variables documented in llm_keypool.py
"""
from __future__ import annotations

import hmac
import json
import logging
import math
import os
import signal
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Set
from urllib.parse import urlsplit

import requests

import llm_keypool
import llm_usage
from llm_keypool import KeyPool, RETRYABLE_STATUSES

LOG = logging.getLogger("zivo.llm_gateway")
DEFAULT_UPSTREAM_URL = "https://amr-link.open-design.ai/v1"
_MAX_REQUEST_BYTES = 128 * 1024 * 1024
_STREAM_CHUNK = 8192
_HOP_HEADERS = frozenset({
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "content-length",
    "content-encoding", "accept-encoding",
})
_CLIENT_SKIP_HEADERS = frozenset({
    "host", "authorization", "content-length", "connection", "accept-encoding",
    "transfer-encoding", "proxy-authorization", "upgrade", "keep-alive", "te", "trailer",
})


def _error_body(code: str, message: str, **extra: Any) -> bytes:
    payload: Dict[str, Any] = {"error": {"message": message, "type": "llm_gateway_error", "code": code}}
    payload.update(extra)
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


def _response_headers(headers: Any) -> Dict[str, str]:
    """Forward safe upstream response headers, dropping hop-by-hop and length headers."""
    out: Dict[str, str] = {}
    if not headers:
        return out
    try:
        items = list(headers.items())
    except Exception:
        return out
    for key, value in items:
        name = str(key)
        if name.lower() in _HOP_HEADERS:
            continue
        out[name] = str(value)
    return out


def _upstream_headers(client_headers: Mapping[str, str], key: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for name, value in (client_headers or {}).items():
        low = str(name).lower()
        if low in _CLIENT_SKIP_HEADERS:
            continue
        out[str(name)] = str(value)
    out["Authorization"] = "Bearer " + key
    out["Accept-Encoding"] = "identity"
    return out


def _upstream_path(path: str) -> str:
    """Map /v1/foo and /foo request paths onto the upstream base URL path."""
    parts = urlsplit(path or "/")
    rel = parts.path or "/"
    if rel == "/v1":
        rel = "/"
    elif rel.startswith("/v1/"):
        rel = rel[len("/v1"):]
    if ".." in rel.split("/"):
        rel = "/"
    if not rel.startswith("/"):
        rel = "/" + rel
    if parts.query:
        rel = rel + "?" + parts.query
    return rel


def _is_stream_response(resp: Any) -> bool:
    headers = getattr(resp, "headers", None) or {}
    ctype = ""
    try:
        ctype = str(headers.get("Content-Type") or headers.get("content-type") or "").lower()
    except Exception:
        ctype = ""
    return "text/event-stream" in ctype


@dataclass
class ProxyResult:
    status: int
    headers: Dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    stream: Optional[Any] = None
    key_label: str = ""
    attempts: int = 0


class GatewayClient:
    """Key-rotating upstream client shared by the HTTP handler."""

    def __init__(
        self,
        pool: KeyPool,
        upstream_url: str = DEFAULT_UPSTREAM_URL,
        *,
        timeout: float = 600.0,
        connect_timeout: float = 10.0,
        session_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self._pool = pool
        self._upstream = str(upstream_url or DEFAULT_UPSTREAM_URL).rstrip("/")
        self._timeout = max(1.0, float(timeout))
        self._connect_timeout = max(0.5, float(connect_timeout))
        self._session_factory = session_factory or self._build_session
        self._session_instance: Any = None
        self._session_lock = threading.Lock()
        self._stats_lock = threading.Lock()
        self._stats: Dict[str, Any] = {
            "requests": 0,
            "attempts": 0,
            "failovers": 0,
            "upstream_errors": 0,
            "no_key": 0,
            "rate_limited": 0,
            "usage_responses": 0,
            "prompt_tokens": 0,
            "input_tokens": 0,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "output_tokens": 0,
            "reasoning_tokens": 0,
            "total_tokens": 0,
            "cache_hit_rate": 0.0,
        }

    @staticmethod
    def _build_session() -> requests.Session:
        sess = requests.Session()
        adapter = requests.adapters.HTTPAdapter(pool_connections=64, pool_maxsize=64, max_retries=0)
        sess.mount("http://", adapter)
        sess.mount("https://", adapter)
        return sess

    def _session(self) -> Any:
        # One shared session: HTTPAdapter connection pools are thread-safe and
        # keep upstream TLS connections warm across gateway handler threads.
        if self._session_instance is None:
            with self._session_lock:
                if self._session_instance is None:
                    self._session_instance = self._session_factory()
        return self._session_instance

    def _bump(self, name: str, amount: int = 1) -> None:
        with self._stats_lock:
            self._stats[name] = self._stats.get(name, 0) + amount

    def record_usage(self, usage: Any) -> None:
        """Accumulate cache read/write token counters from one upstream usage object."""
        if not isinstance(usage, Mapping) or not usage:
            return
        try:
            summary = llm_usage.normalize_usage(usage, implicit_cache=True)
        except Exception:
            return
        prompt = (int(summary.get("input_tokens") or 0)
                  + int(summary.get("cache_read_tokens") or 0)
                  + int(summary.get("cache_write_tokens") or 0))
        with self._stats_lock:
            self._stats["usage_responses"] = int(self._stats.get("usage_responses") or 0) + 1
            self._stats["prompt_tokens"] = int(self._stats.get("prompt_tokens") or 0) + prompt
            self._stats["input_tokens"] = int(self._stats.get("input_tokens") or 0) + int(summary.get("input_tokens") or 0)
            self._stats["cache_read_tokens"] = int(self._stats.get("cache_read_tokens") or 0) + int(summary.get("cache_read_tokens") or 0)
            self._stats["cache_write_tokens"] = int(self._stats.get("cache_write_tokens") or 0) + int(summary.get("cache_write_tokens") or 0)
            self._stats["output_tokens"] = int(self._stats.get("output_tokens") or 0) + int(summary.get("output_tokens") or 0)
            self._stats["reasoning_tokens"] = int(self._stats.get("reasoning_tokens") or 0) + int(summary.get("reasoning_tokens") or 0)
            self._stats["total_tokens"] = int(self._stats.get("total_tokens") or 0) + int(summary.get("total_tokens") or 0)
            total_prompt = int(self._stats.get("prompt_tokens") or 0)
            read = int(self._stats.get("cache_read_tokens") or 0)
            self._stats["cache_hit_rate"] = round(100.0 * read / total_prompt, 1) if total_prompt else 0.0

    def stats(self) -> Dict[str, Any]:
        with self._stats_lock:
            return dict(self._stats)

    def _finish(self, result: ProxyResult, attempt: int) -> ProxyResult:
        if attempt > 1:
            self._bump("failovers")
        return result

    def forward(self, method: str, path: str, headers: Mapping[str, str], body: bytes) -> ProxyResult:
        self._bump("requests")
        upstream_path = _upstream_path(path)
        tried: Set[str] = set()
        max_attempts = max(1, len(self._pool))
        attempt = 0
        last_result: Optional[ProxyResult] = None

        while attempt < max_attempts:
            entry = self._pool.acquire(exclude=tried)
            if entry is None:
                break
            tried.add(entry.label)
            attempt += 1
            self._bump("attempts")
            url = self._upstream + upstream_path
            req_headers = _upstream_headers(headers, entry.key)
            started = time.monotonic()
            try:
                resp = self._session().request(
                    method,
                    url,
                    headers=req_headers,
                    data=body if body else None,
                    stream=True,
                    timeout=(self._connect_timeout, self._timeout),
                )
            except Exception as exc:
                elapsed_ms = int(round((time.monotonic() - started) * 1000.0))
                err_name = type(exc).__name__
                self._pool.record_network_error(entry.label, err_name)
                LOG.warning(
                    "upstream network error method=%s path=%s key=%s error=%s elapsed_ms=%d attempt=%d",
                    method, urlsplit(path or "/").path, entry.label, err_name, elapsed_ms, attempt,
                )
                last_result = ProxyResult(
                    status=502,
                    headers={"Content-Type": "application/json"},
                    body=_error_body("upstream_unreachable", "LLM gateway could not reach the upstream provider", retryable=True),
                    key_label=entry.label,
                    attempts=attempt,
                )
                continue

            status = int(getattr(resp, "status_code", 502))
            elapsed_ms = int(round((time.monotonic() - started) * 1000.0))
            resp_headers = getattr(resp, "headers", {}) or {}

            if status in RETRYABLE_STATUSES or status >= 500:
                try:
                    raw = resp.content
                except Exception:
                    raw = b""
                finally:
                    close = getattr(resp, "close", None)
                    if callable(close):
                        try:
                            close()
                        except Exception:
                            pass
                if not isinstance(raw, (bytes, bytearray)):
                    raw = str(raw).encode("utf-8", "replace")
                err_bytes = bytes(raw)
                info = self._pool.record_failure(entry.label, status, resp_headers, err_bytes)
                kind = (info or {}).get("kind", "transient")
                if status == 429:
                    self._bump("rate_limited")
                LOG.warning(
                    "upstream rejected key method=%s path=%s key=%s status=%d kind=%s cooldown_sec=%s elapsed_ms=%d attempt=%d",
                    method, urlsplit(path or "/").path, entry.label, status, kind,
                    (info or {}).get("cooldown_sec"), elapsed_ms, attempt,
                )
                last_result = ProxyResult(
                    status=status,
                    headers=_response_headers(resp_headers),
                    body=err_bytes,
                    key_label=entry.label,
                    attempts=attempt,
                )
                continue

            if status >= 400:
                # Request-level client error: pass through without blaming the key.
                try:
                    raw = resp.content
                except Exception:
                    raw = b""
                finally:
                    close = getattr(resp, "close", None)
                    if callable(close):
                        try:
                            close()
                        except Exception:
                            pass
                if not isinstance(raw, (bytes, bytearray)):
                    raw = str(raw).encode("utf-8", "replace")
                LOG.info(
                    "upstream client error method=%s path=%s key=%s status=%d elapsed_ms=%d attempt=%d",
                    method, urlsplit(path or "/").path, entry.label, status, elapsed_ms, attempt,
                )
                return ProxyResult(
                    status=status,
                    headers=_response_headers(resp_headers),
                    body=bytes(raw),
                    key_label=entry.label,
                    attempts=attempt,
                )

            self._pool.record_success(entry.label, status=status)
            LOG.info(
                "upstream ok method=%s path=%s key=%s status=%d elapsed_ms=%d attempt=%d",
                method, urlsplit(path or "/").path, entry.label, status, elapsed_ms, attempt,
            )
            result = ProxyResult(
                status=status,
                headers=_response_headers(resp_headers),
                stream=resp,
                key_label=entry.label,
                attempts=attempt,
            )
            return self._finish(result, attempt)

        if attempt == 0:
            self._bump("no_key")
            total = len(self._pool)
            if total == 0:
                return ProxyResult(
                    status=503,
                    headers={"Content-Type": "application/json"},
                    body=_error_body("no_keys", "LLM gateway has no upstream API keys configured"),
                    attempts=0,
                )
            retry_after = max(1, int(math.ceil(self._pool.next_available_in())))
            return ProxyResult(
                status=429,
                headers={"Content-Type": "application/json", "Retry-After": str(retry_after)},
                body=_error_body("all_keys_cooling", "All LLM API keys are cooling down after upstream limits", retry_after_sec=retry_after),
                attempts=0,
            )

        self._bump("upstream_errors")
        if last_result is None:
            last_result = ProxyResult(
                status=502,
                headers={"Content-Type": "application/json"},
                body=_error_body("upstream_unreachable", "LLM gateway could not complete the upstream request"),
                attempts=attempt,
            )
        else:
            last_result.attempts = attempt
        return self._finish(last_result, attempt)


class _UsageRelayScanner:
    """Observe relayed response bytes and extract the final upstream usage object."""

    def __init__(self, sse: bool, limit: int = 8 * 1024 * 1024) -> None:
        self.sse = bool(sse)
        self.limit = int(limit)
        self.buf = bytearray()
        self.last_usage: Optional[Dict[str, Any]] = None

    @staticmethod
    def _extract(obj: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(obj, dict):
            return None
        usage = obj.get("usage")
        if isinstance(usage, dict) and usage:
            return usage
        response = obj.get("response")
        if isinstance(response, dict):
            nested = response.get("usage")
            if isinstance(nested, dict) and nested:
                return nested
        usage = obj.get("usageMetadata")
        if isinstance(usage, dict) and usage:
            return usage
        return None

    def _scan_sse_line(self, line: bytes) -> None:
        raw = line.strip()
        if not raw.startswith(b"data:"):
            return
        payload = raw[5:].strip()
        if not payload or payload == b"[DONE]":
            return
        if b'"usage"' not in payload and b'"usageMetadata"' not in payload:
            return
        compact = payload.replace(b" ", b"")
        if (b'"usage":null' in compact and b'"usage":{' not in compact
                and b'"usageMetadata"' not in compact and b'"response":{' not in compact):
            return
        try:
            obj = json.loads(payload.decode("utf-8", "replace"))
        except Exception:
            return
        usage = self._extract(obj)
        if usage:
            self.last_usage = usage

    def feed(self, chunk: bytes) -> None:
        if not chunk:
            return
        if self.sse:
            self.buf.extend(chunk)
            while True:
                idx = self.buf.find(b"\n")
                if idx < 0:
                    break
                line = bytes(self.buf[:idx])
                del self.buf[: idx + 1]
                self._scan_sse_line(line)
            if len(self.buf) > self.limit:
                self.buf.clear()
        elif len(self.buf) < self.limit:
            room = self.limit - len(self.buf)
            self.buf.extend(chunk[:room])

    def finish(self) -> Optional[Dict[str, Any]]:
        if self.sse:
            if self.buf.strip():
                self._scan_sse_line(bytes(self.buf))
            self.buf.clear()
            return self.last_usage
        raw = bytes(self.buf).strip()
        self.buf.clear()
        if not raw:
            return None
        try:
            obj = json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            return None
        return self._extract(obj)


class GatewayState:
    """Configuration plus key pool shared across handler threads."""

    def __init__(
        self,
        pool: KeyPool,
        upstream_url: str = DEFAULT_UPSTREAM_URL,
        *,
        token: str = "",
        timeout: float = 600.0,
        connect_timeout: float = 10.0,
        session_factory: Optional[Callable[[], Any]] = None,
        started_at: Optional[float] = None,
    ) -> None:
        self.pool = pool
        self.upstream_url = str(upstream_url or DEFAULT_UPSTREAM_URL).rstrip("/")
        self.token = str(token or "").strip()
        self.started_at = time.time() if started_at is None else float(started_at)
        self.client = GatewayClient(
            pool, self.upstream_url, timeout=timeout, connect_timeout=connect_timeout,
            session_factory=session_factory,
        )

    def authorized(self, authorization_header: Optional[str]) -> bool:
        if not self.token:
            return True
        raw = str(authorization_header or "").strip()
        if raw.lower().startswith("bearer "):
            raw = raw[7:].strip()
        return bool(raw) and hmac.compare_digest(raw, self.token)

    def status(self) -> Dict[str, Any]:
        snap = self.pool.snapshot()
        return {
            "ok": snap["total"] > 0,
            "uptime_sec": round(max(0.0, time.time() - self.started_at), 1),
            "token_required": bool(self.token),
            "pool": snap,
            "stats": self.client.stats(),
        }


class GatewayHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ZivoLLMGateway"
    sys_version = ""

    def log_message(self, fmt: str, *args: Any) -> None:  # pragma: no cover - noise guard
        return

    @property
    def state(self) -> GatewayState:
        return self.server.state  # type: ignore[attr-defined]

    def _send_json(self, status: int, payload: Mapping[str, Any], extra_headers: Optional[Mapping[str, str]] = None) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            self.wfile.write(body)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _read_body(self) -> Optional[bytes]:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None or str(raw_len).strip() == "":
            return b""
        try:
            length = int(str(raw_len).strip())
        except (TypeError, ValueError):
            return None
        if length < 0 or length > _MAX_REQUEST_BYTES:
            return None
        return self.rfile.read(length) if length else b""

    def do_GET(self) -> None:  # noqa: N802
        self._handle()

    def do_POST(self) -> None:  # noqa: N802
        self._handle()

    def do_PUT(self) -> None:  # noqa: N802
        self._handle()

    def do_PATCH(self) -> None:  # noqa: N802
        self._handle()

    def do_DELETE(self) -> None:  # noqa: N802
        self._handle()

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._handle()

    def _handle(self) -> None:
        state = self.state
        route = urlsplit(self.path or "/").path.rstrip("/") or "/"
        if route in ("/healthz", "/livez"):
            self._send_json(200, {"ok": True, "status": "ok"})
            return
        if route == "/readyz":
            snap = state.pool.snapshot()
            ready = snap["total"] > 0
            self._send_json(200 if ready else 503, {
                "ok": ready,
                "keys_total": snap["total"],
                "keys_available": snap["available"],
                "keys_cooling": snap["cooling"],
            })
            return
        if route == "/status" and self.command == "GET":
            self._send_json(200, state.status())
            return
        if route == "/admin/reset" and self.command == "POST":
            if not state.authorized(self.headers.get("Authorization")):
                self._send_json(401, {"ok": False, "error": "invalid LLM gateway token"})
                return
            cleared = state.pool.reset_cooldowns()
            self._send_json(200, {"ok": True, "cleared": cleared, "pool": state.pool.snapshot()})
            return
        if not state.authorized(self.headers.get("Authorization")):
            self._send_json(401, {"error": {"message": "invalid LLM gateway token", "type": "authentication_error"}})
            return
        if self.command not in ("GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
            self._send_json(405, {"error": {"message": "method not allowed", "type": "invalid_request_error"}})
            return
        body = self._read_body()
        if body is None:
            self._send_json(413, {"error": {"message": "request body too large or invalid", "type": "invalid_request_error"}})
            return
        try:
            result = state.client.forward(self.command, self.path or "/", dict(self.headers.items()), body)
        except Exception as exc:  # pragma: no cover - defensive boundary
            LOG.exception("gateway internal error: %s", type(exc).__name__)
            self._send_json(500, {"error": {"message": "LLM gateway internal error", "type": "llm_gateway_error"}})
            return

        if result.stream is not None:
            self._relay_stream(result)
        else:
            self._relay_buffered(result)

    def _relay_stream(self, result: ProxyResult) -> None:
        self.send_response(result.status)
        for name, value in result.headers.items():
            if name.lower() in ("content-length", "transfer-encoding", "connection", "content-encoding"):
                continue
            self.send_header(name, value)
        if "Content-Type" not in result.headers and "content-type" not in result.headers:
            self.send_header("Content-Type", "application/json")
        self.send_header("X-Zivo-LLM-Key", result.key_label)
        self.send_header("X-Zivo-LLM-Attempts", str(result.attempts))
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        stream = result.stream
        ctype = ""
        for name, value in result.headers.items():
            if str(name).lower() == "content-type":
                ctype = str(value or "")
                break
        scanner = _UsageRelayScanner("text/event-stream" in ctype.lower())
        try:
            for chunk in stream.iter_content(chunk_size=_STREAM_CHUNK):
                if not chunk:
                    continue
                scanner.feed(chunk)
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            LOG.info("stream relay ended early: %s", type(exc).__name__)
        finally:
            close = getattr(stream, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass
            usage = scanner.finish()
            if usage:
                self.state.client.record_usage(usage)

    def _relay_buffered(self, result: ProxyResult) -> None:
        if result.body and 200 <= int(result.status) < 300:
            scanner = _UsageRelayScanner(False)
            scanner.feed(result.body)
            usage = scanner.finish()
            if usage:
                self.state.client.record_usage(usage)
        self.send_response(result.status)
        for name, value in result.headers.items():
            if name.lower() in ("content-length", "transfer-encoding", "connection", "content-encoding"):
                continue
            self.send_header(name, value)
        if not any(name.lower() == "content-type" for name in result.headers):
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(result.body)))
        if result.key_label:
            self.send_header("X-Zivo-LLM-Key", result.key_label)
            self.send_header("X-Zivo-LLM-Attempts", str(result.attempts))
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        if result.body:
            try:
                self.wfile.write(result.body)
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass


class GatewayServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple, state: GatewayState) -> None:
        self.state = state
        super().__init__(address, GatewayHandler)


def make_server(state: GatewayState, host: str = "127.0.0.1", port: int = 8788) -> GatewayServer:
    return GatewayServer((host, int(port)), state)


def build_state_from_env(env: Optional[Mapping[str, str]] = None) -> GatewayState:
    src: Mapping[str, str] = os.environ if env is None else env
    upstream = str(src.get("ZIVO_LLM_UPSTREAM_URL") or DEFAULT_UPSTREAM_URL).strip() or DEFAULT_UPSTREAM_URL
    token = str(src.get("ZIVO_LLM_GATEWAY_TOKEN") or "").strip()
    try:
        timeout = float(src.get("ZIVO_LLM_GATEWAY_TIMEOUT_SEC") or 600.0)
    except (TypeError, ValueError):
        timeout = 600.0
    try:
        connect_timeout = float(src.get("ZIVO_LLM_GATEWAY_CONNECT_TIMEOUT_SEC") or 10.0)
    except (TypeError, ValueError):
        connect_timeout = 10.0
    pool = KeyPool.from_env(src)
    return GatewayState(pool, upstream, token=token, timeout=timeout, connect_timeout=connect_timeout)


def main() -> int:
    logging.basicConfig(
        level=str(os.environ.get("ZIVO_LLM_GATEWAY_LOG_LEVEL") or "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    try:
        import llm_models
        llm_models.load_env_file()
    except Exception:
        pass
    host = str(os.environ.get("ZIVO_LLM_GATEWAY_HOST") or "127.0.0.1").strip() or "127.0.0.1"
    try:
        port = int(os.environ.get("ZIVO_LLM_GATEWAY_PORT") or "8788")
    except (TypeError, ValueError):
        port = 8788
    state = build_state_from_env(os.environ)
    server = make_server(state, host, port)
    snap = state.pool.snapshot()
    LOG.info(
        "Zivo LLM gateway listening on http://%s:%d upstream=%s keys=%d (%s) strategy=%s",
        host, port, state.upstream_url, snap["total"],
        ", ".join(k["id"] for k in snap["keys"]) or "none", snap["strategy"],
    )
    if snap["total"] == 0:
        LOG.warning("No upstream API keys configured; /readyz will report 503 until keys are provided")
    stop = threading.Event()

    def _request_stop(signum: int, _frame: Any) -> None:
        if stop.is_set():
            return
        stop.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    try:
        signal.signal(signal.SIGTERM, _request_stop)
        signal.signal(signal.SIGINT, _request_stop)
    except ValueError:
        pass
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.server_close()
        LOG.info("Zivo LLM gateway stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
