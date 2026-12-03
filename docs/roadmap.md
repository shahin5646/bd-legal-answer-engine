# BD Legal Answer Engine — Master Roadmap & Checklist

> **Goal:** Complete the BD Legal Answer Engine to satisfy `docs/project-brief.md` and `docs/architecture.md` by building only what is missing and adapting proven utilities from the unified `src/legal/` codebase—without rebuilding what already works.

---

## 1. Current State Audit (Evaluated Against Brief & Architecture)

### Completed (Kept out of pending tasks)
- **Specification & Planning Pack (`docs/`, `AGENTS.md`, `.env.example`, `.gitignore`):** Complete architecture, crawl policy, data model sketch, eval plan, golden-set template, production checklist, open decisions, and Phase 0 prompt.
- **Earlier LangGraph Deep-Research Codebase (`src/legal/research/`):** Full multi-agent pipeline (`agents/`, `graph/`, `schemas/`, `tools/`, `validators/`) preserved as an optional `research` extra. In v1 (`AGENT: none in v1`), this stays separate and is wired as the optional "deep research" mode.

### Partially Implemented in `src/legal/research/` (Requires Adaptation / Verification Before Reuse)
| Existing Module | What Works Today | Gap / Misalignment with `bd-legal-engine` |
|---|---|---|
| `core/security.py` | `InputSanitizer` (prompt-injection patterns) & `PIIDetector` (BD phone, NID, email) | Must be wrapped for crawled HTML fencing and adapted into `bd-legal-engine` without LangChain coupling |
| `core/capability.py` | Regex boundary heuristics (foreign law, judicial prediction, physical records, tax math) | Returns diagnostic objects rather than `bd-legal-engine`'s **exact-match fixed refusal/abstain strings** (`docs/architecture.md` Sec 1b) |
| `core/cost_tracker.py` & `core/llm.py` | Token/cost tracking (`ResearchMetrics`, `MODEL_PRICING`) and `ModelVerificationCallback` (detects silent model swaps) | Callback-coupled to LangChain; lacks persistent **spend ledger file**, `SPEND_FLOOR_USD`, and `DAILY_SPEND_CAP_USD` enforcement |
| `tools/page_extractor.py` | `sanitize_search_url`, `is_search_or_pagination_url`, `is_soft_404`, `extract_text_from_html` | `fetch_page_content` spoofs `Mozilla/5.0` (**violates `crawl-policy.md`**), has no `robots.txt`/delay/backoff/conditional-GET, and lacks `bdlaws` section/footnote/repeal DOM parsing |
| `validators/currency.py` | BD statute list (`_KNOWN_BANGLADESH_STATUTES`), acronyms, draft-bill list, and "never infer in force from silence" principle | Checks currency via live Tavily web search instead of **index-time HTML repeal-notice parsing** + Postgres `acts.status` filtering |
| `validators/citation.py` | Lexical quote/citation verification against `Finding` objects | Built for research memos, not `bd-legal-engine`'s **per-sentence streaming validator** (citing `chunk_ids`, figure checks, `"section N of Act X"` metadata checks, and repealed-chunk interception) |
| `api/` (`app.py`, `routes.py`, `runner.py`) | Working Starlette ASGI + SSE event stream (`/health`, `/research/{id}/stream`) | `bd-legal-engine` specifies **FastAPI + SSE** querying Postgres/Redis directly; root `tests/` collection had referenced earlier v1 assistant, removed |

### Missing (Not Started at Phase 0 Audit)
- **Phase 0 Preflight & Fixtures:** `robots.txt`/terms verification, Act count, HTML fixtures, `docs/source-inventory.md` verified facts, chunk/cost estimates, Alembic migration sketch.
- **Infrastructure & DB (`deploy/`, `alembic/`):** Docker Compose (Postgres + `pgvector`, Redis), Alembic migrations (`crawl_pages`, `acts`, `sections`, `chunks`, `index_versions`, `answers`, `feedback`).
- **Crawler & Mock Farm (`src/legal/crawl/`, `mockweb/`):** Entirely missing.
- **Parser, Repeal Detector, SimHash & Indexer (`src/legal/parse/`, `index/`):** Entirely missing.
- **Answer Path & FastAPI SSE (`src/legal/answer/`):** Entirely missing.
- **Frontend (`frontend/`):** Entirely missing (React + Vite + TypeScript + `pnpm`).
- **Golden Eval, CI Regression Gate, 3-Worker Load Test & ETag Freshness (`evals/`, `.github/workflows/`):** Entirely missing.

---

## 2. Dependency-Ordered Implementation Roadmap

> **Order rule:** **Preflight (W0) → Infra + Shared Core (W1a) → Mock Farm + Crawler (W1b) → DB + Parser + Index (W2) → FastAPI Answer Path (W3a) → React Frontend (W3b) → Eval + CI Gate + 3-Worker Scale + Freshness (W4) → Harden & Ship (W5) → Stretch.**

### Step 0 (W0): Preflight, Real-Site Verification & Decisions *(Blocks all code)*
> Show the evidence for 'Done when', update the matching rows in `docs/production-checklist.md`, make one local commit, then wait for my approval.
- [x] **Run polite preflight requests** (`2.2s` delay, `BDLegalEngineBot/0.1 (+contact: shahinsmnok99@gmail.com)`, **23 real requests total**: 9 in Phase 0 + 10 in Phase 0b + 4 in Phase 0d, no page bodies in logs):
  - [x] Fetch `robots.txt` for `bdlaws.minlaw.gov.bd` (`200`, `Allow: /`) and `supremecourt.gov.bd` (`404`).
  - [x] Fetch `laws-of-bangladesh-chronological-index.html`; counted **1,688** unique `/act-<n>.html` links on a single 2.62 MB page (no pagination).
  - [x] Fetch `act-details-{367,1001,209,430}.html` (no `?lang=`); verified server-rendered `UTF-16` HTML, absent `ETag`/`Last-Modified` headers, `div.row.lineremoves` / `div.txt-head` / `div.txt-details` / `span.footnote` / `section.bt-act-repealed` selectors, and English+Bangla repeal clauses.
  - [x] Save trimmed UTF-8 excerpts + `tests/fixtures/MANIFEST.md` (do **not** commit fixtures until D3 is confirmed).
- [ ] **Lock W0 specs & owner sign-off**:
  - [x] Update `docs/source-inventory.md` with verified facts and check date (`2026-11-29`).
  - [x] **D1 / D3 (Terms of use):** Owner reads `bdlaws.minlaw.gov.bd` terms of use in a browser and confirms D1 & D3. *(Confirmed 2026-11-29: no terms found; raw pages & fixtures stay uncommitted.)*
  - [ ] **D17 (Owner action):** Owner updates `docs/project-brief.md` to include Bangla, then directs updates to `docs/architecture.md` (Sec 1a, 1b, 6) and `docs/golden-set-template.yaml`.
  - [ ] Resolve W0 decisions in `docs/open-decisions.md`: **D1** (pending terms), **D2** (delay & cap), **D3** (excerpt/copyright terms), **D11** (canonical URL: `act-details-<n>`), **D13** (coverage target), **D16** (confirm name & User-Agent email), and **D18** (confirm Bangla staging).
  - [x] Sign off `docs/crawl-policy.md`. *(Signed off 2026-11-29 at 2.2s.)*
  - [ ] Record final chunk/cost estimate in `docs/plan.md` once D4/D13/D19 are confirmed.
  - [ ] Approve the Phase 0 plan & Alembic migration sketch before starting Step 1 (W1a).

---

### Step 1 (W1a): Infra, Package Layout & Reusable Core Extraction *(Depends on Step 0)*
> Show the evidence for 'Done when', update the matching rows in `docs/production-checklist.md`, make one local commit, then wait for my approval.
- [x] **Environment & Docker infrastructure**:
  - [x] Confirm `.gitignore` covers `.env`, `/data/raw/*`, `/data/parsed/*`, `/data/ledger/*`, `evals/results/` *(historical note: originally nested under `bd-legal-engine`, unified at workspace root)*.
  - [x] Create `deploy/compose.yaml` with **Postgres (`pgvector`)**, **Redis** (with Bloom support or module), and health checks.
  - [x] Scaffold `pyproject.toml` with `uv` (Python 3.12+); add each dependency in the milestone that needs it, after I approve it, and create local `.env` from `.env.example`.
- [x] **Extract & adapt reusable utilities from `src/legal/research/`** (do not rewrite from scratch):
  - [x] Port/adapt plain URL canonicalisation and soft-404 logic from `tools/page_extractor.py` (strip out `Mozilla/5.0` spoofing).
  - [x] Port/adapt `InputSanitizer` and `PIIDetector` from `core/security.py` for query sanitization and untrusted crawled HTML fencing.
  - [x] Port boundary patterns from `core/capability.py` (map boundary hits to `docs/architecture.md` Sec 1b fixed texts).
  - [x] Port/adapt model-swap verification from `core/llm.py` and use only prices I supply (D5/D6) into a persistent **spend ledger** enforcing `SPEND_FLOOR_USD` and `DAILY_SPEND_CAP_USD`; the spend ledger refuses paid calls until the owner sets prices.

---

### Step 2 (W1b): Synthetic Mock Farm & Crawler Core *(Depends on Step 1)*
> Show the evidence for 'Done when', update the matching rows in `docs/production-checklist.md`, make one local commit, then wait for my approval.
- [x] **Build synthetic mock site farm (`mockweb/`):**
  - [x] Serve ~50 synthetic domains with invented names only (never real site names).
  - [x] Simulate `robots.txt` disallow & `Crawl-delay`, slow responses, `429` & `5xx` errors, redirects, near-duplicate print views, and an instruction-injection mock page.
- [x] **Build crawler core (`src/legal/crawl/`):**
  - [x] Domain allow-list guard + consistent-hash ring (virtual nodes) mapping domains to worker IDs; check that `act-<n>/part-<m>.html` URLs are not caught by the pagination filter.
  - [x] Redis sorted-set URL frontier per partition (priority: index pages → Acts → re-crawls).
  - [x] `robots.txt` cache with TTL + per-domain token bucket (`>= 2s` or larger `Crawl-delay`, max 1 in-flight per domain).
  - [x] Async `httpx` fetcher with identifying `User-Agent`, timeouts, and `If-None-Match` / `If-Modified-Since` conditional GET (`304` handling).
  - [x] Capped exponential backoff on `429`/`5xx`, per-domain circuit breaker (15-min pause after 5 consecutive failures), and hard stop on `403`/block.
  - [x] `CRAWL_KILL_SWITCH=true` check stopping workers within one request.
  - [x] URL-seen Bloom filter (Redis) + raw page store keyed by URL hash (gitignored).
  - [x] Redis Streams (`MAXLEN`) backpressure queue between fetch and parse stages.
  - [x] Structured crawl logger (URL, status, delay, bytes, worker ID, decision — **never** page bodies) + crawler metrics counters.
- [ ] **Verify W1 ("Done when")**:
  - [x] Mock-farm + Redis pytest suite proves: `<= 1` request per delay window per domain (and production default delay `>= 2.0s`), `robots.txt` disallow honoured, kill/restart refetches nothing stored (via `RedisCrawlBackend` + `RawPageStore`), `429`/`5xx` trigger backoff & circuit breaker, conditional GET proven on the mock farm only (on the real site freshness uses `content_hash`), multi-worker `CRAWL_KILL_SWITCH=true` stops all workers.
  - [ ] Run a **100-Act smoke crawl before the full crawl** *(done 2026-11-29: 102 requests, 0 violations, min gap `2.446s`)*, then complete the real crawl of the W0 coverage target with **0 politeness violations** *(full crawl pending courtesy email per D1)*.

---

### Step 3 (W2): Postgres Schema, Statute Parser, Dedup & Hybrid Index *(Depends on Step 2)*
> Show the evidence for 'Done when', update the matching rows in `docs/production-checklist.md`, make one local commit, then wait for my approval.
- [ ] **Resolve W2 decisions (`docs/open-decisions.md`)**:
  - [ ] **D4 & D19:** Multilingual embedding model (Bangla + English) + identical `document_recipe` and `query_recipe` (including Unicode normalisation and Bangla-to-Arabic digit mapping).
  - [ ] **D8:** Postgres hosting strategy (local Compose + production host without free-tier pause).
- [ ] **Database & Alembic migrations (`alembic/`):**
  - [x] Create and apply migration for `crawl_pages`, `acts` (include `language` column), `sections`, `chunks` (`tsvector` generated column using `simple` + `english` FTS test per D19 + `vector(dim)`), `index_versions`, `answers`, `feedback`. *(Applied `0001_initial_schema` with `simple` FTS; `vector(dim)` column & HNSW index deferred until D4.)*
  - [ ] Create HNSW index on `chunks.embedding` (cosine), GIN index on `chunks.fts`, and B-tree indexes on `acts.status` and `chunks.act_id`. *(GIN + B-tree indexes created; HNSW deferred until D4.)*
- [x] **Parser & repeal detector (`src/legal/parse/`):**
  - [x] Parse `bdlaws` HTML into `acts` (`title`, `act_no`, `year`, `enacted_on`, `kind`, **`language` detected from body text script per D25**), preamble, ordered `sections` (`number`, `heading`, `body`), and section-attached footnote `amendment_notes`.
  - [x] Implement W0-verified English & Bangla repeal-notice detector setting `repeal_notice_found` (`status_evidence`, **`repealed_by` matched by year and Act number from the banner text per D24**) or `no_repeal_notice_found` (never infer "in force").
  - [x] Route unparseable pages to a review list (fail loudly, never guess).
- [ ] **Dedup & hybrid indexer (`src/legal/index/`):**
  - [x] Exact `content_hash` check + **SimHash** near-duplicate detection (collapsing print views / legacy site via D11 canonical rule) and record duplicate count.
  - [x] Section chunker (1 chunk per section; split long sections by subsection with `part_index`; prepend Act title, year, Act no, section no, heading per `document_recipe`).
  - [ ] Write active `index_versions` row; compute embeddings through spend ledger and upsert chunks.
- [ ] **Verify W2 ("Done when")**:
  - [x] Parser tests pass on all W0 fixtures.
  - [ ] Coverage report printed (`parsed Acts / listed Acts`). *(Smoke: `100 of 100` parsed; full `1,688`-Act report pending full crawl.)*
  - [x] Repeal status flags verified by hand on **20 Acts**. *(20 of 20 matched raw HTML via `scripts/verify_w2_smoke.py`.)*
  - [x] Duplicate removal count reported. *(`0 of 100` near-duplicates at Hamming <= 3 via `scripts/parse_smoke_100.py`.)*
  - [ ] 10 smoke queries return sensible sections from both FTS and `pgvector` search. *(10 FTS-only smoke queries run via `scripts/verify_w2_smoke.py`; `pgvector` pending D4.)*

---

### Step 4 (W3a): FastAPI Answer Path, Pydantic Schemas, Sentence Validator & Cache *(Depends on Step 3)*
> Show the evidence for 'Done when', update the matching rows in `docs/production-checklist.md`, make one local commit, then wait for my approval.
- [ ] **Resolve W3 decisions (`docs/open-decisions.md`)**:
  - [ ] **D5:** LLM provider & model.
  - [x] **D6:** Reranker provider/model (with fallback behavior). *(RRF only for now, with logged fallback path.)*
  - [x] **D12:** Confirm or adjust evaluation gate thresholds in `docs/eval-plan.md`. *(Accepted proposed gates, applied per language with Wilson intervals.)*
- [ ] **Prompts, Pydantic schemas & fixed texts (`src/legal/answer/`):**
  - [x] Version-control system prompts in code at low temperature (`0.0–0.2`), fencing retrieved chunk text as untrusted data. *(Minimal `LLMProtocol`/`EmbedderProtocol` interfaces + `ANSWER_PATH_VERSION="w3a_v1"`; no provider code yet.)*
  - [x] Define strict Pydantic schemas for: (1) query planner targets (Acts, sections, refusal/Bangla intent) and (2) structured LLM answer sentences (`sentence_text`, `cited_chunk_ids`) so malformed outputs fail fast.
  - [ ] Implement exact-match fixed texts (`docs/architecture.md` Sec 1b) in English first, then **D20** Bangla fixed texts (written and approved by a Bangla reader). *(English v1 done and tested; Bangla waits for D20.)*
- [ ] **Retrieval, rerank, sentence validator & cache**:
  - [x] Query normaliser & follow-up rewriter (resolving recent turns into standalone query; apply D19 Unicode/digit normalisation).
  - [x] Multi-target planner resolving named Acts against the `acts` table and retrieving per named Act/section so multi-Act comparisons are balanced. *(Implemented in `PostgresFTSRetriever`.)*
  - [ ] Hybrid search (Postgres FTS `simple`/`english` + `pgvector` cosine using exact `query_recipe` from `index_versions`) fused via Reciprocal Rank Fusion (RRF). *(FTS + RRF implemented; `pgvector` pending D4.)*
  - [x] Status filter excluding `repeal_notice_found` chunks unless the query specifically asks about the repeal/repealed law.
  - [x] Reranker with logged fallback to RRF order on error/rate-limit.
  - [x] **Per-sentence streaming validator** (withholds failed sentence and remainder of answer):
    - [x] Requires `>= 1` cited `chunk_id` per sentence.
    - [x] Verifies every quoted phrase appears verbatim in a cited chunk in its own language (whitespace-normalized, never translated — **D21**).
    - [x] Verifies every `"section N of Act X"` reference matches cited chunk metadata.
    - [x] Verifies every figure (year, amount, period) appears in a cited chunk after Bangla-to-Arabic digit normalisation (**D21**).
    - [x] Intercepts any cited chunk from a repealed Act with the repeal notice.
  - [ ] **D23:** Label English answers built from Bangla chunks `"English summary not validated, see the Bangla text"` and show the Bangla quote.
  - [ ] **Bangla Q&A stage (D18, after English W3 works):** Enable Bangla queries answered in Bangla prose (**D21**) while keeping statutory quotes verbatim in the cited chunk's language.
  - [x] Build citation payloads from **chunk metadata only** (Act, year, Act no, section, crawl date, source URL).
  - [x] Redis exact query cache keyed on `(question_norm, index_version, answer_path_version)`.
- [x] **FastAPI SSE server**:
  - [x] Streaming `POST /api/ask` (SSE events for validated sentences, citations, repeal status, crawl date, not-legal-advice line), `POST /api/feedback`, `GET /api/ops/crawler` (metrics), `GET /health`, `GET /ready`.
  - [x] Per-user / per-IP rate limits + explicit CORS (`ALLOWED_ORIGINS`, methods, headers).
- [ ] **Verify W3a**:
  - [ ] 5 demo questions return accurate streamed answers with exact section citations. *(Fake-LLM SSE flow verified; 5 live demo questions pending D5.)*
  - [x] Pydantic schema tests fail fast on malformed payloads.
  - [x] Validator negative controls catch a fabricated quote, wrong section, wrong figure, and repealed chunk; mock-page prompt-injection test does not hijack output.
  - [x] Fixed texts pass exact-match tests; repeated identical query hits Redis cache.

---

### Step 5 (W3b): Frontend Web App (`frontend/`) *(Depends on Step 4 API contract)*
> Show the evidence for 'Done when', update the matching rows in `docs/production-checklist.md`, make one local commit, then wait for my approval.
- [ ] **Scaffold `frontend/` using `pnpm` only** (React + Vite + TypeScript).
- [ ] **Implement answer & citation UI**:
  - [ ] Search bar + recent follow-up context + clear coverage scope banner (Bangladesh Bangla-enacted and English-enacted Acts, Ordinances, and President's Orders are covered; regulations, purely amending laws, court judgments, and personal legal advice are not).
  - [ ] SSE stream renderer displaying validated sentences incrementally and cleanly handling withheld/abstained/refused states.
  - [ ] Clickable inline citations (`[Act, Sec N]`) opening a **Source Drawer** showing full section text, amendment footnotes, **repeal status badge** (`Repeal notice found` vs `No repeal notice found as of <crawl_date>`), and external link to `bdlaws.minlaw.gov.bd`.
  - [ ] Persistent **"Not legal advice"** disclaimer and crawl date on every answer + thumbs up/down feedback wired to `POST /api/feedback`.
- [ ] **Verify W3b**:
  - [ ] Type-check/build passes (`pnpm build`), and end-to-end local flow streams answers, opens source drawer citations, and displays repeal/crawl-date metadata.

---

### Step 6 (W4): Golden Evaluation, Offline CI Gate, 3-Worker Rebalance & Freshness *(Depends on Steps 2–5)*
> Show the evidence for 'Done when', update the matching rows in `docs/production-checklist.md`, make one local commit, then wait for my approval.
- [ ] **Golden Dataset (`evals/`, English + Bangla per D22):**
  - [ ] Author 50+ questions per `docs/eval-plan.md` & `docs/golden-set-template.yaml`: 12 section lookup, 8 definition, 8 multi-section, 8 repeal traps, 8 abstain, 4 advice refusal, 2 follow-up, adding Bangla rows across categories.
  - [ ] Split into **dev** and **held-out** (including Bangla in held-out) *before* tuning; commit the held-out SHA-256 hash; have a Bangla-reading second reviewer check rows.
- [ ] **Eval Runner & Live Evaluation**:
  - [ ] Share exact retrieval, rerank, and validation functions/settings with FastAPI (add test failing if settings diverge).
  - [ ] Approve cost plan in spend ledger; run dev + held-out eval; freeze retrieval pools after the first real run.
  - [ ] Run LLM-as-a-judge faithfulness on a sample + human review on 20 answers (report judge-human agreement).
  - [ ] Commit summary report to `docs/evidence/` (per-language English and Bangla results reported separately per **D22**, counts, Wilson intervals, failure table, p50/p95 time-to-first-sentence & total latency, cost/answer, gate pass/fail).
- [ ] **Offline CI Regression Gate (`.github/workflows/`)**:
  - [ ] On every PR: run `ruff`, `pytest` (crawler mock-farm tests, parser fixtures, Pydantic schema fail-fast, fixed-text exact-match, validator negative controls, prompt-injection test), and **offline dev-split replay** from frozen pools.
  - [ ] Guarantee **0** live network requests and **0** paid API calls in CI.
- [ ] **3-Worker Partitioning & Mock Load Test**:
  - [ ] Configure 3 crawler workers in `deploy/compose.yaml` against `mockweb/` (50 domains).
  - [ ] Kill 1 worker mid-crawl and verify consistent-hash rebalancing with **0 politeness violations**.
  - [ ] Commit load-test metrics (pages/sec, error rate, queue length) and build the **Crawler Ops Dashboard** view in `frontend/` wired to `/api/ops/crawler`.
- [ ] **Freshness Re-Crawl & Cache Invalidation**:
  - [ ] Implement `next_fetch_at` scheduling using `ETag`/`Last-Modified` where present, otherwise `content_hash`.
  - [ ] Verify unchanged mock pages (`304`/same hash) do not re-index, while changed pages re-index, bump chunk version, and invalidate affected Redis cache entries.

---

### Step 7 (W5): Production Hardening & Release *(Depends on Step 6)*
> Show the evidence for 'Done when', update the matching rows in `docs/production-checklist.md`, make one local commit, then wait for my approval.
- [ ] **Resolve W5 decisions (`docs/open-decisions.md`)**: **D7** (hosting), **D9** (invite-only demo auth), **D15** (repo visibility).
- [ ] **Security & operational hardening**:
  - [ ] Configure least-privilege read-only Postgres role for the FastAPI answer service.
  - [ ] Enable invite-only auth for any public demo with rate limits, spend floor, and daily spend cap active.
  - [ ] Run git-history secret scan and `uv` / `pnpm` dependency audits; rotate dev/eval API keys.
  - [ ] Populate every row in `docs/production-checklist.md` with verified `PASS`/`PARTIAL`/`FAIL` status and evidence paths.
- [ ] **Final Documentation & Demo**:
  - [ ] Write `README.md` case study with `< 15 min` local setup instructions and **only measured numbers** (commit hashes, worker/machine count, unmet gates if any).
  - [ ] Fill resume bullets in `docs/plan.md` from committed `docs/evidence/` files.
  - [ ] Record 60–90s product demo.

---

### Optional Stretch (Post-W5 Only): Connect Existing LangGraph Pipeline
- [ ] Adapt `src/legal/research/` deep-research graph (`agents/`, `graph/`) to use the Postgres/FastAPI hybrid index as its search tool instead of Tavily web search, exposing an optional "Deep Research" mode behind explicit cost/latency controls.
