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

**v1.1** keeps that substrate unchanged and widens the surface around it: an auditable
normalisation layer for everyday phrasing, conversational follow-ups, clause chaining,
capability discovery, a REPL, a dependency-free web console, batch execution, and verified
portable snapshots. On 45 real-world paraphrases, grounded-and-verified answers rose from
**10/45 (22.2%) to 45/45 (100%)** with **0/8** out-of-scope guesses; the 57-task benchmark,
determinism, certification and proof-weave integrity are unchanged (`eval/robustness.md`).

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
parser.py     grounded capability grammar + pure normalisation + discovery + follow-ups
runtime.py    Strata facade: task / chat / batch / snapshot / update / prove / learn / state
api.py        OpenAI-compatible HTTP endpoint (stdlib http.server, SSE + tool_calls)
snapshot.py   portable, content-identity-checked knowledge snapshots
console.py    built-in web console (single HTML page, no CDN or build step)
robustness.py paraphrase regression benchmark (v1.0 parser vs v1.1)
tasks.py      benchmark spec: 57 everyday tasks with independent answer checks
evaluate.py   5-system comparison, reliability/locality/learning/scaling experiments, charts
cli.py        repl / serve / chat / capabilities / snapshot / batch / doctor / selftest
```

Knowledge modules shipped: `core`, `calendar`, `directory`, `ledger`, `pantry`, `shop`,
`transit`, `habits` plus 15 independent `extra_*` shards for extensibility measurement.
Eight certified oracles: `find_slot`, `split_bill`, `ledger_stats`, `meal_plan`, `basket`,
`route`, `org_stats`, `habit_streak`.

---

## 3. Quick start

```bash
python3 -m strata.cli selftest     # 52 checks incl. live endpoint roundtrips
python3 -m strata.cli chat "find a 45 minute slot for alice, bob and chen between 2026-12-28 and 2026-12-30"
python3 -m strata.cli repl        # interactive: help, follow-ups, :proof, :save, :load
python3 -m strata.cli doctor      # health check on a freshly loaded substrate
python3 -m strata.cli serve --port 8077
python3 -m strata.evaluate        # writes eval/report.md, eval/report.json, eval/figures/*.png
python3 -m strata.robustness      # writes eval/robustness.md and eval/robustness.json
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
print(s.capabilities())  # authoritative catalog (also /v1/strata/capabilities)
s.save("strata-snapshot.json")            # portable, identity-checked
print(s.chat("same for erin and frank")["content"])  # explicit follow-up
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
GET  /v1/models                 GET  /health                    GET  /  (web console)
POST /v1/chat/completions       (streaming SSE, tool_calls, seed ignored deterministically)
POST /v1/completions            (legacy text completion)
POST /v1/strata/task            structured goal execution
POST /v1/strata/batch           several task specs in one deterministic pass
POST /v1/strata/update          knowledge acquisition / retraction
POST /v1/strata/learn           trace compression induction
GET  /v1/strata/state           weave, counters, modules, integrity, version
GET  /v1/strata/proof?q=...     proof tree for a pattern
GET  /v1/strata/capabilities    machine-readable capability catalog
GET  /v1/strata/examples        one working example per capability
GET  /v1/strata/snapshot        export a verified knowledge snapshot
POST /v1/strata/snapshot        restore {"snapshot": {...}} (tampered specs refused)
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
| **STRATA (incremental, scoped)** | **100%** | **100%** | **10.3** | **33.4** | **23.8** |
| full fixpoint recomputation | 100% | 100% | 20.4 | 39.0 | 22,419 |
| cold start per task | 100% | 100% | 81.7 | 98.5 | 189.5 |
| all shards active (unscoped) | 100% | 100% | 19.0 | 34.1 | 6.3 |
| flat fact lookup (no composition) | 1.75% | 0% | 14.5 | 15.0 | 0 |

Wall time varies with machine load; accuracy, compositional coverage, probe counts and
reliability results are stable. See the generated report for the exact run configuration.

Language robustness is measured separately on 45 everyday paraphrases using the *same*
runtime, knowledge and independent answer checks: v1.0 grounded and verified 10/45 (22.2%),
v1.1 grounds and verifies 45/45 (100%), with 0/8 unsupported requests answered with a guess.
Full evidence in `eval/robustness.md` and `eval/robustness.json`.

Reliability: deterministic across 8 fresh runtimes (1 answer set, 1 trace fingerprint,
1 final root); 100% weave integrity over 120 knowledge updates; 32/32 tampered oracle outputs
rejected across 8 contracts; forged derivations detected by provenance re-execution; 0/8
out-of-scope requests answered with a guess. Cold start ~67 ms on this run, peak process RSS
~24 MB, no GPU. Knowledge acquisition: 4 episodes → 1 generalised lens + 11 soundness-replayed
macros, held-out-day generalisation after the authored rule was retracted. Extensibility:
0→15 extra shards increases cold load time but leaves task latency, join probes and the
active computation unchanged.

**Baselines not run:** no external LLM comparison was executed (no weights, credentials or GPU
in this environment; a remote-model comparison would not be reproducible on ordinary
hardware). The four baselines are self-contained and use the same knowledge and solvers,
isolating incrementality, scoping, composition and certification rather than model scale.

---

## 6. Limitations (stated plainly)

- Language coverage is a grounded capability grammar plus deterministic normalisation, not
  open-ended natural language. Rewrites are syntax-only, recorded in the parse certificate,
  and never invent an entity or value. Unrecognised requests fail transparently with ranked
  rephrasing suggestions.
- Oracles are bounded, exact solvers for the shipped task families; extending to a new search
  domain means writing one pure solver plus an independent verifier and declaring its contract.
- Exact rational arithmetic and content-addressed terms cost more per atom than a
  flat in-memory table; the payoff is verifiability and determinism, not raw lookup speed.
- Learning is conservative by design: candidates must pass replay, safety, negative-example
  and MDL gates, so it induces fewer rules than a statistical learner but never a silent one.

---

## 7. v1.1 usability additions (substrate unchanged)

- **Auditable normalisation.** Dates (`Dec 28 2026`), durations (`45 mins`, `1 hour`),
  clock times, polite wrappers and conservative synonyms are canonicalised before matching.
  Every rewrite is listed in `parse.certificate.rewrites`; exact atom payloads are never
  rewritten.
- **Conversation.** `help`, `show examples`, `about`, explicit follow-ups (`same for erin`),
  and explicit chaining (`... and then ...` / `;`) are resolved deterministically. A follow-up
  only ever rebinds a slot the user actually supplied.
- **Discovery.** `GET /v1/strata/capabilities`, `GET /v1/strata/examples` and
  `python3 -m strata.cli capabilities --json` expose one authoritative catalog; every
  example is itself parseable.
- **Surfaces.** `python3 -m strata.cli repl`, a dependency-free web console at `/`, batch
  execution at `POST /v1/strata/batch`, and `python3 -m strata.cli doctor`.
- **Portable knowledge.** `s.save()/s.load()`, `/v1/strata/snapshot` and `STRATA_HOME`
  persistence store canonical lens text plus a knowledge-root identity. Restoring
  re-parses every lens, reconciles it against a fresh substrate, refuses tampered specs,
  and re-verifies the whole weave.
- **Regression evidence.** `python3 -m strata.robustness` compares the shipped v1.0 parser
  (`eval/legacy/parser_v1.py`) with v1.1 on identical prompts and independent answer checks.

Licensed under MIT.
