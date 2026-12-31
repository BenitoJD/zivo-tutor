#!/usr/bin/env python3
"""Provider-agnostic LLM runtime adapter and per-role router for Zivo.

Keeps Pi (tutor_harness) as one backend while allowing stateless isolated roles
(such as verification, oral grading, hints, and critic checks) to run against
any OpenAI-compatible HTTP endpoint, local model server, or independent verifier
provider with circuit breaking and automatic fallback.
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol, Sequence, Tuple

import requests

import llm_cache
import llm_usage


@dataclass(frozen=True)
class ModelSpec:
    provider: str
    model: str
    api_style: str = "openai_compat"  # openai_compat | pi_cli
    base_url: str = ""
    api_key_env: str = ""
    context_window: int = 128000
    max_output: int = 4096
    supports_reasoning: bool = False
    supports_json_schema: bool = False
    supports_tools: bool = True


@dataclass
class RuntimeRequest:
    role: str
    prompt: str
    system_prompt: str = ""
    thinking: str = "low"
    timeout_sec: float = 60.0
    max_tokens: int = 4096
    temperature: float = 0.0
    json_mode: bool = False
    cancel_event: Any = None
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class RuntimeResult:
    text: str
    provider: str
    model: str
    latency_ms: int
    usage: Dict[str, Any] = field(default_factory=dict)
    cache: Dict[str, Any] = field(default_factory=dict)
    structured_json: Optional[Dict[str, Any]] = None
    stop_reason: str = "stop"
    fallback_used: bool = False


class RuntimeAdapter(Protocol):
    name: str

    def is_available(self, spec: ModelSpec) -> bool:
        ...

    def run(self, spec: ModelSpec, request: RuntimeRequest) -> RuntimeResult:
        ...


class CircuitBreaker:
    """Thread-safe per-provider circuit breaker for 429/5xx/outage protection."""

    def __init__(self, failure_threshold: int = 3, cooldown_sec: float = 60.0) -> None:
        self._threshold = max(1, int(failure_threshold))
        self._cooldown = max(1.0, float(cooldown_sec))
        self._lock = threading.Lock()
        self._failures: Dict[str, int] = {}
        self._open_until: Dict[str, float] = {}

    def allow(self, key: str, now: Optional[float] = None) -> bool:
        t = time.monotonic() if now is None else float(now)
        with self._lock:
            until = self._open_until.get(key, 0.0)
            if until <= t:
                if key in self._open_until:
                    self._open_until.pop(key, None)
                    self._failures[key] = 0
                return True
            return False

    def record_success(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
            self._open_until.pop(key, None)

    def record_failure(self, key: str, now: Optional[float] = None) -> bool:
        t = time.monotonic() if now is None else float(now)
        with self._lock:
            count = self._failures.get(key, 0) + 1
            self._failures[key] = count
            if count >= self._threshold:
                self._open_until[key] = t + self._cooldown
                return True
            return False

    def snapshot(self) -> Dict[str, Any]:
        t = time.monotonic()
        with self._lock:
            return {
                "open": {k: round(v - t, 1) for k, v in self._open_until.items() if v > t},
                "failures": dict(self._failures),
            }


_DEFAULT_BREAKER = CircuitBreaker()


def _parse_json_object(raw: Any) -> Optional[Dict[str, Any]]:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)
    if text.startswith("{") and text.endswith("}"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    dec = json.JSONDecoder()
    idx = 0
    while True:
        start = text.find("{", idx)
        if start < 0:
            break
        try:
            obj, end = dec.raw_decode(text, start)
            if isinstance(obj, dict):
                return obj
            idx = end
        except Exception:
            idx = start + 1
    return None


def _resolve_api_key(spec: ModelSpec) -> str:
    if spec.api_key_env:
        val = os.environ.get(spec.api_key_env, "").strip()
        if val:
            return val
    prov = spec.provider.lower().replace("-", "_")
    if prov in ("amr_link", "amr", "amr-link", "open_design", "opendesign"):
        try:
            import llm_models
            if llm_models.gateway_enabled():
                return llm_models.provider_key(spec.provider) or llm_models.GATEWAY_PLACEHOLDER_KEY
        except Exception:
            pass
    candidates = [
        "ZIVO_%s_API_KEY" % prov.upper(),
        "%s_API_KEY" % prov.upper(),
    ]
    if prov in ("amr_link", "amr", "amr-link", "open_design", "opendesign"):
        candidates = ["AMR_LINK_API_KEY", "AMR_API_KEY", "ZIVO_AMR_API_KEY"]
    elif prov in ("command_code", "commandcode"):
        candidates = ["CMD_API_KEY", "COMMANDCODE_API_KEY", "ZIVO_CMD_API_KEY"]
    elif prov in ("opencode_go", "opencode"):
        candidates = ["OPENCODE_API_KEY"]
    elif prov in ("openai", "openai_compat"):
        candidates = ["OPENAI_API_KEY", "ZIVO_VERIFIER_API_KEY"]
    elif prov == "anthropic":
        candidates = ["ANTHROPIC_API_KEY"]
    elif prov in ("google", "gemini"):
        candidates = ["GEMINI_API_KEY", "GOOGLE_API_KEY"]
    for name in candidates:
        val = os.environ.get(name, "").strip()
        if val:
            return val
    return ""


def _resolve_base_url(spec: ModelSpec) -> str:
    if spec.base_url:
        return spec.base_url.rstrip("/")
    prov = spec.provider.lower()
    if prov in ("amr-link", "amr_link", "amr", "open_design", "opendesign"):
        try:
            import llm_models
            gw = llm_models.gateway_url()
            if gw:
                return gw
        except Exception:
            pass
    defaults = {
        "amr-link": "https://amr-link.open-design.ai/v1",
        "openai": "https://api.openai.com/v1",
        "command-code": "https://api.commandcode.ai/provider/v1",
        "deepinfra": "https://api.deepinfra.com/v1/openai",
        "openrouter": "https://openrouter.ai/api/v1",
        "ollama": "http://127.0.0.1:11434/v1",
        "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    }
    return defaults.get(prov, "").rstrip("/")


_DIRECT_PRIME_LOCK = threading.Lock()
_DIRECT_PRIME_STATE: Dict[str, Dict[str, Any]] = {}


def _maybe_prime_direct_cache(
    spec: ModelSpec,
    request: RuntimeRequest,
    base_url: str,
    headers: Dict[str, str],
    payload: Dict[str, Any],
) -> None:
    """Prime AMR Link's block cache for a direct role's invariant prompt prefix."""
    if not llm_cache.prime_enabled():
        return
    if str(spec.provider or "").lower() != "amr-link":
        return
    primer = llm_cache.static_prefix(request.role, str(request.prompt or ""))
    if not primer or len(primer.strip()) < 40:
        return
    cache_key = str(payload.get("prompt_cache_key") or "").strip()
    if not cache_key:
        return
    try:
        import tenant

        schema = tenant.current_schema()
    except Exception:
        schema = "public"
    system_prompt = str(request.system_prompt or "")
    basis = "\n".join((
        schema, str(request.role or ""), str(spec.provider or ""), str(spec.model or ""),
        base_url, system_prompt, primer,
    ))
    key = hashlib.sha256(basis.encode("utf-8")).hexdigest()
    now = time.time()
    ttl = llm_cache.prime_ttl_sec()
    with _DIRECT_PRIME_LOCK:
        entry = _DIRECT_PRIME_STATE.get(key)
        if entry:
            at = float(entry.get("at") or 0.0)
            status = str(entry.get("status") or "")
            if status == "running" and now - at < 180.0:
                return
            if status == "done" and now - at < ttl:
                return
            if status == "failed" and now - at < 300.0:
                return
        _DIRECT_PRIME_STATE[key] = {"status": "running", "at": now}
    primer_payload = dict(payload)
    messages: List[Dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": primer})
    primer_payload["messages"] = messages
    primer_payload.pop("response_format", None)
    primer_payload["stream"] = False
    primer_payload["max_tokens"] = 16
    timeout = max(5.0, min(float(llm_cache.prime_timeout_sec()), 120.0))

    def _worker() -> None:
        ok = False
        try:
            resp = requests.post(
                base_url.rstrip("/") + "/chat/completions",
                headers=dict(headers),
                json=primer_payload,
                timeout=(min(10.0, timeout), timeout),
            )
            ok = 200 <= int(getattr(resp, "status_code", 500)) < 300
        except Exception:
            ok = False
        with _DIRECT_PRIME_LOCK:
            _DIRECT_PRIME_STATE[key] = {"status": "done" if ok else "failed", "at": time.time()}

    try:
        ctx = contextvars.copy_context()
        threading.Thread(
            target=lambda: ctx.run(_worker),
            name="zivo-direct-cache-prime",
            daemon=True,
        ).start()
    except Exception:
        with _DIRECT_PRIME_LOCK:
            _DIRECT_PRIME_STATE.pop(key, None)


class DirectHttpAdapter:
    """Stateless OpenAI-compatible HTTP chat completions adapter."""

    name = "http"

    def __init__(self, session: Optional[requests.Session] = None) -> None:
        self._session = session or requests.Session()

    def is_available(self, spec: ModelSpec) -> bool:
        if not spec.model or not _resolve_base_url(spec):
            return False
        if spec.provider.lower() == "ollama":
            return True
        return bool(_resolve_api_key(spec))

    def run(self, spec: ModelSpec, request: RuntimeRequest) -> RuntimeResult:
        if request.cancel_event is not None and request.cancel_event.is_set():
            raise RuntimeError("runtime request cancelled")
        base_url = _resolve_base_url(spec)
        if not base_url:
            raise RuntimeError("no base_url configured for provider %s" % spec.provider)
        key = _resolve_api_key(spec)
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = "Bearer " + key
        messages: List[Dict[str, str]] = []
        if request.system_prompt:
            messages.append({"role": "system", "content": request.system_prompt})
        messages.append({"role": "user", "content": request.prompt})
        payload: Dict[str, Any] = {
            "model": spec.model,
            "messages": messages,
            "max_tokens": max(64, min(int(request.max_tokens or spec.max_output), spec.max_output)),
            "temperature": float(request.temperature),
        }
        if request.json_mode and spec.supports_json_schema:
            payload["response_format"] = {"type": "json_object"}
        if spec.provider.lower() == "amr-link":
            try:
                import llm_models

                cache_key = str(request.metadata.get("prompt_cache_key") or "").strip()
                if not cache_key:
                    cache_key = llm_models.cache_session_id(
                        request.role or "runtime", provider=spec.provider,
                        model=spec.model, system=request.system_prompt,
                    )
                payload["prompt_cache_key"] = cache_key
                payload["prompt_cache_retention"] = "24h"
            except Exception:
                pass
        timeout = max(1.0, float(request.timeout_sec or 60.0))
        _maybe_prime_direct_cache(spec, request, base_url, headers, payload)
        started = time.monotonic()
        resp = self._session.post(
            base_url + "/chat/completions",
            headers=headers,
            json=payload,
            timeout=(min(10.0, timeout), timeout),
        )
        elapsed_ms = int(round((time.monotonic() - started) * 1000.0))
        if resp.status_code >= 400:
            raise RuntimeError("provider %s HTTP %d: %s" % (spec.provider, resp.status_code, resp.text[:240]))
        data = resp.json()
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise RuntimeError("provider %s returned no choices" % spec.provider)
        first = choices[0] if isinstance(choices[0], dict) else {}
        msg = first.get("message") if isinstance(first.get("message"), dict) else {}
        text = str(msg.get("content") or "")
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        cache = llm_usage.normalize_usage(usage, implicit_cache=True) if usage else dict(llm_usage.normalize_usage({}))
        try:
            import diagram_harness
            diagram_harness.record_pi_summary(cache, elapsed_ms / 1000.0, role=request.role or "direct")
        except Exception:
            pass
        parsed = _parse_json_object(text) if request.json_mode else None
        return RuntimeResult(
            text=text,
            provider=spec.provider,
            model=spec.model,
            latency_ms=elapsed_ms,
            usage=dict(usage),
            cache=cache,
            structured_json=parsed,
            stop_reason=str(first.get("finish_reason") or "stop"),
        )


class PiCliAdapter:
    """Adapter wrapping Zivo's existing Pi CLI isolated learning-coach runner."""

    name = "pi_cli"

    def is_available(self, spec: ModelSpec) -> bool:
        try:
            import tutor_harness
            return bool(tutor_harness.pi_learning_coach_available())
        except Exception:
            return False

    def run(self, spec: ModelSpec, request: RuntimeRequest) -> RuntimeResult:
        import tutor_harness
        if request.system_prompt and hasattr(tutor_harness, "set_learning_coach_system_prompt"):
            tutor_harness.set_learning_coach_system_prompt(request.system_prompt)
        started = time.monotonic()
        kwargs: Dict[str, Any] = {"thinking": request.thinking}
        if request.timeout_sec and request.timeout_sec > 0:
            kwargs["timeout"] = float(request.timeout_sec)
        if request.cancel_event is not None:
            kwargs["cancel_event"] = request.cancel_event
        res = tutor_harness.run_learning_coach(request.prompt, **kwargs)
        elapsed_ms = int(round((time.monotonic() - started) * 1000.0))
        cache: Dict[str, Any] = {}
        if isinstance(res, dict):
            text = str(res.get("text") or res.get("reply") or "")
            usage = res.get("usage") if isinstance(res.get("usage"), dict) else {}
            summary = res.get("cache")
            if isinstance(summary, dict) and summary:
                cache = llm_usage.normalize_usage(summary, implicit_cache=False)
            elif usage:
                cache = llm_usage.normalize_usage(usage, implicit_cache=True)
        else:
            text = str(res or "")
            usage = {}
        if not cache:
            cache = dict(llm_usage.normalize_usage({}))
        parsed = _parse_json_object(text) if request.json_mode else None
        return RuntimeResult(
            text=text,
            provider=spec.provider or "amr-link",
            model=spec.model or "deepseek-v4.1-flash-eco-1214",
            latency_ms=elapsed_ms,
            usage=dict(usage),
            cache=cache,
            structured_json=parsed,
        )


class ModelRouter:
    """Routes roles across ordered fallback chains with circuit breaking."""

    def __init__(
        self,
        chains: Optional[Dict[str, Sequence[ModelSpec]]] = None,
        adapters: Optional[Dict[str, RuntimeAdapter]] = None,
        breaker: Optional[CircuitBreaker] = None,
    ) -> None:
        self._chains: Dict[str, List[ModelSpec]] = {k: list(v) for k, v in (chains or {}).items()}
        self._adapters: Dict[str, RuntimeAdapter] = dict(adapters or {
            "openai_compat": DirectHttpAdapter(),
            "pi_cli": PiCliAdapter(),
        })
        self._breaker = breaker or _DEFAULT_BREAKER

    def register_chain(self, role: str, specs: Sequence[ModelSpec]) -> None:
        self._chains[str(role)] = list(specs)

    def chain_for(self, role: str) -> List[ModelSpec]:
        if role in self._chains and self._chains[role]:
            return list(self._chains[role])
        return list(self._chains.get("default") or [])

    def execute(self, request: RuntimeRequest) -> RuntimeResult:
        chain = self.chain_for(request.role)
        if not chain:
            raise RuntimeError("no model chain configured for role %r" % (request.role,))
        errors: List[str] = []
        for idx, spec in enumerate(chain):
            bkey = "%s|%s" % (spec.provider, spec.model)
            if not self._breaker.allow(bkey):
                errors.append("%s: circuit open" % bkey)
                continue
            adapter = self._adapters.get(spec.api_style)
            if adapter is None:
                errors.append("%s: unknown adapter %s" % (bkey, spec.api_style))
                continue
            if not adapter.is_available(spec):
                errors.append("%s: unavailable" % bkey)
                continue
            try:
                res = adapter.run(spec, request)
                self._breaker.record_success(bkey)
                res.fallback_used = idx > 0
                return res
            except Exception as exc:
                self._breaker.record_failure(bkey)
                errors.append("%s: %s" % (bkey, exc))
        raise RuntimeError("all providers failed for role %r: %s" % (request.role, "; ".join(errors)))


def env_verifier_spec() -> Optional[ModelSpec]:
    """Optional direct verifier path, always forced onto AMR Link DeepSeek Eco."""
    trigger = os.environ.get("ZIVO_VERIFY_VERIFIER_MODEL", "").strip()
    if not trigger:
        return None
    import llm_models

    sel = llm_models.active_selection()
    return ModelSpec(
        provider=sel["provider"],
        model=sel["model"],
        api_style="openai_compat",
        base_url="",
        api_key_env="",
        supports_json_schema=True,
    )


def default_router() -> ModelRouter:
    import llm_models

    sel = llm_models.active_selection()
    pi_fallback = ModelSpec(provider=sel["provider"], model=sel["model"], api_style="pi_cli")
    chains: Dict[str, List[ModelSpec]] = {"default": [pi_fallback]}
    verifier = env_verifier_spec()
    if verifier is not None:
        chains["verify_verifier"] = [verifier, pi_fallback]
    else:
        chains["verify_verifier"] = [pi_fallback]
    return ModelRouter(chains=chains)


def run_json_role(
    role: str,
    system_prompt: str,
    prompt: str,
    *,
    thinking: str = "high",
    timeout: float = 60.0,
    cancel_event: Any = None,
    router: Optional[ModelRouter] = None,
) -> Optional[Dict[str, Any]]:
    """Run one role expecting a JSON object, tagging _verifier metadata."""
    rt = router or default_router()
    res = rt.execute(RuntimeRequest(
        role=role,
        prompt=prompt,
        system_prompt=system_prompt,
        thinking=thinking,
        timeout_sec=timeout,
        json_mode=True,
        cancel_event=cancel_event,
    ))
    parsed = res.structured_json if isinstance(res.structured_json, dict) else _parse_json_object(res.text)
    if not isinstance(parsed, dict):
        return None
    out = dict(parsed)
    out["_verifier"] = "%s:%s" % (res.provider, res.model)
    out["_latency_ms"] = res.latency_ms
    out["_fallback_used"] = res.fallback_used
    if res.usage:
        out["_usage"] = dict(res.usage)
    if res.cache:
        out["_cache"] = dict(res.cache)
    return out


def circuit_snapshot() -> Dict[str, Any]:
    return _DEFAULT_BREAKER.snapshot()
