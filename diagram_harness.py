#!/usr/bin/env python3
"""Pi coding-agent harness integration - Zivo's diagram illustrator.

When Zivo marks a diagram as useful, the chat model supplies a rough SVG and
the verbal explanation. This module hands that to a locally installed Pi
harness (https://pi.dev) running in a stable, serialized workspace with a
`diagram-artist` skill + checker. Pi redesigns the diagram, renders it,
checks it, and writes `diagram.svg`; we validate it with the same parser the
app uses and return it. The original raw SVG remains the fallback on failure.

Pi runs in `--mode json` so every assistant message reports input, output,
reasoning and cache-read/write tokens; those totals are recorded, logged and
returned alongside each job so cache reuse is auditable, not assumed.
"""
from __future__ import annotations

import hashlib, json, os, queue, re, shutil, signal, subprocess, sys, tempfile, threading, time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import llm_models
import tenant

ROOT = Path(__file__).resolve().parent
HARNESS = ROOT / "harness"
PI_BIN = HARNESS / "node_modules" / ".bin" / "pi"
AGENT_DIR = HARNESS / "agent"
SKILL_DIR = HARNESS / "skills" / "diagram"
PROMPT_FILE = HARNESS / "prompts" / "diagram_artist.md"
CARTOON_SKILL_DIR = HARNESS / "skills" / "cartoon-diagram"
CARTOON_PROMPT_FILE = HARNESS / "prompts" / "cartoon_diagram_artist.md"
DIAGRAM_STYLES = ("clean", "cartoon")
DEFAULT_REPAIR_ROUNDS = 2


def normalize_style(value: Any = None) -> str:
    """Normalize the illustration style to clean (default) or cartoon."""
    raw = str(value or "").strip().lower().replace("_", "-")
    aliases = {"kids": "cartoon", "kid": "cartoon", "storybook": "cartoon", "comic": "cartoon", "illustrated": "cartoon"}
    raw = aliases.get(raw, raw)
    return raw if raw in DIAGRAM_STYLES else "clean"


AUTH_FILE = Path.home() / ".local" / "share" / "opencode" / "auth.json"
_default_sel = llm_models.default_selection()
DEFAULT_PROVIDER = _default_sel["provider"]
DEFAULT_MODEL = _default_sel["model"]
DEFAULT_THINKING = os.environ.get("ZIVO_PI_THINKING", "high")
# Quality-first: 0 means no timeout at all. Pi may take as long as the work needs.
DEFAULT_TIMEOUT = int(os.environ.get("ZIVO_PI_TIMEOUT", "0"))
KEEP_WORKDIR = os.environ.get("ZIVO_PI_KEEP", "0") == "1"
# Stable working directories + bounded concurrency pool: each slot keeps a stable
# cwd/static prompt so the provider can reuse its prefix cache while multiple
# diagrams render concurrently. Set ZIVO_DIAGRAM_CONCURRENCY=1 to serialize.
_DEFAULT_WORK_ROOT = HARNESS / "work" / "current"
WORK_ROOT = _DEFAULT_WORK_ROOT
RUN_LOCK = threading.Lock()
_SLOT_LOCK = threading.Lock()
_SLOT_POOL: Optional["queue.Queue[int]"] = None
_SLOT_POOL_SIZE = 0


def _base_work_root() -> Path:
    """Resolve the diagram workspace root.

    Honors ``ZIVO_DIAGRAM_WORK_ROOT`` for container-local isolation across
    scaled worker replicas, while still respecting tests that patch ``WORK_ROOT``.
    """
    if WORK_ROOT != _DEFAULT_WORK_ROOT:
        return WORK_ROOT
    env_root = str(os.environ.get("ZIVO_DIAGRAM_WORK_ROOT") or "").strip()
    if env_root:
        return Path(env_root)
    return WORK_ROOT


def _diagram_concurrency() -> int:
    raw = str(os.environ.get("ZIVO_DIAGRAM_CONCURRENCY", "2")).strip()
    try:
        n = int(raw)
    except (TypeError, ValueError):
        n = 2
    return max(1, min(8, n))


def _get_slot_pool() -> "queue.Queue[int]":
    global _SLOT_POOL, _SLOT_POOL_SIZE
    size = _diagram_concurrency()
    with _SLOT_LOCK:
        if _SLOT_POOL is None or _SLOT_POOL_SIZE != size:
            q: "queue.Queue[int]" = queue.Queue()
            for idx in range(size):
                q.put(idx)
            _SLOT_POOL = q
            _SLOT_POOL_SIZE = size
        return _SLOT_POOL


def _acquire_slot(cancel_event=None, timeout: Optional[float] = None) -> Tuple[Optional[int], Optional[Path], Optional["queue.Queue[int]"]]:
    base_root = _base_work_root()
    size = _diagram_concurrency()
    if size <= 1:
        deadline = (time.time() + float(timeout)) if timeout and float(timeout) > 0 else None
        while True:
            if cancel_event is not None and cancel_event.is_set():
                return None, None, None
            wait = 0.1
            if deadline is not None:
                remaining = deadline - time.time()
                if remaining <= 0:
                    raise TimeoutError("diagram slot timed out")
                wait = min(wait, max(0.01, remaining))
            if RUN_LOCK.acquire(timeout=wait):
                return -1, base_root, None
    pool = _get_slot_pool()
    deadline = (time.time() + float(timeout)) if timeout and float(timeout) > 0 else None
    while True:
        if cancel_event is not None and cancel_event.is_set():
            return None, None, pool
        wait = 0.1
        if deadline is not None:
            remaining = deadline - time.time()
            if remaining <= 0:
                raise TimeoutError("diagram slot timed out")
            wait = min(wait, max(0.01, remaining))
        try:
            idx = pool.get(timeout=wait)
            slot_dir = base_root if idx == 0 else (base_root.parent / ("%s-slot-%d" % (base_root.name, idx)))
            return idx, slot_dir, pool
        except queue.Empty:
            continue


def _release_slot(idx: Optional[int], pool: Optional["queue.Queue[int]"]) -> None:
    if idx is None:
        return
    if idx == -1:
        try:
            RUN_LOCK.release()
        except RuntimeError:
            pass
    elif pool is not None:
        pool.put(idx)


def diagram_cache_enabled() -> bool:
    return os.environ.get("ZIVO_DIAGRAM_CACHE", "1").strip() != "0"


def diagram_quality_enabled() -> bool:
    return os.environ.get("ZIVO_DIAGRAM_CHECK", "1").strip() != "0"


def diagram_repair_rounds() -> int:
    raw = str(os.environ.get("ZIVO_DIAGRAM_REPAIR_ROUNDS", DEFAULT_REPAIR_ROUNDS)).strip()
    try:
        n = int(raw)
    except (TypeError, ValueError):
        n = DEFAULT_REPAIR_ROUNDS
    return max(0, min(4, n))


def check_svg_quality(svg_path: Path, *, timeout: float = 35.0) -> Dict[str, Any]:
    """Run the bundled headless-Chrome geometry checker on one generated SVG.

    The Pi illustrator is told to run this checker itself, but the harness also
    enforces it server-side so a diagram cannot ship with clipped, tiny, overlapping
    or line-crossed text just because the agent skipped its final check. A checker
    infrastructure failure (for example no Chrome in a unit-test runner) is reported
    as unavailable instead of failing an otherwise valid illustration.
    """
    if not diagram_quality_enabled():
        return {"status": "disabled", "exit_code": None, "errors": [], "warnings": []}
    checker = SKILL_DIR / "scripts" / "check_diagram.py"
    if not checker.is_file():
        return {"status": "unavailable", "exit_code": None, "errors": [], "warnings": [],
                "reason": "diagram checker script is missing"}
    try:
        proc = subprocess.run(
            [sys.executable, str(checker), str(svg_path), "--json"],
            cwd=str(svg_path.parent), env=tenant.safe_child_env(), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=max(8.0, float(timeout) + 10.0),
        )
    except Exception as exc:
        return {"status": "unavailable", "exit_code": None, "errors": [], "warnings": [],
                "reason": "checker could not run: %s" % str(exc)[:220]}
    report: Dict[str, Any] = {}
    try:
        report = json.loads(proc.stdout or "")
    except Exception:
        report = {}
    if proc.returncode == 0 and isinstance(report, dict) and report.get("ok"):
        warnings = []
        for item in (report.get("issues") or []):
            if isinstance(item, dict) and item.get("severity") != "error":
                warnings.append("[" + str(item.get("code") or "warning") + "] " + str(item.get("message") or "")[:260])
        return {"status": "pass", "exit_code": 0, "errors": [], "warnings": warnings[:10],
                "metrics": report.get("metrics") or {}}
    if proc.returncode == 1 and isinstance(report, dict):
        errors, warnings = [], []
        for item in (report.get("issues") or []):
            if not isinstance(item, dict):
                continue
            line = "[" + str(item.get("code") or "issue") + "] " + str(item.get("message") or "")[:300]
            if item.get("severity") == "error":
                errors.append(line)
            else:
                warnings.append(line)
        if not errors:
            errors = [str(report.get("error") or "diagram checker rejected the SVG")[:300]]
        return {"status": "fail", "exit_code": 1, "errors": errors[:12], "warning_count": len(warnings),
                "warnings": warnings[:10], "metrics": report.get("metrics") or {}}
    reason = (report.get("error") if isinstance(report, dict) else "") or _tail_local(proc.stderr, 220) or ("exit " + str(proc.returncode))
    return {"status": "unavailable", "exit_code": proc.returncode, "errors": [], "warnings": [],
            "reason": "checker unavailable: " + str(reason)[:220]}


def _tail_local(text: str, limit: int = 220) -> str:
    s = " ".join((text or "").split())
    return s[-limit:]


def _append_quality_feedback(workdir: Path, quality: Dict[str, Any], round_no: int, max_rounds: int,
                             *, allow_checker: bool = True) -> None:
    parts = [
        "",
        "## Checker feedback on your previous diagram (repair round %d of %d)" % (round_no, max_rounds),
        ("The harness ran check_diagram.py on the SVG you wrote and it failed. Your previous SVG is saved as previous.svg for reference. Fix every blocking issue below while keeping the same one idea, house palette and 480-wide canvas; do not shrink text or add clutter. Write the corrected SVG to diagram.svg, run the checker until it exits 0, view the new preview.png, then reply done."
         if allow_checker else
         "The server renderer rejected the SVG you wrote. Your previous SVG is saved as previous.svg for reference. Fix every blocking issue below while keeping the same one idea, house palette and 480-wide canvas; do not shrink text or add clutter. Write the corrected SVG to diagram.svg and reply done."),
        "",
    ]
    errs = quality.get("errors") or []
    for line in errs[:12]:
        parts.append("- " + str(line))
    if len(errs) > 12:
        parts.append("- ... and %d more checker issues." % (len(errs) - 12))
    parts.append("")
    req = workdir / "request.md"
    with req.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(parts))


def _latest_svg_path(workdir: Path) -> Optional[Path]:
    target = workdir / "diagram.svg"
    if target.is_file():
        return target
    try:
        cands = [p for p in workdir.glob("*.svg") if p.name != "previous.svg" and p.is_file()]
    except Exception:
        cands = []
    if not cands:
        return None
    try:
        cands.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    except Exception:
        pass
    return cands[0]


def _sum_raw_usage(a: Optional[Dict[str, Any]], b: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not a:
        return b
    if not b:
        return a
    out = {}
    for key in ("input", "output", "cacheRead", "cacheWrite", "reasoning", "totalTokens"):
        out[key] = int(a.get(key) or 0) + int(b.get(key) or 0)
    try:
        c1 = float(((a.get("cost") or {}) if isinstance(a.get("cost"), dict) else {}).get("total") or 0.0)
        c2 = float(((b.get("cost") or {}) if isinstance(b.get("cost"), dict) else {}).get("total") or 0.0)
        out["cost"] = {"total": round(c1 + c2, 8)}
    except Exception:
        out["cost"] = {"total": 0.0}
    return out


def diagram_cache_dir() -> Path:
    raw = (os.environ.get("ZIVO_DIAGRAM_CACHE_DIR") or "").strip()
    base = Path(os.path.expanduser(raw)).resolve() if raw else (Path.home() / ".cache" / "zivo" / "diagrams")
    try:
        import tenant
        schema = tenant.current_schema()
    except Exception:
        schema = "public"
    return base / "tenants" / schema if schema != "public" else base


def clear_diagram_cache() -> int:
    """Delete cached diagram SVGs owned by the current tenant schema."""
    base = diagram_cache_dir()
    if not base.is_dir():
        return 0
    removed = 0
    try:
        entries = list(base.iterdir())
    except OSError:
        return 0
    for fp in entries:
        try:
            if not fp.is_file():
                continue
            if fp.suffix == '.svg' or fp.name.startswith('.diag-'):
                fp.unlink()
                if fp.suffix == '.svg':
                    removed += 1
        except OSError:
            continue
    return removed


def diagram_cache_key(question: str, explanation: str, quiz: Optional[Dict[str, Any]],
                      rough_svg: Optional[str], raw_reply: Optional[str], recovery: bool = False,
                      style: str = "clean", instruction: Optional[str] = None) -> str:
    """Stable hash of the illustrator brief (identical briefs reuse the validated SVG)."""
    sel = llm_models.active_selection()
    payload = {
        "v": 3, "model": sel["model"], "provider": sel["provider"],
        "question": str(question or "").strip(), "explanation": str(explanation or "").strip(),
        "quiz": quiz if isinstance(quiz, dict) else None,
        "rough_svg": str(rough_svg or "").strip(), "raw_reply": str(raw_reply or "").strip(),
        "recovery": bool(recovery), "style": normalize_style(style),
        "instruction": str(instruction or "").strip(),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _diagram_cache_s3_key(key: str) -> str:
    return f"diagram-cache/{tenant.current_schema()}/{key}.svg"


def _diagram_cache_get(key: str) -> Optional[str]:
    if not diagram_cache_enabled() or not key:
        return None
    try:
        fp = diagram_cache_dir() / (key + ".svg")
        if fp.is_file():
            return fp.read_text(encoding="utf-8", errors="replace")
        import object_store
        if object_store.s3_enabled():
            raw = object_store.get_bytes(_diagram_cache_s3_key(key))
            if raw:
                svg = raw.decode("utf-8", errors="replace")
                _diagram_cache_put_local(key, svg)
                return svg
    except Exception:
        pass
    return None


def _diagram_cache_put_local(key: str, svg: str) -> None:
    base = diagram_cache_dir()
    base.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".diag-", suffix=".svg", dir=str(base))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(svg)
        os.replace(tmp, str(base / (key + ".svg")))
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _diagram_cache_put(key: str, svg: str) -> None:
    if not diagram_cache_enabled() or not key or not svg:
        return
    try:
        _diagram_cache_put_local(key, svg)
        import object_store
        if object_store.s3_enabled():
            object_store.put_bytes(_diagram_cache_s3_key(key), svg.encode("utf-8"), content_type="image/svg+xml")
    except Exception:
        pass

# Pi prompt-cache scope: provider session identity is derived per conversation by Pi
# (AMR Link receives the per-request prompt_cache_key derived from this id; the
# stable working directory + constant
# prompt still allow prefix reuse without sharing one routing session across tenants.
PI_CACHE_SCOPE = 'per-conversation'
PI_STATS_LOCK = threading.Lock()
PI_STATS_BY_SCHEMA = {}


def _empty_pi_stats():
    return {
        'calls': 0, 'input_tokens': 0, 'cache_read_tokens': 0, 'cache_write_tokens': 0,
        'output_tokens': 0, 'reasoning_tokens': 0, 'total_tokens': 0, 'cost_usd': 0.0,
        'last': None, 'roles': {},
    }


PI_STATS = _empty_pi_stats()


def _accumulate_pi_stats(bucket, s, elapsed, role):
    bucket['calls'] += 1
    bucket['input_tokens'] += s['input_tokens']
    bucket['cache_read_tokens'] += s['cache_read_tokens']
    bucket['cache_write_tokens'] += s['cache_write_tokens']
    bucket['output_tokens'] += s['output_tokens']
    bucket['reasoning_tokens'] += s['reasoning_tokens']
    bucket['total_tokens'] += s['total_tokens']
    bucket['cost_usd'] = round(bucket['cost_usd'] + s['cost_usd'], 8)
    bucket['last'] = dict(s, elapsed=elapsed, role=role)
    r = bucket['roles'].setdefault(role, {'calls': 0, 'input_tokens': 0, 'cache_read_tokens': 0, 'cache_write_tokens': 0, 'output_tokens': 0, 'reasoning_tokens': 0, 'total_tokens': 0, 'cost_usd': 0.0, 'last': None})
    r['calls'] += 1
    r['input_tokens'] += s['input_tokens']
    r['cache_read_tokens'] += s['cache_read_tokens']
    r['cache_write_tokens'] += s['cache_write_tokens']
    r['output_tokens'] += s['output_tokens']
    r['reasoning_tokens'] += s['reasoning_tokens']
    r['total_tokens'] += s['total_tokens']
    r['cost_usd'] = round(r['cost_usd'] + s['cost_usd'], 8)
    r['last'] = dict(s, elapsed=elapsed, role=role)

def summarize_pi_usage(usage):
    """Turn Pi's per-run usage totals into a compact cache/token summary."""
    if not usage: return None
    inp = int(usage.get('input') or 0)
    cr = int(usage.get('cacheRead') or 0)
    cw = int(usage.get('cacheWrite') or 0)
    out = int(usage.get('output') or 0)
    rea = int(usage.get('reasoning') or 0)
    tot = int(usage.get('totalTokens') or (inp + cr + cw + out + rea))
    cost = float(((usage.get('cost') or {}).get('total')) or 0.0)
    denom = inp + cr + cw
    return {'input_tokens': inp, 'cache_read_tokens': cr, 'cache_write_tokens': cw,
            'output_tokens': out, 'reasoning_tokens': rea, 'total_tokens': tot,
            'cache_hit_rate': round(100.0 * cr / denom, 1) if denom else 0.0,
            'cost_usd': round(cost, 8)}

def _parse_pi_json(stdout):
    """Parse Pi --mode json events: aggregate assistant usage and final text."""
    events = 0; usage = None; texts = []
    for line in (stdout or '').splitlines():
        line = line.strip()
        if not line or not line.startswith('{'): continue
        try: ev = json.loads(line)
        except Exception: continue
        if not isinstance(ev, dict): continue
        events += 1
        if ev.get('type') != 'message_end': continue
        msg = ev.get('message') or {}
        if msg.get('role') != 'assistant': continue
        u = msg.get('usage') or {}
        if isinstance(u, dict) and u:
            if usage is None:
                usage = {'input': 0, 'output': 0, 'cacheRead': 0, 'cacheWrite': 0, 'reasoning': 0, 'totalTokens': 0, 'cost_total': 0.0}
            for _k in ('input', 'output', 'cacheRead', 'cacheWrite', 'reasoning', 'totalTokens'):
                try: usage[_k] += int(u.get(_k) or 0)
                except (TypeError, ValueError): pass
            c = u.get('cost') or {}
            try: usage['cost_total'] += float(c.get('total') or 0.0) if isinstance(c, dict) else 0.0
            except Exception: pass
        text = ''.join(str(c.get('text') or '') for c in (msg.get('content') or []) if isinstance(c, dict) and c.get('type') == 'text')
        if text.strip(): texts.append(text.strip())
    if usage is not None:
        usage['cost'] = {'total': round(usage.pop('cost_total'), 8)}
    return {'events': events, 'usage': usage, 'final_text': (texts[-1] if texts else '')[-200:]}

def _record_pi_usage(usage, elapsed, role='diagram'):
    s = summarize_pi_usage(usage)
    if not s: return
    sc = tenant.current_schema()
    with PI_STATS_LOCK:
        _accumulate_pi_stats(PI_STATS, s, elapsed, role)
        bucket = PI_STATS_BY_SCHEMA.get(sc)
        if bucket is None:
            bucket = _empty_pi_stats()
            PI_STATS_BY_SCHEMA[sc] = bucket
        _accumulate_pi_stats(bucket, s, elapsed, role)

def pi_cache_snapshot():
    sc = tenant.current_schema()
    with PI_STATS_LOCK:
        bucket = PI_STATS_BY_SCHEMA.get(sc)
        snap = json.loads(json.dumps(bucket if bucket is not None else _empty_pi_stats()))
    denom = snap['input_tokens'] + snap['cache_read_tokens'] + snap['cache_write_tokens']
    snap['cache_hit_rate'] = round(100.0 * snap['cache_read_tokens'] / denom, 1) if denom else 0.0
    for r in snap.get('roles', {}).values():
        d = r['input_tokens'] + r['cache_read_tokens'] + r['cache_write_tokens']
        r['cache_hit_rate'] = round(100.0 * r['cache_read_tokens'] / d, 1) if d else 0.0
    snap['cache_scope'] = PI_CACHE_SCOPE
    return snap

DIAGRAM_MARKER_RE = re.compile(r"\[\[\s*DIAGRAM\s*\]\]", re.I)
DIAGRAM_BLOCK_RE = re.compile(r"\[\[\s*DIAGRAM\s*\]\](.*?)\[\[\s*/\s*DIAGRAM\s*\]\]", re.I | re.S)


def has_diagram_marker(raw_text: str) -> bool:
    """True if the chat model attempted a DIAGRAM block (even a malformed one)."""
    return bool(DIAGRAM_MARKER_RE.search(raw_text or ""))


def raw_diagram_markup(raw_text: str) -> str:
    m = DIAGRAM_BLOCK_RE.search(raw_text or "")
    return (m.group(1).strip() if m else "")[:12000]


def _api_key(provider: Optional[str] = None) -> str:
    """Credentials for the active/selected Pi provider (never logged)."""
    prov = str(provider or llm_models.active_selection().get("provider") or DEFAULT_PROVIDER)
    return llm_models.api_key_for(prov)


def _apply_provider_env(env: Dict[str, str], provider: str, session_id: str) -> None:
    env.update(llm_models.provider_env(provider, _api_key(provider)))
    env["PI_OFFLINE"] = "1"


def _style_paths(style: str = "clean"):
    if normalize_style(style) == "cartoon":
        return CARTOON_SKILL_DIR, CARTOON_PROMPT_FILE
    return SKILL_DIR, PROMPT_FILE


def pi_available(style: str = "clean") -> bool:
    skill_dir, prompt_file = _style_paths(style)
    try:
        return bool(PI_BIN.exists() and skill_dir.joinpath("SKILL.md").exists() and prompt_file.exists() and _api_key())
    except Exception:
        return False


def _write_request(workdir: Path, question: str, explanation: str, quiz: Optional[Dict[str, Any]], rough_svg: Optional[str], raw_reply: Optional[str], recovery: bool = False, style: str = "clean", instruction: Optional[str] = None) -> None:
    style = normalize_style(style)
    if style == "cartoon":
        parts = ["# Request for Zivo's cartoon diagram illustrator", ""]
        parts += ["## Visual style", "Zivo Cartoon Classroom: a friendly storybook illustration for young learners with original smiling characters or objects, rounded outlines, bright limited palette and large short labels. Draw a real little scene, not a plain flowchart.", ""]
    else:
        parts = ["# Request for Zivo's diagram illustrator", ""]
    parts += ["## Learner's question or request", question.strip() or "(spoken question; see explanation)", ""]
    parts += ["## Zivo's explanation or source (the diagram must support this - do not contradict or repeat it verbatim)", explanation.strip() or "(none)", ""]
    if quiz:
        parts += ["## Quick-check question (optional context; do not draw the whole quiz)", quiz.get("question") or "", "Options: " + " | ".join(quiz.get("options") or []), ""]
    if instruction:
        parts += ["## Refinement request", str(instruction).strip(), ""]
    if rough_svg:
        heading = "## Previous cartoon illustration (revise this scene to satisfy the refinement request while keeping the clear idea and friendly characters)" if style == "cartoon" and instruction else ("## Zivo's rough idea (content guide only - redraw from scratch as a friendly cartoon scene; keep the correct idea and labels)" if style == "cartoon" else "## Zivo's rough SVG draft (content guide only - redesign from scratch for clarity and polish; keep the correct idea and labels)")
        parts += [heading, "```svg", rough_svg.strip(), "```", ""]
    elif raw_reply:
        draft = raw_diagram_markup(raw_reply)
        if draft:
            parts += ["## Zivo's rough diagram attempt (may be malformed; content guide only)", "```text", draft, "```", ""]
    if recovery and not rough_svg:
        what = "cartoon illustration" if style == "cartoon" else "diagram"
        parts += ["## Missing visual recovery", "The tutor's reply referred to a picture or diagram, but no diagram was included in that reply. This illustration is required so the learner can see the visual the explanation and quick-check depend on. Design one clear, self-contained " + what + " from the explanation and quiz context above.", ""]
    (workdir / "request.md").write_text("\n".join(parts), encoding="utf-8")


def _run_pi(workdir: Path, timeout: int = DEFAULT_TIMEOUT, cancel_event=None, style: str = "clean",
            *, allow_checker: bool = True) -> Dict[str, Any]:
    style = normalize_style(style)
    skill_dir, prompt_file = _style_paths(style)
    if not PI_BIN.exists():
        return {"ok": False, "error": "Pi CLI not installed under harness/node_modules"}
    if not skill_dir.joinpath("SKILL.md").exists() or not prompt_file.exists():
        return {"ok": False, "error": "diagram skill/prompt files missing"}
    if cancel_event is not None and cancel_event.is_set():
        return {"ok": False, "cancelled": True, "error": "cancelled", "returncode": None,
                "elapsed": 0.0, "stdout": "", "stderr": "", "usage": None,
                "cache": summarize_pi_usage(None), "final_text": "", "events": 0}
    agent_dir = AGENT_DIR
    try:
        agent_dir = llm_models.pi_agent_dir(AGENT_DIR)
    except Exception:
        agent_dir = AGENT_DIR
    agent_dir.mkdir(parents=True, exist_ok=True)
    sel = llm_models.active_selection()
    provider, model = sel["provider"], sel["model"]
    env = tenant.safe_child_env()
    if not allow_checker:
        env.pop("ZIVO_CHROME", None)
        env.pop("CHROME_PATH", None)
    cache_sid = llm_models.cache_session_id(
        "zivo_diagram_" + style, provider=provider, model=model, system=prompt_file.name)
    _apply_provider_env(env, provider, cache_sid)
    checker_clause = (
        "Run the checker from the working directory and view your rendered preview; revise until it passes with exit 0 and feels warm, clear and genuinely illustrated. "
        if allow_checker else
        "Write one polished SVG that follows the skill and house rules; the server will verify it on the CPU worker. "
    )
    if style == "cartoon":
        prompt = (
            "You are Zivo's cartoon diagram illustrator. Read request.md and follow the cartoon_diagram_artist instructions and the cartoon-diagram skill. "
            "Create one friendly, kid-friendly storybook SVG illustration with original smiling characters or objects that makes the key idea obvious at a glance. "
            "Draw a real little scene, not a plain box-and-arrow flowchart. If a previous illustration or refinement request is present, revise it as asked while keeping the correct idea. "
            "Write the final SVG to diagram.svg in the current working directory. "
            + checker_clause +
            "When finished, reply with exactly: done"
        )
    else:
        prompt = (
            "You are Zivo's diagram illustrator. Read request.md and follow the diagram-artist instructions and the diagram-design skill. "
            "Create one premium, tutorial-grade SVG diagram that makes the key idea obvious at a glance. "
            "The rough draft, if present, is only a content guide - redraw it from scratch for clarity, balance and polish. "
            "Write the final SVG to diagram.svg in the current working directory. "
            "You have no token, time or tool-call budget - take as many careful passes as the quality needs. "
            + (checker_clause if allow_checker else "Write one gallery-worthy SVG that follows the skill and house rules; the server will verify it on the CPU worker. ") +
            "When finished, reply with exactly: done"
        )
    tools = "read,write,edit,bash" if allow_checker else "read,write,edit"
    cmd = [
        str(PI_BIN),
        "--agent-dir", str(agent_dir),
        "--no-session", "--session-id", cache_sid,
        "--no-mcp", "--no-extensions",
        "--no-context-files", "--no-prompt-templates", "--no-themes", "--offline",
        "--mode", "json",
        "--provider", provider,
        "--model", model,
        "--thinking", DEFAULT_THINKING,
        "--tools", tools,
        "--no-skills", "--skill", str(skill_dir),
        "--append-system-prompt", str(prompt_file),
        prompt,
    ]
    t0 = time.time()
    proc = subprocess.Popen(cmd, cwd=str(workdir), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    timed_out = False
    cancelled = False
    if cancel_event is not None:
        # Cancellable path: drain pipes in threads and poll so a learner cancel can
        # terminate the illustrator process group promptly without waiting for it.
        out_chunks = []; err_chunks = []
        _MAX_PIPE_BYTES = 4 * 1024 * 1024
        def _reader(stream, sink):
            total = 0
            try:
                for chunk in iter(lambda: stream.read(4096), ""):
                    if chunk and total < _MAX_PIPE_BYTES:
                        sink.append(chunk)
                        total += len(chunk)
            except Exception:
                pass
        t_out = threading.Thread(target=_reader, args=(proc.stdout, out_chunks), daemon=True)
        t_err = threading.Thread(target=_reader, args=(proc.stderr, err_chunks), daemon=True)
        t_out.start(); t_err.start()
        deadline = (t0 + timeout) if (timeout and timeout > 0) else None
        while proc.poll() is None:
            if cancel_event.is_set():
                cancelled = True
                break
            if deadline is not None and time.time() > deadline:
                timed_out = True
                break
            time.sleep(0.1)
        if cancelled or timed_out:
            try: os.killpg(proc.pid, signal.SIGTERM); proc.wait(timeout=6)
            except Exception:
                try: os.killpg(proc.pid, signal.SIGKILL)
                except Exception: pass
            try: proc.wait(timeout=5)
            except Exception: pass
        t_out.join(timeout=2.0); t_err.join(timeout=2.0)
        out = "".join(out_chunks); err = "".join(err_chunks)
        elapsed = time.time() - t0
        if cancelled:
            return {"ok": False, "cancelled": True, "timed_out": False, "returncode": None,
                    "elapsed": round(elapsed, 2), "stdout": (out or "")[-1000:], "stderr": (err or "")[-1000:],
                    "usage": None, "cache": summarize_pi_usage(None), "final_text": "", "events": 0}
        parsed = _parse_pi_json(out)
        _record_pi_usage(parsed['usage'], round(elapsed, 2), role='diagram')
        return {"ok": proc.returncode == 0 and not timed_out, "returncode": proc.returncode, "timed_out": timed_out,
                "elapsed": round(elapsed, 2), "stdout": (out or "")[-2500:], "stderr": (err or "")[-2500:],
                "usage": parsed['usage'], "cache": summarize_pi_usage(parsed['usage']),
                "final_text": parsed['final_text'], "events": parsed['events']}
    if timeout and timeout > 0:
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try: os.killpg(proc.pid, signal.SIGTERM); proc.wait(timeout=8)
            except Exception:
                try: os.killpg(proc.pid, signal.SIGKILL)
                except Exception: pass
            try: out, err = proc.communicate(timeout=5)
            except Exception: out, err = "", ""
    else:
        out, err = proc.communicate()  # no time budget
    elapsed = time.time() - t0
    parsed = _parse_pi_json(out)
    _record_pi_usage(parsed['usage'], round(elapsed, 2), role='diagram')
    return {"ok": proc.returncode == 0 and not timed_out, "returncode": proc.returncode, "timed_out": timed_out,
            "elapsed": round(elapsed, 2), "stdout": (out or "")[-2500:], "stderr": (err or "")[-2500:],
            "usage": parsed['usage'], "cache": summarize_pi_usage(parsed['usage']),
            "final_text": parsed['final_text'], "events": parsed['events']}


def _empty_workdir(workdir: Optional[Path] = None):
    target = workdir if workdir is not None else WORK_ROOT
    if target.exists():
        for child in list(target.iterdir()):
            try:
                if child.is_dir() and not child.is_symlink(): shutil.rmtree(child, ignore_errors=True)
                else: child.unlink(missing_ok=True)
            except Exception: pass
    else:
        target.mkdir(parents=True, exist_ok=True)


def generate_diagram(question: str, explanation: str, quiz: Optional[Dict[str, Any]] = None,
                     rough_svg: Optional[str] = None, raw_reply: Optional[str] = None,
                     timeout: Optional[int] = None, recovery: bool = False, cancel_event=None,
                     style: str = "clean", instruction: Optional[str] = None,
                     check_quality: bool = True) -> Dict[str, Any]:
    """Run the Pi diagram harness in a bounded pool of stable workspaces; validate its SVG.

    ``check_quality=False`` skips all server-side headless-Chrome checking so the
    draft can run on the IO pool; the DAG's CPU verify node performs the check.
    """
    t0 = time.time()
    style = normalize_style(style)
    try:
        from learning_blocks import validate_diagram, strip_long_dashes
    except Exception as e:
        return {"ok": False, "error": "could not import validator: %r" % (e,), "elapsed": 0}
    cache_key = diagram_cache_key(question, explanation, quiz, rough_svg, raw_reply, recovery=recovery, style=style, instruction=instruction)
    cached_svg = _diagram_cache_get(cache_key)
    if cached_svg:
        cached_svg = strip_long_dashes(cached_svg)
        valid_cached, _err_c = validate_diagram(cached_svg)
        if valid_cached is not None:
            return {"ok": True, "svg": valid_cached, "elapsed": round(time.time() - t0, 2), "cached": True,
                    "agent_sec": 0, "returncode": 0, "usage": None, "cache": None, "events": 0}
    if cancel_event is not None and cancel_event.is_set():
        return {"ok": False, "cancelled": True, "error": "cancelled", "elapsed": 0}
    if not pi_available(style):
        return {"ok": False, "error": "Pi harness unavailable (binary, skill, prompt, or auth missing)", "elapsed": 0}
    run_timeout = DEFAULT_TIMEOUT if timeout is None else timeout
    try:
        slot_idx, workdir, pool = _acquire_slot(cancel_event=cancel_event, timeout=run_timeout or None)
    except TimeoutError:
        return {"ok": False, "error": "Pi diagram agent timed out waiting for a slot", "elapsed": round(time.time() - t0, 2)}
    if workdir is None:
        return {"ok": False, "cancelled": True, "error": "cancelled", "elapsed": round(time.time() - t0, 2)}
    try:
        if cancel_event is not None and cancel_event.is_set():
            return {"ok": False, "cancelled": True, "error": "cancelled", "elapsed": round(time.time() - t0, 2)}
        _empty_workdir(workdir)
        _write_request(workdir, question, explanation, quiz, rough_svg, raw_reply, recovery=recovery, style=style, instruction=instruction)
        run_kwargs = {"timeout": run_timeout, "cancel_event": cancel_event, "style": style}
        if not check_quality:
            run_kwargs["allow_checker"] = False
        run = _run_pi(workdir, **run_kwargs)
        if run.get("cancelled"):
            return {"ok": False, "cancelled": True, "error": "cancelled", "elapsed": round(time.time() - t0, 2),
                    "run": run}
        total_usage = run.get("usage")
        total_agent_sec = float(run.get("elapsed") or 0.0)
        total_events = int(run.get("events") or 0)
        repairs = 0
        max_repairs = diagram_repair_rounds()
        svg_path = _latest_svg_path(workdir)
        svg = svg_path.read_text(encoding="utf-8", errors="replace") if svg_path else ""
        valid, err = (None, "no diagram.svg written")
        if svg:
            svg = strip_long_dashes(svg)
            valid, err = validate_diagram(svg)
        quality = None
        if check_quality and valid is not None and svg_path is not None:
            quality = check_svg_quality(svg_path)
            while quality.get("status") == "fail" and repairs < max_repairs:
                if cancel_event is not None and cancel_event.is_set():
                    return {"ok": False, "cancelled": True, "error": "cancelled", "elapsed": round(time.time() - t0, 2), "run": run}
                repairs += 1
                # Keep the failed SVG as previous.svg for the repair agent, clear the
                # generated artifacts so a no-op repair cannot masquerade as a fix.
                try:
                    shutil.copyfile(svg_path, workdir / "previous.svg")
                    for old_svg in list(workdir.glob("*.svg")):
                        if old_svg.name != "previous.svg":
                            old_svg.unlink()
                    old_png = workdir / "preview.png"
                    if old_png.exists():
                        old_png.unlink()
                except Exception:
                    pass
                _append_quality_feedback(workdir, quality, repairs, max_repairs)
                run2 = _run_pi(workdir, timeout=run_timeout, cancel_event=cancel_event, style=style)
                if run2.get("cancelled"):
                    return {"ok": False, "cancelled": True, "error": "cancelled", "elapsed": round(time.time() - t0, 2), "run": run2}
                total_usage = _sum_raw_usage(total_usage, run2.get("usage"))
                total_agent_sec += float(run2.get("elapsed") or 0.0)
                total_events += int(run2.get("events") or 0)
                run = run2
                svg_path = _latest_svg_path(workdir)
                svg2 = svg_path.read_text(encoding="utf-8", errors="replace") if svg_path else ""
                valid2, err2 = (None, "no diagram.svg written")
                if svg2:
                    svg2 = strip_long_dashes(svg2)
                    valid2, err2 = validate_diagram(svg2)
                if valid2 is None:
                    valid, err, svg = None, err2, svg2
                    break
                valid, err, svg = valid2, None, svg2
                quality = check_svg_quality(svg_path)
        if valid is not None and quality and quality.get("status") == "fail":
            first_issue = (quality.get("errors") or ["geometry check failed"])[0][:220]
            return {"ok": False, "error": "diagram failed checker after %d repair round(s): %s" % (repairs, first_issue),
                    "elapsed": round(time.time() - t0, 2), "quality": quality, "repairs": repairs, "run": run}
        if valid is not None:
            try:
                _diagram_cache_put(cache_key, valid)
            except Exception:
                pass
            combined_cache = summarize_pi_usage(total_usage) if total_usage else run.get("cache")
            return {"ok": True, "svg": valid, "elapsed": round(time.time() - t0, 2), "cached": False,
                    "agent_sec": round(total_agent_sec, 2), "returncode": run.get("returncode"),
                    "usage": total_usage, "cache": combined_cache, "events": total_events,
                    "quality": quality, "repairs": repairs,
                    "stdout": run.get("stdout", "")[-300:], "stderr": run.get("stderr", "")[-500:]}
        err_msg = err or run.get("error") or "no valid SVG produced"
        if run.get("timed_out"): err_msg = "Pi diagram agent timed out"
        return {"ok": False, "error": str(err_msg)[:500], "elapsed": round(time.time() - t0, 2), "run": run}
    except Exception as e:
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:400]), "elapsed": round(time.time() - t0, 2)}
    finally:
        if KEEP_WORKDIR:
            print("[pi] kept workdir", workdir, flush=True)
        else:
            _empty_workdir(workdir)
        _release_slot(slot_idx, pool)


if __name__ == "__main__":
    # quick manual run: python diagram_harness.py "question" "explanation" [rough.svg]
    import sys
    q = sys.argv[1] if len(sys.argv) > 1 else "Why does ice float on water?"
    ex = sys.argv[2] if len(sys.argv) > 2 else "Ice is less dense than liquid water because its hydrogen-bonded crystal lattice is open."
    rough = Path(sys.argv[3]).read_text() if len(sys.argv) > 3 and Path(sys.argv[3]).exists() else None
    res = generate_diagram(q, ex, rough_svg=rough)
    print({k: (v[:200] + "..." if isinstance(v, str) and len(v) > 200 else v) for k, v in res.items()})
