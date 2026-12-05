"""Sprint 3 Part A: Persistent chat folders, threads, branched messages, FTS indexes, and RLS.

Revision ID: 20261205_0003
Revises: 20261204_0002
Create Date: 2026-12-05 16:00:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "20261205_0003"
down_revision: str | None = "20261204_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create chat_folders and chat_messages, expand chat_threads, add FTS indexes and RLS."""
    op.execute(
        """
        CREATE TABLE app.chat_folders (
            folder_id UUID PRIMARY KEY,
            user_id UUID NOT NULL REFERENCES app.users(user_id) ON DELETE CASCADE,
            name VARCHAR(120) NOT NULL,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_chat_folders_user_sort
            ON app.chat_folders (user_id, sort_order, created_at);

        ALTER TABLE app.chat_threads
            ADD COLUMN folder_id UUID NULL
                REFERENCES app.chat_folders(folder_id) ON DELETE SET NULL,
            ADD COLUMN title VARCHAR(255) NOT NULL DEFAULT 'New Chat',
            ADD COLUMN agent_mode VARCHAR(64) NOT NULL DEFAULT 'general',
            ADD COLUMN pinned BOOLEAN NOT NULL DEFAULT false,
            ADD COLUMN archived_at TIMESTAMPTZ NULL,
            ADD COLUMN updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            ADD CONSTRAINT fk_chat_threads_user_id
                FOREIGN KEY (user_id) REFERENCES app.users(user_id) ON DELETE CASCADE;

        CREATE INDEX ix_chat_threads_user_updated
            ON app.chat_threads (user_id, updated_at DESC);
        CREATE INDEX ix_chat_threads_title_fts
            ON app.chat_threads USING GIN (to_tsvector('english', title));

        CREATE TABLE app.chat_messages (
            message_id UUID PRIMARY KEY,
            thread_id UUID NOT NULL REFERENCES app.chat_threads(thread_id) ON DELETE CASCADE,
            user_id UUID NOT NULL REFERENCES app.users(user_id) ON DELETE CASCADE,
            parent_message_id UUID NULL
                REFERENCES app.chat_messages(message_id) ON DELETE SET NULL,
            role VARCHAR(16) NOT NULL CHECK (role IN ('system', 'user', 'assistant', 'tool')),
            content TEXT NOT NULL,
            status VARCHAR(16) NOT NULL DEFAULT 'completed'
                CHECK (status IN ('completed', 'streaming', 'interrupted', 'error')),
            provider_id VARCHAR(64) NULL,
            model_id VARCHAR(128) NULL,
            provider_error_code VARCHAR(64) NULL,
            metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );

        CREATE INDEX ix_chat_messages_tree
            ON app.chat_messages (thread_id, parent_message_id, created_at);
        CREATE INDEX ix_chat_messages_user_thread
            ON app.chat_messages (user_id, thread_id, created_at);
        CREATE INDEX ix_chat_messages_content_fts
            ON app.chat_messages USING GIN (to_tsvector('english', content));
        """
    )

    # Strict role segregation: web_role CRUD on app.chat_*; broker_role has ZERO access
    op.execute(
        """
        REVOKE ALL ON
            app.chat_folders,
            app.chat_threads,
            app.chat_messages
        FROM PUBLIC, broker_role, velqora_broker;

        GRANT SELECT, INSERT, UPDATE, DELETE ON
            app.chat_folders,
            app.chat_threads,
            app.chat_messages
        TO web_role, velqora_app;
        """
    )

    # Row-Level Security (ENABLE + FORCE) keyed on user_id across all three chat tables
    op.execute(
        """
        ALTER TABLE app.chat_folders ENABLE ROW LEVEL SECURITY;
        ALTER TABLE app.chat_folders FORCE ROW LEVEL SECURITY;
        CREATE POLICY chat_folders_rls_user ON app.chat_folders
            USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid)
            WITH CHECK (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid);

        ALTER TABLE app.chat_threads ENABLE ROW LEVEL SECURITY;
        ALTER TABLE app.chat_threads FORCE ROW LEVEL SECURITY;
        CREATE POLICY chat_threads_rls_user ON app.chat_threads
            USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid)
            WITH CHECK (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid);

        ALTER TABLE app.chat_messages ENABLE ROW LEVEL SECURITY;
        ALTER TABLE app.chat_messages FORCE ROW LEVEL SECURITY;
        CREATE POLICY chat_messages_rls_user ON app.chat_messages
            USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid)
            WITH CHECK (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid);
        """
    )


def downgrade() -> None:
    """Cleanly roll back chat_messages, chat_threads extensions, chat_folders, and RLS."""
    op.execute("DROP POLICY IF EXISTS chat_messages_rls_user ON app.chat_messages;")
    op.execute("DROP POLICY IF EXISTS chat_threads_rls_user ON app.chat_threads;")
    op.execute("DROP POLICY IF EXISTS chat_folders_rls_user ON app.chat_folders;")

    op.execute("ALTER TABLE app.chat_threads NO FORCE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE app.chat_threads DISABLE ROW LEVEL SECURITY;")

    op.execute("DROP TABLE IF EXISTS app.chat_messages;")

    op.execute("DROP INDEX IF EXISTS app.ix_chat_threads_title_fts;")
    op.execute("DROP INDEX IF EXISTS app.ix_chat_threads_user_updated;")
    op.execute(
        """
        ALTER TABLE app.chat_threads
            DROP CONSTRAINT IF EXISTS fk_chat_threads_user_id,
            DROP COLUMN IF EXISTS updated_at,
            DROP COLUMN IF EXISTS archived_at,
            DROP COLUMN IF EXISTS pinned,
            DROP COLUMN IF EXISTS agent_mode,
            DROP COLUMN IF EXISTS title,
            DROP COLUMN IF EXISTS folder_id;
        """
    )

    op.execute("DROP TABLE IF EXISTS app.chat_folders;")
