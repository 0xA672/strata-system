"""
STRATA / lenses.py -- the universal knowledge currency and the scoped registry.

A **Lens** is a guarded delta-rewrite:

    guard , constraints  |-  (+ atoms) / (- atoms)

Facts, inference rules, procedures, learned macro-operators and (via certified
oracles) bounded search results are ALL lenses.  There is no second
representation for "knowledge" versus "code".  A lens is content-addressed and
lives inside exactly one **Module** (a shard).  Modules declare `provides` tags;
the registry maintains an inverted watcher index so a new atom only ever wakes
the lenses that can possibly match it.

Deterministic primitive expressions (`add`, `mul`, `date_add`, ...) are pure
functions over exact terms; no floats, no randomness, no hidden state.
"""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Callable, Iterable

from .terms import (Atom, NegAtom, Term, auto, h64, hcomb, num, numeric,
                    parse_atom, parse_term, pretty_atom, string, sym, tokenize,
                    var)

# ---------------------------------------------------------------------------
# pure functional primitives
# ---------------------------------------------------------------------------

OPS: dict[str, Callable[..., Term]] = {}


def op(name: str):
    def deco(f):
        OPS[name] = f
        return f
    return deco


def _n(x: Term) -> Fraction:
    return numeric(x)


def _s(x: Term) -> str:
    return str(x.value) if x.kind in ("str", "sym") else x.key


@op("add")
def _add(*a): return num(sum((_n(x) for x in a), Fraction(0)))
@op("sub")
def _sub(a, b): return num(_n(a) - _n(b))
@op("mul")
def _mul(*a):
    r = Fraction(1)
    for x in a:
        r *= _n(x)
    return num(r)
@op("div")
def _div(a, b): return num(_n(a) / _n(b))
@op("mod")
def _mod(a, b): return num(_n(a) % _n(b))
@op("min")
def _min(*a): return num(min(_n(x) for x in a))
@op("max")
def _max(*a): return num(max(_n(x) for x in a))
@op("abs")
def _abs(a): return num(abs(_n(a)))
@op("floor")
def _floor(a): return num(_n(a).numerator // _n(a).denominator)
@op("ceil")
def _ceil(a): return num(-((-_n(a).numerator) // _n(a).denominator))
@op("neg")
def _neg(a): return num(-_n(a))
@op("concat")
def _concat(*a): return string("".join(_s(x) for x in a))
@op("symcat")
def _symcat(*a): return sym("".join(_s(x) for x in a))
@op("str")
def _str(a): return string(_s(a))


def _days(x: Term) -> int:
    s = _s(x)
    return _dt.date.fromisoformat(s[:10]).toordinal()


@op("date_add")
def _date_add(d, k):
    o = _days(d) + int(_n(k))
    return sym(_dt.date.fromordinal(o).isoformat())


@op("date_diff")
def _date_diff(a, b): return num(_days(b) - _days(a))


@op("day_of_week")
def _dow(d): return sym(_dt.date.fromordinal(_days(d)).strftime("%a").lower())


def _clock(x: Term) -> int:
    s = _s(x)
    if ":" in s:
        hh, mm = s.split(":")[:2]
        return int(hh) * 60 + int(mm)
    return int(_n(x))


@op("to_min")
def _to_min(x): return num(_clock(x))
@op("to_clock")
def _to_clock(x):
    v = int(_n(x)) % 1440
    return sym(f"{v // 60:02d}:{v % 60:02d}")
@op("min_of")
def _min_of(*a): return num(min(_clock(x) for x in a))
@op("max_of")
def _max_of(*a): return num(max(_clock(x) for x in a))
@op("weekday_p")
def _weekday_p(d): return sym("true" if _dt.date.fromordinal(_days(d)).weekday() < 5 else "false")


# ---------------------------------------------------------------------------
# expressions
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Expr:
    op: str
    args: tuple

    def evaluate(self, b: dict[Term, Term]) -> Term:
        vals = tuple((x.evaluate(b) if isinstance(x, Expr) else b.get(x, x)) for x in self.args)
        try:
            return OPS[self.op](*vals)
        except KeyError:
            raise EvaluationError(f"unknown primitive {self.op}")
        except (TypeError, ValueError, ZeroDivisionError) as e:
            raise EvaluationError(f"{self.op}{vals}: {e}")

    @property
    def key(self):
        return f"{self.op}({','.join(x.key if isinstance(x, (Term, Expr)) else str(x) for x in self.args)})"

    def __repr__(self):
        return self.key


class EvaluationError(Exception):
    pass


def parse_expr(s: str):
    """Parse a term or a primitive application such as `add(?X, 5)`."""
    s = s.strip()
    if "(" in s and s.endswith(")"):
        i = s.index("(")
        name = s[:i]
        inner = s[i + 1:-1]
        parts, buf, depth = [], [], 0
        for ch in inner + ",":
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            if ch == "," and depth == 0:
                if buf:
                    parts.append(parse_expr("".join(buf)))
                    buf = []
            else:
                buf.append(ch)
        return Expr(name, tuple(parts))
    return parse_term(s)


def parse_body_atom(s: str) -> Atom:
    """Like terms.parse_atom but arguments may be primitive applications."""
    s = s.strip()
    t = tokenize(s)
    if len(t) < 3 or t[1] != "(" or t[-1] != ")":
        raise ValueError(f"bad atom: {s}")
    parts, buf, depth = [], [], 0
    for tok in t[2:-1]:
        if tok == "(":
            depth += 1
        if tok == ")":
            depth -= 1
        if tok == "," and depth == 0:
            if buf:
                parts.append("".join(buf))
                buf = []
        else:
            buf.append(tok)
    if buf:
        parts.append("".join(buf))
    out = []
    for p in parts:
        x = parse_expr(p)
        if isinstance(x, Expr):
            out.append(FArg(x))
        else:
            out.append(x)
    return Atom(t[0], tuple(out))


@dataclass(frozen=True)
class FArg:
    """A functional argument inside a body atom (evaluated at firing time)."""
    expr: Expr

    @property
    def key(self): return self.expr.key
    @property
    def tid(self): return h64("expr:" + self.expr.key)
    @property
    def kind(self): return "expr"
    @property
    def is_var(self): return False
    @property
    def is_ground(self): return False
    def substitute(self, b): return self


def ground_atom(a: Atom, b: dict[Term, Term]) -> Atom:
    if not any(isinstance(x, FArg) for x in a.args):
        return a.substitute(b)
    args = []
    for x in a.args:
        if isinstance(x, FArg):
            args.append(x.expr.evaluate(b))
        else:
            args.append(b.get(x, x))
    return Atom(a.rel, tuple(args))


# ---------------------------------------------------------------------------
# constraints
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Constraint:
    lhs: object
    oper: str
    rhs: object

    @property
    def key(self): return f"{self.lhs.key} {self.oper} {self.rhs.key}"

    def evaluate(self, b: dict[Term, Term]) -> bool:
        l = self.lhs.evaluate(b) if isinstance(self.lhs, Expr) else b.get(self.lhs, self.lhs)
        r = self.rhs.evaluate(b) if isinstance(self.rhs, Expr) else b.get(self.rhs, self.rhs)
        o = self.oper
        try:
            if o in ("<", "<=", ">", ">="):
                a, c = numeric(l), numeric(r)
                return {"<": a < c, "<=": a <= c, ">": a > c, ">=": a >= c}[o]
            if o == "=":
                return l.tid == r.tid
            if o == "!=":
                return l.tid != r.tid
            if o in ("in", "not_in"):
                # rhs is a colon-separated sym list, e.g. `a:b:c`
                xs = set(r.key.split(":"))
                hit = l.key in xs
                return hit if o == "in" else not hit
            if o == "prefix":
                return l.key.startswith(r.key)
        except (TypeError, ValueError, EvaluationError):
            return False
        return False


def parse_constraint(s: str | list) -> Constraint:
    if isinstance(s, (list, tuple)):
        lhs, oper, rhs = s
    else:
        import re
        m = re.fullmatch(r"\s*(.+?)\s*(<=|>=|!=|=|<|>)\s*(.+?)\s*", s)
        if not m:
            raise ValueError(f"bad constraint: {s}")
        lhs, oper, rhs = m.groups()
    return Constraint(parse_expr(lhs.strip()), oper, parse_expr(rhs.strip()))


# ---------------------------------------------------------------------------
# lens
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Lens:
    guard: tuple = ()                 # Atom | NegAtom
    constraints: tuple[Constraint, ...] = ()
    adds: tuple[Atom, ...] = ()
    dels: tuple[Atom, ...] = ()
    stratum: int = 0
    priority: int = 0                 # higher fires first (only affects order)
    tags: frozenset[str] = frozenset()
    kind: str = "rule"                # fact | rule | learned | oracle_contract
    source: str = ""
    name: str = ""

    @property
    def key(self) -> str:
        g = ",".join(x.key for x in self.guard)
        c = ",".join(x.key for x in self.constraints)
        a = ",".join(x.key for x in self.adds)
        d = ",".join(x.key for x in self.dels)
        return f"L({g}|{c}|+{a}|-{d}|s{self.stratum}|p{self.priority}|{self.kind}|{self.source})"

    @property
    def lid(self) -> int:
        return h64(self.key)

    @property
    def specificity(self) -> int:
        return sum(1 for a in self.guard for x in a.args if not isinstance(x, FArg) and x.is_ground()) \
            + len(self.constraints)

    @property
    def vars(self) -> frozenset[Term]:
        out = set()
        for a in self.guard:
            if isinstance(a, NegAtom):
                continue
            out |= a.vars
        return frozenset(out)

    @property
    def safe(self) -> bool:
        """Every body variable must be bound by a positive guard atom."""
        gv = self.vars
        for a in list(self.adds) + list(self.dels):
            for x in a.args:
                if isinstance(x, FArg):
                    for y in x.expr.args:
                        if isinstance(y, Term) and y.is_var() and y not in gv:
                            return False
                elif x.is_var() and x not in gv:
                    return False
        for c in self.constraints:
            for side in (c.lhs, c.rhs):
                for y in (side.args if isinstance(side, Expr) else [side]):
                    if isinstance(y, Term) and y.is_var() and y not in gv:
                        return False
        return True

    def order_key(self):
        return (-self.stratum, -self.priority, -self.specificity, self.lid)


def fact(a: Atom, *, tags=(), source="", priority=0, name="") -> Lens:
    return Lens(adds=(a,), tags=frozenset(tags), kind="fact", source=source,
                priority=priority, name=name)


# ---------------------------------------------------------------------------
# modules + registry
# ---------------------------------------------------------------------------

@dataclass
class Module:
    name: str
    provides: frozenset[str]
    requires: frozenset[str] = frozenset()
    always: bool = False
    lenses: list[Lens] = field(default_factory=list)
    oracles: list[str] = field(default_factory=list)
    version: int = 1


class Registry:
    """Inverted index: (relation, position, term-id) -> [(lens, guard-index)]."""

    def __init__(self):
        self.lenses: dict[int, Lens] = {}
        self.modules: dict[str, Module] = {}
        self.lens_module: dict[int, str] = {}
        self.watchers: dict[tuple, list[tuple[int, int]]] = {}
        self.neg_watchers: dict[tuple, list[int]] = {}
        self.by_module: dict[str, set[int]] = {}
        self.by_tag: dict[str, set[str]] = {}
        self.fact_by_atom: dict[int, int] = {}   # atom id -> fact lens id (set semantics)
        self.contract_outputs: dict[int, set[int]] = {}  # oracle lid -> certified atom ids
        self.epoch = 0

    # -- registration -------------------------------------------------------
    def add_module(self, m: Module) -> None:
        if m.name in self.modules:
            raise ValueError(f"duplicate module {m.name}")
        self.modules[m.name] = m
        self.by_module[m.name] = set()
        for t in m.provides:
            self.by_tag.setdefault(t, set()).add(m.name)
        for L in m.lenses:
            self.add_lens(L, m.name)

    def add_lens(self, L: Lens, module: str | None = None) -> int:
        if L.lid in self.lenses:
            return L.lid
        if not L.safe and L.kind != "oracle_contract":
            raise ValueError(f"unsafe lens {L.key}")
        if (module or "<dynamic>") not in self.modules:
            self.add_module(Module(module or "<dynamic>", frozenset({module or "<dynamic>"}),
                                  requires=frozenset(), always=True))
        self.lenses[L.lid] = L
        mname = module or "<dynamic>"
        self.lens_module[L.lid] = mname
        self.by_module.setdefault(mname, set()).add(L.lid)
        if L.kind == "fact" and not L.guard and len(L.adds) == 1:
            self.fact_by_atom[L.adds[0].aid] = L.lid
        if not L.guard:                       # fact: no watcher needed
            return L.lid
        for i, g in enumerate(L.guard):
            if isinstance(g, NegAtom):
                self.neg_watchers.setdefault(g.atom.rel, []).append(L.lid)
                continue
            sig = [(j, t.tid) for j, t in enumerate(g.args)
                   if not isinstance(t, FArg) and t.is_ground()]
            if sig:
                for pos, tid in sig:
                    self.watchers.setdefault((g.rel, pos, tid), []).append((L.lid, i))
            else:
                self.watchers.setdefault((g.rel, -1, 0), []).append((L.lid, i))
        self.epoch += 1
        return L.lid

    def remove_lens(self, lid: int) -> None:
        L = self.lenses.pop(lid, None)
        if L is None:
            return
        m = self.lens_module.pop(lid, "")
        self.by_module.get(m, set()).discard(lid)
        for aid, l in list(self.fact_by_atom.items()):
            if l == lid:
                del self.fact_by_atom[aid]
        for k, v in list(self.watchers.items()):
            nv = [(a, b) for a, b in v if a != lid]
            if nv:
                self.watchers[k] = nv
            else:
                del self.watchers[k]
        for k, v in list(self.neg_watchers.items()):
            nv = [a for a in v if a != lid]
            if nv:
                self.neg_watchers[k] = nv
            else:
                del self.neg_watchers[k]
        self.epoch += 1

    def remove_module(self, name: str) -> None:
        for lid in list(self.by_module.get(name, ())):
            self.remove_lens(lid)
        m = self.modules.pop(name, None)
        if m:
            for t in m.provides:
                self.by_tag.get(t, set()).discard(name)

    # -- activation ---------------------------------------------------------
    def modules_for_tags(self, tags: Iterable[str]) -> set[str]:
        ts = set(tags)
        out = {n for n, m in self.modules.items() if m.always and set(m.requires) <= ts}
        for t in ts:
            out |= {n for n in self.by_tag.get(t, ()) if set(self.modules[n].requires) <= ts}
        return out

    def candidate_lenses(self, a: Atom, active: set[str]) -> list[tuple[int, int]]:
        """Lenses (and seed guard positions) woken by a new atom."""
        out = set(self.watchers.get((a.rel, -1, 0), ()))
        for i, t in enumerate(a.args):
            out.update(self.watchers.get((a.rel, i, t.tid), ()))
        return sorted(((lid, pos) for lid, pos in out
                       if self.lens_module.get(lid) in active), key=lambda x: (x[0], x[1]))

    def neg_candidates(self, rel: str, active: set[str]) -> list[int]:
        return sorted(lid for lid in self.neg_watchers.get(rel, ())
                      if self.lens_module.get(lid) in active)

    def count_watchers(self, active: set[str]) -> int:
        n = 0
        for v in self.watchers.values():
            n += sum(1 for lid, _ in v if self.lens_module.get(lid) in active)
        return n
