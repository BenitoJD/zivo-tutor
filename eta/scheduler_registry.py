"""Periodic schedule decorator and registry for the ETA scheduler worker."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, Optional


@dataclass(frozen=True)
class EtaSchedulerDefinition:
    key: str
    fn: Callable[[], None]
    interval_seconds: int

    @property
    def every_minutes(self) -> float:
        return self.interval_seconds / 60.0

    def next_run_after(self, now: datetime) -> datetime:
        base = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
        return base + timedelta(seconds=self.interval_seconds)


_SCHEDULER_REGISTRY: Dict[str, EtaSchedulerDefinition] = {}


def eta_scheduler(
    *,
    every_minutes: Optional[int] = None,
    every_seconds: Optional[int] = None,
    key: Optional[str] = None,
) -> Callable[[Callable[[], None]], Callable[[], None]]:
    if every_seconds is not None:
        interval = int(every_seconds)
        if interval < 1:
            raise ValueError("every_seconds must be at least 1")
    elif every_minutes is not None:
        if int(every_minutes) < 1:
            raise ValueError("every_minutes must be at least 1")
        interval = int(every_minutes) * 60
    else:
        raise ValueError("Specify every_minutes or every_seconds")

    def decorator(fn: Callable[[], None]) -> Callable[[], None]:
        schedule_key = (key or f"{fn.__module__}.{fn.__name__}").strip()
        if not schedule_key:
            raise ValueError("schedule key must be non-empty")
        _SCHEDULER_REGISTRY[schedule_key] = EtaSchedulerDefinition(
            key=schedule_key,
            fn=fn,
            interval_seconds=interval,
        )
        return fn

    return decorator


def get_scheduler_definition(key: str) -> Optional[EtaSchedulerDefinition]:
    return _SCHEDULER_REGISTRY.get(str(key or "").strip())


def list_scheduler_definitions() -> Dict[str, EtaSchedulerDefinition]:
    return dict(_SCHEDULER_REGISTRY)


def clear_schedules_for_tests() -> None:
    _SCHEDULER_REGISTRY.clear()
