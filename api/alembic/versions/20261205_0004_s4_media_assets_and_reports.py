"""Sprint 4 Part A: Private R2 media_assets and content_reports tables with RLS & role segregation.

Revision ID: 20261205_0004
Revises: 20261205_0003
Create Date: 2026-12-05 17:45:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "20261205_0004"
down_revision: str | None = "20261205_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create app.media_assets and app.content_reports with least-privilege roles and FORCE RLS."""
    op.execute(
        """
        CREATE TABLE app.media_assets (
            asset_id UUID PRIMARY KEY,
            user_id UUID NOT NULL REFERENCES app.users(user_id) ON DELETE CASCADE,
            thread_id UUID NULL REFERENCES app.chat_threads(thread_id) ON DELETE SET NULL,
            studio_type VARCHAR(32) NOT NULL CHECK (
                studio_type IN ('upload', 'image', 'audio_stt', 'audio_tts', 'video', 'storyboard')
            ),
            direction VARCHAR(16) NOT NULL CHECK (direction IN ('uploaded', 'generated')),
            object_key TEXT NOT NULL,
            original_filename VARCHAR(255) NOT NULL,
            mime_type VARCHAR(128) NOT NULL,
            byte_size BIGINT NOT NULL CHECK (byte_size >= 0),
            sha256_hex CHAR(64) NOT NULL,
            scan_status VARCHAR(24) NOT NULL DEFAULT 'pending_scan' CHECK (
                scan_status IN ('pending_scan', 'clean', 'infected', 'scan_failed', 'deleted')
            ),
            provider_id VARCHAR(64) NULL,
            model_id VARCHAR(128) NULL,
            prompt_summary TEXT NULL,
            expires_at TIMESTAMPTZ NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );

        CREATE INDEX ix_media_assets_user_created
            ON app.media_assets (user_id, created_at DESC);
        CREATE INDEX ix_media_assets_expires_at
            ON app.media_assets (expires_at)
            WHERE expires_at IS NOT NULL AND scan_status <> 'deleted';

        CREATE TABLE app.content_reports (
            report_id UUID PRIMARY KEY,
            user_id UUID NOT NULL REFERENCES app.users(user_id) ON DELETE CASCADE,
            asset_id UUID NOT NULL REFERENCES app.media_assets(asset_id) ON DELETE CASCADE,
            reason VARCHAR(32) NOT NULL CHECK (
                reason IN ('unsafe_content', 'copyright', 'harmful', 'other')
            ),
            notes TEXT NULL,
            status VARCHAR(24) NOT NULL DEFAULT 'open' CHECK (
                status IN ('open', 'taken_down', 'dismissed')
            ),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            resolved_at TIMESTAMPTZ NULL
        );

        CREATE INDEX ix_content_reports_user_asset
            ON app.content_reports (user_id, asset_id, created_at DESC);
        """
    )

    # Strict role segregation: web_role CRUD on app.media_assets & app.content_reports;
    # broker_role has ZERO access (Trust Zone 3 vs Zone 4 isolation)
    op.execute(
        """
        REVOKE ALL ON
            app.media_assets,
            app.content_reports
        FROM PUBLIC, broker_role, velqora_broker;

        GRANT SELECT, INSERT, UPDATE, DELETE ON
            app.media_assets,
            app.content_reports
        TO web_role, velqora_app;
        """
    )

    # Row-Level Security (ENABLE + FORCE) keyed on user_id
    op.execute(
        """
        ALTER TABLE app.media_assets ENABLE ROW LEVEL SECURITY;
        ALTER TABLE app.media_assets FORCE ROW LEVEL SECURITY;
        CREATE POLICY media_assets_rls_user ON app.media_assets
            USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid)
            WITH CHECK (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid);

        ALTER TABLE app.content_reports ENABLE ROW LEVEL SECURITY;
        ALTER TABLE app.content_reports FORCE ROW LEVEL SECURITY;
        CREATE POLICY content_reports_rls_user ON app.content_reports
            USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid)
            WITH CHECK (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid);
        """
    )


def downgrade() -> None:
    """Cleanly roll back content_reports, media_assets, indexes, and RLS policies."""
    op.execute("DROP POLICY IF EXISTS content_reports_rls_user ON app.content_reports;")
    op.execute("DROP POLICY IF EXISTS media_assets_rls_user ON app.media_assets;")
    op.execute("DROP TABLE IF EXISTS app.content_reports;")
    op.execute("DROP TABLE IF EXISTS app.media_assets;")
