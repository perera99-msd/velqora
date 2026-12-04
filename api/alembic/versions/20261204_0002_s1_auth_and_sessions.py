"""Sprint 1 Part A: Zero-Trust Auth, Sessions, MFA (TOTP + Passkeys), Re-auth & RLS.

Revision ID: 20261204_0002
Revises: 20261204_0001
Create Date: 2026-12-04 23:40:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "20261204_0002"
down_revision: str | None = "20261204_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create app auth tables, least-privilege grants, and per-user RLS policies."""
    op.execute(
        """
        CREATE TABLE app.users (
            user_id UUID PRIMARY KEY,
            email VARCHAR(320) NOT NULL UNIQUE,
            email_verified BOOLEAN NOT NULL DEFAULT false,
            is_active BOOLEAN NOT NULL DEFAULT true,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );

        CREATE TABLE app.user_credentials (
            user_id UUID PRIMARY KEY REFERENCES app.users(user_id) ON DELETE CASCADE,
            password_hash TEXT NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );

        CREATE TABLE app.totp_secrets (
            user_id UUID PRIMARY KEY REFERENCES app.users(user_id) ON DELETE CASCADE,
            encrypted_secret BYTEA NOT NULL,
            nonce BYTEA NOT NULL CHECK (octet_length(nonce) = 12),
            enabled BOOLEAN NOT NULL DEFAULT false,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            verified_at TIMESTAMPTZ NULL
        );

        CREATE TABLE app.passkeys (
            passkey_id UUID PRIMARY KEY,
            user_id UUID NOT NULL REFERENCES app.users(user_id) ON DELETE CASCADE,
            credential_id BYTEA NOT NULL UNIQUE,
            public_key BYTEA NOT NULL,
            sign_count BIGINT NOT NULL DEFAULT 0 CHECK (sign_count >= 0),
            label VARCHAR(64) NOT NULL DEFAULT 'Passkey',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_used_at TIMESTAMPTZ NULL
        );
        CREATE INDEX ix_passkeys_user_id ON app.passkeys (user_id);

        CREATE TABLE app.sessions (
            session_id UUID PRIMARY KEY,
            session_id_hash CHAR(64) NOT NULL UNIQUE,
            user_id UUID NOT NULL REFERENCES app.users(user_id) ON DELETE CASCADE,
            mfa_verified BOOLEAN NOT NULL DEFAULT false,
            user_agent VARCHAR(256) NULL,
            ip_address VARCHAR(64) NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            expires_at TIMESTAMPTZ NOT NULL,
            revoked_at TIMESTAMPTZ NULL
        );
        CREATE INDEX ix_sessions_user_id ON app.sessions (user_id);

        CREATE TABLE app.reauth_grants (
            grant_id UUID PRIMARY KEY,
            grant_token_hash CHAR(64) NOT NULL UNIQUE,
            user_id UUID NOT NULL REFERENCES app.users(user_id) ON DELETE CASCADE,
            session_id UUID NOT NULL REFERENCES app.sessions(session_id) ON DELETE CASCADE,
            method VARCHAR(16) NOT NULL CHECK (method IN ('password', 'totp', 'passkey')),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            expires_at TIMESTAMPTZ NOT NULL,
            consumed_at TIMESTAMPTZ NULL
        );
        CREATE INDEX ix_reauth_grants_user_session ON app.reauth_grants (user_id, session_id);

        CREATE TABLE app.email_verification_tokens (
            token_id UUID PRIMARY KEY,
            user_id UUID NOT NULL REFERENCES app.users(user_id) ON DELETE CASCADE,
            token_hash CHAR(64) NOT NULL UNIQUE,
            expires_at TIMESTAMPTZ NOT NULL,
            used_at TIMESTAMPTZ NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );

        CREATE TABLE app.password_reset_tokens (
            token_id UUID PRIMARY KEY,
            user_id UUID NOT NULL REFERENCES app.users(user_id) ON DELETE CASCADE,
            token_hash CHAR(64) NOT NULL UNIQUE,
            expires_at TIMESTAMPTZ NOT NULL,
            used_at TIMESTAMPTZ NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        """
    )

    # Strict role segregation: web_role reads/writes app.*; broker_role has ZERO access
    op.execute(
        """
        REVOKE ALL ON
            app.users,
            app.user_credentials,
            app.totp_secrets,
            app.passkeys,
            app.sessions,
            app.reauth_grants,
            app.email_verification_tokens,
            app.password_reset_tokens
        FROM PUBLIC, broker_role, velqora_broker;

        GRANT SELECT, INSERT, UPDATE, DELETE ON
            app.users,
            app.user_credentials,
            app.totp_secrets,
            app.passkeys,
            app.sessions,
            app.reauth_grants,
            app.email_verification_tokens,
            app.password_reset_tokens
        TO web_role, velqora_app;
        """
    )

    # Row-Level Security keyed on user_id on all per-user auth tables
    op.execute(
        """
        ALTER TABLE app.totp_secrets ENABLE ROW LEVEL SECURITY;
        ALTER TABLE app.totp_secrets FORCE ROW LEVEL SECURITY;
        CREATE POLICY totp_secrets_rls_user ON app.totp_secrets
            USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid)
            WITH CHECK (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid);

        ALTER TABLE app.passkeys ENABLE ROW LEVEL SECURITY;
        ALTER TABLE app.passkeys FORCE ROW LEVEL SECURITY;
        CREATE POLICY passkeys_rls_user ON app.passkeys
            USING (
                user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid
                OR encode(credential_id, 'hex') = NULLIF(
                    current_setting('app.current_credential_id_hex', true), ''
                )
            )
            WITH CHECK (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid);

        ALTER TABLE app.reauth_grants ENABLE ROW LEVEL SECURITY;
        ALTER TABLE app.reauth_grants FORCE ROW LEVEL SECURITY;
        CREATE POLICY reauth_grants_rls_user ON app.reauth_grants
            USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid)
            WITH CHECK (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid);

        ALTER TABLE app.sessions ENABLE ROW LEVEL SECURITY;
        ALTER TABLE app.sessions FORCE ROW LEVEL SECURITY;
        CREATE POLICY sessions_rls_user ON app.sessions
            USING (
                user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid
                OR session_id_hash = NULLIF(current_setting('app.current_session_hash', true), '')
            )
            WITH CHECK (
                user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid
            );
        """
    )


def downgrade() -> None:
    """Drop auth RLS policies and all auth tables cleanly."""
    op.execute("DROP POLICY IF EXISTS sessions_rls_user ON app.sessions;")
    op.execute("DROP POLICY IF EXISTS reauth_grants_rls_user ON app.reauth_grants;")
    op.execute("DROP POLICY IF EXISTS passkeys_rls_user ON app.passkeys;")
    op.execute("DROP POLICY IF EXISTS totp_secrets_rls_user ON app.totp_secrets;")

    op.execute("DROP TABLE IF EXISTS app.password_reset_tokens;")
    op.execute("DROP TABLE IF EXISTS app.email_verification_tokens;")
    op.execute("DROP TABLE IF EXISTS app.reauth_grants;")
    op.execute("DROP TABLE IF EXISTS app.sessions;")
    op.execute("DROP TABLE IF EXISTS app.passkeys;")
    op.execute("DROP TABLE IF EXISTS app.totp_secrets;")
    op.execute("DROP TABLE IF EXISTS app.user_credentials;")
    op.execute("DROP TABLE IF EXISTS app.users;")
