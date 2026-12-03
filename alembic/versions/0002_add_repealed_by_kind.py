"""Add repealed_by_kind column to acts table per D24."""

from __future__ import annotations

from alembic import op

revision = "0002_add_repealed_by_kind"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE acts ADD COLUMN IF NOT EXISTS repealed_by_kind text;")


def downgrade() -> None:
    op.execute("ALTER TABLE acts DROP COLUMN IF EXISTS repealed_by_kind;")
