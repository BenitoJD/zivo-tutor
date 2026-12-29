"""DAG specification dataclasses for ETA group and DAG executions."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, List, Optional

from eta.models import JobPriority, JobWorkload


@dataclass(frozen=True)
class EtaDagNode:
    key: str
    name: str
    payload: Any
    workload: Optional[JobWorkload] = None
    priority: Optional[JobPriority] = None
    run_after: Optional[datetime] = None
    max_attempts: Optional[int] = None
    dedupe_key: Optional[str] = None


@dataclass(frozen=True)
class EtaDagEdge:
    source: str
    target: str


@dataclass(frozen=True)
class EtaDagSpec:
    name: str
    nodes: List[EtaDagNode]
    edges: List[EtaDagEdge] = field(default_factory=list)
    priority: Optional[JobPriority] = None
