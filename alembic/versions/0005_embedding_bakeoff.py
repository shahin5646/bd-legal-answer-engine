"""Add pgvector halfvec embedding columns, HNSW cosine indexes, and bake-off index_versions rows."""

from __future__ import annotations

from alembic import op

revision = "0005_embedding_bakeoff"
down_revision = "0004_answer_readonly_role"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE EXTENSION IF NOT EXISTS vector;

        ALTER TABLE chunks
            ADD COLUMN IF NOT EXISTS embedding halfvec(1024),
            ADD COLUMN IF NOT EXISTS embedding_bge_m3 halfvec(1024),
            ADD COLUMN IF NOT EXISTS embedding_gemini_001 halfvec(3072),
            ADD COLUMN IF NOT EXISTS embedding_openai_3_large halfvec(3072),
            ADD COLUMN IF NOT EXISTS embedding_voyage_4 halfvec(1024);

        CREATE INDEX IF NOT EXISTS ix_chunks_embedding_hnsw
            ON chunks USING hnsw (embedding halfvec_cosine_ops);
        CREATE INDEX IF NOT EXISTS ix_chunks_emb_bge_m3_hnsw
            ON chunks USING hnsw (embedding_bge_m3 halfvec_cosine_ops);
        CREATE INDEX IF NOT EXISTS ix_chunks_emb_gemini_001_hnsw
            ON chunks USING hnsw (embedding_gemini_001 halfvec_cosine_ops);
        CREATE INDEX IF NOT EXISTS ix_chunks_emb_openai_3_large_hnsw
            ON chunks USING hnsw (embedding_openai_3_large halfvec_cosine_ops);
        CREATE INDEX IF NOT EXISTS ix_chunks_emb_voyage_4_hnsw
            ON chunks USING hnsw (embedding_voyage_4 halfvec_cosine_ops);

        ALTER TABLE index_versions
            ADD COLUMN IF NOT EXISTS status text NOT NULL DEFAULT 'active',
            ADD COLUMN IF NOT EXISTS is_populated boolean NOT NULL DEFAULT false;

        INSERT INTO index_versions (version, embedding_model, document_recipe, query_recipe, status, is_populated, created_at)
        VALUES
            ('bakeoff_bge_m3_v2_nfc', 'BAAI/bge-m3', 'doc_recipe_v2_nfc:nfc_raw:dim=1024', 'doc_recipe_v2_nfc:nfc_raw:dim=1024', 'experimental', false, now()),
            ('bakeoff_gemini_001_v2_nfc', 'gemini-embedding-001', 'doc_recipe_v2_nfc:nfc_raw:dim=3072', 'doc_recipe_v2_nfc:nfc_raw:dim=3072', 'experimental', false, now()),
            ('bakeoff_openai_3_large_v2_nfc', 'text-embedding-3-large', 'doc_recipe_v2_nfc:nfc_raw:dim=3072', 'doc_recipe_v2_nfc:nfc_raw:dim=3072', 'experimental', false, now()),
            ('bakeoff_voyage_4_v2_nfc', 'voyage-4', 'doc_recipe_v2_nfc:nfc_raw:dim=1024', 'doc_recipe_v2_nfc:nfc_raw:dim=1024', 'experimental', false, now())
        ON CONFLICT (version) DO UPDATE
            SET status = EXCLUDED.status,
                is_populated = EXCLUDED.is_populated;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM index_versions
        WHERE version IN (
            'bakeoff_bge_m3_v2_nfc',
            'bakeoff_gemini_001_v2_nfc',
            'bakeoff_openai_3_large_v2_nfc',
            'bakeoff_voyage_4_v2_nfc'
        );

        ALTER TABLE index_versions
            DROP COLUMN IF EXISTS is_populated,
            DROP COLUMN IF EXISTS status;

        DROP INDEX IF EXISTS ix_chunks_emb_voyage_4_hnsw;
        DROP INDEX IF EXISTS ix_chunks_emb_openai_3_large_hnsw;
        DROP INDEX IF EXISTS ix_chunks_emb_gemini_001_hnsw;
        DROP INDEX IF EXISTS ix_chunks_emb_bge_m3_hnsw;
        DROP INDEX IF EXISTS ix_chunks_embedding_hnsw;

        ALTER TABLE chunks
            DROP COLUMN IF EXISTS embedding_voyage_4,
            DROP COLUMN IF EXISTS embedding_openai_3_large,
            DROP COLUMN IF EXISTS embedding_gemini_001,
            DROP COLUMN IF EXISTS embedding_bge_m3,
            DROP COLUMN IF EXISTS embedding;
        """
    )
