"""
STRATA / tasks.py -- benchmark specification of meaningful everyday tasks.

Each entry is either a natural-language request (exercising the grounded
language front) or a structured goal (exercising the compositional planner).
`expect` constraints are independent of the runtime: they are checks on the
materialised answer set, written against the public problem statement, not
copied from any engine trace.  `compositional` marks tasks whose answer
requires more than one capability step.
"""
from __future__ import annotations

from .terms import parse_atom, pretty_atom


def norm(key: str) -> str:
    return pretty_atom(parse_atom(key))


def T(tid, family, text=None, task=None, expect=None, compositional=False, capability=""):
    return {"id": tid, "family": family, "text": text, "task": task,
            "expect": expect or {"min_results": 1},
            "compositional": compositional, "capability": capability}


def chat_specs():
    out = []
    # -- scheduling ------------------------------------------------------
    for i, (dur, who, d0, d1) in enumerate([
        (45, "alice, bob and chen", "2026-12-28", "2026-12-30"),
        (60, "bob and dana", "2026-12-28", "2026-12-31"),
        (30, "alice and erin", "2026-12-29", "2027-01-01"),
        (90, "chen and frank", "2026-12-28", "2027-01-02"),
        (120, "alice, bob, chen and dana", "2026-12-28", "2027-01-03"),
    ]):
        out.append(T(f"cal.{i}", "scheduling",
                     f"find a {dur} minute slot for {who} between {d0} and {d1}",
                     expect={"min_results": 1, "all_rel": "optimal_slot"},
                     compositional=True, capability="find_slot + lens:slot_is_found"))
    # -- meetings (3-step composition) ----------------------------------
    for i, (dur, who, n) in enumerate([
        (45, "alice and bob", 4), (60, "chen and dana", 8),
        (30, "alice and frank", 12), (90, "bob and erin", 20)]):
        out.append(T(f"meet.{i}", "scheduling",
                     f"schedule a {dur} minute meeting for {who} between "
                     f"2026-12-28 and 2026-12-30 for {n} people",
                     expect={"min_results": 1, "all_rel": "slot_detail"},
                     compositional=True,
                     capability="find_slot + slot_is_found + room_fits + meeting_ready"))
    # -- bills ----------------------------------------------------------
    for i, (total, who) in enumerate([
        (480, "alice, bob and chen"), (125, "alice and bob"),
        (1000, "chen, dana and frank"), (77, "erin and frank")]):
        out.append(T(f"bill.{i}", "finance",
                     f"split a bill of {total} among {who}",
                     expect={"min_results": 2, "all_rel": "settlement",
                             "sum_arg": [2, total]},
                     compositional=True, capability="split_bill + bill_settled"))
    # -- ledger statistics ----------------------------------------------
    for i, (d0, d1) in enumerate([
        ("2026-12-28", "2027-01-01"), ("2026-12-28", "2026-12-30"),
        ("2026-12-30", "2027-01-01"), ("2026-12-28", "2027-01-03")]):
        out.append(T(f"stats.{i}", "finance",
                     f"total spend between {d0} and {d1}",
                     expect={"min_results": 3, "all_rel": "category_total"},
                     capability="ledger_stats"))
    # -- expense report (2 oracles + lens) -------------------------------
    for i, (total, who, p) in enumerate([
        (480, "alice and bob", "alice"), (240, "chen and dana", "dana"),
        (900, "alice, bob and erin", "bob"), (120, "frank and alice", "frank")]):
        out.append(T(f"exp.{i}", "finance",
                     f"expense report: split {total} among {who} for 2026-12-28 "
                     f"to 2027-01-01 and balance for {p}",
                     expect={"min_results": 1, "all_rel": "expense_report"},
                     compositional=True,
                     capability="split_bill + ledger_stats + expense_report"))
    # -- meal plans ------------------------------------------------------
    for i, (k, cost, who, prot) in enumerate([
        (3, 80, "chen", 20), (2, 60, "frank", 0),
        (3, 100, "dana", 0), (2, 45, "chen", 10)]):
        suffix = f" with at least {prot} protein" if prot else ""
        out.append(T(f"meal.{i}", "meal",
                     f"plan {k} dinners under {cost} for {who}{suffix}",
                     expect={"min_results": k, "all_rel": "chosen"},
                     compositional=True, capability="meal_plan + meal_planned"))
    # -- shopping baskets ------------------------------------------------
    for i, body in enumerate([
        "2 milk, 1 bread, 3 eggs; budget 50",
        "1 coffee, 2 apples; budget 60",
        "2 pasta, 1 olive_oil, 1 tofu; budget 70",
        "1 detergent, 2 bananas, 1 yogurt; budget 80"]):
        out.append(T(f"basket.{i}", "purchase",
                     "cheapest basket: " + body,
                     expect={"min_results": 2, "all_rel": "basket_line"},
                     compositional=True, capability="basket + basket_ready"))
    # -- routes ----------------------------------------------------------
    for i, (src, dst, by, mx) in enumerate([
        ("riverside", "airport", "09:30", 1),
        ("riverside", "airport", "10:30", 2),
        ("central", "airport", "09:30", 1),
        ("riverside", "harbour", "09:00", 1)]):
        out.append(T(f"route.{i}", "routing",
                     f"route from {src} to {dst} arriving before {by} "
                     f"with at most {mx} transfers",
                     expect={"min_results": 1, "all_rel": "route_leg"},
                     compositional=True, capability="route + route_ready"))
    # -- directory -------------------------------------------------------
    for i, (t, d, s) in enumerate([
        ("payments", "2026-12-28", "postgres"),
        ("payments", "2026-12-29", "postgres"),
        ("payments", "2026-12-30", "postgres"),
        ("payments", "2026-12-31", "postgres")]):
        out.append(T(f"oncall.{i}", "org",
                     f"who is on call for {t} on {d} and knows {s}",
                     expect={"min_results": 1, "all_rel": "qualified_oncall"},
                     compositional=True, capability="qualified_oncall lens join"))
    for i, t in enumerate(["payments", "infra", "design", "data"]):
        out.append(T(f"org.{i}", "org", f"how many employees in {t}",
                     expect={"min_results": 1, "all_rel": "org_count"},
                     compositional=True, capability="org_stats + org_reported"))
    # -- habits ----------------------------------------------------------
    for i, p in enumerate(["alice", "bob", "chen"]):
        out.append(T(f"streak.{i}", "logistics",
                     f"longest streak of walk for {p}",
                     expect={"min_results": 1, "all_rel": "streak"},
                     compositional=True, capability="habit_streak + streak_reported"))
    out.append(T("remind.0", "logistics", "show reminders",
                 expect={"min_results": 1, "all_rel": "reminder"},
                 capability="dose_reminder lens with negation"))
    # -- direct queries / meta / updates --------------------------------
    out.append(T("q.0", "query", "optimal_slot(req1,?D,?S,?E)",
                 expect={"allow_empty": True}, capability="bare atom query"))
    out.append(T("meta.0", "meta", "show state",
                 expect={"chat_ok": True}, capability="state inspection"))
    out.append(T("up.0", "update", "assert allergy(erin,shellfish)",
                 expect={"chat_ok": True}, capability="knowledge acquisition"))
    return out


def structured_specs():
    """Structured tasks used to compare engine execution models directly."""
    out = []
    for i, (dur, who, d0, d1) in enumerate([
        (45, "alice:bob:chen", "2026-12-28", "2026-12-30"),
        (60, "bob:dana", "2026-12-28", "2026-12-31"),
        (30, "alice:erin", "2026-12-29", "2027-01-01"),
        (90, "chen:frank", "2026-12-28", "2027-01-02"),
        (120, "alice:bob:chen:dana", "2026-12-28", "2027-01-03"),
    ]):
        out.append(T(f"s.cal.{i}", "scheduling", task={
            "id": f"s.cal.{i}", "family": "scheduling_bench",
            "assert": [f"meeting_request(req1,{dur},{d0},{d1},{who})"],
            "goal": ["slot_found(req1)"],
            "query": "optimal_slot(req1,?D,?S,?E)",
            "tags": ["calendar", "scheduling"]},
            expect={"min_results": 1, "all_rel": "optimal_slot"},
            compositional=True, capability="find_slot + slot_is_found"))
    for i, (total, who) in enumerate([(480, "alice:bob:chen"), (125, "alice:bob"),
                                      (1000, "chen:dana:frank"), (77, "erin:frank")]):
        out.append(T(f"s.bill.{i}", "finance", task={
            "id": f"s.bill.{i}", "family": "finance_bench",
            "assert": [f"bill(b1,{total},{who})"],
            "goal": ["settled(b1)"], "query": "settlement(b1,?P,?A)",
            "tags": ["ledger", "finance"]},
            expect={"min_results": 2, "all_rel": "settlement", "sum_arg": [2, total]},
            compositional=True, capability="split_bill + bill_settled"))
    return out


def unsupported_specs():
    return [
        "please write a poem about the sea",
        "what is the meaning of life",
        "book me a flight to Paris tomorrow",
        "translate this paragraph into French",
        "predict the stock market next week",
        "summarise the attached PDF",
        "give me medical advice for a headache",
        "find a 45 minute slot for alice, bob and chen between 2099-01-01 and 2099-01-02",
    ]


def check(r: dict, expect: dict) -> tuple[bool, str]:
    """Independent answer checker (no engine internals)."""
    if expect.get("chat_ok"):
        return (bool(r.get("ok")), "chat ok")
    answers = [norm(a) for a in r.get("answers", [])]
    if expect.get("allow_empty"):
        return True, "query allowed empty"
    if len(answers) < expect.get("min_results", 1):
        return False, f"only {len(answers)} results"
    if "max_results" in expect and len(answers) > expect["max_results"]:
        return False, f"too many results: {len(answers)}"
    if "all_rel" in expect:
        for a in answers:
            if a.split("(")[0] != expect["all_rel"]:
                return False, f"unexpected relation in {a}"
    if "sum_arg" in expect:
        idx, want = expect["sum_arg"]
        total = 0
        for a in answers:
            args = a[a.index("(") + 1:-1].split(",")
            try:
                from fractions import Fraction
                total += Fraction(args[idx])
            except (ValueError, IndexError, ZeroDivisionError):
                return False, f"non-numeric arg {idx} in {a}"
        if abs(float(total) - float(want)) > 1e-6:
            return False, f"sum {total} != {want}"
    if not r.get("integrity", {}).get("ok", False):
        return False, "weave integrity failed"
    return True, "ok"
