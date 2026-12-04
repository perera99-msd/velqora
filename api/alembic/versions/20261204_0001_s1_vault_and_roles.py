"""Sprint 1 Part B: Vault schema, least-privilege roles, RLS, and append-only audit log.

Revision ID: 20261204_0001
Revises: None
Create Date: 2026-12-04 23:05:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "20261204_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create vault schema, tables, append-only audit trigger, roles, and RLS policies."""
    op.execute(
        """
        DO $$
        BEGIN
          IF NOT EXISTS (
            SELECT 1 FROM information_schema.schemata WHERE schema_name = 'app'
          ) THEN
            CREATE SCHEMA app;
          END IF;
          IF NOT EXISTS (
            SELECT 1 FROM information_schema.schemata WHERE schema_name = 'vault'
          ) THEN
            CREATE SCHEMA vault;
          END IF;
        END
        $$;
        """
    )

    # Ensure least-privilege roles exist idempotently across fresh and bootstrapped DBs
    op.execute(
        """
        DO $$
        BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'web_role') THEN
            CREATE ROLE web_role LOGIN PASSWORD 'CHANGE_ME_LOCAL_ONLY';
          END IF;
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'broker_role') THEN
            CREATE ROLE broker_role LOGIN PASSWORD 'CHANGE_ME_LOCAL_ONLY';
          END IF;
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'velqora_app') THEN
            CREATE ROLE velqora_app LOGIN PASSWORD 'CHANGE_ME_LOCAL_ONLY' IN ROLE web_role;
          END IF;
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'velqora_broker') THEN
            CREATE ROLE velqora_broker LOGIN PASSWORD 'CHANGE_ME_LOCAL_ONLY' IN ROLE broker_role;
          END IF;
        EXCEPTION
          WHEN insufficient_privilege THEN
            NULL;
        END
        $$;
        """
    )

    # 1. Per-user KMS-wrapped Data Encryption Keys
    op.execute(
        """
        CREATE TABLE vault.user_deks (
            user_id UUID PRIMARY KEY,
            wrapped_dek BYTEA NULL,
            key_version INTEGER NOT NULL CHECK (key_version >= 1),
            dek_version INTEGER NOT NULL CHECK (dek_version >= 1),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            shredded_at TIMESTAMPTZ NULL,
            CONSTRAINT chk_user_deks_shred_state CHECK (
                (shredded_at IS NULL AND wrapped_dek IS NOT NULL)
                OR (shredded_at IS NOT NULL AND wrapped_dek IS NULL)
            )
        );
        """
    )

    # 2. Envelope-encrypted API keys (AES-256-GCM + length-prefixed AAD)
    op.execute(
        """
        CREATE TABLE vault.vault_keys (
            key_id UUID PRIMARY KEY,
            user_id UUID NOT NULL,
            provider_id VARCHAR(64) NOT NULL,
            ciphertext BYTEA NOT NULL,
            nonce BYTEA NOT NULL CHECK (octet_length(nonce) = 12),
            key_version INTEGER NOT NULL CHECK (key_version >= 1),
            dek_version INTEGER NOT NULL CHECK (dek_version >= 1),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_vault_keys_user_provider ON vault.vault_keys (user_id, provider_id);
        """
    )

    # 3. Write-only safe metadata table (NO ciphertext; readable by web_role with RLS)
    op.execute(
        """
        CREATE TABLE vault.key_metadata (
            key_id UUID PRIMARY KEY,
            user_id UUID NOT NULL,
            provider_id VARCHAR(64) NOT NULL,
            masked_preview VARCHAR(16) NOT NULL,
            fingerprint VARCHAR(64) NOT NULL,
            status VARCHAR(16) NOT NULL CHECK (status IN ('active', 'invalid', 'deleted')),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_key_metadata_user_id ON vault.key_metadata (user_id);
        """
    )

    # 4. Append-only audit log (zero key material)
    op.execute(
        """
        CREATE TABLE vault.key_audit_log (
            id BIGSERIAL PRIMARY KEY,
            event VARCHAR(16) NOT NULL CHECK (
                event IN ('add', 'test', 'use', 'delete', 'decrypt', 'shred')
            ),
            user_id UUID NOT NULL,
            key_id UUID NULL,
            actor VARCHAR(64) NOT NULL,
            request_id VARCHAR(128) NOT NULL,
            ts TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_key_audit_log_user_ts ON vault.key_audit_log (user_id, ts DESC);
        """
    )

    # Append-only trigger blocking UPDATE, DELETE, and TRUNCATE even for privileged owners
    op.execute(
        """
        CREATE OR REPLACE FUNCTION vault.forbid_key_audit_log_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'vault.key_audit_log is append-only; % is prohibited', TG_OP;
        END;
        $$ LANGUAGE plpgsql;

        CREATE TRIGGER trg_key_audit_log_immutable
            BEFORE UPDATE OR DELETE ON vault.key_audit_log
            FOR EACH ROW
            EXECUTE FUNCTION vault.forbid_key_audit_log_mutation();

        CREATE TRIGGER trg_key_audit_log_no_truncate
            BEFORE TRUNCATE ON vault.key_audit_log
            FOR EACH STATEMENT
            EXECUTE FUNCTION vault.forbid_key_audit_log_mutation();
        """
    )

    # 5. Minimal app-tier boundary tables (chat / files / RAG) to enforce broker_role denial
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS app.chat_threads (
            thread_id UUID PRIMARY KEY,
            user_id UUID NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE TABLE IF NOT EXISTS app.uploaded_files (
            file_id UUID PRIMARY KEY,
            user_id UUID NOT NULL,
            storage_key TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE TABLE IF NOT EXISTS app.rag_chunks (
            chunk_id UUID PRIMARY KEY,
            user_id UUID NOT NULL,
            content TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        """
    )

    # 6. Least-privilege grants:
    # - broker_role: vault_keys, user_deks, key_audit_log (INSERT/SELECT only), write key_metadata;
    #                ZERO access to app.* tables
    # - web_role:    SELECT ONLY on vault.key_metadata; ZERO access to vault_keys/user_deks/audit
    op.execute(
        """
        REVOKE ALL ON SCHEMA app FROM PUBLIC, broker_role, velqora_broker;
        REVOKE ALL ON ALL TABLES IN SCHEMA app FROM PUBLIC, broker_role, velqora_broker;
        GRANT USAGE ON SCHEMA app TO web_role, velqora_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA app TO web_role, velqora_app;

        GRANT USAGE ON SCHEMA vault TO broker_role, velqora_broker, web_role, velqora_app;
        REVOKE ALL ON vault.user_deks, vault.vault_keys, vault.key_metadata, vault.key_audit_log
            FROM PUBLIC, web_role, velqora_app, broker_role, velqora_broker;

        GRANT SELECT ON vault.key_metadata TO web_role, velqora_app;

        GRANT SELECT, INSERT, UPDATE, DELETE ON vault.user_deks TO broker_role, velqora_broker;
        GRANT SELECT, INSERT, UPDATE, DELETE ON vault.vault_keys TO broker_role, velqora_broker;
        GRANT SELECT, INSERT, UPDATE ON vault.key_metadata TO broker_role, velqora_broker;
        GRANT SELECT, INSERT ON vault.key_audit_log TO broker_role, velqora_broker;
        GRANT USAGE, SELECT ON SEQUENCE vault.key_audit_log_id_seq TO broker_role, velqora_broker;
        """
    )

    # 7. Row-Level Security on key_metadata and vault_keys enforcing user_id
    op.execute(
        """
        ALTER TABLE vault.key_metadata ENABLE ROW LEVEL SECURITY;
        ALTER TABLE vault.key_metadata FORCE ROW LEVEL SECURITY;
        CREATE POLICY key_metadata_rls_user ON vault.key_metadata
            USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid)
            WITH CHECK (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid);

        ALTER TABLE vault.vault_keys ENABLE ROW LEVEL SECURITY;
        ALTER TABLE vault.vault_keys FORCE ROW LEVEL SECURITY;
        CREATE POLICY vault_keys_rls_user ON vault.vault_keys
            USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid)
            WITH CHECK (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid);
        """
    )


def downgrade() -> None:
    """Cleanly roll back vault schema, triggers, policies, and Sprint 1 boundary tables."""
    op.execute("DROP POLICY IF EXISTS vault_keys_rls_user ON vault.vault_keys;")
    op.execute("DROP POLICY IF EXISTS key_metadata_rls_user ON vault.key_metadata;")

    op.execute("DROP TRIGGER IF EXISTS trg_key_audit_log_no_truncate ON vault.key_audit_log;")
    op.execute("DROP TRIGGER IF EXISTS trg_key_audit_log_immutable ON vault.key_audit_log;")
    op.execute("DROP FUNCTION IF EXISTS vault.forbid_key_audit_log_mutation();")

    op.execute("DROP TABLE IF EXISTS vault.key_audit_log;")
    op.execute("DROP TABLE IF EXISTS vault.key_metadata;")
    op.execute("DROP TABLE IF EXISTS vault.vault_keys;")
    op.execute("DROP TABLE IF EXISTS vault.user_deks;")

    op.execute("DROP TABLE IF EXISTS app.rag_chunks;")
    op.execute("DROP TABLE IF EXISTS app.uploaded_files;")
    op.execute("DROP TABLE IF EXISTS app.chat_threads;")
