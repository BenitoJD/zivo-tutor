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

import json, os, re, shutil, signal, subprocess, tempfile, threading, time
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parent
HARNESS = ROOT / "harness"
PI_BIN = HARNESS / "node_modules" / ".bin" / "pi"
AGENT_DIR = HARNESS / "agent"
SKILL_DIR = HARNESS / "skills" / "diagram"
PROMPT_FILE = HARNESS / "prompts" / "diagram_artist.md"
AUTH_FILE = Path.home() / ".local" / "share" / "opencode" / "auth.json"
DEFAULT_PROVIDER = os.environ.get("ZIVO_PI_PROVIDER", "opencode-go")
DEFAULT_MODEL = os.environ.get("ZIVO_PI_MODEL", "deepseek-v4.1-flash")
DEFAULT_THINKING = os.environ.get("ZIVO_PI_THINKING", "max")
# Quality-first: 0 means no timeout at all. Pi may take as long as the work needs.
DEFAULT_TIMEOUT = int(os.environ.get("ZIVO_PI_TIMEOUT", "0"))
KEEP_WORKDIR = os.environ.get("ZIVO_PI_KEEP", "0") == "1"
# One stable working directory + serialized runs: Pi sees the same cwd/static prompt each
# time and the provider can reuse its automatic prefix cache. Jobs queue behind the lock.
WORK_ROOT = HARNESS / "work" / "current"
RUN_LOCK = threading.Lock()

# Pi prompt-cache scope is pinned in harness/agent/models.json (tracked), which
# sets x-opencode-session for Pi's built-in opencode-go provider. The stable
# working directory + constant prompt allow that static prefix to be reused.
PI_CACHE_SCOPE = 'zivo-pi-cache'
PI_STATS_LOCK = threading.Lock()
PI_STATS = {
    'calls': 0, 'input_tokens': 0, 'cache_read_tokens': 0, 'cache_write_tokens': 0,
    'output_tokens': 0, 'reasoning_tokens': 0, 'total_tokens': 0, 'cost_usd': 0.0,
    'last': None, 'roles': {},
}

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
            usage['input'] += int(u.get('input') or 0)
            usage['output'] += int(u.get('output') or 0)
            usage['cacheRead'] += int(u.get('cacheRead') or 0)
            usage['cacheWrite'] += int(u.get('cacheWrite') or 0)
            usage['reasoning'] += int(u.get('reasoning') or 0)
            usage['totalTokens'] += int(u.get('totalTokens') or 0)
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
    with PI_STATS_LOCK:
        PI_STATS['calls'] += 1
        PI_STATS['input_tokens'] += s['input_tokens']
        PI_STATS['cache_read_tokens'] += s['cache_read_tokens']
        PI_STATS['cache_write_tokens'] += s['cache_write_tokens']
        PI_STATS['output_tokens'] += s['output_tokens']
        PI_STATS['reasoning_tokens'] += s['reasoning_tokens']
        PI_STATS['total_tokens'] += s['total_tokens']
        PI_STATS['cost_usd'] = round(PI_STATS['cost_usd'] + s['cost_usd'], 8)
        PI_STATS['last'] = dict(s, elapsed=elapsed, role=role)
        r = PI_STATS['roles'].setdefault(role, {'calls': 0, 'input_tokens': 0, 'cache_read_tokens': 0, 'cache_write_tokens': 0, 'output_tokens': 0, 'reasoning_tokens': 0, 'total_tokens': 0, 'cost_usd': 0.0, 'last': None})
        r['calls'] += 1
        r['input_tokens'] += s['input_tokens']
        r['cache_read_tokens'] += s['cache_read_tokens']
        r['cache_write_tokens'] += s['cache_write_tokens']
        r['output_tokens'] += s['output_tokens']
        r['reasoning_tokens'] += s['reasoning_tokens']
        r['total_tokens'] += s['total_tokens']
        r['cost_usd'] = round(r['cost_usd'] + s['cost_usd'], 8)
        r['last'] = dict(s, elapsed=elapsed, role=role)

def pi_cache_snapshot():
    with PI_STATS_LOCK:
        snap = json.loads(json.dumps(PI_STATS))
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


def _api_key() -> str:
    with open(AUTH_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    key = (data.get("opencode-go") or {}).get("key") or ""
    if not key:
        raise RuntimeError("opencode-go key missing from ~/.local/share/opencode/auth.json")
    return key


def pi_available() -> bool:
    try:
        return bool(PI_BIN.exists() and SKILL_DIR.joinpath("SKILL.md").exists() and PROMPT_FILE.exists() and _api_key())
    except Exception:
        return False


def _write_request(workdir: Path, question: str, explanation: str, quiz: Optional[Dict[str, Any]], rough_svg: Optional[str], raw_reply: Optional[str], recovery: bool = False) -> None:
    parts = ["# Request for Zivo's diagram illustrator", ""]
    parts += ["## Learner's question", question.strip() or "(spoken question; see explanation)", ""]
    parts += ["## Zivo's explanation (the diagram must support this - do not contradict or repeat it verbatim)", explanation.strip() or "(none)", ""]
    if quiz:
        parts += ["## Quick-check question (optional context; do not draw the whole quiz)", quiz.get("question") or "", "Options: " + " | ".join(quiz.get("options") or []), ""]
    if rough_svg:
        parts += ["## Zivo's rough SVG draft (content guide only - redesign from scratch for clarity and polish; keep the correct idea and labels)", "```svg", rough_svg.strip(), "```", ""]
    elif raw_reply:
        draft = raw_diagram_markup(raw_reply)
        if draft:
            parts += ["## Zivo's rough diagram attempt (may be malformed; content guide only)", "```text", draft, "```", ""]
    if recovery and not rough_svg:
        parts += ["## Missing visual recovery", "The tutor's reply referred to a picture or diagram, but no diagram was included in that reply. This illustration is required so the learner can see the visual the explanation and quick-check depend on. Design one clear, self-contained diagram from the explanation and quiz context above.", ""]
    (workdir / "request.md").write_text("\n".join(parts), encoding="utf-8")


def _run_pi(workdir: Path, timeout: int = DEFAULT_TIMEOUT) -> Dict[str, Any]:
    if not PI_BIN.exists():
        return {"ok": False, "error": "Pi CLI not installed under harness/node_modules"}
    if not SKILL_DIR.joinpath("SKILL.md").exists() or not PROMPT_FILE.exists():
        return {"ok": False, "error": "diagram skill/prompt files missing"}
    AGENT_DIR.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["OPENCODE_API_KEY"] = _api_key()
    env["PI_OFFLINE"] = "1"
    prompt = (
        "You are Zivo's diagram illustrator. Read request.md and follow the diagram-artist instructions and the diagram-design skill. "
        "Create one premium, tutorial-grade SVG diagram that makes the key idea obvious at a glance. "
        "The rough draft, if present, is only a content guide - redraw it from scratch for clarity, balance and polish. "
        "Write the final SVG to diagram.svg in the current working directory. "
        "You have no token, time or tool-call budget - take as many careful passes as the quality needs. "
        "Run the checker and view your rendered preview; revise until it passes and truly looks gallery-worthy. "
        "When finished, reply with exactly: done"
    )
    cmd = [
        str(PI_BIN),
        "--agent-dir", str(AGENT_DIR),
        "--no-session", "--no-mcp", "--no-extensions",
        "--no-context-files", "--no-prompt-templates", "--no-themes", "--offline",
        "--mode", "json",
        "--provider", DEFAULT_PROVIDER,
        "--model", DEFAULT_MODEL,
        "--thinking", DEFAULT_THINKING,
        "--tools", "read,write,edit,bash",
        "--no-skills", "--skill", str(SKILL_DIR),
        "--append-system-prompt", str(PROMPT_FILE),
        prompt,
    ]
    t0 = time.time()
    proc = subprocess.Popen(cmd, cwd=str(workdir), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    timed_out = False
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


def _empty_workdir():
    if WORK_ROOT.exists():
        for child in list(WORK_ROOT.iterdir()):
            try:
                if child.is_dir() and not child.is_symlink(): shutil.rmtree(child, ignore_errors=True)
                else: child.unlink(missing_ok=True)
            except Exception: pass
    else:
        WORK_ROOT.mkdir(parents=True, exist_ok=True)


def generate_diagram(question: str, explanation: str, quiz: Optional[Dict[str, Any]] = None,
                     rough_svg: Optional[str] = None, raw_reply: Optional[str] = None,
                     timeout: Optional[int] = None, recovery: bool = False) -> Dict[str, Any]:
    """Run the Pi diagram harness in a stable serialized workspace; validate its SVG."""
    t0 = time.time()
    try:
        from learning_blocks import validate_diagram, strip_long_dashes
    except Exception as e:
        return {"ok": False, "error": "could not import validator: %r" % (e,), "elapsed": 0}
    if not pi_available():
        return {"ok": False, "error": "Pi harness unavailable (binary, skill, prompt, or auth missing)", "elapsed": 0}
    with RUN_LOCK:
        try:
            _empty_workdir()
            _write_request(WORK_ROOT, question, explanation, quiz, rough_svg, raw_reply, recovery=recovery)
            run = _run_pi(WORK_ROOT, timeout=DEFAULT_TIMEOUT if timeout is None else timeout)
            svg = ""
            svg_path = WORK_ROOT / "diagram.svg"
            if svg_path.exists():
                svg = svg_path.read_text(encoding="utf-8", errors="replace")
            else:
                # be forgiving if the agent chose a slightly different filename
                cands = sorted(WORK_ROOT.glob("*.svg"), key=lambda p: p.stat().st_mtime, reverse=True)
                if cands: svg = cands[0].read_text(encoding="utf-8", errors="replace")
            valid, err = (None, "no diagram.svg written")
            if svg:
                svg = strip_long_dashes(svg)
                valid, err = validate_diagram(svg)
            if valid is not None:
                return {"ok": True, "svg": valid, "elapsed": round(time.time() - t0, 2),
                        "agent_sec": run.get("elapsed"), "returncode": run.get("returncode"),
                        "usage": run.get("usage"), "cache": run.get("cache"), "events": run.get("events"),
                        "stdout": run.get("stdout", "")[-300:], "stderr": run.get("stderr", "")[-500:]}
            err_msg = err or run.get("error") or "no valid SVG produced"
            if run.get("timed_out"): err_msg = "Pi diagram agent timed out"
            return {"ok": False, "error": str(err_msg)[:500], "elapsed": round(time.time() - t0, 2), "run": run}
        except Exception as e:
            return {"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:400]), "elapsed": round(time.time() - t0, 2)}
        finally:
            if KEEP_WORKDIR:
                print("[pi] kept workdir", WORK_ROOT, flush=True)
            else:
                _empty_workdir()


if __name__ == "__main__":
    # quick manual run: python diagram_harness.py "question" "explanation" [rough.svg]
    import sys
    q = sys.argv[1] if len(sys.argv) > 1 else "Why does ice float on water?"
    ex = sys.argv[2] if len(sys.argv) > 2 else "Ice is less dense than liquid water because its hydrogen-bonded crystal lattice is open."
    rough = Path(sys.argv[3]).read_text() if len(sys.argv) > 3 and Path(sys.argv[3]).exists() else None
    res = generate_diagram(q, ex, rough_svg=rough)
    print({k: (v[:200] + "..." if isinstance(v, str) and len(v) > 200 else v) for k, v in res.items()})
