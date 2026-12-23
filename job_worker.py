#!/usr/bin/env python3
"""Dedicated background worker entrypoint for Zivo jobs.

Run the web server with ``ZIVO_ROLE=web`` (or ``ZIVO_RUN_JOB_WORKERS=0``) and run
one or more worker processes with this script. Workers claim jobs through the
shared queue/leases in PostgreSQL, so several workers can run concurrently.
"""
from __future__ import annotations

import os
import signal
import time

os.environ.setdefault("ZIVO_ROLE", "worker")


def main() -> int:
    import history_db
    import job_runner
    import mcq_jobs
    import mcq_studio
    import studio_jobs
    import tutor_harness

    try:
        history_db.init_db()
    except Exception as exc:
        print("[worker] database init failed: %r" % (exc,), flush=True)
    tutor_harness.set_mcq_studio_system_prompt(mcq_studio.MCQ_STUDIO_SYSTEM)
    try:
        studio_jobs.ensure_handlers()
    except Exception as exc:
        print("[worker] studio handler registration failed: %r" % (exc,), flush=True)
    mcq_jobs.ensure_handlers()
    job_runner.wake()
    print("[worker] Zivo job worker ready (pid=%d, concurrency=%d)" % (
        os.getpid(), job_runner._max_concurrent()), flush=True)
    stop = False

    def _stop(*_args):
        nonlocal stop
        stop = True

    try:
        signal.signal(signal.SIGINT, _stop)
        signal.signal(signal.SIGTERM, _stop)
    except Exception:
        pass
    while not stop:
        time.sleep(0.5)
    try:
        job_runner.pause_for_tests()
        job_runner.reset_for_tests(clear_handlers=False)
    except Exception:
        pass
    print("[worker] stopped", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
