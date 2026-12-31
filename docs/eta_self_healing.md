# ETA self-healing system

_End-to-end self-healing for Zivo's continuously running ETA workers, jobs,
schedules, and DAG executions. Built on the existing Postgres queue, lease
reaper, scheduler, and `/livez` `/readyz` `/metrics` endpoints._

## Goals

- Recover from stuck/wedged executions, orphan DAG nodes, expired tenant
  schedule leases, poison jobs, and infra-class (lease expiry / OOM / deploy
  kill) terminal failures without human intervention.
- Never double-execute, never race the lease reaper, never mask a deterministic
  bug by silently retrying it forever, and never act during a DB outage.
- Make every automated decision observable, attributable, verifiable, and
  reversible with one env flag.

## Architecture

Layer model, run every 30s by the scheduler pod via `@eta_scheduler(key="eta.self_heal")`:

1. **Detect** - read-only SQL signals over `eta_jobs`, `eta_executions`,
   `eta_job_dependencies`, `eta_schedules`, `tenant_schedules`, `eta_workers`.
2. **Diagnose** - each signal is classified (`failure_class`) and carries an
   evidence snapshot plus a circuit key.
3. **Remediate** - a small allowlist of idempotent actuators, gated by mode,
   advisory lock, circuit breaker, cooldown, and per-pass action budget.
4. **Verify** - every applied action is re-checked after
   `ETA_HEALING_VERIFY_SECONDS` (default 90s) and marked `verified` or
   `unresolved`.
5. **Learn/Audit** - `public.eta_healing_actions` records every signal,
   proposal, action, outcome, and verification. A failed verification opens a
   per-signature circuit (`public.eta_job_circuits`) that blocks further
   automated actions for `ETA_HEALING_CIRCUIT_COOLDOWN_SECONDS` (default 900s)
   and then allows one half-open probe. Prometheus gauges/counters are exposed
   via the scheduler's `/metrics`.

The whole pass runs in one transaction holding
`pg_try_advisory_xact_lock(774298700)`. Any DB error rolls back the pass and no
action is taken. The healer never touches `running` rows owned by the lease
reaper and never resets `attempts`.

## Schema (`migrations/versions/public/p0036_self_healing.py`)

| Object | Purpose |
| --- | --- |
| `public.eta_workers` | Worker presence heartbeat: `worker_id`, `role`, `workload`, `concurrency`, `active_jobs`, `last_heartbeat`. |
| `public.eta_healing_actions` | Audit trail: `signal`, `failure_class`, `target_type/id`, `action`, `reason`, `evidence`, `dry_run`, `outcome`, `circuit_key`, `verify_after`, `verified_at`. |
| `public.eta_dead_letters` | Quarantined poison jobs (`job_id` PK, `signature`, `job_name`, `reason`, `payload`). |
| `public.eta_job_circuits` | Per-signature breaker: `closed` / `open` / `half_open`, `failure_count`, `opened_at`. |
| `public.eta_jobs.heal_count` | Separate infra-requeue budget (default max 2); `attempts`/`max_attempts` are untouched by healing. |
| `public.eta_schedules.lease_owner/lease_expires_at` | Scheduler reservation lease so `next_run_at` advances only after a run is recorded. |

## Signals and actuators

| Signal | Detection | Action (enforce mode) | Safety |
| --- | --- | --- | --- |
| `execution_drift` | Active execution with job rows but no queued/running jobs | `repair_execution_state` via `update_execution_state` | Idempotent; reuses canonical rollup. |
| `orphan_children` | Queued job whose parent is `failed`/`cancelled` | `cancel_orphan_children` via `cancel_descendants` + rollup | Cannot run anyway; canonical cascade. |
| `expired_schedule_leases` | `tenant_schedules.lease_expires_at < now()` | `release_tenant_schedule_lease` (clear lease) | Single-row idempotent update. |
| `poison_signatures` | ≥ N terminal failed jobs sharing `(name, error prefix)` in window (excludes lease-expiry/upstream errors) | `quarantine_poison_jobs` inserts into `eta_dead_letters` | Never retries; bounded insert; dead-letter rows excluded from future signals/requeues. |
| `requeue_candidates` | Terminal failed job with `error LIKE 'Worker lease expired%'`, `heal_count < max`, not quarantined | `requeue_infra_failed_job` CAS on `(id, status, attempts, heal_count)`; increments `heal_count`; jittered `run_after`; wakes workload | Infra-only; never touches running rows; never resets attempts; circuit per job name + error signature. |
| `stuck_queues` | Eligible queued job older than threshold + no fresh heartbeat in `eta_workers` for its workload | `alert_no_worker` (audit only, `escalated`) | Never mutates; rate-limited by cooldown. |
| `schedule_drift` | Enabled, non-orphaned `eta_schedules` overdue > 2 intervals with no active lease | `alert_schedule_overdue` (audit only) | Never mutates; current scheduler loop re-claims expired leases itself. |

In `dry_run` (default) mode every signal is written to `eta_healing_actions`
with `outcome='dry_run'` and no state changes. `ETA_HEALING_ENABLED=0` is the
global kill switch (`mode=off`, no reads/writes).

### Mode and tuning env

| Env | Default | Meaning |
| --- | --- | --- |
| `ETA_HEALING_MODE` | `dry_run` | `off` / `dry_run` / `enforce`. Compose and k8s start in `dry_run`. |
| `ETA_HEALING_ENABLED` | `1` | Global kill switch; `0/false/off` disables all healing work. |
| `ETA_HEALING_MAX_ACTIONS_PER_PASS` | `25` | Applied-action budget per pass (excess recorded in summary `capped`). |
| `ETA_HEALING_COOLDOWN_SECONDS` | `300` | Minimum gap between actions for the same `(signal, target, action)`. |
| `ETA_HEALING_VERIFY_SECONDS` | `90` | Delay before verifying an applied action. |
| `ETA_HEALING_CIRCUIT_COOLDOWN_SECONDS` | `900` | Open-circuit wait before one half-open probe. |
| `ETA_HEALING_MAX_REQUEUES` | `2` | Per-job infra requeue budget (`heal_count`). |
| `ETA_HEALING_QUEUE_STUCK_SECONDS` | `120` | Queued-age threshold for the no-worker alert. |
| `ETA_HEALING_WORKER_STALE_SECONDS` | `45` | Freshness threshold for `eta_workers` heartbeats. |
| `ETA_HEALING_POISON_MIN_JOBS` | `2` | Failed jobs sharing a signature before quarantine. |
| `ETA_HEALING_REQUEUE_JITTER_SECONDS` | `5` | Max random `run_after` delay for requeued jobs (thundering-herd guard). |

## Worker/runtime hardening included

- **Worker presence heartbeats**: `eta/workers.py` `WorkerPresence` upserts
  `eta_workers` every `ETA_WORKER_HEARTBEAT_SECONDS` (default 5s) from both
  worker pools and the scheduler loop; failures are swallowed. Stale rows are
  pruned by the hourly prune schedule.
- **DB-aware `/readyz`**: workers/scheduler call `WorkerMetrics.record_db_health`
  around their DB work. `/readyz` returns 503 when draining **or** the last DB
  interaction failed; `/livez` stays DB-independent so a DB blip never
  restart-loops pods. `eta_worker_db_ready` gauge is exported.
- **In-process watchdog**: `WorkerMetrics.start_watchdog()` exits the process
  (`os._exit(1)`) if the main loop heartbeat is older than
  `ETA_WATCHDOG_STALE_SEC` (default `2 × ETA_LOOP_STALE_SEC`), giving Compose
  the same self-restart behavior as k8s liveness probes. Disable with
  `ETA_WATCHDOG_ENABLED=0`.
- **k8s startupProbe** added to `worker-io`, `worker-cpu`, `scheduler` values
  (DB can be unavailable at boot without CrashLoopBackOff).
- **Scheduler lease protocol**: `_reserve_due_schedules` now sets
  `lease_owner/lease_expires_at` without advancing `next_run_at`;
  `_record_schedule_result` advances `next_run_at` and clears the lease only
  after the run completes. A crash/redeploy mid-run retries the tick after the
  lease expires (`ETA_SCHEDULER_LEASE_SECONDS`, default 300s) instead of
  silently skipping it.
- **Reaper cancel race**: `reap_expired_leases` marks a dead-worker job whose
  `cancel_requested` is set as `cancelled` (with descendant cascade) instead of
  requeueing it.
- **Webhook outbox cleanup**: terminal failure of `zivo.webhook.deliver`
  (handler path and reaper path) deletes the matching `public.webhook_outbox`
  row so a dead delivery is not re-enqueued every cycle.
- **Handler timeouts**: every built-in ETA handler now declares `timeout_sec`
  (no handler can extend its lease forever and wedge a pool slot).
- **Retry backoff**: handler retries use exponential backoff with jitter
  (`ETA_RETRY_BACKOFF=1`, capped by `ETA_RETRY_MAX_SECONDS=300`) instead of a
  fixed 5s delay.

## Human escalation (never auto-fixed)

- DB outage/lock contention, migration issues, mass lease loss.
- Repeated poison/OOM failures after `heal_count` / `max_attempts` exhausted
  (now visible in `eta_dead_letters`).
- Scheduler duplicate/missed-tick suspicion (`schedule_drift` alerts).
- Circuit-open signatures (`eta_job_circuits.state = 'open'`) and repeated
  `unresolved` verification rows.

Red flags to watch in `eta_healing_actions`: remediation rate spikes, actions
repeating for the same target, same job requeued more than its `heal_count`
budget, dead-letter growth, actions occurring during DB errors.

## Rollout

1. **Observe** (default): deploy with `ETA_HEALING_MODE=dry_run` for 1-2 weeks
   and review `eta_healing_actions` (`outcome='dry_run'`) plus `eta_heal_signals`.
2. **Enforce**: set `ETA_HEALING_MODE=enforce` (compose `.env` or k8s scheduler
   values). Watch `eta_heal_actions_total{outcome="applied|verified|unresolved|skipped_circuit"}`
   and circuit rows.
3. **Tune/retire**: adjust thresholds/cooldowns; any signature that keeps
   healing repeatedly is a bug report, not a success.

## Files

- `eta/healing.py` - signals, actuators, verification, circuits, metrics.
- `eta/workers.py` - worker presence heartbeat + stale pruning.
- `eta/metrics.py` - DB-aware `/readyz`, watchdog, healing gauges.
- `eta/worker_core.py` - presence heartbeat, DB health, watchdog, retry backoff,
  webhook outbox drop helper.
- `eta/lease.py` - reaper cancel-race handling, outbox cleanup on terminal fail.
- `eta/scheduler_runtime.py` - lease-based schedule reservation/recording,
  scheduler presence/health/watchdog.
- `eta/schedules/maintenance.py` - `eta.self_heal` schedule + prune of workers
  and old healing actions.
- `eta/handlers/io.py`, `eta/handlers/cpu.py` - explicit timeouts on every handler.
- `migrations/versions/public/p0036_self_healing.py` - schema.
- `test_eta_self_healing.py` - integration tests for every signal/actuator,
  verification, circuit breaker, scheduler crash retry, reaper cancel race,
  readyz/watchdog, backoff, handler timeouts.
