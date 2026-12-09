"""Sprint 6 Part A: Hub Virtual API Keys (uah_...) & User Routing Preferences with FORCE RLS.

Revision ID: 20261209_0006
Revises: 20261209_0005
Create Date: 2026-12-09 19:30:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "20261209_0006"
down_revision: str | None = "20261209_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create app.virtual_api_keys and app.user_preferences with least-privilege grants & RLS."""
    op.execute(
        """
        CREATE TABLE app.virtual_api_keys (
            virtual_key_id UUID PRIMARY KEY,
            user_id UUID NOT NULL REFERENCES app.users(user_id) ON DELETE CASCADE,
            name VARCHAR(120) NOT NULL,
            key_prefix VARCHAR(16) NOT NULL,
            sha256_hash CHAR(64) NOT NULL UNIQUE,
            scopes JSONB NOT NULL DEFAULT '["chat.completions", "models.read"]'::jsonb,
            allowed_agent_modes JSONB NULL,
            rpm_limit INT NOT NULL DEFAULT 60 CHECK (rpm_limit >= 1 AND rpm_limit <= 6000),
            expires_at TIMESTAMPTZ NULL,
            last_used_at TIMESTAMPTZ NULL,
            revoked_at TIMESTAMPTZ NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );

        CREATE INDEX ix_virtual_api_keys_user_created
            ON app.virtual_api_keys (user_id, created_at DESC);

        CREATE TABLE app.user_preferences (
            user_id UUID PRIMARY KEY REFERENCES app.users(user_id) ON DELETE CASCADE,
            allow_paid_escalation BOOLEAN NOT NULL DEFAULT false,
            privacy_shield BOOLEAN NOT NULL DEFAULT false,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        """
    )

    # Strict Trust Zone 3 vs Zone 4 least-privilege role segregation
    op.execute(
        """
        REVOKE ALL ON
            app.virtual_api_keys,
            app.user_preferences
        FROM PUBLIC, broker_role, velqora_broker;

        GRANT SELECT, INSERT, UPDATE, DELETE ON
            app.virtual_api_keys,
            app.user_preferences
        TO web_role, velqora_app;
        """
    )

    # Two-layer tenant isolation: ENABLE + FORCE ROW LEVEL SECURITY keyed on user_id
    # Lookup by sha256_hash during Bearer uah_... gateway auth is scoped via
    # app.current_virtual_key_hash (matching Sprint 1's app.sessions RLS pattern).
    op.execute(
        """
        ALTER TABLE app.virtual_api_keys ENABLE ROW LEVEL SECURITY;
        ALTER TABLE app.virtual_api_keys FORCE ROW LEVEL SECURITY;
        CREATE POLICY virtual_api_keys_rls_user ON app.virtual_api_keys
            USING (
                user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid
                OR sha256_hash = NULLIF(current_setting('app.current_virtual_key_hash', true), '')
            )
            WITH CHECK (
                user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid
            );

        ALTER TABLE app.user_preferences ENABLE ROW LEVEL SECURITY;
        ALTER TABLE app.user_preferences FORCE ROW LEVEL SECURITY;
        CREATE POLICY user_preferences_rls_user ON app.user_preferences
            USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid)
            WITH CHECK (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid);
        """
    )


def downgrade() -> None:
    """Cleanly roll back app.user_preferences, app.virtual_api_keys, and their RLS policies."""
    op.execute("DROP POLICY IF EXISTS user_preferences_rls_user ON app.user_preferences;")
    op.execute("DROP POLICY IF EXISTS virtual_api_keys_rls_user ON app.virtual_api_keys;")

    op.execute("DROP TABLE IF EXISTS app.user_preferences;")
    op.execute("DROP TABLE IF EXISTS app.virtual_api_keys;")
