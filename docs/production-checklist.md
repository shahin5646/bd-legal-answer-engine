# Production checklist

Status of every requirement. Use PASS, PARTIAL, FAIL, UNKNOWN or N/A. A PASS needs a test result, a file path or a metric in the Evidence column. All rows start as UNKNOWN because nothing is built yet.

Last reviewed: not yet. Reviewer: TBD: owner?

## Crawl safety

| ID | Requirement | Status | Evidence |
|---|---|---|---|
| C1 | `robots.txt` and terms read and recorded for every source before the first crawl | PASS | `docs/source-inventory.md` & `docs/open-decisions.md` (D1/D3, 2026-11-29): `bdlaws` `robots.txt` (`200`, `Allow: /`), owner browser check (no terms found), `docs/crawl-policy.md` signed off; `supremecourt.gov.bd` out of scope |
| C2 | Identifying User-Agent with a contact address | PASS | `BDLegalEngineBot/0.1 (+contact: shahinsmnok99@gmail.com)` in `Settings` / `.env`, sent on all 102 smoke-crawl requests (`logs/smoke_crawl.log`) |
| C3 | Per-domain delay enforced; test on the mock farm | PASS | `tests/crawl/test_crawler_mockweb.py::test_crawler_politeness_robots_and_part_urls` & `test_production_default_delay_at_least_2_seconds` (`>= 2.0s` default) |
| C4 | Backoff on 429 and 5xx; circuit breaker per domain | PASS | `tests/crawl/test_crawler_mockweb.py::test_429_backoff_5xx_circuit_breaker_403_and_kill_switch` |
| C5 | Kill switch stops all workers; tested | PASS | `tests/crawl/test_crawler_mockweb.py::test_multi_worker_kill_switch_stops_all_workers` (`w0`/`w1`/`w2` via `CRAWL_KILL_SWITCH=true`) & `test_429_backoff_5xx_circuit_breaker_403_and_kill_switch` |
| C6 | Zero politeness violations in the crawl log | PARTIAL | Smoke only (2026-11-29): 102 of 102 requests in `logs/smoke_crawl.log`, smallest gap `2.446s` (`>= 2.2s`), 0 violations; full crawl pending |
| C7 | No test or CI job touches a real site | PASS | `tests/core/test_core.py`, `tests/crawl/test_crawler_mockweb.py` (offline/local Docker only); CI workflow pending W4 |
| C8 | Restart after a kill refetches nothing already stored | PASS | `tests/crawl/test_crawler_mockweb.py::test_redis_backend_frontier_bloom_stream_and_restart_persistence` (`RedisCrawlBackend` + `RawPageStore` restart) & `test_restart_skips_seen_and_conditional_get_304` |

## Data correctness

| ID | Requirement | Status | Evidence |
|---|---|---|---|
| D1 | Parser passes fixtures from varied Acts | PASS | `tests/parse/test_parser_fixtures.py` (5 passed on Phase 0d fixtures `367`, `1001`, `209`, `430`) & `100 of 100` smoke Acts via `scripts/parse_smoke_100.py` |
| D2 | Unreadable pages go to a review list, not guessed | PASS | `tests/parse/test_parser_fixtures.py::test_unparseable_and_bad_bytes_go_to_review_list` (`ParseReviewItem` on nav-only HTML & invalid UTF-16); `0 of 100` smoke Acts unparseable |
| D3 | Status flags verified by hand on 20 Acts | PASS | `scripts/verify_w2_smoke.py`: 20 of 20 smoke Acts (10 `repeal_notice_found`, 10 `no_repeal_notice_found`) verified against raw HTML `section.bt-act-repealed` (`repealed_by` matched on 9 of 10 repealed in sample, 22 of 23 overall) |
| D4 | Coverage report: parsed over listed Acts, with the scope limit stated in the UI | PARTIAL | Smoke coverage `100 of 100` parsed (`0` review-list); full `1,688`-Act crawl & UI scope banner pending |
| D5 | Near-duplicates removed and counted | PASS | `src/legal/index/dedup.py` (64-bit 3-shingle SimHash + D11 canonical rank, tested in `tests/index/test_index_dedup_chunker.py`); `0 of 100` near-duplicates (Hamming <= 3) in smoke set via `scripts/parse_smoke_100.py` |
| D6 | Index version, embedding model and text recipes recorded | PARTIAL | `DOCUMENT_RECIPE` formalized in `src/legal/index/chunker.py` (`tests/index/test_index_dedup_chunker.py`); `embedding_model`, `query_recipe`, and `index_versions` row pending D4/D19 |

## Answer safety

| ID | Requirement | Status | Evidence |
|---|---|---|---|
| A1 | Citations built from chunk metadata only | PASS | `src/legal/answer/validator.py` builds `CitationMetadata` from Postgres/chunk metadata only (`tests/answer/test_answer_path.py`) |
| A2 | Validator rejects a fabricated quote, a wrong section and a repealed chunk | PASS | `tests/answer/test_answer_path.py::test_validator_negative_controls_and_withhold_remainder` (rejects fabricated quote, wrong section, wrong figure, and repealed chunk, withholding remainder) |
| A3 | Fixed texts asserted by exact-match tests | PASS | `tests/answer/test_answer_path.py::test_fixed_texts_exact_match` & `tests/core/test_core.py::test_query_boundaries_return_exact_fixed_texts` (English v1; Bangla waits for D20) |
| A4 | Status filter keeps repealed law out of current answers | PASS | `src/legal/answer/retrieval.py::apply_status_filter` (`tests/answer/test_answer_path.py::test_status_filter_rrf_and_d6_logged_fallback`) |
| A5 | Crawled text fenced as untrusted; injection test with a mock page | PASS | `build_fenced_context` (`<statute_text untrusted="true">`) tested in `tests/answer/test_answer_path.py::test_fencing_untrusted_crawled_text` & `tests/core/test_core.py::test_security_sanitizer_fencing_and_pii` |
| A6 | Every answer shows the crawl date, a link to the original and the not-legal-advice line | PARTIAL | SSE `sentence` citations carry `crawled_at` + `source_url` and `done` carries `not_legal_advice` (`tests/answer/test_answer_path.py::test_fastapi_sse_pipeline_cache_and_boundaries`); frontend UI display pending W3b |

## Evaluation

| ID | Requirement | Status | Evidence |
|---|---|---|---|
| E1 | Question set of 50 with labelling rules followed | UNKNOWN | |
| E2 | Held-out written before tuning; hash committed | UNKNOWN | |
| E3 | Runner shares retrieval code and settings with the API; test enforces it | UNKNOWN | |
| E4 | Frozen pools and an offline replay | UNKNOWN | |
| E5 | Results quoted only from clean-tree runs, with intervals | UNKNOWN | |
| E6 | Judge agreement with human labels reported | UNKNOWN | |
| E7 | Gates stated pass or fail in the README | UNKNOWN | |

## Security and operations

| ID | Requirement | Status | Evidence |
|---|---|---|---|
| S1 | No secrets in the repo or history; scan result recorded | UNKNOWN | |
| S2 | Invite-only access for any public demo | UNKNOWN | |
| S3 | Rate limits per user and IP; daily spend cap; balance floor | PARTIAL | `SpendLedger` in `src/legal/core/ledger.py` tested (`tests/core/test_core.py`); per-user/IP rate limits pending W3 |
| S4 | Explicit CORS methods and headers | PASS | `src/legal/api/app.py` (`CORSMiddleware` with explicit `GET, POST, OPTIONS` and `Content-Type, Authorization`) |
| S5 | Health and readiness endpoints; container health check | PASS | `GET /health`, `GET /ready` in `src/legal/api/app.py` (`tests/answer/test_answer_path.py::test_fastapi_sse_pipeline_cache_and_boundaries`); Docker healthchecks in `deploy/compose.yaml` |
| S6 | Dependency audit | UNKNOWN | |
| S7 | Database access uses a least-privilege role for reads | UNKNOWN | |
| S8 | Hosting limits handled (idle pause, cold start, reranker limits) | UNKNOWN | |
| S9 | Latency p50 and p95 and cost per answer measured | UNKNOWN | |
| S10 | Crawler dashboard: pages per second, error rate, queue length | UNKNOWN | |

## Honesty

| ID | Requirement | Status | Evidence |
|---|---|---|---|
| H1 | README states results with commit hashes and the unmet gates | UNKNOWN | |
| H2 | No claim of "production ready" before the gates pass | UNKNOWN | |
| H3 | "Distributed" claims state workers and machines | UNKNOWN | |
| H4 | Source attribution and terms handled as decided in D3 | UNKNOWN | |
