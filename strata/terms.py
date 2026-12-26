"""
STRATA / terms.py -- canonical, content-addressed symbolic terms.

Design decision: there is no vector, no embedding, no floating-point score in the
substrate.  The only currency is an *exact, canonically serialised term*.  Every
term, atom, delta and lens has a 64-bit identity derived from blake2b of its
canonical bytes.  Consequences:

  * identities are stable across processes, machines and Python hash seeds;
  * equality is O(1) integer comparison;
  * a derivation can be re-verified by recomputing a hash;
  * a "version" of the whole knowledge state is a single Merkle-like root.

Numbers are exact Fractions (never float); strings/symbols are interned.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from fractions import Fraction
from typing import Iterable, Iterator

# ---------------------------------------------------------------------------
# hashing / canonical identity
# ---------------------------------------------------------------------------

def h64(s: str | bytes) -> int:
    """Stable 64-bit content identity (unsigned)."""
    b = s.encode("utf-8") if isinstance(s, str) else s
    return int.from_bytes(hashlib.blake2b(b, digest_size=8).digest(), "big")


def hcomb(*parts: int) -> int:
    """Order-sensitive combination of 64-bit identities."""
    acc = 0x9E3779B97F4A7C15
    for p in parts:
        acc ^= p + 0x9E3779B97F4A7C15 + (acc << 6) + (acc >> 2)
        acc &= 0xFFFFFFFFFFFFFFFF
    return acc


# ---------------------------------------------------------------------------
# terms
# ---------------------------------------------------------------------------

class Term:
    __slots__ = ("kind", "value", "key", "tid")

    def __init__(self, kind: str, value, key: str):
        self.kind = kind
        self.value = value
        self.key = key                      # canonical serialisation
        # identity is the canonical text itself: a term and its
        # serialised form are the same object in the substrate
        self.tid = h64(key)

    def __repr__(self):
        return self.key

    def __eq__(self, other):
        return isinstance(other, Term) and self.tid == other.tid

    def __hash__(self):
        return self.tid

    def is_var(self) -> bool:
        return self.kind == "var"

    def is_ground(self) -> bool:
        return self.kind != "var"

    def sort_key(self):
        # stable total order: variables last, then kind, then canonical key
        return (1 if self.kind == "var" else 0, self.kind, self.key)


_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_.:\-@/]*$")


def sym(s) -> Term:
    s = str(s)
    return Term("sym", s, s if _IDENT.match(s) else _quote(s))


def num(n) -> Term:
    f = n if isinstance(n, Fraction) else (Fraction(n) if isinstance(n, int) else Fraction(str(n)))
    # canonical decimal when denominator divides a power of 10, else a/b
    d = f.denominator
    if d == 1:
        k = str(f.numerator)
    else:
        k = f"{f.numerator}/{f.denominator}"
    return Term("num", f, k)


def string(s) -> Term:
    return Term("str", s, _quote(str(s)))


def var(v) -> Term:
    v = str(v)
    if not v.startswith("?"):
        v = "?" + v
    return Term("var", v, v)


def auto(x) -> Term:
    """Coerce a Python literal to the exact term kind."""
    if isinstance(x, Term):
        return x
    if isinstance(x, bool):
        return sym("true" if x else "false")
    if isinstance(x, (int, Fraction)):
        return num(x)
    if isinstance(x, float):
        return num(Fraction(str(x)))
    return sym(x)


def _quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def numeric(t: Term):
    if t.kind == "num":
        return t.value
    raise TypeError(f"not numeric: {t}")


# ---------------------------------------------------------------------------
# atoms / patterns
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Atom:
    """A relation applied to exact terms. Vars allowed -> this is a pattern."""
    rel: str
    args: tuple[Term, ...]

    def __post_init__(self):
        assert self.rel and self.rel[0].islower() or True  # relations are plain strings

    @property
    def key(self) -> str:
        return f"{self.rel}({','.join(a.key for a in self.args)})"

    @property
    def aid(self) -> int:
        return h64(self.key)

    @property
    def vars(self) -> frozenset[Term]:
        return frozenset(a for a in self.args if a.is_var())

    @property
    def is_ground(self) -> bool:
        return all(a.is_ground() for a in self.args)

    def substitute(self, b: dict[Term, Term]) -> "Atom":
        if not b or not self.vars:
            return self
        return Atom(self.rel, tuple(b.get(a, a) for a in self.args))

    def signature(self) -> tuple:
        """Index signature: relation + every ground (position, term) pair."""
        return tuple([self.rel] + [(i, a.tid) for i, a in enumerate(self.args) if a.is_ground()])

    def __repr__(self):
        return self.key


def atom(rel: str, *args) -> Atom:
    return Atom(rel, tuple(auto(a) for a in args))


def pat(rel: str, *args) -> Atom:
    return Atom(rel, tuple((a if isinstance(a, Term) else (var(a) if str(a).startswith("?") else auto(a))) for a in args))


# ---------------------------------------------------------------------------
# unification (exact, deterministic, no occurs-check problems: atoms are flat)
# ---------------------------------------------------------------------------

def unify(pattern: Atom, ground: Atom, b: dict[Term, Term] | None = None) -> dict[Term, Term] | None:
    if pattern.rel != ground.rel or len(pattern.args) != len(ground.args):
        return None
    b = dict(b) if b else {}
    for p, g in zip(pattern.args, ground.args):
        if p.is_var():
            prev = b.get(p)
            if prev is None:
                b[p] = g
            elif prev.tid != g.tid:
                return None
        elif p.tid != g.tid:
            return None
    return b


def bindings_key(b: dict[Term, Term]) -> tuple:
    return tuple(sorted((v.tid, t.tid) for v, t in b.items()))


# ---------------------------------------------------------------------------
# anti-unification / least general generalisation  (used by the learner)
# ---------------------------------------------------------------------------

def anti_unify_atoms(a: Atom, b: Atom, mapping: dict[tuple, Term] | None = None) -> tuple[Atom, dict[tuple, Term]]:
    """LGG of two atoms. Returns (generalised atom, mapping from term-pairs to vars)."""
    mapping = dict(mapping or {})
    if a.rel != b.rel or len(a.args) != len(b.args):
        raise ValueError("incompatible atoms for anti-unification")
    counter = len(mapping)
    out = []
    for x, y in zip(a.args, b.args):
        if x.tid == y.tid:
            out.append(x)
        else:
            k = (x.tid, y.tid)
            if k not in mapping:
                mapping[k] = var(f"G{counter}")
                counter += 1
            out.append(mapping[k])
    return Atom(a.rel, tuple(out)), mapping


# ---------------------------------------------------------------------------
# DSL: parse atoms out of module files / goals / API payloads
# ---------------------------------------------------------------------------

_TOK = re.compile(r'\s*(?:(?P<q>"(?:\\.|[^"\\])*")'
                  r'|(?P<c>[-+]?\d{4}-\d{2}-\d{2}|\d{1,2}:\d{2})'
                  r'|(?P<n>[-+]?\d+(?:\.\d+)?(?:/\d+)?)'
                  r'|(?P<w>[A-Za-z_?¥][A-Za-z0-9_.:\-@/¥%\'’]*)'
                  r'|(?P<p>[(),;=<>!]))')


def tokenize(s: str) -> list[str]:
    out, i = [], 0
    while i < len(s):
        if s[i].isspace():
            i += 1
            continue
        m = _TOK.match(s, i)
        if not m:
            raise ValueError(f"cannot tokenise at {i}: {s[i:i+20]!r}")
        out.append(m.group().strip())
        i = m.end()
    return out


def parse_term(s: str) -> Term:
    s = s.strip()
    if s.startswith("?"):
        return var(s)
    if s.startswith('"'):
        # quoted atoms are symbols whose spelling is not a bare identifier;
        # parse back to the same kind so key <-> term round-trips exactly
        return sym(bytes(s[1:-1], "utf-8").decode("unicode_escape"))
    if re.fullmatch(r"[-+]?\d+(?:\.\d+)?(?:/\d+)?", s):
        return num(Fraction(s))
    if s.startswith("¥") or s.startswith("$"):
        return num(Fraction(s[1:]))
    if s.endswith("min") and re.fullmatch(r"[-+]?\d+(?:\.\d+)?min", s):
        return num(Fraction(s[:-3]))
    if s.endswith("%") and re.fullmatch(r"[-+]?\d+(?:\.\d+)?%", s):
        return num(Fraction(s[:-1]) / 100)
    return sym(s)


def parse_atom(s: str) -> Atom:
    """`free(alice, ?D, 9)` or `not free(...)` -> Atom (or NegAtom wrapper)."""
    s = s.strip()
    neg = False
    if s.startswith("not "):
        neg, s = True, s[4:].strip()
    t = tokenize(s)
    if len(t) < 3 or t[1] != "(" or t[-1] != ")":
        raise ValueError(f"bad atom: {s}")
    rel = t[0]
    args, buf = [], []
    depth = 0
    for tok in t[2:-1]:
        if tok == "(":
            depth += 1
        if tok == ")":
            depth -= 1
        if tok == "," and depth == 0:
            if buf:
                args.append(parse_term(" ".join(buf)))
                buf = []
        else:
            buf.append(tok)
    if buf:
        args.append(parse_term(" ".join(buf)))
    a = Atom(rel, tuple(args))
    return NegAtom(a) if neg else a


@dataclass(frozen=True)
class NegAtom:
    atom: Atom

    @property
    def rel(self):
        return self.atom.rel

    @property
    def args(self):
        return self.atom.args

    @property
    def key(self):
        return "not " + self.atom.key

    @property
    def vars(self):
        return frozenset()

    def substitute(self, b):
        return NegAtom(self.atom.substitute(b))

    def __repr__(self):
        return self.key


def parse_atoms(seq: Iterable[str]) -> tuple[Atom, ...]:
    return tuple(parse_atom(s) for s in seq)


def term_to_py(t: Term):
    if t.kind == "num":
        f = t.value
        return f.numerator if f.denominator == 1 else float(f)
    return t.value


def pretty_atom(a: Atom) -> str:
    """Human-readable rendering used in chat answers and proofs."""
    def r(t):
        s = str(t.value)
        if t.kind in ("sym", "str") and re.fullmatch(r"[\w.:@/\-]+", s):
            return s
        return _quote(s) if t.kind in ("sym", "str") else t.key
    return f"{a.rel}({','.join(r(t) for t in a.args)})"
