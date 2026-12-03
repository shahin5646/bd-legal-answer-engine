"""Initial schema without vector column (deferred until D4).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-11-29
"""

from __future__ import annotations

from alembic import op

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE crawl_pages (
            url           text PRIMARY KEY,
            domain        text NOT NULL,
            status_code   int,
            etag          text,
            last_modified text,
            content_hash  text,
            simhash       bigint,
            canonical_url text,
            fetched_at    timestamptz,
            next_fetch_at timestamptz,
            fail_count    int NOT NULL DEFAULT 0,
            raw_path      text
        );

        CREATE TABLE acts (
            id              bigserial PRIMARY KEY,
            source_url      text NOT NULL REFERENCES crawl_pages(url),
            title           text NOT NULL,
            act_no          text,
            year            int,
            enacted_on      date,
            kind            text,
            language        text NOT NULL,
            status          text NOT NULL,
            status_evidence text,
            repealed_by     text,
            crawled_at      timestamptz NOT NULL
        );

        CREATE INDEX ix_acts_status ON acts (status);

        CREATE TABLE sections (
            id              bigserial PRIMARY KEY,
            act_id          bigint NOT NULL REFERENCES acts(id),
            number          text NOT NULL,
            heading         text,
            body            text NOT NULL,
            amendment_notes text,
            position        int NOT NULL
        );

        CREATE INDEX ix_sections_act_id ON sections (act_id);

        CREATE TABLE chunks (
            id            text PRIMARY KEY,
            section_id    bigint NOT NULL REFERENCES sections(id),
            act_id        bigint NOT NULL REFERENCES acts(id),
            part_index    int NOT NULL DEFAULT 0,
            text          text NOT NULL,
            fts           tsvector GENERATED ALWAYS AS (to_tsvector('simple', text)) STORED,
            index_version text NOT NULL
        );

        CREATE INDEX ix_chunks_fts ON chunks USING gin (fts);
        CREATE INDEX ix_chunks_act_id ON chunks (act_id);

        CREATE TABLE index_versions (
            version         text PRIMARY KEY,
            embedding_model text NOT NULL,
            document_recipe text NOT NULL,
            query_recipe    text NOT NULL,
            created_at      timestamptz NOT NULL
        );

        CREATE TABLE answers (
            id            bigserial PRIMARY KEY,
            question_norm text NOT NULL,
            index_version text NOT NULL,
            chunk_ids     text[] NOT NULL,
            answer_text   text NOT NULL,
            mode          text NOT NULL,
            created_at    timestamptz NOT NULL
        );

        CREATE TABLE feedback (
            answer_id  bigint REFERENCES answers(id),
            rating     int,
            created_at timestamptz NOT NULL
        );
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS feedback;
        DROP TABLE IF EXISTS answers;
        DROP TABLE IF EXISTS index_versions;
        DROP TABLE IF EXISTS chunks;
        DROP TABLE IF EXISTS sections;
        DROP TABLE IF EXISTS acts;
        DROP TABLE IF EXISTS crawl_pages;
        """
    )
