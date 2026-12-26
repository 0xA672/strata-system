"""
STRATA / parser.py -- deterministic, *grounded* semantic parser (v1.1).

The language front is still a grammar over capabilities, not a statistical
model: every accepted request is rewritten into exact atoms by a declared
template, and nothing is ever guessed.  v1.1 adds a pure, auditable
normalisation layer (dates, durations, clock times, polite wrappers and a
small synonym table), wider templates, capability discovery, ranked
rephrasing suggestions and explicit follow-up resolution.

  normalise(raw) -> (canonical text, rewrite notes)
  parse(text)    -> Parsed, with the rewrite notes in the parse certificate

Notes are recorded so a user can always see *why* "can you find 45 mins ..."
became "find 45 minute ...".  No rewrite introduces a fact, an entity or a
value that the caller did not supply.
"""
from __future__ import annotations

import datetime as _dt
import difflib
import re
import unicodedata
from dataclasses import dataclass, field

from .terms import parse_atom

# ---------------------------------------------------------------------------
# normalisation: pure, deterministic, syntax-only
# ---------------------------------------------------------------------------

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_WEEKDAYS = {d: i for i, d in enumerate(
    ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"])}
_MONTH_RE = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"


def _iso(d: _dt.date) -> str:
    return d.isoformat()


def normalize(text: str, today: _dt.date | None = None) -> tuple[str, list[str]]:
    """Canonicalise a request.  Returns (text, ordered rewrite notes)."""
    notes: list[str] = []
    today = today or _dt.date.today()
    t = unicodedata.normalize("NFKC", str(text)).strip()
    t = re.sub(r"\s+", " ", t)
    t = t.replace("‘", "'").replace("’", "'").replace("“", '"').replace("”", '"')
    t = t.replace("–", "-").replace("—", "-")

    def sub(pattern, repl, label, flags=re.I):
        nonlocal t
        new, n = re.subn(pattern, repl, t, flags=flags)
        if n and new != t:
            notes.append(f"{label} x{n}")
            t = new

    # Parenthesised text is exact symbolic syntax: never rewrite it.
    atomish = "(" in t
    sub(r"^(?:hey|hi|hello|ok|okay|strata|please|pls|could you|can you|would you|"
        r"will you|do me a favour|do me a favor|i (?:want|need|would like) (?:you )?to|"
        r"help me (?:to )?|let's|lets)\s+", "", "polite opener")
    sub(r"^(?:please|pls)\s+", "", "polite opener")
    sub(r"\s*(?:please|pls|thanks|thank you|thx|cheers)\s*[.!?]*\s*$", "", "polite tail")
    sub(r"[?!.]+$", "", "trailing punctuation")
    t = t.strip()

    if atomish:
        return t, notes                     # exact atom payloads are preserved

    t = t.lower()
    sub(r"\bwho's\b", "who is", "contraction")
    sub(r"\bwhat's\b", "what is", "contraction")
    sub(r"\bthat's\b", "that is", "contraction")

    # -- durations -> "<integer> minute" -----------------------------------
    def _hours(m):
        v = int(float(m.group(1)) * 60)
        return f"{v} minute"

    sub(r"\b(\d+(?:\.\d+)?)\s*[- ]?\s*(?:hours?|hrs?|hr|h)\b", _hours, "hours to minutes")
    sub(r"\bhalf an hour\b|\bhalf hour\b", "30 minute", "half hour")
    sub(r"\ban hour\b|\bone hour\b", "60 minute", "one hour")
    sub(r"\ba quarter of an hour\b", "15 minute", "quarter hour")
    sub(r"\b(\d+)\s*[- ]?\s*(?:minutes?|mins?|min|m)\b", r"\1 minute", "duration unit")

    # -- clock times -> HH:MM ----------------------------------------------
    def _clock(m):
        hh, mm, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3).lower()
        if ap == "pm" and hh < 12:
            hh += 12
        if ap == "am" and hh == 12:
            hh = 0
        return f"{hh:02d}:{mm:02d}"

    sub(r"\b(\d{1,2}):(\d{2})\s*(am|pm)\b", _clock, "12h clock")
    sub(r"\b(\d{1,2})\s*(am|pm)\b", _clock, "12h clock")
    sub(r"\b(\d{1,2}):(\d{2})(?!\d)", lambda m: f"{int(m.group(1)):02d}:{m.group(2)}",
        "clock padding")

    # -- dates -> ISO -------------------------------------------------------
    def _month(m, order):
        mo = _MONTHS[m.group(order[0])[:3]]
        dd, yy = int(m.group(order[1])), int(m.group(order[2]))
        try:
            return _iso(_dt.date(yy, mo, dd))
        except ValueError:
            return m.group(0)

    t0 = t
    t = re.sub(r"\b(" + _MONTH_RE + r")[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b",
               lambda m: _month(m, (1, 2, 3)), t, flags=re.I)
    t = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + _MONTH_RE + r")[a-z]*\.?,?\s+(\d{4})\b",
               lambda m: _month(m, (2, 1, 3)), t, flags=re.I)
    t = re.sub(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b",
               lambda m: _month((None, m.group(1), m.group(2), m.group(3)), (1, 2, 3)), t)
    if t != t0:
        notes.append("calendar date to ISO")
    rel = {"today": 0, "tomorrow": 1, "yesterday": -1, "day after tomorrow": 2}

    def _relative(m):
        key = m.group(1).lower()
        if key in rel:
            return _iso(today + _dt.timedelta(days=rel[key]))
        wd = _WEEKDAYS[key.split()[-1]]
        delta = (wd - today.weekday()) % 7 or 7
        if key.startswith("next"):
            delta = (wd - today.weekday()) % 7 or 7
        return _iso(today + _dt.timedelta(days=delta))

    sub(r"\b(today|tomorrow|yesterday|day after tomorrow|next (?:monday|tuesday|wednesday|"
        r"thursday|friday|saturday|sunday))\b", _relative, "relative date")

    # -- conservative phrase canonicalisation ------------------------------
    sub(r"\bhow much (?:did|have|do) (?:we|i|you) (?:spend|spent)\b", "total spend", "phrase")
    sub(r"\bwhat (?:is|are) (?:the |our )?(?:total )?(?:spending|spend|expenses)\b",
        "total spend", "phrase")
    sub(r"\b(?:spending totals?|expenses? totals?|ledger totals?|total spending|spend totals?)\b",
        "total spend", "phrase")
    sub(r"\bwho is oncall\b|\bwho's oncall\b", "who is on call", "phrase")
    sub(r"\bwhat is the longest streak of\b|\bwhat's the longest streak of\b",
        "longest streak of", "phrase")
    sub(r"\b(?:fastest route|best route|quickest route)\b", "route", "phrase")
    sub(r"\bi (?:need|want|would like)\s+(?=a|an|the|\d)", "find ", "phrase")
    sub(r"\b(?:find me|book me|get me)\b", "find", "phrase")
    sub(r"\b(?:time slot|time window|free slot|opening|gap)\b", "slot", "phrase")
    sub(r"\b(?:the )?(?:check|tab|dinner bill|invoice)\b", "bill", "phrase")
    sub(r"\b(?:divide|share out)\b", "split", "phrase")
    sub(r"\b(?:at the latest|no later than|arrive before|arriving by)\b",
        "arriving before", "phrase")
    sub(r"\b(?:maximum|max|no more than|up to)\s+(\d+)\s+transfers?\b",
        r"at most \1 transfers", "phrase")

    t = " ".join(t.split())
    return t, notes


def normalize_text(text: str, today: _dt.date | None = None) -> str:
    return normalize(text, today)[0]


# ---------------------------------------------------------------------------
# parse result
# ---------------------------------------------------------------------------

@dataclass
class Parsed:
    ok: bool
    kind: str = "task"                  # task | meta | update | query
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
    description: str = ""


class _Groups:
    """Match shim used when re-applying a template to a follow-up."""
    def __init__(self, groups):
        self._g = tuple(groups)
        self.lastindex = len(self._g)

    def group(self, i=0):
        if i == 0:
            return ""
        return self._g[i - 1] if i <= len(self._g) else None


def _people(s: str) -> str:
    return ":".join(x.strip().lower() for x in re.split(r"[, ]*(?:and|&)[, ]*|[, ]+", s.strip()) if x.strip())


# Templates that can be re-run with a new subject, and which group it is.
SUBJECT_GROUP: dict[str, tuple[int, str]] = {
    "cal.find_slot": (2, "people"),
    "cal.meeting_ready": (2, "people"),
    "led.split": (2, "people"),
    "led.expense_report": (2, "people"),
    "meal.plan": (3, "word"),
    "dir.oncall": (1, "word"),
    "dir.org_stats": (1, "word"),
    "hab.streak": (2, "word"),
    "hab.reminders": (1, "word"),
}

_DESCRIPTIONS = {
    "cal.find_slot": "Find the earliest common free slot for a group in a date range.",
    "cal.meeting_ready": "Find a slot plus a room that seats the requested headcount.",
    "led.split": "Split a bill into exact rational shares among people.",
    "led.stats": "Aggregate ledger entries by category over a date window.",
    "led.expense_report": "Compose bill splitting with ledger stats into one proof chain.",
    "meal.plan": "Choose dinners under a budget (optional protein floor) for a person.",
    "shop.basket": "Choose the cheapest offers for a basket within a budget.",
    "tr.route": "Find a route arriving before a deadline with bounded transfers.",
    "dir.oncall": "Find qualified on-call staff for a team, day and skill.",
    "dir.org_stats": "Count employees in a team.",
    "hab.streak": "Longest consecutive run of a habit for a person.",
    "hab.reminders": "List dose reminders derivable from the current knowledge.",
    "meta.prove": "Show the re-executable proof tree for a pattern.",
    "meta.state": "Inspect the materialised state, modules and root.",
    "meta.learn": "Induce generalised lenses and macros from recent episodes.",
    "meta.help": "List capabilities, examples and supported phrasings.",
    "meta.examples": "Show one working example per capability.",
    "meta.about": "Version and architecture summary.",
    "up.assert": "Add an exact ground fact to the knowledge base.",
    "up.retract": "Retract a fact and cascade truth maintenance.",
    "q.atom": "Query a materialised atom pattern with ? variables.",
}


class Parser:
    def __init__(self, store, registry=None, today: _dt.date | None = None):
        self.store = store
        self.registry = registry
        self.today = today
        self.intents: list[Intent] = []
        self._lexicon = None
        self._install()

    def lexicon_facts(self):
        """Ground facts declared anywhere in knowledge (not just materialised)."""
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

    def add(self, tid, category, pattern, example, build, keywords=(), description=""):
        self.intents.append(Intent(tid, category, re.compile(pattern, re.I),
                                  example, frozenset(keywords), build,
                                  description or _DESCRIPTIONS.get(tid, "")))

    # ------------------------------------------------------------------
    def _install(self):
        A = lambda rel, *a: f"{rel}({','.join(str(x) for x in a)})"
        D = r"(\d{4}-\d{2}-\d{2})"
        P = r"(.+?)"

        # -- scheduling -------------------------------------------------
        def slot(m):
            dur, who, d0, d1 = m.group(1), _people(m.group(2)), m.group(3), m.group(4)
            return dict(assert_=[A("meeting_request", "req1", dur, d0, d1, who)],
                        goal=[A("slot_found", "req1")],
                        query=A("optimal_slot", "req1", "?D", "?S", "?E"),
                        tags=["calendar", "scheduling"])
        self.add("cal.find_slot", "scheduling",
                 r"^(?:find|locate|get|book|look for|suggest|need|want)\s+(?:me\s+)?"
                 r"(?:a|an|the)?\s*(\d+)\s*minute\s*(?:slot|time|window|block)?\s*"
                 r"(?:for|with|between)\s+" + P + r"\s+"
                 r"(?:between|from|in|during|on)\s+" + D + r"\s+(?:and|to|through|until|till|-)\s+" + D,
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
                 r"^(?:schedule|arrange|book|set up|organize|organise)\s+(?:a|an|the)?\s*"
                 r"(\d+)\s*minute\s*(?:meeting|call|session)?\s*(?:for|with)\s+" + P + r"\s+"
                 r"(?:between|from|in)\s+" + D + r"\s+(?:and|to|through)\s+" + D +
                 r"\s+(?:for|with)\s+(\d+)\s*(?:people|persons|attendees|participants|seats)?",
                 "schedule a 45 minute meeting for alice and bob between 2026-12-28 and 2026-12-30 for 4 people",
                 meeting, ("schedule", "meeting", "people"))

        # -- finance ----------------------------------------------------
        def bill(m):
            total, who = m.group(1), _people(m.group(2))
            return dict(assert_=[A("bill", "b1", total, who)],
                        goal=[A("settled", "b1")],
                        query=A("settlement", "b1", "?P", "?A"),
                        tags=["ledger", "finance"])
        def expense(m):
            total, who, d0, d1, p = m.group(1), _people(m.group(2)), m.group(3), m.group(4), m.group(5)
            return dict(assert_=[A("bill", "b1", total, who), A("ledger_window", d0, d1)],
                        goal=[A("expense_report", "b1", p, "?A")],
                        query=A("expense_report", "b1", p, "?A"),
                        tags=["ledger", "finance"])
        self.add("led.expense_report", "finance",
                 r"^expense report:?\s*(?:split|divide)\s+(\d+)\s+(?:among|with|between)\s+" + P +
                 r"\s+for\s+" + D + r"\s+to\s+" + D + r"\s+and\s+(?:balance|settle|report)\s+for\s+(\w+)",
                 "expense report: split 480 among alice and bob for 2026-12-28 to 2027-01-01 and balance for alice",
                 expense, ("expense", "report", "balance", "split"))

        self.add("led.split", "finance",
                 r"^(?:split|divide|share)\s+(?:a|an|the)?\s*"
                 r"(?:bill|dinner|check|amount|total|expense|cost)?\s*"
                 r"(?:of|for|worth|totalling|totaling)?\s*(\d+)\s+"
                 r"(?:among|between|with|across|for)\s+(.+)",
                 "split a bill of 480 among alice, bob and chen",
                 bill, ("split", "bill", "among"))

        def stats(m):
            d0, d1 = m.group(1), m.group(2)
            return dict(assert_=[A("ledger_window", d0, d1)],
                        goal=[A("balance", "?P", "?A")],
                        query=A("category_total", "?C", "?A"),
                        tags=["ledger", "finance"])
        self.add("led.stats", "finance",
                 r"^(?:total spend|spending totals?|ledger totals?|spend totals?|"
                 r"show (?:the )?(?:spend|spending|expenses))\s*"
                 r"(?:between|from|in|over)\s+" + D + r"\s+(?:and|to|through|until)\s+" + D,
                 "total spend between 2026-12-28 and 2027-01-01",
                 stats, ("spend", "ledger", "total", "between"))

        # -- meals ------------------------------------------------------
        def meal(m):
            k, cost, who = m.group(1), m.group(2), m.group(3)
            prot = m.group(4) if m.lastindex >= 4 and m.group(4) else 0
            return dict(assert_=[A("meal_goal", "g1", k, cost, prot, who)],
                        goal=[A("meal_planned", "g1")],
                        query=A("chosen", "g1", "?R"),
                        tags=["pantry", "meal"])
        self.add("meal.plan", "meal",
                 r"^(?:plan|suggest|pick|choose)\s+(\d+)\s+(?:dinners?|meals?|dishes|recipes?)\s+"
                 r"(?:under|below|within|less than|cheaper than|up to)\s+(\d+)\s+for\s+(\w+)"
                 r"(?:\s+with\s+(?:at least|min(?:imum)?)\s+(\d+)g?\s*protein)?",
                 "plan 3 dinners under 80 for chen with at least 20 protein",
                 meal, ("plan", "dinners", "meals", "under", "protein"))

        # -- shopping ---------------------------------------------------
        self.add("shop.basket", "purchase",
                 r"^(?:cheapest basket|best basket|shop|basket|buy):?\s*(.+)",
                 "cheapest basket: 2 milk, 1 bread, 3 eggs; budget 50",
                 self._basket_build, ("cheapest", "basket", "shop", "budget"),
                 _DESCRIPTIONS["shop.basket"])

        # -- transit ----------------------------------------------------
        def route(m):
            src, dst, by, mx = m.group(1), m.group(2), m.group(3), m.group(4)
            return dict(assert_=[A("route_request", "g1", src, dst, by, mx)],
                        goal=[A("route_ready", "g1")],
                        query=A("route_leg", "g1", "?I", "?L", "?A", "?B", "?D", "?E"),
                        tags=["transit", "routing"])
        self.add("tr.route", "routing",
                 r"^(?:route|commute|travel|get(?: me)?|how (?:do|can) i get)\s+from\s+(\w+)\s+to\s+(\w+)\s+"
                 r"(?:arriving\s+)?(?:before|by|no later than|at latest)\s+(\d{2}:\d{2})\s+"
                 r"(?:with\s+)?(?:at most\s+|no more than\s+|up to\s+)?(\d+)\s+transfers?",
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
                 r"^(?:who is|who was|find|show|which (?:person|employee) is)\s+(?:on call|oncall)"
                 r"\s+for\s+(\w+)\s+(?:on|for)\s+" + D +
                 r"\s+(?:and\s+)?(?:knows|knowing|with|has|having|skilled in)\s+(\w+)",
                 "who is on call for payments on 2026-12-28 and knows postgres",
                 oncall, ("on", "call", "knows"))

        def org(m):
            t = m.group(1)
            return dict(assert_=[A("org_query", t, "g1")],
                        goal=[A("org_reported", t)],
                        query=A("org_count", t, "?N"),
                        tags=["directory", "org"])
        self.add("dir.org_stats", "org",
                 r"^(?:how many|count|number of|size of)\s+(?:the\s+)?"
                 r"(?:employees|people|staff|members|engineers|team)?\s*"
                 r"(?:(?:are|work|is)\s+)?(?:in|of|for|on)\s+(?:the\s+)?(\w+)",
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
                 r"^(?:longest\s+)?(?:streak|run)\s+of\s+(\w+)\s+for\s+(\w+)$|"
                 r"^how many days in a row did\s+(\w+)\s+(?:do\s+)?(\w+)",
                 "longest streak of walk for alice",
                 lambda m: streak(_Groups([m.group(3) or m.group(1), m.group(4) or m.group(2)]))
                 if m.group(3) else streak(m),
                 ("streak", "run", "for"))

        self.add("hab.reminders", "logistics",
                 r"^(?:what\s+|show\s+|list\s+|get\s+)?reminders(?:\s+for\s+(\w+))?$",
                 "show reminders",
                 lambda m: dict(query=A("reminder", "?M", "?T"), tags=["habits", "logistics"]),
                 ("reminders", "show", "list"))

        # -- meta / help / knowledge updates -----------------------------
        self.add("meta.prove", "meta", r"^(?:prove|explain|why|show proof of|show proof for)\s+(.+)$",
                 "prove slot_found(req1)",
                 lambda m: dict(kind="meta", meta="prove", argument=m.group(1).strip()),
                 ("prove", "explain", "why", "proof"))
        self.add("meta.state", "meta", r"^(?:show|inspect|display)\s+(?:state|modules|weave|integrity|status)$",
                 "show state", lambda m: dict(kind="meta", meta="state"),
                 ("show", "state", "modules", "integrity"))
        self.add("meta.learn", "meta", r"^learn from (?:the )?(?:last|recent|previous) (?:tasks?|episodes?)$",
                 "learn from the last tasks", lambda m: dict(kind="meta", meta="learn"),
                 ("learn", "last", "episodes"))
        self.add("meta.help", "meta",
                 r"^(?:help|usage|\?|what can you do|capabilities|what are your capabilities|"
                 r"show (?:me )?(?:the )?capabilities|list capabilities|commands|"
                 r"how do i use (?:this|you|strata)|what do you support)$",
                 "help", lambda m: dict(kind="meta", meta="help"),
                 ("help", "capabilities", "what", "do", "commands"))
        self.add("meta.examples", "meta",
                 r"^(?:show|give|list|see)\s+(?:me\s+)?(?:some\s+)?(?:examples?|sample requests?|sample prompts?)$",
                 "show examples", lambda m: dict(kind="meta", meta="examples"),
                 ("examples", "sample", "show"))
        self.add("meta.about", "meta", r"^(?:version|about|who are you|what are you)$",
                 "about", lambda m: dict(kind="meta", meta="about"),
                 ("version", "about", "who"))
        self.add("up.assert", "update", r"^(?:assert|add fact|remember that|note that|add)\s+(.+)$",
                 "assert allergy(chen,shellfish)",
                 lambda m: dict(kind="update", assert_=[m.group(1).strip()],
                                certificate={"raw": m.group(1).strip()}),
                 ("assert", "add", "fact", "remember", "note"))
        self.add("up.retract", "update", r"^(?:retract|forget|remove fact|delete fact)\s+(.+)$",
                 "retract allergy(chen,peanut)",
                 lambda m: dict(kind="update", retract=[m.group(1).strip()]),
                 ("retract", "forget", "remove"))
        # bare atom query: `?` prefixed or `rel(...)` / `rel(...)?`
        self.add("q.atom", "query", r"^\??\s*([a-z_][a-z0-9_]*\(.*\))\??$",
                 "optimal_slot(req1,?D,?S,?E)",
                 lambda m: dict(kind="query", query=m.group(1).strip()), ("(", ")"))

    # ------------------------------------------------------------------
    def _basket_build(self, m):
        """Grounded quantity extraction: goods lexicon comes from knowledge."""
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
        raw = " ".join(str(text).strip().split())
        text, notes = normalize(raw, self.today)
        for it in self.intents:
            m = it.regex.search(text)
            if not m:
                continue
            r = it.build(m)
            if r is None:
                return self._fail(raw, text, notes, it, "template matched but slots could not be grounded")
            cert = {"template": it.tid, "category": it.category,
                    "groups": [m.group(i) for i in range(1, (m.lastindex or 0) + 1)],
                    "normalized": text, "rewrites": notes}
            cert.update(r.pop("certificate", {}))
            return Parsed(ok=True, template=it.tid, certificate=cert, **r)
        return self._fail(raw, text, notes, None, "no template matched")

    # ------------------------------------------------------------------
    def capabilities(self, include_meta: bool = True) -> list[dict]:
        """One authoritative catalog for CLI, API, REPL and the web console."""
        out = []
        for it in self.intents:
            if not include_meta and it.category == "meta":
                continue
            out.append({"id": it.tid, "category": it.category,
                        "description": it.description, "example": it.example,
                        "keywords": sorted(it.keywords)})
        return out

    def help_text(self, category: str | None = None) -> str:
        caps = [c for c in self.capabilities() if category is None or c["category"] == category]
        lines = ["STRATA capabilities (deterministic, exact, proof-carrying):", ""]
        cat = None
        for c in caps:
            if c["category"] != cat:
                cat = c["category"]
                lines.append(f"[{cat}]")
            lines.append(f"  {c['id']:<20} {c['description']}")
            lines.append(f"    e.g. {c['example']}")
        lines += ["", "Other commands: help, show examples, show state, prove <pattern>, "
                  "learn from the last tasks, assert <atom>, retract <atom>, about."]
        lines += ["Use 'strata repl' for an interactive session; /v1/strata/capabilities for JSON."]
        return "\n".join(lines)

    # ------------------------------------------------------------------
    def followup(self, text: str, last: Parsed | None) -> Parsed | None:
        """Deterministic anaphora: 'same for erin' re-runs the previous template
        with one explicitly supplied slot changed.  Never invents a value."""
        if last is None or not last.ok or last.kind != "task":
            return None
        spec = SUBJECT_GROUP.get(last.template)
        if spec is None:
            return None
        idx, kind = spec
        groups = list(last.certificate.get("groups", []))
        if len(groups) < idx or any(g is None for g in groups[:idx]):
            return None
        t, notes = normalize(text, self.today)
        m = re.fullmatch(r"(?:and\s+|also\s+|now\s+)?"
                         r"(?:same|again|repeat|do it|rerun)?\s*"
                         r"(?:but\s+)?(?:for|with|about|on|to)\s+(.+)", t, re.I)
        if not m:
            return None
        value = m.group(1).strip().rstrip("?!. ")
        if not value or not re.fullmatch(r"[\w, &:-]+", value):
            return None
        groups[idx - 1] = _people(value) if kind == "people" else value.lower().split()[0]
        it = next((x for x in self.intents if x.tid == last.template), None)
        if it is None:
            return None
        r = it.build(_Groups(groups))
        if r is None:
            return None
        cert = {"template": it.tid, "category": it.category, "groups": groups,
                "normalized": t, "rewrites": notes,
                "followup_of": last.template, "rebound_group": idx}
        cert.update(r.pop("certificate", {}))
        return Parsed(ok=True, template=it.tid, certificate=cert, **r)

    # ------------------------------------------------------------------
    def _fail(self, raw, text, notes, near: Intent | None, reason: str) -> Parsed:
        toks = re.findall(r"[a-z0-9_]+", text.lower())
        lex = set()
        for it in self.intents:
            lex |= it.keywords | set(re.findall(r"[a-z]{3,}", it.example))
        scored = []
        for it in self.intents:
            bag = it.keywords | set(re.findall(r"[a-z]{3,}", it.example))
            overlap = len(set(toks) & bag)
            sim = difflib.SequenceMatcher(None, text.lower(), it.example.lower()).ratio()
            scored.append((overlap + 2.0 * sim, it))
        scored.sort(key=lambda x: (-x[0], x[1].tid))
        cats = []
        for _, it in scored:
            if it.category not in cats:
                cats.append(it.category)
        sugg = []
        for _, it in scored:
            if it.example not in sugg:
                sugg.append(it.example)
            if len(sugg) >= 3:
                break
        return Parsed(ok=False, expected=[c for c in cats if c != "meta"][:5],
                      uncover=[t for t in toks if t not in lex][:12],
                      suggestions=sugg or [self.intents[0].example],
                      certificate={"reason": reason, "considered": len(self.intents),
                                   "near_template": near.tid if near else None,
                                   "normalized": text, "rewrites": notes,
                                   "help": "type 'help' or ask 'what can you do?'"})
