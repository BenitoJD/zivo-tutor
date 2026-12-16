#!/usr/bin/env python3
"""Pi RPC tutor runtime: Zivo's only LLM path.

Every learner turn is a real Pi coding-agent run (https://pi.dev):
  * one-shot Pi RPC process per turn, resuming a persistent Pi session per
    Zivo conversation (Pi owns the transcript; no direct provider calls here);
  * Pi's default coding persona is replaced by Zivo's tutor policy via
    --system-prompt; tools, skills, MCP, extensions and context files are off;
  * Pi's built-in opencode-go provider/model and the tracked models.json cache
    scope are used; the API key is handed to the child via OPENCODE_API_KEY;
  * JSONL events give assistant text, stop reason and exact token/cache usage.
Diagrams then run through Pi's diagram illustrator harness, also via Pi only.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Dict, Optional

from diagram_harness import (
    AGENT_DIR, AUTH_FILE, DEFAULT_MODEL, DEFAULT_PROVIDER, DEFAULT_THINKING,
    HARNESS, PI_BIN, _record_pi_usage, summarize_pi_usage,
)

TUTOR_WORK = HARNESS / "work" / "tutor"
TUTOR_SESSIONS = TUTOR_WORK / "sessions"
SYSTEM_FILE = TUTOR_WORK / "system.md"
TUTOR_SESSION_TTL = int(os.environ.get("ZIVO_TUTOR_SESSION_TTL", str(24 * 3600)))
THINKING_LEVELS = ("off", "minimal", "low", "medium", "high", "xhigh", "max")

_SYSTEM_LOCK = threading.Lock()
_PRUNE_LOCK = threading.Lock()
_last_prune = 0.0
_SID_LOCKS = {}
_SID_GUARD = threading.Lock()

def _sid_lock(pi_sid: str) -> threading.Lock:
    with _SID_GUARD:
        lk = _SID_LOCKS.get(pi_sid)
        if lk is None:
            lk = threading.Lock(); _SID_LOCKS[pi_sid] = lk
        return lk


def pi_session_id(sid: str) -> str:
    """Stable safe Pi session id for a Zivo conversation id."""
    return "zivo_" + hashlib.sha256(str(sid).encode("utf-8")).hexdigest()[:32]


def set_system_prompt(text: str) -> None:
    """Write Zivo's static tutor policy; Pi receives this as --system-prompt."""
    if not isinstance(text, str) or len(text.strip()) < 40:
        raise ValueError("tutor system prompt is empty")
    with _SYSTEM_LOCK:
        TUTOR_WORK.mkdir(parents=True, exist_ok=True)
        TUTOR_SESSIONS.mkdir(parents=True, exist_ok=True)
        try:
            if SYSTEM_FILE.exists() and SYSTEM_FILE.read_text(encoding="utf-8") == text:
                return
        except Exception:
            pass
        tmp = SYSTEM_FILE.with_suffix(".md.tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(SYSTEM_FILE)


def _api_key() -> str:
    with open(AUTH_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    key = (data.get("opencode-go") or {}).get("key") or ""
    if not key:
        raise RuntimeError("opencode-go key missing from ~/.local/share/opencode/auth.json")
    return key


def pi_tutor_available() -> bool:
    try:
        return bool(PI_BIN.exists() and SYSTEM_FILE.exists() and _api_key())
    except Exception:
        return False


def prune_tutor_sessions(force: bool = False) -> None:
    """Delete old Pi tutor session files (ignored runtime data) after TTL."""
    global _last_prune
    now = time.time()
    with _PRUNE_LOCK:
        if not force and now - _last_prune < 60:
            return
        _last_prune = now
        try:
            if TUTOR_SESSIONS.exists():
                for p in TUTOR_SESSIONS.iterdir():
                    try:
                        if p.is_file() and now - p.stat().st_mtime > TUTOR_SESSION_TTL:
                            p.unlink(missing_ok=True)
                    except Exception:
                        pass
        except Exception:
            pass


def _drain_stderr(proc: subprocess.Popen, sink: deque) -> None:
    try:
        while True:
            line = proc.stderr.readline()
            if not line:
                break
            sink.append(line.decode("utf-8", "replace").rstrip())
    except Exception:
        pass


def _clean_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:300]


def run_tutor_turn(sid: str, message: str, thinking: str = "max", on_progress=None) -> Dict[str, Any]:
    """Run one learner turn entirely inside Pi; return reply + usage + timings.

    The Pi process loads the persisted Pi session for this conversation via
    --session-id (creating it on first use), appends this user message, runs the
    model, then exits. Pi owns conversation memory; the server keeps no transcript.
    """
    if not pi_tutor_available():
        raise RuntimeError("Pi tutor unavailable (Pi binary, tutor prompt, or provider key missing)")
    if thinking not in THINKING_LEVELS:
        thinking = "max"
    prune_tutor_sessions()
    TUTOR_WORK.mkdir(parents=True, exist_ok=True)
    TUTOR_SESSIONS.mkdir(parents=True, exist_ok=True)
    pi_sid = pi_session_id(sid)
    lock = _sid_lock(pi_sid)
    # Serialize turns per conversation so two Pi processes never write one session file.
    with lock:
        return _run_tutor_turn_locked(sid, pi_sid, message, thinking, on_progress=on_progress)

def _run_tutor_turn_locked(sid: str, pi_sid: str, message: str, thinking: str, on_progress=None) -> Dict[str, Any]:
    env = os.environ.copy()
    env["OPENCODE_API_KEY"] = _api_key()
    env["PI_OFFLINE"] = "1"
    cmd = [
        str(PI_BIN),
        "--agent-dir", str(AGENT_DIR),
        "--mode", "rpc",
        "--session-dir", str(TUTOR_SESSIONS),
        "--session-id", pi_sid,
        "--provider", DEFAULT_PROVIDER,
        "--model", DEFAULT_MODEL,
        "--thinking", thinking,
        "--no-tools",
        "--no-skills",
        "--system-prompt", str(SYSTEM_FILE),
        "--no-mcp", "--no-extensions",
        "--no-context-files", "--no-prompt-templates", "--no-themes",
        "--offline",
    ]
    t0 = time.time()
    proc = subprocess.Popen(cmd, cwd=str(TUTOR_WORK), env=env, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=False, bufsize=0, start_new_session=True)
    err_lines = deque(maxlen=80)
    err_thread = threading.Thread(target=_drain_stderr, args=(proc, err_lines), daemon=True)
    err_thread.start()
    usage = None
    texts = []
    events = 0
    first_sec = None
    prompt_ok = False
    prompt_error = ""
    settled = False
    aborted = False
    last_stop = None
    last_error = None

    def accumulate(u: Dict[str, Any]) -> None:
        nonlocal usage
        if not isinstance(u, dict) or not u:
            return
        if usage is None:
            usage = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0,
                     "reasoning": 0, "totalTokens": 0, "cost_total": 0.0}
        usage["input"] += int(u.get("input") or 0)
        usage["output"] += int(u.get("output") or 0)
        usage["cacheRead"] += int(u.get("cacheRead") or 0)
        usage["cacheWrite"] += int(u.get("cacheWrite") or 0)
        usage["reasoning"] += int(u.get("reasoning") or 0)
        usage["totalTokens"] += int(u.get("totalTokens") or 0)
        c = u.get("cost") or {}
        try:
            usage["cost_total"] += float(c.get("total") or 0.0) if isinstance(c, dict) else 0.0
        except Exception:
            pass

    def emit_progress(ev: Dict[str, Any]) -> None:
        if on_progress is None:
            return
        try:
            on_progress(ev)
        except Exception:
            pass

    try:
        def send(obj: Dict[str, Any]) -> None:
            proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
            proc.stdin.flush()

        # Per-turn effort override, then the prompt (Pi processes stdin in order).
        send({"id": "think", "type": "set_thinking_level", "level": thinking})
        send({"id": "prompt", "type": "prompt", "message": message})

        while True:
            line = proc.stdout.readline()
            if not line:
                break
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line.decode("utf-8", "replace"))
            except Exception:
                continue
            if not isinstance(ev, dict):
                continue
            events += 1
            typ = ev.get("type")
            if first_sec is None and typ == "message_update":
                ae = ev.get("assistantMessageEvent") or {}
                if ae.get("type") in ("text_start", "text_delta", "thinking_start", "thinking_delta"):
                    first_sec = round(time.time() - t0, 2)
            elif first_sec is None and typ == "message_start":
                if (ev.get("message") or {}).get("role") == "assistant":
                    first_sec = round(time.time() - t0, 2)
            if typ == "message_update":
                ae = ev.get("assistantMessageEvent") or {}
                aet = ae.get("type")
                if aet == "thinking_start":
                    emit_progress({"type": "phase", "phase": "thinking"})
                elif aet == "thinking_delta":
                    delta = ae.get("delta") or ae.get("text") or ae.get("content") or ""
                    if delta:
                        emit_progress({"type": "thinking", "delta": str(delta)})
                elif aet == "text_start":
                    emit_progress({"type": "phase", "phase": "writing"})
                elif aet == "text_delta":
                    delta = ae.get("delta") or ""
                    if delta:
                        emit_progress({"type": "answer", "chars": len(str(delta))})
            elif typ == "response":
                if ev.get("command") == "prompt" or ev.get("id") == "prompt":
                    if ev.get("success"):
                        prompt_ok = True
                    else:
                        prompt_error = _clean_text(ev.get("error") or "prompt rejected")
            elif typ == "message_end":
                msg = ev.get("message") or {}
                if msg.get("role") == "assistant":
                    accumulate(msg.get("usage") or {})
                    txt = "".join(str(c.get("text") or "") for c in (msg.get("content") or [])
                                  if isinstance(c, dict) and c.get("type") == "text")
                    if txt.strip():
                        texts.append(txt.strip())
                    last_stop = msg.get("stopReason") or last_stop
                    if msg.get("errorMessage"):
                        last_error = _clean_text(msg.get("errorMessage"))
            elif typ == "agent_settled":
                settled = True
                aborted = bool(ev.get("aborted"))
                break
    except Exception as e:
        try:
            proc.kill()
        except Exception:
            pass
        raise RuntimeError("Pi tutor process failed: %s" % (str(e)[:300],))
    finally:
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
        except Exception:
            pass
        try:
            rc = proc.wait(timeout=12)
        except Exception:
            try:
                os.killpg(proc.pid, 15)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
            try:
                rc = proc.wait(timeout=4)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
                rc = proc.wait() if proc.poll() is None else proc.returncode
        try:
            err_thread.join(timeout=1.0)
        except Exception:
            pass
        stderr_tail = " \n".join(list(err_lines)[-6:])[:700]

    elapsed = round(time.time() - t0, 2)
    if usage is not None:
        usage["cost"] = {"total": round(usage.pop("cost_total"), 8)}
    cache = summarize_pi_usage(usage)
    if usage is not None:
        _record_pi_usage(usage, elapsed, role="tutor")
    if not prompt_ok:
        raise RuntimeError("Pi tutor rejected the prompt%s" % (": " + prompt_error if prompt_error else "") +
                           (" [stderr: " + stderr_tail + "]" if stderr_tail else ""))
    if not settled:
        raise RuntimeError("Pi tutor exited before settling (rc=%s)%s" % (rc, (" [stderr: " + stderr_tail + "]" if stderr_tail else "")))
    if aborted or last_stop in ("error", "aborted") or last_error:
        raise RuntimeError("Pi tutor turn failed: %s" % (last_error or ("aborted" if aborted else last_stop or "unknown")))
    if not texts:
        raise RuntimeError("Pi tutor returned no text (stopReason=%s)" % (last_stop,))
    raw = texts[-1].strip()
    if not raw:
        raise RuntimeError("Pi tutor returned an empty reply")
    return {
        "text": raw,
        "usage": usage,
        "cache": cache,
        "seconds": elapsed,
        "first_sec": first_sec,
        "events": events,
        "stop_reason": last_stop,
        "pi_session_id": pi_sid,
        "returncode": rc,
        "stderr_tail": stderr_tail,
    }
