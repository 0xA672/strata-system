"""
STRATA / cli.py -- command line interface and self-test suite.

  python3 -m strata.cli serve [--host 127.0.0.1] [--port 8077]
  python3 -m strata.cli chat "find a 45 minute slot for ..."
  python3 -m strata.cli task task.json
  python3 -m strata.cli state
  python3 -m strata.cli eval
  python3 -m strata.cli selftest     # no third-party test framework needed
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time

from strata import Strata


def selftest() -> int:
    import httpx
    from strata.api import serve
    from strata.engine import Budget
    from strata.learn import Learner
    from strata.lenses import Lens, fact, parse_body_atom
    from strata.oracles import slot_solve, slot_verify
    from strata.skills import CertificateError, OracleResult
    from strata.terms import (Atom, anti_unify_atoms, num, parse_atom, sym,
                              unify, var)

    passed, failed = [], []

    def ck(name, cond, extra=""):
        (passed if cond else failed).append(name)
        print(("  PASS " if cond else "  FAIL ") + name + (f"  {extra}" if extra and not cond else ""))

    print("STRATA self-test")
    # 1. exact terms + canonical identity
    a, b = parse_atom('free(alice,2026-12-28,09:00,17:00)'), parse_atom('free(alice,"2026-12-28","09:00","17:00")')
    ck("canonical term identity", a.aid == b.aid and a.key == b.key)
    ck("exact rationals, no float drift", num("1/3").key == "1/3" and str(num("1/3").value) == "1/3")
    # 2. unification / anti-unification
    u = unify(parse_atom("p(?X,alice,?Y)"), parse_atom("p(7,alice,bob)"))
    ck("exact unification", u is not None and u[var("?X")] == num(7)
       and u[var("?Y")] == sym("bob"))
    g, m = anti_unify_atoms(parse_atom("q(a,1,b)"), parse_atom("q(c,1,d)"))
    ck("least general generalisation", g.args[1] == num(1) and g.args[0].is_var())
    # 3. world + scoped activation
    s = Strata()
    ck("core activation minimal", len(s.engine.active) <= 3 and len(s.engine.store.atoms) == 5)
    s.engine.activate(["calendar", "scheduling"])
    ck("scoped activation excludes other shards",
       "ledger" not in s.engine.active and len(s.engine.store.atoms) < 150,
       str(sorted(s.engine.active)))
    ok, errs = s.engine.check_integrity()
    ck("weave verifies on fresh world", ok, str(errs[:2]))
    # 4. compositional task
    r = s.chat("find a 45 minute slot for alice, bob and chen between 2026-12-28 and 2026-12-30")
    d = r["runtime"]
    ck("compositional planning + certified oracle", r["ok"] and len(d["plan"]) >= 2)
    ck("exact answer", d["answers"] == ['optimal_slot(req1,"2026-12-28","10:00","10:45")'], str(d["answers"]))
    ck("proof tree present", bool(d["proof"]) and d["proof"][0].get("atom"))
    ck("certificate returned", any(x.get("certificate") for x in d["receipts"]))
    ck("integrity after task", d["integrity"]["ok"], str(d["integrity"]))
    # 5. truth maintenance / retraction cascade
    s.update(assert_=["event(alice,2026-12-28,12:00,13:00)"], tags=["calendar"])
    ck("delta assertion derives busy", bool(s.engine.query("busy(alice,2026-12-28,12:00,13:00)")))
    s.update(retract=["event(alice,2026-12-28,12:00,13:00)"], tags=["calendar"])
    ck("retraction cascades", not s.engine.query("busy(alice,2026-12-28,12:00,13:00)"))
    ok, errs = s.engine.check_integrity()
    ck("integrity after churn", ok, str(errs[:2]))
    # 6. certificate rejection
    s.update(assert_=["meeting_request(req1,45,2026-12-28,2026-12-30,alice:bob:chen)"],
             tags=["calendar", "scheduling"])
    res = slot_solve(s.engine.store, {})
    okc, why = slot_verify(s.engine.store, {}, res)
    bad = OracleResult(adds=[], certificate=dict(res.certificate))
    ok2, _ = slot_verify(s.engine.store, {}, bad)
    ck("independent verifier accepts genuine result", okc, why)
    ck("independent verifier rejects tampered result", not ok2)
    # 7. transparent failure
    c = s.chat("write me a poem about the sea")
    ck("transparent failure, no guess", not c["ok"] and c.get("transparent_failure")
       and bool(c["parse"].get("suggestions")))
    # 8. determinism
    sigs = []
    for _ in range(3):
        z = Strata(learning=False)
        zz = z.chat("find a 45 minute slot for alice, bob and chen between 2026-12-28 and 2026-12-30")
        sigs.append((tuple(zz["runtime"]["answers"]), zz["runtime"]["trace_fingerprint"],
                     zz["runtime"]["state_root"]))
    ck("byte-stable execution across runtimes", len(set(sigs)) == 1)
    # 9. learning generalisation
    s2 = Strata()
    for i, day in enumerate(["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31"]):
        s2.task({"id": f"e{i}", "family": "org_lookup",
                 "assert": ["required_skill(payments,postgres)"],
                 "goal": [f"qualified_oncall(payments,{day},?P)"],
                 "query": f"qualified_oncall(payments,{day},?P)",
                 "tags": ["directory", "org"]})
    lr = s2.learn()
    ck("episode induction installs a validated lens", len(lr["episode_lenses"]) >= 1)
    authored = [lid for lid, L in s2.registry.lenses.items() if L.name == "qualified_oncall"]
    for lid in authored:
        s2.engine.remove_lens(lid)
    s2.update(assert_=["oncall(alice,payments,2027-01-01)"], tags=["directory", "org"])
    held = s2.engine.query("qualified_oncall(payments,2027-01-01,?P)")
    ck("learned lens generalises to held-out day", len(held) == 1)
    ok, errs = s2.engine.check_integrity()
    ck("integrity after induction", ok, str(errs[:2]))
    # 10. OpenAI-compatible endpoint (in-process HTTP server)
    port = 8099
    th = threading.Thread(target=serve, kwargs={"port": port, "system": Strata(learning=False)},
                          daemon=True)
    th.start()
    time.sleep(.35)
    base = f"http://127.0.0.1:{port}"
    ck("GET /v1/models", httpx.get(base + "/v1/models", timeout=5).json()["data"][0]["id"] == "strata-1")
    body = {"model": "strata-1", "messages": [{"role": "user", "content":
            "split a bill of 480 among alice, bob and chen"}]}
    resp = httpx.post(base + "/v1/chat/completions", json=body, timeout=10).json()
    ck("POST /v1/chat/completions shape",
       resp["object"] == "chat.completion" and resp["choices"][0]["message"]["role"] == "assistant"
       and "settlement" in resp["choices"][0]["message"]["content"])
    ck("strata extension carries proof + counters",
       bool(resp["strata"].get("proof")) and "counters" in resp["strata"])
    body["stream"] = True
    sr = httpx.post(base + "/v1/chat/completions", json=body, timeout=10)
    ck("streaming SSE", "data: [DONE]" in sr.text and "[DONE]" in sr.text)
    tools = [{"type": "function", "function": {"name": "find_slot", "parameters": {}}}]
    tb = {"model": "strata-1", "tools": tools,
          "messages": [{"role": "user", "content":
                        "find a 45 minute slot for alice, bob and chen between 2026-12-28 and 2026-12-30"}]}
    tr = httpx.post(base + "/v1/chat/completions", json=tb, timeout=10).json()
    ck("tool_calls shape", tr["choices"][0]["finish_reason"] == "tool_calls"
       and tr["choices"][0]["message"]["tool_calls"][0]["function"]["name"] == "find_slot")
    arg = json.loads(tr["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"])
    tr2 = httpx.post(base + "/v1/strata/task", json={
        "assert": arg["atoms"], "goal": arg["goal"], "query": arg["query"],
        "tags": arg["tags"]}, timeout=10).json()
    ck("tool result integration roundtrip", tr2["ok"] and len(tr2["answers"]) == 1)
    tb["messages"].append({"role": "assistant", "content": None,
                           "tool_calls": tr["choices"][0]["message"]["tool_calls"]})
    tb["messages"].append({"role": "tool", "content": json.dumps({
        "facts": tr2["answers"]})})
    tb.pop("tools")
    final = httpx.post(base + "/v1/chat/completions", json=tb, timeout=10).json()
    ck("harness tool-result ingestion", "optimal_slot" in final["choices"][0]["message"]["content"])
    ck("GET /v1/strata/state", httpx.get(base + "/v1/strata/state", timeout=5).json()["store"]["atoms"] > 0)
    ck("GET /v1/strata/proof", "tree" in httpx.get(
        base + "/v1/strata/proof", params={"q": "optimal_slot(req1,?D,?S,?E)"}, timeout=5).json())
    ck("POST /v1/completions", "text" in httpx.post(
        base + "/v1/completions", json={"prompt": "show reminders"}, timeout=10).json()["choices"][0])
    ck("POST /v1/strata/update", httpx.post(base + "/v1/strata/update", json={
        "assert": ["allergy(erin,shellfish)"]}, timeout=10).json()["root_before"] is not None)
    ck("POST /v1/strata/learn", isinstance(
        httpx.post(base + "/v1/strata/learn", json={}, timeout=10).json().get("macros"), list))
    print(f"\n{len(passed)} passed, {len(failed)} failed")
    if failed:
        print("failures:", failed)
        return 1
    return 0


def main():
    ap = argparse.ArgumentParser(prog="strata")
    ap.add_argument("command", choices=["serve", "chat", "task", "state", "eval", "selftest"])
    ap.add_argument("rest", nargs="*")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8077)
    ap.add_argument("--proof", action="store_true")
    a = ap.parse_args()
    if a.command == "selftest":
        return selftest()
    if a.command == "eval":
        from strata.evaluate import main as ev
        ev()
        return 0
    if a.command == "serve":
        from strata.api import serve
        serve(a.host, a.port)
        return 0
    s = Strata()
    if a.command == "chat":
        text = " ".join(a.rest)
        r = s.chat(text)
        print(r["content"])
        if a.proof and "runtime" in r:
            print("\nProof:")
            for p in r["runtime"]["proof"]:
                print(json.dumps(p, indent=2))
        return 0
    if a.command == "task":
        d = json.load(open(a.rest[0], encoding="utf-8"))
        print(json.dumps(s.task(d), indent=2))
        return 0
    if a.command == "state":
        print(json.dumps(s.state(), indent=2))
        return 0


if __name__ == "__main__":
    sys.exit(main())
