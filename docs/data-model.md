# Data model (sketch)

Sketches to guide the first migration. Once Alembic migrations exist they are the authority and this file follows them. Names are proposals. Column types marked TBD wait for an open decision.

## Crawl side

```sql
-- One row per URL the crawler has seen.
crawl_pages (
  url              text primary key,        -- normalised URL
  domain           text not null,           -- registered domain, the partition key
  status_code      int,
  etag             text,
  last_modified    text,
  content_hash     text,                    -- exact hash of the body
  simhash          bigint,                  -- near-duplicate fingerprint of the main text
  canonical_url    text,                    -- the URL this page is a duplicate of, if any
  fetched_at       timestamptz,
  next_fetch_at    timestamptz,             -- drives the re-crawl schedule
  fail_count       int default 0,
  raw_path         text                     -- location in the raw store (never committed)
)
```

## Legal content

```sql
acts (
  id               bigserial primary key,
  source_url       text not null references crawl_pages(url),
  title            text not null,
  act_no           text,                    -- as printed, e.g. a roman or arabic number
  year             int,
  enacted_on       date,
  kind             text,                    -- act | ordinance | presidents_order
  status           text not null,           -- repeal_notice_found | no_repeal_notice_found
  status_evidence  text,                    -- the notice text that justified the status
  repealed_by      text,                    -- as stated by the source, if stated
  crawled_at       timestamptz not null
)

sections (
  id               bigserial primary key,
  act_id           bigint not null references acts(id),
  number           text not null,           -- "12", "12A"; keep as printed
  heading          text,
  body             text not null,
  amendment_notes  text,                    -- footnotes tied to this section
  position         int not null             -- order inside the act
)

chunks (
  id               text primary key,        -- stable id derived from act, section, part
  section_id       bigint not null references sections(id),
  act_id           bigint not null references acts(id),
  part_index       int not null default 0,  -- long sections are split by subsection
  text             text not null,           -- the text that is embedded and searched
  fts              tsvector,                -- generated column (language TBD: owner?)
  embedding        vector(TBD),             -- dimension depends on the embedding model
  index_version    text not null            -- ties the chunk to an embedding recipe
)
```

Indexes: HNSW on `embedding` (cosine), GIN on `fts`, B-tree on `acts.status` and `chunks.act_id`.

## Index identity

```sql
index_versions (
  version          text primary key,        -- e.g. idx_v1
  embedding_model  text not null,
  document_recipe  text not null,           -- how chunk text is built (header, normalisation)
  query_recipe     text not null,           -- how a query is transformed before embedding
  created_at       timestamptz not null
)
```

The recipes must match in the way the embedding model expects. A change to any of them creates a new version, and caches keyed on the old version stop matching.

## Answers and feedback

```sql
answers (
  id               bigserial primary key,
  question_norm    text not null,
  index_version    text not null,
  chunk_ids        text[] not null,
  answer_text      text not null,
  mode             text not null,           -- answered | withheld | abstained | refused
  created_at       timestamptz not null
)

feedback (
  answer_id        bigint references answers(id),
  rating           int,                     -- -1 or 1
  created_at       timestamptz not null
)
```

## Not in the database

- The spend ledger and the evaluation result files are plain files under version control rules in `eval-plan.md`.
- Raw crawled pages live in a gitignored folder or an object store.
