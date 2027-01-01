#!/usr/bin/env python3
"""Entrypoint for Zivo's ETA CPU worker pod (Chromium, ffmpeg, audio/audiobooks)."""
from __future__ import annotations

import logging
import os

os.environ.setdefault("ZIVO_ROLE", "worker-cpu")

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)


def main() -> int:
    import history_db
    import eta.handlers.cpu  # noqa: F401  (register CPU handlers only)
    from eta.schema import ensure_tables
    from eta.worker_cpu import run_eta_worker_cpu

    history_db.init_db()
    ensure_tables()
    try:
        import upload_service

        upload_service.cleanup_local_upload_temp_files()
    except Exception:
        pass
    return run_eta_worker_cpu(enable_metrics_server=True)


if __name__ == "__main__":
    raise SystemExit(main())
