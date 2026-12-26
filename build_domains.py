"""
Deterministic generator for STRATA's shipped knowledge modules.

Everything here is *data*, not code: the resulting JSON files are plain guarded
delta-rewrites and ground facts that a user (or the API) can inspect, edit,
extend or retract.  The fixed seed makes the shipped world reproducible.
"""
import json
import os
import random
from datetime import date, timedelta

R = random.Random(20261226)
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "strata", "domains")
os.makedirs(OUT, exist_ok=True)


def dump(name, obj):
    with open(os.path.join(OUT, name + ".json"), "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False, sort_keys=True)
    print(f"{name:20s} facts={len(obj.get('facts', [])):4d} rules={len(obj.get('rules', [])):3d}")


def mod(name, provides, facts=(), rules=(), oracles=(), always=False, requires=("core",)):
    return {"name": name, "provides": list(provides), "requires": list(requires),
            "always": always, "facts": list(facts), "rules": list(rules),
            "oracles": list(oracles)}


def rule(name, guard, add=(), delete=(), constraints=(), stratum=0, tags=(), priority=0):
    return {"name": name, "guard": list(guard), "add": list(add), "del": list(delete),
            "constraints": list(constraints), "stratum": stratum,
            "tags": list(tags), "priority": priority}


def A(rel, *args):
    def q(x):
        if isinstance(x, bool):
            return "true" if x else "false"
        s = str(x)
        return s
    return f"{rel}({','.join(q(a) for a in args)})"


# ---------------------------------------------------------------------------
# core
# ---------------------------------------------------------------------------
core = mod("core", ["core"], always=True, facts=[
    A("timegrid", 15), A("today", "2026-12-26"), A("currency", "cny"),
    A("system", "strata"), A("version", 1),
], rules=[
    rule("weekend_from_daytype", ["day_type(?D,weekend)"], [A("weekend", "?D")], tags=["core"]),
    rule("weekday_from_daytype", ["day_type(?D,weekday)"], [A("weekday", "?D")], tags=["core"]),
])
dump("core", core)

# ---------------------------------------------------------------------------
# calendar
# ---------------------------------------------------------------------------
PEOPLE = ["alice", "bob", "chen", "dana", "erin", "frank"]
DAYS = [(date(2026, 12, 28) + timedelta(days=i)).isoformat() for i in range(7)]
facts, rules = [], []
for d in DAYS:
    dt = date.fromisoformat(d)
    if dt.weekday() >= 5:
        facts.append(A("day_type", d, "weekend"))
    else:
        facts.append(A("day_type", d, "weekday"))
for p in PEOPLE:
    for d in DAYS[:5]:
        s = "09:00" if p not in ("erin",) else "08:30"
        e = "17:00" if p not in ("frank",) else "16:00"
        facts.append(A("free", p, d, s, e))
    for d in DAYS[5:]:
        if p == "dana":
            facts.append(A("free", p, d, "10:00", "14:00"))
facts.append(A("no_meetings_before", "alice", "10:00"))
facts.append(A("no_meetings_before", "chen", "09:30"))
facts.append(A("works", "alice", "payments"))
facts.append(A("works", "bob", "payments"))
facts.append(A("works", "chen", "infra"))
facts.append(A("works", "dana", "infra"))
facts.append(A("works", "erin", "design"))
facts.append(A("works", "frank", "design"))
for i, (p, d) in enumerate([(p, d) for d in DAYS[:5] for p in PEOPLE]):
    if R.random() < 0.55:
        h = R.choice([9, 10, 11, 12, 13, 14, 15])
        m = R.choice([0, 15, 30])
        s = f"{h:02d}:{m:02d}"
        ee = f"{h:02d}:{(m + 30) % 60:02d}" if m + 30 < 60 else f"{h+1:02d}:00"
        facts.append(A("event", p, d, s, ee))
# stable named events used by several tasks
facts += [
    A("event", "alice", "2026-12-28", "09:00", "09:30"),
    A("event", "bob", "2026-12-28", "11:00", "12:00"),
    A("event", "chen", "2026-12-28", "14:00", "15:00"),
    A("event", "alice", "2026-12-29", "13:00", "14:00"),
]
rules += [
    rule("event_blocks_time",
         ["event(?P,?D,?S,?E)", "not cancelled_event(?P,?D,?S,?E)"],
         [A("busy", "?P", "?D", "?S", "?E")], tags=["calendar"], stratum=1),
    rule("oncall_blocks_day",
         ["oncall_shift(?P,?D,?T)"],
         [A("busy", "?P", "?D", "00:00", "23:59")], tags=["calendar"], stratum=1),
    rule("slot_is_found", ["optimal_slot(?R,?D,?S,?E)"],
         [A("slot_found", "?R"), A("slot_detail", "?R", "?D", "?S", "?E")],
         tags=["scheduling"], stratum=2),
    rule("meeting_ready",
         ["slot_found(?R)", "room_ok(?Rm,?R)", "headcount_need(?R,?N)"],
         [A("meeting_ready", "?R", "?Rm")], tags=["scheduling"], stratum=3),
]
cal = mod("calendar", ["calendar", "scheduling"], facts, rules,
          oracles=["find_slot"])
dump("calendar", cal)

# ---------------------------------------------------------------------------
# directory
# ---------------------------------------------------------------------------
TEAMS = ["payments", "infra", "design", "data"]
SKILLS = ["postgres", "python", "kubernetes", "figma", "sql", "go", "rust"]
facts = []
roles = ["lead", "engineer", "analyst", "designer"]
for p in PEOPLE:
    t = R.choice(TEAMS)
    facts.append(A("employee", p, t, R.choice(roles)))
    for s in R.sample(SKILLS, R.randint(1, 3)):
        facts.append(A("skill", p, s))
    facts.append(A("contact", p, f"{p}@example.com", f"555-{1000+PEOPLE.index(p):04d}"))
for i in range(18):
    p = f"staff{i:02d}"
    t = R.choice(TEAMS)
    facts.append(A("employee", p, t, R.choice(roles)))
    for s in R.sample(SKILLS, R.randint(1, 3)):
        facts.append(A("skill", p, s))
    facts.append(A("contact", p, f"{p}@example.com", f"555-{2000+i:04d}"))
for t in TEAMS:
    for d in DAYS[:5]:
        p = R.choice([x for x in PEOPLE] + [f"staff{j:02d}" for j in range(18)])
        facts.append(A("oncall", p, t, d))
for i in range(8):
    facts.append(A("room", f"room{i}", R.choice([4, 8, 12, 20]), R.randint(1, 4)))
facts += [
    A("device", "laptop7", "laptop", "alice"), A("device", "phone3", "phone", "bob"),
    A("device", "tablet2", "tablet", "chen"),
    A("skill", "alice", "postgres"), A("oncall", "alice", "payments", "2026-12-28"),
    A("oncall", "alice", "payments", "2026-12-29"),
    A("oncall", "alice", "payments", "2026-12-30"),
    A("oncall", "alice", "payments", "2026-12-31"),
    A("required_skill", "payments", "postgres"),
    A("required_skill", "infra", "kubernetes"),
    A("required_skill", "data", "sql"),
]
rules = [
    rule("qualified_oncall",
         ["oncall(?P,?T,?D)", "skill(?P,?S)", "required_skill(?T,?S)"],
         [A("qualified_oncall", "?T", "?D", "?P")], tags=["directory"]),
    rule("team_member",
         ["employee(?P,?T,?R)"], [A("member", "?P", "?T")], tags=["directory"]),
    rule("contactable",
         ["employee(?P,?T,?R)", "contact(?P,?E,?Ph)"],
         [A("contactable", "?P", "?E")], tags=["directory"]),
    rule("room_fits",
         ["room(?R,?C,?F)", "headcount_need(?G,?N)"],
         [A("room_ok", "?R", "?G")],
         constraints=["?C >= ?N"], tags=["directory"]),
    rule("org_reported", ["org_count(?T,?N)"],
         [A("org_reported", "?T")], tags=["org"]),
]
dump("directory", mod("directory", ["directory", "org"], facts, rules, oracles=["org_stats"]))

# ---------------------------------------------------------------------------
# ledger
# ---------------------------------------------------------------------------
facts = [A("account", p) for p in PEOPLE]
CATS = ["food", "transport", "groceries", "utilities", "entertainment", "rent"]
for i in range(120):
    p = R.choice(PEOPLE)
    amt = R.choice([12, 18, 24, 35, 48, 60, 88, 120, 240, 360, 1250])
    d = R.choice(DAYS[:5])
    c = R.choice(CATS)
    facts.append(A("tx", f"t{i:03d}", p, amt, d, c))
facts += [A("category", c) for c in CATS]
rules = [
    rule("tx_is_spend", ["tx(?Id,?P,?A,?D,?C)"],
         [A("spend", "?Id", "?P", "?A", "?C")], tags=["ledger"]),
    rule("large_spend", ["tx(?Id,?P,?A,?D,?C)"],
         [A("large_spend", "?Id", "?P", "?A")],
         constraints=["?A >= 200"], tags=["ledger"]),
    rule("bill_settled", ["check(?R,?T)"],
         [A("settled", "?R")], tags=["finance"]),
    rule("expense_report", ["check(?R,?T)", "balance(?P,?A)"],
         [A("expense_report", "?R", "?P", "?A")], tags=["finance"]),
]
dump("ledger", mod("ledger", ["ledger", "finance"], facts, rules,
                   oracles=["split_bill", "ledger_stats"]))

# ---------------------------------------------------------------------------
# pantry / recipes
# ---------------------------------------------------------------------------
ITEMS = ["rice", "pasta", "tomato", "egg", "chicken", "tofu", "milk", "onion",
         "garlic", "cheese", "spinach", "potato", "beans", "bread", "yogurt",
         "peanut", "shrimp", "broccoli", "carrot", "flour", "oil", "soy_sauce",
         "mushroom", "beef", "oats", "banana"]
facts = []
for it in ITEMS:
    facts.append(A("pantry", it, R.randint(0, 12), R.choice(["g", "pcs", "ml"])))
RECIPES = {
    "tomato_pasta": (18, 14, ""), "chicken_rice": (32, 38, ""),
    "tofu_stirfry": (14, 24, "soy"), "peanut_noodles": (16, 18, "peanut"),
    "shrimp_fried_rice": (36, 34, "shellfish"), "spinach_omelette": (12, 20, ""),
    "bean_chili": (15, 22, ""), "mushroom_pasta": (22, 16, ""),
    "beef_stew": (48, 42, ""), "cheese_toast": (9, 12, "dairy"),
    "yogurt_bowl": (8, 11, "dairy"), "potato_curries": (17, 13, ""),
    "garlic_bread": (7, 6, ""), "broccoli_soup": (11, 9, ""),
    "carrot_salad": (6, 4, ""), "oat_porridge": (5, 8, ""),
    "egg_fried_rice": (13, 19, ""), "baked_chicken": (34, 40, ""),
    "tomato_soup": (10, 7, ""), "bean_burger": (19, 21, ""),
    "pasta_primavera": (20, 12, ""), "tofu_curry": (21, 25, ""),
    "milk_shake": (9, 10, "dairy"), "banana_pancake": (12, 11, ""),
    "cheese_pasta": (23, 17, "dairy"),
}
for r, (cost, prot, aller) in RECIPES.items():
    facts.append(A("recipe", r, cost, prot, aller or "none"))
    for it in R.sample(ITEMS, 3):
        facts.append(A("needs", r, it, R.randint(1, 3)))
facts += [A("allergy", "chen", "peanut"), A("allergy", "dana", "shellfish"),
          A("allergy", "frank", "dairy"), A("unit", "g"), A("unit", "pcs"),
          A("unit", "ml")]
rules = [
    rule("recipe_has_allergen",
         ["recipe(?R,?C,?P,?A)", "allergy(?Who,?A)"],
         [A("unsafe_recipe", "?R", "?Who", "?A")], tags=["meal"]),
    rule("pantry_short",
         ["needs(?R,?I,?Q)", "pantry(?I,?Have,?U)"],
         [A("short_ingredient", "?R", "?I")],
         constraints=["?Have < ?Q"], tags=["meal"]),
    rule("meal_planned", ["plan_cost(?G,?C)"],
         [A("meal_planned", "?G")], tags=["meal"]),
]
dump("pantry", mod("pantry", ["pantry", "meal"], facts, rules, oracles=["meal_plan"]))

# ---------------------------------------------------------------------------
# shop
# ---------------------------------------------------------------------------
GOODS = ["milk", "bread", "eggs", "rice", "coffee", "apples", "detergent", "pasta",
         "olive_oil", "yogurt", "tofu", "bananas"]
STORES = ["greenmart", "citymarket", "corner", "bulkhouse"]
facts = []
for g in GOODS:
    for s in STORES:
        if R.random() < 0.82:
            facts.append(A("offer", f"{s}_{g}", g, R.randint(3, 22), R.randint(0, 30), s))
facts += [A("coupon", "greenmart", 30, 5), A("coupon", "citymarket", 50, 8),
          A("coupon", "bulkhouse", 25, 3)]
facts += [A("store", s) for s in STORES]
rules = [
    rule("out_of_stock", ["offer(?S,?G,?P,?Q,?St)"],
         [A("unavailable", "?S", "?G")], constraints=["?Q = 0"], tags=["purchase"]),
    rule("basket_ready", ["basket_total(?G,?C)", "budget(?G,?L)"],
         [A("basket_ready", "?G")], constraints=["?C <= ?L"], tags=["purchase"]),
]
dump("shop", mod("shop", ["shop", "purchase"], facts, rules, oracles=["basket"]))

# ---------------------------------------------------------------------------
# transit
# ---------------------------------------------------------------------------
STOPS = ["riverside", "central", "museum", "hospital", "university", "market",
         "stadium", "techpark", "harbour", "airport", "northgate", "oldtown"]
facts = [A("stop", s) for s in STOPS]
LINES = ["L1", "L2", "L3", "L4", "L5", "L6"]
for li in LINES:
    seq = R.sample(STOPS, R.randint(4, 7))
    for a, b in zip(seq, seq[1:]):
        for k in range(3):
            dep = 6 * 60 + k * 90 + R.choice([0, 10, 20, 30])
            arr = dep + R.randint(8, 22)
            facts.append(A("leg", li, a, b, f"{dep//60:02d}:{dep%60:02d}",
                           f"{arr//60:02d}:{arr%60:02d}"))
            facts.append(A("leg", li, b, a, f"{dep//60:02d}:{dep%60:02d}",
                           f"{arr//60:02d}:{arr%60:02d}"))
# make sure a decent route to airport exists
for li, a, b, dep, arr in [("L1", "riverside", "central", "07:00", "07:18"),
                            ("L1", "central", "airport", "07:30", "08:05"),
                            ("L3", "riverside", "harbour", "07:10", "07:35"),
                            ("L3", "harbour", "airport", "07:50", "08:30"),
                            ("L5", "riverside", "airport", "08:40", "09:35")]:
    facts.append(A("leg", li, a, b, dep, arr))
rules = [
    rule("leg_cancelled", ["cancelled_leg(?L,?A,?B,?D,?E)"],
         [A("leg_unavailable", "?L", "?A", "?B", "?D")], tags=["routing"]),
    rule("route_ready", ["route_summary(?G,?A,?X)"],
         [A("route_ready", "?G")], tags=["routing"]),
]
dump("transit", mod("transit", ["transit", "routing"], facts, rules, oracles=["route"]))

# ---------------------------------------------------------------------------
# habits (logistics only, no medical advice)
# ---------------------------------------------------------------------------
facts = [A("med", "vitamin_d", "morning", "08:00", "with_food"),
         A("med", "antacid", "evening", "20:00", "empty_stomach"),
         A("med", "iron", "morning", "09:00", "empty_stomach"),
         A("slot_time", "morning", "08:00"), A("slot_time", "evening", "20:00"),
         A("food_window", "08:00", "10:00"), A("food_window", "18:00", "21:00")]
for p in PEOPLE[:3]:
    for i, d in enumerate(DAYS[:7]):
        if R.random() < 0.7:
            facts.append(A("habit_log", p, "walk", d, 1))
facts += [A("habit", "walk"), A("habit", "stretch"), A("conflict", "iron", "08:00")]
rules = [
    rule("dose_reminder",
         ["med(?M,?S,?T,?F)", "slot_time(?S,?T2)", "not conflict(?M,?T)"],
         [A("reminder", "?M", "?T")], tags=["habits"], stratum=1),
    rule("with_food_check",
         ["med(?M,?S,?T,with_food)", "food_window(?F,?E)"],
         [A("food_ok", "?M", "?F")],
         constraints=["to_min(?T) >= to_min(?F)", "to_min(?T) <= to_min(?E)"],
         tags=["habits"]),
    rule("streak_reported", ["streak(?P,?H,?N)"],
         [A("streak_reported", "?P", "?H")], tags=["habits"]),
]
dump("habits", mod("habits", ["habits", "logistics"], facts, rules,
                   oracles=["habit_streak"]))

# ---------------------------------------------------------------------------
# extra independent shards (for extensibility / activation measurements)
# ---------------------------------------------------------------------------
NOISE_TOPICS = ["astronomy", "botany", "sports", "geography", "music", "literature",
                "chemistry", "meteorology", "linguistics", "culinary", "architecture",
                "maritime", "entomology", "geology", "philately"]
for k, topic in enumerate(NOISE_TOPICS):
    fs, rs = [], []
    for i in range(40):
        fs.append(A(f"{topic}_fact", f"{topic}{i}", R.randint(1, 999), R.choice(["a", "b", "c"])))
    for i in range(6):
        fs.append(A(f"{topic}_link", f"{topic}{i}", f"{topic}{(i+7)%40}"))
    rs.append(rule(f"{topic}_infer",
                   [f"{topic}_fact(?X,?V,?C)", f"{topic}_link(?X,?Y)"],
                   [A(f"{topic}_derived", "?Y", "?V")], tags=[topic]))
    rs.append(rule(f"{topic}_large",
                   [f"{topic}_fact(?X,?V,?C)"],
                   [A(f"{topic}_big", "?X")], constraints=["?V >= 700"],
                   tags=[topic]))
    dump(f"extra_{k:02d}", mod(f"extra_{k:02d}", [topic], fs, rs))

print("generated", len(os.listdir(OUT)), "module files")
