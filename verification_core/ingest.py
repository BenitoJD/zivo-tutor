#!/usr/bin/env python3
"""Zero-LLM deterministic parser & auditor for learner-pasted AI outputs.

Turns raw text from any supported domain (code, claim_citation, math_derivation,
chart_data, contract_policy, agent_output) into a structured card and runs the
plugin's non-LLM deterministic oracle immediately.
"""
from __future__ import annotations

import csv
import io
import json
import re
from typing import Any, Dict, List, Optional

from verification_core.plugin import get_plugin

_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_KV_NUM_RE = re.compile(r"^\s*([A-Za-z0-9 _\-/.]+?)\s*[:=,\t]\s*([-+]?\d+(?:\.\d+)?)\s*%?\s*$")


def _split_lines(text: str, limit: int = 30) -> List[str]:
    out: List[str] = []
    for raw in str(text or "").replace("\r", "").splitlines():
        s = raw.strip()
        if not s:
            continue
        s = re.sub(r"^\s*(?:step\s*\d+[:.)\-]?|\d+[.)]|[-*])\s+", "", s, flags=re.I).strip()
        if s:
            out.append(s[:400])
        if len(out) >= limit:
            break
    return out


def _split_sentences(text: str, limit: int = 20) -> List[str]:
    out: List[str] = []
    for chunk in _SENT_SPLIT_RE.split(str(text or "").replace("\r", " ").strip()):
        s = chunk.strip()
        s = re.sub(r"^\s*(?:\d+[.)]|[-*])\s+", "", s).strip()
        if s:
            out.append(s[:400])
        if len(out) >= limit:
            break
    return out


def _parse_series(raw: str) -> List[Dict[str, Any]]:
    text = str(raw or "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            arr = json.loads(text)
            if isinstance(arr, list):
                out = []
                for idx, item in enumerate(arr[:40]):
                    if isinstance(item, dict) and isinstance(item.get("value"), (int, float)) and not isinstance(item.get("value"), bool):
                        out.append({"label": str(item.get("label") or ("Row %d" % (idx + 1)))[:60], "value": float(item["value"])})
                if out:
                    return out
        except Exception:
            pass
    series: List[Dict[str, Any]] = []
    # Try CSV first if header + commas exist
    if "," in text and len(text.splitlines()) >= 2:
        try:
            reader = csv.reader(io.StringIO(text))
            rows = [r for r in reader if len(r) >= 2]
            for idx, r in enumerate(rows[:40]):
                label = str(r[0]).strip()[:60]
                val_s = str(r[1]).strip().rstrip("%").replace(",", "")
                try:
                    val = float(val_s)
                    series.append({"label": label or ("Row %d" % (idx + 1)), "value": val})
                except ValueError:
                    continue
            if series:
                return series
        except Exception:
            pass
    for ln in text.splitlines()[:40]:
        m = _KV_NUM_RE.match(ln)
        if m:
            series.append({"label": m.group(1).strip()[:60], "value": float(m.group(2))})
    return series


def _build_card(domain: str, text: str, source_text: str = "", metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    dom = str(domain or "").strip().lower()
    meta = metadata if isinstance(metadata, dict) else {}
    if dom == "math_derivation":
        steps = _split_lines(text, limit=20)
        if len(steps) < 2:
            raise ValueError("paste at least 2 math steps (one per line)")
        units = [{"id": i + 1, "text": s, "expr": s.split("=", 1)[-1].strip() if "=" in s and s.count("=") == 1 else s}
                 for i, s in enumerate(steps)]
        return {
            "domain": dom,
            "task": "check",
            "title": str(meta.get("title") or "Audited math derivation")[:120],
            "prompt": "Check whether every step stays symbolically equivalent to the step above it.",
            "source_context": {"expression_start": units[0]["expr"]},
            "units": units,
            "verdict": "sound",
            "target_units": [],
        }
    if dom == "claim_citation":
        passage = str(source_text or "").strip()
        if not passage:
            raise ValueError("source_text (the reference passage) is required for claim_citation audits")
        claims = _split_sentences(text, limit=20)
        if not claims:
            raise ValueError("paste at least 1 claim to audit against the source passage")
        units = [{"id": i + 1, "text": c} for i, c in enumerate(claims)]
        return {
            "domain": dom,
            "task": "check",
            "title": str(meta.get("title") or "Audited summary claims")[:120],
            "prompt": "Compare each claim against the source passage for unsupported quotes or numbers.",
            "source_context": {"source_label": str(meta.get("source_label") or "Pasted source")[:80], "passage": passage[:4000]},
            "units": units,
            "verdict": "sound",
            "target_units": [],
        }
    if dom == "chart_data":
        series = _parse_series(source_text)
        if not series:
            raise ValueError("source_text must contain a CSV, JSON array, or label: value series")
        claims = _split_sentences(text, limit=20)
        if not claims:
            raise ValueError("paste at least 1 data interpretation claim to audit")
        units = [{"id": i + 1, "text": c} for i, c in enumerate(claims)]
        return {
            "domain": dom,
            "task": "check",
            "title": str(meta.get("title") or "Audited chart summary")[:120],
            "prompt": "Verify each summary claim against recomputed statistics from the data series.",
            "source_context": {"source_label": str(meta.get("source_label") or "Pasted series")[:80], "series": series},
            "units": units,
            "verdict": "sound",
            "target_units": [],
        }
    if dom == "contract_policy":
        clauses = _split_lines(text, limit=30)
        if len(clauses) < 2:
            clauses = _split_sentences(text, limit=30)
        if len(clauses) < 2:
            raise ValueError("paste at least 2 policy clauses to audit")
        units = [{"id": i + 1, "text": c} for i, c in enumerate(clauses)]
        return {
            "domain": dom,
            "task": "check",
            "title": str(meta.get("title") or "Audited policy clauses")[:120],
            "prompt": "Audit clauses for deadline contradictions and uncapped indemnity traps.",
            "source_context": {"document_type": str(meta.get("document_type") or "Pasted policy")[:80]},
            "units": units,
            "verdict": "sound",
            "target_units": [],
        }
    if dom == "agent_output":
        raw_text = str(text or "").strip()
        try:
            parsed = json.loads(raw_text)
        except Exception as exc:
            raise ValueError("agent_output text must be valid JSON array of tool-call steps: %s" % exc)
        if isinstance(parsed, dict) and isinstance(parsed.get("steps"), list):
            steps_raw = parsed["steps"]
            if not meta.get("allowed_tools") and isinstance(parsed.get("allowed_tools"), dict):
                meta = dict(meta, allowed_tools=parsed["allowed_tools"])
            if not meta.get("granted_scopes") and isinstance(parsed.get("granted_scopes"), list):
                meta = dict(meta, granted_scopes=parsed["granted_scopes"])
        elif isinstance(parsed, list):
            steps_raw = parsed
        else:
            raise ValueError("agent_output JSON must be a list of steps or {\"steps\": [...]}")
        if not steps_raw:
            raise ValueError("agent_output must contain at least 1 step")
        units = []
        for idx, s in enumerate(steps_raw[:30]):
            if not isinstance(s, dict):
                continue
            uid = int(s.get("id") or (idx + 1))
            tool = str(s.get("tool") or "").strip()
            args = s.get("args") if isinstance(s.get("args"), dict) else {}
            deps = [int(d) for d in (s.get("depends_on") or []) if isinstance(d, int) and not isinstance(d, bool)]
            units.append({
                "id": uid,
                "text": str(s.get("text") or ("%s(%s)" % (tool, json.dumps(args)[:80]))),
                "tool": tool,
                "args": args,
                "depends_on": deps,
            })
        src_ctx: Dict[str, Any] = {}
        if source_text.strip():
            try:
                spec = json.loads(source_text)
                if isinstance(spec, dict):
                    src_ctx = spec
            except Exception:
                pass
        if not src_ctx:
            if isinstance(meta.get("allowed_tools"), dict):
                src_ctx["allowed_tools"] = meta["allowed_tools"]
            if isinstance(meta.get("granted_scopes"), list):
                src_ctx["granted_scopes"] = meta["granted_scopes"]
        return {
            "domain": dom,
            "task": "check",
            "title": str(meta.get("title") or "Audited agent trace")[:120],
            "prompt": "Audit the tool allowlist, required arguments, scopes, and dependency ordering.",
            "source_context": src_ctx,
            "units": units,
            "verdict": "sound",
            "target_units": [],
        }
    if dom == "code":
        code = str(text or "").strip()
        if not code:
            raise ValueError("paste a code snippet to audit")
        lang = str(meta.get("language") or "").strip()
        if not lang:
            try:
                import code_verify
                lang = code_verify.infer_language_from_code(code, "") or "Python"
            except Exception:
                lang = "Python"
        lines = code.splitlines()[:40]
        return {
            "domain": dom,
            "task": "check",
            "title": str(meta.get("title") or ("Audited %s snippet" % lang))[:120],
            "prompt": "Deterministic syntax audit of your pasted snippet.",
            "source_context": {"language": lang},
            "code": "\n".join(lines),
            "units": [{"id": i + 1, "text": ln} for i, ln in enumerate(lines)],
            "verdict": "sound",
            "target_units": [],
        }
    raise ValueError("unknown verification domain: " + dom)


def audit_artifact(
    domain: str,
    text: str,
    *,
    source_text: str = "",
    metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Parse pasted AI output and run its domain's deterministic oracle (zero LLM cost)."""
    # Refuse obvious secret pastes before parsing or echoing back.
    if text:
        try:
            import code_verify
            if code_verify._SECRET_RE.search(str(text)) or (source_text and code_verify._SECRET_RE.search(str(source_text))):
                raise ValueError("input appears to contain a secret or API key; remove it before auditing")
        except ValueError:
            raise
        except Exception:
            pass
    plugin = get_plugin(domain)
    if plugin is None:
        raise ValueError("unknown verification domain: " + str(domain or ""))
    card = _build_card(domain, text, source_text=source_text, metadata=metadata)
    oracle = plugin.deterministic_verify(card)
    if oracle.ok is False:
        card["verdict"] = "flawed"
        ev = oracle.evidence if isinstance(oracle.evidence, dict) else {}
        targets: List[int] = []
        for k in ("broken_steps",):
            if isinstance(ev.get(k), list):
                targets.extend(int(x) for x in ev[k] if isinstance(x, int))
        for list_key in ("mismatches", "findings", "issues"):
            for entry in (ev.get(list_key) or []):
                if isinstance(entry, dict) and isinstance(entry.get("unit_id"), int):
                    targets.append(int(entry["unit_id"]))
        if isinstance(ev.get("line"), int):
            targets.append(int(ev["line"]))
        card["target_units"] = sorted(set(targets))
    return {
        "ok": True,
        "domain": plugin.domain,
        "oracle": {
            "ok": oracle.ok,
            "method": oracle.method,
            "reason": oracle.reason,
            "evidence": oracle.evidence,
        },
        "card": card,
        "findings_count": len(card.get("target_units") or []),
    }
