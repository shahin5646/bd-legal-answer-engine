# Plan: BD Legal Answer Engine

This plan turns the architecture into milestones, each with a check that can fail and a number you can put on a resume. It is the student edition plus a few industry features that have a real use here. It builds on `architecture.md`.

## 1. What "done" proves

| Claim the project makes | Built in | Evidence you record |
|---|---|---|
| Polite, restartable crawler | W1 | Zero politeness violations in the log; restart after a kill refetches nothing already stored |
| Correct parsing and repeal detection | W2 | Parser passes fixtures; status flags verified by hand on 20 Acts; duplicates removed counted |
| Cited, validated, streamed answers | W3 | Validator negative controls reject fabricated quotes and wrong sections; fixed texts exact-match |
| Measured accuracy | W4 | Evaluation of 50 questions with intervals and a failure table |
| Partitioned workers and a dashboard | W4 | Rebalance after a worker is killed; pages per second, error rate and queue length from the mock farm |
| Freshness | W4 | Unchanged page costs no re-index; a changed page re-indexes and invalidates its cache entries |

## 2. Resume bullets (fill with measured values only)

- Built an answer engine over Bangladesh statutes with its own async crawler (robots.txt, per-domain politeness, Bloom-filter dedup) and hybrid search.
- Detected repeal notices at index time; answered with **X%** citation exactness and **Y%** correct handling of repeal traps on a 50-question evaluation.
- Partitioned crawl workers by consistent hashing and sustained **N** pages per second with zero politeness violations on a 50-domain synthetic load test.
- Removed **Z%** of pages as near-duplicates with SimHash (print views and a legacy site).
- Served answers at **P** s p95 with a query cache and a sentence validator.

Do not state a figure the evidence files do not show. Say how many workers ran on how many machines.

## 3. Scope

| Include | Skip for now |
|---|---|
| Async crawler with frontier, robots.txt, per-domain delay, Bloom filter | Several real machines |
| Parser with section chunks and repeal status | Bangla pages |
| Hybrid search, rerank, validated streamed answers | Judgments (stretch) |
| Three partitioned workers, mock site farm, load test | Kafka, OpenSearch, Qdrant |
| SimHash, exact cache, crawler dashboard, re-crawl by ETag | Alerts, deep research, semantic cache |

## 4. Milestones

Sizes for one person working full time: **S** about 1 to 2 days, **M** 3 to 5 days, **L** about 1 to 2 weeks. Re-estimate after W1.

**W0: Preflight and decisions (S)**
- Run Phase 0 (`phase0-prompt.md`): read `robots.txt` and terms, count the Acts, save fixtures, check the raw HTML, estimate chunks and cost.
- Fill `crawl-policy.md` and `source-inventory.md` with verified facts. Resolve decisions D1, D2, D3, D10, D11, D13 and D16 in `open-decisions.md`; the rest are due in the milestone shown there.
- *Done when:* the owner signs the crawl policy, the Act count and a coverage target are written down, and the fixtures exist. If `robots.txt` or terms forbid automated access, stop here and choose another source.

**W1: Crawler core and mock farm (M)**
- Frontier, async fetcher, robots cache, token bucket, conditional GET, backoff, circuit breaker, kill switch, Bloom filter, raw store, metrics.
- The mock site farm with failure modes.
- *Done when:* tests on the mock farm prove at most one request per delay window per domain, `robots.txt` disallow is honoured, a killed crawler resumes without refetching, 429 and 5xx trigger backoff, and the kill switch stops all workers. A real crawl of the coverage target completes with zero politeness violations.

**W2: Parse and index (M)**
- Act parser, status detector, section chunks, SimHash and canonical choice, embeddings, Postgres tables and indexes, index version record.
- *Done when:* the parser passes all fixtures; a coverage report shows parsed Acts over listed Acts; status flags are checked by hand on 20 Acts; the duplicate count is reported; 10 smoke queries return sensible sections from full-text and vector search.

**W3: Answer path (M)**
- Versioned low-temperature prompts, Pydantic structured outputs (planner targets and answer sentences with `chunk_ids`), rewrite, plan, hybrid search with fusion, status filter, rerank, answer generation, sentence validator, fixed texts, SSE API, a basic UI, exact cache, rate limits, spend guards.
- *Done when:* five demo questions return correct section citations; Pydantic schema tests fail fast on malformed output; validator tests include negative controls (a fabricated quote, a wrong section, a repealed chunk) and all are caught; fixed texts pass exact-match tests; a repeated question is served from cache.

**W4: Evaluation, distribution and freshness (L)**
- Build the 50-question set (`eval-plan.md`), run it, write the failure table. Add an offline CI regression gate (tests, validator negative controls, fixed-text checks, and frozen dev-split pool replay).
- Run three workers, kill one and show the rebalance. Run the load test on the mock farm. Add the crawler dashboard.
- Add re-crawl scheduling from ETag and content hash, with cache invalidation.
- Observed 2026-11-29: `ETag` and `Last-Modified` headers were absent (`None`) on all 4 sampled `bdlaws.minlaw.gov.bd` Act pages. Freshness uses `content_hash` where these headers are absent.
- *Done when:* the evaluation report exists with intervals and unmet gates stated; the offline CI regression gate runs cleanly without live sites or paid API calls; the rebalance and load-test numbers are committed; a changed mock page re-indexes and clears its cache entries, and an unchanged page does not.

**W5: Ship (S to M)**
- Deploy with invite-only access and the spend cap on. Write the README case study. Record a 60 to 90 second demo. Fill the resume bullets from the evidence files. Rotate keys.
- *Done when:* a stranger can open the README, run the project locally in under 15 minutes, and see the real numbers.

**Stretch (only if ahead):** Supreme Court bulletins, Bangla, alerts, deep research reusing the earlier LangGraph pipeline, a semantic cache with measured false hits.

## 5. Budget

Estimate in W0 from the real chunk count and write it here. Keep every paid call in the spend ledger. A full evaluation run needs an approved plan with its cost first.

| Item | Estimate |
|---|---|
| Embedding the corpus | TBD: owner? (count chunks first) |
| Evaluation run (answers plus judge sample) | TBD: owner? |
| Reranker | TBD: owner? (trial keys are limited to evaluation) |
| Hosting | TBD: owner? |

## 6. Risks

| Risk | Handling |
|---|---|
| Sites are slow, unstable, or block foreign addresses | Test from the deploy region in W0. Cache raw pages. Never retry in a tight loop |
| `robots.txt` or terms forbid crawling | Decide in W0. Stop and pick another source |
| Wrong legal answers | Validator, status filter, not-legal-advice line, link to the original |
| Parser breaks on unusual pages | Fixtures from varied Acts, a review list for pages it cannot read |
| Scope creep | The skip list is a commitment |
| "Distributed" overclaim | Report workers and machines exactly |
| Small evaluation set | Report intervals; mark one-question gaps "not demonstrated" |
