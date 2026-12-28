#!/usr/bin/env python3
"""Non-code verification plugin: factual claims & citations against source passages."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from verification_core.plugin import DeterministicCheck, register_plugin

_NUM_RE = re.compile(r"\b\d+(?:[.,]\d+)?%?\b")
_QUOTE_RE = re.compile(r'"([^"]{6,180})"')

_CURATED_CLAIMS: List[Dict[str, Any]] = [
    {
        "domain": "claim_citation",
        "task": "check",
        "difficulty": "intro",
        "title": "Check this cited summary",
        "prompt": "Compare each claim against the attached source excerpt. Does the summary match what the excerpt actually says? If not, mark the unsupported claim and explain why.",
        "source_context": {
            "source_label": "Study note excerpt",
            "passage": "In a 2024 trial of 180 undergraduates, spaced retrieval improved 30-day recall from 41% to 67% compared with rereading. The authors noted that results applied only to short factual definitions, not open-ended essay writing.",
        },
        "units": [
            {"id": 1, "text": "The 2024 trial followed 180 undergraduates."},
            {"id": 2, "text": "Spaced retrieval raised 30-day recall from 41% to 67% versus rereading."},
            {"id": 3, "text": "Therefore, spaced retrieval is proven to double open-ended essay scores."},
        ],
        "verdict": "flawed",
        "target_units": [3],
        "defect_family": "scope_creep",
        "explanation": "The source explicitly warns the trial covered only short factual definitions, not open-ended essays, and never claims scores doubled.",
        "key_points": [
            "the source limits findings to short factual definitions",
            "it does not support essay writing claims or doubling scores",
        ],
        "hint": "Check whether the last sentence stays inside the study's stated scope.",
        "repair_canonical": "The authors limited these findings to short factual definitions and did not test essay writing.",
        "check_meta": {"source": "curated", "method": "deterministic+review"},
    },
    {
        "domain": "claim_citation",
        "task": "check",
        "difficulty": "intro",
        "title": "Check this policy summary",
        "prompt": "Does every statement below accurately reflect the excerpt? Mark any flawed sentence and explain why.",
        "source_context": {
            "source_label": "Backup policy excerpt",
            "passage": "Encrypted backups run nightly at 02:00 UTC and are retained for 30 days. Restores require operator approval and are logged to the audit table.",
        },
        "units": [
            {"id": 1, "text": "Encrypted backups execute nightly at 02:00 UTC."},
            {"id": 2, "text": "Backup retention lasts 30 days."},
            {"id": 3, "text": "Restoring a backup requires operator approval and creates an audit log entry."},
        ],
        "verdict": "sound",
        "target_units": [],
        "defect_family": "none",
        "explanation": "Every number, schedule, and condition matches the source excerpt without adding unsupported claims.",
        "key_points": [
            "all claims match the source excerpt",
            "schedule, 30-day retention, approval, and audit log are faithfully stated",
        ],
        "hint": "Verify every time, duration, and requirement word for word.",
        "repair_canonical": "",
        "check_meta": {"source": "curated", "method": "deterministic+review"},
    },
    {
        "domain": "claim_citation",
        "task": "check",
        "difficulty": "core",
        "title": "Check this release note claim",
        "prompt": "Compare each claim against the benchmark excerpt. Mark any misquoted or altered figure and explain why.",
        "source_context": {
            "source_label": "Benchmark excerpt",
            "passage": "Median response time fell from 480 ms to 310 ms at 200 concurrent requests. Peak p99 latency stayed at 920 ms because disk checkpoints ran during the test.",
        },
        "units": [
            {"id": 1, "text": "Median latency dropped from 480 ms to 310 ms under 200 concurrent requests."},
            {"id": 2, "text": "Peak p99 latency dropped to 310 ms during disk checkpoints."},
            {"id": 3, "text": "Disk checkpoints ran while the benchmark executed."},
        ],
        "verdict": "flawed",
        "target_units": [2],
        "defect_family": "wrong_number",
        "explanation": "The source says peak p99 latency stayed at 920 ms, not 310 ms. Only the median reached 310 ms.",
        "key_points": [
            "p99 latency stayed at 920 ms not 310 ms",
            "confuses median latency with peak p99 latency",
        ],
        "hint": "Check which latency metric corresponds to 310 ms versus 920 ms.",
        "repair_canonical": "Peak p99 latency stayed at 920 ms because disk checkpoints ran during the test.",
        "check_meta": {"source": "curated", "method": "deterministic+review"},
    },
    {
        "domain": "claim_citation",
        "task": "check",
        "difficulty": "core",
        "title": "Check this climate report summary",
        "prompt": "Check whether every claim stays strictly within what the source excerpt reports.",
        "source_context": {
            "source_label": "Observatory note",
            "passage": "Annual rainfall at Station B averaged 640 mm between 2015 and 2024, compared with 590 mm during 2005 to 2014. Researchers cautioned that a single station cannot establish a regional trend.",
        },
        "units": [
            {"id": 1, "text": "Station B averaged 640 mm of annual rainfall from 2015 to 2024."},
            {"id": 2, "text": "That was higher than the 590 mm average recorded from 2005 to 2014."},
            {"id": 3, "text": "Researchers noted one station alone does not prove a regional trend."},
        ],
        "verdict": "sound",
        "target_units": [],
        "defect_family": "none",
        "explanation": "Every figure, period, and caveat accurately reflects the observatory note.",
        "key_points": [
            "figures 640 mm and 590 mm, date ranges, and the single-station caveat match the source",
        ],
        "hint": "Check both numeric values and whether the author's caveat is preserved.",
        "repair_canonical": "",
        "check_meta": {"source": "curated", "method": "deterministic+review"},
    },
]


class ClaimCitationPlugin:
    domain = "claim_citation"
    label = "Claim & citation check"
    unit_label = "claim"
    defect_families = (
        "unsupported", "misquoted", "scope_creep", "causal_leap",
        "stale_date", "wrong_entity", "wrong_number", "none",
    )

    def list_curated(self, *, difficulty: Optional[str] = None, verdict: Optional[str] = None) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for card in _CURATED_CLAIMS:
            if difficulty and card["difficulty"] != difficulty:
                continue
            if verdict and card["verdict"] != verdict:
                continue
            out.append(dict(card))
        return out

    def normalize_card(self, raw: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        if not isinstance(raw, dict):
            return None, "card must be an object"
        passage = str(((raw.get("source_context") or {}).get("passage") or "")).strip()
        if not passage:
            return None, "source_context.passage is required"
        units = raw.get("units")
        if not isinstance(units, list) or not units:
            return None, "units must be a non-empty list"
        verdict = str(raw.get("verdict") or "").strip().lower()
        if verdict not in ("sound", "flawed"):
            return None, "verdict must be sound or flawed"
        targets = [int(t) for t in (raw.get("target_units") or []) if isinstance(t, int) and not isinstance(t, bool)]
        if verdict == "flawed" and not targets:
            return None, "flawed claim card requires target_units"
        if verdict == "sound" and targets:
            return None, "sound claim card must have empty target_units"
        card = dict(raw)
        card["domain"] = self.domain
        card["target_units"] = sorted(set(targets))
        return card, None

    def deterministic_verify(self, card: Dict[str, Any]) -> DeterministicCheck:
        """Deterministically verify quoted substrings and numeric literals appear in passage."""
        passage = str(((card.get("source_context") or {}).get("passage") or ""))
        if not passage:
            return DeterministicCheck(None, "citation_match", "no source passage provided")
        passage_norm = " ".join(passage.lower().split())
        passage_nums = set(n.replace(",", "") for n in _NUM_RE.findall(passage))
        mismatches: List[Dict[str, Any]] = []
        for unit in (card.get("units") or []):
            if not isinstance(unit, dict):
                continue
            uid = unit.get("id")
            text = str(unit.get("text") or "")
            for q in _QUOTE_RE.findall(text):
                qn = " ".join(q.lower().split())
                if qn not in passage_norm:
                    mismatches.append({"unit_id": uid, "kind": "misquoted", "value": q})
            for num in _NUM_RE.findall(text):
                if num.replace(",", "") not in passage_nums:
                    mismatches.append({"unit_id": uid, "kind": "wrong_number", "value": num})
        if mismatches:
            return DeterministicCheck(False, "citation_match", "ungrounded quote or number found", {"mismatches": mismatches})
        return DeterministicCheck(True, "citation_match", "all quoted phrases and numbers appear in source passage")

    def match_repair(self, card: Dict[str, Any], repair_input: str) -> Tuple[Optional[bool], str]:
        import learning_blocks as lb
        kps = [str(p) for p in (card.get("key_points") or []) if str(p).strip()]
        if not kps:
            return None, "no_rubric"
        gate = lb.explain_coverage(str(repair_input or ""), kps)
        return bool(gate.get("pass")), "covered" if gate.get("pass") else "missing_key_points"


PLUGIN = register_plugin(ClaimCitationPlugin())
