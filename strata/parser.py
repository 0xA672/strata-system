"""
STRATA / parser.py -- deterministic grounded semantic parser.

The language front is a *grammar over capabilities*, not a statistical model.
Templates are typed by the contracts they can discharge; entities, goods,
dates and skills are resolved against the materialised store, so adding
knowledge immediately extends what the system can understand.  A parse returns
a certificate (template id + slot bindings).  When nothing matches, it returns
a structured ParseFailure: the categories it considered, the uncovered span,
and concrete rephrasings -- never a confident guess.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .terms import parse_atom


@dataclass
class Parsed:
    ok: bool
    kind: str = "task"                  # task | meta | update
    template: str = ""
    assert_: list[str] = field(default_factory=list)
    retract: list[str] = field(default_factory=list)
    goal: list[str] = field(default_factory=list)
    query: str = ""
    tags: list[str] = field(default_factory=list)
    meta: str = ""
    argument: str = ""
    certificate: dict = field(default_factory=dict)
    # failure details
    expected: list[str] = field(default_factory=list)
    uncover: list[str] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)

    def as_dict(self):
        return {k: v for k, v in self.__dict__.items() if v or k == "ok"}


@dataclass
class Intent:
    tid: str
    category: str
    regex: re.Pattern
    example: str
    keywords: frozenset[str]
    build: object


def _people(s: str) -> str:
    return ":".join(x.strip().lower() for x in re.split(r"[, ]*(?:and|&)[, ]*|[, ]+", s.strip()) if x.strip())


class Parser:
    def __init__(self, store, registry=None):
        self.store = store
        self.registry = registry
        self.intents: list[Intent] = []
        self._lexicon = None
        self._install()

    def lexicon_facts(self):
        """Ground facts declared anywhere in knowledge (not just materialised).

        This makes the language front grounded in *knowledge*: a newly loaded
        module immediately makes its entities and goods speakable, before any
        shard has been activated.
        """
        if self._lexicon is None:
            out = []
            if self.registry:
                for L in self.registry.lenses.values():
                    if not L.guard and L.kind == "fact":
                        out.extend(L.adds)
            else:
                out = list(self.store.atoms.values())
            self._lexicon = out
        return self._lexicon

    def add(self, tid, category, pattern, example, build, keywords=()):
        self.intents.append(Intent(tid, category, re.compile(pattern, re.I),
                                  example, frozenset(keywords), build))

    # ------------------------------------------------------------------
    def _install(self):
        A = lambda rel, *a: f"{rel}({','.join(str(x) for x in a)})"

        # -- scheduling -------------------------------------------------
        def slot(m):
            dur, who, d0, d1 = m.group(1), _people(m.group(2)), m.group(3), m.group(4)
            return dict(assert_=[A("meeting_request", "req1", dur, d0, d1, who)],
                        goal=[A("slot_found", "req1")],
                        query=A("optimal_slot", "req1", "?D", "?S", "?E"),
                        tags=["calendar", "scheduling"])
        self.add("cal.find_slot", "scheduling",
                 r"find (?:a |the )?(\d+)[ -]?(?:minute|min)?\s*slot (?:for|with) (.+?) "
                 r"(?:between|from) (\d{4}-\d{2}-\d{2}) (?:and|to|through) (\d{4}-\d{2}-\d{2})",
                 "find a 45 minute slot for alice, bob and chen between 2026-12-28 and 2026-12-30",
                 slot, ("find", "slot", "minute", "between"))

        def meeting(m):
            dur, who, d0, d1, n = (m.group(1), _people(m.group(2)), m.group(3),
                                   m.group(4), m.group(5))
            return dict(assert_=[A("meeting_request", "req1", dur, d0, d1, who),
                                A("headcount_need", "req1", n)],
                        goal=[A("meeting_ready", "req1", "?Rm")],
                        query=A("slot_detail", "req1", "?D", "?S", "?E"),
                        tags=["calendar", "scheduling", "directory", "org"])
        self.add("cal.meeting_ready", "scheduling",
                 r"schedule a (\d+)[ -]?(?:minute|min)?\s*meeting (?:for|with) (.+?) "
                 r"(?:between|from) (\d{4}-\d{2}-\d{2}) (?:and|to) (\d{4}-\d{2}-\d{2}) for (\d+) people",
                 "schedule a 45 minute meeting for alice and bob between 2026-12-28 and 2026-12-30 for 4 people",
                 meeting, ("schedule", "meeting", "people"))

        # -- finance ----------------------------------------------------
        def bill(m):
            total, who = m.group(1), _people(m.group(2))
            return dict(assert_=[A("bill", "b1", total, who)],
                        goal=[A("settled", "b1")],
                        query=A("settlement", "b1", "?P", "?A"),
                        tags=["ledger", "finance"])
        self.add("led.split", "finance",
                 r"split (?:a |the )?(?:bill|dinner|check) of (\d+) (?:among|between|with) (.+?)\s*(?:\.|$)",
                 "split a bill of 480 among alice, bob and chen",
                 bill, ("split", "bill", "among"))

        def stats(m):
            d0, d1 = m.group(1), m.group(2)
            return dict(assert_=[A("ledger_window", d0, d1)],
                        goal=[A("balance", "?P", "?A")],
                        query=A("category_total", "?C", "?A"),
                        tags=["ledger", "finance"])
        self.add("led.stats", "finance",
                 r"(?:total spend|spending totals?|ledger totals?) (?:between|from) "
                 r"(\d{4}-\d{2}-\d{2}) (?:and|to) (\d{4}-\d{2}-\d{2})",
                 "total spend between 2026-12-28 and 2027-01-01",
                 stats, ("spend", "ledger", "total", "between"))

        def expense(m):
            total, who, d0, d1, p = m.group(1), _people(m.group(2)), m.group(3), m.group(4), m.group(5)
            return dict(assert_=[A("bill", "b1", total, who), A("ledger_window", d0, d1)],
                        goal=[A("expense_report", "b1", p, "?A")],
                        query=A("expense_report", "b1", p, "?A"),
                        tags=["ledger", "finance"])
        self.add("led.expense_report", "finance",
                 r"expense report: split (\d+) (?:among|with) (.+?) for (\d{4}-\d{2}-\d{2}) "
                 r"to (\d{4}-\d{2}-\d{2}) and balance for (\w+)",
                 "expense report: split 480 among alice and bob for 2026-12-28 to 2027-01-01 and balance for alice",
                 expense, ("expense", "report", "balance", "split"))

        # -- meals ------------------------------------------------------
        def meal(m):
            k, cost, who = m.group(1), m.group(2), m.group(3)
            prot = m.group(4) if m.lastindex >= 4 and m.group(4) else 0
            return dict(assert_=[A("meal_goal", "g1", k, cost, prot, who)],
                        goal=[A("meal_planned", "g1")],
                        query=A("chosen", "g1", "?R"),
                        tags=["pantry", "meal"])
        self.add("meal.plan", "meal",
                 r"plan (\d+) (?:dinners|meals|dishes) (?:under|below|within) (\d+) for (\w+)"
                 r"(?: with at least (\d+)g? protein)?",
                 "plan 3 dinners under 80 for chen with at least 20 protein",
                 meal, ("plan", "dinners", "meals", "under", "protein"))

        # -- shopping ---------------------------------------------------
        self.add("shop.basket", "purchase",
                 r"(?:cheapest basket|best basket|shop):?\s*(.+)",
                 "cheapest basket: 2 milk, 1 bread, 3 eggs; budget 50",
                 self._basket_build, ("cheapest", "basket", "shop", "budget"))

        # -- transit ----------------------------------------------------
        def route(m):
            src, dst, by, mx = m.group(1), m.group(2), m.group(3), m.group(4)
            return dict(assert_=[A("route_request", "g1", src, dst, by, mx)],
                        goal=[A("route_ready", "g1")],
                        query=A("route_leg", "g1", "?I", "?L", "?A", "?B", "?D", "?E"),
                        tags=["transit", "routing"])
        self.add("tr.route", "routing",
                 r"(?:route|fastest route|commute) from (\w+) to (\w+) arriving before "
                 r"(\d{2}:\d{2}) with at most (\d+) transfers?",
                 "route from riverside to airport arriving before 09:30 with at most 1 transfers",
                 route, ("route", "from", "to", "arriving", "transfers"))

        # -- directory --------------------------------------------------
        def oncall(m):
            t, d, s = m.group(1), m.group(2), m.group(3)
            return dict(assert_=[A("required_skill", t, s)],
                        goal=[A("qualified_oncall", t, d, "?P")],
                        query=A("qualified_oncall", t, d, "?P"),
                        tags=["directory", "org"])
        self.add("dir.oncall", "org",
                 r"who is on call for (\w+) on (\d{4}-\d{2}-\d{2}) and knows (\w+)",
                 "who is on call for payments on 2026-12-28 and knows postgres",
                 oncall, ("on", "call", "knows"))

        def org(m):
            t = m.group(1)
            return dict(assert_=[A("org_query", t, "g1")],
                        goal=[A("org_reported", t)],
                        query=A("org_count", t, "?N"),
                        tags=["directory", "org"])
        self.add("dir.org_stats", "org",
                 r"how many (?:employees|people|staff) (?:are )?in (\w+)",
                 "how many employees in payments",
                 org, ("how", "many", "employees", "in"))

        # -- habits -----------------------------------------------------
        def streak(m):
            h, p = m.group(1), m.group(2)
            return dict(assert_=[A("streak_query", p, h, "g1")],
                        goal=[A("streak_reported", p, h)],
                        query=A("streak", p, h, "?N"),
                        tags=["habits", "logistics"])
        self.add("hab.streak", "logistics",
                 r"(?:longest )?(?:streak|run) of (\w+) for (\w+)",
                 "longest streak of walk for alice",
                 streak, ("streak", "run", "for"))

        self.add("hab.reminders", "logistics",
                 r"(?:what |show |list )?reminders(?: for (\w+))?",
                 "show reminders",
                 lambda m: dict(query=A("reminder", "?M", "?T"), tags=["habits", "logistics"]),
                 ("reminders", "show", "list"))

        # -- meta / knowledge updates -----------------------------------
        self.add("meta.prove", "meta", r"(?:prove|explain|why|show proof of|show proof for) (.+)",
                 "prove slot_found(req1)",
                 lambda m: dict(kind="meta", meta="prove", argument=m.group(1).strip()),
                 ("prove", "explain", "why", "proof"))
        self.add("meta.state", "meta", r"(?:show|inspect) (?:state|modules|weave|integrity)",
                 "show state", lambda m: dict(kind="meta", meta="state"),
                 ("show", "state", "modules", "integrity"))
        self.add("meta.learn", "meta", r"learn from (?:the )?(?:last|recent) (?:tasks?|episodes?)",
                 "learn from the last tasks", lambda m: dict(kind="meta", meta="learn"),
                 ("learn", "last", "episodes"))
        self.add("up.assert", "update", r"(?:assert|add fact|remember that|note that) (.+)",
                 "assert allergy(chen,shellfish)",
                 lambda m: dict(kind="update", assert_=[m.group(1).strip()],
                                certificate={"raw": m.group(1).strip()}),
                 ("assert", "add", "fact", "remember", "note"))
        self.add("up.retract", "update", r"(?:retract|forget|remove fact) (.+)",
                 "retract allergy(chen,peanut)",
                 lambda m: dict(kind="update", retract=[m.group(1).strip()]),
                 ("retract", "forget", "remove"))
        # bare atom query: `?` prefixed or `rel(...)` / `rel(...)?`
        self.add("q.atom", "query", r"^\??\s*([a-z_][a-z0-9_]*\(.*\))\??$",
                 "optimal_slot(req1,?D,?S,?E)",
                 lambda m: dict(kind="query", query=m.group(1).strip()), ("(", ")"))

    # ------------------------------------------------------------------
    def _basket_build(self, m):
        """Grounded quantity extraction: goods lexicon comes from the store."""
        body = m.group(1).strip()
        budget = None
        mb = re.search(r"budget\s+(\d+(?:\.\d+)?)", body, re.I)
        if mb:
            budget = mb.group(1)
            body = body[:mb.start()] + " " + body[mb.end():]
        goods = sorted({str(a.args[1].value) for a in self.lexicon_facts()
                        if a.rel == "offer"})
        found = []
        for g in goods:
            for mm in re.finditer(r"(?:(\d+)\s+)?\b" + re.escape(g) + r"\b", body, re.I):
                found.append((mm.start(), g, int(mm.group(1) or 1)))
        found.sort()
        if not found:
            return None
        G = "g1"
        asserts = [f"shopping_list({G},{g},{q})" for _, g, q in found]
        if budget:
            asserts.append(f"budget({G},{budget})")
        return dict(assert_=asserts, goal=[f"basket_ready({G})"],
                    query=f"basket_line({G},?I,?S,?P)",
                    tags=["shop", "purchase"],
                    certificate={"grounded_goods": [g for _, g, _ in found],
                                 "budget": budget})

    # ------------------------------------------------------------------
    def parse(self, text: str) -> Parsed:
        text = " ".join(str(text).strip().split())
        for it in self.intents:
            m = it.regex.search(text)
            if not m:
                continue
            r = it.build(m)
            if r is None:
                return self._fail(text, it, "template matched but slots could not be grounded")
            cert = {"template": it.tid, "category": it.category,
                    "groups": [m.group(i) for i in range(1, (m.lastindex or 0) + 1)]}
            cert.update(r.pop("certificate", {}))
            return Parsed(ok=True, template=it.tid, certificate=cert, **r)
        return self._fail(text, None, "no template matched")

    def _fail(self, text, near: Intent | None, reason: str) -> Parsed:
        toks = re.findall(r"[a-z0-9_]+", text.lower())
        lex = set()
        for it in self.intents:
            lex |= it.keywords | set(re.findall(r"[a-z]{3,}", it.example))
        scored = []
        for it in self.intents:
            overlap = len(set(toks) & (it.keywords | set(re.findall(r"[a-z]{3,}", it.example))))
            if overlap:
                scored.append((overlap, it))
        scored.sort(key=lambda x: (-x[0], x[1].tid))
        cats = []
        for _, it in scored:
            if it.category not in cats:
                cats.append(it.category)
        sugg = [it.example for _, it in scored[:3]]
        return Parsed(ok=False, expected=cats[:5],
                      uncover=[t for t in toks if t not in lex][:12],
                      suggestions=sugg or [self.intents[0].example],
                      certificate={"reason": reason,
                                   "considered": len(self.intents),
                                   "near_template": near.tid if near else None})
