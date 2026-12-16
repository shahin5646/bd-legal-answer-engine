# BD Legal Answer Engine

> **TL;DR:** Citation-grounded statutory Q&A engine for Bangladesh law ([`bdlaws.minlaw.gov.bd`](https://bdlaws.minlaw.gov.bd)).
> Crawls politely, indexes sections in Postgres (`pgvector` + FTS), and streams answers only after per-sentence validation.
> Always reports repeal status (`"repeal notice found"` or `"no repeal notice found"` as of `2026-12-02`); never gives legal advice.

**Status:** English-only; indexed 100 of 1,688 listed Acts (crawl date: 2026-12-02).
Dev-set results below are from a small, tuned set; the held-out evaluation has not
been run. See [Limitations](#limitations).

![BD Legal Answer Engine chat and Source Citation drawer](docs/ui/desktop-citation-panel.png)

---

## Design decisions

- **Per-sentence streaming validation:** Sentences are buffered and checked *before* streaming to the client—verifying citation presence, exact substring quote matching (with NFC & edge-punctuation normalization), bare and full `"section N of Act X"` alignment, numeric consistency, repeal interception, and wrong-Act backstops.
- **Deterministic Act & repeal routing before the LLM:** An Act/alias catalog (`act_catalog.py`) resolves Acts, years, and repeal status *before* generation—abstaining cleanly on unindexed Acts (`Out of coverage`) and surfacing repeal notices automatically without LLM calls.
- **Two-tier caching with guard hashes:** Combines Redis exact-query caching with Postgres `pgvector` semantic caching (`halfvec(3072)`, `0.95` cosine threshold) isolated by a deterministic guard hash (Act, section, numerals, repeal mode, model, prompt, and index versions) so distinct sub-questions do not collide.
- **Least-privilege DB roles & spend governance:** Answer retrieval uses a read-only Postgres role (`DATABASE_URL_READONLY`), semantic cache writes use a table-scoped writer role (`CACHE_WRITER_DATABASE_URL`), untrusted statute text is fenced, and every paid call is tracked in `SpendLedger` with a daily spend cap.

---

## Architecture overview

```text
User Question ─▶ Boundary Check + Context Preview (/api/context/preview)
                        │
                        ├─▶ [Optional] HITL Clarify (/api/clarify, Groq gpt-oss-20b)
                        │
                        ▼
               Deterministic Act & Repeal Auto-Detection (act_catalog.py)
                        │
                        ├─▶ Exact Cache (Redis) ─▶ Semantic Cache (Postgres halfvec)
                        │                                 │ (miss)
                        │                                 ▼
                        │                     [Optional] Groq Query Rewriter
                        │                      (code-enforced guardrails)
                        │                                 │
                        │                                 ▼
                        └────────────────────▶ Hybrid Retrieval (Postgres FTS + pgvector RRF)
                                                  + Dense Relevance Floor (0.62)
                                                          │
                                                          ▼
                                               LLM Generation + Per-Sentence Validator
                                                          │
                                                          ▼
                                               SSE Stream ─▶ React Chat UI + Source Drawer
```

---

## Key capabilities

- **Polite multi-worker crawler (`src/legal/crawl/`):** Consistent-hash domain partitioning (`ConsistentHashRing`), `robots.txt` compliance, per-domain crawl delays (`2.2s` default), Redis sorted-set frontiers with in-flight leases (`crawl:inflight:{partition}`), heartbeat + dead-worker auto-reclaim, Bloom/set seen-filtering, and bounded Redis Streams.
- **Section-level parsing & deduplication (`src/legal/parse/`, `src/legal/index/`):** `bdlaws` HTML parser with repeal-banner extraction and bracketed/amended section support (e.g. `[6A.`), SimHash near-duplicate detection, Postgres `ON CONFLICT (url, content_hash)` stream dedup, and section chunking (`doc_recipe_v2_nfc`).
- **Hybrid retrieval & query understanding (`src/legal/answer/`):** Postgres FTS + `pgvector` (`text-embedding-3-large`, `halfvec(3072)`) merged with Reciprocal Rank Fusion (RRF), multi-turn follow-up Act inheritance (3-turn cap), automatic English/Bangla repeal-intent detection, and an optional guardrail-enforced Groq query rewriter (`QUERY_REWRITE_ENABLED`, off by default).
- **Human-in-the-loop clarification (`POST /api/clarify`):** Generates up to 2 targeted, skippable clarifying questions (including multiple-choice candidate Acts from `act_catalog`) and merges answers with the same guardrails as the rewriter.
- **Chat UI & source drawer (`frontend/`):** Centered-to-docked chat layout, light/dark themes, live `Context 0–3 / 3` turn indicator, superscript `[1]` `[2]` citation badges, Source Citation drawer with highlighted verbatim quotes, 1-click `Copy citation`, collapsible amendment notes, official `bdlaws` links, feedback buttons, and a Crawler Ops panel.

---

## Measured results (dev split & load tests)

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
- **Automated Checks:**
  - `ruff check src tests scripts`: `All checks passed!`
  - `pytest -m "not requires_llm and not integration"`: `201 passed, 20 deselected, 4 xfailed` (includes Playwright E2E UI tests)
  - `pnpm --dir frontend build`: `tsc -b && vite build` clean

---

## Status & limitations

## Limitations

- The validator checks citations, verbatim quotes, section/number matches and repeal
  text. It does not verify that a paraphrase means the same as the source; that is
  covered by a human faithfulness sample.
- Coverage is a 100-Act sample (crawl date: `2026-12-02`); unindexed Acts get an explicit "couldn't find" answer.
- The crawler was exercised on a 3-process, single-machine mock farm, not at scale.
- Dev numbers come from a small set used during tuning, not a held-out set; the held-out evaluation has not been run.
- The golden set (`evals/golden_en.yaml`, review sheet `evals/review_en.md`) is single-annotator with `draft` labels.
- The application container image has not been built or verified end-to-end; local runs use `uvicorn` + `vite` backed by Dockerized Postgres and Redis.

---

## Responsible crawling

- Respects `robots.txt` (`Allow` / `Disallow` and `Crawl-delay`), enforces a `2.2s` minimum per-domain delay, and sends an identifying `User-Agent` (`BDLegalEngineBot/0.1`) with a contact address.
- Crawled HTML, parsed statute dumps, and ledger logs (`data/raw/`, `data/parsed/`, `data/ledger/`) are `.gitignore`d and never committed to this repository.
- Open decision **D3** (terms-of-use clearance for automated crawling) remains open; this repository does not claim terms clearance.
- This project is independent and not affiliated with the Ministry of Law, Justice and Parliamentary Affairs; statute text is not covered by this repository's MIT license.

---

## UI previews

| Chat Thread | Repeal Callout | Mobile (`375px`) |
|---|---|---|
| ![Desktop chat thread](docs/ui/desktop-docked-with-thread.png) | ![Desktop repeal callout](docs/ui/desktop-repeal-callout.png) | ![Mobile chat thread](docs/ui/mobile-docked-with-thread.png) |

---

## Roadmap

- Complete the full 1,688-Act crawl and indexing run (pending **D3** terms clearance).
- Run the frozen held-out evaluation (`evals/golden_en.yaml`, `EVAL_ALLOW_HELDOUT=1`) after owner review of `evals/review_en.md`.
- Build and verify the production application container image end-to-end.

---

## Quickstart

```bash
cp .env.example .env
# Set OPENAI_API_KEY, LLM_PRICE_INPUT_PER_1M, LLM_PRICE_OUTPUT_PER_1M,
# OPENAI_EMBED_PRICE_PER_1M, LEGAL_ANSWER_RO_PASSWORD, CACHE_WRITER_DATABASE_URL,
# and DAILY_SPEND_CAP_USD in .env (plus GROQ_API_KEY if enabling clarify/rewrite)
docker compose -f deploy/compose.yaml up -d postgres redis
uv sync --frozen
uv run alembic upgrade head
uv run uvicorn legal.api.app:app --port 8000
```

In a second terminal, start the React UI at `http://localhost:5173`:

```bash
pnpm --dir frontend install --frozen-lockfile && pnpm --dir frontend run dev
```

*(On Windows, `run.bat` starts Postgres, Redis, the FastAPI backend, and the Vite frontend together.)*

---

## Evaluation & tests

```bash
# Offline lint, unit, and Playwright UI tests (install Chromium once on a fresh machine)
pnpm --dir frontend exec playwright install chromium
uv run --no-sync ruff check src tests scripts
uv run --no-sync pytest -m "not requires_llm and not integration" -q --tb=short
pnpm --dir frontend test && pnpm --dir frontend build

# Dev evaluation (requires Postgres, Redis, and API keys; keep EVAL_ALLOW_HELDOUT unset)
uv run --no-sync python scripts/eval_llm_dev.py --rewrite off
uv run --no-sync python scripts/eval_llm_dev.py --rewrite on
```

---

## Repo layout

```text
├── alembic/            # Postgres schema & pgvector migrations (through 0008_semantic_cache)
├── deploy/             # Docker Compose (Postgres, Redis) and container config
├── docs/               # Architecture, crawl policy, eval plan, UI screenshots
├── evals/              # Golden set (dev/heldout), off-topic & rewrite-candidate dev rows
├── frontend/           # React + Vite + TypeScript chat UI & Source Citation drawer
├── mockweb/            # Synthetic 50-domain site farm for crawler tests
├── scripts/            # Ingestion, evaluation, and multi-worker load runners
├── src/legal/          # core/, crawl/, parse/, index/, answer/, api/
└── tests/              # Unit, integration, crawler, and Playwright E2E tests
```

---

## License and contact

Code: [MIT](LICENSE). Statute text belongs to the Government of Bangladesh and is not
covered by this license. This project is independent and not affiliated with the
Ministry of Law, Justice and Parliamentary Affairs. Not legal advice.

Built by Shahin · [Portfolio](https://shahin-ai-engineer.vercel.app/) ·
[LinkedIn](https://linkedin.com/in/shahin-5646-diu) · shahinok1912@gmail.com
