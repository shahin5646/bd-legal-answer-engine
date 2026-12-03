"""Create least-privilege read-only Postgres role for the FastAPI answer path (P-S7)."""

from __future__ import annotations

import os

from alembic import op

revision = "0004_answer_readonly_role"
down_revision = "0003_next_fetch_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    password = os.environ.get("LEGAL_ANSWER_RO_PASSWORD", "").strip()
    if password:
        escaped = password.replace("'", "''")
        role_sql = (
            "IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'legal_answer_ro') THEN "
            f"CREATE ROLE legal_answer_ro LOGIN PASSWORD '{escaped}'; "
            "ELSE "
            f"ALTER ROLE legal_answer_ro WITH LOGIN PASSWORD '{escaped}'; "
            "END IF;"
        )
    else:
        role_sql = (
            "IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'legal_answer_ro') THEN "
            "CREATE ROLE legal_answer_ro LOGIN; "
            "END IF;"
        )

    op.execute(
        f"""
        DO $$
        BEGIN
            {role_sql}
        END
        $$;
        GRANT USAGE ON SCHEMA public TO legal_answer_ro;
        GRANT SELECT ON TABLE chunks, sections, acts, index_versions TO legal_answer_ro;
        GRANT INSERT ON TABLE answers, feedback TO legal_answer_ro;
        GRANT USAGE, SELECT ON SEQUENCE answers_id_seq TO legal_answer_ro;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'legal_answer_ro') THEN
                REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM legal_answer_ro;
                REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM legal_answer_ro;
                REVOKE USAGE ON SCHEMA public FROM legal_answer_ro;
            END IF;
        END
        $$;
        """
    )
