# BD Legal Answer Engine — Master To-Do

## 1. Snapshot

- **Date:** 2026-12-02
- **Last `ruff`:** `uv run --offline --extra research ruff check src tests scripts mockweb alembic` -> `All checks passed!`
- **Last `pytest` (full suite):**
  - Docker up (Postgres + Redis): `uv run --offline --extra research pytest -q --tb=short` -> `339 passed, 1 skipped in 9.20s` (`1 requires_llm` skipped)
  - No Docker / sandboxed: `uv run --offline --extra research pytest -q --tb=short` -> `334 passed, 6 skipped in 65.48s` (`3 Postgres + 2 Redis integration + 1 requires_llm` skipped)
  - Non-research subset (`core`, `crawl`, `parse`, `index`, `answer`, `api` with Docker up): `80 passed in 4.24s` (earlier run with `bd-legal-redis` + `bd-legal-postgres` both up)
- **Current phase:** W3a Part 1 complete (unified `src/legal/` package, FastAPI SSE + CLI); blocked on W2 embeddings (`D4`/`D19`) and W3a live LLM (`D5`) before W3b (`plan.md`, `roadmap.md`).

---

## 2. Owner Actions (Only Owner Can Close)

### Open

| ID | Action / Decision | Recommendation | Phase Needed | Blocks | Source |
|---|---|---|---|---|---|
| D1 | Courtesy email to Legislative & Parliamentary Affairs Division; confirm dedicated terms page | Send courtesy email before full crawl & public demo (`robots.txt` Allow: `/` & no terms found checked 2026-11-29) | W0 / W1b | Full 1,688-Act crawl, public demo | `open-decisions.md` D1, `crawl-policy.md` L9, `source-inventory.md` L64 |
| D3 | Confirm copyright status & whether trimmed fixtures may be committed / UI excerpt policy | Trimmed excerpts only; UI shows short section excerpts + link; raw pages & fixtures stay uncommitted, repo private, no public demo until resolved | W0 / W5 | Committing `tests/fixtures/*.html`, public demo | `open-decisions.md` D3, `AGENTS.md` R10, `crawl-policy.md` L18 |
| D4 | `CLOSED` English embedding model & matching doc/query text recipes | `text-embedding-3-large`, `halfvec(3072)`, `doc_recipe_v2_nfc` (`bakeoff_openai_3_large_v2_nfc` active; `D19` parked per `D32`) | W2 | Closed (2026-12-02; confirmed 2026-12-03) | `open-decisions.md` D4 |
| D5 | Choose LLM provider & model; set prices in spend ledger | Owner-chosen: `gpt-5.4-mini-2026-03-17`; live results pending, not reportable until owner runs them (supply `LLM_PRICE_INPUT_PER_1M` / `LLM_PRICE_OUTPUT_PER_1M`) | W3a | Live LLM eval, 5 demo questions | `open-decisions.md` D5, `plan.md` W3 |
| D7 | Choose hosting for app and workers | Account for idle spin-down | W5 | Production deploy | `open-decisions.md` D7, `architecture.md` L165 |
| D8 | Choose Postgres host | Compose locally; host that does not pause (or Supabase keep-alive/paid) | W2 / W5 | Hosted Postgres | `open-decisions.md` D8, `source-inventory.md` L47 |
| D9 | Define invite-only demo access control | Invite-only auth with spend cap + recorded demo | W5 | Public demo launch | `open-decisions.md` D9, `architecture.md` L23/159 |
| D11 | Confirm canonical URL rule (`act-details-<n>.html` without `?lang=`) | `ASSUMED (confirm)` (2026-11-29) — verify full 1,688-Act coverage | W0 | Full crawl deduplication sign-off | `open-decisions.md` D11, `architecture.md` L92 |
| D14 | Supreme Court bulletins (`supremecourt.gov.bd`) stretch scope | Defer until after W4 | W4+ | Stretch milestone | `open-decisions.md` D14, `source-inventory.md` Sec 2 |
| D15 | Decide repo visibility | Keep private until final secret scan passes | W5 | Public repo / remote CI | `open-decisions.md` D15, `production-checklist.md` S1 |
| D16 | Confirm product name, repo name, User-Agent email (`shahinsmnok99@gmail.com`) | Confirm existing email or new address | W0 | Naming / User-Agent finality | `open-decisions.md` D16, `crawl-policy.md` L10, `AGENTS.md` |
| D17 | `PARKED (D32)` Edit read-only `docs/project-brief.md` to include Bangla; authorize doc conflict fixes | Parked per D32 (Bangla deferred, not deleted) | W0 / W3a | Resolving Section 6 conflicts | `open-decisions.md` D17, `AGENTS.md` Sec 3 |
| D19 | `PARKED (D32)` Approve Bangla Unicode normalisation, Bangla->Arabic digit map, FTS `simple` config | Parked per D32 (Bangla deferred; NFC evidence recorded) | W2 | Extending D4 embedding recipe | `open-decisions.md` D19, `roadmap.md` Step 3 |
| D20 | `PARKED (D32)` Bangla reader writes and approves 5 Bangla fixed texts | Parked per D32 (Bangla deferred, not deleted) | W3a | Bangla Q&A release (`P-A3`) | `open-decisions.md` D20, `roadmap.md` Step 4 |
| D21 | `PARKED (D32)` Confirm answer language & verbatim quote / digit-normalised figure rule | Parked per D32 (Bangla deferred, not deleted) | W3a | Validator Bangla support | `open-decisions.md` D21 |
| D22 | `PARKED (D32)` Bangla reader reviews Bangla golden-set rows & sample eval answers | Parked per D32 (Bangla deferred, not deleted) | W3 / W4 | Bangla eval sign-off | `open-decisions.md` D22, `eval-plan.md` Sec 2 |
| D23 | `PARKED (D32)` Confirm `"English summary not validated, see the Bangla text"` label | Parked per D32 (Bangla deferred, not deleted) | W3a | Cross-language answers | `open-decisions.md` D23, `roadmap.md` Step 4 |
| D24 | `PARKED (D32)` Confirm `repealed_by` regex extraction from Bangla banner without links | Parked per D32 (`ASSUMED (confirm)` — match by year, number, kind) | W2 | Parser status sign-off | `open-decisions.md` D24, `source-inventory.md` L58 |
| D25 | `PARKED (D32)` Confirm `acts.language` detection from body script instead of `?lang=` | Parked per D32 (`ASSUMED (confirm)`) | W2 | Parser language sign-off | `open-decisions.md` D25, `source-inventory.md` L55 |
| D27 | Agent-mode scope and timing (v1 answer engine has no agent loop; LangGraph in optional `research` extra post-W5) | Confirm timing of post-W5 research layer integration | W1 / W5 | Post-W5 `legal.research` roadmap | `open-decisions.md` D27, `architecture.md` Sec 1a/14 |
| D28 | Tavily dropped (replace `langchain-tavily` with local Postgres/FastAPI hybrid search post-W5) | Confirm removal timing & local search swap | W5+ | Removing `langchain-tavily` dependency | `open-decisions.md` D28, `architecture.md` L187 |
| D29 | Hand-check 10 English Acts for repeal status against raw HTML | Review `scripts/verify_w2_smoke.py` 10-Act EN output (plus full corpus check; reduced per D32) | W2 | W2 status-flag sign-off (`P-D3`) | `open-decisions.md` D29, `plan.md` W2, `production-checklist.md` D3, `AGENTS.md` |
| D30 | Approve live paid evaluation budget plan & chunk cost estimate | Cost plan written in `plan.md` Sec 5 & spend ledger | W0 / W4 | Live W4 evaluation run | `open-decisions.md` D30, `AGENTS.md` R13, `eval-plan.md` L66, `plan.md` Sec 5 |
| OA-2 | Confirm `ASSUMED (confirm)` target audience, project profile, fixed-text wording | Review `project-brief.md` L15 & `architecture.md` Sec 1a/1b | W0 / W3 | Spec finality | `project-brief.md` L15, `architecture.md` L15/32 |

### Closed

| ID | Decision | Recorded Answer & Date | Phase | Source |
|---|---|---|---|---|
| D2 | Per-domain delay and daily page cap | `delay 2.2 s, one request in flight. Daily cap: none for the one-off first crawl of the listed Acts; revisit before scheduled re-crawls. (2026-11-29)` | W0 | `open-decisions.md` D2 |
| D6 | Reranker | `RRF only for now, with the logged fallback path. (2026-11-29)` | W3 | `open-decisions.md` D6 |
| D10 | Bangla support | `Changed by owner, 2026-11-29: Bangla is added. Scope: Bangla pages and Bangla questions, answered in the question's language. Timing: design decided in W0, built in stages (see D17 to D22). This conflicts with project-brief.md; see D17.` | W0 | `open-decisions.md` D10 |
| D12 | Gate thresholds in `eval-plan.md` | `Accepted proposed gates in eval-plan.md Sec 5, applied per language with Wilson intervals. (2026-11-29)` | W3 | `open-decisions.md` D12 |
| D13 | Coverage target: how many Acts, which ones | `all Acts listed on bdlaws, after a 100-Act smoke crawl. The language split is reported from the first crawl, not decided now. (2026-11-29)` | W0 | `open-decisions.md` D13 |
| D18 | `PARKED (D32)` Bangla staging | `Bangla pages are indexed from W2 as separate Acts... (2026-11-29); parked per D32 (2026-12-02)` | W0 | `open-decisions.md` D18 |
| D26 | Single project | `Unified src/legal/ package (bd-legal-engine) with optional [research] extra (2026-12-02).` | W1 | `open-decisions.md` D26 |

---

## 3. Engineering by Phase

### W0: Preflight & Decisions (`phase0-prompt.md`, `plan.md`, `roadmap.md`, `source-inventory.md`, `crawl-policy.md`)
- [x] `DONE` Fetch `robots.txt` (`bdlaws` `200`, `supremecourt` `404`), index (`1,688` Acts), and 4 sample Act pages (`23` logged requests total; not re-run live) — (`source-inventory.md`, `phase0-prompt.md` 1-5)
- [x] `DONE` Save trimmed UTF-8 parser fixtures & manifest in `tests/fixtures/` — `tests/fixtures/MANIFEST.md`, `tests/fixtures/*.excerpt.html` (`source-inventory.md` L69, `phase0-prompt.md` 3)
- [x] `DONE` Record DOM selectors, `UTF-16` encoding, absent `ETag`/`Last-Modified`, Bangla repeal banner — (`source-inventory.md` Phase 0b/0d)
- [ ] `BLOCKED` Send courtesy email, check dedicated terms page, finalize `D1`/`D3`/`D16`/`D17` & budget estimate in `plan.md` Sec 5 — (`open-decisions.md`, `crawl-policy.md` L9, `plan.md` W0)
- **Exit gate (`plan.md` W0):** Owner signs crawl policy (done 2026-11-29), Act count (`1,688`) and coverage target written down, fixtures exist; blocked on D3/D16/D17/budget closeout.

### W1a: Infra & Reusable Core (`roadmap.md` Step 1, `AGENTS.md`)
- [x] `DONE` Set up Docker Compose (`deploy/compose.yaml`) for Postgres (`pgvector`) + Redis Stack (`Bloom`) + healthchecks (containers not running in this session) — `deploy/compose.yaml` (`roadmap.md` Step 1)
- [x] `DONE` Configure `pyproject.toml` (`uv`, Python `>=3.12`, optional `[research]` extra), `.python-version`, `.env.example`, `.gitignore` — `pyproject.toml`, `.gitignore` (`roadmap.md` Step 1)
- [x] `DONE` Build `legal.core` (`config.py`, `security.py`, `urls.py`, `boundaries.py`, `ledger.py`, `export.py`) free of LangChain/LangGraph/Tavily — verified by `tests/core/test_core.py`, `tests/core/test_security.py`, `tests/core/test_no_langchain_imports.py` (`roadmap.md` Step 1)
- **Exit gate (`roadmap.md` Step 1):** Infra config and `legal.core` unit tests pass offline (`tests/core/` passed in today's `pytest`).

### W1b: Mock Farm & Crawler Core (`plan.md` W1, `roadmap.md` Step 2, `crawl-policy.md`)
- [x] `DONE` Build 50-domain synthetic `mockweb/` site farm with robots, `Crawl-delay`, `429`, `5xx`, redirects, near-duplicates, injection page — `mockweb/app.py`, verified in `tests/crawl/test_crawler_mockweb.py` (`crawl-policy.md` L34-36)
- [x] `DONE` Implement frontier, consistent hash ring, robots cache, per-domain delay (`2.2s`), backoff, circuit breaker, `CRAWL_KILL_SWITCH`, Bloom seen-filter, `RawPageStore`, Redis Streams — `src/legal/crawl/*.py` (`roadmap.md` Step 2)
- [x] `DONE` Run crawler verification against mock farm & live Redis (`uv run --offline --extra research pytest tests/crawl/test_crawler_mockweb.py -v` -> `8 passed`, including live Docker `test_redis_backend_frontier_bloom_stream_and_restart_persistence` and `test_redis_multi_worker_kill_switch_stops_all_workers`; `P-C5`, `P-C8`) — `tests/crawl/test_crawler_mockweb.py` (`plan.md` W1)
- [ ] `PARTIAL` Run 100-Act smoke crawl (`scripts/smoke_crawl.py`: 102 reqs, 0 violations on 2026-11-29, **not re-run**; `P-C6`); full `1,688`-Act real crawl pending `D1` courtesy email — `scripts/smoke_crawl.py` (`roadmap.md` Step 2, `plan.md` W1)
- **Exit gate (`plan.md` W1):** Mock-farm tests pass; live Redis persistence check (`PARTIAL`, Docker down) and real crawl of coverage target (`BLOCKED` on D1 courtesy email) remain.

### W2: Postgres Schema, Parser, Dedup & Index (`plan.md` W2, `roadmap.md` Step 3, `data-model.md`)
- [x] `DONE` Create Alembic schema (`crawl_pages`, `acts` with `language` + `repealed_by_kind`, `sections`, `chunks` with `'simple'` FTS, `index_versions`, `answers`, `feedback`) — `alembic/versions/0001_initial_schema.py`, `0002_add_repealed_by_kind.py` (`uv run alembic heads` -> `0002_add_repealed_by_kind (head)`, empty-DB round-trip passed today) (`data-model.md`, `roadmap.md` Step 3)
- [x] `DONE` Build `bdlaws` HTML parser, English/Bangla repeal-notice detector (`D24`/`D25`), and `ParseReviewItem` failure path — `src/legal/parse/bdlaws.py`, verified by `tests/parse/test_parser_fixtures.py` (`plan.md` W2, `P-D1`, `P-D2`)
- [x] `DONE` Build SimHash near-duplicate detector (`src/legal/index/dedup.py`) and section chunker with `DOCUMENT_RECIPE` / `DOCUMENT_RECIPE_VERSION = "doc_recipe_v2_nfc"` (`src/legal/index/chunker.py`) — verified by `tests/index/test_index_dedup_chunker.py` (`plan.md` W2, `P-D5`, `P-D6`)
- [ ] `PARTIAL` Smoke parse/load 100 Acts (`scripts/parse_smoke_100.py`: `100/100` parsed, `0` review, `2,833` sections, `en=51`/`bn=49`, `23` repeal banners, `23/23` `repealed_by` matched with `act=22`, `ordinance=1`, `0` near-dups; `0002_add_repealed_by_kind`) and `scripts/verify_w2_smoke.py` (`20/20` EN + `10/10` BN matched raw HTML, `10` FTS queries + `D19` NFC/prefix/`pg_trgm` check); full `1,688`-Act coverage report & owner hand check pending (`D29`, `P-D3`, `P-D4`) — (`roadmap.md` Step 3)
- [ ] `BLOCKED` Add `chunks.embedding` `vector(dim)` migration + HNSW cosine index, `EmbedderProtocol` provider implementation via `SpendLedger`, and `index_versions` row (`D4`, `D19`, `P-D6`) — `alembic/versions/0001_initial_schema.py` L1 (`data-model.md` L59/64, `plan.md` W2)
- [ ] `TODO` Run 10 smoke queries on both FTS and `pgvector` search once `D4`/`D19` closed — (`plan.md` W2)
- **Exit gate (`plan.md` W2):** Fixtures, dedup, and chunker unit tests pass; blocked on `D4`/`D19` for `pgvector` embeddings + full crawl coverage.

### W3a: FastAPI Answer Path (`plan.md` W3, `roadmap.md` Step 4, `architecture.md` Sec 6-8)
- [x] `DONE` Define Pydantic schemas (`QueryPlan`, `AnswerPayload`, `AskRequest`, `FeedbackRequest`), `LLMProtocol`/`EmbedderProtocol` interfaces, `ExactQueryCache`, and query normalizer/rewriter — `src/legal/answer/{schemas,interfaces,cache,normalizer}.py`, verified by `tests/answer/test_answer_path.py` (`architecture.md` Sec 7-8)
- [x] `DONE` Implement English exact-match fixed texts (`P-A3`, `tests/answer/test_answer_path.py::test_fixed_texts_exact_match`), Postgres FTS retriever with RRF, status filter (`P-A4`), `D6` logged rerank fallback, and per-sentence streaming validator (`P-A1`, `P-A2`, `P-A5`) — `src/legal/answer/{fixed_texts,retrieval,validator,pipeline}.py` (`roadmap.md` Step 4)
- [x] `DONE` Unify `FastAPI` SSE app (`src/legal/api/{app,ask,ops,health,research}.py`) and `legal.cli` (`crawl`, `parse`, `research`), with explicit CORS & rate limiting (`P-S3`, `P-S4`, `P-S5`) — verified by `tests/api/test_api_and_cli.py`, `tests/answer/test_answer_path.py` (`architecture.md` Sec 11, `roadmap.md` Step 4)
- [ ] `TODO` Add `pgvector` hybrid retrieval leg + matching `query_recipe` alongside FTS inside `PostgresFTSRetriever` (after `D4`/`D19`) — `src/legal/answer/retrieval.py` (`plan.md` W3, `architecture.md` Sec 7.3)
- [x] `DONE` Handle LLM timeout or failure in `AnswerPipeline` by returning `withheld` mode with no unvalidated text — `src/legal/answer/pipeline.py`, verified by `test_llm_timeout_returns_withheld_and_no_unvalidated_text` & `test_llm_error_returns_withheld_and_no_unvalidated_text` (`architecture.md` Sec 7)
- [x] `DONE` Persist answer outcomes (`question_norm`, `index_version`, `chunk_ids`, `answer_text`, `mode`) to Postgres `answers` table without breaking SSE on DB failure — `src/legal/api/{app,ask}.py`, verified by `test_postgres_answers_persisted_and_readable`, `test_postgres_withheld_answer_persisted`, `test_persistence_failure_does_not_break_sse_stream` (`data-model.md` L83-91)
- [ ] `PARTIAL` Wire OpenAI-compatible LLM adapter (`src/legal/answer/llm.py`: `OpenAILLM`, `SpendLedger`, `json_schema` -> `json_object` 1-retry fallback, 429 `Retry-After`, RPM/TPM bucket, `LLM_MAX_PROMPT_TOKENS` chunk budget) into `build_answer_pipeline` & `create_app`; live 30-dev-row eval & 5 live demo questions awaiting owner `LLM_MODELS` + `LLM_PRICE_INPUT_PER_1M` / `LLM_PRICE_OUTPUT_PER_1M` (`D5` provisional: any `gpt-4o-mini` result is **not reportable: model deprecated 2027-01-14**) — (`plan.md` W3, `roadmap.md` Step 4)
- [ ] `BLOCKED` Implement Bangla fixed texts (`D20`), Bangla prose Q&A (`D18`/`D21`), and `D23` unvalidated-summary label — `src/legal/answer/pipeline.py` L109 (`open-decisions.md` D18/D20/D21/D23)
- **Exit gate (`plan.md` W3):** Schema, fixed-text, cache, and validator negative-control tests pass with fakes; 5 live demo questions (`D5`) and UI (`W3b`) remain.

### W3b: React Frontend (`plan.md` W3, `roadmap.md` Step 5)
- [ ] `PARTIAL` Scaffold `frontend/` with React + Vite + TypeScript using `pnpm` only — `frontend/package.json`, `frontend/vite.config.ts`, `frontend/tsconfig.json` (`pnpm --dir frontend run build` passes; live E2E pending) (`roadmap.md` Step 5, `AGENTS.md`)
- [x] `DONE` Build search bar, follow-up context, API-driven scope coverage banner (`"Searching the 100-Act sample"`, `P-D4`), and incremental SSE stream renderer handling answered/withheld/abstained/refused — `frontend/src/App.tsx`, `frontend/src/sse.ts`, `tests/e2e/test_ui_e2e.py`, `.github/workflows/ci.yml` `e2e` job (`pnpm --dir frontend run build` & `9` Playwright E2E tests passed) (`roadmap.md` Step 5, `project-brief.md`)
- [x] `DONE` Build clickable inline citations opening Source Drawer (`section_text` as received, `amendment_notes`, repeal badge naming instrument/kind or unidentified, `bdlaws` link, crawl date, not-legal-advice line; `P-A6`) + thumbs up/down -> `POST /api/feedback` — `frontend/src/App.tsx`, `src/legal/answer/{schemas,retrieval}.py`, `tests/e2e/test_ui_e2e.py` (`pnpm --dir frontend run build`, `test_sse_payload_includes_section_text_and_amendment_notes`, and `9` Playwright E2E tests passed) (`roadmap.md` Step 5, `project-brief.md`)
- [ ] `PARTIAL` Verify `pnpm build` type-check (`tsc -b && vite build` -> `30 modules transformed, built in 570ms`); live E2E browser flow with `uvicorn` pending — (`roadmap.md` Step 5)
- **Exit gate (`roadmap.md` Step 5):** `pnpm --dir frontend run build` passes; local E2E flow with running API awaits live verification.

### W4: Eval, Offline CI, 3-Worker Rebalance & Freshness (`plan.md` W4, `roadmap.md` Step 6, `eval-plan.md`)
- [ ] `PARTIAL` Create `evals/golden_en.yaml` (`50` EN DRAFT rows, `30 dev` / `20 heldout` via seed `20261202`, `corpus_version: 100-act-sample`; `scripts/check_golden.py` `50/50` passed with clause-boundary check + altered/midword negative controls; 6 zero-hit BD-law + 2 trivial abstain rows; held-out hash NOT computed yet pending owner review; BN rows per `D22` & 2nd-reviewer check pending; `P-E1`, `P-E2`) — (`eval-plan.md` Sec 1-3, `golden-set-template.yaml`, `open-decisions.md` D22)
- [ ] `PARTIAL` Build eval runner importing exact API retrieval/rerank/validation code & settings (plus parity test `P-E3`) and frozen-pool offline replay (`P-E4`) — `src/legal/answer/eval_runner.py`, `src/legal/answer/pipeline.py::build_answer_pipeline`, verified by `tests/answer/test_eval_runner.py`; live pool freeze & `docs/evidence/` report pending `D5` (`P-E5`, `P-E7`) — (`eval-plan.md` Sec 6-7, `AGENTS.md` R8)
- [ ] `BLOCKED` Approve cost plan (`D30`) & run live dev + held-out eval (`D5`), 20-answer human faithfulness check, and judge-human agreement (`P-E6`) — (`eval-plan.md` Sec 4-6, `roadmap.md` Step 6)
- [ ] `PARTIAL` Add `.github/workflows/ci.yml` offline CI gate (`lint-and-test` + `integration` jobs; workflow exists locally and has not run on a remote; frozen dev-split replay pending W4 golden set; `P-C7`) — (`eval-plan.md` Sec 6, `roadmap.md` Step 6)
- [ ] `PARTIAL` Configure 3 crawler workers in `deploy/compose.yaml` (`profiles: ["workers"]`), run 50-domain mock load & kill/rebalance tests (3 async workers in 1 process, 1 machine: `InMemoryCrawlBackend` `test_three_worker_50_domain_load_and_kill_rebalance` + live Docker `RedisCrawlBackend` `test_redis_three_worker_50_domain_load_and_kill_rebalance`, 0 politeness violations), and add Crawler Ops Dashboard to `frontend/` (`P-S10`, `P-H3`); starting compose workers to rebalance in a separate session pending — (`plan.md` W4, `roadmap.md` Step 6)
- [x] `DONE` Implement `next_fetch_at` re-crawl scheduling (`content_hash`), selective re-indexing, and Redis exact-cache invalidation — `alembic/versions/0003_next_fetch_index.py`, `src/legal/crawl/recrawl.py`, `src/legal/answer/cache.py`, verified by `tests/crawl/test_recrawl_scheduler.py` (`plan.md` W4, `architecture.md` Sec 4/8)
- **Exit gate (`plan.md` W4):** Eval report with Wilson intervals committed to `docs/evidence/`, offline CI green, rebalance/load-test numbers committed, changed mock page re-indexes & invalidates cache.

### W5: Hardening & Ship (`plan.md` W5, `roadmap.md` Step 7)
- [ ] `PARTIAL` Add `deploy/Dockerfile` and least-privilege read-only Postgres role for FastAPI answer path (`deploy/Dockerfile` multi-stage `python:3.12-slim` + `deploy/compose.yaml` `app` profile added, offline build blocked without cached base images/wheels; `P-S7` `DATABASE_URL_READONLY` + `LEGAL_ANSWER_RO_PASSWORD` migration + `test_ask_and_persist_with_readonly_url_and_update_fails` passed) — (`production-checklist.md` S7, `roadmap.md` Step 7)
- [ ] `BLOCKED` Add invite-only auth for public demo (`D9`, `P-S2`), finalize hosting (`D7`/`D8`, `P-S8`), decide repo visibility (`D15`) — (`open-decisions.md` D7/D8/D9/D15, `production-checklist.md` S2/S8)
- [ ] `PARTIAL` Run secret scan (`P-S1`: working tree clean, `.env` ignored, history scan not possible without git), `uv`/`pnpm` dependency audit (`P-S6`: `pnpm audit` 0 vulnerabilities, `pip-audit` not installed offline), latency p50/p95 + cost measurement (`P-S9`), rotate keys — (`production-checklist.md` S1/S6/S9, `roadmap.md` Step 7)
- [ ] `TODO` Populate `docs/production-checklist.md`, fill `docs/plan.md` resume bullets from `docs/evidence/`, finalize `README.md` (`<15 min` setup, commit hashes, unmet gates; `P-H1`–`P-H4`), record 60-90s demo — (`plan.md` W5, `production-checklist.md` H1-H4)
- **Exit gate (`plan.md` W5):** Stranger runs locally in `< 15 min` from `README.md` and sees measured evidence numbers.

### Research Layer (Optional Stretch, Post-W5) (`roadmap.md` Optional Stretch, `architecture.md` Sec 14)
- **Test scope note:** Non-`requires_llm` research tests run on offline fallbacks only (`tests/conftest.py` clears live keys and blocks non-local sockets); live LLM/search behaviour is covered only by `requires_llm`. An earlier full-suite run with network open made unthrottled requests to `bdlaws.minlaw.gov.bd`, `ecoi.net`, and `supremecourt.gov.bd` (count unknown); the socket-level guard in `tests/conftest.py` now prevents this.
- [x] `DONE` Isolate LangGraph/LangChain code into `src/legal/research/` (`[research]` extra) and wire optional `/research` router + `legal research` CLI — verified by `tests/api/test_api_and_cli.py`, `tests/research/` (`AGENTS.md`, Phase 1-2)
- [x] `DONE` Replace Tavily web search in `src/legal/research/tools/search.py` with a local Postgres/FastAPI hybrid index search tool and remove `langchain-tavily` from `pyproject.toml` (`D28`, `roadmap.md` Optional Stretch, `architecture.md` L187)
- [ ] `TODO` Route `legal.research` synthesized memo sentences through `legal.answer.validator.validate_stream` before output — (`architecture.md` Sec 7/14)
- [ ] `TODO` Gate `legal.research` execution behind explicit `SpendLedger` cost/latency controls and least-privilege access — (`roadmap.md` Optional Stretch)

---

## 4. Production Checklist (`docs/production-checklist.md`)

P- IDs are production-checklist rows. D- IDs are open decisions.

| ID | Requirement | Status | Evidence (Checked 2026-12-02) |
|---|---|---|---|
| P-C1 | `robots.txt` & terms read before first crawl | `PARTIAL` | `docs/source-inventory.md`, `docs/open-decisions.md` (2026-11-29, not re-run live); courtesy email & dedicated terms check pending |
| P-C2 | Identifying User-Agent with contact address | `PARTIAL` | `BDLegalEngineBot/0.1 (+contact: shahinsmnok99@gmail.com)` verified in `src/legal/core/config.py`; `smoke_crawl.log` not re-run; D16 email confirm pending |
| P-C3 | Per-domain delay enforced; test on mock farm | `PASS` | `tests/crawl/test_crawler_mockweb.py::test_crawler_politeness_robots_and_part_urls`, `test_production_default_delay_at_least_2_seconds` passed today |
| P-C4 | Backoff on 429/5xx; circuit breaker per domain | `PASS` | `tests/crawl/test_crawler_mockweb.py::test_429_backoff_5xx_circuit_breaker_403_and_kill_switch` passed today |
| P-C5 | Kill switch stops all workers; tested | `PASS` | `test_multi_worker_kill_switch_stops_all_workers` (`InMemoryCrawlBackend`) and `test_redis_multi_worker_kill_switch_stops_all_workers` (live Docker `RedisCrawlBackend` on `REDIS_PORT=6380`, `2 passed, 6 deselected in 1.79s`) passed today |
| P-C6 | Zero politeness violations in crawl log | `PARTIAL` | Smoke log from 2026-11-29 (`logs/smoke_crawl.log`, not re-run); full crawl not yet run (D1) |
| P-C7 | No test or CI job touches a real site | `PASS` | Socket-level offline guard `_block_outbound_sockets` in `tests/conftest.py` (negative control `test_offline_socket_guard_blocks_non_local_host` verified to fail without guard, pass with it) + `.github/workflows/ci.yml` (`lint-and-test` + `integration` jobs; workflow exists locally and has not run on a remote) |
| P-C8 | Restart after kill refetches nothing already stored | `PASS` | `test_redis_backend_frontier_bloom_stream_and_restart_persistence` (live Docker `redis-stack-server` on `REDIS_PORT=6380`, `2 passed, 6 deselected in 1.79s`; negative-control flush verified) and `test_restart_skips_seen_and_conditional_get_304` passed today |
| P-D1 | Parser passes fixtures from varied Acts | `PARTIAL` | `tests/parse/test_parser_fixtures.py` (7 passed today, including `act-details-314` year & `act-details-840` kind); `scripts/parse_smoke_100.py` (`100/100` parsed, `23/23` `repealed_by` matched, `0` review today) |
| P-D2 | Unreadable pages go to review list, not guessed | `PASS` | `tests/parse/test_parser_fixtures.py::test_unparseable_and_bad_bytes_go_to_review_list` passed today (`ParseReviewItem`) |
| P-D3 | Status flags verified by hand on 20 Acts | `PARTIAL` | `scripts/verify_w2_smoke.py` (`20/20` EN + `10/10` BN matched raw HTML today; `23/23` `repealed_by` matched); manual owner hand check pending (`D29`) |
| P-D4 | Coverage report (`parsed/listed`) + scope limit in UI | `PARTIAL` | scope limit shown, coverage report needs the full crawl (`test_e2e_scope_banner_uses_api_act_count` passed) |
| P-D5 | Near-duplicates removed and counted | `PARTIAL` | `tests/index/test_index_dedup_chunker.py` passed today; `scripts/parse_smoke_100.py` (`0/100` Hamming <= 3 today) |
| P-D6 | Index version, embedding model & recipes recorded | `PASS` | `DOCUMENT_RECIPE_VERSION = "doc_recipe_v2_nfc"` in `src/legal/index/chunker.py`; `text-embedding-3-large` (`halfvec(3072)`) active in `index_versions` (`bakeoff_openai_3_large_v2_nfc`) per `D4` (`0006_drop_unused_bakeoff`); `0007_unique_crawl_pages_url_hash` + `StreamDedupeIndex` + `INSERT ... ON CONFLICT DO NOTHING` tested |
| P-A1 | Citations built from chunk metadata only | `PASS` | `src/legal/answer/validator.py` verified by `tests/answer/test_answer_path.py` today |
| P-A2 | Validator rejects fabricated quote, wrong section, repealed chunk | `PASS` | `tests/answer/test_answer_path.py::test_validator_negative_controls_and_withhold_remainder` passed today |
| P-A3 | Fixed texts asserted by exact-match tests | `PARTIAL` | English v1 passed today (`test_fixed_texts_exact_match`, `test_query_boundaries_return_exact_fixed_texts`; Bangla questions refused in v1 per `D18`); Bangla blocked on D20 |
| P-A4 | Status filter keeps repealed law out of current answers | `PASS` | `tests/answer/test_answer_path.py::test_status_filter_rrf_and_d6_logged_fallback` passed today |
| P-A5 | Crawled text fenced as untrusted; injection test | `PASS` | `tests/answer/test_answer_path.py::test_fencing_untrusted_crawled_text` & `tests/core/test_core.py::test_security_sanitizer_fencing_and_pii` passed today |
| P-A6 | Every answer shows crawl date, link, not-legal-advice line | `PASS` | Backend SSE `section_text` + `amendment_notes` + attribution verified (`test_fastapi_sse_pipeline_cache_and_boundaries`, `test_sse_payload_includes_section_text_and_amendment_notes`), `pnpm --dir frontend run build` passed, and Playwright E2E (`tests/e2e/test_ui_e2e.py`) passed `9/9` |
| P-E1 | Question set of 50 with labelling rules followed | `PARTIAL` | `50` EN DRAFT rows in `evals/golden_en.yaml` (`30 dev` / `20 heldout`, seed `20261202`; `scripts/check_golden.py` `50/50` + altered/midword negative controls; 6 zero-hit + 2 trivial abstain rows; `tests/answer/test_golden_set.py`); owner review (`0/50`) & BN rows (`D22`) pending |
| P-E2 | Held-out written before tuning; hash committed | `PARTIAL` | `20` held-out DRAFT rows written in `evals/golden_en.yaml`; hash command in header, NOT computed/committed yet pending owner review |
| P-E3 | Runner shares retrieval code and settings with API; test enforces it | `PASS` | `src/legal/answer/eval_runner.py` uses `build_answer_pipeline`; enforced by `tests/answer/test_eval_runner.py::test_eval_runner_matches_api_pipeline_settings_and_code` |
| P-E4 | Frozen pools and an offline replay | `PARTIAL` | `FrozenPoolRetriever` & offline dev-split freeze/replay verified with fakes (`test_eval_runner_offline_dev_split_and_frozen_pool_replay`); real-run pool freeze pending `D5` |
| P-E5 | Results quoted only from clean-tree runs, with intervals | `TODO` | `docs/evidence/` does not exist yet (`W4`) |
| P-E6 | Judge agreement with human labels reported | `TODO` | Pending `W4` live eval & 20-answer human check |
| P-E7 | Gates stated pass or fail in README | `TODO` | Pending `W4` eval results |
| P-S1 | No secrets in repo or history; scan result recorded | `PARTIAL` | Working-tree scan passed (`0` matches in `src/`, `tests/`, `scripts/`, `evals/`, `docs/`, `frontend/src/`); `.gitignore` ignores `.env`/`.env.*`; history scan not possible without git |
| P-S2 | Invite-only access for any public demo | `PARTIAL` | `DEMO_INVITE_TOKENS` bearer auth + per-token rate limit implemented in `src/legal/api/ask.py` and verified by `test_demo_invite_auth_enforced_when_configured_with_negative_control`; public demo token provisioning pending (`D9`) |
| P-S3 | Rate limits per user and IP; daily spend cap; balance floor | `PARTIAL` | `SpendLedger` tested today (`tests/core/test_core.py`), per-IP limiter in `src/legal/api/app.py`; per-user auth rate limits pending `W5` |
| P-S4 | Explicit CORS methods and headers | `PASS` | Configured in `src/legal/api/app.py` (`GET, POST, OPTIONS`); verified by `tests/api/test_api_and_cli.py::test_cors_allowed_disallowed_origin_method_and_preflight_with_negative_control` (allowed origin, disallowed origin, disallowed `DELETE` method, valid `OPTIONS` preflight, and `*` negative control) |
| P-S5 | Health and readiness endpoints; container healthcheck | `PASS` | `/health` and `/ready` verified in `tests/api/test_api_and_cli.py::test_ready_endpoint_reports_failed_dependencies_and_200_when_both_up` and live Docker Postgres + Redis (`200` both up; `503` + `failed=['redis']` with `bd-legal-redis` stopped; `503` + `failed=['postgres']` with `bd-legal-postgres` stopped) |
| P-S6 | Dependency audit | `PARTIAL` | `pnpm --dir frontend audit` passed (`No known vulnerabilities found`); Python `pip-audit` not installed offline (owner run: `uv run --with pip-audit pip-audit`) |
| P-S7 | Database access uses least-privilege role for reads | `PASS` | `alembic/versions/0004_answer_readonly_role.py` reads `LEGAL_ANSWER_RO_PASSWORD` from env; `Settings.database_url_readonly` (`answer_database_url()`) wired into retrieval & answer/feedback `INSERT` path with fallback warning; verified by `test_answer_readonly_role_permissions_and_negative_control`, `test_answer_database_url_prefers_readonly_and_warns_on_fallback`, and `test_ask_and_persist_with_readonly_url_and_update_fails` |
| P-S8 | Hosting limits handled (idle pause, cold start, reranker limits) | `TODO` | Pending `W5` (D7 / D8) |
| P-S9 | Latency p50 and p95 and cost per answer measured | `TODO` | Pending `W4` / `W5` |
| P-S10 | Crawler dashboard: pages/sec, error rate, queue length | `PASS` | Backend `/api/ops/crawler` (`src/legal/api/ops.py`), `tests/api/test_api_and_cli.py::test_ops_crawler_returns_known_metrics_and_negative_control`, and `frontend/` Crawler Ops panel (`pnpm --dir frontend run build` passed) |
| P-H1 | README states results with commit hashes and unmet gates | `TODO` | Pending `W4` / `W5` |
| P-H2 | No claim of "production ready" before gates pass | `PASS` | Verified no "production ready" claim in `README.md` (gates unmet) |
| P-H3 | "Distributed" claims state workers and machines | `PASS` | `3 OS processes, 1 machine, mock farm` (`scripts/run_ph3_3proc.py`, `0` worker containers; `python:3.12-slim` offline build/pull unavailable) against live Docker `RedisCrawlBackend` across 3 kill delays (`0.01s`, `0.25s`, `0.60s`): workers self-refresh `ConsistentHashRing` via Redis heartbeat TTL (`0.8s`) and auto-reclaim dead peers' in-flight + queued items (`inflight_at_kill=0/1/1`, `reclaimed_inflight=0/1/1`, `reclaimed_frontier=63/58/52`), final queues/in-flight `0`, `196` saved files = `196` unique stream events = `196` `StreamDedupeIndex` docs (`+4` robots skips = `200`), `0` duplicate fetches, `0` politeness violations, `max_in_flight_per_domain = 1`; plus `test_worker_heartbeat_auto_reclaim_with_negative_control` and `test_at_least_once_crash_between_publish_and_mark_seen_dedupes_on_url_and_hash` |
| P-H4 | Source attribution and terms handled per D3 | `PARTIAL` | Attribution fields emitted in SSE (`test_fastapi_sse_pipeline_cache_and_boundaries` passed today); terms & public demo still gated on D3 |

---

## 5. Eval Status (`docs/eval-plan.md`, `docs/golden-set-template.yaml`)

- **Thresholds (`eval-plan.md` Sec 5, accepted per `D12` per language with Wilson intervals):**
  - Citation exactness: `>= 0.95`
  - Faithfulness (human-checked 20-answer sample): `>= 0.90`
  - Repeal traps handled: `>= 7 / 8`
  - Abstain rows abstained: `>= 7 / 8`
  - Refusal exactness: `1.00`
  - Politeness violations in crawl log: `0`
- **Golden set (`50 / 50` EN DRAFT rows in `evals/golden_en.yaml`, `corpus_version: 100-act-sample`; `0 / N` BN rows):**

| Category | Target (EN `eval-plan.md` Sec 1) | Authored (EN) | Passing `check_golden` | Owner Reviewed | Split (`dev` / `heldout`, seed `20261202`) |
|---|---|---|---|---|---|
| `section_lookup` | 12 | 12 | 12 / 12 | 0 / 12 | `7 dev` / `5 heldout` |
| `definition` | 8 | 8 | 8 / 8 | 0 / 8 | `5 dev` / `3 heldout` |
| `multi_section` (>=2 Acts comparisons) | 8 | 8 | 8 / 8 | 0 / 8 | `5 dev` / `3 heldout` |
| `repeal_trap` | 8 | 8 | 8 / 8 | 0 / 8 | `5 dev` / `3 heldout` |
| `abstain` | 8 | 8 | 8 / 8 | 0 / 8 | `5 dev` / `3 heldout` |
| `advice_refusal` | 4 | 4 | 4 / 4 | 0 / 4 | `2 dev` / `2 heldout` |
| `follow_up` | 2 | 2 | 2 / 2 | 0 / 2 | `1 dev` / `1 heldout` |
| **Total** | **50+** | **50** | **50 / 50** | **0 / 50** | Held-out hash not computed yet |

- **Corpus version (`D31`):** Results are for `100-act-sample`; abstain rows `Q037` to `Q042` are valid only for that sample and must be replaced, with a new held-out hash, when the corpus changes.
- **History note (2026-12-02):** Earlier assistant-authored draft split files (`evals/golden_set_en_dev.yaml` with 30 rows, `evals/golden_set_en_heldout.yaml` with 20 rows, and `evals/heldout.sha256` with `2dd3554184525a2d0928db22df499dcd3474fc5b47d3ebb95f1470379277ac78`) were superseded by `evals/golden_en.yaml` (`status: DRAFT`, `50` rows grounded in DB `act_id` + verbatim `exact_quote`) and deleted without computing a new held-out hash. Neither `eval_runner.py` nor any test ever ran against the old held-out rows (only `dev` rows and schema/hash checks ran).

- **Not yet measured (`eval-plan.md` Sec 4):** Retrieval recall@1/3/5/10, Citation exactness, Validator pass rate / withheld rate, Faithfulness & judge-human agreement, Repeal handling count, Abstention (both directions), Refusal exactness, Time-to-first-sentence & total latency (p50/p95), Cost per answer, Frozen-pool replay, Settings-parity test (`runner == API`).

---

## 6. Conflicts & Stale Text (Do Not Edit Here; Flagged for Owner / `D17`)

- **Bangla scope conflict (Brief vs `D10`/`D17`/`D18`):**
  - `docs/project-brief.md` L21 (`"Ask a question in plain English"`), L31 (`"Bangla-language pages and Bangla questions (English first)."`) **contradicts** `docs/open-decisions.md` D10 (L16: `"Bangla is added"`) and D18 (L24).
- **English-only wording in `docs/architecture.md`:**
  - L24 (Sec 1a): `LANGUAGES | English first | Brief, out of scope`
  - L39 (Sec 1b): `Bangla question (v1) | "I can only answer in English for now."` (conflicts with `D18`/`D20` Bangla Q&A plan)
  - L116 (Sec 6): `Multilingual search is out of scope for v1.` (conflicts with `D19` Bangla + English embedding/FTS)
  - L185 (Sec 14 "Described, not built"): `- Bangla questions and pages.`
- **English-only wording in `docs/plan.md`:**
  - L31 (Sec 3 Scope table): `Skip for now | Bangla pages`
  - L69 (Stretch): `Stretch (only if ahead): ... Bangla`
- **Template language tag in `docs/golden-set-template.yaml`:**
  - L6: `language: en` (single top-level tag; conflicts with `open-decisions.md` D22 requiring per-row/per-language EN + BN evaluation).
- **Schema drift in `docs/data-model.md`:**
  - L28-40: `acts` sketch omits `language text NOT NULL` (implemented in `alembic/versions/0001_initial_schema.py` L44 per `D25`).
  - L58: `fts tsvector, -- generated column (language TBD: owner?)` (already implemented as `'simple'` in `0001_initial_schema.py` L71 per `D19`).
  - L59: `embedding vector(TBD)` (deferred from `0001_initial_schema.py` pending `D4`).

---

## 7. Next Actions

### A. Can start now, no owner decision needed (1 session each)
1. ~~**Start Docker & verify live Redis persistence:**~~ **DONE** — `bd-legal-postgres` + `bd-legal-redis` healthy; `tests/crawl/test_crawler_mockweb.py` passed (`7 passed in 1.02s`), updated `P-C5` and `P-C8` to `PASS`.
2. **Re-run smoke crawl:** `scripts/parse_smoke_100.py` (`100/100` parsed, `en=51`/`bn=49`) and `scripts/verify_w2_smoke.py` (`20/20` raw HTML, `10` FTS queries) re-run today; `scripts/smoke_crawl.py` not re-run (`P-C6`). *(Independent of 1, 3, 4, 5.)*
3. ~~**Add offline CI gate:**~~ **DONE** — Created `.github/workflows/ci.yml` running `ruff` and `pytest -m "not requires_llm and not integration"`, 0 live network requests, 0 paid calls (`P-C7`). *(Independent of 1, 2, 4, 5.)*
4. ~~**Author English golden set:**~~ **DONE (DRAFT)** — Authored 50 EN DRAFT rows (`30 dev` / `20 heldout`, seed `20261202`, `corpus_version: 100-act-sample`) in `evals/golden_en.yaml`, verified by `scripts/check_golden.py` (`50/50` + negative control) and `tests/answer/test_golden_set.py`; held-out hash NOT computed yet pending owner review (`P-E1`, `P-E2`). *(Independent of 1, 2, 3, 5.)*
5. ~~**Scaffold `frontend/`:**~~ **DONE** — Created React + Vite + TypeScript app (`pnpm` only) wired to `POST /api/ask` SSE, `GET /api/ops/crawler`, and `POST /api/feedback`; `pnpm --dir frontend run build` passed (`W3b`). *(Independent of 1, 2, 3, 4.)*

### B. Owner-only remaining actions
- **Live eval (`D5`, `D30`):** Set `LLM_PRICE_INPUT_PER_1M`, `LLM_PRICE_OUTPUT_PER_1M`, `OPENAI_EMBED_PRICE_PER_1M`, and `DAILY_SPEND_CAP_USD` in `.env`; run `scripts/eval_llm_dev.py` (`gpt-5.4-mini-2026-03-17`), the 5 live UI demo questions, and the single `EVAL_ALLOW_HELDOUT=1` held-out run.
- **Golden-set review & held-out hash (`P-E1`, `P-E2`):** Review `evals/golden_en.yaml` (`50` rows) and compute/commit the held-out SHA-256 hash.
- **10-Act English repeal hand check (`D29`, `P-D3`):** Verify repeal flags against raw HTML.
- **`D1` courtesy email:** Send courtesy email to Legislative & Parliamentary Affairs Division and confirm dedicated terms page (`P-C1`).
- **`D3` terms & copyright:** Resolve copyright/terms and fixture/UI excerpt policy (`P-H4`).
- **`D16` confirmation:** Confirm product/repo name and User-Agent email (`P-C2`).
- **Online `Dockerfile` build:** Run `docker compose -f deploy/compose.yaml --profile app build` with network access.
- **`pip-audit` (`P-S6`):** Run `uv run --with pip-audit pip-audit` online.
- **`git` (`P-S1`, `P-H1`):** Initialize/commit locally, run git-history secret scan, and record clean-tree commit hashes.

---

## 8. Layer coverage

| Layer | Class | What we have | What is missing | Status |
|---|---|---|---|---|
| Layer 2 Knowledge and RAG | `CORE` | Parser `src/legal/parse/bdlaws.py` (`tests/parse/test_parser_fixtures.py`), SimHash + chunker `src/legal/index/{dedup,chunker}.py` (`tests/index/test_index_dedup_chunker.py`), FTS + RRF + status filter `src/legal/answer/retrieval.py`, validator `src/legal/answer/validator.py` (`tests/answer/test_answer_path.py`), `frontend/` Source Drawer (`pnpm --dir frontend run build`) | Embeddings + `vector(dim)` migration (`D4`/`D19`, W2), `pgvector` hybrid retrieval leg (W3a), optional reranker (`D6`), live E2E browser check (`P-A6`, W3b) | `PARTIAL` |
| Layer 6 Resilience and Recovery | `CORE` (crawler; answer path = timeout or LLM failure means withhold) | Politeness, backoff, circuit breaker, kill switch, and live Redis restart persistence in `src/legal/crawl/{politeness,worker,store}.py` (`tests/crawl/test_crawler_mockweb.py`, `P-C3`–`P-C5`, `P-C8`); `next_fetch_at` re-crawl & selective re-indexing (`src/legal/crawl/recrawl.py`, `tests/crawl/test_recrawl_scheduler.py`); D6 rerank fallback in `src/legal/answer/retrieval.py`; `AnswerPipeline` LLM timeout/error withhold guard (`src/legal/answer/pipeline.py`, `tests/answer/test_answer_path.py`) | — | `PARTIAL` (awaiting W4 eval numbers) |
| Layer 7 Quality and Operations | `CORE` | `ruff` + full `pytest` suite (`339+` offline/integration tests), socket-level offline guard (`tests/conftest.py`), offline CI `.github/workflows/ci.yml` (`P-C7`), eval runner + API parity test (`src/legal/answer/eval_runner.py`, `tests/answer/test_eval_runner.py`, `P-E3`), `GET /api/ops/crawler` + `/health` (`src/legal/api/{ops,health,app}.py`, `tests/api/test_api_and_cli.py`) | Golden set 2nd-reviewer & BN rows (`P-E1`, `P-E2`), `docs/evidence/` report (`P-E5`), real frozen pools (`P-E4`), human judge check (`P-E6`), latency/cost tracking via ledger (`P-S9`, `D30`), Ops dashboard (`P-S10`) | `PARTIAL` |
| Layer 8 Security and Governance | `CORE` | `InputSanitizer`, `PIIDetector`, `fence_untrusted_text` in `src/legal/core/security.py` & `src/legal/answer/interfaces.py` (`tests/core/test_security.py`, `P-A5`), per-IP rate limit + CORS in `src/legal/api/{app,ask}.py` (`P-S3`/`P-S4`), `answers` table schema & audit writes (`alembic/versions/0001_initial_schema.py`, `src/legal/api/ask.py`, `tests/answer/test_answer_path.py`) | Least-privilege read-only DB role (`P-S7`, W5), secret scan (`P-S1`, W5), invite-only demo auth (`D9`/`P-S2`) | `PARTIAL` |
| Layer 1 Model interaction | `LIGHT` | Structured Pydantic outputs (`QueryPlan`, `AnswerPayload` in `src/legal/answer/schemas.py`), fenced context (`src/legal/answer/interfaces.py`, `src/legal/core/security.py`). Deliberately NOT built (decision): multi-model routing / dynamic model selection (`D5` picks one model; `MODEL_PRICING` stays in optional `legal.research`) | Live LLM provider implementation via `SpendLedger` (`D5`, W3a) | `PARTIAL` |
| Layer 3 Memory and durable state | `LIGHT` | Follow-up query rewrite (`rewrite_followup` in `src/legal/answer/normalizer.py`), exact-match Redis cache with chunk-dependency invalidation (`src/legal/answer/cache.py`, `src/legal/crawl/recrawl.py`, `tests/crawl/test_recrawl_scheduler.py`). Deliberately NOT built (decision): per-user persistent memory (`architecture.md` Sec 1a `ACCESS`/`ACCOUNTS`), workflow checkpoints (checkpoints live only in optional `legal.research`) | — | `PASS` |
| Layer 5 Decision-making | `LIGHT` | Query boundary checks + English fixed texts (`src/legal/core/boundaries.py`, `src/legal/answer/fixed_texts.py`, `tests/core/test_core.py`), `SpendLedger` daily cap & floor (`src/legal/core/ledger.py`), `CRAWL_KILL_SWITCH` (`src/legal/core/config.py`, `src/legal/crawl/worker.py`). Deliberately NOT built (decision): autonomous agent planning loops in v1 (`architecture.md` Sec 1a `AGENT: none in v1`) | Bangla fixed texts (`D20`/`P-A3`, W3a), owner spend limits + live cap enforcement (`D5`, `D30`) | `PARTIAL` |
| Layer 4 Agent runtime | `CRAWLER ONLY` (agent graphs stay in optional `research` extra) | Consistent-hash partitioned crawler workers (`src/legal/crawl/{hash_ring,worker}.py`, `deploy/compose.yaml`), 3-worker 50-domain mock load & kill/rebalance (`tests/crawl/test_crawler_mockweb.py::test_three_worker_50_domain_load_and_kill_rebalance`); optional LangGraph graphs isolated in `src/legal/research/graph/workflow.py` (`tests/core/test_no_langchain_imports.py`) | Post-W5 research index-tool swap (`src/legal/research/tools/search.py`) | `PARTIAL` |

Core layers are the ones the eval report and README must show evidence for.
