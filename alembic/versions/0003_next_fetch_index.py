"""Add index on crawl_pages.next_fetch_at for scheduled re-crawls (W4)."""

from __future__ import annotations

from alembic import op

revision = "0003_next_fetch_index"
down_revision = "0002_add_repealed_by_kind"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_crawl_pages_next_fetch_at ON crawl_pages (next_fetch_at);"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_crawl_pages_next_fetch_at;")
