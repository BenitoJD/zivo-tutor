#!/usr/bin/env python3
"""Entrypoint for Zivo's ETA IO worker pod (cloud LLM, notes, quizzes, MCQ)."""
from __future__ import annotations

import logging
import os

os.environ.setdefault("ZIVO_ROLE", "worker-io")
os.environ.setdefault("ZIVO_PI_WARM", "1")

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)


def main() -> int:
    import history_db
    import eta.handlers.io  # noqa: F401  (register IO handlers only)
    from eta.handlers.zivo_bridge import ensure_zivo_handlers_registered
    from eta.schema import ensure_tables
    from eta.worker_io import run_eta_worker_io

    history_db.init_db()
    ensure_tables()
    ensure_zivo_handlers_registered()
    return run_eta_worker_io(enable_metrics_server=True)


if __name__ == "__main__":
    raise SystemExit(main())
