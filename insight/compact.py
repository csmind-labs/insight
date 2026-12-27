"""The short prompt and the short plan that the fine-tuned planner reads and writes.

A 4 GB card holds about 400 tokens per example, so the full planner prompt does
not fit. The model writes one small object, and ``expand`` turns it into the
same ``Plan`` the service already validates.
"""
import json
import re
from datetime import date, timedelta
from difflib import SequenceMatcher

from insight import groups, reading, semantic, shop
from insight.planner import CHANGE, FOLLOW_UP, METRIC_WORDS, Plan, PlanError, beside, breakdown, lined_up, mentions, measured, period, strangers
from insight.semantic import MetricQuery, add_months

SYSTEM = "Turn the retail question into one JSON plan. Do not answer it."
MATCHED = 6         # places or products listed in the prompt; every other list is short enough to give whole
FULL = 24
DRILLS = ("region", "category", "product", "store")


def words(text):
    return {w.removesuffix("s") for w in re.findall(r"[a-z0-9]{3,}", text.lower())}


def listed(values, text, name="", question="", known=None):
    if name == "product" and len(values) > reading.LONG_CATALOGUE:      # what the question calls it, because code finds the product
        found, _ = reading.products(question, known, {**mentions(plain(question), known)}, True)
        return [v.strip("*").upper() for v in found or ()]
    if len(values) <= FULL and sum(map(len, values)) < 260:
        return values
    asked = words(text)
    scored = sorted(((len(asked & words(v)), v) for v in values), key=lambda s: (-s[0], len(words(s[1]))))
    return [v for score, v in scored[:MATCHED] if score]


def calendar(last):
    """The dates that relative phrases mean, worked out in code because small models are poor at it."""
    quarter, month = date(last.year, (last.month - 1) // 3 * 3 + 1, 1), reading.latest_month(last)
    spans = {"last month": (month, semantic.month_end(month)), "this month": (last.replace(day=1), last), "this quarter": (quarter, last), "last quarter": (add_months(quarter, -3), quarter - timedelta(days=1))}
    return "; ".join(f"{name} {a} to {b}" for name, (a, b) in spans.items())


def prompt(question, known, previous=None):
    text = question + " " + json.dumps(previous or "")
    lines = [f"{name}: {', '.join(found)}" for name, values in known["values"].items() if (found := listed(values, text, name, question, known))]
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
# Headings a small model invents, and what they mean here.
HEADINGS = {"seller": "product", "item": "product", "products": "product", "bestseller": "product", "line": "product", "country": "region", "countries": "region", "place": "region", "location": "region", "date": "day", "days": "day", "weeks": "week", "day_of_week": "weekday"}
LOW = r"\b(low|lowest|least|bottom|worst|fewest|smallest|weak\w*|poor\w*|slow\w*|quiet\w*|struggling|bad\w*|under|less|behind|below|miss\w*|fall\w*|fell|drop\w*|declin\w*|los\w+|cheapest|hardly|barely|rarely|seldom|unpopular|flops?|not sell\w*|(?:isn|aren|doesn|don)'?t sell\w*)\b"
REASON = r"\b(why|how come|reasons?|push\w*|led to|leading to|due to|result of|accounts? for|tank\w*|plung\w*|crash\w*|collaps\w*|soar\w*|shot up|caus\w+|expla\w+|dr[io]ve\w*|behind|wrong|going on|understand|badly|poor\w*|strong|climb\w*|surge\w*|dip\w*|slid\w*|swing\w*|slip\w*|moved|happen\w*)\b"
LOWEST = ("lowest", "bottom", "weakest", "quietest", "slowest", "smallest", "fewest", "worst", "least")
PARTS = {"month", "quarter", "week", "day", "weekday"}
BETTER_LOW = {"return_rate", "returned_units", "refunds", "out_of_stock_rate", "discount_rate"}
# Everyday words for the few values people rarely name exactly.
MEANT = {"Online": "online|web|internet|app|site|digital", "Store": "store|shop|counter|person|physical", "Consumer": "consumer|shopper|regular|ordinary|everyday|retail",
         "Trade": "trade|business|wholesale|account", "Member": "member|loyal", "Changed mind": "mind", "Faulty": "fault|broke|defect|damag", "Wrong size": "size|sizing|fit", "Not as described": "describ|expected|mislead"}


plain = reading.plain
# Words that make a question complete without the one before it.
OWN = r"\b(hott?est|slowest|number one|run out|brings?|most|least|best|top|busiest|quietest|biggest|smallest|our|we|did|doing|people|customers|compare|documents?|policy|trend|typical|total|overall|how (?:is|are|was|were|much|many)|why|who|what (?:is|are|was|were|sells?|sold))\b"


def follows(question, known):
    """True when the question only makes sense with the turn before it."""
    text = plain(question)
    short = reading.undated(reading.spelled(text))      # "the same period last year" is a date, not a pronoun
    size = len(text.split())
    if re.match(FOLLOW_UP + r"|^(ok|okay|then|compared?( that| it)? (to|with)|versus|vs|against|is (that|it)|do (that|the same)|do .* instead|show (me )?(that|it)|narrow|limit (that|it))\b", text) and not (size > 6 and measured(text) and re.match(r"compar|against|versus|vs|same", text)):
        return True
    if size <= 6 and re.match(r"(only |just )?the (best|top|bottom|first|lowest|worst) (\d+|[a-z]+)( please| only)?$|(best|top|bottom|first|lowest|worst) (\d+|[a-z]+)( please| only)$", text):
        return True
    if size <= 9 and re.search(r"\b(it|that|them|they|their|those|these|instead|same|only|ones?)\b|(?<!were )(?<!are )(?<!was )(?<!is )\bthere\b", short):
        return True
    if size <= 3 and re.match(r"(?:how (?:many|much)|in) ", text) and not mentions(text, known) and not period(text, known)[2]:       # "how many units"
        return True
    if measured(text) or re.search(OWN, text):
        return False
    return size <= 7 and bool(mentions(text, known) or breakdown(text) or period(text, known)[2]) or size <= 4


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


def low(text):
    return bool(re.search(LOW, text)) or any(reading.near(w, LOWEST, .75) for w in text.split()) or bool(re.search(r"\bnot sel", text))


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
    if not isinstance(short.get("where") or {}, dict) or not isinstance(short.get("by") or [], list):
        raise PlanError("The breakdown or the filters have the wrong shape")
    long = len(known["values"].get("product", ())) > reading.LONG_CATALOGUE
    before = (previous or {}).get("where", {})
    where = {HEADINGS.get(name, name): values for name, values in (short.get("where") or {}).items()}
    if long:       # planner.grouped finds the product in the question
        where = {k: v for k, v in where.items() if k in known["values"] and k != "product"}
    short = {**short, "where": filed(where, known), "by": list(dict.fromkeys(HEADINGS.get(d, d) for d in short.get("by") or []))}
    if previous:       # a follow-up keeps what it does not mention
        if not measured(text) and not re.search(r"\b(ordered|profitable)\b", text):
            short["metrics"] = previous["metrics"]
        if not short["by"] and previous.get("by") and re.search(r"\b(only|just|top \w+|same|instead)\b", text):
            short["by"] = previous["by"]
    if re.search(METRIC_WORDS[0][1], text):       # "sales after refunds"
        short["metrics"] = ["sales_after_refunds"]
    if "average_order_value" in short.get("metrics", ()) and not any(reading.near(w, ("average",)) for w in text.split()) and not re.search(r"\bavg\b|\baov\b|basket|\bper \w+|value|size|spen[dt]|typical|worth", text) and not (previous and "average_order_value" in previous["metrics"]):
        short["metrics"] = ["revenue"]       # "busiest month" is not about the size of each order
    if short.get("why") and not re.search(CHANGE, text) and not re.search(REASON, text):
        del short["why"]
    times = [d for d in breakdown(text) if d in PARTS]
    if times and not short.get("why") and set(short["by"]) & PARTS != set(times):       # "best day", "which month", "trend"
        short["by"] = [d for d in short["by"] if d not in PARTS][:1] + times[:1]
    if short.get("sort") == "asc" and short.get("compare", "none") == "none" and not low(text):
        if re.search(r"\b(top|most|highest|biggest|largest)\b", text) or not set(short.get("metrics", ())) <= BETTER_LOW:
            del short["sort"]
    where, by = short["where"], short["by"]
    try:
        # The dates are read from the question below, so a slip such as "2026-0101" does not spoil the plan here.
        sources = MetricQuery(metrics=short["metrics"], start=known["first"], end=known["last"]).sources()
    except (KeyError, ValueError, TypeError) as exc:
        raise PlanError(f"Unusable plan: {str(exc)[:200]}") from exc
    allowed = set.intersection(*(set(semantic.DIMENSIONS[s]) for s in sources))
    named = mentions(text, known)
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
            # "How many mugs", then "top 3 only": the products to rank are still mugs.
            if name in allowed and name not in where and (name not in by or any(map(groups.is_group, values))) and not family & set(named):
                where[name] = values
    for name, values in where.items():
        for value in values:
            if value not in before.get(name, ()) and value not in named.get(name, ()) and not said(value, text):
                raise PlanError(f"The plan filters on {value}, which the question does not mention")
    several = {n for n, values in where.items() if len(values) > 1}
    if several and not several & set(by) and re.search(r"\b(vs|versus|compare[ds]?|or|between|than|against)\b", reading.undated(reading.spelled(text))):       # "online or in store" asks for each, not the sum
        by = by + [n for n, values in where.items() if len(values) > 1 and n not in by][:2 - len(by)]
        short |= {"by": by} if by else {}
    listing = [name for name, values in named.items() if len(values) > 2 or len(values) == 2 and not re.search(r"\b(and|plus|combined|together|total)\b", text)]
    for name in listing:       # "Sweden Denmark Norway" asks for each
        if name in allowed and name not in by and len(by) < 2:
            by = by + [name]
    if by:
        short["by"] = by
    short = reading.timing(short, question, known, previous)
    try:
        by, short = lined_up(short["by"], short, question, known, previous)
    except (KeyError, TypeError, ValueError) as exc:       # dates the question does not give and the model got wrong
        raise PlanError(f"Unusable dates: {str(exc)[:200]}") from exc
    short["by"] = by
    return {k: v for k, v in short.items() if v or k == "where"}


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
            filters[name] = [v if groups.is_group(v) else options[v.lower()] for v in values]
        why, by = bool(short.get("why")), short.get("by", [])
        compare = short.get("compare", "previous_year" if why else "none")
        timed = any(d in semantic.TIME for d in by)
        common = dict(metrics=short["metrics"], filters=filters, start=short["from"], end=short["to"], compare=compare)
        sort = short.get("sort", "largest_change" if compare != "none" else "desc")
        queries = [MetricQuery(**common, dimensions=by, sort=sort, limit=short.get("top", 40 if timed else 10))]
        if why and not by:
            usable = set.intersection(*(set(semantic.DIMENSIONS[s]) for s in queries[0].sources()))
            fixed = {k for k, v in filters.items() if len(v) == 1}
            drill = next((d for d in DRILLS if d in usable - fixed - set(shop.of(known)["lacks"]) and not (d == "category" and "product" in fixed)), None)
            queries += [MetricQuery(**common, dimensions=[drill], sort="largest_change", limit=8)] if drill else []
        elif not why:
            queries += beside(queries[0], short.get("also"))
        return Plan(metrics=queries, documents=[question] if why else [])
    except (KeyError, TypeError, AttributeError, ValueError) as exc:      # pydantic's ValidationError is a ValueError
        raise PlanError(f"Unusable plan: {type(exc).__name__}: {str(exc)[:200]}") from exc
