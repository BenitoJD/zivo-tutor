"""Periodic catalog/prep maintenance schedules executed by the ETA scheduler worker."""
from __future__ import annotations

import logging

from eta.scheduler_registry import eta_scheduler

logger = logging.getLogger(__name__)


@eta_scheduler(key="zivo.catalog.ops", every_minutes=2)
def schedule_catalog_ops() -> None:
    """Roll stats, reconcile old tasks, plan refills and dispatch due catalog jobs."""
    import catalog_ops
    import catalog_seed
    import flags

    if not flags.flag("ZIVO_PREP", True):
        return
    try:
        catalog_seed.ensure_catalog()
        catalog_ops.ops_tick()
    except Exception as exc:
        logger.warning("[catalog-scheduler] ops tick failed: %r", exc)
