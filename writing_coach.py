#!/usr/bin/env python3
"""Writing coach: deterministic selection, prompt and strict review parsing.

The Writing coach reviews the learner's own messages for grammar, clarity and
natural phrasing. The LLM call runs only through Pi (tutor_harness.run_writing_review);
this module selects the bounded message set, builds the prompt and validates every
field of Pi's JSON reply so malformed output never reaches the UI or Postgres.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, List, Optional

from learning_blocks import strip_long_dashes

PROMPT_VERSION = "writing-v1"
MAX_MESSAGES = 30
MAX_TOTAL_CHARS = 24000
MAX_MESSAGE_CHARS = 4000
MAX_OVERALL_CHARS = 500
MAX_REVIEW_TEXT_CHARS = 2600
MAX_MISTAKES_PER_ITEM = 6
MAX_TIPS_PER_ITEM = 3
MAX_EXCERPT_CHARS = 220
MAX_WHY_CHARS = 320
MAX_TIP_CHARS = 260

FALLBACK_OVERALL = "Keep going: every small correction makes your writing clearer."

WRITING_SYSTEM = (
    "You are Zivo's writing coach, a patient English teacher who helps one learner write clearer, more correct English. "
    "You receive a JSON list of messages the learner sent to Zivo (newest first), each with a message_id and text. "
    "Review every message independently. Do not answer the questions inside the messages; only review the writing. "
    "\n\n"
    "For each message return:\n"
    "- message_id: the exact integer from the input, exactly once.\n"
    "- corrected: the same message with grammar, spelling and punctuation fixed. Keep the learner's meaning, wording and voice where possible. If the message is already correct, copy the original text exactly.\n"
    "- improved: a clearer, more natural or more concise version of the message. Keep the same meaning and facts; do not add new ideas. It is fine to keep it equal to corrected when it is already strong.\n"
    "- mistakes: an array of the most useful grammar or wording fixes (0 to 6 entries). Each entry has wrong (the exact short excerpt from the original that is wrong or awkward), right (the corrected excerpt) and why (one short, simple sentence explaining the rule so the learner can remember it). Leave this array empty when there are no real mistakes; never invent mistakes for style preferences.\n"
    "- tips: an array of 0 to 2 short, practical writing tips specific to this message (for example structure, word choice or concision). Avoid generic praise.\n"
    "\n"
    "Also return overall: 1 to 2 encouraging sentences that name one writing strength and the single most useful thing to practice next across these messages.\n"
    "\n"
    "Style and safety rules:\n"
    "- Use plain English and plain text only. No markdown, bullets, headings, code fences or backticks in any field.\n"
    "- Never use em dashes or en dashes anywhere; use commas, colons, parentheses, periods or short hyphens instead.\n"
    "- Keep every field concise. Do not quote the whole message in wrong or right; quote only the relevant words.\n"
    "- Never change the learner's facts or meaning in corrected or improved.\n"
    "- Every message_id must come from the input list, appear once and match the integer exactly.\n"
    "\n"
    "Return one strict JSON object in exactly this shape and nothing else:\n"
    "{\n"
    '  "overall": "string",\n'
    '  "items": [\n'
    "    {\n"
    '      "message_id": 123,\n'
    '      "corrected": "string",\n'
    '      "improved": "string",\n'
    '      "mistakes": [{"wrong": "string", "right": "string", "why": "string"}],\n'
    '      "tips": ["string"]\n'
    "    }\n"
    "  ]\n"
    "}"
)


def _clean_line(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    s = strip_long_dashes(value)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit].strip()


def _message_int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r"\s*-?\d+\s*", value):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def select_messages(rows: List[Dict[str, Any]], total: Optional[int] = None) -> Dict[str, Any]:
    """Pick the newest learner messages that fit the review budget.

    rows come newest first from history_db.learner_messages. Each selected
    message is capped at MAX_MESSAGE_CHARS and the batch at MAX_MESSAGES /
    MAX_TOTAL_CHARS; the fingerprint changes whenever selected text changes.
    """
    rows = rows if isinstance(rows, list) else []
    db_total = int(total) if isinstance(total, int) and total >= 0 else len(rows)
    selected: List[Dict[str, Any]] = []
    used = 0
    for raw in rows:
        if len(selected) >= MAX_MESSAGES:
            break
        if not isinstance(raw, dict):
            continue
        text = str(raw.get("content") if raw.get("content") is not None else raw.get("text") or "").strip()
        if not text:
            continue
        room = MAX_TOTAL_CHARS - used
        if room < 80:
            break
        cap = min(MAX_MESSAGE_CHARS, room)
        if selected and room < 400 and cap < len(text):
            break
        take = text[:cap].rstrip()
        if not take:
            continue
        try:
            mid = int(raw.get("id"))
        except (TypeError, ValueError):
            continue
        selected.append({
            "id": mid,
            "session_id": str(raw.get("session_id") or ""),
            "session_title": _clean_line(raw.get("session_title") or "", 140),
            "text": take,
            "truncated": len(take) < len(text),
            "created_at": raw.get("created_at"),
        })
        used += len(take)
    payload = [[m["id"], m["text"]] for m in selected]
    digest = hashlib.sha256((PROMPT_VERSION + "\n" + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))).encode("utf-8")).hexdigest()
    return {
        "messages": selected,
        "total_messages": max(db_total, len(selected)),
        "has_more": max(db_total, len(selected)) > len(selected),
        "fingerprint": ("writing-" + digest) if selected else "",
    }


def build_prompt(messages: List[Dict[str, Any]]) -> str:
    payload = [{"message_id": m["id"], "text": m["text"]} for m in messages]
    return (
        "Review every learner message below. Return only the JSON object described in the system instructions, "
        "with no markdown fences or extra text. Messages are newest first.\n\n"
        "MESSAGES:\n" + json.dumps(payload, ensure_ascii=False, indent=1)
    )


def _extract_json_object(raw: Any) -> Dict[str, Any]:
    text = str(raw or "").strip()
    if not text:
        raise ValueError("empty response")
    candidates = [text]
    fenced = re.match(r"^```[A-Za-z0-9_-]*\s*(.*?)\s*```$", text, re.S)
    if fenced:
        candidates.insert(0, fenced.group(1).strip())
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON object found")
    depth = 0
    in_str = False
    escaped = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    obj = json.loads(text[start:i + 1])
                except Exception as e:
                    raise ValueError("invalid JSON: " + str(e)[:120])
                if isinstance(obj, dict):
                    return obj
                break
    raise ValueError("no JSON object found")


def parse_review(raw: Any, messages: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Validate Pi's JSON review against the selected messages and bound every field."""
    data = _extract_json_object(raw)
    allowed = {int(m["id"]): m for m in messages if isinstance(m, dict) and m.get("id") is not None}
    if not allowed:
        raise ValueError("no messages to review")
    items_raw = data.get("items")
    if not isinstance(items_raw, list):
        raise ValueError("items must be an array")
    by_id: Dict[int, Dict[str, Any]] = {}
    for raw_item in items_raw:
        if not isinstance(raw_item, dict):
            continue
        mid = _message_int(raw_item.get("message_id"))
        if mid is None or mid not in allowed or mid in by_id:
            continue
        msg = allowed[mid]
        original = str(msg.get("text") or "")
        corrected = _clean_line(raw_item.get("corrected"), MAX_REVIEW_TEXT_CHARS) or original
        improved = _clean_line(raw_item.get("improved"), MAX_REVIEW_TEXT_CHARS) or corrected
        mistakes: List[Dict[str, str]] = []
        seen_mistakes = set()
        raw_mistakes = raw_item.get("mistakes")
        if isinstance(raw_mistakes, list):
            for rm in raw_mistakes:
                if len(mistakes) >= MAX_MISTAKES_PER_ITEM:
                    break
                if not isinstance(rm, dict):
                    continue
                wrong = _clean_line(rm.get("wrong"), MAX_EXCERPT_CHARS)
                right = _clean_line(rm.get("right"), MAX_EXCERPT_CHARS)
                why = _clean_line(rm.get("why"), MAX_WHY_CHARS)
                if not (wrong and right and why):
                    continue
                key = (wrong.lower(), right.lower())
                if key in seen_mistakes:
                    continue
                seen_mistakes.add(key)
                mistakes.append({"wrong": wrong, "right": right, "why": why})
        tips: List[str] = []
        seen_tips = set()
        raw_tips = raw_item.get("tips")
        if isinstance(raw_tips, list):
            for rt in raw_tips:
                if len(tips) >= MAX_TIPS_PER_ITEM:
                    break
                tip = _clean_line(rt, MAX_TIP_CHARS)
                if not tip or tip.lower() in seen_tips:
                    continue
                seen_tips.add(tip.lower())
                tips.append(tip)
        has_content = any(k in raw_item for k in ("corrected", "improved", "mistakes", "tips")) and (
            bool(_clean_line(raw_item.get("corrected"), MAX_REVIEW_TEXT_CHARS)) or
            bool(_clean_line(raw_item.get("improved"), MAX_REVIEW_TEXT_CHARS)) or
            bool(mistakes) or bool(tips)
        )
        if not has_content:
            continue
        by_id[mid] = {
            "message_id": mid,
            "original": original,
            "corrected": corrected,
            "improved": improved,
            "mistakes": mistakes,
            "tips": tips,
            "reviewed": True,
        }
    if not by_id:
        raise ValueError("no valid message items in review")
    overall = _clean_line(data.get("overall"), MAX_OVERALL_CHARS) or FALLBACK_OVERALL
    items: List[Dict[str, Any]] = []
    for mid, msg in allowed.items():
        if mid in by_id:
            items.append(by_id[mid])
        else:
            original = str(msg.get("text") or "")
            items.append({
                "message_id": mid,
                "original": original,
                "corrected": original,
                "improved": original,
                "mistakes": [],
                "tips": [],
                "reviewed": False,
            })
    return {"overall": overall, "items": items}
