"""Native ETA fan-out/fan-in DAG for bulk MCQ generation across ``zivo-worker-io`` replicas.

Each planned batch runs as its own parallel ``io`` node (catching per-batch LLM
errors just like ``mcq_jobs.py`` so one bad batch never cancels the finalize
node). The ``finalize`` node marks the pack ``ready``, ``partial``, or ``failed``.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from eta.context import get_cancel_event, get_deadline_at, get_parent_results
from eta.executions import submit_dag
from eta.models import EtaExecution, JobPriority, JobWorkload
from eta.spec import EtaDagEdge, EtaDagNode, EtaDagSpec
from eta.workflows.common import coerce_execution_id

NODE_BATCH = "zivo.dag.mcq.batch_io"
NODE_FINALIZE = "zivo.dag.mcq.finalize_io"


def handle_mcq_batch_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import history_db
    import mcq_jobs
    import mcq_studio
    import tutor_harness

    schema = str(payload.get("schema_name") or "public")
    job_id = str(payload.get("job_id") or "")
    pid = int(payload["pack_id"])
    run_seq = int(payload["run_seq"])
    bidx = int(payload["batch_index"])

    pack = history_db.get_quiz_pack(pid, include_items=False)
    if not pack:
        return {"ok": False, "batch": bidx, "reason": "pack_not_found", "saved": 0}
    meta = pack.get("meta") if isinstance(pack.get("meta"), dict) else {}
    plan = meta.get("plan") if isinstance(meta.get("plan"), dict) else {}
    batches = plan.get("batches") or []
    chunks = plan.get("chunks") or []
    profile = plan.get("profile") if isinstance(plan.get("profile"), dict) else {}
    batch = next((b for b in batches if isinstance(b, dict) and int(b.get("index") or 0) == bidx), None)
    if not batch:
        return {"ok": False, "batch": bidx, "reason": "batch_missing", "saved": 0}
    chunk_by_index = {i: c for i, c in enumerate(chunks) if isinstance(c, dict)}
    chunk_by_id = {str(c.get("chunk_id")): c for c in chunks if isinstance(c, dict)}
    chunk = chunk_by_index.get(int(batch.get("chunk_index") or 0)) or chunk_by_id.get(str(batch.get("chunk_id") or ""))
    if not chunk:
        return {"ok": False, "batch": bidx, "reason": "chunk_missing", "saved": 0}

    checkpoints = history_db.get_mcq_batches(pid, run_seq)
    ck = checkpoints.get(bidx)
    if ck and str(ck.get("status")) == "done":
        return {"ok": True, "batch": bidx, "skipped": True, "saved": int(ck.get("saved") or 0)}

    quota = history_db.consume_usage("mcq_calls", 1)
    if not quota.get("ok"):
        return {"ok": False, "batch": bidx, "reason": "quota_exceeded", "saved": 0}

    want = max(1, min(int(batch.get("target") or 1), mcq_studio.MAX_ITEMS_PER_CALL))
    bp = batch.get("blueprint") if isinstance(batch.get("blueprint"), dict) else None
    prompt = mcq_studio.build_chunk_prompt(
        chunk, profile, want, blueprint=bp,
        batch_index=bidx,
        total_parts=int(batch.get("parts") or 1),
        part=int(batch.get("part") or 1),
    )
    cancel_event = get_cancel_event()
    seen_fps = set(history_db.question_bank_fingerprints())
    chunk_timeout = mcq_jobs._chunk_timeout()
    deadline = get_deadline_at()
    if deadline is not None:
        try:
            remaining = max(1.0, float(deadline.timestamp()) - time.time())
        except Exception:
            remaining = None
        if remaining is not None:
            chunk_timeout = min(chunk_timeout, remaining)
    reply = None
    try:
        reply = tutor_harness.run_mcq_chunk(prompt, timeout=chunk_timeout, cancel_event=cancel_event)
    except Exception as exc:
        try:
            history_db.mark_mcq_batch_failed(pid, run_seq, bidx, error_code="pi_failed", error=str(exc)[:200])
        except Exception:
            pass
        return {"ok": False, "batch": bidx, "reason": str(exc)[:200], "saved": 0}

    usage = mcq_jobs._usage_summary((reply or {}).get("usage"))
    existing_bank = history_db.question_bank_uniqueness_items()
    try:
        parsed = mcq_studio.parse_chunk_reply(
            (reply or {}).get("text") or "",
            chunk,
            profile,
            existing_fps=seen_fps,
            existing_items=existing_bank,
        )
    except Exception:
        parsed = {"items": [], "dropped": 0}
    if not parsed.get("items"):
        try:
            history_db.mark_mcq_batch_failed(pid, run_seq, bidx, error_code="pi_invalid_items", error="No valid items")
        except Exception:
            pass
        return {"ok": False, "batch": bidx, "reason": "pi_invalid_items", "saved": 0}

    selection = mcq_studio.select_items(
        parsed["items"],
        want,
        profile,
        seed=f"{pid}:{run_seq}:{bidx}",
        existing_fps=seen_fps,
        existing_items=existing_bank,
    )
    chosen = list((selection or {}).get("items") or [])
    if not chosen:
        try:
            history_db.mark_mcq_batch_failed(pid, run_seq, bidx, error_code="all_duplicates", error="All duplicate items")
        except Exception:
            pass
        return {"ok": False, "batch": bidx, "reason": "all_duplicates", "saved": 0}

    state = mcq_jobs._state(meta, version=1, run_seq=run_seq, active_job_id=job_id, status="generating")
    appended = history_db.append_quiz_pack_items(
        pid,
        chosen,
        job_id=job_id,
        batch_index=bidx,
        run_seq=run_seq,
        max_items=mcq_studio.MAX_JOB_ITEMS,
        meta_patch={"mcq": state},
        batch_stats={"calls": 1, "usage": usage},
    )
    saved_n = int((appended or {}).get("saved") or len(chosen)) if isinstance(appended, dict) else len(chosen)
    return {"ok": bool(saved_n > 0), "batch": bidx, "saved": saved_n}


def handle_mcq_finalize_io(payload: Dict[str, Any]) -> Dict[str, Any]:
    import history_db

    schema = str(payload.get("schema_name") or "public")
    job_id = str(payload.get("job_id") or "")
    pid = int(payload["pack_id"])
    parents = get_parent_results()
    batch_results = [p.get("result") or {} for p in parents.values()]
    saved_total = sum(int(r.get("saved") or 0) for r in batch_results)
    failed_batches = [r for r in batch_results if not r.get("ok")]

    pack = history_db.get_quiz_pack(pid, include_items=False) or {}
    meta = pack.get("meta") if isinstance(pack.get("meta"), dict) else {}
    count = int(pack.get("item_count") or saved_total)
    if failed_batches and count == 0:
        status = "failed"
    elif failed_batches:
        status = "partial"
    else:
        status = "ready"

    state = dict(meta.get("mcq") if isinstance(meta.get("mcq"), dict) else {})
    state.update({
        "status": status,
        "finished_at": time.time(),
        "batches_total": len(batch_results),
        "batches_done": len(batch_results) - len(failed_batches),
        "batches_failed": len(failed_batches),
        "saved": count,
    })
    err = "" if status == "ready" else f"{len(failed_batches)} MCQ batch(es) failed"
    history_db.finalize_mcq_pack(pid, status=status, meta_patch={"mcq": state}, error=err)
    out = {"pack_id": pid, "status": status, "saved": count, "batches_total": len(batch_results),
           "batches_failed": len(failed_batches)}
    if status == "failed":
        out.update({"ok": False, "error": err})
        import job_service

        raise job_service.JobFailed(err, result=out)
    return out


def submit_mcq_dag(schema: str, job_id: str, payload: Dict[str, Any], *, dedupe_key: str = "",
                   conn: Any = None, execution_id: Any = None) -> Optional[EtaExecution]:
    import history_db
    import mcq_jobs

    pid = int((payload or {}).get("pack_id") or 0)
    if pid <= 0:
        return None
    pack = history_db.get_quiz_pack(pid, include_items=False) or {}
    meta = pack.get("meta") if isinstance(pack.get("meta"), dict) else {}
    plan = meta.get("plan") if isinstance(meta.get("plan"), dict) else {}
    batches = [b for b in (plan.get("batches") or []) if isinstance(b, dict)]
    if not batches:
        return None
    run_seq = mcq_jobs._run_seq_from_key(dedupe_key, pid) or 1

    nodes: List[EtaDagNode] = []
    edges: List[EtaDagEdge] = []
    for pos, batch in enumerate(batches):
        bidx = int(batch.get("index") or pos)
        bkey = f"batch-{bidx}"
        nodes.append(EtaDagNode(
            key=bkey,
            name=NODE_BATCH,
            payload={"schema_name": schema, "job_id": job_id, "pack_id": pid, "run_seq": run_seq, "batch_index": bidx},
            workload=JobWorkload.io,
            max_attempts=2,
        ))
        edges.append(EtaDagEdge(bkey, "finalize"))

    nodes.append(EtaDagNode(
        key="finalize",
        name=NODE_FINALIZE,
        payload={"schema_name": schema, "job_id": job_id, "pack_id": pid},
        workload=JobWorkload.io,
        max_attempts=2,
        dedupe_key=dedupe_key or None,
    ))
    spec = EtaDagSpec(
        name=f"zivo.mcq_generate:{pid}:r{run_seq}",
        priority=JobPriority.LOW,
        nodes=nodes,
        edges=edges,
    )
    return submit_dag(spec=spec, conn=conn, schema_name=schema,
                      execution_id=coerce_execution_id(job_id, execution_id))
