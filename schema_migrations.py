#!/usr/bin/env python3
"""Programmatic Alembic migrations for Zivo's tenant and public schemas.

Zivo has two independent migration histories:

* ``tenant``: one branch per workspace schema (``public`` owner schema and every
  ``u_*`` / ``g_*`` tenant schema). Version table: ``alembic_version``.
* ``public``: control-plane tables shared by every tenant (accounts, quotas,
  registry, ETA queue, runtime coordination, chat turn events and proof keys)
  in the ``public`` schema. Version table: ``alembic_version_public``.

Both histories are SQL-first Alembic revisions under
``migrations/versions/{tenant,public}``. Existing databases created by the
legacy ``schema_state`` / ``auth_schema_state`` wave runner are stamped at the
matching revision before upgrading, so no old schema is rebuilt from scratch.
The legacy stamp rows remain synchronised for sharing/api-token guards.
"""
from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import make_url

import tenant

REPO_ROOT = Path(__file__).resolve().parent
MIGRATIONS_DIR = REPO_ROOT / "migrations"
TENANT_VERSION_TABLE = "alembic_version"
PUBLIC_VERSION_TABLE = "alembic_version_public"
TENANT_LOCK_KEY = 774298600
PUBLIC_LOCK_KEY = 774298601

# Legacy schema_state.version -> Alembic revision. Gaps in the old tenant waves
# (25/26 never existed for tenants) map to the last revision that did exist.
_TENANT_LEGACY_REVISIONS = (
    (18, "t0018"),
    (19, "t0019"),
    (20, "t0020"),
    (21, "t0021"),
    (22, "t0022"),
    (23, "t0023"),
    (24, "t0024"),
    (27, "t0027"),
    (28, "t0028"),
    (29, "t0029"),
    (30, "t0030"),
    (31, "t0031"),
    (32, "t0032"),
)
_PUBLIC_LEGACY_REVISIONS = (
    (18, "p0018"),
    (19, "p0019"),
    (21, "p0021"),
    (22, "p0022"),
    (26, "p0026"),
    (29, "p0029"),
    (30, "p0030"),
)
_SAFE_SCHEMA_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
_ALEMBIC_LOCK = threading.RLock()


class MigrationError(RuntimeError):
    """Raised when an Alembic migration fails in a recognizable way."""


def _validate_schema(schema: str) -> str:
    if not isinstance(schema, str) or not _SAFE_SCHEMA_RE.fullmatch(schema):
        raise ValueError("invalid tenant schema: %r" % (schema,))
    if not tenant.valid_schema(schema):
        raise ValueError("invalid tenant schema: %r" % (schema,))
    return schema


def _sqlalchemy_url(raw: str):
    url = make_url(str(raw).strip())
    if url.drivername in ("postgres", "postgresql", "postgresql+psycopg2"):
        url = url.set(drivername="postgresql+psycopg")
    return url


def _database_url(database_url: Optional[str]) -> str:
    if database_url:
        return str(database_url)
    import history_db

    return history_db.database_url()


def _revision_for_legacy(scope: str, version: Optional[int]) -> Optional[str]:
    if version is None:
        return None
    mapping = _PUBLIC_LEGACY_REVISIONS if scope == "public" else _TENANT_LEGACY_REVISIONS
    chosen = None
    for wave_version, revision in mapping:
        if wave_version <= int(version):
            chosen = revision
        else:
            break
    return chosen


def _config(scope: str, schema: str, connection, database_url: str) -> Config:
    ini = REPO_ROOT / ("alembic-public.ini" if scope == "public" else "alembic.ini")
    cfg = Config(str(ini))
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("version_locations", str(MIGRATIONS_DIR / "versions" / scope))
    cfg.set_main_option("sqlalchemy.url", _sqlalchemy_url(database_url).render_as_string(hide_password=False))
    cfg.attributes["connection"] = connection
    cfg.attributes["zivo_scope"] = scope
    cfg.attributes["zivo_schema"] = "public" if scope == "public" else schema
    cfg.attributes["zivo_lock_key"] = PUBLIC_LOCK_KEY if scope == "public" else TENANT_LOCK_KEY
    return cfg


def head_revision(scope: str = "tenant") -> str:
    scope = "public" if scope == "public" else "tenant"
    ini = REPO_ROOT / ("alembic-public.ini" if scope == "public" else "alembic.ini")
    cfg = Config(str(ini))
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("version_locations", str(MIGRATIONS_DIR / "versions" / scope))
    head = ScriptDirectory.from_config(cfg).get_current_head()
    if not head:
        raise MigrationError("no Alembic head found for %s migrations" % scope)
    return head


def _qualified(schema: str, name: str) -> str:
    _validate_schema(schema)
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", name):
        raise ValueError("unsafe SQL identifier: %r" % (name,))
    return '"%s"."%s"' % (schema, name)


def _has_table(conn, schema: str, name: str) -> bool:
    qn = "%s.%s" % (schema, name)
    row = conn.execute(text("SELECT to_regclass(:qn) AS t"), {"qn": qn}).fetchone()
    conn.commit()
    return bool(row and row[0] is not None)


def _current_revision(conn, schema: str, version_table: str) -> Optional[str]:
    if not _has_table(conn, schema, version_table):
        return None
    rows = conn.execute(text("SELECT version_num FROM %s" % _qualified(schema, version_table))).fetchall()
    conn.commit()
    return str(rows[0][0]) if rows else None


def _legacy_version(conn, scope: str, schema: str) -> Optional[int]:
    table = "auth_schema_state" if scope == "public" else "schema_state"
    target = "public" if scope == "public" else schema
    try:
        if not _has_table(conn, target, table):
            return None
        row = conn.execute(
            text("SELECT version FROM %s WHERE id = 1" % _qualified(target, table))
        ).fetchone()
        conn.commit()
        return int(row[0]) if row and row[0] is not None else None
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return None


def _compat_version() -> int:
    import history_db

    return int(history_db.SCHEMA_VERSION)


def _sync_compat_state(conn, scope: str, schema: str, version: Optional[int] = None) -> None:
    version = _compat_version() if version is None else int(version)
    if scope == "public":
        conn.exec_driver_sql(
            "CREATE TABLE IF NOT EXISTS public.auth_schema_state ("
            "id INTEGER PRIMARY KEY CHECK (id = 1), version INTEGER NOT NULL, "
            "updated_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
        conn.execute(
            text(
                "INSERT INTO public.auth_schema_state (id, version, updated_at) VALUES (1, :version, now()) "
                "ON CONFLICT (id) DO UPDATE SET version = EXCLUDED.version, updated_at = now()"
            ),
            {"version": version},
        )
        conn.commit()
        return
    conn.exec_driver_sql(
        "CREATE TABLE IF NOT EXISTS %s ("
        "id INTEGER PRIMARY KEY CHECK (id = 1), version INTEGER NOT NULL, "
        "updated_at TIMESTAMPTZ NOT NULL DEFAULT now())" % _qualified(schema, "schema_state")
    )
    conn.execute(
        text(
            "INSERT INTO %s (id, version, updated_at) VALUES (1, :version, now()) "
            "ON CONFLICT (id) DO UPDATE SET version = EXCLUDED.version, updated_at = now()" % _qualified(schema, "schema_state")
        ),
        {"version": version},
    )
    if _has_table(conn, schema, "chat_sessions"):
        conn.exec_driver_sql(
            "COMMENT ON TABLE %s IS 'Zivo tutor conversations (schema v%s)'"
            % (_qualified(schema, "chat_sessions"), version)
        )
    conn.commit()


def _migrate_scope(scope: str, schema: str, database_url: Optional[str], revision: str = "head") -> Dict[str, Any]:
    url = _database_url(database_url)
    # Alembic's environment-context proxy is process-global; serialize in-process
    # callers while PostgreSQL advisory locks serialize cross-process callers.
    with _ALEMBIC_LOCK:
        engine = create_engine(_sqlalchemy_url(url), poolclass=pool.NullPool)
        try:
            with engine.connect() as conn:
                if scope == "tenant" and schema != "public":
                    conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": TENANT_LOCK_KEY})
                    conn.exec_driver_sql('CREATE SCHEMA IF NOT EXISTS "%s"' % schema)
                    conn.commit()
                cfg = _config(scope, schema, conn, url)
                version_table = PUBLIC_VERSION_TABLE if scope == "public" else TENANT_VERSION_TABLE
                current = _current_revision(conn, "public" if scope == "public" else schema, version_table)
                if current is None:
                    legacy = _legacy_version(conn, scope, schema)
                    legacy_rev = _revision_for_legacy(scope, legacy)
                    if legacy_rev:
                        command.stamp(cfg, legacy_rev)
                command.upgrade(cfg, revision)
                resulting = _current_revision(conn, "public" if scope == "public" else schema, version_table)
                if revision == "head":
                    _sync_compat_state(conn, scope, schema)
                return {
                    "ok": True,
                    "scope": scope,
                    "schema": "public" if scope == "public" else schema,
                    "revision": resulting,
                    "head": head_revision(scope),
                }
        except Exception as exc:
            raise MigrationError("Alembic %s migration failed for %s: %s" % (
                scope, "public" if scope == "public" else schema, exc
            )) from exc
        finally:
            engine.dispose()


def ensure_tenant_schema(schema: str, database_url: Optional[str] = None, revision: str = "head") -> Dict[str, Any]:
    """Upgrade one tenant workspace schema to its Alembic head revision."""
    return _migrate_scope("tenant", _validate_schema(schema), database_url, revision)


def ensure_public_schema(database_url: Optional[str] = None, revision: str = "head") -> Dict[str, Any]:
    """Upgrade the shared public control-plane schema to its Alembic head."""
    return _migrate_scope("public", "public", database_url, revision)


def current_revision(schema: str = "public", scope: str = "tenant", database_url: Optional[str] = None) -> Optional[str]:
    scope = "public" if scope == "public" else "tenant"
    target = "public" if scope == "public" else _validate_schema(schema)
    url = _database_url(database_url)
    engine = create_engine(_sqlalchemy_url(url), poolclass=pool.NullPool)
    try:
        with engine.connect() as conn:
            return _current_revision(
                conn, target, PUBLIC_VERSION_TABLE if scope == "public" else TENANT_VERSION_TABLE
            )
    finally:
        engine.dispose()


def pending_revisions(scope: str = "tenant", schema: str = "public", database_url: Optional[str] = None) -> Tuple[str, ...]:
    """Return revision ids between the current database revision and head."""
    scope = "public" if scope == "public" else "tenant"
    target = "public" if scope == "public" else _validate_schema(schema)
    current = current_revision(target, scope, database_url)
    ini = REPO_ROOT / ("alembic-public.ini" if scope == "public" else "alembic.ini")
    cfg = Config(str(ini))
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("version_locations", str(MIGRATIONS_DIR / "versions" / scope))
    script = ScriptDirectory.from_config(cfg)
    revs = []
    for rev in script.iterate_revisions("head", current or "base"):
        if current and rev.revision == current:
            continue
        revs.append(rev.revision)
    return tuple(reversed(revs))
