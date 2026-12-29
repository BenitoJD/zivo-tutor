"""DAG and group execution submission, inspection, cancel, and retry."""
from __future__ import annotations

import uuid
from collections import defaultdict, deque
from typing import Any, Dict, Iterable, List, Optional, Tuple

from psycopg.types.json import Jsonb

from eta.db import eta_session, notify_workload
from eta.execution_state import update_execution_state
from eta.models import (
    EtaExecution,
    EtaExecutionMode,
    EtaExecutionStatus,
    EtaJob,
    JobPriority,
    JobWorkload,
)
from eta.schema import ensure_tables
from eta.spec import EtaDagNode, EtaDagSpec
from eta.submit import insert_job, merge_parent_job_ids, prepare_job_values, resolve_schema


class EtaDagValidationError(ValueError):
    """Raised when an EtaDagSpec fails structural or acyclicity validation."""


def validate_dag(spec: EtaDagSpec) -> None:
    if not str(spec.name or "").strip():
        raise EtaDagValidationError("Execution name is required")
    if not spec.nodes:
        raise EtaDagValidationError("At least one node is required")

    keys = [str(node.key or "").strip() for node in spec.nodes]
    if any(not k for k in keys):
        raise EtaDagValidationError("Node keys must be non-empty")
    if len(set(keys)) != len(keys):
        raise EtaDagValidationError("Node keys must be unique")

    node_key_set = set(keys)
    indegree: Dict[str, int] = {k: 0 for k in node_key_set}
    adjacency: Dict[str, List[str]] = {k: [] for k in node_key_set}

    for edge in spec.edges:
        if edge.source not in node_key_set:
            raise EtaDagValidationError(f"Edge source not found: {edge.source}")
        if edge.target not in node_key_set:
            raise EtaDagValidationError(f"Edge target not found: {edge.target}")
        if edge.source == edge.target:
            raise EtaDagValidationError(f"Self dependency is not allowed: {edge.source}")
        adjacency[edge.source].append(edge.target)
        indegree[edge.target] += 1

    queue = deque([k for k, deg in indegree.items() if deg == 0])
    visited = 0
    while queue:
        node = queue.popleft()
        visited += 1
        for child in adjacency[node]:
            indegree[child] -= 1
            if indegree[child] == 0:
                queue.append(child)

    if visited != len(node_key_set):
        raise EtaDagValidationError("Cycle detected in DAG")


def submit_dag(
    *,
    spec: EtaDagSpec,
    conn: Any = None,
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
    mode: EtaExecutionMode = EtaExecutionMode.dag,
    execution_id: Optional[str | uuid.UUID] = None,
) -> EtaExecution:
    validate_dag(spec)
    ensure_tables()
    sc = resolve_schema(schema_name)
    prio = JobPriority(spec.priority) if spec.priority is not None else JobPriority.MEDIUM
    exec_id = uuid.UUID(str(execution_id)) if execution_id is not None else uuid.uuid4()

    with eta_session(conn) as active:
        with active.transaction():
            active.execute(
                """
                INSERT INTO public.eta_executions (
                    id, name, mode, status, priority, schema_name, user_id,
                    total_jobs, queued_jobs, running_jobs, succeeded_jobs, failed_jobs, cancelled_jobs
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 0, 0, 0, 0)
                """,
                (
                    exec_id,
                    spec.name.strip(),
                    EtaExecutionMode(mode).value,
                    EtaExecutionStatus.queued.value,
                    prio.value,
                    sc,
                    user_id,
                    len(spec.nodes),
                    len(spec.nodes),
                ),
            )

            jobs_by_key: Dict[str, Dict[str, Any]] = {}
            for node in spec.nodes:
                values = prepare_job_values(
                    name=node.name,
                    payload=node.payload,
                    schema_name=sc,
                    user_id=user_id,
                    workload=node.workload,
                    priority=node.priority or prio,
                    run_after=node.run_after,
                    max_attempts=node.max_attempts,
                    execution_id=exec_id,
                    node_key=node.key.strip(),
                    dedupe_key=node.dedupe_key,
                )
                insert_job(active, values)
                jobs_by_key[node.key.strip()] = values

            parent_ids_by_target: Dict[str, List[str]] = defaultdict(list)
            seen_edges = set()
            for edge in spec.edges:
                pair = (edge.source, edge.target)
                if pair in seen_edges:
                    continue
                seen_edges.add(pair)
                src = jobs_by_key[edge.source]
                dst = jobs_by_key[edge.target]
                active.execute(
                    "INSERT INTO public.eta_job_dependencies (job_id, depends_on_job_id) "
                    "VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (dst["id"], src["id"]),
                )
                parent_ids_by_target[edge.target].append(str(src["id"]))

            root_workloads = set()
            for key, values in jobs_by_key.items():
                pids = parent_ids_by_target.get(key)
                if pids:
                    merged = merge_parent_job_ids(values["payload"], pids)
                    active.execute(
                        "UPDATE public.eta_jobs SET payload = %s WHERE id = %s",
                        (Jsonb(merged), values["id"]),
                    )
                else:
                    root_workloads.add(values["workload"])

            for wl in root_workloads:
                notify_workload(active, wl)

            row = active.execute(
                "SELECT * FROM public.eta_executions WHERE id = %s",
                (exec_id,),
            ).fetchone()
        return EtaExecution.from_row(row)


def submit_group(
    *,
    name: str,
    job_name: str,
    items: Iterable[Any],
    conn: Any = None,
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
    priority: JobPriority = JobPriority.MEDIUM,
    workload: Optional[JobWorkload] = None,
    max_attempts: Optional[int] = None,
) -> EtaExecution:
    nodes = [
        EtaDagNode(
            key=f"item-{idx}",
            name=job_name,
            payload=item,
            workload=workload,
            priority=priority,
            max_attempts=max_attempts,
        )
        for idx, item in enumerate(items)
    ]
    if not nodes:
        raise EtaDagValidationError("Group submission requires at least one item")
    spec = EtaDagSpec(name=name, nodes=nodes, edges=[], priority=priority)
    return submit_dag(
        spec=spec,
        conn=conn,
        schema_name=schema_name,
        user_id=user_id,
        mode=EtaExecutionMode.group,
    )


def get_execution(
    execution_id: str | uuid.UUID,
    *,
    conn: Any = None,
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
) -> Optional[EtaExecution]:
    ensure_tables()
    eid = uuid.UUID(str(execution_id))
    clauses = ["id = %s"]
    params: List[Any] = [eid]
    if schema_name is not None:
        clauses.append("schema_name = %s")
        params.append(schema_name)
    if user_id is not None:
        clauses.append("user_id = %s")
        params.append(user_id)
    with eta_session(conn) as active:
        row = active.execute(
            f"SELECT * FROM public.eta_executions WHERE {' AND '.join(clauses)}",
            tuple(params),
        ).fetchone()
    return EtaExecution.from_row(row) if row else None


def list_execution_jobs(
    execution_id: str | uuid.UUID,
    *,
    conn: Any = None,
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
) -> List[EtaJob]:
    ensure_tables()
    eid = uuid.UUID(str(execution_id))
    clauses = ["execution_id = %s"]
    params: List[Any] = [eid]
    if schema_name is not None:
        clauses.append("schema_name = %s")
        params.append(schema_name)
    if user_id is not None:
        clauses.append("user_id = %s")
        params.append(user_id)
    with eta_session(conn) as active:
        rows = active.execute(
            f"SELECT * FROM public.eta_jobs WHERE {' AND '.join(clauses)} ORDER BY created_at ASC, node_key ASC",
            tuple(params),
        ).fetchall()
    return [EtaJob.from_row(r) for r in rows]


def cancel_execution(
    execution_id: str | uuid.UUID,
    *,
    conn: Any = None,
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
) -> Optional[EtaExecution]:
    ensure_tables()
    eid = uuid.UUID(str(execution_id))
    with eta_session(conn) as active:
        with active.transaction():
            ex = get_execution(eid, conn=active, schema_name=schema_name, user_id=user_id)
            if ex is None:
                return None
            cur_queued = active.execute(
                """
                UPDATE public.eta_jobs
                SET status = 'cancelled',
                    cancel_requested = TRUE,
                    error = COALESCE(error, 'Execution cancelled'),
                    locked_by = NULL,
                    locked_at = NULL,
                    lease_id = NULL,
                    lease_expires_at = NULL,
                    progress = 100,
                    finished_at = COALESCE(finished_at, now()),
                    updated_at = now()
                WHERE execution_id = %s AND status = 'queued'
                """,
                (eid,),
            )
            # Running jobs are asked to stop cooperatively; their worker marks
            # them cancelled once it observes the flag.
            cur_running = active.execute(
                """
                UPDATE public.eta_jobs
                SET cancel_requested = TRUE,
                    error = COALESCE(error, 'Execution cancelled'),
                    updated_at = now()
                WHERE execution_id = %s AND status = 'running'
                """,
                (eid,),
            )
            if int(cur_queued.rowcount or 0) + int(cur_running.rowcount or 0) > 0:
                active.execute(
                    "UPDATE public.eta_executions SET cancel_requested = TRUE, updated_at = now() WHERE id = %s",
                    (eid,),
                )
            update_execution_state(active, eid)
            row = active.execute(
                "SELECT * FROM public.eta_executions WHERE id = %s",
                (eid,),
            ).fetchone()
    return EtaExecution.from_row(row) if row else None


def cancel_job(
    job_id: str | uuid.UUID,
    *,
    conn: Any = None,
    schema_name: Optional[str] = None,
) -> Optional[EtaJob]:
    """Cancel one standalone ETA job (queued immediately, running cooperatively)."""
    ensure_tables()
    jid = uuid.UUID(str(job_id))
    clauses = ["id = %s"]
    params: List[Any] = [jid]
    if schema_name is not None:
        clauses.append("schema_name = %s")
        params.append(schema_name)
    with eta_session(conn) as active:
        with active.transaction():
            row = active.execute(
                f"SELECT * FROM public.eta_jobs WHERE {' AND '.join(clauses)} FOR UPDATE",
                tuple(params),
            ).fetchone()
            if row is None:
                return None
            if row.get("status") == "queued":
                row = active.execute(
                    """
                    UPDATE public.eta_jobs
                    SET status = 'cancelled', cancel_requested = TRUE,
                        error = COALESCE(error, 'Cancelled'),
                        locked_by = NULL, locked_at = NULL, lease_id = NULL,
                        lease_expires_at = NULL, progress = 100,
                        finished_at = COALESCE(finished_at, now()), updated_at = now()
                    WHERE id = %s RETURNING *
                    """,
                    (jid,),
                ).fetchone()
                if row.get("execution_id") is not None:
                    update_execution_state(active, row["execution_id"])
            elif row.get("status") == "running":
                row = active.execute(
                    "UPDATE public.eta_jobs SET cancel_requested = TRUE, "
                    "error = COALESCE(error, 'Cancelled'), updated_at = now() "
                    "WHERE id = %s RETURNING *",
                    (jid,),
                ).fetchone()
    return EtaJob.from_row(row) if row else None


def retry_failed_jobs(
    execution_id: str | uuid.UUID,
    *,
    conn: Any = None,
    schema_name: Optional[str] = None,
    user_id: Optional[str] = None,
    retry_cancelled_descendants: bool = True,
) -> Optional[Tuple[EtaExecution, int]]:
    """Re-queue failed nodes (and optionally their cascade-cancelled descendants)."""
    ensure_tables()
    eid = uuid.UUID(str(execution_id))
    with eta_session(conn) as active:
        with active.transaction():
            ex = get_execution(eid, conn=active, schema_name=schema_name, user_id=user_id)
            if ex is None:
                return None

            wls_to_notify = set()
            if retry_cancelled_descendants:
                desc_rows = active.execute(
                    """
                    WITH RECURSIVE descendants AS (
                        SELECT d.job_id
                        FROM public.eta_job_dependencies d
                        JOIN public.eta_jobs failed_root ON failed_root.id = d.depends_on_job_id
                        WHERE failed_root.execution_id = %s
                          AND failed_root.status = 'failed'
                        UNION
                        SELECT d.job_id
                        FROM public.eta_job_dependencies d
                        JOIN descendants ds ON d.depends_on_job_id = ds.job_id
                    )
                    UPDATE public.eta_jobs
                    SET status = 'queued',
                        error = NULL,
                        run_after = NULL,
                        locked_by = NULL,
                        locked_at = NULL,
                        lease_id = NULL,
                        lease_expires_at = NULL,
                        attempts = 0,
                        updated_at = now()
                    WHERE id IN (SELECT job_id FROM descendants)
                      AND status = 'cancelled'
                      AND COALESCE(error, '') LIKE 'Upstream dependency failed:%%'
                    RETURNING workload
                    """,
                    (eid,),
                ).fetchall()
                for r in desc_rows:
                    wls_to_notify.add(str(r["workload"]))
                desc_count = len(desc_rows)
            else:
                desc_count = 0

            failed_rows = active.execute(
                """
                UPDATE public.eta_jobs
                SET status = 'queued',
                    error = NULL,
                    run_after = NULL,
                    locked_by = NULL,
                    locked_at = NULL,
                    lease_id = NULL,
                    lease_expires_at = NULL,
                    attempts = 0,
                    updated_at = now()
                WHERE execution_id = %s AND status = 'failed'
                RETURNING workload
                """,
                (eid,),
            ).fetchall()
            for r in failed_rows:
                wls_to_notify.add(str(r["workload"]))

            update_execution_state(active, eid)
            for wl in wls_to_notify:
                notify_workload(active, wl)
            row = active.execute(
                "SELECT * FROM public.eta_executions WHERE id = %s",
                (eid,),
            ).fetchone()
            return (EtaExecution.from_row(row), len(failed_rows) + desc_count)
