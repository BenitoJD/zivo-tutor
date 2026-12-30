# MCQ Studio core

Bulk, exam-aware MCQ generation from uploaded or pasted study material.

## Architecture

- `content_map.py`: builds offset-accurate Content Maps (pages, slides, sheets, sections, timestamps)
  and resolves scopes into frozen text chunks. Maps are cached in `document_structures` keyed by
  the stored text hash and invalidated on document edits.
- `exam_profiles.py` + `exam_profiles/catalog.json`: versioned blueprint data for 20 profiles with a digest.
  Unknown profiles fail explicitly; Custom is a normal validated profile. The catalog now includes
  `defence-cds-nda` and `teaching-ctet-tet` alongside the existing school, government, banking,
  railway, entrance and professional profiles.
- `mcq_formats.py`: question format registry. `single_best`, fixed-order `assertion_reason` and the
  exam-paper single-best formats `statement_based`, `match_list`, `sequence_order`,
  `exception_negative`, `case_passage`, `numerical_calculation` and `data_interpretation` are enabled.
  `multi_select` and `numerical_entry` remain registered placeholders until bank and grader support
  their answer shapes.
- `mcq_studio.py`: pure engine for capacity estimation, count allocation, prompt rendering,
  JSON reply validation, source-quote grounding, quality scoring, near-duplicate detection and
  deterministic selection with answer-index balancing. The authoring prompt is informed by the
  official question papers studied in `docs/mcq_question_paper_research.md`: statement sets,
  match lists, assertion-reason, order, case, numerical and data formats, explicit format and
  cognitive quotas, content-based explanations, and distractor rules drawn from real papers.
- `mcq_jobs.py`: `mcq_generate` background handler. Payload is `{"pack_id": n}`; the frozen plan,
  chunks, checkpoints and usage live in `quiz_packs.meta` and `mcq_job_batches`.
- `feature_mcq.py`: authenticated HTTP routes (priority 45, flag `ZIVO_MCQ_BULK`, default on).
- `web/features/mcq_studio.js` + `.css`: Practice page wizard mounted through
  `ZivoPractice` packs tab.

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

- **Web/worker split**: run the web server with `ZIVO_ROLE=web` and one or more `run_eta_worker_io.py`
  pods. Web submissions enqueue native ETA DAGs; workers claim nodes from the shared ETA queue.
- **Lease-based claims**: ETA jobs carry `locked_by`, `lease_id`, and `lease_expires_at`.
  Workers renew leases during execution; the ETA reaper requeues expired nodes up to
  `max_attempts` and resumes from MCQ batch checkpoints instead of failing another live worker's job.
- **Central MCQ queue**: `mcq_generate` jobs are native ETA fan-out DAGs (`zivo.mcq_generate:<pack>:r<seq>`) claimed from `public.eta_jobs` with `FOR UPDATE SKIP LOCKED` by `zivo-worker-io`; stale leases are requeued or failed by the ETA reaper.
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
question bank provenance, job stage/detail/lease columns (legacy `public.job_queue` was removed in v30),
the `mcq_generate` job kind, `public.auth_usage.mcq_calls`, and `public.rate_limits`. The 12-item quick-pack
endpoints, prompts and export format remain unchanged; bulk export/import uses at most 300
items with a 2 MB import cap when the `bulk` marker or `exam_profile` field is present.

## Defaults

- Max 300 questions per job, max 12 questions per Pi call, chunk target 6000 chars (max 8000).
- `ZIVO_MCQ_CHUNK_TIMEOUT` used by handler (180s per call),
  `ZIVO_MCQ_THINKING` default medium.
- Feature flag: `ZIVO_MCQ_BULK` (default on; set `0` to return 404 `feature_disabled`).
