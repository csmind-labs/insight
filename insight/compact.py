"""The short prompt and the short plan that the fine-tuned planner reads and writes.

A 4 GB card holds about 400 tokens per example, so the full planner prompt does
not fit. The model writes one small object, and ``expand`` turns it into the
same ``Plan`` the service already validates.
"""
import json
import re
from datetime import date, timedelta
from difflib import SequenceMatcher

from insight import semantic
from insight.planner import FOLLOW_UP, METRIC_WORDS, Plan, PlanError, breakdown, mentions, period, strangers
from insight.semantic import MetricQuery, add_months

SYSTEM = "Turn the retail question into one JSON plan. Do not answer it."
MATCHED = 6         # products listed in the prompt; every other list is short enough to give whole
FULL = 24
DRILLS = ("region", "category", "product", "store")


def words(text):
    return {w.removesuffix("s") for w in re.findall(r"[a-z0-9]{3,}", text.lower())}


def listed(values, text):
    if len(values) <= FULL and sum(map(len, values)) < 260:
        return values
    asked = words(text)
    scored = sorted(((len(asked & words(v)), v) for v in values), key=lambda s: (-s[0], len(words(s[1]))))
    return [v for score, v in scored[:MATCHED] if score]


def closest(text, options):
    """The products the question fits best, when the catalogue is too long for the model to have seen it whole."""
    asked = {w for w in words(text)}
    scored = [(len(asked & words(o)), len(asked & words(o)) / max(1, len(words(o))), o) for o in options]
    best = max(s[:2] for s in scored)
    return [o for *score, o in scored if tuple(score) == best and best[0]]


def calendar(last):
    """The dates that relative phrases mean, worked out in code because small models are poor at it."""
    quarter = date(last.year, (last.month - 1) // 3 * 3 + 1, 1)
    spans = {"this month": (last.replace(day=1), last), "this quarter": (quarter, last), "last quarter": (add_months(quarter, -3), quarter - timedelta(days=1))}
    return "; ".join(f"{name} {a} to {b}" for name, (a, b) in spans.items())


def prompt(question, known, previous=None):
    text = question + " " + json.dumps(previous or "")
    lines = [f"{name}: {', '.join(found)}" for name, values in known["values"].items() if (found := listed(values, text))]
    lines += [f"data: {known['first']} to {known['last']}", calendar(known["last"])]
    if previous:
        lines.append("previous: " + dump(previous))
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "\n".join([*lines, f"question: {question}"])}]


def dump(plan):
    return json.dumps(plan, separators=(",", ":"), ensure_ascii=False)


def shorten(query):
    """A MetricQuery, as stored in the conversation, in the short form."""
    query = MetricQuery.model_validate(query)
    short = {"metrics": query.metrics, "by": query.dimensions, "where": query.filters, "from": query.start.isoformat(), "to": query.end.isoformat()}
    return {k: v for k, v in short.items() if v} | ({"compare": query.compare} if query.compare != "none" else {})


def read(text):
    try:
        return json.loads(text[text.index("{"):text.rindex("}") + 1])
    except ValueError as exc:
        raise PlanError("The reply was not one JSON object") from exc


# --- checking the plan against the question ------------------------------

FAMILIES = ({"region", "store"}, {"category", "supplier", "product"})
NUMBERS = {w: n for n, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
RECENT = rf"\b(?:last|past|previous) (\d{{1,2}}|{'|'.join(NUMBERS)}) months\b"
# Everyday words for the few values people rarely name exactly.
MEANT = {"Online": "online|web|internet|app|site|digital", "Store": "store|shop|counter|person|physical", "Consumer": "consumer|shopper|regular|ordinary|everyday|retail",
         "Trade": "trade|business|wholesale|account", "Member": "member|loyal", "Changed mind": "mind", "Faulty": "fault|broke|defect|damag", "Wrong size": "size|sizing|fit", "Not as described": "describ|expected|mislead"}


def plain(question):
    return " ".join(question.lower().replace("?", " ").replace(",", " ").split())


def follows(question, known):
    """True when the question only makes sense with the turn before it."""
    text = plain(question)
    if re.match(FOLLOW_UP + r"|^(ok|okay|then|do |show (me )?(that|it))\b", text) or len(text.split()) <= 9 and re.search(r"\b(it|that|them|those|these|instead|same)\b", text):
        return True
    return not any(re.search(p, text) for _, p in METRIC_WORDS) and bool(mentions(text, known) or breakdown(text) or period(text, known)[2])


def alike(a, b):
    return a == b or len(a) > 3 and (b.startswith(a) or len(b) > 3 and SequenceMatcher(None, a, b).ratio() >= .75)


def said(value, text):
    """True when the question holds something like this value, allowing for typing slips and everyday words."""
    if value in MEANT and re.search(rf"\b({MEANT[value]})", text):
        return True
    asked = re.findall(r"[a-z0-9]+", text)
    return any(alike(word, other) for word in re.findall(r"[a-z0-9]{3,}", value.lower()) for other in asked)


def filed(where, known):
    """Filters under the right heading: the model sometimes calls a supplier a category."""
    if not isinstance(where, dict) or not all(isinstance(v, list) for v in where.values()):
        raise PlanError("The filters are not lists of names")
    result = {}
    for name, values in where.items():
        for value in map(str, values):
            homes = [n for n, options in known["values"].items() if value.lower() in (o.lower() for o in options)]
            home = name if name in homes or len(homes) != 1 else homes[0]
            result.setdefault(home, []).append(next((o for o in known["values"].get(home, ()) if o.lower() == value.lower()), value))
    return result


def settle(short, question, known, previous=None, vocabulary=frozenset()):
    """The plan with names and dates made to agree with the question.

    A small model sometimes leaves out a name, which turns "Voltaic in the West"
    into a correct-looking answer about all of West. Names can be found by code,
    so they are put back here. A disagreement code cannot settle raises PlanError.
    """
    if not isinstance(short, dict):
        raise PlanError("The reply was not one JSON object")
    text = plain(question)
    if short.get("outside"):
        if not all(word in text for word in re.findall(r"[a-z0-9]+", str(short["outside"]).lower())):
            raise PlanError("The plan names a company the question does not")
        return short
    if vocabulary and not question.isupper():
        names = [n for n in strangers(question, vocabulary) if not any(alike(n.lower(), w) or alike(w, n.lower()) for w in vocabulary)]
        if names:
            return {"outside": names[0]}
    if short.get("documents"):
        return short
    short = {**short, "where": filed(short.get("where") or {}, known)}
    where, by = short["where"], short.get("by") or []
    try:
        sources = MetricQuery(metrics=short["metrics"], start=short["from"], end=short["to"]).sources()
    except (KeyError, ValueError) as exc:
        raise PlanError(f"Unusable plan: {str(exc)[:200]}") from exc
    allowed = set.intersection(*(set(semantic.DIMENSIONS[s]) for s in sources))
    named, before = mentions(text, known), (previous or {}).get("where", {})
    if len(known["values"].get("product", ())) > FULL and "product" not in named and "product" in where:
        for value in where["product"]:
            if value in before.get("product", ()):
                continue
            found = closest(text, known["values"]["product"])
            if len(found) > 1:
                return {"clarification": f"Which product do you mean: {', '.join(found[:4])}?"}
            if not found:
                raise PlanError("The question names no product")
            where["product"] = [found[0] if v == value else v for v in where["product"]]
    for name, values in named.items():
        if name not in allowed:
            label = semantic.metric(short["metrics"][0]).label
            return {"clarification": f"{label} is not recorded by {name}, so I can't show it for {' and '.join(values)}. It is available by {', '.join(d for d in semantic.DIMENSIONS[sources[-1]] if d in allowed)}."}
        if name in where and set(where[name]) - set(values) - set(before.get(name, ())) and not all(said(v, text) for v in where[name]):
            raise PlanError(f"The plan and the question name a different {name}")
        if name not in by or name in where or len(values) == 1:
            part = {v for v in where.get(name, ()) if any(v != n and v.lower() in n.lower() for n in values)}     # "party bunting" inside "vintage party bunting"
            where[name] = list(dict.fromkeys([*(v for v in where.get(name, ()) if v in values or v not in part and v in known["values"][name] and said(v, text)), *values]))
    if previous and not re.search(r"\b(all|every|whole|overall|total|everything|everywhere|company)\b", text):
        for name, values in before.items():        # a follow-up keeps what it does not change
            family = next((f for f in FAMILIES if name in f), {name})
            if name in allowed and name not in where and name not in by and not family & set(named):
                where[name] = values
    for name, values in where.items():
        for value in values:
            if value not in before.get(name, ()) and value not in named.get(name, ()) and not said(value, text):
                raise PlanError(f"The plan filters on {value}, which the question does not mention")
    if re.search(r"\b(vs|versus|compare[ds]?|or|between|than|against)\b", text):       # "online or in store" asks for each, not the sum
        by = by + [n for n, values in where.items() if len(values) > 1 and n not in by][:2 - len(by)]
        short |= {"by": by} if by else {}
    if previous and re.search(r"\b(previous|prior) (quarter|month|period)\b|\b(quarter|month|period) before\b", text) and not re.search(r"\b(vs|versus|compar\w+|than|against)\b", text):
        start, end = semantic.comparison_window(date.fromisoformat(previous["from"]), date.fromisoformat(previous["to"]), "previous_period")
        short |= {"from": start.isoformat(), "to": end.isoformat()}
    if recent := re.search(RECENT, text):
        months = int(NUMBERS.get(recent[1], recent[1]) if not recent[1].isdigit() else recent[1])
        short |= {"from": add_months(known["last"].replace(day=1), 1 - max(1, months)).isoformat(), "to": known["last"].isoformat()}
    return short


# --- the plan the service runs -------------------------------------------

def expand(short, question, known):
    """The service's Plan. Raises PlanError for anything outside the schema or the catalogue."""
    try:
        if short.get("clarification"):
            return Plan(clarification=short["clarification"][:300])
        if short.get("outside"):
            return Plan(outside=str(short["outside"])[:80])
        if short.get("documents"):
            return Plan(documents=[question])
        filters = {}
        for name, values in short.get("where", {}).items():
            options = {v.lower(): v for v in known["values"][name]}
            filters[name] = [options[v.lower()] for v in values]
        why, by = bool(short.get("why")), short.get("by", [])
        compare = short.get("compare", "previous_year" if why else "none")
        timed = any(d in semantic.TIME for d in by)
        common = dict(metrics=short["metrics"], filters=filters, start=short["from"], end=short["to"], compare=compare)
        sort = short.get("sort", "largest_change" if compare != "none" else "desc")
        queries = [MetricQuery(**common, dimensions=by, sort=sort, limit=short.get("top", 40 if timed else 10))]
        if why and not by:
            usable = set.intersection(*(set(semantic.DIMENSIONS[s]) for s in queries[0].sources()))
            fixed = {k for k, v in filters.items() if len(v) == 1}
            drill = next((d for d in DRILLS if d in usable - fixed and not (d == "category" and "product" in fixed)), None)
            queries += [MetricQuery(**common, dimensions=[drill], sort="largest_change", limit=8)] if drill else []
        return Plan(metrics=queries, documents=[question] if why else [])
    except (KeyError, TypeError, AttributeError, ValueError) as exc:      # pydantic's ValidationError is a ValueError
        raise PlanError(f"Unusable plan: {type(exc).__name__}: {str(exc)[:200]}") from exc
