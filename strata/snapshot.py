"""
STRATA / snapshot.py -- portable, verifiable knowledge snapshots (v1.1).

A snapshot is the exact set of authored/learned lenses plus the activation
context.  It is *not* a pickle: every lens is stored as canonical text, and on
restore it is re-parsed and checked against its content identity (lid).  A
tampered or incompatible spec is refused instead of silently loaded.

Restore is a reconciliation against a freshly constructed substrate: lenses
missing from the snapshot are retracted (with truth-maintenance cascade), and
lenses present only in the snapshot are installed through the normal registry.
The weave is then re-verified from scratch with `check_integrity()`.
"""
from __future__ import annotations

import datetime as _dt
import json
import os

from .lenses import Lens, parse_body_atom, parse_constraint
from .terms import hcomb, parse_atom

FORMAT = "strata-snapshot"
VERSION = 2


def lens_spec(lid: int, L: Lens, module: str) -> dict:
    return {
        "lid": str(lid), "module": module,
        "guard": [g.key for g in L.guard],
        "constraints": [c.key for c in L.constraints],
        "add": [a.key for a in L.adds],
        "del": [a.key for a in L.dels],
        "stratum": L.stratum, "priority": L.priority,
        "tags": sorted(L.tags), "kind": L.kind,
        "source": L.source, "name": L.name,
    }


def spec_lens(spec: dict) -> Lens:
    L = Lens(
        guard=tuple(parse_atom(g) for g in spec.get("guard", [])),
        constraints=tuple(parse_constraint(c) for c in spec.get("constraints", [])),
        adds=tuple(parse_body_atom(a) for a in spec.get("add", [])),
        dels=tuple(parse_body_atom(a) for a in spec.get("del", [])),
        stratum=int(spec.get("stratum", 0)),
        priority=int(spec.get("priority", 0)),
        tags=frozenset(spec.get("tags", [])),
        kind=spec.get("kind", "rule"),
        source=spec.get("source", ""),
        name=spec.get("name", ""),
    )
    if str(L.lid) != str(spec["lid"]):
        raise ValueError(f"snapshot lens {spec['lid']} does not match its content identity")
    return L


def export_snapshot(system) -> dict:
    reg, eng = system.registry, system.engine
    ok, errs = eng.check_integrity()
    specs = []
    for lid in sorted(reg.lenses):
        L = reg.lenses[lid]
        if L.kind == "oracle_contract":      # rebuilt by build_bank on construction
            continue
        specs.append(lens_spec(lid, L, reg.lens_module.get(lid, "<dynamic>")))
    return {
        "format": FORMAT, "version": VERSION,
        "created": _dt.datetime.now().isoformat(timespec="seconds"),
        "modules": sorted(system.names),
        "active": sorted(eng.active),
        "tags": sorted(eng.last_goal_tags),
        "active_tags": sorted({t for m in eng.active if m in reg.modules
                               for t in reg.modules[m].provides}),
        "root": str(eng.store.root()),
        "knowledge_root": str(hcomb(*sorted(lid for lid, L in reg.lenses.items()
                                            if L.kind != "oracle_contract"))),
        "integrity": {"ok": ok, "errors": errs[:5]},
        "lenses": specs,
        "counts": {"lenses": len(specs), "atoms": len(eng.store.atoms),
                   "episodes": len(system.learner.episodes)},
    }


def restore_snapshot(system, snap: dict) -> dict:
    """Reconcile `system` in place. Raises ValueError on an unusable snapshot."""
    if snap.get("format") != FORMAT:
        raise ValueError("not a STRATA snapshot")
    if int(snap.get("version", 0)) > VERSION:
        raise ValueError("snapshot version is newer than this runtime")
    specs = snap.get("lenses", [])
    target = {}
    for sp in specs:
        L = spec_lens(sp)                    # identity check happens here
        target[L.lid] = (L, sp.get("module", "<dynamic>"))
    reg, eng = system.registry, system.engine
    current = {lid for lid, L in reg.lenses.items() if L.kind != "oracle_contract"}
    before = eng.store.root()
    removed, added = [], []
    for lid in sorted(current - set(target)):
        eng.remove_lens(lid)
        removed.append(str(lid))
    for lid in sorted(set(target) - current):
        L, module = target[lid]
        got = eng.add_lens(L, module)
        if got != lid:
            raise ValueError(f"lens {lid} could not be installed")
        added.append(str(lid))
    tags = set(snap.get("active_tags") or []) | set(snap.get("tags") or []) | {"core"}
    eng.activate(sorted(tags))
    ok, errs = eng.check_integrity()
    after = eng.store.root()
    kroot = str(hcomb(*sorted(lid for lid, L in reg.lenses.items()
                              if L.kind != "oracle_contract")))
    return {"restored": True, "format": FORMAT, "version": snap.get("version"),
            "added_lenses": len(added), "removed_lenses": len(removed),
            "root_before": str(before), "root_after": str(after),
            "expected_root": snap.get("root"),
            "state_root_match": str(after) == str(snap.get("root")),
            "note": "Knowledge is restored exactly; the materialised state root "
                    "may differ because it also depends on activation history.",
            "knowledge_root": kroot,
            "knowledge_root_match": kroot == str(snap.get("knowledge_root")),
            "integrity": {"ok": ok, "errors": errs[:5]},
            "atoms": len(eng.store.atoms)}


def save_snapshot(system, path: str) -> dict:
    snap = export_snapshot(system)
    path = os.path.abspath(path)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(snap, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)
    return {"path": path, "lenses": len(snap["lenses"]), "root": snap["root"],
            "bytes": os.path.getsize(path), "integrity": snap["integrity"]}


def load_snapshot(system, path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        snap = json.load(f)
    r = restore_snapshot(system, snap)
    r["path"] = os.path.abspath(path)
    return r
