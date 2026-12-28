#!/usr/bin/env python3
"""Non-code verification plugin: charts, tables, and data interpretations."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from verification_core.plugin import DeterministicCheck, register_plugin

_NUM_RE = re.compile(r"[-+]?\d+(?:[.,]\d+)?")

_CURATED_CHARTS: List[Dict[str, Any]] = [
    {
        "domain": "chart_data",
        "task": "check",
        "difficulty": "intro",
        "title": "Check this conversion rate summary",
        "prompt": "Compare each claim against the table values. Does every interpretation hold up? If not, mark the flawed claim and explain why.",
        "source_context": {
            "source_label": "Weekly conversion table",
            "series": [
                {"label": "Week 1", "value": 10.0},
                {"label": "Week 2", "value": 15.0},
            ],
            "unit": "%",
        },
        "units": [
            {"id": 1, "text": "Conversion moved from 10% in Week 1 to 15% in Week 2."},
            {"id": 2, "text": "That is a 5 percentage point increase."},
            {"id": 3, "text": "That is a 5% relative increase in conversions."},
        ],
        "verdict": "flawed",
        "target_units": [3],
        "defect_family": "pct_vs_pp",
        "explanation": "Going from 10% to 15% is a 5 percentage point increase, but a 50% relative increase ((15 - 10) / 10 = 0.50), not 5%.",
        "key_points": [
            "10% to 15% is a 50% relative increase not 5%",
            "confuses percentage points with relative percent change",
        ],
        "hint": "Divide the difference by the Week 1 baseline of 10%.",
        "repair_canonical": "That is a 50% relative increase in conversions.",
        "check_meta": {"source": "curated", "method": "numeric_recompute"},
    },
    {
        "domain": "chart_data",
        "task": "check",
        "difficulty": "intro",
        "title": "Check this quarterly average",
        "prompt": "Verify every figure and conclusion against the underlying quarterly series.",
        "source_context": {
            "source_label": "Quarterly sign-ups",
            "series": [
                {"label": "Q1", "value": 100},
                {"label": "Q2", "value": 120},
                {"label": "Q3", "value": 140},
                {"label": "Q4", "value": 160},
            ],
            "unit": "users",
        },
        "units": [
            {"id": 1, "text": "Total sign-ups across the four quarters equal 520."},
            {"id": 2, "text": "The quarterly mean is 130 users."},
            {"id": 3, "text": "Sign-ups increased by 60% from Q1 to Q4."},
        ],
        "verdict": "sound",
        "target_units": [],
        "defect_family": "none",
        "explanation": "Sum is 100+120+140+160=520, mean is 520/4=130, and (160-100)/100 = 60%.",
        "key_points": [
            "sum 520, mean 130, and 60% Q1-to-Q4 increase all match the series",
        ],
        "hint": "Recompute the sum, mean, and Q1-to-Q4 percent change directly.",
        "repair_canonical": "",
        "check_meta": {"source": "curated", "method": "numeric_recompute"},
    },
    {
        "domain": "chart_data",
        "task": "check",
        "difficulty": "core",
        "title": "Check this server latency total",
        "prompt": "Check every summary statistic against the daily request table.",
        "source_context": {
            "source_label": "Daily requests (thousands)",
            "series": [
                {"label": "Mon", "value": 40},
                {"label": "Tue", "value": 50},
                {"label": "Wed", "value": 60},
            ],
            "unit": "k",
        },
        "units": [
            {"id": 1, "text": "Total volume across Mon to Wed is 180k requests."},
            {"id": 2, "text": "Wednesday exceeded Monday by 20k requests."},
            {"id": 3, "text": "The average daily volume is 50k requests."},
        ],
        "verdict": "flawed",
        "target_units": [1],
        "defect_family": "wrong_agg",
        "explanation": "40 + 50 + 60 = 150k, not 180k. The writer likely multiplied the maximum (60k) by 3 instead of summing.",
        "key_points": [
            "the total is 150k not 180k",
            "40 plus 50 plus 60 equals 150",
        ],
        "hint": "Add the three daily values directly.",
        "repair_canonical": "Total volume across Mon to Wed is 150k requests.",
        "check_meta": {"source": "curated", "method": "numeric_recompute"},
    },
    {
        "domain": "chart_data",
        "task": "check",
        "difficulty": "core",
        "title": "Check this pass-rate summary",
        "prompt": "Verify every figure against the cohort results table.",
        "source_context": {
            "source_label": "Cohort pass rates",
            "series": [
                {"label": "Cohort A", "value": 60},
                {"label": "Cohort B", "value": 75},
            ],
            "unit": "%",
        },
        "units": [
            {"id": 1, "text": "Pass rate rose by 15 percentage points from Cohort A to B."},
            {"id": 2, "text": "That is a 25% relative increase over Cohort A."},
            {"id": 3, "text": "Cohort B reached a 75% pass rate."},
        ],
        "verdict": "sound",
        "target_units": [],
        "defect_family": "none",
        "explanation": "75 - 60 = 15 percentage points, and 15 / 60 = 0.25 = 25% relative increase.",
        "key_points": [
            "15 percentage points and 25% relative increase both match 60% to 75%",
        ],
        "hint": "Distinguish percentage points from relative change over the 60% baseline.",
        "repair_canonical": "",
        "check_meta": {"source": "curated", "method": "numeric_recompute"},
    },
]


class ChartDataPlugin:
    domain = "chart_data"
    label = "Chart & data check"
    unit_label = "claim"
    defect_families = (
        "truncated_axis", "base_rate", "pct_vs_pp", "correlation_causal",
        "wrong_agg", "outlier_skew", "cherry_window", "wrong_number", "none",
    )

    def list_curated(self, *, difficulty: Optional[str] = None, verdict: Optional[str] = None) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for card in _CURATED_CHARTS:
            if difficulty and card["difficulty"] != difficulty:
                continue
            if verdict and card["verdict"] != verdict:
                continue
            out.append(dict(card))
        return out

    def normalize_card(self, raw: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        if not isinstance(raw, dict):
            return None, "card must be an object"
        series = (raw.get("source_context") or {}).get("series")
        if not isinstance(series, list) or not series:
            return None, "source_context.series must be a non-empty list"
        units = raw.get("units")
        if not isinstance(units, list) or not units:
            return None, "units must be a non-empty list"
        verdict = str(raw.get("verdict") or "").strip().lower()
        if verdict not in ("sound", "flawed"):
            return None, "verdict must be sound or flawed"
        targets = [int(t) for t in (raw.get("target_units") or []) if isinstance(t, int) and not isinstance(t, bool)]
        if verdict == "flawed" and not targets:
            return None, "flawed chart card requires target_units"
        if verdict == "sound" and targets:
            return None, "sound chart card must have empty target_units"
        card = dict(raw)
        card["domain"] = self.domain
        card["target_units"] = sorted(set(targets))
        return card, None

    def deterministic_verify(self, card: Dict[str, Any]) -> DeterministicCheck:
        """Recompute summary statistics from raw series and check numeric claims."""
        series = (card.get("source_context") or {}).get("series")
        if not isinstance(series, list) or not series:
            return DeterministicCheck(None, "numeric_recompute", "no series provided")
        vals: List[float] = []
        for row in series:
            if isinstance(row, dict) and isinstance(row.get("value"), (int, float)) and not isinstance(row.get("value"), bool):
                vals.append(float(row["value"]))
        if not vals:
            return DeterministicCheck(None, "numeric_recompute", "no numeric values in series")
        total = sum(vals)
        mean = total / len(vals)
        delta = vals[-1] - vals[0] if len(vals) >= 2 else 0.0
        pct_change = (delta / vals[0] * 100.0) if (len(vals) >= 2 and vals[0] != 0) else None
        computed = {
            "count": len(vals),
            "sum": round(total, 4),
            "mean": round(mean, 4),
            "min": round(min(vals), 4),
            "max": round(max(vals), 4),
            "delta": round(delta, 4),
            "pct_change": round(pct_change, 4) if pct_change is not None else None,
        }
        # Detect classic pct_vs_pp trap: claims "<delta>% relative increase" when pct_change != delta.
        mismatches: List[Dict[str, Any]] = []
        for unit in (card.get("units") or []):
            if not isinstance(unit, dict):
                continue
            txt = str(unit.get("text") or "").lower()
            if pct_change is not None and "relative" in txt and "percent" not in txt.replace("%", ""):
                nums = [float(x.replace(",", "")) for x in _NUM_RE.findall(txt)]
                if nums and all(abs(n - pct_change) > 0.5 for n in nums):
                    mismatches.append({"unit_id": unit.get("id"), "kind": "pct_vs_pp", "expected_pct": round(pct_change, 2)})
            elif "sum" in txt or "total" in txt:
                nums = [float(x.replace(",", "")) for x in _NUM_RE.findall(txt)]
                if nums and all(abs(n - total) > 0.5 for n in nums):
                    mismatches.append({"unit_id": unit.get("id"), "kind": "wrong_agg", "expected_sum": round(total, 2)})
            elif "mean" in txt or "average" in txt:
                nums = [float(x.replace(",", "")) for x in _NUM_RE.findall(txt)]
                if nums and all(abs(n - mean) > 0.5 for n in nums):
                    mismatches.append({"unit_id": unit.get("id"), "kind": "wrong_agg", "expected_mean": round(mean, 2)})
        if mismatches:
            return DeterministicCheck(False, "numeric_recompute", "claim disagrees with recomputed series", {
                "computed": computed, "mismatches": mismatches,
            })
        return DeterministicCheck(True, "numeric_recompute", "checked against recomputed stats", {"computed": computed})

    def match_repair(self, card: Dict[str, Any], repair_input: str) -> Tuple[Optional[bool], str]:
        import learning_blocks as lb
        kps = [str(p) for p in (card.get("key_points") or []) if str(p).strip()]
        if not kps:
            return None, "no_rubric"
        gate = lb.explain_coverage(str(repair_input or ""), kps)
        return bool(gate.get("pass")), "covered" if gate.get("pass") else "missing_key_points"


PLUGIN = register_plugin(ChartDataPlugin())
