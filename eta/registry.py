"""Handler decorator and registry for ETA jobs."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

from pydantic import BaseModel

from eta.models import JobPriority, JobWorkload


@dataclass(frozen=True)
class EtaHandler:
    name: str
    fn: Callable[[Any], Any]
    input_model: Optional[type[BaseModel]]
    output_model: Optional[type[BaseModel]]
    workload: JobWorkload
    priority: JobPriority
    max_attempts: int = 3
    lease_sec: Optional[float] = None
    timeout_sec: Optional[float] = None


_REGISTRY: Dict[str, EtaHandler] = {}


def eta(
    *,
    name: str,
    workload: JobWorkload = JobWorkload.io,
    priority: JobPriority = JobPriority.MEDIUM,
    input_model: Optional[type[BaseModel]] = None,
    output_model: Optional[type[BaseModel]] = None,
    max_attempts: int = 3,
    lease_sec: Optional[float] = None,
    timeout_sec: Optional[float] = None,
) -> Callable[[Callable[[Any], Any]], Callable[[Any], Any]]:
    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("ETA handler name must be non-empty")
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")

    def decorator(fn: Callable[[Any], Any]) -> Callable[[Any], Any]:
        _REGISTRY[clean_name] = EtaHandler(
            name=clean_name,
            fn=fn,
            input_model=input_model,
            output_model=output_model,
            workload=JobWorkload(workload),
            priority=JobPriority(priority),
            max_attempts=int(max_attempts),
            lease_sec=float(lease_sec) if lease_sec is not None else None,
            timeout_sec=float(timeout_sec) if timeout_sec is not None else None,
        )
        return fn

    return decorator


def get_handler(name: str) -> Optional[EtaHandler]:
    return _REGISTRY.get(str(name or "").strip())


def list_handlers() -> Dict[str, EtaHandler]:
    return dict(_REGISTRY)


def clear_handlers_for_tests() -> None:
    _REGISTRY.clear()


def normalize_payload(handler: Optional[EtaHandler], payload: Any) -> Dict[str, Any]:
    if handler and handler.input_model is not None:
        model = handler.input_model.model_validate(payload)
        return model.model_dump(mode="json")
    if isinstance(payload, BaseModel):
        return payload.model_dump(mode="json")
    if isinstance(payload, dict):
        return dict(payload)
    raise ValueError("ETA job payload must normalize to a JSON object")


def normalize_result(handler: Optional[EtaHandler], result: Any) -> Dict[str, Any]:
    if result is None:
        return {}
    if handler and handler.output_model is not None:
        model = handler.output_model.model_validate(result)
        return model.model_dump(mode="json")
    if isinstance(result, BaseModel):
        return result.model_dump(mode="json")
    if isinstance(result, dict):
        return dict(result)
    return {"value": result}
