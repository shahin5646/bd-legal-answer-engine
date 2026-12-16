"""Create semantic_cache table with halfvec(3072) and least-privilege grants."""

from __future__ import annotations

from alembic import op

revision = "0008_semantic_cache"
down_revision = "0007_unique_crawl_pages_url_hash"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE semantic_cache (
            id BIGSERIAL PRIMARY KEY,
            guard_hash TEXT NOT NULL,
            question_norm TEXT NOT NULL,
            embedding halfvec(3072) NOT NULL,
            payload_json JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            expires_at TIMESTAMPTZ NOT NULL
        );
        CREATE INDEX idx_semantic_cache_guard_expires
            ON semantic_cache (guard_hash, expires_at);

        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'legal_answer_ro') THEN
                GRANT SELECT ON TABLE semantic_cache TO legal_answer_ro;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'legal_cache_writer') THEN
                GRANT USAGE ON SCHEMA public TO legal_cache_writer;
                GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE semantic_cache TO legal_cache_writer;
                GRANT USAGE, SELECT ON SEQUENCE semantic_cache_id_seq TO legal_cache_writer;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP INDEX IF EXISTS idx_semantic_cache_guard_expires;
        DROP TABLE IF EXISTS semantic_cache;
        """
    )
