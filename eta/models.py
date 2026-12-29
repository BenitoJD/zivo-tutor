"""Data models and enums for Zivo's ETA durable job and DAG engine."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, Optional


class JobStatus(str, Enum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"


class JobWorkload(str, Enum):
    io = "io"
    cpu = "cpu"


class JobPriority(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class EtaExecutionMode(str, Enum):
    group = "group"
    dag = "dag"


class EtaExecutionStatus(str, Enum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    partial_failed = "partial_failed"
    failed = "failed"
    cancelled = "cancelled"


TERMINAL_JOB_STATUSES = frozenset({
    JobStatus.succeeded.value,
    JobStatus.failed.value,
    JobStatus.cancelled.value,
})


def _coerce_enum(enum_cls: type[Enum], value: Any, default: Enum) -> Any:
    if isinstance(value, enum_cls):
        return value
    if value is None:
        return default
    raw = str(value).strip()
    for member in enum_cls:
        if member.value == raw or member.value.lower() == raw.lower():
            return member
    return default


@dataclass
class EtaJob:
    id: str
    name: str
    status: JobStatus
    workload: JobWorkload
    priority: JobPriority
    schema_name: str = "public"
    user_id: Optional[str] = None
    execution_id: Optional[str] = None
    node_key: Optional[str] = None
    dedupe_key: Optional[str] = None
    payload: Dict[str, Any] = field(default_factory=dict)
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    run_after: Optional[datetime] = None
    attempts: int = 0
    max_attempts: int = 3
    locked_by: Optional[str] = None
    locked_at: Optional[datetime] = None
    lease_id: Optional[str] = None
    lease_expires_at: Optional[datetime] = None
    cancel_requested: bool = False
    progress: int = 0
    stage: str = ""
    detail: Dict[str, Any] = field(default_factory=dict)
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    @classmethod
    def from_row(cls, row: Dict[str, Any]) -> "EtaJob":
        return cls(
            id=str(row["id"]),
            name=str(row["name"]),
            status=_coerce_enum(JobStatus, row.get("status"), JobStatus.queued),
            workload=_coerce_enum(JobWorkload, row.get("workload"), JobWorkload.io),
            priority=_coerce_enum(JobPriority, row.get("priority"), JobPriority.MEDIUM),
            schema_name=str(row.get("schema_name") or "public"),
            user_id=str(row["user_id"]) if row.get("user_id") is not None else None,
            execution_id=str(row["execution_id"]) if row.get("execution_id") is not None else None,
            node_key=str(row["node_key"]) if row.get("node_key") is not None else None,
            dedupe_key=str(row["dedupe_key"]) if row.get("dedupe_key") is not None else None,
            payload=dict(row.get("payload") or {}) if isinstance(row.get("payload"), dict) else {},
            result=dict(row["result"]) if isinstance(row.get("result"), dict) else None,
            error=str(row["error"]) if row.get("error") is not None else None,
            run_after=row.get("run_after"),
            attempts=int(row.get("attempts") or 0),
            max_attempts=int(row.get("max_attempts") or 3),
            locked_by=str(row["locked_by"]) if row.get("locked_by") is not None else None,
            locked_at=row.get("locked_at"),
            lease_id=str(row["lease_id"]) if row.get("lease_id") is not None else None,
            lease_expires_at=row.get("lease_expires_at"),
            cancel_requested=bool(row.get("cancel_requested")),
            progress=int(row.get("progress") or 0),
            stage=str(row.get("stage") or ""),
            detail=dict(row.get("detail") or {}) if isinstance(row.get("detail"), dict) else {},
            started_at=row.get("started_at"),
            finished_at=row.get("finished_at"),
            created_at=row.get("created_at"),
            updated_at=row.get("updated_at"),
        )


@dataclass
class EtaExecution:
    id: str
    name: str
    mode: EtaExecutionMode
    status: EtaExecutionStatus
    priority: JobPriority
    schema_name: str = "public"
    user_id: Optional[str] = None
    total_jobs: int = 0
    queued_jobs: int = 0
    running_jobs: int = 0
    succeeded_jobs: int = 0
    failed_jobs: int = 0
    cancelled_jobs: int = 0
    cancel_requested: bool = False
    error: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None

    @classmethod
    def from_row(cls, row: Dict[str, Any]) -> "EtaExecution":
        return cls(
            id=str(row["id"]),
            name=str(row["name"]),
            mode=_coerce_enum(EtaExecutionMode, row.get("mode"), EtaExecutionMode.dag),
            status=_coerce_enum(EtaExecutionStatus, row.get("status"), EtaExecutionStatus.queued),
            priority=_coerce_enum(JobPriority, row.get("priority"), JobPriority.MEDIUM),
            schema_name=str(row.get("schema_name") or "public"),
            user_id=str(row["user_id"]) if row.get("user_id") is not None else None,
            total_jobs=int(row.get("total_jobs") or 0),
            queued_jobs=int(row.get("queued_jobs") or 0),
            running_jobs=int(row.get("running_jobs") or 0),
            succeeded_jobs=int(row.get("succeeded_jobs") or 0),
            failed_jobs=int(row.get("failed_jobs") or 0),
            cancelled_jobs=int(row.get("cancelled_jobs") or 0),
            cancel_requested=bool(row.get("cancel_requested")),
            error=str(row["error"]) if row.get("error") is not None else None,
            created_at=row.get("created_at"),
            updated_at=row.get("updated_at"),
            completed_at=row.get("completed_at"),
        )
