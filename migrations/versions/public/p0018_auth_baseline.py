"""Frozen public auth/control-plane baseline (auth users, usage and guest sessions)."""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = 'p0018'
down_revision = None
branch_labels = None
depends_on = None

_STATEMENTS = ('\n'
 '    CREATE TABLE IF NOT EXISTS public.auth_users (\n'
 '        id BIGSERIAL PRIMARY KEY,\n'
 '        google_sub TEXT NOT NULL UNIQUE,\n'
 '        email TEXT NOT NULL,\n'
 "        name TEXT NOT NULL DEFAULT '',\n"
 "        picture TEXT NOT NULL DEFAULT '',\n"
 '        user_schema TEXT NOT NULL,\n'
 '        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        last_login_at TIMESTAMPTZ NOT NULL DEFAULT now()\n'
 '    )\n'
 '    ',
 '\n'
 '    CREATE TABLE IF NOT EXISTS public.auth_usage (\n'
 '        user_schema TEXT NOT NULL,\n'
 '        day DATE NOT NULL DEFAULT CURRENT_DATE,\n'
 '        api_calls INTEGER NOT NULL DEFAULT 0,\n'
 '        chat_turns INTEGER NOT NULL DEFAULT 0,\n'
 '        tts_chars INTEGER NOT NULL DEFAULT 0,\n'
 '        diagram_jobs INTEGER NOT NULL DEFAULT 0,\n'
 '        asr_calls INTEGER NOT NULL DEFAULT 0,\n'
 '        mcq_calls INTEGER NOT NULL DEFAULT 0,\n'
 '        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        PRIMARY KEY (user_schema, day)\n'
 '    )\n'
 '    ',
 'ALTER TABLE public.auth_usage ADD COLUMN IF NOT EXISTS asr_calls INTEGER NOT NULL DEFAULT 0',
 'ALTER TABLE public.auth_usage ADD COLUMN IF NOT EXISTS mcq_calls INTEGER NOT NULL DEFAULT 0',
 '\n'
 '    CREATE TABLE IF NOT EXISTS public.guest_sessions (\n'
 '        guest_id TEXT PRIMARY KEY,\n'
 '        user_schema TEXT NOT NULL UNIQUE,\n'
 '        issued_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),\n'
 '        expires_at TIMESTAMPTZ NOT NULL,\n'
 "        created_ip TEXT NOT NULL DEFAULT ''\n"
 '    )\n'
 '    ',
 'CREATE INDEX IF NOT EXISTS idx_guest_sessions_expires ON public.guest_sessions (expires_at)')


def upgrade() -> None:
    bind = op.get_bind()
    for statement in _STATEMENTS:
        bind.execute(text(statement))


def downgrade() -> None:
    raise NotImplementedError("Zivo schema migrations are forward-only")
