#!/usr/bin/env python3
"""Entrypoint for Zivo's ETA IO worker pod (cloud LLM, notes, quizzes, MCQ)."""
from __future__ import annotations

import logging
import os

os.environ.setdefault("ZIVO_ROLE", "worker-io")
os.environ.setdefault("ZIVO_PI_WARM", "1")
os.environ.setdefault("ZIVO_PREGEN", "1")
os.environ.setdefault("ZIVO_ANSWER_CACHE", "1")

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)


def _start_cross_pod_listener():
    """Subscribe this worker pod to cross-pod cancel/evict signals from web pods."""
    try:
        import runtime_state
        if not runtime_state.enabled():
            return None
        import tutor_app
        listener = runtime_state.CrossPodListener(
            on_chat_cancel=tutor_app._handle_remote_chat_cancel,
            on_warm_evict=tutor_app._handle_remote_warm_evict,
        )
        listener.start()
        return listener
    except Exception as exc:
        print("[eta-io] cross-pod listener unavailable: %r" % (exc,), flush=True)
        return None


def main() -> int:
    import history_db
    import eta.handlers.io  # noqa: F401  (register IO handlers only)
    from eta.schema import ensure_tables
    from eta.worker_io import run_eta_worker_io

    history_db.init_db()
    ensure_tables()
    try:
        import upload_service

        upload_service.cleanup_local_upload_temp_files()
    except Exception:
        pass
    listener = _start_cross_pod_listener()
    try:
        return run_eta_worker_io(enable_metrics_server=True)
    finally:
        if listener is not None:
            listener.stop()


if __name__ == "__main__":
    raise SystemExit(main())
