"""Zivo's ETA durable job, DAG, group, and scheduler engine (olli parity + hardened).

Public API matches ``olli/backend/app/eta``:
- ``@eta(...)`` handler registration with Pydantic validation
- ``@eta_scheduler(...)`` periodic schedule registration
- ``submit_job``, ``submit_dag``, ``submit_group``
- ``get_execution``, ``list_execution_jobs``, ``cancel_execution``, ``retry_failed_jobs``
- ``get_parent_results`` (DAG upstream result access via ContextVar)
- ``reap_expired_leases`` (OOM/dead-worker recovery with cascade cancellation)
"""
from eta.context import (
    get_cancel_event,
    get_current_job_id,
    get_current_lease_id,
    get_current_schema,
    get_parent_results,
    is_cancelled,
)
from eta.executions import (
    EtaDagValidationError,
    cancel_execution,
    get_execution,
    list_execution_jobs,
    retry_failed_jobs,
    submit_dag,
    submit_group,
)
from eta.lease import LeaseLostError, reap_expired_leases
from eta.models import (
    EtaExecution,
    EtaExecutionMode,
    EtaExecutionStatus,
    EtaJob,
    JobPriority,
    JobStatus,
    JobWorkload,
)
from eta.registry import eta, get_handler, list_handlers
from eta.scheduler_registry import (
    eta_scheduler,
    get_scheduler_definition,
    list_scheduler_definitions,
)
from eta.schema import ensure_tables
from eta.spec import EtaDagEdge, EtaDagNode, EtaDagSpec
from eta.submit import get_job, submit_job, wait_for_job

__all__ = [
    "eta",
    "eta_scheduler",
    "submit_job",
    "get_job",
    "wait_for_job",
    "submit_dag",
    "submit_group",
    "get_execution",
    "list_execution_jobs",
    "cancel_execution",
    "retry_failed_jobs",
    "EtaDagSpec",
    "EtaDagNode",
    "EtaDagEdge",
    "EtaDagValidationError",
    "EtaExecution",
    "EtaExecutionMode",
    "EtaExecutionStatus",
    "EtaJob",
    "JobPriority",
    "JobStatus",
    "JobWorkload",
    "LeaseLostError",
    "reap_expired_leases",
    "ensure_tables",
    "get_handler",
    "list_handlers",
    "get_scheduler_definition",
    "list_scheduler_definitions",
    "get_parent_results",
    "get_current_job_id",
    "get_current_lease_id",
    "get_current_schema",
    "get_cancel_event",
    "is_cancelled",
]
