# STRATA

**A deterministic symbolic substrate for everyday intelligence.** No neural networks, no
embeddings, no gradients, no probabilistic decoding, no GPU, no external model. Pure Python
standard library, ~6 ms median per everyday task on 3 CPU cores / 4.6 GB RAM.

STRATA was designed by exploring the design space independently rather than starting from
conventional LLM or classical symbolic-AI architectures. The result is a system whose only
currency is an **exact, content-addressed symbolic term**, whose only knowledge object is a
**guarded delta-rewrite (a "lens")**, whose execution model is a **delta-driven wavefront over
an inverted watcher index**, and whose reasoning is *always* accompanied by a re-executable
**proof ticket**.

---

## 1. Design decisions

| Decision | Consequence |
|---|---|
| **Terms are canonical text with a 64-bit content identity.** Numbers are exact `Fraction`s; symbols and strings are interned; there is no float, vector or score anywhere in the substrate. | Equality is an integer comparison; derivations can be re-verified by hashing; state has a Merkle-like root; a split of ¥1000/3 stays exactly `1000/3`. |
| **Facts, rules, procedures, learned macros and capability declarations are all the same object: a Lens** `guard, constraints ⊢ +adds / −dels`. | No code/knowledge duality. Learning installs ordinary lenses; retraction removes them; verification treats everything uniformly. |
| **Knowledge is sharded into Modules that declare `provides` tags.** Scoped activation loads only the shards a task needs, on demand, including when derived atoms cross a tag boundary. | Extensibility without the entire system participating in every computation: 24 modules / 1482 lenses can be loaded while a task touches 4 active shards and 26 join probes. |
| **Execution is a delta-driven join network with a reverse-dependency weave.** A new atom wakes only lenses indexed on `(relation, position, term-id)`; each atom carries a Ticket (lens, bindings, supports, absence checks, stratum, depth). | Incremental instead of recompute: ~23.8 join probes/task vs ~22,419 for full fixpoint; local updates touch 4 nodes and 1 probe. Truth maintenance cascades a retraction to exactly the affected cone. |
| **Search is isolated in Certified Oracles.** An oracle declares a typed contract, runs a bounded deterministic solver, and emits a certificate that a *different, simpler* verifier independently recomputes before any atom is admitted. | The substrate stays exact and auditable; an oracle cannot assert an unverified conclusion. 32/32 adversarial tamper cases rejected. |
| **Plans are backward-chained contract compositions.** A* over typed effect summaries (`requires → produces`) yields a DAG of oracle and lens steps, executed in dependency order; downstream lenses consume outputs, giving one continuous proof chain. | Compositional reasoning with an explicit, checkable composition certificate; 100% of 49 compositional benchmark tasks. |
| **Learning = exact trace compression.** Episodes record (pre-state, delta, support cone, answer, firing sequence); least-general-generalisation anti-unifies repeated episodes, replay validation + candidate elimination specialises against negatives, and frequent firing subsequences become soundness-replayed macros. | Knowledge acquisition, generalisation and reuse with no statistics and no silent updates. A learned lens answered a held-out day after the authored rule was retracted. |
| **The language front is a grammar over capabilities, grounded in knowledge.** Templates are typed by the contracts they discharge; entity/goods lexicons come from loaded modules. | Adding a module immediately makes its content speakable; unsupported requests produce a structured `ParseFailure` (categories considered, uncovered span, concrete rephrasings) instead of a confident guess. |
| **Stratified negation, deterministic total order, explicit budgets.** All iteration is over content ids in a stable order; firing keys are deduplicated; budgets bound a single operation, not process uptime. | Reproducible traces (1 fingerprint across 8 fresh runtimes), transparent failure modes, no silent nontermination. |

### What STRATA is *not*

It is not a chat model, not a wrapper around an LLM, not a collection of hardcoded
task-specific answers, and not a classical expert system with a global forward-chaining loop.
Its answers are derived from explicit knowledge and re-executable proof tickets; its search is
bounded and certified; its knowledge is data in JSON files that a user can inspect, edit,
extend or retract at runtime.

---

## 2. Architecture

```
terms.py      canonical exact terms, atoms, unification, anti-unification, DSL parser
lenses.py     Lens, pure functional primitives, constraints, modules, inverted watcher registry
store.py      materialised atoms + proof-ticket weave, reverse deps, index probes, verify()
engine.py     delta wavefront, join, firing, truth maintenance, budgets, naive baseline mode
skills.py     contracts, certified-oracle bank, A* planner, receipt/certificate admission
oracles.py    8 bounded deterministic solvers + 8 independent verifiers
learn.py      episode induction (LGG + replay + specialisation) and macro compression
knowledge.py  declarative JSON module loader (drop a file in domains/ to extend the world)
parser.py     grounded capability grammar + transparent failure
runtime.py    Strata facade: task / chat / update / prove / learn / state
api.py        OpenAI-compatible HTTP endpoint (stdlib http.server, SSE + tool_calls)
tasks.py      benchmark spec: 57 everyday tasks with independent answer checks
evaluate.py   5-system comparison, reliability/locality/learning/scaling experiments, charts
cli.py        serve / chat / task / state / eval / selftest
```

Knowledge modules shipped: `core`, `calendar`, `directory`, `ledger`, `pantry`, `shop`,
`transit`, `habits` plus 15 independent `extra_*` shards for extensibility measurement.
Eight certified oracles: `find_slot`, `split_bill`, `ledger_stats`, `meal_plan`, `basket`,
`route`, `org_stats`, `habit_streak`.

---

## 3. Quick start

```bash
python3 -m strata.cli selftest     # 34 checks incl. live endpoint roundtrips
python3 -m strata.cli chat "find a 45 minute slot for alice, bob and chen between 2026-12-28 and 2026-12-30"
python3 -m strata.cli serve --port 8077
python3 -m strata.evaluate        # writes eval/report.md, eval/report.json, eval/figures/*.png
```

Programmatic:

```python
from strata import Strata
s = Strata()
r = s.chat("split a bill of 480 among alice, bob and chen")
print(r["content"], r["runtime"]["plan"], r["runtime"]["proof"])

s.update(assert_=["free(erin,2026-12-30,09:00,17:00)"], tags=["calendar"])
print(s.prove("busy(alice,2026-12-28,?S,?E)")["text"])
print(s.learn())         # induce generalised lenses + verified macros
```

Structured task (also the `/v1/strata/task` body):

```json
{"id": "demo", "family": "scheduling",
 "assert": ["meeting_request(req1,45,2026-12-28,2026-12-30,alice:bob:chen)"],
 "goal": ["slot_found(req1)"], "query": "optimal_slot(req1,?D,?S,?E)",
 "tags": ["calendar","scheduling"]}
```

Adding knowledge: drop a JSON file in `strata/domains/` with `name`, `provides`, `requires`,
`facts` (ground atoms) and `rules` (`guard`, `add`, `del`, `constraints`, `stratum`, `tags`).
`Registry` indexes its lenses and its tags make it discoverable by scoped activation.

---

## 4. OpenAI-compatible endpoint

```
GET  /v1/models                 GET  /health
POST /v1/chat/completions       (streaming SSE, tool_calls, seed ignored deterministically)
POST /v1/completions            (legacy text completion)
POST /v1/strata/task            structured goal execution
POST /v1/strata/update          knowledge acquisition / retraction
POST /v1/strata/learn           trace compression induction
GET  /v1/strata/state           weave, counters, modules, learned lenses
GET  /v1/strata/proof?q=...     proof tree for a pattern
```

Any OpenAI client works; no API key is required:

```python
from openai import OpenAI
client = OpenAI(base_url="http://127.0.0.1:8077/v1", api_key="strata")
print(client.chat.completions.create(
    model="strata-1",
    messages=[{"role": "user", "content": "cheapest basket: 2 milk, 1 bread, 3 eggs; budget 50"}]
).choices[0].message.content)
```

Capabilities are exposed as OpenAI functions. With `tools=[...]`, STRATA plans the composition
and returns `tool_calls` whose `arguments` contain the exact grounded atoms; a harness executes
them against `/v1/strata/task`, posts the atoms back as a `tool` message, and STRATA ingests
them as knowledge and answers with a proof. See `examples/openai_client_demo.py`.

Every response contains a `strata` extension: `plan`, `receipts` (certificates and
verification text), `proof`, `activated_modules`, `counters`, `integrity`,
`trace_fingerprint`, `state_root`, `temperature_ignored`.

---

## 5. Evaluation summary

Full numbers in `eval/report.md` and `eval/report.json`; charts in `eval/figures/`.

| System | 57-task accuracy | Compositional | p50 ms | p95 ms | probes/task |
|---|---|---|---|---|---|
| **STRATA (incremental, scoped)** | **100%** | **100%** | **5.9** | **21.0** | **23.8** |
| full fixpoint recomputation | 100% | 100% | 12.7 | 29.5 | 22,419 |
| cold start per task | 100% | 100% | 128.7 | 170.0 | 189.5 |
| all shards active (unscoped) | 100% | 100% | 19.5 | 30.9 | 6.3 |
| flat fact lookup (no composition) | 1.75% | 0% | 7.7 | 8.5 | 0 |

Reliability: deterministic across 8 fresh runtimes (1 answer set, 1 trace fingerprint,
1 final root); 100% weave integrity over 120 knowledge updates; 32/32 tampered oracle outputs
rejected across 8 contracts; forged derivations detected by provenance re-execution; 0/8
out-of-scope requests answered with a guess. Cold start ~92–150 ms, peak process RSS ~23 MB,
no GPU. Knowledge acquisition: 4 episodes → 1 generalised lens + 11 soundness-replayed
macros, held-out-day generalisation after the authored rule was retracted. Extensibility:
0→15 extra shards increases cold load time but leaves task latency, join probes and the
active computation unchanged.

**Baselines not run:** no external LLM comparison was executed (no weights, credentials or GPU
in this environment; a remote-model comparison would not be reproducible on ordinary
hardware). The four baselines are self-contained and use the same knowledge and solvers,
isolating incrementality, scoping, composition and certification rather than model scale.

---

## 6. Limitations (stated plainly)

- Language coverage is a grounded capability grammar, not open-ended natural language.
  Unrecognised requests fail transparently with suggestions.
- Oracles are bounded, exact solvers for the shipped task families; extending to a new search
  domain means writing one pure solver plus an independent verifier and declaring its contract.
- Exact rational arithmetic and content-addressed terms cost more per atom than a
  flat in-memory table; the payoff is verifiability and determinism, not raw lookup speed.
- Learning is conservative by design: candidates must pass replay, safety, negative-example
  and MDL gates, so it induces fewer rules than a statistical learner but never a silent one.

Licensed under MIT.
