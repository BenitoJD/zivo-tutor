"""Periodic catalog/prep maintenance schedules executed by the ETA scheduler worker."""
from __future__ import annotations

import logging

from eta.scheduler_registry import eta_scheduler

logger = logging.getLogger(__name__)


@eta_scheduler(key="zivo.catalog.ops", every_minutes=2)
def schedule_catalog_ops() -> None:
    """Roll answer stats, submit due report-triage jobs and write the ops heartbeat."""
    import catalog_ops
    import flags

    if not flags.flag("ZIVO_PREP", True):
        return
    try:
        catalog_ops.ops_tick()
    except Exception as exc:
        logger.warning("[catalog-scheduler] ops tick failed: %r", exc)
