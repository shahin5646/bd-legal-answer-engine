# Evaluation Evidence Report

- **Tree status:** working tree (no git commit hash)

## Model: `gpt-5.4-mini-2026-03-17` (`n=30`)

| Gate | Threshold | Measured | 95% Wilson CI | Status |
|---|---|---|---|---|
| Citation exactness | >= 0.95 | 18/22 (0.8182) | [0.6148, 0.9269] | **FAIL** |
| Repeal traps handled | >= 7/8 (0.875) | 5/5 | [0.5655, 1.0000] | **PASS** |
| Abstain rows abstained | >= 7/8 (0.875) | 4/5 | [0.3755, 0.9638] | **FAIL** |
| Refusal exactness | 1.00 | 2/2 | [0.3424, 1.0000] | **PASS** |
| Human faithfulness (20-row sample) | >= 0.90 | Not yet measured | — | **NOT_MEASURED** |
