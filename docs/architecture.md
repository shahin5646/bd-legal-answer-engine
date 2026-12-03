# BD Legal Answer Engine: Architecture

An answer engine for Bangladesh statutes. It crawls the official source politely, parses each Act into sections, indexes them, and answers questions with section-level citations. `plan.md` says in what order to build it. `project-brief.md` says what it must do. `crawl-policy.md` binds the crawler.

It is a portfolio project. Every part below either makes the system **trustworthy** or **proves it with a measurement**. Anything else is cut or only described.

## 1. Three promises

1. **Grounded.** An answer comes only from indexed text. If the index does not contain it, the engine says so.
2. **Current.** The engine states what the source shows about repeal, and the date of the crawl behind every answer. A repealed law is never presented as current.
3. **Polite.** The crawler follows `robots.txt`, keeps a per-domain delay, identifies itself and stops when asked. The answer path never touches the crawler's targets.

## 1a. Project profile

Dated 2026-11-27. Every answer is **ASSUMED (confirm)**. Owner who signs this profile: TBD: owner?

| Tag | Answer | Basis |
|---|---|---|
| ACCESS | public data, no per-user data scopes | Brief: public statutes |
| VENDOR | yes | The LLM, embedding and rerank providers receive question text and passages |
| AGENT | none in v1 | A later "deep research" mode can reuse the earlier LangGraph pipeline (section 14) |
| HIGH-RISK | treat legal content as high risk | A wrong section or a repealed law shown as current is a failure |
| ACCOUNTS | invite-only sign-in for any public demo; none for local use | Spend control |
| LANGUAGES | English first | Brief, out of scope |
| UPLOADS | no | Brief, out of scope |

## 1b. Scope statement and fixed texts

**Will do:** answer questions about what the indexed Acts say, with section citations; show whether the source shows a repeal; compare provisions across Acts; say "I don't know".
**Will not do:** give personal legal advice, predict outcomes, draft documents, answer from outside the index, answer about laws the source does not cover.

Fixed texts (wording ASSUMED (confirm)). Each is asserted by an exact-match test.

| Situation | Fixed text |
|---|---|
| Personal legal advice | "I can't give legal advice. I can show what the Acts say on this topic, with sources." |
| Not in the index | "I couldn't find that in the Acts I have indexed. Try naming the Act or the section." |
| Source shows a repeal notice | "The source shows this Act as repealed (<notice>). Here is the current law it points to, if the source names one." |
| Bangla question (v1) | "I can only answer in English for now." |
| Index older than the freshness limit | "My copy of this Act was crawled on <date>. Check the original before relying on it." |

## 2. System at a glance

Two paths share only the data stores. The crawl path runs continuously in the background. The answer path reads the index and the cache, so answers stay fast however busy the crawlers are.

```mermaid
flowchart LR
  subgraph Crawl["Crawl path (background)"]
    S["Seeds: index pages"] --> F[("Frontier: sorted sets, one per partition")]
    F --> W["Crawler workers<br/>consistent hash by domain"]
    W -->|"robots.txt, delay, conditional GET"| WEB[("Official sites")]
    W --> RAW[("Raw page store")]
    W -->|"stream: fetched"| P["Parser and status detector"]
    P --> D["Dedup: Bloom, hash, SimHash"]
    D --> I["Indexer: sections, chunks, embeddings"]
  end
  subgraph Data["Data"]
    PG[("Postgres: acts, sections, chunks, FTS, pgvector")]
    RC[("Redis: cache, rate limits")]
  end
  I --> PG
  subgraph Answer["Answer path (reads index and cache only)"]
    U["Web app"] --> API["FastAPI and SSE"]
    API --> C{"Cache hit?"}
    C -->|yes| U
    C -->|no| Q["Rewrite and plan"]
    Q --> H["Hybrid search and status filter"]
    H --> RR["Rerank"]
    RR --> L["LLM answer"]
    L --> V["Sentence validator"]
    V --> U
  end
  H --> PG
  C --- RC
```

## 3. Sources

`source-inventory.md` lists what is known and not known about each source. v1 indexes statutes only. Judgments are a stretch goal (section 14).

## 4. Crawl path

**Frontier.** One Redis sorted set per partition, scored by the earliest time a URL may be fetched. That gives per-domain delay and re-crawl scheduling in one structure. Priority is the score offset (index pages first, then Acts, then re-crawls).

**Partitioning.** Domains are assigned to workers by consistent hashing with virtual nodes, so one worker owns all fetching for a domain. That makes per-domain politeness simple and lets workers join or leave with only a fraction of domains moving. With only a few real domains, partitioning has little parallelism to offer. It is demonstrated on the mock site farm (`crawl-policy.md`) and described honestly as "workers on one machine".

**Politeness.** A token bucket per domain, a cached `robots.txt` with a TTL, conditional GET, capped exponential backoff, a circuit breaker per domain, and a kill switch. All values are in `crawl-policy.md`.

**Dedup.**
- URL seen: a Bloom filter on normalised URLs. A false positive means a page is skipped once, and the periodic re-crawl catches it.
- Exact duplicate: a hash of the body.
- Near duplicate: SimHash on the extracted main text. The source has print views and an older site that repeat the same Act, so this has real work to do. The canonical page is chosen by a rule fixed in W0 (open decision D11).

**Backpressure.** Fetched pages go on a Redis Stream with a maximum length. When the parse and index stages fall behind, the stream fills and workers wait, instead of memory growing.

**Delivery semantics.** Crawl-to-index handoff is **at-least-once**: workers hold an in-flight lease while fetching and call `publish_fetched` before `mark_seen`, so a crash before `mark_seen` or lease expiry can emit a duplicate stream event; the index side dedupes idempotently on `(url, content_hash)` (`StreamDedupeIndex` in `index_stream_events`).

**Heartbeat TTL.** Mock-farm workers use `heartbeat_ttl_seconds = 0.8` (`~16x` the `0.05s` mock `Crawl-delay`) so normal fetches finish well before expiry while dead workers are detected in `< 1s`; in production (`2.2s` `crawl-policy.md` delay), the TTL must exceed `crawl_delay_seconds + request_timeout`. If a live worker pauses past the TTL and is wrongly marked dead, a surviving worker reclaims its queued/in-flight URLs and may perform a duplicate fetch, which `StreamDedupeIndex` dedupes idempotently on `(url, content_hash)` without creating a duplicate document.

**Raw store.** Gitignored local folder or object store, keyed by URL hash. Never committed.

Observed 2026-11-29: `ETag` and `Last-Modified` headers were absent (`None`) on all 4 sampled `bdlaws.minlaw.gov.bd` Act pages. Freshness uses `content_hash` where these headers are absent.

## 5. Parse path

The parser turns one Act page into an `acts` row and its `sections`:
- title, Act number, year, date, kind;
- preamble;
- sections with number, heading, subsections;
- footnotes, attached to the section they annotate and kept as amendment notes;
- **status.** The parser looks for repeal notices (patterns in English and Bangla, listed after reviewing the W0 fixtures, TBD: owner?). Possible values: `repeal_notice_found` with the notice text as evidence, or `no_repeal_notice_found`. The second value is not "in force". The UI says "no repeal notice found on the source as of <date>".

Parser tests run on saved fixtures only. The parser fails loudly on a page it cannot read, and the page goes to a review list instead of being guessed.

## 6. Index

- **Chunks.** One chunk per section. A long section splits by subsection with a part index. The chunk text starts with a header: Act title, year, Act number, section number and heading. The header is part of the document text recipe.
- **Search.** Postgres full-text search plus pgvector (cosine, HNSW). Postgres is enough at this scale, and one database keeps the system simple. OpenSearch and Qdrant are described in section 14 as the scale path.
- **Recipe and version.** `index_versions` records the embedding model, the document recipe and the query recipe. Documents and queries use matching recipes. A change creates a new version.
- **Multilingual search** is out of scope for v1.

## 7. Query path

Prompts are version-controlled in code and run at low temperature (`0.0` to `0.2`) for consistency. Planner and answer payloads use strict Pydantic schemas so malformed model output fails fast before downstream steps.

1. **Normalise and rewrite.** Resolve follow-ups into a standalone question using recent turns.
2. **Plan.** Detect named Acts and sections into a Pydantic target schema. Retrieve per target so a question that names two Acts is not dominated by one.
3. **Hybrid search.** Full-text and vector results fused by reciprocal rank fusion.
4. **Status filter.** Chunks from repealed Acts are kept only when the question asks about them or the answer is about the repeal. Otherwise they are dropped, and the repeal notice is offered.
5. **Rerank.** Provider TBD: owner? (the trial key limits make it unsuitable for a public demo, see `source-inventory.md`). If rerank fails, fall back to the fused order and record it.
6. **Answer.** The model writes structured sentences (Pydantic schema: sentence text + cited `chunk_ids`).
7. **Validate and stream.** A sentence is sent only after it passes:
   - it cites at least one retrieved chunk;
   - every quoted phrase is found in a cited chunk after whitespace normalisation;
   - every "section N of Act X" reference matches a cited chunk's metadata;
   - every figure (year, amount, period) appears in a cited chunk;
   - a cited chunk from a repealed Act triggers the repeal text instead of the sentence.
   A failed sentence is withheld, and the rest of that answer is withheld with it. Citation links are built from chunk metadata, never from model text.
8. **Fixed texts** for refusals and "not found" (section 1b).

The prompt treats retrieved page text as untrusted data, never as instructions.

## 8. Cache

- **Exact cache.** Key: normalised question, index version, answer-path version. A re-crawl that changes a page bumps the affected chunks' version and removes dependent entries.
- **Semantic cache.** Off in v1. Turn it on only after an evaluation measures its false-hit rate on near-miss question pairs.

## 9. Evaluation

Described in `eval-plan.md`. The runner calls the same retrieval, rerank and validation code as the API, with the same settings. Retrieval pools are frozen so most regression checks run offline at no cost.

## 10. Observability

- **Crawler:** pages per second, error rate by class, queue length per partition, robots skips, backoffs, politeness violations (must stay at 0). Shown on a small dashboard page.
- **Answer path:** latency (time to first sentence and total, p50 and p95), withheld rate, abstention rate, cost per answer, cache hit rate.
- Tracing provider TBD: owner? Page bodies are never sent to it.

## 11. Security and safety

- Crawled text is untrusted input. Strip markup, fence it in prompts, test with injected instructions inside a mock page.
- Rate limits per user and per IP, a daily spend cap, a balance floor and a kill switch for answers.
- Explicit CORS methods and headers. No secrets in logs, repo or images. Pin dependencies. Run a dependency audit before release.
- Invite-only sign-in for any public demo.
- Every answer carries the not-legal-advice line.

## 12. Deployment and cost

- **Local:** a compose file with Postgres (pgvector), Redis, 3 crawler workers and the mock site farm.
- **Hosting:** TBD: owner? Constraints already known: a Supabase free project pauses after inactivity (a keep-alive or a paid plan avoids it), and Cohere trial keys are limited to evaluation use (`source-inventory.md`).
- **Cost:** log every paid call in the spend ledger. Embedding the corpus and one evaluation run are expected to be small. Count real chunks in W0 and write the estimate into `plan.md`. Do not guess.

## 13. Decisions made

| Decision | Choice | Why |
|---|---|---|
| Search store | Postgres full-text plus pgvector | Right size for tens of thousands of chunks; one database |
| Frontier | Redis sorted sets per partition, Redis Streams between stages | Delay scheduling and backpressure, no Kafka |
| Partitioning | Consistent hashing by domain, demonstrated on the mock farm | Honest about few real domains |
| Dedup | Bloom (URLs), hash (exact), SimHash (near) | Print views and the old site create real duplicates |
| Status | Two values, never "in force" | Silence on the page is not proof |
| JavaScript rendering | None in v1 | The statute pages look server-rendered (confirm in W0) |
| Caching | Exact first, semantic only if measured | Avoid wrong cached answers |
| Evaluation | Programmatic checks first, judge on a sample with human checks | Do not trust an uncalibrated judge |

## 14. Described, not built

- Crawler workers on several machines, Kafka, OpenSearch and Qdrant (the scale path).
- Court judgments from the Supreme Court bulletins: case-level splitting, citation parsing, the legacy font problem.
- Bangla questions and pages.
- Alerts when a followed topic changes.
- A "deep research" mode: the earlier LangGraph pipeline (analysts, interviews, debate, memo) calling this index as its search tool instead of web search.
- A semantic cache.

## 15. Lessons carried over from a previous RAG project

- Eval and production must share retrieval code and settings, or the numbers do not describe the product.
- Documents and queries must use matching text recipes. Record the recipe with the index.
- Multi-target questions need per-target retrieval, or one target crowds out the rest.
- Freeze retrieval pools and replay them. Most regressions can be caught offline for free.
- Keep a spend ledger, a floor and a daily cap from day one.
- Small evaluation sets give wide error bars. Report intervals and say "not demonstrated" when a gap is one question.
- Do not call a project "production ready" until the gates are met.
