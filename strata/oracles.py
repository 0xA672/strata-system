"""
STRATA / oracles.py -- bounded deterministic solvers plus independent verifiers.

Every solver is a pure function of the materialised store.  Every verifier is a
*different, simpler* implementation that recomputes the answer (and the search
statistics) from the same atoms, and compares them with the emitted certificate
and delta.  The substrate admits oracle output only after verification, so an
incorrect or lucky guess cannot contaminate the weave.

All arithmetic is exact (fractions).  All enumeration bounds are explicit.
"""
from __future__ import annotations

import itertools
from collections import defaultdict
from fractions import Fraction

from .skills import Oracle, OracleBank, OracleResult
from .terms import Atom, auto, atom, num, sym, term_to_py


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def rows(store, rel):
    return store.all_of(rel)


def v(a: Atom, i: int):
    return term_to_py(a.args[i])


def f(a: Atom, i: int) -> Fraction:
    return a.args[i].value if a.args[i].kind == "num" else Fraction(str(v(a, i)))


def clock(s) -> int:
    s = str(s)
    if ":" in s:
        h, m = s.split(":")[:2]
        return int(h) * 60 + int(m)
    return int(s)


def ck(x) -> str:
    x = int(x) % 1440
    return f"{x // 60:02d}:{x % 60:02d}"


def grouped(res: OracleResult) -> dict[str, list[Atom]]:
    d = defaultdict(list)
    for a in res.adds:
        d[a.rel].append(a)
    return d


def demand(store, rel, why):
    r = rows(store, rel)
    if not r:
        raise CertificateError(f"missing {rel} for {why}")
    return r


class CertificateError(Exception):
    pass


def pick(store, b, rel, names):
    """Resolve one request row, honouring planner bindings (if ground)."""
    cands = rows(store, rel)
    for key in names:
        if key in b and b[key].is_ground() and b[key].kind != "var":
            val = str(b[key].value)
            cands = [c for c in cands if len(c.args) > 0 and str(v(c, 0)) == val]
            break
    return cands[0] if cands else None


# ===========================================================================
# 1. calendar: earliest common slot
# ===========================================================================
def _slot_inputs(store):
    free = defaultdict(list)
    for a in rows(store, "free"):
        free[(v(a, 0), v(a, 1))].append((clock(v(a, 2)), clock(v(a, 3))))
    busy = defaultdict(list)
    for a in rows(store, "busy"):
        busy[(v(a, 0), v(a, 1))].append((clock(v(a, 2)), clock(v(a, 3))))
    earliest = {}
    for a in rows(store, "no_meetings_before"):
        earliest[v(a, 0)] = clock(v(a, 1))
    weekends = {v(a, 0) for a in rows(store, "weekend")}
    avoid = bool(rows(store, "avoid_weekend"))
    return free, busy, earliest, weekends, avoid


def _slot_feasible(d, s, dur, people, free, busy, earliest, weekends, avoid):
    e = s + dur
    if avoid and d in weekends:
        return False
    for p in people:
        if s < earliest.get(p, 0):
            return False
        if not any(fs <= s and e <= fe for fs, fe in free.get((p, d), ())):
            return False
        if any(bs < e and s < be for bs, be in busy.get((p, d), ())):
            return False
    return True


def slot_solve(store, b):
    req = pick(store, b, "meeting_request", [sym("?R"), ])
    if req is None:
        return OracleResult(note="no meeting request")
    R, dur, d0, d1, plist = [v(req, i) for i in range(5)]
    dur = int(dur)
    people = str(plist).split(":")
    free, busy, earliest, weekends, avoid = _slot_inputs(store)
    from datetime import date, timedelta
    days = []
    d = date.fromisoformat(str(d0))
    end = date.fromisoformat(str(d1))
    while d <= end and len(days) < 21:
        days.append(d.isoformat())
        d += timedelta(days=1)
    grid = int(v(rows(store, "timegrid")[0], 0)) if rows(store, "timegrid") else 15
    checked, feasible = 0, []
    for day in days:
        for s in range(0, 1440, grid):
            checked += 1
            if _slot_feasible(day, s, dur, people, free, busy, earliest, weekends, avoid):
                feasible.append((day, s))
    if not feasible:
        return OracleResult(note="no feasible slot", certificate={
            "method": "bounded_exhaustive", "checked": checked, "feasible": 0,
            "bound": "lexicographic earliest (date,start)", "result": "infeasible"})
    day, s = feasible[0]
    e = s + dur
    return OracleResult(
        adds=[atom("optimal_slot", R, day, ck(s), ck(e))],
        certificate={"method": "bounded_exhaustive", "checked": checked,
                     "feasible": len(feasible), "chosen": [str(day), ck(s), ck(e)],
                     "participants": people, "duration": dur,
                     "bound": "lexicographic earliest (date,start)"},
        note="earliest common slot found")


def slot_verify(store, b, res):
    req = rows(store, "meeting_request")
    if not req:
        return False, "no request"
    req = req[0]
    R, dur, d0, d1, plist = [v(req, i) for i in range(5)]
    people = str(plist).split(":")
    free, busy, earliest, weekends, avoid = _slot_inputs(store)
    from datetime import date, timedelta
    days, d, end = [], date.fromisoformat(str(d0)), date.fromisoformat(str(d1))
    while d <= end and len(days) < 21:
        days.append(d.isoformat())
        d += timedelta(days=1)
    grid = int(v(rows(store, "timegrid")[0], 0)) if rows(store, "timegrid") else 15
    # Independent recomputation using *set algebra on grid cells* rather than
    # interval predicates: for each person build the set of admissible start
    # indices, then intersect across participants.
    feas2 = []
    checked2 = 0
    for day in days:
        if avoid and day in weekends:
            checked2 += len(range(0, 1440, grid))
            continue
        allowed = None
        for p in people:
            cells = set()
            for fs, fe in free.get((p, day), ()):
                for s in range(0, 1440, grid):
                    if s >= fs and s + int(dur) <= fe and s >= earliest.get(p, 0):
                        cells.add(s)
            blocked = set()
            for bs, be in busy.get((p, day), ()):
                for s in range(0, 1440, grid):
                    if bs < s + int(dur) and s < be:
                        blocked.add(s)
            cells -= blocked
            allowed = cells if allowed is None else (allowed & cells)
        allowed = allowed or set()
        for s in range(0, 1440, grid):
            checked2 += 1
            if s in allowed:
                feas2.append((day, s))
    c = res.certificate
    if c.get("checked") != checked2 or c.get("feasible") != len(feas2):
        return False, f"search stats mismatch: {c.get('checked')}/{checked2}, {c.get('feasible')}/{len(feas2)}"
    if not feas2:
        return bool(not res.adds), "infeasible but atoms emitted" if res.adds else "infeasible verified"
    day, s = feas2[0]
    got = grouped(res).get("optimal_slot", [])
    if len(got) != 1:
        return False, "expected exactly one optimal_slot atom"
    a = got[0]
    if [v(a, 0), v(a, 1), v(a, 2), v(a, 3)] != [R, day, ck(s), ck(s + int(dur))]:
        return False, f"non-optimal slot emitted: {a} vs {(day, ck(s))}"
    if not _slot_feasible(day, s, int(dur), people, free, busy, earliest, weekends, avoid):
        return False, "emitted slot is infeasible"
    return True, f"exhaustive {checked2} candidates, {len(feas2)} feasible, optimum confirmed"


# ===========================================================================
# 2. ledger: exact bill split
# ===========================================================================
def _bill_inputs(store, R):
    total = None
    people = []
    for a in rows(store, "bill"):
        if v(a, 0) == R:
            total, people = f(a, 1), str(v(a, 2)).split(":")
    weights = {v(a, 1): f(a, 2) for a in rows(store, "share_weight") if v(a, 0) == R}
    prepay = defaultdict(Fraction)
    for a in rows(store, "prepay"):
        if v(a, 0) == R:
            prepay[v(a, 1)] += f(a, 2)
    return total, people, weights, prepay


def bill_solve(store, b):
    bills = rows(store, "bill")
    if not bills:
        return OracleResult(note="no bill")
    R = str(v(bills[0], 0))
    total, people, weights, prepay = _bill_inputs(store, R)
    if total is None:
        return OracleResult(note="no bill")
    w = {p: weights.get(p, Fraction(1)) for p in people}
    den = sum(w.values())
    shares = {p: total * w[p] / den for p in people}
    settle = {p: shares[p] - prepay[p] for p in people}
    adds = [atom("settlement", R, p, num(settle[p])) for p in sorted(people, key=str)]
    adds.append(atom("check", R, num(total)))
    return OracleResult(adds=adds, certificate={
        "method": "exact_rational", "total": str(total), "weights": {k: str(x) for k, x in w.items()},
        "shares": {k: str(x) for k, x in shares.items()},
        "prepay": {k: str(x) for k, x in prepay.items()},
        "sum_settlements": str(sum(settle.values())),
        "sum_prepay": str(sum(prepay.values()))},
        note="exact rational split")


def bill_verify(store, b, res):
    bills = rows(store, "bill")
    if not bills:
        return False, "no bill"
    R = str(v(bills[0], 0))
    total, people, weights, prepay = _bill_inputs(store, R)
    # independent recomputation: direct proportional allocation, different order
    den = sum(weights.get(p, Fraction(1)) for p in people)
    expect = {p: total * weights.get(p, Fraction(1)) / den - prepay[p] for p in people}
    g = grouped(res)
    ss = g.get("settlement", [])
    if len(ss) != len(people) or any(v(a, 0) != R for a in ss):
        return False, "unexpected settlement atoms"
    got = {v(a, 1): f(a, 2) for a in ss}
    if got != expect:
        return False, f"settlements {got} != {expect}"
    if any(x < 0 for x in expect.values()):
        return False, "negative settlement"
    ch = g.get("check", [])
    if len(ch) != 1 or f(ch[0], 1) != total:
        return False, "check atom wrong"
    c = res.certificate
    if Fraction(c["sum_settlements"]) + Fraction(c["sum_prepay"]) != total:
        return False, "certificate sums do not close"
    if set(c["shares"]) != set(people):
        return False, "certificate share set mismatch"
    if any(Fraction(x) != expect[p] + prepay[p] for p, x in c["shares"].items()):
        return False, "certificate shares mismatch"
    return True, f"{len(people)} shares close exactly, prepay reconciled"


# ===========================================================================
# 3. ledger statistics
# ===========================================================================
def _tx(store, w):
    lo, hi = str(v(w, 0)), str(v(w, 1))
    out = []
    for a in rows(store, "tx"):
        if lo <= str(v(a, 3)) <= hi:
            out.append(a)
    return out


def stats_solve(store, b):
    ws = rows(store, "ledger_window")
    if not ws:
        return OracleResult(note="no window")
    txs = _tx(store, ws[0])
    per, cat = defaultdict(Fraction), defaultdict(Fraction)
    for a in txs:
        per[v(a, 1)] += f(a, 2)
        cat[v(a, 4)] += f(a, 2)
    adds = [atom("balance", p, num(x)) for p, x in sorted(per.items())]
    adds += [atom("category_total", c, num(x)) for c, x in sorted(cat.items())]
    adds.append(atom("spend_count", len(txs)))
    return OracleResult(adds=adds, certificate={
        "method": "exact_sum", "tx_count": len(txs),
        "gross": str(sum((f(a, 2) for a in txs), Fraction(0))),
        "persons": len(per), "categories": len(cat)},
        note="ledger aggregates")


def stats_verify(store, b, res):
    ws = rows(store, "ledger_window")
    txs = _tx(store, ws[0]) if ws else []
    # independent recomputation using a different accumulation strategy
    gross = sum((f(a, 2) for a in txs), Fraction(0))
    g = grouped(res)
    bal = {v(a, 0): f(a, 1) for a in g.get("balance", [])}
    cats = {v(a, 0): f(a, 1) for a in g.get("category_total", [])}
    if sum(bal.values()) != gross or sum(cats.values()) != gross:
        return False, "aggregates do not sum to gross"
    for p in set(v(a, 1) for a in txs):
        want = sum((f(a, 2) for a in txs if v(a, 1) == p), Fraction(0))
        if bal.get(p) != want:
            return False, f"balance mismatch for {p}"
    for c in set(v(a, 4) for a in txs):
        want = sum((f(a, 2) for a in txs if v(a, 4) == c), Fraction(0))
        if cats.get(c) != want:
            return False, f"category mismatch for {c}"
    sc = g.get("spend_count", [])
    if len(sc) != 1 or v(sc[0], 0) != len(txs):
        return False, "count mismatch"
    if res.certificate.get("tx_count") != len(txs) or \
       Fraction(res.certificate.get("gross", "-1")) != gross:
        return False, "certificate mismatch"
    return True, f"{len(txs)} transactions reconciled exactly"


# ===========================================================================
# 4. pantry: constrained meal plan
# ===========================================================================
def _meal_inputs(store, who):
    recipes = {v(a, 0): (f(a, 1), f(a, 2), str(v(a, 3)))
               for a in rows(store, "recipe")}
    allergens = {str(v(a, 1)) for a in rows(store, "allergy") if v(a, 0) == who}
    needs = defaultdict(list)
    for a in rows(store, "needs"):
        needs[v(a, 0)].append((v(a, 1), f(a, 2)))
    stock = {v(a, 0): f(a, 1) for a in rows(store, "pantry")}
    return recipes, allergens, needs, stock


def _meal_feasible(combo, recipes, allergens, needs, stock, maxcost, minprot):
    if any(recipes[r][2] in allergens for r in combo):
        return False, 0, 0
    cost = sum((recipes[r][0] for r in combo), Fraction(0))
    prot = sum((recipes[r][1] for r in combo), Fraction(0))
    if cost > maxcost or prot < minprot:
        return False, 0, 0
    used = defaultdict(Fraction)
    for r in combo:
        for it, q in needs[r]:
            used[it] += q
    if any(used[it] > stock.get(it, 0) for it in used):
        return False, 0, 0
    return True, cost, prot


def meal_solve(store, b):
    goals = rows(store, "meal_goal")
    if not goals:
        return OracleResult(note="no meal goal")
    g = goals[0]
    G, k, maxcost, minprot, who = v(g, 0), int(v(g, 1)), f(g, 2), f(g, 3), v(g, 4)
    recipes, allergens, needs, stock = _meal_inputs(store, who)
    names = sorted(recipes)
    checked, feasible = 0, []
    for combo in itertools.combinations(names, min(k, len(names))):
        checked += 1
        ok, cost, prot = _meal_feasible(combo, recipes, allergens, needs, stock, maxcost, minprot)
        if ok:
            feasible.append((cost, -prot, combo))
    if not feasible:
        return OracleResult(note="no feasible meal plan", certificate={
            "method": "bounded_combination", "checked": checked, "feasible": 0})
    feasible.sort(key=lambda x: (x[0], x[1], x[2]))
    cost, nprot, combo = feasible[0]
    adds = [atom("chosen", G, r) for r in combo]
    adds += [atom("plan_cost", G, num(cost)), atom("plan_protein", G, num(-nprot))]
    return OracleResult(adds=adds, certificate={
        "method": "bounded_combination", "checked": checked,
        "feasible": len(feasible), "optimum_cost": str(cost),
        "protein": str(-nprot), "allergens": sorted(allergens),
        "order": "min cost, then max protein, then lexical"},
        note="optimal meal plan")


def meal_verify(store, b, res):
    goals = rows(store, "meal_goal")
    if not goals:
        return False, "no meal goal"
    g = goals[0]
    G, k, maxcost, minprot, who = v(g, 0), int(v(g, 1)), f(g, 2), f(g, 3), v(g, 4)
    recipes, allergens, needs, stock = _meal_inputs(store, who)
    # independent recursive enumeration (different algorithm from combinations)
    names = sorted(recipes)
    best, checked2, feas2 = None, 0, 0

    def rec(i, cur):
        nonlocal best, checked2, feas2
        if len(cur) == k:
            checked2 += 1
            ok, cost, prot = _meal_feasible(tuple(cur), recipes, allergens, needs, stock, maxcost, minprot)
            if ok:
                feas2 += 1
                key = (cost, -prot, tuple(cur))
                if best is None or key < best:
                    best = key
            return
        if i >= len(names):
            return
        rec(i + 1, cur)
        cur.append(names[i])
        rec(i + 1, cur)
        cur.pop()
    rec(0, [])
    c = res.certificate
    if c.get("checked") != checked2 or c.get("feasible") != feas2:
        return False, f"enumeration stats mismatch {c.get('checked')}/{checked2}, {c.get('feasible')}/{feas2}"
    if Fraction(c.get("optimum_cost", "-1")) != (best[0] if best else -1):
        return False, "certificate optimum cost mismatch"
    if Fraction(c.get("protein", "-1")) != (-best[1] if best else -1):
        return False, "certificate protein mismatch"
    if best is None:
        return bool(not res.adds), "infeasible but atoms emitted" if res.adds else "infeasible verified"
    d = grouped(res)
    got = tuple(sorted(v(a, 1) for a in d.get("chosen", [])))
    if got != tuple(sorted(best[2])):
        return False, f"non-optimal plan {got} != {best[2]}"
    pc = d.get("plan_cost", [])
    pp = d.get("plan_protein", [])
    if len(pc) != 1 or f(pc[0], 1) != best[0] or len(pp) != 1 or f(pp[0], 1) != -best[1]:
        return False, "cost/protein atoms wrong"
    ok, _, _ = _meal_feasible(got, recipes, allergens, needs, stock, maxcost, minprot)
    if not ok:
        return False, "emitted plan infeasible"
    return True, f"{checked2} combinations enumerated, {feas2} feasible, optimum confirmed"


# ===========================================================================
# 5. shop: cheapest basket with coupons and stock
# ===========================================================================
def _shop_inputs(store, G):
    lists = [(v(a, 1), int(v(a, 2))) for a in rows(store, "shopping_list") if v(a, 0) == G]
    offers = defaultdict(list)
    for a in rows(store, "offer"):
        offers[v(a, 1)].append((v(a, 0), f(a, 2), int(v(a, 3)), v(a, 4)))
    coupons = [(v(a, 0), f(a, 1), f(a, 2)) for a in rows(store, "coupon")]
    limits = {v(a, 0): f(a, 1) for a in rows(store, "budget")}
    return sorted(set(lists)), offers, coupons, limits.get(G)


def _basket_total(assign, offers, coupons):
    subtotal = defaultdict(Fraction)
    for item, qty, sku in assign:
        for s, p, q, st in offers[item]:
            if s == sku:
                subtotal[st] += p * qty
                break
    disc = {}
    for st, sub in subtotal.items():
        best = max([d for c, th, d in coupons if c == st and sub >= th], default=Fraction(0))
        disc[st] = best
    return sum(subtotal.values()) - sum(disc.values()), dict(subtotal), disc


def basket_solve(store, b):
    gs = {v(a, 0) for a in rows(store, "shopping_list")}
    if not gs:
        return OracleResult(note="no shopping list")
    G = sorted(gs)[0]
    lists, offers, coupons, limit = _shop_inputs(store, G)
    choices = []
    for item, qty in lists:
        c = sorted([(sku, st, p) for sku, p, stock, st in offers[item] if stock >= qty])
        if not c:
            return OracleResult(note=f"{item} unavailable", certificate={
                "method": "bounded_assignment", "checked": 0, "feasible": 0,
                "missing": item})
        choices.append([(item, qty, sku) for sku, st, p in c])
    if len(lists) > 8:
        return OracleResult(note="list exceeds enumeration bound", certificate={
            "method": "bounded_assignment", "checked": 0, "feasible": 0})
    checked, best = 0, None
    for assign in itertools.product(*choices):
        checked += 1
        total, sub, disc = _basket_total(assign, offers, coupons)
        if limit is not None and total > limit:
            continue
        key = (total, tuple(sorted((x[0], x[2]) for x in assign)))
        if best is None or key < best[0]:
            best = (key, assign, total, sub, disc)
    if best is None:
        return OracleResult(note="no basket within budget/stock", certificate={
            "method": "bounded_assignment", "checked": checked, "feasible": 0})
    (key, assign, total, sub, disc) = best
    adds = [atom("basket_line", G, item, sku, num(next(p for s, p, q, st in offers[item] if s == sku)))
            for item, qty, sku in assign]
    adds.append(atom("basket_total", G, num(total)))
    return OracleResult(adds=adds, certificate={
        "method": "bounded_assignment", "checked": checked,
        "feasible": sum(1 for _ in itertools.product(*choices)
                        if limit is None or _basket_total(_, offers, coupons)[0] <= limit),
        "optimum_total": str(total), "coupons": {k: str(x) for k, x in disc.items()},
        "budget": str(limit) if limit is not None else "none"},
        note="cheapest feasible basket")


def basket_verify(store, b, res):
    gs = {v(a, 0) for a in rows(store, "shopping_list")}
    if not gs:
        return False, "no shopping list"
    G = sorted(gs)[0]
    lists, offers, coupons, limit = _shop_inputs(store, G)
    # independent exhaustive recursion
    best, checked2, feas2 = None, 0, 0

    def rec(i, cur):
        nonlocal best, checked2, feas2
        if i == len(lists):
            checked2 += 1
            total, _, _ = _basket_total(cur, offers, coupons)
            if limit is not None and total > limit:
                return
            feas2 += 1
            key = (total, tuple(sorted((x[0], x[2]) for x in cur)))
            if best is None or key < best[0]:
                best = (key, tuple(cur), total)
            return
        item, qty = lists[i]
        for sku, p, stock, st in sorted(offers[item]):
            if stock >= qty:
                rec(i + 1, cur + [(item, qty, sku)])
    rec(0, [])
    c = res.certificate
    if c.get("checked") != checked2 or c.get("feasible") != feas2:
        return False, f"assignment stats mismatch {c.get('checked')}/{checked2}, {c.get('feasible')}/{feas2}"
    if best is None:
        return bool(not res.adds), "infeasible but atoms emitted" if res.adds else "infeasible verified"
    d = grouped(res)
    lines = d.get("basket_line", [])
    got = tuple(sorted((v(a, 1), v(a, 2)) for a in lines))
    want = tuple(sorted((x[0], x[2]) for x in best[1]))
    if got != want:
        return False, f"non-optimal basket {got} != {want}"
    for a in lines:
        item, sku = v(a, 1), v(a, 2)
        if not any(s == sku for s, p, q, st in offers[item]):
            return False, f"line {a} not an offer"
        p = next(p for s, p, q, st in offers[item] if s == sku)
        if f(a, 3) != p:
            return False, f"line price wrong in {a}"
    bt = d.get("basket_total", [])
    if len(bt) != 1 or f(bt[0], 1) != best[2]:
        return False, "basket total wrong"
    if Fraction(c.get("optimum_total", "-1")) != best[2]:
        return False, "certificate optimum total mismatch"
    return True, f"{checked2} store assignments enumerated, minimum confirmed"


# ===========================================================================
# 6. transit: time-dependent route with transfer bound
# ===========================================================================
def _route_inputs(store):
    legs = []
    cancelled = {(v(a, 0), v(a, 1), v(a, 2), v(a, 3)) for a in rows(store, "cancelled_leg")}
    for a in rows(store, "leg"):
        L, A, B, D, E = [v(a, i) for i in range(5)]
        if (L, A, B, str(D)) in cancelled:
            continue
        legs.append((L, A, B, clock(D), clock(E)))
    return sorted(legs, key=lambda x: (x[3], x[4], x[0], x[1], x[2]))


def route_solve(store, b):
    reqs = rows(store, "route_request")
    if not reqs:
        return OracleResult(note="no route request")
    r = reqs[0]
    G, src, dst, by, mx = v(r, 0), v(r, 1), v(r, 2), clock(v(r, 3)), int(v(r, 4))
    legs = _route_inputs(store)
    best, checked, feas = None, 0, 0
    stack = [(src, 0, -1, 0, [])]     # place, time, line, transfers, path
    while stack:
        place, t, line, xf, path = stack.pop()
        checked += 1
        if len(path) > 7:
            continue
        if place == dst and path:
            feas += 1
            key = (path[-1][4], xf, len(path), tuple((l, a, bb, d, e) for l, a, bb, d, e in path))
            if best is None or key < best[0]:
                best = (key, tuple(path), xf)
            continue
        for L, A, B, dep, arr in legs:
            if A != place or dep < t or arr > by:
                continue
            nx = xf + (1 if line != -1 and L != line else 0)
            if nx > mx:
                continue
            stack.append((B, arr, L, nx, path + [(L, A, B, dep, arr)]))
    if best is None:
        return OracleResult(note="no route", certificate={
            "method": "bounded_dfs", "states": checked, "feasible": 0})
    path, xf = best[1], best[2]
    adds = [atom("route_leg", G, i, L, A, B, ck(dep), ck(arr))
            for i, (L, A, B, dep, arr) in enumerate(path)]
    adds.append(atom("route_summary", G, ck(path[-1][4]), xf))
    return OracleResult(adds=adds, certificate={
        "method": "bounded_dfs", "states": checked, "feasible": feas,
        "best_arrival": ck(path[-1][4]), "transfers": xf,
        "path": [[L, A, B] for L, A, B, d, e in path],
        "bound": "earliest arrival, then fewest transfers, then fewest legs"},
        note="verified route")


def route_verify(store, b, res):
    reqs = rows(store, "route_request")
    if not reqs:
        return False, "no route request"
    r = reqs[0]
    G, src, dst, by, mx = v(r, 0), v(r, 1), v(r, 2), clock(v(r, 3)), int(v(r, 4))
    legs = _route_inputs(store)
    # independent BFS over (place, line) states
    best, states, feas = None, 0, 0
    queue = [(src, 0, -1, 0, ())]
    while queue:
        place, t, line, xf, path = queue.pop(0)
        states += 1
        if len(path) > 7:
            continue
        if place == dst and path:
            feas += 1
            key = (path[-1][4], xf, len(path),
                   tuple((l, a, bb, d, e) for l, a, bb, d, e in path))
            if best is None or key < best[0]:
                best = (key, path, xf)
            continue
        for L, A, B, dep, arr in legs:
            if A != place or dep < t or arr > by:
                continue
            nx = xf + (1 if line != -1 and L != line else 0)
            if nx <= mx:
                queue.append((B, arr, L, nx, path + ((L, A, B, dep, arr),)))
    d = grouped(res)
    if best is None:
        return bool(not res.adds), "infeasible but atoms emitted" if res.adds else "infeasible verified"
    legs_got = sorted(d.get("route_leg", []), key=lambda a: int(v(a, 1)))
    want = best[1]
    if len(legs_got) != len(want):
        return False, "leg count mismatch"
    for i, (a, (L, A, B, dep, arr)) in enumerate(zip(legs_got, want)):
        if v(a, 0) != G or v(a, 1) != i:
            return False, f"leg index/key wrong in {a}"
        if [v(a, 2), v(a, 3), v(a, 4), clock(v(a, 5)), clock(v(a, 6))] != [L, A, B, dep, arr]:
            return False, f"leg {a} not optimal path"
        if (L, A, B, dep, arr) not in legs:
            return False, f"leg {a} not in schedule"
    sm = d.get("route_summary", [])
    if len(sm) != 1 or clock(v(sm[0], 1)) != want[-1][4] or v(sm[0], 2) != best[2]:
        return False, "route summary wrong"
    c = res.certificate
    if c.get("states") != states or c.get("feasible") != feas:
        return False, f"search stats mismatch {c.get('states')}/{states}"
    if c.get("best_arrival") != ck(best[1][-1][4]) or c.get("transfers") != best[2]:
        return False, "certificate route summary mismatch"
    if c.get("path") != [[L, A, B] for L, A, B, d, e in best[1]]:
        return False, "certificate path mismatch"
    return True, f"{states} states explored, {feas} paths, earliest arrival confirmed"


# ===========================================================================
# 7. directory statistics
# ===========================================================================
def org_solve(store, b):
    qs = rows(store, "org_query")
    if not qs:
        return OracleResult(note="no org query")
    q = qs[0]
    T, G = v(q, 0), v(q, 1)
    emps = [v(a, 0) for a in rows(store, "employee") if v(a, 1) == T]
    skills = {v(a, 1) for a in rows(store, "skill") if v(a, 0) in emps}
    oncall = {v(a, 0) for a in rows(store, "oncall") if v(a, 1) == T}
    return OracleResult(adds=[atom("org_count", T, len(emps)),
                              atom("org_skill_count", T, len(skills)),
                              atom("org_oncall", T, len(oncall)),
                              atom("team_report", T, G, len(emps))],
                        certificate={"method": "exact_count", "employees": sorted(emps),
                                     "skills": sorted(skills), "oncall": sorted(oncall)},
                        note="team statistics")


def org_verify(store, b, res):
    qs = rows(store, "org_query")
    if not qs:
        return False, "no org query"
    T, G = v(qs[0], 0), v(qs[0], 1)
    emps = {v(a, 0) for a in rows(store, "employee") if v(a, 1) == T}
    skills = {v(a, 1) for a in rows(store, "skill") if v(a, 0) in emps}
    oncall = {v(a, 0) for a in rows(store, "oncall") if v(a, 1) == T}
    d = grouped(res)
    if len(d.get("org_count", [])) + len(d.get("org_skill_count", [])) + \
       len(d.get("org_oncall", [])) + len(d.get("team_report", [])) != 4:
        return False, "unexpected extra org atoms"
    for rel, want in [("org_count", len(emps)), ("org_skill_count", len(skills)),
                      ("org_oncall", len(oncall))]:
        xs = [a for a in d.get(rel, []) if v(a, 0) == T]
        if len(xs) != 1 or v(xs[0], 1) != want:
            return False, f"{rel} mismatch"
    c = res.certificate
    if set(c.get("employees", [])) != emps or set(c.get("skills", [])) != skills:
        return False, "certificate roster mismatch"
    if set(c.get("oncall", [])) != oncall:
        return False, "certificate oncall roster mismatch"
    tr = [a for a in d.get("team_report", []) if v(a, 0) == T]
    if len(tr) != 1 or v(tr[0], 1) != G or v(tr[0], 2) != len(emps):
        return False, "team_report atom missing or wrong"
    return True, f"{len(emps)} employees, {len(skills)} skills verified"


# ===========================================================================
# 8. habit streak logistics
# ===========================================================================
def streak_solve(store, b):
    qs = rows(store, "streak_query")
    if not qs:
        return OracleResult(note="no streak query")
    q = qs[0]
    P, H, G = v(q, 0), v(q, 1), v(q, 2)
    days = sorted({v(a, 2) for a in rows(store, "habit_log") if v(a, 0) == P and v(a, 1) == H
                   and v(a, 3) == 1})
    from datetime import date, timedelta
    best, cur, prev = 0, 0, None
    for d in days:
        dt = date.fromisoformat(str(d))
        cur = cur + 1 if prev and (dt - prev).days == 1 else 1
        prev = dt
        best = max(best, cur)
    return OracleResult(adds=[atom("streak", P, H, best), atom("streak_report", P, H, G, best)],
                        certificate={"method": "exact_scan", "days": [str(x) for x in days],
                                     "best": best}, note="longest consecutive run")


def streak_verify(store, b, res):
    qs = rows(store, "streak_query")
    if not qs:
        return False, "no streak query"
    P, H, G = v(qs[0], 0), v(qs[0], 1), v(qs[0], 2)
    days = sorted({str(v(a, 2)) for a in rows(store, "habit_log")
                   if v(a, 0) == P and v(a, 1) == H and v(a, 3) == 1})
    from datetime import date
    best2, run = 0, 0
    for i, d in enumerate(days):
        run = run + 1 if i and (date.fromisoformat(d) - date.fromisoformat(days[i - 1])).days == 1 else 1
        best2 = max(best2, run)
    d = grouped(res)
    if len(d.get("streak", [])) != 1 or len(d.get("streak_report", [])) != 1:
        return False, "unexpected extra streak atoms"
    st = [a for a in d.get("streak", []) if v(a, 0) == P and v(a, 1) == H]
    if len(st) != 1 or v(st[0], 2) != best2:
        return False, f"streak {st} != {best2}"
    if res.certificate.get("days") != days or res.certificate.get("best") != best2:
        return False, "certificate mismatch"
    sr = [a for a in d.get("streak_report", []) if v(a, 0) == P and v(a, 1) == H]
    if len(sr) != 1 or v(sr[0], 2) != G or v(sr[0], 3) != best2:
        return False, "streak_report atom missing or wrong"
    return True, f"{len(days)} logged days, streak {best2} verified"


# ===========================================================================
# registry
# ===========================================================================
SPECS = [
    ("find_slot", ["meeting_request(?R,?Dur,?D0,?D1,?P)"],
     ["optimal_slot(?R,?D,?S,?E)"], "calendar", ["calendar", "scheduling"], 2, slot_solve, slot_verify),
    ("split_bill", ["bill(?R,?T,?P)"],
     ["settlement(?R,?P,?A)", "check(?R,?T)"], "ledger", ["ledger", "finance"], 1, bill_solve, bill_verify),
    ("ledger_stats", ["ledger_window(?From,?To)"],
     ["balance(?P,?A)", "category_total(?C,?A)", "spend_count(?N)"],
     "ledger", ["ledger", "finance"], 1, stats_solve, stats_verify),
    ("meal_plan", ["meal_goal(?G,?K,?C,?P,?Who)"],
     ["chosen(?G,?R)", "plan_cost(?G,?C)", "plan_protein(?G,?P)"],
     "pantry", ["pantry", "meal"], 3, meal_solve, meal_verify),
    ("basket", ["shopping_list(?G,?I,?Q)"],
     ["basket_line(?G,?I,?S,?P)", "basket_total(?G,?A)"],
     "shop", ["shop", "purchase"], 2, basket_solve, basket_verify),
    ("route", ["route_request(?G,?From,?To,?By,?Mx)"],
     ["route_leg(?G,?I,?L,?A,?B,?D,?E)", "route_summary(?G,?A,?X)"],
     "transit", ["transit", "routing"], 3, route_solve, route_verify),
    ("org_stats", ["org_query(?T,?G)"],
     ["org_count(?T,?N)", "org_skill_count(?T,?N)", "org_oncall(?T,?N)", "team_report(?T,?G,?N)"],
     "directory", ["directory", "org"], 1, org_solve, org_verify),
    ("habit_streak", ["streak_query(?P,?H,?G)"],
     ["streak(?P,?H,?N)", "streak_report(?P,?H,?G,?N)"],
     "habits", ["habits", "logistics"], 1, streak_solve, streak_verify),
]


def build_bank(registry) -> OracleBank:
    bank = OracleBank(registry)
    for name, req, prod, mod, tags, cost, solve, verify in SPECS:
        bank.register(Oracle(name, req, prod, solve, verify,
                             tags=tags, cost=cost, module=mod,
                             description=f"certified {name} solver"))
    return bank
