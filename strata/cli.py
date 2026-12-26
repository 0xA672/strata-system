"""
STRATA / cli.py -- command line interface and self-test suite (v1.1).

  python3 -m strata.cli repl                      interactive session
  python3 -m strata.cli chat "...";  task task.json;  state
  python3 -m strata.cli capabilities [--json]
  python3 -m strata.cli batch tasks.json
  python3 -m strata.cli snapshot save|load FILE
  python3 -m strata.cli serve [--host HOST] [--port PORT]
  python3 -m strata.cli eval | selftest | doctor | --version

The self-test suite needs only the Python standard library: it uses httpx when
available and falls back to urllib otherwise.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request

from strata import Strata, __version__

# ---------------------------------------------------------------------------
# HTTP shim (stdlib fallback so `selftest` works on a bare install)
# ---------------------------------------------------------------------------
class _Resp:
    def __init__(self, text, status=200):
        self.text = text
        self.status_code = status

    def json(self):
        return json.loads(self.text)


class _UrllibHTTP:
    @staticmethod
    def get(url, timeout=5, params=None):
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                return _Resp(r.read().decode("utf-8"), r.status)
        except urllib.error.HTTPError as e:
            return _Resp(e.read().decode("utf-8"), e.code)

    @staticmethod
    def post(url, json=None, timeout=10):
        data = __import__("json").dumps(json or {}).encode("utf-8")
        req = urllib.request.Request(url, data=data,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return _Resp(r.read().decode("utf-8"), r.status)
        except urllib.error.HTTPError as e:
            return _Resp(e.read().decode("utf-8"), e.code)


try:
    import httpx
    H = httpx
except ImportError:
    H = _UrllibHTTP()


def home_snapshot() -> str | None:
    home = os.environ.get("STRATA_HOME")
    return os.path.join(home, "snapshot.json") if home else None


def make_system(a) -> Strata:
    s = Strata(extras=getattr(a, "extras", 0), mode=getattr(a, "mode", "incremental"),
               learning=not getattr(a, "no_learning", False))
    path = home_snapshot()
    if path and os.path.exists(path):
        try:
            s.load(path)
        except Exception as e:
            print(f"warning: could not load {path}: {e}", file=sys.stderr)
    return s


def maybe_save(s: Strata, r: dict):
    path = home_snapshot()
    if path and r.get("ok") and (r.get("parse", {}).get("kind") == "update"
                                 or r.get("parse", {}).get("meta") == "learn"):
        s.save(path)


# ---------------------------------------------------------------------------
# self-test
# ---------------------------------------------------------------------------
def selftest() -> int:
    from strata.api import serve
    from strata.engine import Budget
    from strata.learn import Learner
    from strata.lenses import Lens, fact, parse_body_atom
    from strata.oracles import slot_solve, slot_verify
    from strata.parser import normalize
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

    # 10. v1.1: language front -------------------------------------------
    t1, n1 = normalize("Can you find 45 mins for alice and bob between 2026-12-28 and 2026-12-30?")
    t2, n2 = normalize("Can you find 45 mins for alice and bob between 2026-12-28 and 2026-12-30?")
    ck("normalisation is deterministic and audited", t1 == t2 and bool(n1))
    s3 = Strata()
    ck("paraphrase grounding (45 mins + polite wrapper)",
       s3.chat("can you find 45 min for alice and bob between 2026-12-28 and 2026-12-30?")["ok"])
    ck("paraphrase grounding (split without 'bill of')",
       s3.chat("split 480 between alice, bob and chen")["ok"])
    ck("paraphrase grounding (natural spend question)",
       s3.chat("how much did we spend from 2026-12-28 to 2027-01-01?")["ok"])
    ck("calendar date phrasing", s3.chat("total spend from Dec 28 2026 to Jan 1 2027")["ok"])
    ck("capability catalog", len(s3.capabilities()) >= 20
       and all(s3.parser.parse(c["example"]).ok for c in s3.capabilities()))
    ck("help and examples are speakable", s3.chat("help")["ok"] and s3.chat("show examples")["ok"])
    ck("follow-up rebinds a slot explicitly",
       s3.chat("split a bill of 300 among alice and bob")["ok"]
       and "dana" in str(s3.chat("same for dana")["parse"]["certificate"]["groups"]))
    ck("clause chaining", s3.chat("split a bill of 300 among alice and bob and then "
                                  "how many employees in payments").get("parse", {}).get("multi") is True)
    ck("unsupported request still refuses to guess", not s3.chat("write a poem about the sea")["ok"])
    # 11. v1.1: snapshots ------------------------------------------------
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "snap.json")
        s3.update(assert_=["allergy(erin,shellfish)"], tags=["pantry"])
        sv = s3.save(path)
        z3 = Strata()
        rp = z3.load(path)
        ck("snapshot roundtrip is verified", rp["knowledge_root_match"] and rp["integrity"]["ok"]
           and bool(z3.engine.query("allergy(erin,shellfish)")), str(rp)[:200])
        bad = json.load(open(path, encoding="utf-8"))
        bad["lenses"][0]["lid"] = "12345"
        try:
            z3.restore(bad)
            ck("tampered snapshot refused", False)
        except ValueError:
            ck("tampered snapshot refused", True)
    # 12. OpenAI-compatible endpoint (in-process HTTP server)
    port = 8099
    th = threading.Thread(target=serve, kwargs={"port": port, "system": Strata(learning=False)},
                          daemon=True)
    th.start()
    time.sleep(.35)
    base = f"http://127.0.0.1:{port}"
    ck("GET /v1/models", H.get(base + "/v1/models", timeout=5).json()["data"][0]["id"] == "strata-1")
    body = {"model": "strata-1", "messages": [{"role": "user", "content":
            "split a bill of 480 among alice, bob and chen"}]}
    resp = H.post(base + "/v1/chat/completions", json=body, timeout=10).json()
    ck("POST /v1/chat/completions shape",
       resp["object"] == "chat.completion" and resp["choices"][0]["message"]["role"] == "assistant"
       and "settlement" in resp["choices"][0]["message"]["content"])
    ck("strata extension carries proof + counters",
       bool(resp["strata"].get("proof")) and "counters" in resp["strata"])
    body["stream"] = True
    sr = H.post(base + "/v1/chat/completions", json=body, timeout=10)
    ck("streaming SSE", "data: [DONE]" in sr.text and "[DONE]" in sr.text)
    tools = [{"type": "function", "function": {"name": "find_slot", "parameters": {}}}]
    tb = {"model": "strata-1", "tools": tools,
          "messages": [{"role": "user", "content":
                        "find a 45 minute slot for alice, bob and chen between 2026-12-28 and 2026-12-30"}]}
    tr = H.post(base + "/v1/chat/completions", json=tb, timeout=10).json()
    ck("tool_calls shape", tr["choices"][0]["finish_reason"] == "tool_calls"
       and tr["choices"][0]["message"]["tool_calls"][0]["function"]["name"] == "find_slot")
    arg = json.loads(tr["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"])
    tr2 = H.post(base + "/v1/strata/task", json={
        "assert": arg["atoms"], "goal": arg["goal"], "query": arg["query"],
        "tags": arg["tags"]}, timeout=10).json()
    ck("tool result integration roundtrip", tr2["ok"] and len(tr2["answers"]) == 1)
    tb["messages"].append({"role": "assistant", "content": None,
                           "tool_calls": tr["choices"][0]["message"]["tool_calls"]})
    tb["messages"].append({"role": "tool", "content": json.dumps({
        "facts": tr2["answers"]})})
    tb.pop("tools")
    final = H.post(base + "/v1/chat/completions", json=tb, timeout=10).json()
    ck("harness tool-result ingestion", "optimal_slot" in final["choices"][0]["message"]["content"])
    ck("GET /v1/strata/state", H.get(base + "/v1/strata/state", timeout=5).json()["store"]["atoms"] > 0)
    ck("GET /v1/strata/proof", "tree" in H.get(
        base + "/v1/strata/proof", params={"q": "optimal_slot(req1,?D,?S,?E)"}, timeout=5).json())
    ck("POST /v1/completions", "text" in H.post(
        base + "/v1/completions", json={"prompt": "show reminders"}, timeout=10).json()["choices"][0])
    ck("POST /v1/strata/update", H.post(base + "/v1/strata/update", json={
        "assert": ["allergy(erin,shellfish)"]}, timeout=10).json()["root_before"] is not None)
    ck("POST /v1/strata/learn", isinstance(
        H.post(base + "/v1/strata/learn", json={}, timeout=10).json().get("macros"), list))
    # v1.1 endpoint surface
    ck("GET / web console", "<title>STRATA console</title>" in H.get(base + "/", timeout=5).text)
    ck("GET /v1/strata/capabilities",
       H.get(base + "/v1/strata/capabilities", timeout=5).json()["count"] >= 20)
    ck("GET /v1/strata/examples",
       len(H.get(base + "/v1/strata/examples", timeout=5).json()["data"]) >= 10)
    ck("GET /v1/strata/snapshot",
       H.get(base + "/v1/strata/snapshot", timeout=10).json()["format"] == "strata-snapshot")
    ck("POST /v1/strata/batch",
       H.post(base + "/v1/strata/batch", json={"tasks": [
           {"id": "b1", "assert": ["bill(b1,90,alice:bob)"], "goal": ["settled(b1)"],
            "query": "settlement(b1,?P,?A)", "tags": ["ledger", "finance"]},
           {"id": "b2", "assert": ["org_query(payments,g1)"], "goal": ["org_reported(payments)"],
            "query": "org_count(payments,?N)", "tags": ["directory", "org"]}]},
           timeout=10).json()["ok"])
    ck("POST /v1/strata/snapshot rejects a tampered spec",
       H.post(base + "/v1/strata/snapshot", json={"snapshot": {"format": "strata-snapshot",
               "version": 2, "lenses": [{"lid": "1", "add": ["p(a)"]}]}}, timeout=10).status_code == 400)
    print(f"\n{len(passed)} passed, {len(failed)} failed")
    if failed:
        print("failures:", failed)
        return 1
    return 0


# ---------------------------------------------------------------------------
# interactive REPL
# ---------------------------------------------------------------------------
REPL_HELP = """
Commands (prefix with ':'):
  :help :capabilities :examples :state :proof <pattern> :json on|off
  :save <file> :load <file> :clear :quit
Anything else is a natural-language request (try 'help' or 'same for erin').
"""


def repl(a):
    s = make_system(a)
    show_json = False
    try:
        import readline  # noqa: F401  (arrow-key/history support where available)
    except ImportError:
        pass
    print(f"STRATA {__version__} interactive session. {REPL_HELP.strip()}")
    while True:
        try:
            line = input("strata> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nbye")
            if home_snapshot():
                s.save(home_snapshot())
            break
        if not line:
            continue
        if line.startswith(":"):
            cmd, _, arg = line[1:].partition(" ")
            cmd, arg = cmd.strip(), arg.strip()
            if cmd in ("quit", "exit", "q"):
                if home_snapshot():
                    s.save(home_snapshot())
                break
            if cmd == "help":
                print(REPL_HELP)
            elif cmd == "capabilities":
                print(s.parser.help_text())
            elif cmd == "examples":
                print("\n".join("  - " + c["example"] for c in s.capabilities()
                                if c["category"] != "meta"))
            elif cmd == "state":
                print(json.dumps(s.state(), indent=2, default=str))
            elif cmd == "proof":
                print(s.prove(arg)["text"] if arg else "usage: :proof <pattern>")
            elif cmd == "json":
                show_json = arg.lower() in ("on", "true", "1", "yes")
                print("json display", "on" if show_json else "off")
            elif cmd == "save":
                print(json.dumps(s.save(arg or "strata-snapshot.json"), indent=2))
            elif cmd == "load":
                print(json.dumps(s.load(arg), indent=2))
            elif cmd == "clear":
                s = make_system(a)
                print("fresh runtime")
            else:
                print("unknown command:", cmd, "(try :help)")
            continue
        r = s.chat(line)
        print(r["content"])
        maybe_save(s, r)
        if show_json:
            print("\n" + json.dumps(r.get("runtime", r.get("parse", {})), indent=2, default=str))
        elif a.proof and r.get("runtime", {}).get("proof"):
            for p in r["runtime"]["proof"]:
                print(json.dumps(p, indent=2))
    return 0


# ---------------------------------------------------------------------------
def doctor(a):
    s = make_system(a)
    ok, errs = s.engine.check_integrity()
    checks = [("weave integrity", ok, errs[:2]),
              ("capabilities", len(s.capabilities()), ""),
              ("modules", len(s.registry.modules), ""),
              ("oracles", len(s.bank.oracles), "")]
    probes = ["find a 45 minute slot for alice, bob and chen between 2026-12-28 and 2026-12-30",
              "split a bill of 480 among alice, bob and chen",
              "cheapest basket: 2 milk, 1 bread, 3 eggs; budget 50"]
    print(f"STRATA {__version__} doctor")
    for name, v, extra in checks:
        print(f"  {'OK  ' if v else 'FAIL'} {name}: {v} {extra}")
    for q in probes:
        t0 = time.perf_counter()
        r = s.chat(q)
        print(f"  {'OK  ' if r['ok'] else 'FAIL'} {round((time.perf_counter()-t0)*1000,2):>7} ms  {q}")
    ok2, errs2 = s.engine.check_integrity()
    print("  final integrity:", "ok" if ok2 else errs2[:2])
    return 0 if ok and ok2 and all(s.chat(q)["ok"] for q in probes) else 1


# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(prog="strata",
                                 description="STRATA deterministic symbolic substrate")
    ap.add_argument("--version", action="version", version="strata " + __version__)
    ap.add_argument("command", choices=["serve", "chat", "task", "state", "eval",
                                        "selftest", "repl", "capabilities",
                                        "snapshot", "batch", "doctor", "robustness"])
    ap.add_argument("rest", nargs="*", help="command argument(s)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8077)
    ap.add_argument("--proof", action="store_true", help="print proof trees after chat")
    ap.add_argument("--json", action="store_true", help="JSON output where applicable")
    ap.add_argument("--extras", type=int, default=0, help="load N extra_* knowledge shards")
    ap.add_argument("--mode", choices=["incremental", "naive"], default="incremental")
    ap.add_argument("--no-learning", action="store_true")
    a = ap.parse_args()

    if a.command == "selftest":
        return selftest()
    if a.command == "eval":
        from strata.evaluate import main as ev
        ev()
        return 0
    if a.command == "robustness":
        from strata.robustness import main as rb
        return rb()
    if a.command == "serve":
        from strata.api import serve
        serve(a.host, a.port, make_system(a))
        return 0
    if a.command == "repl":
        return repl(a)
    if a.command == "doctor":
        return doctor(a)

    s = make_system(a)
    if a.command == "chat":
        text = " ".join(a.rest)
        r = s.chat(text)
        maybe_save(s, r)
        if a.json:
            print(json.dumps(r, indent=2, default=str))
        else:
            print(r["content"])
            if a.proof and "runtime" in r:
                print("\nProof:")
                for p in r["runtime"]["proof"]:
                    print(json.dumps(p, indent=2))
        return 0 if r["ok"] else 2
    if a.command == "task":
        d = json.load(open(a.rest[0], encoding="utf-8"))
        print(json.dumps(s.task(d), indent=2))
        return 0
    if a.command == "batch":
        d = json.load(open(a.rest[0], encoding="utf-8"))
        print(json.dumps(s.batch(d.get("tasks", d if isinstance(d, list) else [])), indent=2))
        return 0
    if a.command == "state":
        print(json.dumps(s.state(), indent=2, default=str))
        return 0
    if a.command == "capabilities":
        if a.json:
            print(json.dumps(s.capabilities(), indent=2))
        else:
            print(s.parser.help_text())
        return 0
    if a.command == "snapshot":
        if len(a.rest) < 2 or a.rest[0] not in ("save", "load"):
            print("usage: strata snapshot save|load FILE", file=sys.stderr)
            return 2
        r = s.save(a.rest[1]) if a.rest[0] == "save" else s.load(a.rest[1])
        print(json.dumps(r, indent=2))
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
