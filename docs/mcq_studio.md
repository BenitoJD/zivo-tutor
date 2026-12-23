# MCQ Studio core

Bulk, exam-aware MCQ generation from uploaded or pasted study material.

## Architecture

- `content_map.py`: builds offset-accurate Content Maps (pages, slides, sheets, sections, timestamps)
  and resolves scopes into frozen text chunks. Maps are cached in `document_structures` keyed by
  the stored text hash and invalidated on document edits.
- `exam_profiles.py` + `exam_profiles/catalog.json`: versioned exam blueprint data with a digest.
  Unknown profiles fail explicitly; Custom is a normal validated profile.
- `mcq_formats.py`: question format registry. `single_best` (4 options, or 5 for banking profiles)
  and fixed-order `assertion_reason` are enabled; future formats are registered placeholders.
- `mcq_studio.py`: pure engine for capacity estimation, count allocation, prompt rendering,
  JSON reply validation, source-quote grounding, quality scoring, near-duplicate detection and
  deterministic selection with answer-index balancing.
- `mcq_jobs.py`: `mcq_generate` background handler. Payload is `{"pack_id": n}`; the frozen plan,
  chunks, checkpoints and usage live in `quiz_packs.meta` and `mcq_job_batches`.
- `feature_mcq.py`: authenticated HTTP routes (priority 45, flag `ZIVO_MCQ_BULK`, default on).
- `web/features/mcq_studio.js` + `.css`: Practice page wizard mounted through
  `ZivoPractice` packs tab; legacy quick pack stays available inside a collapsed `<details>`.

## API

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/mcq/analyze` | Content Map, sections, capacity estimate, profile catalog and quota |
| GET | `/api/documents/<id>/content-map` | Cached Content Map for one shelf document |
| POST | `/api/mcq/jobs` | Create a background MCQ job (supports `Idempotency-Key`) |
| GET | `/api/mcq/jobs?active=1` | Active generation jobs and pack summaries |
| GET | `/api/mcq/jobs/<id>` | Job progress (`stage`, `detail`) and pack summary |
| POST | `/api/mcq/jobs/<id>/cancel` | Cancel a pending or running job |
| POST | `/api/mcq/packs/<id>/resume` | Resume a partial, cancelled or failed pack as a new run |
| GET | `/api/quiz_packs` | Saved packs |
| GET | `/api/quiz_packs/<id>/items` | Paginated pack items with provenance |
| GET | `/api/banks?pack_id=<id>` | Question bank filtered by pack membership |

All routes are tenant-scoped by the existing auth layer and covered by `api_tokens._ROUTE_RULES`
(including generic `/api/jobs*` polling and cancel). Errors use `{ok: false, error, error_code}`.

## Scale wiring

- **Web/worker split**: run the web server with `ZIVO_ROLE=web` (or `ZIVO_RUN_JOB_WORKERS=0`);
  run one or more workers with `python3 job_worker.py`. Web submissions still enqueue jobs; workers
  claim them from the shared queue.
- **Lease-based claims**: jobs carry `lease_owner`, `lease_expires_at`, `lease_heartbeat_at`.
  Workers renew leases during execution. Startup reconciliation only reclaims expired leases and
  requeues `mcq_generate` checkpoints up to `ZIVO_JOB_MAX_RESUMES` (default 5) instead of failing
  another live worker's job.
- **Central MCQ queue**: `mcq_generate` jobs are indexed in `public.job_queue`, claimed with
  `FOR UPDATE SKIP LOCKED` without scanning every tenant schema. Stale rows for dropped schemas
  are failed and skipped safely.
- **Quota and rate limits**: each actual Pi chunk call atomically consumes one `mcq_calls` slot
  (`ZIVO_DAILY_MCQ_CALLS`, default 60). `public.rate_limits` provides a DB-backed fixed-window
  limiter shared across web processes (`ZIVO_MCQ_CREATE_PER_MIN` default 10,
  `ZIVO_MCQ_RESUME_PER_MIN` default 20).
- **Pi concurrency**: `run_quiz_pack` and `run_mcq_chunk` share one configurable process-wide
  `BoundedSemaphore` (`ZIVO_QUIZ_CONCURRENCY`, default 2). Scale by adding worker processes.
- **DB pool**: `ZIVO_DB_POOL_MAX_ACTIVE` (default 64) and `ZIVO_DB_POOL_WAIT_SEC` (default 20)
  bound checked-out connections per process instead of failing PostgreSQL under bursts.

## Schema v22

Adds `document_structures`, `quiz_pack_items`, `mcq_job_batches`, quiz pack metadata columns,
question bank provenance, job stage/detail/resume/lease columns, the `mcq_generate` job kind,
`public.auth_usage.mcq_calls`, and `public.job_queue` / `public.rate_limits`. Legacy 12-item quiz
pack endpoints, prompts and export format remain unchanged; bulk export/import uses at most 300
items with a 2 MB import cap when the `bulk` marker or `exam_profile` field is present.

## Defaults

- Max 300 questions per job, max 12 questions per Pi call, chunk target 6000 chars (max 8000).
- `ZIVO_JOB_MCQ_TIMEOUT` 1800s, `ZIVO_MCQ_CHUNK_TIMEOUT` used by handler (180s per call),
  `ZIVO_MCQ_THINKING` default medium.
- Feature flag: `ZIVO_MCQ_BULK` (default on; set `0` to return 404 `feature_disabled`).
