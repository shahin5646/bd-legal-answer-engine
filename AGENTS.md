# AGENTS.md

Behavioral guidelines to reduce common LLM coding mistakes, followed by the project rules for the BD Legal Answer Engine. This file is read first by every coding agent. It is deliberately short; details live in the files it points to.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

*In this project:* a value written `TBD: owner?` or `ASSUMED (confirm)` in the docs is an open question, not a blank to fill. Ask; never invent a model name, price, rate limit, site fact or vendor term.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

*In this project:* create files when a feature needs them, not in advance. Standard library first; ask before adding any dependency. Kafka, OpenSearch, Qdrant and Playwright are not in v1 (see `docs/architecture.md` sections 13 and 14).

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

*In this project:* docs are edited the same way. Additive changes only unless the user names the section to change. `docs/project-brief.md` is read-only: never edit it and never contradict it; record a conflict in `docs/open-decisions.md`.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" -> "Write tests for invalid inputs, then make them pass"
- "Fix the bug" -> "Write a test that reproduces it, then make it pass"
- "Refactor X" -> "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] -> verify: [check]
2. [Step] -> verify: [check]
3. [Step] -> verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

*In this project:* the success criteria already exist. Every milestone in `docs/plan.md` has a "Done when" line, and a change to parsing, chunking, retrieval, caching, prompts or the validator is verified by an evaluation run (`docs/eval-plan.md`).

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.

---

## The project

**BD Legal Answer Engine** is a Perplexity-style answer engine for one domain: Bangladesh statutes (Acts, Ordinances and President's Orders). It crawls the official source itself, builds its own index, and answers questions with section-level citations, streamed, and says whether the law is repealed. It is also a portfolio project: every part either makes the system trustworthy or proves it with a measurement.

It is not legal advice. A wrong section, or a repealed law presented as current, is a product failure, so correctness comes before speed of delivery.

## Read first, in this order

1. `docs/project-brief.md` (what the product must do; read-only)
2. `docs/architecture.md`, sections 1 to 3, then the section for your task
3. `docs/crawl-policy.md` (before any code that touches the network)
4. `docs/plan.md` (what to build next and its "Done when")
5. `docs/eval-plan.md` and `docs/production-checklist.md` (how work is checked)
6. `docs/source-inventory.md` (what is known, and not known, about the sources)

## Modes

- **Audit, review and planning are read-only.** Report what exists, what is missing and which step the project is on. Change nothing.
- **Change files only when the user says "build"** (or names the file and the change). Then work one step at a time: do the step, show the evidence for its "Done when", and wait for approval before the next.
- **Start with `docs/phase0-prompt.md`.** Phase 0 is plan-only.

## Rules that never bend

1. **Crawl politely.** `docs/crawl-policy.md` and each site's `robots.txt` bind the crawler. Identify yourself in the User-Agent, keep the per-domain delay, back off on errors, honour the kill switch. If a site's `robots.txt` or terms forbid automated access, stop and report. Do not look for a way around it.
2. **No live crawling in tests or CI.** Tests use saved fixtures and the local mock site farm. Requests to real sites happen only when the user explicitly asks, are counted, and are logged.
3. **Answers come only from indexed text.** Citations (act, year, act number, section, source URL, crawl date) come from chunk metadata, never from the model.
4. **Status is part of the truth.** A repealed law is never shown as current. Say what the source shows ("repeal notice found" or "no repeal notice found as of the crawl date"). Never infer "in force" from silence.
5. **Only validated text reaches the user.** A sentence is streamed only after its checks pass (`docs/architecture.md` section 7).
6. **"I don't know", refusals and "outside my coverage" are valid answers.** Never tune a prompt or threshold to answer more often at the cost of faithfulness. Never give personal legal advice.
7. **Never edit the golden set, thresholds or tests to make a failing check pass.** If a test looks wrong, say so. The held-out set is written before tuning and is never used to tune. If anyone looks at it, mark it contaminated. Held-out rows are not run during development and are never printed by agents.
8. **The eval runner calls the same retrieval and rerank code, with the same settings, as the API.** Any divergence is a bug to report. (Lesson from a previous project: an eval reranked with a different `top_n` than production and produced numbers that did not represent the product.)
9. **Documents and queries get the same text recipe** (prefixing, normalisation, model). Record the recipe and an index version with the index. Changing either bumps the version and invalidates caches. (Same project: a query prefix that did not match the stored vectors lowered recall.)
10. **Never log or commit** secrets, `.env` files, raw crawled pages or database dumps. Parser fixtures are trimmed excerpts only (open decision D3).
11. **Never mark a requirement PASS, done or tested** without a test result, file path or metric. "The README says so" is not evidence. Use PASS, PARTIAL, FAIL, UNKNOWN or N/A.
12. **Unknowns stay unknown.** Write `TBD: owner?`, do not guess. Search for `TBD` and `ASSUMED` to find open items. Site facts come from `docs/source-inventory.md` or a logged request, not from memory.
13. **Money is logged.** Every paid API call goes through the spend ledger, with a balance floor and a daily cap. No live evaluation run without an approved plan that states its cost.
14. **Never push or run remote git operations** unless the user asks. Commit locally, one commit per step. If you cannot run a command (no network, no keys), say so. Do not claim it passed.
15. **Claim only what the evidence shows.** Never write "production ready", an accuracy figure or a scale figure that is not backed by a committed evidence file. "Distributed" means what was run: say how many workers on how many machines.

## Stack (locked unless the user changes it)

| Layer | Choice |
|---|---|
| Language and tooling | Python 3.12+, asyncio, httpx, `uv`, `ruff`, `pytest` |
| Frontier, politeness state, cache | Redis (sorted sets, Streams, RedisBloom or a Bloom module), TBD: owner? |
| Index and data | Postgres with pgvector and full-text search |
| API | FastAPI with Server-Sent Events |
| Frontend | React, Vite, TypeScript, `pnpm` only |
| Models | LLM, embedding model and reranker: names TBD: owner? (see `docs/open-decisions.md`) |
| Hosting | TBD: owner? |

Don't propose alternatives without a stated reason.

## Repo layout (planned; create folders when a step needs them)

```text
<project>/                 name follows D16
├── AGENTS.md              this file
├── README.md
├── pyproject.toml         uv, Python 3.12+, ruff and pytest config
├── alembic/               migrations (Alembic default layout)
├── src/legal/             core/, crawl/, parse/, index/, answer/, research/, api/
├── mockweb/               synthetic site farm for tests and load tests
├── scripts/               one-off operational runners
├── tests/                 mirrors src/legal/: core/, crawl/, parse/, index/, answer/, research/, api/, integration/, fixtures/
├── docs/                  brief, architecture, plan, roadmap, policy, decisions, checklist
└── deploy/                compose file and hosting config
```

## Where to look

| Task | Read |
|---|---|
| Any code that makes a network request | `docs/crawl-policy.md`, then `docs/architecture.md` section 4 |
| Parsing, status detection, chunking | `docs/source-inventory.md`, `docs/architecture.md` sections 5 and 6, `docs/data-model.md` |
| Retrieval, answering, validation | `docs/architecture.md` sections 7 to 9 |
| What to build next, how it is proved | `docs/plan.md` |
| Evaluation | `docs/eval-plan.md` and `docs/golden-set-template.yaml` |
| Is a requirement done? | `docs/production-checklist.md` |
| An open question | `docs/open-decisions.md` |

## Asking versus acting

Ask first when a request has more than one reasonable reading, touches robots/terms handling, caching, prompts, the validator or the golden set, adds a dependency, or conflicts with the brief. Otherwise state your assumption in one line and proceed.
