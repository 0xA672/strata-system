"""
STRATA / robustness.py -- language-front regression + paraphrase benchmark (v1.1).

Measures how much real-world phrasing the grounded parser accepts, without
changing the substrate: the same runtime, the same knowledge, the same
independent answer checks.  `legacy` mode swaps in the shipped v1.0 parser
(`eval/legacy/parser_v1.py`) so before/after coverage is reproducible on the
same hardware and the same task set.

  python3 -m strata.robustness           # writes eval/robustness.{json,md}
"""
from __future__ import annotations

import json
import os
import sys
import time
import types

from .runtime import Strata
from .tasks import check, unsupported_specs

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "eval")
LEGACY = os.path.join(OUT, "legacy", "parser_v1.py")

# (family, prompt, independent expectation) -- phrasings a person would actually use.
PARAPHRASES = [
    ("scheduling", "can you find 45 mins for alice and bob between 2026-12-28 and 2026-12-30?", {"min_results": 1, "all_rel": "optimal_slot"}),
    ("scheduling", "Find a 45-minute slot for Alice, Bob and Chen from 2026-12-28 to 2026-12-30.", {"min_results": 1, "all_rel": "optimal_slot"}),
    ("scheduling", "I need a 1 hour slot for alice and erin from 2026-12-29 to 2027-01-01", {"min_results": 1, "all_rel": "optimal_slot"}),
    ("scheduling", "please locate a 30 minute window for chen and frank in 2026-12-28 to 2027-01-02", {"min_results": 1, "all_rel": "optimal_slot"}),
    ("scheduling", "get me a 90 min slot with bob and erin from 2026-12-28 to 2026-12-31", {"min_results": 1, "all_rel": "optimal_slot"}),
    ("scheduling", "schedule a 60 minute meeting for alice and bob from 2026-12-28 to 2026-12-30 for 8 attendees", {"min_results": 1, "all_rel": "slot_detail"}),
    ("scheduling", "arrange a 30 min call with alice and frank between 2026-12-28 and 2026-12-30 with 12 people", {"min_results": 1, "all_rel": "slot_detail"}),
    ("scheduling", "book a 90-minute meeting with bob and erin from 2026-12-28 to 2026-12-30 for 20 participants", {"min_results": 1, "all_rel": "slot_detail"}),
    ("finance", "split 480 between alice, bob and chen", {"min_results": 2, "all_rel": "settlement"}),
    ("finance", "divide the check of 125 among alice and bob", {"min_results": 2, "all_rel": "settlement"}),
    ("finance", "can you share 1000 among chen, dana and frank, thanks", {"min_results": 2, "all_rel": "settlement"}),
    ("finance", "please split the dinner bill of 77 between erin and frank", {"min_results": 2, "all_rel": "settlement"}),
    ("finance", "how much did we spend from 2026-12-28 to 2027-01-01?", {"min_results": 3, "all_rel": "category_total"}),
    ("finance", "total spend from Dec 28 2026 to Jan 1 2027", {"min_results": 3, "all_rel": "category_total"}),
    ("finance", "show the spending between 2026-12-30 and 2027-01-01", {"min_results": 3, "all_rel": "category_total"}),
    ("finance", "what is our total spending from 2026-12-28 to 2027-01-03", {"min_results": 3, "all_rel": "category_total"}),
    ("finance", "expense report: divide 480 among alice and bob for 2026-12-28 to 2027-01-01 and settle for alice", {"min_results": 1, "all_rel": "expense_report"}),
    ("finance", "expense report split 240 with chen and dana for 2026-12-28 to 2027-01-01 and balance for dana", {"min_results": 1, "all_rel": "expense_report"}),
    ("meal", "suggest 2 meals below 60 for frank", {"min_results": 2, "all_rel": "chosen"}),
    ("meal", "pick 3 dishes within 100 for dana", {"min_results": 3, "all_rel": "chosen"}),
    ("meal", "plan 2 dinners under 45 for chen with minimum 10g protein", {"min_results": 2, "all_rel": "chosen"}),
    ("purchase", "cheapest basket: 2 milk, 1 bread, 3 eggs, budget 50", {"min_results": 2, "all_rel": "basket_line"}),
    ("purchase", "shop: 1 coffee, 2 apples; budget 60", {"min_results": 2, "all_rel": "basket_line"}),
    ("purchase", "buy 2 pasta, 1 olive_oil, 1 tofu; budget 70", {"min_results": 3, "all_rel": "basket_line"}),
    ("routing", "route from riverside to airport before 09:30 with 1 transfer", {"min_results": 1, "all_rel": "route_leg"}),
    ("routing", "commute from central to airport by 09:30 with at most 1 transfers", {"min_results": 1, "all_rel": "route_leg"}),
    ("routing", "fastest route from riverside to harbour arriving before 09:00 with max 1 transfers", {"min_results": 1, "all_rel": "route_leg"}),
    ("routing", "how do i get from riverside to airport by 10:30 with up to 2 transfers", {"min_results": 1, "all_rel": "route_leg"}),
    ("org", "who's on call for payments on 2026-12-28 knowing postgres?", {"min_results": 1, "all_rel": "qualified_oncall"}),
    ("org", "who is oncall for payments on 2026-12-30 and knows postgres", {"min_results": 1, "all_rel": "qualified_oncall"}),
    ("org", "show on call for payments on 2026-12-31 having postgres", {"min_results": 1, "all_rel": "qualified_oncall"}),
    ("org", "count employees in infra", {"min_results": 1, "all_rel": "org_count"}),
    ("org", "how many people work in design", {"min_results": 1, "all_rel": "org_count"}),
    ("org", "number of staff in data", {"min_results": 1, "all_rel": "org_count"}),
    ("logistics", "streak of walk for bob", {"min_results": 1, "all_rel": "streak"}),
    ("logistics", "what is the longest streak of walk for chen", {"min_results": 1, "all_rel": "streak"}),
    ("logistics", "how many days in a row did alice do walk", {"min_results": 1, "all_rel": "streak"}),
    ("logistics", "list reminders", {"min_results": 1, "all_rel": "reminder"}),
    ("logistics", "what reminders for alice", {"min_results": 1, "all_rel": "reminder"}),
    ("meta", "help", {"chat_ok": True}),
    ("meta", "what can you do?", {"chat_ok": True}),
    ("meta", "show examples", {"chat_ok": True}),
    ("meta", "about", {"chat_ok": True}),
    ("query", "optimal_slot(req1,?D,?S,?E)", {"allow_empty": True}),
    ("update", "assert allergy(erin,shellfish)", {"chat_ok": True}),
]


def _legacy_parser():
    src = open(LEGACY, encoding="utf-8").read().replace("from .terms import", "from strata.terms import")
    mod = types.ModuleType("strata_legacy_parser")
    mod.__file__ = LEGACY
    sys.modules[mod.__name__] = mod
    exec(compile(src, LEGACY, "exec"), mod.__dict__)
    return mod.Parser


def run(parser_kind: str = "current") -> dict:
    s = Strata()
    if parser_kind == "legacy":
        s.parser = _legacy_parser()(s.engine.store, s.registry)
    rows = []
    for family, prompt, expect in PARAPHRASES:
        t0 = time.perf_counter()
        try:
            c = s.chat(prompt)
            r = c.get("runtime", {"answers": c.get("answers", []), "ok": c["ok"],
                                 "integrity": {"ok": True}})
            good, why = check(r, expect)
            rows.append({"family": family, "prompt": prompt,
                         "template": c.get("parse", {}).get("template"),
                         "grounded": bool(c["ok"]), "verified": bool(good and c["ok"]),
                         "why": why, "ms": round((time.perf_counter() - t0) * 1000, 2),
                         "answers": len(r.get("answers", []))})
        except Exception as e:
            rows.append({"family": family, "prompt": prompt, "template": None,
                         "grounded": False, "verified": False,
                         "why": f"{type(e).__name__}: {e}", "ms": 0, "answers": 0})
    guesses = 0
    for p in unsupported_specs():
        try:
            if s.chat(p)["ok"]:
                guesses += 1
        except Exception:
            pass
    fam = {}
    for r in rows:
        d = fam.setdefault(r["family"], {"n": 0, "verified": 0})
        d["n"] += 1
        d["verified"] += int(r["verified"])
    return {"parser": parser_kind, "prompts": len(rows),
            "grounded": sum(r["grounded"] for r in rows),
            "verified": sum(r["verified"] for r in rows),
            "out_of_scope_guesses": guesses, "families": fam, "rows": rows}


def markdown(before: dict, after: dict) -> str:
    n = after["prompts"]
    p = lambda x: f"{100.0 * x / n:.1f}%"
    L = ["# STRATA language-front robustness (v1.1)", "",
         f"{n} everyday paraphrases, same runtime, same knowledge and independent answer checks.",
         "", "| Parser | Grounded | Answers verified | Out-of-scope guesses |",
         "|---|---|---|---|",
         f"| v1.0 (shipped parser) | {before['grounded']}/{n} ({p(before['grounded'])}) | "
         f"{before['verified']}/{n} ({p(before['verified'])}) | {before['out_of_scope_guesses']}/8 |",
         f"| **v1.1 (normalising parser)** | **{after['grounded']}/{n} ({p(after['grounded'])})** | "
         f"**{after['verified']}/{n} ({p(after['verified'])})** | {after['out_of_scope_guesses']}/8 |",
         "", "## Per-family verified answers", "", "| Family | v1.0 | v1.1 |", "|---|---|---|"]
    for f in sorted(after["families"]):
        b = before["families"].get(f, {"n": 0, "verified": 0})
        a = after["families"][f]
        L.append(f"| {f} | {b['verified']}/{b['n']} | {a['verified']}/{a['n']} |")
    L += ["", "## Prompts still not grounded (v1.1)", ""]
    fails = [r for r in after["rows"] if not r["verified"]]
    if fails:
        L += [f"- `{r['prompt']}` — {r['why']}" for r in fails]
    else:
        L.append("None.")
    L += ["", "Reproduce: `python3 -m strata.robustness` (writes `eval/robustness.json`)."]
    return "\n".join(L) + "\n"


def main():
    os.makedirs(OUT, exist_ok=True)
    before = run("legacy")
    after = run("current")
    with open(os.path.join(OUT, "robustness.json"), "w", encoding="utf-8") as f:
        json.dump({"before": before, "after": after}, f, indent=1, ensure_ascii=False)
    with open(os.path.join(OUT, "robustness.md"), "w", encoding="utf-8") as f:
        f.write(markdown(before, after))
    print(f"v1.0: {before['verified']}/{before['prompts']} verified; "
          f"v1.1: {after['verified']}/{after['prompts']} verified; "
          f"guesses {before['out_of_scope_guesses']} -> {after['out_of_scope_guesses']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
