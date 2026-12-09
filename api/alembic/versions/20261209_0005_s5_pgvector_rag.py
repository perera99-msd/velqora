"""Sprint 5 Part A: Tenant-isolated pgvector RAG documents & chunks with FORCE RLS.

Revision ID: 20261209_0005
Revises: 20261205_0004
Create Date: 2026-12-09 12:45:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "20261209_0005"
down_revision: str | None = "20261205_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Enable pgvector and create app.rag_documents and app.rag_chunks with FORCE RLS."""
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') THEN
                CREATE EXTENSION vector;
            END IF;
        END
        $$;
        """
    )

    op.execute(
        """
        CREATE TABLE app.rag_documents (
            document_id UUID PRIMARY KEY,
            user_id UUID NOT NULL REFERENCES app.users(user_id) ON DELETE CASCADE,
            asset_id UUID NOT NULL REFERENCES app.media_assets(asset_id) ON DELETE CASCADE,
            thread_id UUID NULL REFERENCES app.chat_threads(thread_id) ON DELETE SET NULL,
            title VARCHAR(255) NOT NULL,
            mime_type VARCHAR(128) NOT NULL,
            page_count INT NOT NULL DEFAULT 0 CHECK (page_count >= 0),
            chunk_count INT NOT NULL DEFAULT 0 CHECK (chunk_count >= 0),
            embedding_provider VARCHAR(64) NOT NULL,
            embedding_model VARCHAR(128) NOT NULL,
            status VARCHAR(24) NOT NULL DEFAULT 'indexing' CHECK (
                status IN ('indexing', 'ready', 'failed')
            ),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );

        CREATE INDEX ix_rag_documents_user_created
            ON app.rag_documents (user_id, created_at DESC);

        ALTER TABLE app.rag_chunks
            ADD COLUMN document_id UUID NOT NULL
                REFERENCES app.rag_documents(document_id) ON DELETE CASCADE,
            ADD COLUMN chunk_index INT NOT NULL CHECK (chunk_index >= 0),
            ADD COLUMN page_number INT NOT NULL CHECK (page_number >= 1),
            ADD COLUMN section_heading VARCHAR(255) NULL,
            ADD COLUMN token_estimate INT NOT NULL CHECK (token_estimate >= 0),
            ADD COLUMN embedding vector(768) NOT NULL,
            ADD COLUMN metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
            ADD CONSTRAINT fk_rag_chunks_user_id
                FOREIGN KEY (user_id) REFERENCES app.users(user_id) ON DELETE CASCADE;

        CREATE INDEX ix_rag_chunks_user_doc_idx
            ON app.rag_chunks (user_id, document_id, chunk_index);

        CREATE INDEX ix_rag_chunks_embedding_hnsw
            ON app.rag_chunks USING hnsw (embedding vector_cosine_ops);
        """
    )

    # Strict Trust Zone 3 vs Zone 4 least-privilege role isolation
    op.execute(
        """
        REVOKE ALL ON
            app.rag_documents,
            app.rag_chunks
        FROM PUBLIC, broker_role, velqora_broker;

        GRANT SELECT, INSERT, UPDATE, DELETE ON
            app.rag_documents,
            app.rag_chunks
        TO web_role, velqora_app;
        """
    )

    # Two-layer tenant isolation: ENABLE + FORCE ROW LEVEL SECURITY keyed on user_id
    op.execute(
        """
        ALTER TABLE app.rag_documents ENABLE ROW LEVEL SECURITY;
        ALTER TABLE app.rag_documents FORCE ROW LEVEL SECURITY;
        CREATE POLICY rag_documents_rls_user ON app.rag_documents
            USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid)
            WITH CHECK (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid);

        ALTER TABLE app.rag_chunks ENABLE ROW LEVEL SECURITY;
        ALTER TABLE app.rag_chunks FORCE ROW LEVEL SECURITY;
        CREATE POLICY rag_chunks_rls_user ON app.rag_chunks
            USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid)
            WITH CHECK (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid);
        """
    )


def downgrade() -> None:
    """Cleanly roll back app.rag_chunks extensions, app.rag_documents, indexes, and RLS policies."""
    op.execute("DROP POLICY IF EXISTS rag_chunks_rls_user ON app.rag_chunks;")
    op.execute("DROP POLICY IF EXISTS rag_documents_rls_user ON app.rag_documents;")

    op.execute("ALTER TABLE app.rag_chunks NO FORCE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE app.rag_chunks DISABLE ROW LEVEL SECURITY;")

    op.execute("DROP INDEX IF EXISTS app.ix_rag_chunks_embedding_hnsw;")
    op.execute("DROP INDEX IF EXISTS app.ix_rag_chunks_user_doc_idx;")
    op.execute(
        """
        ALTER TABLE app.rag_chunks
            DROP CONSTRAINT IF EXISTS fk_rag_chunks_user_id,
            DROP COLUMN IF EXISTS metadata_json,
            DROP COLUMN IF EXISTS embedding,
            DROP COLUMN IF EXISTS token_estimate,
            DROP COLUMN IF EXISTS section_heading,
            DROP COLUMN IF EXISTS page_number,
            DROP COLUMN IF EXISTS chunk_index,
            DROP COLUMN IF EXISTS document_id;
        """
    )

    op.execute("DROP TABLE IF EXISTS app.rag_documents;")
