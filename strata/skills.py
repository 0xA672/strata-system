"""
STRATA / skills.py -- certified oracles and compositional planning.

Some everyday tasks need search (choose a basket, find a slot, route, split).
STRATA does not smuggle a probabilistic model in for those.  It isolates search
in **Certified Oracles**: shards that (a) declare a typed contract
`requires -> produces`, (b) run a bounded deterministic solver, and (c) emit a
*certificate* that an independent, simpler verifier re-checks against the store
before any atom is admitted.  The substrate therefore stays exact: an oracle
cannot assert an unverified conclusion.

The Planner backward-chains contracts from a goal into a DAG of typed steps,
then executes them topologically.  A plan is a composition of certified
transducers; downstream lenses consume their outputs, so the whole chain has a
single verifiable proof ticket chain.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from .engine import BudgetExceeded, Engine, RunResult, Trace
from .lenses import Lens, Registry
from .store import Ticket
from .terms import Atom, Term, bindings_key, h64, parse_atom, pretty_atom, unify


@dataclass
class OracleResult:
    adds: list[Atom] = field(default_factory=list)
    dels: list[Atom] = field(default_factory=list)
    certificate: dict = field(default_factory=dict)
    note: str = ""

    def fingerprint(self) -> int:
        from .terms import hcomb
        return hcomb(*[a.aid for a in self.adds])


class CertificateError(Exception):
    pass


class Oracle:
    def __init__(self, name: str, requires, produces, solve, verify, *,
                 tags=(), cost=1, module="core", description=""):
        self.name = name
        self.requires = tuple(parse_atom(x) if isinstance(x, str) else x for x in requires)
        self.produces = tuple(parse_atom(x) if isinstance(x, str) else x for x in produces)
        self.solve = solve
        self.verify = verify
        self.tags = frozenset(tags)
        self.cost = cost
        self.module = module
        self.description = description
        self.calls = 0
        self.total_ms = 0.0

    @property
    def contract_lens(self) -> Lens:
        # Declaration-only lens: never fired by the wavefront, used as the
        # provenance id for oracle-produced atoms and checked by Store.verify.
        return Lens(guard=self.requires, adds=self.produces, tags=self.tags,
                    kind="oracle_contract", source="oracle:" + self.name,
                    name=self.name, stratum=max(1, 0))


class OracleBank:
    def __init__(self, registry: Registry):
        self.registry = registry
        self.oracles: dict[str, Oracle] = {}
        self.contract_lid: dict[str, int] = {}

    def register(self, o: Oracle):
        self.oracles[o.name] = o
        self.contract_lid[o.name] = self.registry.add_lens(o.contract_lens, o.module)

    def for_goal(self, a: Atom) -> list[tuple[Oracle, dict]]:
        out = []
        for name in sorted(self.oracles):
            o = self.oracles[name]
            for p in o.produces:
                b = unify(p, a)
                if b is not None:
                    out.append((o, b))
        return out


@dataclass
class Contract:
    """A typed effect summary. Oracles *compute*; lenses *declare*."""
    key: str
    name: str
    kind: str                 # "oracle" | "lens"
    requires: tuple
    produces: tuple
    cost: int
    lid: int = 0


@dataclass
class PlanStep:
    contract: str
    kind: str
    bindings: dict
    depth: int

    @property
    def key(self):
        return (self.contract, bindings_key(self.bindings), self.depth)


@dataclass
class Plan:
    steps: list[PlanStep] = field(default_factory=list)
    goal: list[Atom] = field(default_factory=list)
    cost: int = 0
    explored: int = 0
    note: str = ""

    def describe(self) -> list[str]:
        return [s.contract for s in reversed(self.steps)]


class Planner:
    """Deterministic A* backward chaining over typed effect summaries.

    Contracts come from (a) certified oracles and (b) ordinary lens rules.  The
    latter cost zero and are not executed -- the wavefront materialises them --
    but they let the planner compose a *chain* of capabilities and produce an
    explicit, checkable composition certificate.
    """

    def __init__(self, bank: OracleBank, engine: Engine, max_depth=6, max_steps=12):
        self.bank = bank
        self.engine = engine
        self.max_depth = max_depth
        self.max_steps = max_steps
        self.contracts: dict[str, Contract] = {}
        for name in sorted(bank.oracles):
            o = bank.oracles[name]
            self.contracts["oracle:" + name] = Contract(
                "oracle:" + name, name, "oracle", o.requires, o.produces, o.cost,
                bank.contract_lid.get(name, 0))
        for lid, L in sorted(engine.registry.lenses.items()):
            if L.kind != "rule" or not L.guard or not L.adds:
                continue
            req = tuple(g for g in L.guard if not hasattr(g, "atom"))
            if not req:
                continue
            self.contracts[f"lens:{lid}"] = Contract(
                f"lens:{lid}", L.name or str(lid), "lens", req, L.adds, 0, lid)

    def contracts_for_goal(self, a: Atom) -> list[tuple[Contract, dict]]:
        out = []
        for key in sorted(self.contracts):
            c = self.contracts[key]
            for p in c.produces:
                b = unify(p, a)
                if b is not None:
                    out.append((c, b))
        return out

    def plan(self, goals: list[Atom], provided=()) -> Plan | None:
        """`provided` are atoms the caller/harness will supply (used to plan a
        composition before the facts are injected)."""
        provided_atoms = [parse_atom(x) if isinstance(x, str) else x for x in provided]

        def will_be_supplied(target):
            return any(unify(target, p) is not None for p in provided_atoms)

        start = tuple(sorted(set(g.key for g in goals)))
        frontier = [(0, 0, 0, start, [], frozenset())]
        best = {start: 0}
        counter = 0
        explored = 0
        while frontier:
            frontier.sort(key=lambda x: (x[0], x[1], x[2]))
            _, gc, _, pending, steps, done = frontier.pop(0)
            explored += 1
            if explored > 6000 or len(steps) > self.max_steps:
                break
            if not pending:
                return Plan(steps=steps, goal=goals, cost=gc, explored=explored,
                            note="backward-chained contract composition")
            target = parse_atom(pending[0])
            if self.engine.query(target) or will_be_supplied(target):
                frontier.append((gc, gc, counter + 1, pending[1:], steps, done))
                counter += 1
                continue
            matches = [x for x in self.contracts_for_goal(target)
                       if x[0].key not in done]
            for c, b in matches:
                subs = tuple(sorted(set(pending[1:]) |
                                   {g.substitute(b).key for g in c.requires}))
                ngc = gc + c.cost
                h = len(subs) + sum(1 for s in subs
                                    if not self.engine.query(parse_atom(s))
                                    and not will_be_supplied(parse_atom(s)))
                sk = (subs, frozenset(sorted(done | {c.key})))
                if best.get(sk, 10 ** 9) <= ngc:
                    continue
                best[sk] = ngc
                counter += 1
                frontier.append((ngc + h, ngc, counter, subs,
                                 steps + [PlanStep(c.key, c.kind, b, len(steps))],
                                 done | frozenset({c.key})))
        return None

    def execute(self, plan: Plan, engine: Engine) -> list[dict]:
        """Execute oracle contracts in dependency order, then certify lens steps."""
        receipts = []
        order = list(reversed(plan.steps))
        for step in order:
            if step.kind != "oracle":
                continue
            o = self.bank.oracles[step.contract.split(":", 1)[1]]
            t0 = time.perf_counter()
            res = o.solve(engine.store, step.bindings)
            ms = (time.perf_counter() - t0) * 1000
            o.calls += 1
            o.total_ms += ms
            ok, why = o.verify(engine.store, step.bindings, res)
            if not ok:
                raise CertificateError(f"{o.name}: certificate rejected: {why}")
            for a in res.adds:
                if not any(unify(p, a) is not None for p in o.produces):
                    raise CertificateError(f"{o.name}: produced {a} outside contract")
            support = []
            for r in o.requires:
                for x in engine.query(r.substitute(step.bindings)):
                    support.append(x.aid)
            support = tuple(sorted(set(support)))
            lid = self.bank.contract_lid[o.name]
            new = []
            for a in res.adds:
                depth = 1 + max((engine.store.tickets[s].depth for s in support
                                 if s in engine.store.tickets), default=0)
                t = Ticket(a.aid, lid, bindings_key(step.bindings), support, (),
                           0, o.tags, engine.store.epoch, depth)
                if engine.store.add(a, t) is not None:
                    new.append(a.aid)
                    engine.counters["atoms_added"] += 1
            engine.counters["oracles"] += 1
            engine.contract_results.append({"oracle": o.name, "certificate": res.certificate})
            engine.registry.contract_outputs.setdefault(lid, set()).update(
                a.aid for a in res.adds)
            engine._enqueue(new)
            receipts.append({"step": "oracle:" + o.name, "ms": round(ms, 3),
                             "certificate": res.certificate, "verification": why,
                             "note": res.note,
                             "atoms": [pretty_atom(a) for a in res.adds]})
        # lens composition steps are certified by the wavefront's proof tickets
        for step in order:
            if step.kind != "lens":
                continue
            lid = int(step.contract.split(":", 1)[1])
            L = engine.registry.lenses[lid]
            derived = [aid for aid, t in engine.store.tickets.items() if t.lid == lid]
            receipts.append({"step": f"lens:{L.name}", "verified": bool(derived),
                             "derived_atoms": len(derived),
                             "certificate": {"type": "proof_ticket", "lens": L.key}})
            if not derived:
                raise CertificateError(f"composition gap: lens {L.name} produced nothing")
        return receipts
