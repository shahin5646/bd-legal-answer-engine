"""Add unique constraint on crawl_pages (url, content_hash) for at-least-once indexer dedup."""

from __future__ import annotations

from alembic import op

revision = "0007_unique_crawl_pages_url_hash"
down_revision = "0006_drop_unused_bakeoff"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE crawl_pages
        ADD CONSTRAINT uq_crawl_pages_url_content_hash UNIQUE (url, content_hash);
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE crawl_pages
        DROP CONSTRAINT IF EXISTS uq_crawl_pages_url_content_hash;
        """
    )
