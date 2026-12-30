"""Alembic environment for Zivo's multi-tenant PostgreSQL schemas.

The application selects the migration branch (``tenant`` or ``public``), target
schema, and optional SQLAlchemy connection through ``config.attributes``. CLI
invocations use ``ZIVO_ALEMBIC_SCOPE`` / ``ZIVO_SCHEMA`` and
``ZIVO_DATABASE_URL``.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import make_url

config = context.config

_SCHEMA_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
_TENANT_LOCK_KEY = 774298600
_PUBLIC_LOCK_KEY = 774298601


def _scope() -> str:
    scope = str(config.attributes.get("zivo_scope") or os.environ.get("ZIVO_ALEMBIC_SCOPE") or "").strip().lower()
    if scope in ("public", "control", "platform"):
        return "public"
    if scope in ("tenant", "workspace"):
        return "tenant"
    name = str(config.config_file_name or "")
    return "public" if name.endswith("alembic-public.ini") else "tenant"


def _schema(scope: str) -> str:
    if scope == "public":
        return "public"
    raw = str(config.attributes.get("zivo_schema") or os.environ.get("ZIVO_SCHEMA") or "public").strip()
    if not _SCHEMA_RE.fullmatch(raw):
        raise ValueError("invalid Alembic target schema: %r" % (raw,))
    return raw


def _version_table(scope: str) -> str:
    return "alembic_version_public" if scope == "public" else "alembic_version"


def _lock_key(scope: str) -> int:
    explicit = config.attributes.get("zivo_lock_key")
    if explicit is not None:
        return int(explicit)
    return _PUBLIC_LOCK_KEY if scope == "public" else _TENANT_LOCK_KEY


def _normalize_url(raw: str):
    url = make_url(raw)
    if url.drivername in ("postgres", "postgresql", "postgresql+psycopg2"):
        url = url.set(drivername="postgresql+psycopg")
    return url


def _database_url() -> str:
    raw = str(os.environ.get("ZIVO_DATABASE_URL") or os.environ.get("DATABASE_URL") or "").strip()
    if raw:
        return raw
    configured = str(config.get_main_option("sqlalchemy.url") or "").strip()
    return configured or "postgresql:///zivo_tutor"


def _run(connection) -> None:
    scope = _scope()
    schema = _schema(scope)
    # Keep the search path to the target schema only: including public would let
    # an unqualified Alembic version table in public mask a fresh tenant schema.
    connection.exec_driver_sql('SET search_path TO "%s"' % schema)
    if connection.in_transaction():
        connection.commit()
    context.configure(
        connection=connection,
        target_metadata=None,
        version_table=_version_table(scope),
        version_table_schema=None,
        include_schemas=False,
        compare_type=False,
    )
    with context.begin_transaction():
        connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _lock_key(scope)})
        context.run_migrations()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        _run(connection)
        return
    engine = create_engine(_normalize_url(_database_url()), poolclass=pool.NullPool)
    try:
        with engine.connect() as connection:
            _run(connection)
    finally:
        engine.dispose()


if context.is_offline_mode():
    scope = _scope()
    schema = _schema(scope)
    context.configure(
        url=_normalize_url(_database_url()).render_as_string(hide_password=False),
        target_metadata=None,
        version_table=_version_table(scope),
        version_table_schema=schema,
        literal_binds=True,
        include_schemas=False,
    )
    context.run_migrations()
else:
    run_migrations_online()
