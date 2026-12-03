"""Promote text-embedding-3-large to active and drop unused bake-off columns/indexes."""

from __future__ import annotations

from alembic import op

revision = "0006_drop_unused_bakeoff"
down_revision = "0005_embedding_bakeoff"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE index_versions
        SET status = 'active', is_populated = TRUE
        WHERE version = 'bakeoff_openai_3_large_v2_nfc';

        UPDATE index_versions
        SET status = 'rejected', is_populated = FALSE
        WHERE version IN (
            'bakeoff_bge_m3_v2_nfc',
            'bakeoff_gemini_001_v2_nfc',
            'bakeoff_voyage_4_v2_nfc'
        );

        DROP INDEX IF EXISTS ix_chunks_embedding_hnsw;
        DROP INDEX IF EXISTS ix_chunks_emb_bge_m3_hnsw;
        DROP INDEX IF EXISTS ix_chunks_emb_gemini_001_hnsw;
        DROP INDEX IF EXISTS ix_chunks_emb_voyage_4_hnsw;

        ALTER TABLE chunks
            DROP COLUMN IF EXISTS embedding,
            DROP COLUMN IF EXISTS embedding_bge_m3,
            DROP COLUMN IF EXISTS embedding_gemini_001,
            DROP COLUMN IF EXISTS embedding_voyage_4;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE chunks
            ADD COLUMN IF NOT EXISTS embedding halfvec(1024),
            ADD COLUMN IF NOT EXISTS embedding_bge_m3 halfvec(1024),
            ADD COLUMN IF NOT EXISTS embedding_gemini_001 halfvec(3072),
            ADD COLUMN IF NOT EXISTS embedding_voyage_4 halfvec(1024);

        CREATE INDEX IF NOT EXISTS ix_chunks_embedding_hnsw
            ON chunks USING hnsw (embedding halfvec_cosine_ops);
        CREATE INDEX IF NOT EXISTS ix_chunks_emb_bge_m3_hnsw
            ON chunks USING hnsw (embedding_bge_m3 halfvec_cosine_ops);
        CREATE INDEX IF NOT EXISTS ix_chunks_emb_gemini_001_hnsw
            ON chunks USING hnsw (embedding_gemini_001 halfvec_cosine_ops);
        CREATE INDEX IF NOT EXISTS ix_chunks_emb_voyage_4_hnsw
            ON chunks USING hnsw (embedding_voyage_4 halfvec_cosine_ops);

        UPDATE index_versions
        SET status = 'experimental'
        WHERE version IN (
            'bakeoff_bge_m3_v2_nfc',
            'bakeoff_gemini_001_v2_nfc',
            'bakeoff_openai_3_large_v2_nfc',
            'bakeoff_voyage_4_v2_nfc'
        );
        """
    )
