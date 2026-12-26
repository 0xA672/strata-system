# STRATA language-front robustness (v1.1)

45 everyday paraphrases, same runtime, same knowledge and independent answer checks.

| Parser | Grounded | Answers verified | Out-of-scope guesses |
|---|---|---|---|
| v1.0 (shipped parser) | 10/45 (22.2%) | 10/45 (22.2%) | 0/8 |
| **v1.1 (normalising parser)** | **45/45 (100.0%)** | **45/45 (100.0%)** | 0/8 |

## Per-family verified answers

| Family | v1.0 | v1.1 |
|---|---|---|
| finance | 0/10 | 10/10 |
| logistics | 4/5 | 5/5 |
| meal | 1/3 | 3/3 |
| meta | 0/4 | 4/4 |
| org | 0/6 | 6/6 |
| purchase | 2/3 | 3/3 |
| query | 1/1 | 1/1 |
| routing | 0/4 | 4/4 |
| scheduling | 1/8 | 8/8 |
| update | 1/1 | 1/1 |

## Prompts still not grounded (v1.1)

None.

Reproduce: `python3 -m strata.robustness` (writes `eval/robustness.json`).
