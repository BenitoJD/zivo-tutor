# PostgreSQL migrations (Alembic)

Zivo uses SQL-first Alembic revisions in `migrations/versions/` with two independent histories:

- **Tenant history** (`migrations/versions/tenant`, `alembic.ini`, version table `alembic_version`):
  one copy per workspace schema. The owner account uses `public`; other accounts use `u_<hash>`
  schemas and guest previews use `g_<hash>` schemas. Revisions `t0018` through `t0030` mirror the
  frozen v18 baseline and the legacy v19-v30 schema waves.
- **Public control plane** (`migrations/versions/public`, `alembic-public.ini`, version table
  `alembic_version_public`): shared tables in `public` for Google accounts/quotas, access requests,
  share registry, rate limits, ETA queue/executions/jobs/schedules, runtime coordination state,
  chat turn events, webhook outbox, tenant schedules and proof signing keys. Revisions `p0018`
  through `p0031` mirror the old public waves plus the platform tables.

## Runtime behavior

`history_db.init_db()` automatically upgrades the current tenant schema and the public control
plane (`history_db._ensure_schema()` / `_ensure_auth_tables()`). ETA, runtime-state, scheduler,
chat-turn-event and proof-key setup call `schema_migrations.ensure_public_schema()` instead of
issuing ad-hoc DDL.

Existing databases created by the old `schema_state`/`auth_schema_state` wave runner are detected
when no Alembic version row exists; the matching revision is stamped first and only newer
revisions run. Existing data and schemas are not rebuilt from scratch. `schema_state` and
`auth_schema_state` remain as compatibility stamps for sharing/api-token schema guards.

## CLI

```bash
# Upgrade/inspect one tenant schema (defaults to public; set ZIVO_SCHEMA for a workspace)
ZIVO_DATABASE_URL=postgresql:///zivo_tutor ZIVO_SCHEMA=public alembic -c alembic.ini upgrade head
ZIVO_DATABASE_URL=postgresql:///zivo_tutor ZIVO_SCHEMA=u_abcd1234 alembic -c alembic.ini upgrade head
ZIVO_DATABASE_URL=postgresql:///zivo_tutor ZIVO_SCHEMA=public alembic -c alembic.ini current

# Upgrade the public control plane
ZIVO_DATABASE_URL=postgresql:///zivo_tutor alembic -c alembic-public.ini upgrade head
```

`ZIVO_DATABASE_URL` is resolved with the same fallback as the app (`DATABASE_URL`, then the local
`zivo_tutor` database). `migrations/env.py` switches `search_path` to the target tenant schema and
uses PostgreSQL advisory locks so concurrent web/worker starts serialize DDL. Revisions are
forward-only; add new schema changes as a new revision in the matching versions directory.

## Tests

`test_alembic_migrations.py` covers fresh tenant upgrades, v18 legacy stamping, v30 legacy stamping
without data rebuild, linear single-head histories and the public control-plane upgrade. The
existing `test_schema_migrations.py` checks the v18-to-current upgrade, schema registry parity and
the public wave state.
