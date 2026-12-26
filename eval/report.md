# STRATA evaluation report

Generated on 2026-12-26 22:11:29 · Python 3.12.12 · Linux-6.6.69-cube.guest.3.3.1.2-gb0027f4cd117-x86_64-with-glibc2.35 · 3 CPUs · 4.62 GB RAM (ordinary hardware, no GPU)

## Headline

On **57 everyday tasks** spanning scheduling, finance, meal planning, shopping, routing, directory queries and habit logistics, the shipped substrate solves **57/57 (100.0%)**, including **100.0%** of tasks requiring multi-step composition. Median task latency **10.315 ms**, p95 **33.351 ms**, with **23.8 join probes** per task and **100.0%** proof-weave integrity. Cold start is **66.71 ms**, peak process RSS **23.8 MB**.

## Systems compared

| System | Accuracy | Compositional | p50 ms | p95 ms | Join probes/task | Cold ms | CPU ms total |
|---|---|---|---|---|---|---|---|
| `strata-incremental` | 100.0% | 100.0% | 10.315 | 33.351 | 23.8 | 66.71 | 1125 |
| `strata-naive` | 100.0% | 100.0% | 20.396 | 39.049 | 22419.4 | 58.99 | 1724 |
| `strata-cold` | 100.0% | 100.0% | 81.684 | 98.463 | 189.5 | 0.01 | 3821 |
| `strata-unscoped` | 100.0% | 100.0% | 18.963 | 34.14 | 6.3 | 942.64 | 2455 |
| `flat-lookup` | 1.75% | 0.0% | 14.483 | 14.988 | 0 | 56.53 | 989 |

- `strata-naive`: same knowledge, same certified solvers, full fixpoint recomputation instead of delta joins. Measures the incremental-maintenance gain.
- `strata-cold`: a fresh runtime per task. Measures amortisation of knowledge reuse.
- `strata-unscoped`: all 24 knowledge modules active at once (scoped activation suppressed). Measures the value of scoped activation.
- `flat-lookup`: classical flat fact store with exact pattern lookup, no rules, oracles, planning or proofs. Capability floor for non-compositional reasoning.

**Incremental advantage:** 942.0x fewer join probes per task than full recomputation, and 2.0x median latency. **Scoped activation:** 23.7 active modules vs 3.9 for the scoped system; unscoped activation materialises far more state. **Reuse:** cold-start 81.7 ms median vs 10.3 ms steady state.

Charts in `eval/figures/` plot latency and join probes on a log scale; the `flat-lookup` bar at 1 is the log-scale floor for its true value of 0 probes.

## Reliability

| Property | Result |
|---|---|
| Determinism across 8 fresh runtimes | 1 answer set(s), 1 trace fingerprint(s), 1 final root → **deterministic** |
| Steady-state repeats identical | yes |
| Proof-weave integrity under 120 knowledge updates | 100.0% |
| Tampered oracle outputs rejected | 32/32 (100.0%) across 8 certified contracts |
| Forged derivation detected by re-execution | yes |
| Out-of-scope requests answered with a guess | 0/8 (7 structured transparent failures with suggestions) |

The remaining out-of-scope request matched a real capability (an impossible 2099 scheduling window); it was answered with a **certified infeasibility certificate**, not a guess, and is therefore counted as neither a hit nor a hallucination.
## Knowledge acquisition and incremental locality

From 4 recorded episodes, trace compression induced **1 generalised lens(es)** and **11 verified macro(s)**, rejecting 4 candidates. After the authored rule was retracted, the learned lens answered the held-out day with a full proof ticket chain: `['qualified_oncall(payments,"2027-01-01",alice)']` (generalisation: **yes**).

A local fact change touches 4 nodes and 1 join probes on average; full recomputation performs 10211 probes for the same update (**10211.0x** fewer probes with incremental maintenance; the naive engine has no wavefront, hence zero scoped node visits by construction).

## Extensibility scaling

| Extra shards | Modules | Lenses | Cold ms | Task ms | Join probes | Active modules |
|---|---|---|---|---|---|---|
| 0 | 9 | 762 | 64.77 | 7.95 | 26 | 4 |
| 5 | 14 | 1002 | 80.66 | 9.05 | 26 | 4 |
| 10 | 19 | 1242 | 88.68 | 8.09 | 26 | 4 |
| 15 | 24 | 1482 | 115.05 | 8.32 | 26 | 4 |

Loading extra independent shards increases cold-start load time but leaves steady-state task latency, join probes and the active computation unchanged — the whole system never participates in any single computation.

## Per-family accuracy (shipped substrate)

| Family | Tasks | Passed |
|---|---|---|
| finance | 16 | 16 |
| logistics | 4 | 4 |
| meal | 4 | 4 |
| meta | 1 | 1 |
| org | 8 | 8 |
| purchase | 4 | 4 |
| query | 1 | 1 |
| routing | 4 | 4 |
| scheduling | 14 | 14 |
| update | 1 | 1 |

## Baselines that were *not* run, and why

No external LLM baseline was executed: this environment has no model weights, no API credentials and no GPU, and a remote-model comparison would not be reproducible on ordinary hardware. The four baselines above are self-contained, deterministic and exercise the same knowledge and the same solvers, which isolates the architectural contributions (incrementality, scoping, composition, certification) rather than conflating them with model scale. A harness can still point an OpenAI-compatible client at the shipped endpoint and benchmark a remote model against the identical task set.

## Reproduction

```bash
python3 -m strata.evaluate      # writes eval/report.json, eval/report.md, eval/figures/*.png
python3 -m strata.cli selftest  # runtime correctness suite
python3 -m strata.cli serve --port 8077
```

