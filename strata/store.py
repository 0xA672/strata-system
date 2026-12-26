"""
STRATA / store.py -- materialised state with an exact incremental proof weave.

Every derived atom carries a **Ticket**: the lens that produced it, the exact
bindings, the ids of the supporting atoms, and any negative (absence) checks.
Tickets form a DAG (the *weave*).  A reverse dependency index makes an update
touch only the transitive cone above the changed atom instead of recomputing
the world.  `verify()` re-executes every ticket from scratch, so the weave is
not trusted -- it is checked.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .lenses import Lens, ground_atom
from .terms import Atom, Term, bindings_key, hcomb, pretty_atom


@dataclass(frozen=True)
class Ticket:
    aid: int
    lid: int                       # producing lens (0 = injected input)
    bindings: tuple = ()           # (var-tid, term-tid) pairs
    support: tuple[int, ...] = ()  # ids of guard atoms actually used
    neg_keys: tuple[str, ...] = ()
    stratum: int = 0
    tags: frozenset[str] = frozenset()
    epoch: int = 0
    depth: int = 0

    @property
    def key(self) -> str:
        return f"{self.aid}:{self.lid}:{self.support}:{sorted(self.neg_keys)}"


class Store:
    def __init__(self):
        self.atoms: dict[int, Atom] = {}
        self.tickets: dict[int, Ticket] = {}
        self.by_rel: dict[str, set[int]] = {}
        self.by_sig: dict[tuple, set[int]] = {}
        self.rev_deps: dict[int, set[int]] = {}
        self.neg_index: dict[str, set[int]] = {}
        self.epoch = 0
        self.stats = {"added": 0, "duplicates": 0, "revoked": 0, "cascade": 0}

    # -- indices ------------------------------------------------------------
    def _index(self, aid: int, a: Atom):
        self.by_rel.setdefault(a.rel, set()).add(aid)
        for i, t in enumerate(a.args):
            self.by_sig.setdefault((a.rel, i, t.tid), set()).add(aid)
        for i, t in enumerate(a.args):
            pass

    def _unindex(self, aid: int, a: Atom):
        s = self.by_rel.get(a.rel)
        if s:
            s.discard(aid)
            if not s:
                del self.by_rel[a.rel]
        for i, t in enumerate(a.args):
            k = (a.rel, i, t.tid)
            s = self.by_sig.get(k)
            if s:
                s.discard(aid)
                if not s:
                    del self.by_sig[k]

    # -- mutation -----------------------------------------------------------
    def add(self, a: Atom, ticket: Ticket | None = None) -> int | None:
        aid = a.aid
        if aid in self.atoms:
            self.stats["duplicates"] += 1
            return None
        self.atoms[aid] = a
        self._index(aid, a)
        t = ticket or Ticket(aid, 0, (), (), (), 0, frozenset(), self.epoch, 0)
        self.tickets[aid] = t
        self.stats["added"] += 1
        for s in t.support:
            self.rev_deps.setdefault(s, set()).add(aid)
        for k in t.neg_keys:
            self.neg_index.setdefault(k, set()).add(aid)
        self.epoch += 1
        return aid

    def revoke(self, aid: int, reason: str = "") -> list[int]:
        """Remove atom + transitive dependents. Returns revoked ids in order."""
        out: list[int] = []
        stack = [aid]
        seen = set()
        while stack:
            x = stack.pop()
            if x in seen or x not in self.atoms:
                continue
            seen.add(x)
            for d in sorted(self.rev_deps.get(x, ()), reverse=True):
                if d != x:
                    stack.append(d)
                    self.stats["cascade"] += 1
            out.append(x)
        for x in out:
            a = self.atoms.pop(x)
            t = self.tickets.pop(x)
            self._unindex(x, a)
            for s in t.support:
                s_set = self.rev_deps.get(s)
                if s_set:
                    s_set.discard(x)
                    if not s_set:
                        del self.rev_deps[s]
            for k in t.neg_keys:
                s_set = self.neg_index.get(k)
                if s_set:
                    s_set.discard(x)
                    if not s_set:
                        del self.neg_index[k]
            self.stats["revoked"] += 1
        self.epoch += 1
        return out

    def violate_negations(self, a: Atom) -> list[int]:
        """Atoms whose negative checks are invalidated by the appearance of `a`."""
        return sorted(self.neg_index.get(a.key, ()))

    # -- queries ------------------------------------------------------------
    def candidates(self, rel: str, ground_args: dict[int, int]) -> list[int]:
        """Exact index probe: relation + (position, term-id) constraints."""
        sets = [self.by_rel.get(rel, set())]
        for pos, tid in ground_args.items():
            s = self.by_sig.get((rel, pos, tid))
            if not s:
                return []
            sets.append(s)
        sets.sort(key=len)
        if not sets[0]:
            return []
        out = set(sets[0])
        for s in sets[1:]:
            out &= s
        return sorted(out)

    def all_of(self, rel: str) -> list[Atom]:
        return [self.atoms[i] for i in sorted(self.by_rel.get(rel, ()))]

    # -- integrity ----------------------------------------------------------
    def root(self) -> int:
        return hcomb(*sorted(self.atoms.keys()))

    def verify(self, registry) -> tuple[bool, list[str]]:
        """Re-execute every ticket: guard must re-unify, body must reproduce atom."""
        from .terms import unify
        errs = []
        for aid in sorted(self.atoms):
            a, t = self.atoms[aid], self.tickets[aid]
            if t.lid == 0:
                continue
            L = registry.lenses.get(t.lid)
            if L is None:
                errs.append(f"{a}: lens {t.lid} missing")
                continue
            # Re-derive the substitution by unifying positive guard atoms with
            # the recorded supports (support is stored in guard order).
            b = {}
            pos = [g for g in L.guard if not hasattr(g, "atom")]
            for g, sa in zip(pos, t.support):
                if sa not in self.atoms:
                    errs.append(f"{a}: support {sa} missing")
                    break
                bb = unify(g, self.atoms[sa], b)
                if bb is None:
                    errs.append(f"{a}: support no longer unifies with {g}")
                    break
                b = bb
            if L.kind == "oracle_contract":
                # A contract only declares the *shape* of the oracle's output;
                # exact values come from the recorded, independently verified
                # certificate.  An atom claiming an unverified oracle result is
                # rejected here (forged-provenance detection).
                if not any(unify(add, a) is not None for add in L.adds):
                    errs.append(f"{a}: does not match oracle contract {L.name}")
                elif aid not in registry.contract_outputs.get(t.lid, ()):
                    errs.append(f"{a}: oracle provenance not backed by a verified certificate")
                continue
            for add in L.adds:
                try:
                    produced = ground_atom(add, b)
                except Exception as e:
                    errs.append(f"{a}: body eval {e}")
                    continue
                if produced.aid == aid:
                    break
            else:
                errs.append(f"{a}: no ticket lens body reproduces atom")
        return (not errs), errs

    def proof(self, aid: int, registry, depth: int = 12) -> dict:
        """Verifiable proof tree (ticket chain), bounded for display."""
        if aid not in self.atoms:
            return {"atom": None, "error": "absent"}
        t = self.tickets[aid]
        node = {
            "atom": pretty_atom(self.atoms[aid]),
            "lens": t.lid,
            "lens_key": registry.lenses[t.lid].key if t.lid in registry.lenses else "input",
            "stratum": t.stratum,
            "bindings": [list(x) for x in t.bindings],
            "negations": list(t.neg_keys),
        }
        if depth > 0 and t.support:
            node["support"] = [self.proof(s, registry, depth - 1) for s in t.support]
        return node

    def proof_text(self, aid: int, registry, depth: int = 8, indent: int = 0) -> str:
        if aid not in self.atoms:
            return ""
        t = self.tickets[aid]
        L = registry.lenses.get(t.lid)
        label = (L.name or L.kind) if L else "input"
        s = "  " * indent + f"- {pretty_atom(self.atoms[aid])}   [via {label}"
        if t.neg_keys:
            s += f", absent: {','.join(t.neg_keys)}"
        s += "]\n"
        if depth > 0:
            for x in t.support:
                s += self.proof_text(x, registry, depth - 1, indent + 1)
        return s

    def summary(self) -> dict:
        return {"atoms": len(self.atoms), "relations": len(self.by_rel),
                "epoch": self.epoch, "root": self.root(), **self.stats}
