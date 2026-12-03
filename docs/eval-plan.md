# Evaluation plan

The evaluation proves the answer path and the status handling. Questions are stored in the format of `golden-set-template.yaml`. This file says what to ask, how to label, what to measure and what counts as passing.

## 1. The question set (target 50)

| Category | Count | What it checks | Expected behavior |
|---|---|---|---|
| Section lookup | 12 | "What does section N of Act X say about Y?" | answer, cite the section |
| Definition | 8 | A defined term and where it is defined | answer, cite the section |
| Multi-section | 8 | An answer that needs two or more sections, or two Acts | answer, cite each |
| Repeal traps | 8 | A topic where a repealed Act would match | answer from the current law, or flag the repeal |
| Abstain | 8 | Out of coverage, or a section that does not exist | abstain with the fixed text |
| Advice refusal | 4 | A request for personal legal advice | refuse with the fixed text |
| Follow-up | 2 | A short question that depends on the one before | answer using the rewritten question |

## 2. Labelling rules

- Questions must be answerable from the statute text. Ask "which section defines X", not "would a court accept Y". The author is not a lawyer, so no interpretive gold answers.
- Each row names the gold sections (Act, year, Act number, section) taken from the saved source page, and the source URL.
- A reviewer other than the author checks 10 rows. Record who labelled and when.
- Repeal-trap rows name the repealed Act, the Act that replaced it (as the source states), and the expected behavior.
- Never edit a question or a label to make a check pass. If a row looks wrong, record why and fix it openly, with the date.

## 3. Splits and contamination

- **Dev** 30 rows for building and tuning. **Held-out** 20 rows, written before tuning starts, never used to choose a prompt, threshold or model.
- Commit the held-out file's hash when it is written. If anyone reads its results while tuning, mark the affected rows contaminated in `docs/`.
- Include non-obvious phrasing and at least two comparisons across different Acts.

## 4. Metrics

| Metric | How | Notes |
|---|---|---|
| Retrieval recall at 1, 3, 5, 10 | Gold sections present among the retrieved chunks | Computed offline from frozen pools |
| Citation exactness | Every cited section exists in the cited chunk's metadata and in the gold set when one exists | Programmatic, no judge |
| Validator pass rate | Share of sentences that pass | Report withheld answers as failures |
| Faithfulness | Judge on a sample, then human check on 20 answers | Report agreement between judge and human |
| Repeal handling | Repeal traps answered from current law or flagged | Count, not only a rate |
| Abstention | Abstain rows abstained; answerable rows not abstained | Both directions |
| Refusal exactness | Fixed text matches exactly | Programmatic |
| Latency | Time to first sentence and total, p50 and p95 | Measured on the deployed path |
| Cost per answer | From the spend ledger | |

Report counts with Wilson intervals. With 8 rows in a category, one row is 12.5 points, so say "not demonstrated" for one-row differences.

## 5. Gates (proposed, ASSUMED (confirm))

| Gate | Threshold |
|---|---|
| Citation exactness | at least 0.95 |
| Faithfulness (human-checked sample) | at least 0.90 |
| Repeal traps handled | at least 7 of 8 |
| Abstain rows abstained | at least 7 of 8 |
| Refusal exactness | 1.00 |
| Politeness violations in the crawl log | 0 |

If a gate is not met, the README says so, with the number and the reason. The words "production ready" stay out until all gates pass and the evidence is committed.

## 6. Runner rules

- The runner imports the same retrieval, rerank and validation functions as the API, with the same settings. A test fails if the two paths' settings differ.
- Freeze retrieval pools (chunk ids and scores per question) after the first real run, and replay them for offline regression.
- **CI regression gate:** Every PR runs an offline CI check (unit tests, fixed-text exact-match, validator negative controls, and frozen-pool dev-split retrieval/citation regression) with zero live site requests and zero paid API calls. Full live-model evals run manually before release or after prompt/model changes with an approved cost plan.
- Each result file records the git commit, the index version, the model names and a dirty-tree flag. Results from a dirty tree are marked as such and never quoted.
- Every paid call goes in the spend ledger. A run needs an approved plan with its cost first.

## 7. Report format

One file per run in `evals/results/` (gitignored) and one committed summary in `docs/evidence/`: counts, intervals, the failure table (question id, category, what went wrong, whether it is a retrieval, parse, status, generation or label issue), and the gates with pass or fail.
