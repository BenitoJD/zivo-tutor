#!/usr/bin/env python3
"""Non-code verification plugin: contracts, policies, SLAs, and specs."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from verification_core.plugin import DeterministicCheck, register_plugin

_DAY_WINDOW_RE = re.compile(r"\b(\d{1,3})\s*(?:calendar\s+|business\s+)?days?\b", re.I)
_INDEMNITY_TRAP_RE = re.compile(r"\bunlimited\b.{0,40}\bindemnif|\bindemnif.{0,40}\bany and all claims\b", re.I)

_CURATED_CONTRACTS: List[Dict[str, Any]] = [
    {
        "domain": "contract_policy",
        "task": "check",
        "difficulty": "intro",
        "title": "Check this SaaS cancellation policy",
        "prompt": "Review each clause for internal consistency and fairness. Does the policy hold together? If not, mark the conflicting or risky clause and explain why.",
        "source_context": {"document_type": "Terms of Service draft"},
        "units": [
            {"id": 1, "text": "Customers may cancel an annual plan for a full refund within 30 days of purchase."},
            {"id": 2, "text": "Subscriptions renew automatically unless cancelled in writing."},
            {"id": 3, "text": "All payments are non-refundable after 14 days from purchase."},
        ],
        "verdict": "flawed",
        "target_units": [3],
        "defect_family": "conflict",
        "explanation": "Clause 1 promises a full refund within 30 days, while Clause 3 declares all payments non-refundable after 14 days. The two deadlines contradict each other.",
        "key_points": [
            "clause 1 gives 30 days while clause 3 gives 14 days",
            "the two refund windows contradict each other",
        ],
        "hint": "Compare the day counts across the refund clauses.",
        "repair_canonical": "All payments are non-refundable after 30 days from purchase.",
        "check_meta": {"source": "curated", "method": "clause_lint"},
    },
    {
        "domain": "contract_policy",
        "task": "check",
        "difficulty": "intro",
        "title": "Check this data retention clause",
        "prompt": "Review these three clauses for internal consistency, clear obligations, and balanced remedies.",
        "source_context": {"document_type": "Privacy policy excerpt"},
        "units": [
            {"id": 1, "text": "Account data is deleted within 30 days of a verified deletion request."},
            {"id": 2, "text": "Backup archives rotate out automatically within 30 days of primary deletion."},
            {"id": 3, "text": "Exceptions required by law are documented and disclosed to the customer unless prohibited."},
        ],
        "verdict": "sound",
        "target_units": [],
        "defect_family": "none",
        "explanation": "Both retention windows align at 30 days, the legal exception is bounded and transparent, and obligations are unambiguous.",
        "key_points": [
            "all clauses align at 30 days with bounded legal exceptions",
        ],
        "hint": "Check whether timelines agree and exceptions are scoped clearly.",
        "repair_canonical": "",
        "check_meta": {"source": "curated", "method": "clause_lint"},
    },
    {
        "domain": "contract_policy",
        "task": "check",
        "difficulty": "core",
        "title": "Check this vendor indemnity clause",
        "prompt": "Audit these three clauses for unbalanced liability or contradictions.",
        "source_context": {"document_type": "Vendor MSA draft"},
        "units": [
            {"id": 1, "text": "Vendor provides support during stated business hours."},
            {"id": 2, "text": "Customer grants unlimited indemnification for any and all claims arising from software use."},
            {"id": 3, "text": "Either party may terminate with 30 days written notice."},
        ],
        "verdict": "flawed",
        "target_units": [2],
        "defect_family": "one_sided_indemnity",
        "explanation": "Clause 2 imposes unlimited one-sided indemnification on the customer with no fault limitation or liability cap.",
        "key_points": [
            "clause 2 creates unlimited one-sided customer indemnification",
            "liability should be capped and tied to fault or third-party claims",
        ],
        "hint": "Look for uncapped liability or asymmetric risk allocation.",
        "repair_canonical": "Each party indemnifies the other for third-party IP claims caused by its own breach, subject to the liability cap.",
        "check_meta": {"source": "curated", "method": "clause_lint"},
    },
    {
        "domain": "contract_policy",
        "task": "check",
        "difficulty": "core",
        "title": "Check this mutual SLA excerpt",
        "prompt": "Review these clauses for consistency, capped obligations, and balanced remedies.",
        "source_context": {"document_type": "Service Level Agreement"},
        "units": [
            {"id": 1, "text": "Monthly uptime target is 99.9%, excluding scheduled maintenance announced 48 hours ahead."},
            {"id": 2, "text": "Service credits equal 10% of the monthly fee if uptime falls below 99.9%."},
            {"id": 3, "text": "Total credit remedies in any month are capped at 25% of that month's invoice."},
        ],
        "verdict": "sound",
        "target_units": [],
        "defect_family": "none",
        "explanation": "The target, exclusion notice, credit formula, and monthly cap are internally consistent and unambiguous.",
        "key_points": [
            "clauses are consistent with explicit maintenance notice and capped credits",
        ],
        "hint": "Verify thresholds and remedies align without contradicting each other.",
        "repair_canonical": "",
        "check_meta": {"source": "curated", "method": "clause_lint"},
    },
]


class ContractPolicyPlugin:
    domain = "contract_policy"
    label = "Contract & policy check"
    unit_label = "clause"
    defect_families = (
        "missing_exception", "undefined_term", "conflict", "one_sided_indemnity",
        "auto_renewal_trap", "jurisdiction_gap", "ambiguous_obligation", "none",
    )

    def list_curated(self, *, difficulty: Optional[str] = None, verdict: Optional[str] = None) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for card in _CURATED_CONTRACTS:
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
        if not isinstance(units, list) or len(units) < 2:
            return None, "contract check requires at least 2 clauses"
        verdict = str(raw.get("verdict") or "").strip().lower()
        if verdict not in ("sound", "flawed"):
            return None, "verdict must be sound or flawed"
        targets = [int(t) for t in (raw.get("target_units") or []) if isinstance(t, int) and not isinstance(t, bool)]
        if verdict == "flawed" and not targets:
            return None, "flawed contract card requires target_units"
        if verdict == "sound" and targets:
            return None, "sound contract card must have empty target_units"
        card = dict(raw)
        card["domain"] = self.domain
        card["target_units"] = sorted(set(targets))
        return card, None

    def deterministic_verify(self, card: Dict[str, Any]) -> DeterministicCheck:
        """Flag numeric deadline conflicts and uncapped indemnity traps across clauses."""
        refund_windows: List[Tuple[int, int]] = []
        findings: List[Dict[str, Any]] = []
        for unit in (card.get("units") or []):
            if not isinstance(unit, dict):
                continue
            uid = int(unit.get("id") or 0)
            txt = str(unit.get("text") or "")
            if "refund" in txt.lower():
                for m in _DAY_WINDOW_RE.findall(txt):
                    refund_windows.append((uid, int(m)))
            if _INDEMNITY_TRAP_RE.search(txt):
                findings.append({"unit_id": uid, "kind": "one_sided_indemnity"})
        unique_days = sorted({d for _, d in refund_windows})
        if len(unique_days) > 1:
            findings.append({"kind": "conflict", "refund_days": refund_windows})
        if findings:
            return DeterministicCheck(False, "clause_lint", "policy conflict or high-risk clause detected", {
                "findings": findings,
            })
        return DeterministicCheck(True, "clause_lint", "no automated deadline conflict or indemnity trap found")

    def match_repair(self, card: Dict[str, Any], repair_input: str) -> Tuple[Optional[bool], str]:
        import learning_blocks as lb
        kps = [str(p) for p in (card.get("key_points") or []) if str(p).strip()]
        if not kps:
            return None, "no_rubric"
        gate = lb.explain_coverage(str(repair_input or ""), kps)
        return bool(gate.get("pass")), "covered" if gate.get("pass") else "missing_key_points"


PLUGIN = register_plugin(ContractPolicyPlugin())
