"""
STRATA / runtime.py -- the system facade (v1.1).

`Strata` owns one registry, one weave, one oracle bank, one planner and one
learner.  It exposes:
  * task(...)          structured goal execution with proof + certificate
  * chat(...)          deterministic language front, follow-ups, clause chaining
  * update(...)        incremental knowledge acquisition / retraction
  * prove(...)         verifiable derivation tree
  * learn(...)         trace-compression knowledge induction
  * capabilities()     authoritative, machine-readable capability catalog
  * batch(...)         several tasks in one deterministic pass
  * snapshot/save/load portable, verified knowledge snapshots
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass

from .engine import Budget, BudgetExceeded, Engine, RunResult
from .knowledge import available_modules, load_world
from .learn import Learner
from .oracles import build_bank
from .parser import Parsed, Parser
from .skills import CertificateError, Planner
from .terms import Atom, parse_atom, pretty_atom
from . import snapshot as snapmod

__all__ = ["Strata"]


def _fmt_answer(answers: list[Atom], max_items=24) -> str:
    if not answers:
        return "No answer found in the materialised state."
    lines = [f"{len(answers)} result(s):"]
    for a in answers[:max_items]:
        lines.append("  " + pretty_atom(a))
    if len(answers) > max_items:
        lines.append(f"  ... {len(answers) - max_items} more")
    return "\n".join(lines)


class Strata:
    def __init__(self, names: list[str] | None = None, extras: int = 0,
                 mode: str = "incremental", budget: Budget | None = None,
                 learning: bool = True, seed: int = 0, today=None):
        if names is None:
            names = [n for n in available_modules() if not n.startswith("extra_")]
            names += [f"extra_{i:02d}" for i in range(extras)]
        self.names = names
        self.registry = load_world(names=names)
        self.bank = build_bank(self.registry)
        self.engine = Engine(self.registry, budget=budget, mode=mode)
        self.planner = Planner(self.bank, self.engine)
        self.learner = Learner(self.engine)
        self.parser = Parser(self.engine.store, self.registry, today=today)
        self.learning = learning
        self.seed = seed
        self.history: list[dict] = []
        self._last_parse: Parsed | None = None
        self._last_text: str = ""
        self.engine.activate(["core"])
        self.cold_ms = 0.0

    @staticmethod
    def _t0():
        return time.perf_counter()

    # ------------------------------------------------------------------
    def update(self, assert_=(), retract=(), tags=()) -> dict:
        """Incremental knowledge acquisition: only the affected cone recomputes."""
        self.engine.begin()
        before = self.engine.store.root()
        for s in retract:
            self.engine.remove_fact(s)
        for s in assert_:
            self.engine.add_fact(s, module="<dynamic>", tags=tags)
        self.engine.activate(tags)
        return {"added": list(assert_), "removed": list(retract),
                "root_before": before, "root_after": self.engine.store.root(),
                "atoms": len(self.engine.store.atoms),
                "revoked": self.engine.counters["atoms_revoked"]}

    # ------------------------------------------------------------------
    def task(self, t: dict, keep: bool = False) -> dict:
        self.engine.begin()
        t0 = time.perf_counter()
        pre = {a.key for a in self.engine.store.atoms.values()}
        asserts = [str(x) for x in t.get("assert", [])]
        retracts = [str(x) for x in t.get("retract", [])]
        tags = list(t.get("tags", []))
        goals = [parse_atom(g) if isinstance(g, str) else g for g in t.get("goal", [])]
        query = t.get("query", "")
        failure = ""
        receipts: list[dict] = []
        plan_desc: list[str] = []
        injected: list[int] = []
        try:
            for s in retracts:
                self.engine.remove_fact(s)
            for s in asserts:
                before = set(self.registry.lenses)
                lid = self.engine.add_fact(s, module="<dynamic>", tags=tags)
                if lid not in before:       # never clean up pre-existing knowledge
                    injected.append(lid)
            self.engine.activate(tags)
            plan = self.planner.plan(goals) if goals else None
            if plan:
                plan_desc = plan.describe()
                receipts = self.planner.execute(plan, self.engine)
            elif goals and not all(self.engine.query(g) for g in goals):
                failure = "no compositional plan for the goal set"
        except (CertificateError, BudgetExceeded) as e:
            failure = f"{type(e).__name__}: {e}"
        except Exception as e:                      # transparent, never silent
            failure = f"{type(e).__name__}: {e}"
        answers: list[Atom] = []
        if query:
            answers = self.engine.query(query)
        solved = all(self.engine.query(g) for g in goals) if goals else bool(answers)
        ok, errs = self.engine.check_integrity()
        post = {a.key for a in self.engine.store.atoms.values()}
        # episode recording (pre-state, delta, support cone, trace)
        cone = []
        for a in answers[:3]:
            stack, seen = [a.aid], set()
            while stack and len(cone) < 14:
                x = stack.pop()
                if x in seen:
                    continue
                seen.add(x)
                tk = self.engine.store.tickets.get(x)
                if tk:
                    # context = *support* cone only, never the conclusion itself
                    if x != a.aid and x in self.engine.store.atoms:
                        cone.append(self.engine.store.atoms[x].key)
                    stack.extend(tk.support)
        if self.learning:
            self.learner.observe(
                goal=goals[0].key if goals else t.get("id", "chat"),
                pre=pre, added=post - pre, context=cone,
                answer=[a.key for a in answers[:4]],
                lens_sequence=self.engine.trace.lens_sequence[-40:],
                success=solved and not failure, tag=t.get("family", "generic"))
        proof = [self.engine.store.proof(a.aid, self.registry, depth=5)
                 for a in answers[:2]]
        result = {
            "ok": solved and not failure and ok,
            "solved": solved, "failure": failure,
            "answers": [a.key for a in answers],
            "answer_text": _fmt_answer(answers),
            "plan": plan_desc, "receipts": receipts,
            "activated": sorted(self.engine.active),
            "counters": dict(self.engine.counters),
            "proof": proof,
            "integrity": {"ok": ok, "errors": errs[:5]},
            "trace_fingerprint": self.engine.trace.fingerprint(),
            "duration_ms": round((time.perf_counter() - t0) * 1000, 3),
            "state_root": self.engine.store.root(),
            "atoms": len(self.engine.store.atoms),
        }
        # transparent cleanup: injected task facts and their derivation cone
        if not keep:
            for lid in injected:
                self.engine.remove_lens(lid)
            for s in retracts:
                self.engine.add_fact(s, module="<dynamic>", tags=tags)
        self.history.append({"id": t.get("id"), "family": t.get("family"),
                             "ok": result["ok"], "ms": result["duration_ms"]})
        return result

    # ------------------------------------------------------------------
    def batch(self, tasks, keep: bool = False) -> dict:
        """Execute several task specs in one pass, in the given order."""
        out = []
        for t in tasks:
            out.append(self.task(t, keep=keep))
        return {"count": len(out), "ok": all(x["ok"] for x in out),
                "results": out, "state_root": self.engine.store.root(),
                "trace_fingerprint": self.engine.trace.fingerprint()}

    # ------------------------------------------------------------------
    def chat(self, text: str) -> dict:
        self.engine.begin()
        parts = self._clauses(text)
        if len(parts) > 1:
            return self._multi(parts)
        p: Parsed = self.parser.parse(text)
        if not p.ok:
            resolve = getattr(self.parser, "followup", None)
            alt = resolve(text, self._last_parse) if resolve else None
            if alt and alt.ok:
                p = alt
                p.certificate["resolved_followup_of"] = self._last_text
            else:
                return {"ok": False, "role": "assistant",
                        "content": self._failure_text(p),
                        "parse": p.as_dict(), "transparent_failure": True}
        if p.ok and p.kind == "task":
            self._last_parse, self._last_text = p, text
        if p.kind == "meta":
            return self._meta(p)
        if p.kind == "update":
            u = self.update(assert_=p.assert_, retract=p.retract)
            return {"ok": True, "role": "assistant",
                    "content": f"Knowledge updated. New state root {u['root_after']}, "
                               f"{u['atoms']} atoms materialised.",
                    "parse": p.as_dict(), "update": u}
        if p.kind == "query":
            ans = self.engine.query(p.query)
            return {"ok": True, "role": "assistant", "content": _fmt_answer(ans),
                    "parse": p.as_dict(), "answers": [a.key for a in ans]}
        t = {"id": "chat", "family": p.certificate.get("category", "generic"),
             "assert": p.assert_, "retract": p.retract, "goal": p.goal,
             "query": p.query, "tags": p.tags}
        r = self.task(t)
        content = r["answer_text"]
        if r["plan"]:
            content += "\nComposition: " + " -> ".join(r["plan"])
        if r["failure"]:
            content += "\nFailure: " + r["failure"]
        return {"ok": r["ok"], "role": "assistant", "content": content,
                "parse": p.as_dict(), "runtime": r}

    def _clauses(self, text: str) -> list[str]:
        """Split on explicit chaining only, and only if every clause is a task."""
        if not re.search(r"\s+(?:and\s+)?then\s+|\s*;\s*", text):
            return [text]
        cs = [c.strip() for c in re.split(r"\s+(?:and\s+)?then\s+|\s*;\s*", text) if c.strip()]
        if len(cs) > 1 and all((lambda q: q.ok and q.kind == "task")(self.parser.parse(c)) for c in cs):
            return cs
        return [text]

    def _multi(self, parts: list[str]) -> dict:
        rs = [self.chat(c) for c in parts]
        text = "\n\n".join(f"[{i + 1}/{len(rs)}] {c}\n{r['content']}"
                           for i, (c, r) in enumerate(zip(parts, rs)))
        answers = [a for r in rs for a in r.get("runtime", {}).get("answers", r.get("answers", []))]
        return {"ok": all(r["ok"] for r in rs), "role": "assistant",
                "content": text, "answers": answers,
                "parse": {"multi": True, "clauses": parts,
                          "parts": [r.get("parse", {}) for r in rs]},
                "parts": rs, "state_root": self.engine.store.root()}

    def _meta(self, p: Parsed) -> dict:
        if p.meta == "prove":
            arg = p.argument
            pat = arg if "(" in arg else arg
            try:
                txt = self.engine.explain(pat)
            except Exception:
                txt = f"Could not resolve a proof target from '{arg}'."
            return {"ok": True, "role": "assistant", "content": "Proof:\n" + txt,
                    "parse": p.as_dict()}
        if p.meta == "state":
            return {"ok": True, "role": "assistant",
                    "content": _fmt_state(self.engine.state()), "parse": p.as_dict(),
                    "state": self.engine.state()}
        if p.meta == "learn":
            r = self.learn()
            return {"ok": True, "role": "assistant",
                    "content": f"Induced {len(r['episode_lenses'])} generalised lenses "
                               f"and {len(r['macros'])} macros; "
                               f"{r['rejected']} candidates rejected by replay.",
                    "parse": p.as_dict(), "learning": r}
        if p.meta in ("help", "capabilities"):
            return {"ok": True, "role": "assistant",
                    "content": self.parser.help_text(),
                    "capabilities": self.capabilities(), "parse": p.as_dict()}
        if p.meta == "examples":
            caps = [c for c in self.capabilities() if c["category"] != "meta"]
            lines = ["One working example per capability:", ""] + \
                    [f"  - {c['example']}" for c in caps]
            return {"ok": True, "role": "assistant", "content": "\n".join(lines),
                    "capabilities": caps, "parse": p.as_dict()}
        if p.meta == "about":
            from . import __version__
            return {"ok": True, "role": "assistant",
                    "content": (f"STRATA {__version__} -- deterministic symbolic substrate. "
                                f"Exact terms, certified oracles, re-executable proof tickets, "
                                f"no neural model. Modules: {', '.join(self.names)}. "
                                f"Try 'help' or 'show examples'."),
                    "parse": p.as_dict()}
        return {"ok": False, "role": "assistant", "content": "Unknown meta request",
                "parse": p.as_dict()}

    @staticmethod
    def _failure_text(p: Parsed) -> str:
        s = "I could not ground that request into any known capability (transparent failure).\n"
        if p.expected:
            s += "Closest capabilities: " + ", ".join(p.expected) + ".\n"
        if p.uncover:
            s += "Unrecognised tokens: " + ", ".join(p.uncover) + ".\n"
        s += "Try one of:\n" + "\n".join("  - " + x for x in p.suggestions)
        if p.certificate.get("reason"):
            s += f"\nReason: {p.certificate['reason']}"
        if p.certificate.get("help"):
            s += "\n" + p.certificate["help"]
        return s

    # ------------------------------------------------------------------
    def capabilities(self, include_meta: bool = True) -> list[dict]:
        f = getattr(self.parser, "capabilities", None)
        return f(include_meta) if f else []

    def prove(self, pattern: str) -> dict:
        ans = self.engine.query(pattern)
        return {"pattern": pattern, "matches": [a.key for a in ans],
                "tree": [self.engine.store.proof(a.aid, self.registry, depth=6)
                         for a in ans[:3]],
                "text": self.engine.explain(pattern)}

    def learn(self) -> dict:
        ep = self.learner.induce()
        mac = self.learner.induce_macros()
        self.engine.activate(self.engine.last_goal_tags)
        return {"episode_lenses": ep, "macros": mac,
                "rejected": len(self.learner.rejected),
                "summary": self.learner.summary()}

    # -- snapshots ------------------------------------------------------
    def snapshot(self) -> dict:
        return snapmod.export_snapshot(self)

    def restore(self, snap: dict) -> dict:
        return snapmod.restore_snapshot(self, snap)

    def save(self, path: str) -> dict:
        return snapmod.save_snapshot(self, path)

    def load(self, path: str) -> dict:
        return snapmod.load_snapshot(self, path)

    def state(self) -> dict:
        d = self.engine.state()
        d["oracles"] = {n: {"calls": o.calls, "ms": round(o.total_ms, 2),
                            "cost": o.cost} for n, o in self.bank.oracles.items()}
        d["learning"] = self.learner.summary()
        ok, errs = self.engine.check_integrity()
        d["integrity"] = {"ok": ok, "errors": errs[:5]}
        d["capabilities"] = len(self.capabilities())
        from . import __version__
        d["version"] = __version__
        return d


def _fmt_state(s: dict) -> str:
    st = s["store"]
    return (f"STRATA state: {st['atoms']} atoms, {s['lenses']} lenses, "
            f"{s['modules']} modules; active={','.join(s['active_modules'])}; "
            f"firings={s['firings_registered']}; "
            f"nodes_touched={s['counters']['nodes_touched']}; root={st['root']}")
