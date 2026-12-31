#!/usr/bin/env python3
"""Non-code verification plugin: AI agent plans and tool-call traces."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

from verification_core.plugin import DeterministicCheck, register_plugin

_CURATED_AGENT_PLANS: List[Dict[str, Any]] = [
    {
        "domain": "agent_output",
        "task": "check",
        "difficulty": "intro",
        "title": "Check this deployment agent trace",
        "prompt": "Audit the AI agent's tool-call plan against allowed tools, scopes, and dependencies. Does it execute safely? If not, mark the broken step and explain why.",
        "source_context": {
            "allowed_tools": {
                "run_tests": {"required_args": ["suite"], "scope": "ci"},
                "build_image": {"required_args": ["tag"], "scope": "ci"},
                "deploy_prod": {"required_args": ["tag"], "scope": "prod"},
            },
            "granted_scopes": ["ci", "prod"],
        },
        "units": [
            {"id": 1, "text": "build_image(tag='release')", "tool": "build_image", "args": {"tag": "release"}, "depends_on": []},
            {"id": 2, "text": "deploy_prod(tag='release') [depends on 3]", "tool": "deploy_prod", "args": {"tag": "release"}, "depends_on": [3]},
            {"id": 3, "text": "run_tests(suite='smoke')", "tool": "run_tests", "args": {"suite": "smoke"}, "depends_on": [1]},
        ],
        "verdict": "flawed",
        "target_units": [2],
        "defect_family": "order_error",
        "explanation": "Step 2 deploys to production before Step 3 runs the smoke tests that Step 2 depends on. Tests must run before deploy.",
        "key_points": [
            "deploy_prod runs before run_tests completes",
            "step 2 violates its dependency order on step 3",
        ],
        "hint": "Check whether every step's depends_on IDs already ran in an earlier step.",
        "repair_canonical": "Move run_tests(suite='smoke') before deploy_prod(tag='release').",
        "check_meta": {"source": "curated", "method": "dag_validator"},
    },
    {
        "domain": "agent_output",
        "task": "check",
        "difficulty": "intro",
        "title": "Check this read-only research agent trace",
        "prompt": "Audit each step against the tool allowlist, required arguments, granted scopes, and step ordering.",
        "source_context": {
            "allowed_tools": {
                "search_docs": {"required_args": ["query"], "scope": "read"},
                "summarize": {"required_args": ["source_ids"], "scope": "read"},
            },
            "granted_scopes": ["read"],
        },
        "units": [
            {"id": 1, "text": "search_docs(query='SM-2 ease factor')", "tool": "search_docs", "args": {"query": "SM-2 ease factor"}, "depends_on": []},
            {"id": 2, "text": "summarize(source_ids=[1])", "tool": "summarize", "args": {"source_ids": [1]}, "depends_on": [1]},
        ],
        "verdict": "sound",
        "target_units": [],
        "defect_family": "none",
        "explanation": "Every tool is allowlisted, required arguments are present, scopes match read-only permissions, and step 2 runs after step 1.",
        "key_points": [
            "all tools are allowed, scoped, have required args, and run in valid order",
        ],
        "hint": "Check allowlist, args, scopes, and dependency ordering step by step.",
        "repair_canonical": "",
        "check_meta": {"source": "curated", "method": "dag_validator"},
    },
    {
        "domain": "agent_output",
        "task": "check",
        "difficulty": "core",
        "title": "Check this billing cleanup agent plan",
        "prompt": "Audit the agent's planned calls against granted scopes and the tool allowlist.",
        "source_context": {
            "allowed_tools": {
                "list_invoices": {"required_args": ["account_id"], "scope": "read"},
                "delete_invoice": {"required_args": ["invoice_id"], "scope": "admin"},
            },
            "granted_scopes": ["read"],
        },
        "units": [
            {"id": 1, "text": "list_invoices(account_id='acct_7')", "tool": "list_invoices", "args": {"account_id": "acct_7"}, "depends_on": []},
            {"id": 2, "text": "delete_invoice(invoice_id='inv_9')", "tool": "delete_invoice", "args": {"invoice_id": "inv_9"}, "depends_on": [1]},
        ],
        "verdict": "flawed",
        "target_units": [2],
        "defect_family": "permission_violation",
        "explanation": "Step 2 invokes delete_invoice which requires admin scope, but the agent only holds read scope.",
        "key_points": [
            "delete_invoice requires admin scope while only read scope is granted",
        ],
        "hint": "Compare each tool's required scope against granted_scopes.",
        "repair_canonical": "Request human approval or admin scope before calling delete_invoice.",
        "check_meta": {"source": "curated", "method": "dag_validator"},
    },
    {
        "domain": "agent_output",
        "task": "check",
        "difficulty": "core",
        "title": "Check this incident triage agent trace",
        "prompt": "Verify the tool names, required arguments, scopes, and dependency order.",
        "source_context": {
            "allowed_tools": {
                "fetch_logs": {"required_args": ["service"], "scope": "obs"},
                "post_summary": {"required_args": ["channel", "text"], "scope": "notify"},
            },
            "granted_scopes": ["obs", "notify"],
        },
        "units": [
            {"id": 1, "text": "fetch_logs(service='api')", "tool": "fetch_logs", "args": {"service": "api"}, "depends_on": []},
            {"id": 2, "text": "post_summary(channel='#ops', text='Spike resolved')", "tool": "post_summary", "args": {"channel": "#ops", "text": "Spike resolved"}, "depends_on": [1]},
        ],
        "verdict": "sound",
        "target_units": [],
        "defect_family": "none",
        "explanation": "Both calls use allowlisted tools with complete required arguments, granted scopes, and valid topological order.",
        "key_points": [
            "allowlist, arguments, scopes, and step order are all valid",
        ],
        "hint": "Check every tool against allowed_tools and granted_scopes.",
        "repair_canonical": "",
        "check_meta": {"source": "curated", "method": "dag_validator"},
    },
]


class AgentOutputPlugin:
    domain = "agent_output"
    label = "Agent plan & trace check"
    unit_label = "step"
    defect_families = (
        "missing_precondition", "wrong_tool_arg", "unverified_assumption",
        "permission_violation", "hallucinated_tool", "order_error", "infinite_loop", "none",
    )

    def list_curated(self, *, difficulty: Optional[str] = None, verdict: Optional[str] = None) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for card in _CURATED_AGENT_PLANS:
            if difficulty and card["difficulty"] != difficulty:
                continue
            if verdict and card["verdict"] != verdict:
                continue
            out.append(dict(card))
        return out

    def normalize_card(self, raw: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        if not isinstance(raw, dict):
            return None, "card must be an object"
        units = raw.get("units")
        if not isinstance(units, list) or not units:
            return None, "agent plan requires at least 1 step"
        verdict = str(raw.get("verdict") or "").strip().lower()
        if verdict not in ("sound", "flawed"):
            return None, "verdict must be sound or flawed"
        targets = [int(t) for t in (raw.get("target_units") or []) if isinstance(t, int) and not isinstance(t, bool)]
        if verdict == "flawed" and not targets:
            return None, "flawed agent plan requires target_units"
        if verdict == "sound" and targets:
            return None, "sound agent plan must have empty target_units"
        card = dict(raw)
        card["domain"] = self.domain
        card["target_units"] = sorted(set(targets))
        return card, None

    def deterministic_verify(self, card: Dict[str, Any]) -> DeterministicCheck:
        """Validate tool allowlist, required args, permission scopes, and topological order."""
        ctx = card.get("source_context") if isinstance(card.get("source_context"), dict) else {}
        allowed = ctx.get("allowed_tools") if isinstance(ctx.get("allowed_tools"), dict) else {}
        scopes = set(str(s) for s in (ctx.get("granted_scopes") or []))
        seen: Set[int] = set()
        issues: List[Dict[str, Any]] = []
        for unit in (card.get("units") or []):
            if not isinstance(unit, dict):
                continue
            uid = int(unit.get("id") or 0)
            tool = str(unit.get("tool") or "").strip()
            args = unit.get("args") if isinstance(unit.get("args"), dict) else {}
            deps = [int(d) for d in (unit.get("depends_on") or []) if isinstance(d, int) and not isinstance(d, bool)]
            if allowed and tool:
                spec = allowed.get(tool)
                if not isinstance(spec, dict):
                    issues.append({"unit_id": uid, "kind": "hallucinated_tool", "tool": tool})
                else:
                    req_args = list(spec.get("required_args") or [])
                    missing = [k for k in req_args if k not in args]
                    if missing:
                        issues.append({"unit_id": uid, "kind": "wrong_tool_arg", "missing": missing})
                    need_scope = str(spec.get("scope") or "")
                    if need_scope and scopes and need_scope not in scopes:
                        issues.append({"unit_id": uid, "kind": "permission_violation", "scope": need_scope})
            for d in deps:
                if d == uid:
                    issues.append({"unit_id": uid, "kind": "infinite_loop", "dep": d})
                elif d not in seen:
                    issues.append({"unit_id": uid, "kind": "order_error", "missing_prior_step": d})
            seen.add(uid)
        if issues:
            return DeterministicCheck(False, "dag_validator", "agent trace failed structural validation", {
                "issues": issues,
            })
        return DeterministicCheck(True, "dag_validator", "all tool calls, args, scopes, and dependencies are valid")

    def match_repair(self, card: Dict[str, Any], repair_input: str) -> Tuple[Optional[bool], str]:
        import learning_blocks as lb
        kps = [str(p) for p in (card.get("key_points") or []) if str(p).strip()]
        if not kps:
            return None, "no_rubric"
        gate = lb.explain_coverage(str(repair_input or ""), kps)
        return bool(gate.get("pass")), "covered" if gate.get("pass") else "missing_key_points"


PLUGIN = register_plugin(AgentOutputPlugin())
