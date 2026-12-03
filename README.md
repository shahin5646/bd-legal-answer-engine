# BD Legal Answer Engine

**BD Legal Answer Engine** is a citation-grounded statutory Q&A engine for Bangladesh statutes (Acts, Ordinances, and President's Orders from `bdlaws.minlaw.gov.bd`). It crawls the official source politely, parses and indexes section-level chunks in Postgres (`pgvector` + FTS), resolves Act names and repeal status deterministically, streams SSE-validated answers with section-level citations, and always reports repeal status (`"repeal notice found"` or `"no repeal notice found"` as of the crawl date). It is **not legal advice**.

## Key Capabilities

- **Polite Multi-Worker Crawler (`src/legal/crawl/`):** Consistent-hash domain partitioning (`ConsistentHashRing`), `robots.txt` compliance, per-domain crawl delays (`2.2s` default), Redis sorted-set frontiers with in-flight leases (`crawl:inflight:{partition}`), heartbeat + dead-worker auto-reclaim, Bloom/set seen-filtering, and bounded Redis Streams.
- **Section-Level Parsing & Deduplication (`src/legal/parse/`, `src/legal/index/`):** `bdlaws` HTML parser with repeal banner extraction, SimHash near-duplicate detection, Postgres `ON CONFLICT (url, content_hash)` stream dedup, and section chunking (`doc_recipe_v2_nfc`).
- **Hybrid Retrieval & Deterministic Act Resolution (`src/legal/answer/`):** Postgres FTS + `pgvector` (`text-embedding-3-large`, `halfvec(3072)`) merged with Reciprocal Rank Fusion (RRF), deterministic Act/year/alias resolution (`act_catalog.py`) before LLM calls, elliptical follow-up history gating (cap `3` turns), and an optional guardrail-enforced Groq query rewriter (`QUERY_REWRITE_ENABLED`, off by default).
- **Per-Sentence Streaming Validation & Caching (`src/legal/answer/`, `src/legal/api/`):** Validates every sentence before streaming (citation presence, exact substring quote matching with edge-punctuation normalization and `< 4`-word rejection, section/Act alignment, numeric consistency, repeal interception, and wrong-Act rejection). Caches only validated `answered` responses in Redis (`ExactQueryCache`), backed by `SpendLedger` cost caps and least-privilege `DATABASE_URL_READONLY`.
- **React Source Drawer UI (`frontend/`):** Live SSE streaming, inline clickable `[Act — Sec]` citation pills, repeal badges, source drawer with official `bdlaws` links, thumbs-up/down feedback, and a Crawler Ops panel.

## Measured Results (Dev Split & Load Tests)

- **38-Row English Dev Evaluation (`scripts/eval_llm_dev.py --rewrite off`, `gpt-5.4-mini-2026-03-17`, uncached):**
  - **Latency:** `4.3 s` p50 / `5.7 s` p95 (`4276.1 ms` / `5718.7 ms`)
  - **Safety & Routing:** `5/5` (100%) repeal handling, `6/6` (100%) out-of-coverage abstention, `2/2` (100%) advice refusal
  - **Cost:** `$0.108` total (`$0.00285`/query)
- **Retrieval Recall (`evals/golden_en.yaml`, 23 cited English dev rows, 95% Wilson intervals):**
  - `fts`: `@3 = 0.783`, `@5 = 0.870`, `@10 = 1.000`
  - `dense` (`text-embedding-3-large`): `@3 = 0.870`, `@5 = 1.000`, `@10 = 1.000`
  - `rrf`: `@3 = 1.000 [0.857, 1.000]`, `@5 = 1.000`, `@10 = 1.000`
- **Multi-Worker Crawler (`scripts/run_ph3_3proc.py`, 3 OS processes on 1 machine, 50-domain mock farm, 200 URLs):**
  - `0` stranded URLs, `0` duplicate fetches, `0` politeness violations across 3 kill-rebalance delays (`196` unique docs + `4` `robots.txt` skips).
- **Automated Checks:** `ruff` clean (`All checks passed!`) and `pytest` (`182 passed, 20 skipped, 4 xfailed` offline).

*(Note: Held-out evaluation and multi-machine distributed runs have not been executed; all figures above are from local dev/mock runs.)*

## Quickstart

```bash
cp .env.example .env
# Set OPENAI_API_KEY, LLM_PRICE_INPUT_PER_1M, LLM_PRICE_OUTPUT_PER_1M,
# OPENAI_EMBED_PRICE_PER_1M, LEGAL_ANSWER_RO_PASSWORD, and DAILY_SPEND_CAP_USD in .env
docker compose -f deploy/compose.yaml up -d postgres redis
uv sync --frozen
uv run alembic upgrade head
uv run uvicorn legal.api.app:app --port 8000
```

In a second terminal, start the React UI at `http://localhost:5173`:

```bash
pnpm --dir frontend install --frozen-lockfile && pnpm --dir frontend run dev
```

## Evaluation & Tests

```bash
# Offline lint & unit/UI test suite
uv run --no-sync ruff check src tests scripts mockweb alembic
uv run --no-sync pytest -q --tb=short

# Dev evaluation (requires Postgres, Redis, and API keys; keep EVAL_ALLOW_HELDOUT unset)
uv run --no-sync python scripts/eval_llm_dev.py --rewrite off
uv run --no-sync python scripts/eval_llm_dev.py --rewrite on
```

## Repo Layout

```text
├── alembic/            # Postgres schema & pgvector migrations
├── deploy/             # Docker Compose (Postgres, Redis) and container config
├── docs/               # Architecture, crawl policy, eval plan, open decisions
├── evals/              # Golden set (dev/heldout) and rewrite-candidate dev rows
├── frontend/           # React + Vite + TypeScript UI
├── mockweb/            # Synthetic 50-domain site farm for crawler tests
├── scripts/            # Ingestion, evaluation, and multi-worker load runners
├── src/legal/          # core/, crawl/, parse/, index/, answer/, api/
└── tests/              # Unit, integration, crawler, and Playwright E2E tests
```
