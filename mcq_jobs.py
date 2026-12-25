#!/usr/bin/env python3
"""Background job handler for bulk MCQ Studio generation.

Job payload is tiny (``{"pack_id": n}``). The frozen plan, chunks, profile and
checkpoints live in the tenant database (``quiz_packs.meta`` and
``mcq_job_batches``), so restart, resume and cross-process workers stay safe.
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, List, Optional

import history_db
import job_runner
import mcq_studio
import tenant
import tutor_harness

HANDLER_KIND = "mcq_generate"
CHUNK_TIMEOUT_DEFAULT = 180.0
RETRY_BACKOFF = (1.0, 3.0)


def _chunk_timeout() -> float:
    raw = str(os.environ.get("ZIVO_MCQ_CHUNK_TIMEOUT") or "").strip()
    try:
        val = float(raw) if raw else CHUNK_TIMEOUT_DEFAULT
    except (TypeError, ValueError):
        val = CHUNK_TIMEOUT_DEFAULT
    if val != val or val <= 0:
        val = CHUNK_TIMEOUT_DEFAULT
    return max(5.0, min(val, 600.0))


def ensure_handlers() -> bool:
    if not job_runner.has_handler(HANDLER_KIND):
        job_runner.register_handler(HANDLER_KIND, handle_mcq_job)
    return True


def _pack_id(payload: Any) -> int:
    if not isinstance(payload, dict):
        raise ValueError("invalid payload")
    raw = payload.get("pack_id")
    if isinstance(raw, bool) or raw is None:
        raise ValueError("invalid pack_id")
    try:
        pid = int(raw)
    except (TypeError, ValueError):
        raise ValueError("invalid pack_id")
    if pid <= 0:
        raise ValueError("invalid pack_id")
    return pid


def _run_seq_from_key(dedupe_key: Any, pack_id: int) -> Optional[int]:
    m = re.fullmatch(r"mcq:%d:r(\d{1,6})" % int(pack_id), str(dedupe_key or "").strip())
    if not m:
        return None
    n = int(m.group(1))
    return n if n >= 1 else None


def _usage_summary(raw: Any) -> Dict[str, Any]:
    out = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0,
           "cache_write_tokens": 0, "reasoning_tokens": 0, "total_tokens": 0,
           "cost_usd": 0.0}
    if isinstance(raw, dict):
        try:
            fn = getattr(tutor_harness, "summarize_pi_usage", None)
            s = fn(raw) if callable(fn) else None
            if isinstance(s, dict):
                for k in out:
                    if k in s:
                        out[k] = s[k]
                return out
        except Exception:
            pass
        inp = int(raw.get("input") or raw.get("input_tokens") or 0)
        out_t = int(raw.get("output") or raw.get("output_tokens") or 0)
        cr = int(raw.get("cacheRead") or raw.get("cache_read_tokens") or 0)
        cw = int(raw.get("cacheWrite") or raw.get("cache_write_tokens") or 0)
        rea = int(raw.get("reasoning") or raw.get("reasoning_tokens") or 0)
        cost = raw.get("cost")
        cost_v = 0.0
        if isinstance(cost, dict):
            try:
                cost_v = float(cost.get("total") or 0.0)
            except (TypeError, ValueError):
                cost_v = 0.0
        out.update({"input_tokens": inp, "output_tokens": out_t, "cache_read_tokens": cr,
                    "cache_write_tokens": cw, "reasoning_tokens": rea,
                    "total_tokens": int(raw.get("totalTokens") or inp + out_t + cr + cw + rea),
                    "cost_usd": round(cost_v, 8)})
    return out


def _add_usage(acc: Dict[str, Any], part: Dict[str, Any]) -> None:
    for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens",
              "reasoning_tokens", "total_tokens"):
        try:
            acc[k] = int(acc.get(k) or 0) + int(part.get(k) or 0)
        except (TypeError, ValueError):
            acc[k] = int(acc.get(k) or 0)
    try:
        acc["cost_usd"] = round(float(acc.get("cost_usd") or 0.0) + float(part.get("cost_usd") or 0.0), 8)
    except (TypeError, ValueError):
        pass


def _state(meta: Dict[str, Any], **updates: Any) -> Dict[str, Any]:
    base = dict(meta.get("mcq") if isinstance(meta.get("mcq"), dict) else {})
    base.update(updates)
    return base


def _finalize_on_stop(pack_id: int, meta: Dict[str, Any], *, error_code: str,
                      error: str, totals: Dict[str, Any]) -> Dict[str, Any]:
    pack = history_db.get_quiz_pack(pack_id, include_items=False) or {}
    count = int(pack.get("item_count") or totals.get("saved") or 0)
    status = "partial" if count > 0 else "failed"
    state = _state(meta, status=status, error_code=error_code, error=error,
                   totals=totals, finished_at=time.time())
    history_db.finalize_mcq_pack(pack_id, status=status,
                                 meta_patch={"mcq": state}, error=error[:300])
    return {"pack_id": pack_id, "status": status, "error_code": error_code, **totals}


def handle_mcq_job(schema: str, payload: Any, ctx: Any) -> Dict[str, Any]:
    pid = _pack_id(payload)
    run_seq = _run_seq_from_key(getattr(ctx, "dedupe_key", ""), pid)
    if run_seq is None:
        raise job_runner.JobFailed("stale job key", result={"error_code": "stale_job", "pack_id": pid})
    pack = history_db.get_quiz_pack(pid, include_items=False)
    if not pack:
        raise job_runner.JobFailed("mcq pack not found", result={"error_code": "pack_not_found", "pack_id": pid})
    meta = pack.get("meta") if isinstance(pack.get("meta"), dict) else {}
    plan = meta.get("plan") if isinstance(meta.get("plan"), dict) else None
    if not plan or not isinstance(plan.get("batches"), list) or not isinstance(plan.get("chunks"), list):
        raise job_runner.JobFailed("mcq plan missing", result={"error_code": "plan_missing", "pack_id": pid})
    profile = plan.get("profile") if isinstance(plan.get("profile"), dict) else {}
    if not profile.get("id"):
        raise job_runner.JobFailed("mcq plan invalid", result={"error_code": "plan_invalid", "pack_id": pid})
    batches = plan.get("batches") or []
    chunks = plan.get("chunks") or []
    target = int(plan.get("target") or (plan.get("capacity") or {}).get("target") or 0)
    try:
        history_db.update_mcq_pack_checkpoint(
            pid, status="generating",
            meta_patch={"mcq": _state(meta, version=1, run_seq=run_seq, active_job_id=ctx.job_id,
                                      status="generating", batches_total=len(batches),
                                      profile_id=profile.get("id"), profile_digest=profile.get("digest"))},
        )
    except Exception:
        pass
    if not tutor_harness.pi_mcq_available():
        res = _finalize_on_stop(pid, meta, error_code="pi_unavailable",
                                error="Pi MCQ writer is unavailable", totals={"saved": 0})
        raise job_runner.JobFailed("Pi mcq writer unavailable", result=res)

    checkpoints = history_db.get_mcq_batches(pid, run_seq)
    meta = (history_db.get_quiz_pack(pid, include_items=False) or {}).get("meta") or meta
    prev = meta.get("mcq") if isinstance(meta.get("mcq"), dict) else {}
    totals = {"requested": target, "saved": 0, "duplicates": 0, "dropped": 0,
              "batches_total": len(batches), "batches_done": 0, "batches_failed": 0,
              "failed_batches": [], "calls": int(prev.get("calls") or 0) if prev.get("run_seq") == run_seq else 0}
    totals["batches_done"] = sum(1 for ck0 in checkpoints.values()
                                 if isinstance(ck0, dict) and str(ck0.get("status")) == "done")
    usage_acc = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0,
                 "cache_write_tokens": 0, "reasoning_tokens": 0, "total_tokens": 0, "cost_usd": 0.0}
    if prev.get("run_seq") == run_seq and isinstance(prev.get("usage"), dict):
        for k in usage_acc:
            if k in prev["usage"]:
                usage_acc[k] = prev["usage"][k]
    if prev.get("run_seq") == run_seq and isinstance(prev.get("totals"), dict):
        for k in ("saved", "duplicates", "dropped", "batches_done", "batches_failed"):
            try:
                totals[k] = int(prev["totals"].get(k) or 0)
            except (TypeError, ValueError):
                pass
        totals["failed_batches"] = list(prev["totals"].get("failed_batches") or [])[:20]
        totals["calls"] = int(prev.get("calls") or totals.get("calls") or 0)
    chunk_by_index = {i: c for i, c in enumerate(chunks) if isinstance(c, dict)}
    chunk_by_id = {str(c.get("chunk_id")): c for c in chunks if isinstance(c, dict)}
    seen_fps = set(history_db.question_bank_fingerprints())
    total_batches = max(1, len(batches))
    ctx.update_progress(5, stage="loading",
                        detail={"batches_total": len(batches), "saved": totals["saved"], "target": target})

    for batch in batches:
        if not isinstance(batch, dict):
            continue
        bidx = int(batch.get("index") or 0)
        ck = checkpoints.get(bidx)
        if ck and str(ck.get("status")) == "done":
            continue
        if ctx.cancel_event.is_set():
            if getattr(ctx, "shutting_down", False):
                return {"ok": False, "interrupted": True, "pack_id": pid}
            totals["saved"] = int((history_db.get_quiz_pack(pid, include_items=False) or {}).get("item_count") or totals["saved"])
            res = _finalize_on_stop(pid, meta, error_code="cancelled", error="Cancelled by user", totals=totals)
            raise RuntimeError("mcq generation cancelled")
        chunk = chunk_by_index.get(int(batch.get("chunk_index") or 0)) or chunk_by_id.get(str(batch.get("chunk_id") or ""))
        if not chunk:
            totals["batches_failed"] += 1
            totals["failed_batches"].append({"batch": bidx, "reason": "chunk_missing"})
            continue
        want = max(1, min(int(batch.get("target") or 1), mcq_studio.MAX_ITEMS_PER_CALL))
        bp = batch.get("blueprint") if isinstance(batch.get("blueprint"), dict) else None
        pct = min(96, 5 + int(90 * (totals["batches_done"] + totals["batches_failed"]) / total_batches))
        last_err = "pi_failed"
        batch_calls = 0
        batch_usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0,
                       "cache_write_tokens": 0, "reasoning_tokens": 0, "total_tokens": 0, "cost_usd": 0.0}
        success = False
        for attempt in (1, 2, 3):
            if ctx.cancel_event.is_set():
                if getattr(ctx, "shutting_down", False):
                    return {"ok": False, "interrupted": True, "pack_id": pid}
                totals["saved"] = int((history_db.get_quiz_pack(pid, include_items=False) or {}).get("item_count") or totals["saved"])
                _finalize_on_stop(pid, meta, error_code="cancelled", error="Cancelled by user", totals=totals)
                raise RuntimeError("mcq generation cancelled")
            deadline_epoch = getattr(ctx, "deadline_epoch", None)
            timeout = _chunk_timeout()
            if deadline_epoch is not None:
                remaining = deadline_epoch - time.time()
                if remaining <= 0.5:
                    totals["saved"] = int((history_db.get_quiz_pack(pid, include_items=False) or {}).get("item_count") or totals["saved"])
                    _finalize_on_stop(pid, meta, error_code="timeout", error="Job timed out", totals=totals)
                    raise job_runner.JobFailed("mcq job timed out", result={"error_code": "timeout", "pack_id": pid})
                timeout = max(1.0, min(timeout, remaining))
            ctx.update_progress(pct, stage="writing_batch" if attempt == 1 else "retrying_batch",
                                detail={"batch": bidx + 1, "batches_total": len(batches),
                                        "attempt": attempt, "saved": totals["saved"],
                                        "target": target, "duplicates": totals["duplicates"],
                                        "dropped": totals["dropped"], "calls": totals["calls"],
                                        "message": "Writing batch %d of %d" % (bidx + 1, len(batches))})
            quota = history_db.consume_usage("mcq_calls", 1)
            if not quota.get("ok"):
                totals["saved"] = int((history_db.get_quiz_pack(pid, include_items=False) or {}).get("item_count") or totals["saved"])
                res = _finalize_on_stop(pid, meta, error_code="quota_exceeded",
                                        error="Daily MCQ generation limit reached", totals=totals)
                raise job_runner.JobFailed("Daily MCQ generation limit reached", result=res)
            batch_calls += 1
            totals["calls"] += 1
            prompt = mcq_studio.build_chunk_prompt(chunk, profile, want, blueprint=bp,
                                                   batch_index=bidx, total_parts=int(batch.get("parts") or 1),
                                                   part=int(batch.get("part") or 1))
            try:
                reply = tutor_harness.run_mcq_chunk(prompt, timeout=timeout, cancel_event=ctx.cancel_event)
            except Exception as exc:
                if ctx.cancel_event.is_set():
                    if getattr(ctx, "shutting_down", False):
                        return {"ok": False, "interrupted": True, "pack_id": pid}
                    totals["saved"] = int((history_db.get_quiz_pack(pid, include_items=False) or {}).get("item_count") or totals["saved"])
                    _finalize_on_stop(pid, meta, error_code="cancelled", error="Cancelled by user", totals=totals)
                    raise RuntimeError("mcq generation cancelled")
                last_err = "pi_timeout" if "timed out" in str(exc).lower() or "timeout" in str(exc).lower() else "pi_failed"
                if attempt < 3:
                    delay = RETRY_BACKOFF[min(attempt - 1, len(RETRY_BACKOFF) - 1)]
                    if ctx.cancel_event.wait(delay):
                        if getattr(ctx, "shutting_down", False):
                            return {"ok": False, "interrupted": True, "pack_id": pid}
                        totals["saved"] = int((history_db.get_quiz_pack(pid, include_items=False) or {}).get("item_count") or totals["saved"])
                        _finalize_on_stop(pid, meta, error_code="cancelled", error="Cancelled by user", totals=totals)
                        raise RuntimeError("mcq generation cancelled")
                continue
            u = _usage_summary((reply or {}).get("usage"))
            _add_usage(batch_usage, u)
            _add_usage(usage_acc, u)
            try:
                parsed = mcq_studio.parse_chunk_reply((reply or {}).get("text") or "", chunk, profile,
                                                      existing_fps=seen_fps)
            except Exception:
                parsed = {"items": [], "dropped": 0, "rejected": [{"reason": "parse_error"}]}
            if not parsed.get("items"):
                last_err = "pi_invalid_items"
                if attempt < 3:
                    delay = RETRY_BACKOFF[min(attempt - 1, len(RETRY_BACKOFF) - 1)]
                    if ctx.cancel_event.wait(delay):
                        if getattr(ctx, "shutting_down", False):
                            return {"ok": False, "interrupted": True, "pack_id": pid}
                        totals["saved"] = int((history_db.get_quiz_pack(pid, include_items=False) or {}).get("item_count") or totals["saved"])
                        _finalize_on_stop(pid, meta, error_code="cancelled", error="Cancelled by user", totals=totals)
                        raise RuntimeError("mcq generation cancelled")
                continue
            selection = mcq_studio.select_items(parsed["items"], want, profile,
                                                seed="%d:%d:%d" % (pid, run_seq, bidx),
                                                existing_fps=seen_fps)
            chosen = selection.get("items") or []
            if not chosen:
                last_err = "all_duplicates"
                if attempt < 3:
                    if ctx.cancel_event.wait(RETRY_BACKOFF[min(attempt - 1, len(RETRY_BACKOFF) - 1)]):
                        if getattr(ctx, "shutting_down", False):
                            return {"ok": False, "interrupted": True, "pack_id": pid}
                        totals["saved"] = int((history_db.get_quiz_pack(pid, include_items=False) or {}).get("item_count") or totals["saved"])
                        _finalize_on_stop(pid, meta, error_code="cancelled", error="Cancelled by user", totals=totals)
                        raise RuntimeError("mcq generation cancelled")
                continue
            state = _state(meta, version=1, run_seq=run_seq, active_job_id=ctx.job_id,
                           status="generating", batches_total=len(batches), calls=totals["calls"],
                           usage=usage_acc, totals=totals)
            try:
                appended = history_db.append_quiz_pack_items(
                    pid, chosen, job_id=ctx.job_id, batch_index=bidx, run_seq=run_seq,
                    max_items=mcq_studio.MAX_JOB_ITEMS, meta_patch={"mcq": state},
                    batch_stats={"calls": batch_calls, "usage": batch_usage},
                )
            except Exception as exc:
                last_err = "checkpoint_failed"
                print("[mcq] append failed pack=%s batch=%s: %r" % (pid, bidx, exc), flush=True)
                if attempt < 3:
                    if ctx.cancel_event.wait(RETRY_BACKOFF[min(attempt - 1, len(RETRY_BACKOFF) - 1)]):
                        if getattr(ctx, "shutting_down", False):
                            return {"ok": False, "interrupted": True, "pack_id": pid}
                        totals["saved"] = int((history_db.get_quiz_pack(pid, include_items=False) or {}).get("item_count") or totals["saved"])
                        _finalize_on_stop(pid, meta, error_code="cancelled", error="Cancelled by user", totals=totals)
                        raise RuntimeError("mcq generation cancelled")
                continue
            seen_fps.update(str(x.get("fingerprint")) for x in chosen if x.get("fingerprint"))
            totals["batches_done"] += 1
            totals["saved"] = int(appended.get("total_items") or totals["saved"])
            totals["duplicates"] = int(totals.get("duplicates") or 0) + int(appended.get("duplicates") or 0)
            totals["dropped"] = int(totals.get("dropped") or 0) + int(parsed.get("dropped") or 0) + int(appended.get("dropped") or 0)
            meta = (history_db.get_quiz_pack(pid, include_items=False) or {}).get("meta") or meta
            success = True
            break
        if not success:
            totals["batches_failed"] += 1
            totals["failed_batches"] = (totals.get("failed_batches") or [])[:19] + [{"batch": bidx, "reason": last_err}]
            try:
                history_db.mark_mcq_batch_failed(pid, run_seq, bidx, error_code=last_err,
                                                 calls=batch_calls, usage=batch_usage)
            except Exception:
                pass
            state = _state(meta, version=1, run_seq=run_seq, active_job_id=ctx.job_id,
                           status="generating", batches_total=len(batches), calls=totals["calls"],
                           usage=usage_acc, totals=totals)
            try:
                history_db.update_mcq_pack_checkpoint(pid, meta_patch={"mcq": state})
            except Exception:
                pass
            meta = (history_db.get_quiz_pack(pid, include_items=False) or {}).get("meta") or meta
        else:
            ctx.update_progress(min(98, 5 + int(90 * (totals["batches_done"] + totals["batches_failed"]) / total_batches)),
                                stage="saving_batch",
                                detail={"batch": bidx + 1, "batches_total": len(batches),
                                        "saved": totals["saved"], "target": target,
                                        "duplicates": totals["duplicates"], "dropped": totals["dropped"],
                                        "calls": totals["calls"],
                                        "message": "Saved %d of %d questions" % (totals["saved"], target)})

    final_pack = history_db.get_quiz_pack(pid, include_items=False) or {}
    saved = int(final_pack.get("item_count") or totals["saved"] or 0)
    totals["saved"] = saved
    if saved >= target and target > 0:
        status = "ready"
    elif saved > 0:
        status = "partial"
    else:
        status = "failed"
    state = _state(meta, version=1, run_seq=run_seq, active_job_id="", status=status,
                   batches_total=len(batches), batches_done=totals["batches_done"],
                   batches_failed=totals["batches_failed"], calls=totals["calls"],
                   usage=usage_acc, totals=totals, finished_at=time.time())
    history_db.finalize_mcq_pack(pid, status=status, meta_patch={"mcq": state},
                                 error="" if status in ("ready", "partial") else "No valid questions generated")
    result = {
        "ok": True,
        "pack_id": pid,
        "run_seq": run_seq,
        "status": status,
        "partial": status != "ready",
        "requested": target,
        "saved": saved,
        "duplicates": int(totals.get("duplicates") or 0),
        "dropped": int(totals.get("dropped") or 0),
        "batches_total": len(batches),
        "batches_done": totals["batches_done"],
        "batches_failed": totals["batches_failed"],
        "failed_batches": (totals.get("failed_batches") or [])[:20],
        "calls": totals["calls"],
        "usage": usage_acc,
    }
    if status == "failed":
        raise job_runner.JobFailed("No valid questions generated", result={"error_code": "batch_failed", **result})
    return result
