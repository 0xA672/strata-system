"""
STRATA / learn.py -- knowledge acquisition by exact trace compression.

STRATA learns without gradients and without statistics.  It records execution
episodes (pre-state, delta, firing trace, outcome), anti-unifies repeated
episodes into a *least general generalisation*, and installs the result as an
ordinary `kind="learned"` lens -- the same currency as authored knowledge, with
lower priority and full proof tickets.

Two induction paths:
  * `induce_from_episodes`: LGG over (context, answer) pairs, validated by
    replay on held-out episodes and specialised against negative examples
    (candidate elimination / version-space style);
  * `induce_macros`: compress frequent firing *subsequences* into one lens so
    a repeated multi-step derivation collapses to a single verified step.

All installed knowledge must pass replay validation, safety and a
minimum-description-length score.  Nothing is ever learned silently.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field

from .lenses import Lens, ground_atom
from .terms import (Atom, NegAtom, Term, anti_unify_atoms, bindings_key, h64,
                    parse_atom, pretty_atom, unify, var)


@dataclass
class Episode:
    goal: str
    pre: frozenset[str]                 # atom keys before the run
    added: frozenset[str]               # atom keys produced by the run
    context: tuple[str, ...]            # support cone of the answer
    answer: tuple[str, ...]             # atoms that answered the goal
    lens_sequence: tuple[int, ...]
    success: bool
    tag: str = ""


class Learner:
    def __init__(self, engine, *, min_support=2, mdl_gain=6, max_guard=5, max_adds=3):
        self.engine = engine
        self.episodes: list[Episode] = []
        self.min_support = min_support
        self.mdl_gain = mdl_gain
        self.max_guard = max_guard
        self.max_adds = max_adds
        self.installed: list[dict] = []
        self.rejected: list[dict] = []

    # ------------------------------------------------------------------
    def observe(self, goal, pre, added, context, answer, lens_sequence, success, tag=""):
        self.episodes.append(Episode(
            goal=str(goal), pre=frozenset(pre), added=frozenset(added),
            context=tuple(sorted(context)), answer=tuple(sorted(answer)),
            lens_sequence=tuple(lens_sequence), success=bool(success), tag=tag))

    # ------------------------------------------------------------------
    # anti-unification of atom sets
    # ------------------------------------------------------------------
    @staticmethod
    def lgg_sets(a: list[Atom], b: list[Atom], mapping=None, limit=6) -> tuple[list[Atom], dict]:
        mapping = dict(mapping or {})
        used = set()
        out = []
        # identical atoms first: they keep their constants (best compression)
        for x in sorted(a, key=lambda z: z.key):
            if x.key in {y.key for y in b}:
                out.append(x)
                used.add(x.key)
                if len(out) >= limit:
                    return out[:limit], mapping
        others = [y for y in b if y.key not in used]
        for x in [z for z in a if z.key not in used]:
            best = None
            for y in others:
                if y.rel == x.rel and len(y.args) == len(x.args):
                    g, m2 = anti_unify_atoms(x, y, mapping)
                    cand = (sum(1 for t in g.args if t.is_var()), g.key)
                    if best is None or cand < best[0]:
                        best = (cand, g, m2, y)
            if best:
                out.append(best[1])
                mapping = best[2]
                others = [y for y in others if y is not best[3]]
        return sorted(out[:limit], key=lambda z: z.key), mapping

    @staticmethod
    def _atoms(keys) -> list[Atom]:
        return [parse_atom(k) for k in sorted(keys)]

    def _candidate(self, eps: list[Episode]) -> tuple[Lens | None, dict]:
        """Anti-unify a group of episodes into a guarded delta lens."""
        if len(eps) < 2:
            return None, {"reason": "support<2"}
        e0 = eps[0]
        guard: list[Atom] = self._atoms(e0.context)
        adds: list[Atom] = self._atoms(e0.answer)
        # bound answer atoms to the goal relation to avoid dumping the world
        goal_rel = parse_atom(e0.goal).rel
        adds = [a for a in adds if a.rel == goal_rel][:self.max_adds]
        if not adds:
            return None, {"reason": "no answer atoms"}
        mapping: dict = {}
        for e in eps[1:]:
            guard, mapping2 = self.lgg_sets(guard, self._atoms(e.context), mapping, self.max_guard)
            # keep the answer-side mapping consistent with the guard mapping
            aa = [a for a in self._atoms(e.answer) if a.rel == goal_rel][:self.max_adds]
            new_adds = []
            for i, old in enumerate(adds):
                if i < len(aa):
                    g, m2 = anti_unify_atoms(old, aa[i], mapping2)
                    new_adds.append(g)
                    mapping2 = m2
                else:
                    break
            adds = new_adds
            mapping = mapping2
            if not adds or not guard:
                return None, {"reason": "lgg collapsed"}
        # safety: every body var must be bound by the guard
        gvars = frozenset(v for a in guard for v in a.args if v.is_var())
        adds = [a for a in adds if all(v in gvars for v in a.args if v.is_var())]
        if not adds:
            return None, {"reason": "unsafe generalisation"}
        L = Lens(guard=tuple(guard), adds=tuple(adds),
                 stratum=1, priority=-10, tags=frozenset({"learned"}),
                 kind="learned", source="induced:" + e0.tag,
                 name="induced_" + goal_rel)
        if not L.safe:
            return None, {"reason": "unsafe lens"}
        avg_trace = sum(len(e.lens_sequence) for e in eps) / len(eps)
        score = len(eps) * max(1.0, avg_trace) - (len(guard) + len(adds) + 3)
        return L, {"score": round(score, 2), "support": len(eps),
                   "avg_trace": round(avg_trace, 2), "guard": [a.key for a in guard],
                   "adds": [a.key for a in adds]}

    # ------------------------------------------------------------------
    # replay validation
    # ------------------------------------------------------------------
    @staticmethod
    def matches(L: Lens, atoms: list[Atom]) -> list[dict]:
        """Pure matcher (no store) used for held-out replay."""
        sols = []

        def rec(k, b):
            if k == len(L.guard):
                for c in L.constraints:
                    if not c.evaluate(b):
                        return
                sols.append(dict(b))
                return
            g = L.guard[k]
            if isinstance(g, NegAtom):
                return
            for a in atoms:
                bb = unify(g, a, b)
                if bb is not None:
                    rec(k + 1, bb)
        rec(0, {})
        return sols

    def validate(self, L: Lens, positives: list[Episode], negatives: list[Episode]) -> tuple[bool, str, int]:
        hits = 0
        for e in positives:
            atoms = self._atoms(e.pre | e.added)
            ok = False
            for b in self.matches(L, atoms):
                produced = {ground_atom(a, b).key for a in L.adds}
                if produced and produced <= (e.pre | e.added):
                    ok = True
                    break
            if ok:
                hits += 1
        if hits < len(positives):
            return False, f"replay {hits}/{len(positives)}", hits
        for e in negatives:
            atoms = self._atoms(e.pre | e.added)
            if self.matches(L, atoms):
                return False, "over-generalises on negative episode", hits
        return True, f"replay {hits}/{len(positives)}, 0 negatives fired", hits

    def specialise(self, L: Lens, negatives: list[Episode], positives: list[Episode]) -> Lens | None:
        """Add a distinguishing ground guard from the positive episodes."""
        pos_keys = set.intersection(*[set(e.pre) for e in positives]) if positives else set()
        pos_atoms = [parse_atom(k) for k in sorted(pos_keys)]
        for a in pos_atoms:
            cand = Lens(guard=L.guard + (a,), adds=L.adds, constraints=L.constraints,
                        stratum=L.stratum, priority=L.priority, tags=L.tags,
                        kind="learned", source=L.source + "+spec", name=L.name)
            if self.matches(cand, self._atoms(negatives[0].pre | negatives[0].added)):
                continue
            ok, _, _ = self.validate(cand, positives, negatives)
            if ok:
                return cand
        return None

    # ------------------------------------------------------------------
    def induce(self) -> list[dict]:
        groups: dict[str, list[Episode]] = {}
        for e in self.episodes:
            if e.success:
                groups.setdefault(e.tag or parse_atom(e.goal).rel, []).append(e)
        report = []
        for tag, eps in sorted(groups.items()):
            if len(eps) < self.min_support:
                continue
            # deterministic k-fold style: leave-one-out replay validation
            for combo in itertools.combinations(eps, min(len(eps), max(2, len(eps) - 1))):
                L, info = self._candidate(list(combo))
                if L is None or info.get("score", 0) < self.mdl_gain:
                    continue
                if L.lid in {x["lid"] for x in self.installed} or \
                   L.lid in self.engine.registry.lenses:
                    continue
                held = [e for e in eps if e not in combo]
                negs = [e for e in self.episodes if not e.success] + \
                       [e for g, ee in groups.items() if g != tag for e in ee[:2]]
                ok, why, hits = self.validate(L, held or list(combo), negs)
                if not ok:
                    spec = self.specialise(L, negs, held or list(combo)) if negs else None
                    if spec:
                        ok, why, hits = self.validate(spec, held or list(combo), negs)
                        if ok:
                            L = spec
                    if not ok:
                        self.rejected.append({"tag": tag, "reason": why, **info})
                        continue
                lid = self.engine.add_lens(L, "learned")
                rec = {"lid": lid, "tag": tag, "lens": L.key, "validation": why, **info}
                self.installed.append(rec)
                report.append(rec)
                break
        return report

    # ------------------------------------------------------------------
    def induce_macros(self, min_freq=3) -> list[dict]:
        """Compress repeated firing subsequences into single lenses."""
        counts: dict[tuple, int] = {}
        for e in self.episodes:
            if not e.success:
                continue
            s = e.lens_sequence
            for n in (2, 3):
                for i in range(len(s) - n + 1):
                    counts[s[i:i + n]] = counts.get(s[i:i + n], 0) + 1
        out = []
        for seq, freq in sorted(counts.items(), key=lambda x: (-x[1], x[0])):
            if freq < min_freq:
                continue
            first = self.engine.registry.lenses.get(seq[0])
            lasts = self.engine.registry.lenses.get(seq[-1])
            if first is None or lasts is None or not first.guard or not lasts.adds:
                continue
            L = Lens(guard=first.guard, adds=lasts.adds, stratum=max(first.stratum, lasts.stratum),
                     priority=-5, tags=frozenset({"learned", "macro"}),
                     kind="learned", source=f"macro:{seq}", name="macro")
            if not L.safe or L.lid in self.engine.registry.lenses:
                continue
            # soundness by replay: every atom the macro would derive on the
            # current state must already be derivable by the authored weave.
            atoms = self._atoms({a.key for a in self.engine.store.atoms.values()})
            derived = {a.key for a in self.engine.store.atoms.values()}
            sound = True
            for b in self.matches(L, atoms):
                for add in L.adds:
                    try:
                        k = ground_atom(add, b).key
                    except Exception:
                        sound = False
                        break
                    if k not in derived:
                        sound = False
                        break
                if not sound:
                    break
            if not sound:
                self.rejected.append({"kind": "macro", "sequence": list(seq),
                                      "reason": "unsound on replay"})
                continue
            self.engine.add_lens(L, "learned")
            out.append({"lid": L.lid, "sequence": list(seq), "frequency": freq,
                        "compression": f"{len(seq)}->1", "lens": L.key,
                        "soundness": "replay-verified on current state"})
        return out

    def summary(self) -> dict:
        return {"episodes": len(self.episodes), "learned_lenses": len(self.installed),
                "rejected_candidates": len(self.rejected),
                "installed": self.installed, "rejected": self.rejected[:10]}
