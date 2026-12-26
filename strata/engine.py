"""
STRATA / engine.py -- deterministic incremental wavefront executor.

Execution is a *delta-driven join network*: a newly materialised atom wakes only
the lenses registered on (relation, argument-position, term-id).  A firing is a
tuple (lens, substitution, supports); prohibiting duplicate firings makes the
fixpoint idempotent and terminating.  All iteration is over content ids in a
stable total order, hence byte-identical traces across runs and machines.

Update semantics are truth-maintenance, not recomputation: removing a lens or
an atom cascades through the reverse dependency index, drops the corresponding
firings, and resumes the wavefront from the surviving frontier.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from .lenses import (Constraint, Expr, FArg, Lens, Module, Registry,
                     EvaluationError, ground_atom, fact)
from .store import Store, Ticket
from .terms import (Atom, NegAtom, Term, bindings_key, h64, num, parse_atom,
                    pretty_atom, sym, unify)


class BudgetExceeded(Exception):
    def __init__(self, what, trace):
        super().__init__(what)
        self.what = what
        self.trace = trace


@dataclass
class Firing:
    lid: int
    bindings: tuple
    support: tuple[int, ...]
    produced: tuple[int, ...]
    deleted: tuple[int, ...]
    order: int


@dataclass
class Trace:
    firings: list[Firing] = field(default_factory=list)
    lens_sequence: list[int] = field(default_factory=list)
    revocations: list[tuple[int, str]] = field(default_factory=list)

    def add(self, f: Firing):
        self.firings.append(f)
        self.lens_sequence.append(f.lid)

    def fingerprint(self) -> int:
        from .terms import hcomb
        return hcomb(*self.lens_sequence)


@dataclass
class RunResult:
    ok: bool
    goal: str = ""
    answer: list[Atom] = field(default_factory=list)
    answer_text: str = ""
    trace: Trace = field(default_factory=Trace)
    activated: list[str] = field(default_factory=list)
    counters: dict = field(default_factory=dict)
    proof: list[dict] = field(default_factory=list)
    failure: str = ""
    duration_ms: float = 0.0
    mode: str = "incremental"

    def as_dict(self) -> dict:
        return {
            "ok": self.ok, "goal": self.goal,
            "answer": [a.key for a in self.answer],
            "answer_text": self.answer_text,
            "activated_modules": self.activated,
            "counters": self.counters,
            "proof": self.proof,
            "failure": self.failure,
            "duration_ms": round(self.duration_ms, 3),
            "mode": self.mode,
            "trace_fingerprint": self.trace.fingerprint(),
            "firings": len(self.trace.firings),
        }


@dataclass
class Budget:
    max_firings: int = 20000
    max_atoms: int = 20000
    max_depth: int = 24
    max_oracles: int = 32
    max_ms: float = 5000.0


class Engine:
    def __init__(self, registry: Registry | None = None, store: Store | None = None,
                 budget: Budget | None = None, mode: str = "incremental"):
        self.registry = registry or Registry()
        self.store = store or Store()
        self.budget = budget or Budget()
        self.mode = mode                       # "incremental" | "naive"
        self.active: set[str] = set()
        self.firings: dict[tuple[int, tuple], Firing] = {}
        self.firing_by_support: dict[int, set[tuple]] = {}
        self.contract_results: list[dict] = []
        self.trace = Trace()
        self.counters = {"firings": 0, "join_probes": 0, "atoms_added": 0,
                         "atoms_revoked": 0, "oracles": 0, "nodes_touched": 0,
                         "neg_checks": 0, "wave_steps": 0}
        self._t0 = time.perf_counter()
        self.last_goal_tags: frozenset[str] = frozenset()

    def begin(self):
        """Start a fresh budget window. Budgets must bound an operation, not
        the lifetime of a long-running substrate."""
        self._t0 = time.perf_counter()

    # ------------------------------------------------------------------
    # activation
    # ------------------------------------------------------------------
    def activate(self, tags=(), seed: bool = True) -> set[str]:
        ts = set(tags) | {"core"}
        mods = self.registry.modules_for_tags(ts)
        # Task-injected and learned shards are always-on collaborators; they
        # may be created lazily after the first activation.
        mods |= {"<dynamic>", "learned"}
        self.active = mods
        self.last_goal_tags = frozenset(ts)
        if seed:
            self._enqueue(self._materialise_facts())
        return mods

    def activate_tags(self, extra_tags) -> list[str]:
        """On-demand shard activation when derived atoms cross a tag boundary."""
        ts = set(extra_tags) | set(self.last_goal_tags) | {"core"}
        new = self.registry.modules_for_tags(ts) - self.active
        if new:
            self.active |= new
            self._enqueue(self._materialise_facts(only=new))
        return sorted(new)

    # ------------------------------------------------------------------
    # facts (lenses with an empty guard)
    # ------------------------------------------------------------------
    def _materialise_facts(self, only: set[str] | None = None):
        mods = only or self.active
        cands = []
        for m in sorted(mods):
            for lid in sorted(self.registry.by_module.get(m, ())):
                L = self.registry.lenses[lid]
                if not L.guard and L.kind != "oracle_contract":
                    cands.append((L.order_key(), L))
        out: list[int] = []
        for _, L in sorted(cands, key=lambda x: x[0]):
            f = self._fire(L, {}, (), 0)
            if f:
                out.extend(f.produced)
        return out

    # ------------------------------------------------------------------
    # wavefront
    # ------------------------------------------------------------------
    def inject(self, a: Atom | str, tags=(), support: tuple[int, ...] = (), lid: int = 0) -> int | None:
        a = parse_atom(a) if isinstance(a, str) else a
        self._check_budget()
        depth = 0
        if support:
            depth = 1 + max((self.store.tickets[s].depth for s in support if s in self.store.tickets), default=0)
        t = Ticket(a.aid, lid, (), support, (), 0, frozenset(tags), self.store.epoch, depth)
        aid = self.store.add(a, t)
        if aid is None:
            return None
        self.counters["atoms_added"] += 1
        self._enqueue([aid])
        return aid

    def _enqueue(self, aids):
        """Wavefront over a frontier, in a stable deterministic order."""
        if self.mode == "naive":
            self._naive_fixpoint()
            return
        frontier = sorted(set(aids), key=lambda x: (self.store.tickets[x].stratum if x in self.store.tickets else 0, x))
        steps = 0
        while frontier:
            self._check_budget()
            aid = frontier.pop(0)
            steps += 1
            self.counters["wave_steps"] += 1
            if aid not in self.store.atoms:
                continue
            a = self.store.atoms[aid]
            self.counters["nodes_touched"] += 1
            # (1) absence checks invalidated by this atom
            for d in self.store.violate_negations(a):
                self._revoke(d, "negation violated")
            if aid not in self.store.atoms:
                continue
            # (2) tag-driven on-demand activation of other shards
            t = self.store.tickets[aid]
            if t.tags:
                self.counters["nodes_touched"] += 1
                self.activate_tags(t.tags)
            # (3) delta join: only watchers of this atom's exact signature
            cands = self.registry.candidate_lenses(a, self.active) if self.mode == "incremental" \
                else [(lid, i) for lid, L in sorted(self.registry.lenses.items())
                      if self.registry.lens_module.get(lid) in self.active
                      for i, g in enumerate(L.guard)
                      if not isinstance(g, NegAtom) and g.rel == a.rel]
            self.counters["join_probes"] += len(cands)
            new_atoms: list[int] = []
            for lid, seed_pos in cands:
                L = self.registry.lenses.get(lid)
                if L is None or L.kind == "oracle_contract" or not L.guard:
                    continue
                if L.stratum < (self.store.tickets[aid].stratum if aid in self.store.tickets else 0):
                    continue
                pos_guards = [g for g in L.guard if not isinstance(g, NegAtom)]
                # map watcher index -> positive-guard index
                pidx = -1
                k = 0
                for gi, g in enumerate(L.guard):
                    if isinstance(g, NegAtom):
                        continue
                    if gi == seed_pos:
                        pidx = k
                        break
                    k += 1
                if pidx < 0 or pidx >= len(pos_guards):
                    continue
                for b, sup, negs in self._join(L, pos_guards, pidx, aid):
                    f = self._fire(L, b, sup, 0, negs=negs)
                    if f:
                        new_atoms.extend(f.produced)
            if new_atoms:
                # stable merge: fresh atoms first, ordered by content id
                frontier = sorted(set(frontier) | set(new_atoms),
                                  key=lambda x: (self.store.tickets[x].stratum if x in self.store.tickets else 0, x))
        return

    def _join(self, L: Lens, pos_guards, pidx: int, seed_aid: int):
        """Backtracking join with index probes; seed position pinned to new atom."""
        seed_atom = self.store.atoms.get(seed_aid)
        if seed_atom is None:
            return
        order = [pidx] + [i for i in range(len(pos_guards)) if i != pidx]

        def rec(k: int, b: dict, sup: list, used: list):
            if k == len(order):
                # constraints
                for c in L.constraints:
                    if not c.evaluate(b):
                        return
                # negative guards, stratified
                negs = []
                for g in L.guard:
                    if not isinstance(g, NegAtom):
                        continue
                    ga = ground_atom(g.atom, b)
                    self.counters["neg_checks"] += 1
                    if any(self.store.tickets[x].stratum <= L.stratum
                           for x in self.store.by_rel.get(ga.rel, ())
                           if self.store.atoms[x].key == ga.key):
                        return
                    negs.append(ga.key)
                sup_ordered = tuple(s for _, s in sorted(zip(order, used)))
                yield dict(b), sup_ordered, tuple(sorted(negs))
                return
            gi = order[k]
            g = pos_guards[gi]
            if gi == pidx and k == 0:
                bb = unify(g, seed_atom, b)
                if bb is None:
                    return
                yield from rec(k + 1, bb, sup + [seed_aid], used + [seed_aid])
                return
            ga = {}
            for j, t in enumerate(g.args):
                if isinstance(t, FArg):
                    continue
                v = bb_g = None
                if t.is_var():
                    if t in b:
                        ga[j] = b[t].tid
                else:
                    ga[j] = t.tid
            self.counters["join_probes"] += 1
            ids = self.store.candidates(g.rel, ga)
            for x in ids:
                bb = unify(g, self.store.atoms[x], b)
                if bb is None:
                    continue
                # stratification: supports cannot come from a higher stratum
                if self.store.tickets[x].stratum > L.stratum:
                    continue
                yield from rec(k + 1, bb, sup + [x], used + [x])

        yield from rec(0, {}, [], [])

    # ------------------------------------------------------------------
    # firing
    # ------------------------------------------------------------------
    def _fire(self, L: Lens, b: dict, support: tuple[int, ...], _ignored, negs=()) -> Firing | None:
        bk = bindings_key(b)
        key = (L.lid, bk)
        if key in self.firings:
            return None
        self._check_budget()
        # deletions first (a delta is applied atomically per firing)
        deleted = []
        for d in L.dels:
            try:
                ga = ground_atom(d, b)
            except EvaluationError:
                continue
            if ga.aid in self.store.atoms:
                self._revoke(ga.aid, "delta deletion")
                deleted.append(ga.aid)
        produced = []
        depth = 1 + max((self.store.tickets[s].depth for s in support if s in self.store.tickets), default=0)
        if depth > self.budget.max_depth:
            raise BudgetExceeded(f"derivation depth {depth} exceeds budget at {L.key}", self.trace)
        for add in L.adds:
            try:
                a = ground_atom(add, b)
            except EvaluationError as e:
                self.trace.revocations.append((L.lid, f"eval-fail:{e}"))
                continue
            if not a.is_ground or any(isinstance(x, FArg) for x in a.args):
                continue
            aid = a.aid
            if aid in self.store.atoms:
                continue
            t = Ticket(aid, L.lid, bk, support, tuple(negs), L.stratum,
                       L.tags | frozenset(), self.store.epoch, depth)
            if self.store.add(a, t) is None:
                continue
            produced.append(aid)
            self.counters["atoms_added"] += 1
        f = Firing(L.lid, bk, support, tuple(produced), tuple(deleted), len(self.trace.firings))
        self.firings[key] = f
        for s in support:
            self.firing_by_support.setdefault(s, set()).add(key)
        self.trace.add(f)
        self.counters["firings"] += 1
        return f

    def _revoke(self, aid: int, reason: str):
        if aid not in self.store.atoms:
            return
        # drop firings that depended on this atom
        dead = set()
        for x in self.store.revoke(aid, reason):
            self.counters["atoms_revoked"] += 1
            self.trace.revocations.append((x, reason))
            dead |= self.firing_by_support.pop(x, set())
            for k in list(self.firings):
                if x in self.firings[k].produced:
                    dead.add(k)
        for k in dead:
            f = self.firings.pop(k, None)
            if f:
                for s in f.support:
                    self.firing_by_support.get(s, set()).discard(k)
                for p in f.produced:
                    if p in self.store.atoms:
                        self._revoke(p, "support dropped")

    def _check_budget(self):
        if self.counters["firings"] > self.budget.max_firings:
            raise BudgetExceeded("firing budget exhausted", self.trace)
        if len(self.store.atoms) > self.budget.max_atoms:
            raise BudgetExceeded("atom budget exhausted", self.trace)
        if (time.perf_counter() - self._t0) * 1000 > self.budget.max_ms:
            raise BudgetExceeded("wall-clock budget exhausted", self.trace)

    # ------------------------------------------------------------------
    # baseline mode: full recomputation on every change
    # ------------------------------------------------------------------
    def _naive_fixpoint(self):
        """Baseline: ignore delta index; scan every lens against every atom,
        repeatedly until no change. Deliberately O(lenses x atoms x iterations)."""
        it = 0
        while True:
            it += 1
            if it > 100:
                raise BudgetExceeded("naive fixpoint did not converge", self.trace)
            changed = False
            for lid, L in sorted(self.registry.lenses.items()):
                if self.registry.lens_module.get(lid) not in self.active:
                    continue
                if L.kind == "oracle_contract":
                    continue
                self.counters["join_probes"] += len(L.guard) * max(1, len(self.store.atoms))
                for b, sup, negs in self._naive_join(L):
                    f = self._fire(L, b, sup, 0, negs=negs)
                    if f and f.produced:
                        changed = True
            if not changed:
                break

    def _naive_join(self, L: Lens):
        pos = [g for g in L.guard if not isinstance(g, NegAtom)]

        def rec(k, b, sup):
            if k == len(pos):
                for c in L.constraints:
                    if not c.evaluate(b):
                        return
                negs = []
                for g in L.guard:
                    if isinstance(g, NegAtom):
                        ga = ground_atom(g.atom, b)
                        self.counters["neg_checks"] += 1
                        if ga.aid in self.store.atoms:
                            return
                        negs.append(ga.key)
                yield dict(b), tuple(sup), tuple(negs)
                return
            for aid in sorted(self.store.by_rel.get(pos[k].rel, ())):
                bb = unify(pos[k], self.store.atoms[aid], b)
                if bb is not None:
                    yield from rec(k + 1, bb, sup + [aid])
        yield from rec(0, {}, [])

    # ------------------------------------------------------------------
    # knowledge updates (incremental)
    # ------------------------------------------------------------------
    def add_lens(self, L: Lens, module: str | None = None) -> int:
        before = set(self.registry.modules)
        lid = self.registry.add_lens(L, module)
        m = self.registry.lens_module[lid]
        if m not in before and m in ("<dynamic>", "learned"):
            self.active.add(m)
        if m in self.active:
            if not L.guard:
                f = self._fire(L, {}, (), 0)
                if f:
                    self._enqueue(list(f.produced))
            else:
                # seed from existing matching atoms, not from the entire store
                seeds = []
                for i, g in enumerate(L.guard):
                    if isinstance(g, NegAtom):
                        continue
                    ga = {j: t.tid for j, t in enumerate(g.args)
                          if not isinstance(t, FArg) and t.is_ground()}
                    seeds.extend(self.store.candidates(g.rel, ga))
                self._enqueue(sorted(set(seeds)))
        return lid

    def remove_lens(self, lid: int):
        produced = [aid for aid, t in self.store.tickets.items() if t.lid == lid]
        for aid in sorted(produced):
            self._revoke(aid, "lens retracted")
        self.registry.remove_lens(lid)

    def add_fact(self, a: Atom | str, module: str = "<dynamic>", tags=(), source="api") -> int:
        a = parse_atom(a) if isinstance(a, str) else a
        existing = self.registry.fact_by_atom.get(a.aid)
        if existing is not None:               # knowledge is a set, not a bag
            return existing
        L = fact(a, tags=tags, source=source)
        return self.add_lens(L, module if module in self.registry.modules else None)

    def remove_fact(self, a: Atom | str):
        a = parse_atom(a) if isinstance(a, str) else a
        lid = self.registry.fact_by_atom.get(a.aid)
        if lid is not None:
            self.remove_lens(lid)

    # ------------------------------------------------------------------
    # queries / proofs
    # ------------------------------------------------------------------
    def query(self, pattern: Atom | str) -> list[Atom]:
        p = parse_atom(pattern) if isinstance(pattern, str) else pattern
        ga = {i: t.tid for i, t in enumerate(p.args)
              if not isinstance(t, FArg) and t.is_ground()}
        return [self.store.atoms[x] for x in self.store.candidates(p.rel, ga)
                if unify(p, self.store.atoms[x]) is not None]

    def explain(self, a: Atom | str) -> str:
        p = parse_atom(a) if isinstance(a, str) else a
        out = ""
        for x in self.query(p):
            out += self.store.proof_text(x.aid, self.registry)
        return out or "(no derivation found)"

    def state(self) -> dict:
        return {"store": self.store.summary(), "counters": dict(self.counters),
                "active_modules": sorted(self.active),
                "lenses": len(self.registry.lenses),
                "modules": len(self.registry.modules),
                "firings_registered": len(self.firings),
                "trace_fingerprint": self.trace.fingerprint(),
                "mode": self.mode}

    def check_integrity(self) -> tuple[bool, list[str]]:
        return self.store.verify(self.registry)
