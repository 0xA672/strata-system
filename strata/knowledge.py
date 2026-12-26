"""
STRATA / knowledge.py -- declarative module loader.

A module is one JSON file.  Dropping a new file into `domains/` extends the
system's knowledge and capabilities without editing the runtime; the registry
indexes its lenses and its tags make it discoverable by scoped activation.
"""
from __future__ import annotations

import json
import os

from .lenses import Lens, Module, Registry, fact, parse_body_atom, parse_constraint
from .terms import parse_atom

DOMAINS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "domains")


def module_from_dict(d: dict) -> Module:
    m = Module(
        name=d["name"],
        provides=frozenset(d.get("provides", [])),
        requires=frozenset(d.get("requires", ["core"])),
        always=bool(d.get("always", False)),
        oracles=list(d.get("oracles", [])),
        version=int(d.get("version", 1)),
    )
    tag = sorted(m.provides)[0] if m.provides else m.name
    for s in d.get("facts", []):
        m.lenses.append(fact(parse_atom(s), tags=(tag,), source=m.name))
    for r in d.get("rules", []):
        L = Lens(
            guard=tuple(parse_atom(s) for s in r.get("guard", [])),
            constraints=tuple(parse_constraint(c) for c in r.get("constraints", [])),
            adds=tuple(parse_body_atom(s) for s in r.get("add", [])),
            dels=tuple(parse_body_atom(s) for s in r.get("del", [])),
            stratum=int(r.get("stratum", 0)),
            priority=int(r.get("priority", 0)),
            tags=frozenset(r.get("tags", [tag])),
            kind="rule", source=m.name + ":" + r.get("name", "rule"),
            name=r.get("name", "rule"),
        )
        m.lenses.append(L)
    return m


def load_module(path: str) -> Module:
    with open(path, encoding="utf-8") as f:
        return module_from_dict(json.load(f))


def available_modules(directory: str = DOMAINS) -> list[str]:
    return sorted(f[:-5] for f in os.listdir(directory) if f.endswith(".json"))


def load_world(directory: str = DOMAINS, names: list[str] | None = None,
               registry: Registry | None = None) -> Registry:
    reg = registry or Registry()
    names = names if names is not None else [
        n for n in available_modules(directory) if not n.startswith("extra_")]
    for n in names:
        m = load_module(os.path.join(directory, n + ".json"))
        reg.add_module(m)
    return reg


def module_specs(directory: str = DOMAINS, names: list[str] | None = None) -> dict:
    names = names or available_modules(directory)
    return {n: json.load(open(os.path.join(directory, n + ".json"), encoding="utf-8"))
            for n in names}
