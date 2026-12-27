"""Writes the training questions and their plans. Run: python -m insight.tuning.examples

Each question is built together with its plan, so the plan is right by
construction. Half use the demo catalogue and half an invented one, so the model
learns to read the catalogue in the prompt and not to memorise ours.

Nothing close to an evaluation question is written: see ``Overlap``.
"""
import argparse
import json
import random
import re
from collections import Counter
from datetime import date, timedelta

from insight import config, semantic, synthetic
from insight.semantic import add_months, month_end
from insight import compact

MONTHS = "January February March April May June July August September October November December".split()
ORDINALS = ("first", "second", "third", "fourth")
NUMBERS = {2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 8: "eight", 10: "ten"}

# (noun phrase, question form with {w} for filters and {p} for the period)
METRICS = {
    "revenue": (["revenue", "sales", "turnover", "net sales", "sales revenue", "takings", "total sales", "income from sales"],
                ["how much did we sell{w}{p}", "what did we bring in{w}{p}", "how much money did we make{w}{p}", "how much business did we do{w}{p}", "how did we do{w}{p}", "how did we trade{w}{p}", "how much was spent with us{w}{p}"]),
    "units": (["units sold", "unit sales", "sales volume", "number of items sold", "volumes", "quantity sold"],
              ["how many units did we sell{w}{p}", "how many items were sold{w}{p}", "how many pieces did we shift{w}{p}", "how many did customers buy{w}{p}"]),
    "orders": (["orders", "number of orders", "order count", "order volume", "transactions", "number of purchases"],
               ["how many orders did we get{w}{p}", "how many orders were placed{w}{p}", "how many transactions were there{w}{p}", "how many times did people buy from us{w}{p}"]),
    "average_order_value": (["average order value", "AOV", "average basket", "basket value", "average spend per order", "average transaction value"],
                            ["how much does a customer spend per order{w}{p}", "how big was the average order{w}{p}", "what is a typical order worth{w}{p}"]),
    "discount_rate": (["discount rate", "average discount", "discounting", "discount level", "markdown rate", "share of price given away"],
                      ["how much did we discount{w}{p}", "how deep were our discounts{w}{p}", "how much of the list price did we give away{w}{p}"]),
    "return_rate": (["return rate", "rate of returns", "share of units returned", "percentage returned", "returns as a share of sales"],
                    ["what share of units was returned{w}{p}", "what proportion of sales came back{w}{p}", "how often do people return things{w}{p}"]),
    "gross_profit": (["gross profit", "profit", "profits", "gross profit in dollars", "earnings after product cost"],
                     ["how much profit did we make{w}{p}", "how much did we earn after product costs{w}{p}", "what did we clear in profit{w}{p}"]),
    "gross_margin": (["gross margin", "margin", "profit margin", "margin percentage", "gross margin rate"],
                     ["how profitable were we as a percentage{w}{p}", "what margin did we make{w}{p}", "what margin are we getting{w}{p}"]),
    "returned_units": (["returned units", "number of returns", "returns", "items returned", "return volume"],
                       ["how many units were returned{w}{p}", "how many things did customers bring back{w}{p}", "how many returns did we take{w}{p}"]),
    "refunds": (["refunds", "refund value", "value of refunds", "refund costs", "money refunded"],
                ["how much did we refund{w}{p}", "what did refunds add up to{w}{p}", "how much did we pay out in refunds{w}{p}"]),
    "out_of_stock_rate": (["out-of-stock rate", "stockouts", "stock-out rate", "stock availability problems", "out of stock levels"],
                          ["how often were we out of stock{w}{p}", "how bad were stock shortages{w}{p}", "how much of the time was stock missing{w}{p}"]),
    "revenue_target": (["revenue target", "sales target", "budgeted revenue", "planned sales", "target"],
                       ["what were we meant to sell{w}{p}", "what target was set{w}{p}", "how much were we planning to sell{w}{p}"]),
    "target_attainment": (["target attainment", "performance against target", "sales against budget", "revenue versus plan", "progress to target"],
                          ["did we reach target{w}{p}", "how close were we to budget{w}{p}", "were we ahead of plan{w}{p}", "did we make our number{w}{p}", "how are we tracking against target{w}{p}"]),
}
WEIGHTS = {"revenue": 6, "units": 3, "orders": 3, "return_rate": 3, "gross_profit": 3, "gross_margin": 3, "returned_units": 2, "refunds": 2,
           "average_order_value": 2, "discount_rate": 2, "out_of_stock_rate": 2, "target_attainment": 3, "revenue_target": 1}
DIMENSIONS = {"region": ["region"], "category": ["category", "department", "product category"], "store": ["store", "shop", "branch", "location"],
              "product": ["product", "item", "line"], "supplier": ["supplier", "brand", "vendor"], "channel": ["channel", "sales channel"],
              "segment": ["customer segment", "customer type", "segment", "customer group"], "return_reason": ["return reason", "reason"],
              "month": ["month"], "quarter": ["quarter"]}
PLURAL = {"category": "categories", "department": "departments", "product category": "product categories", "branch": "branches"}
ALIASES = {"Online": ["online", "the website", "web", "online channel", "the online shop"], "Store": ["in store", "in-store", "physical shops", "over the counter"],
           "Consumer": ["consumer", "ordinary shoppers", "consumers", "retail customers"], "Trade": ["trade", "trade customers", "business customers", "trade accounts"],
           "Member": ["members", "loyalty members", "member customers"], "Changed mind": ["changed mind", "change of mind"], "Faulty": ["faulty", "faults"],
           "Wrong size": ["wrong size", "size problems"], "Not as described": ["not as described"]}
RIVALS = ["Big W", "Myer", "David Jones", "Bunnings", "Officeworks", "IKEA", "Walmart", "Costco", "Harvey Norman", "Coles", "Woolworths", "Aldi", "Tesco", "Sainsbury's",
          "Zara", "H&M", "Uniqlo", "Adidas", "Puma", "Apple", "Samsung", "Sony", "Temu", "Shein", "eBay", "Etsy", "Best Buy", "Macy's", "Argos", "Lidl", "Carrefour", "Decathlon",
          "Rebel Sport", "Kathmandu", "Adairs", "Spotlight", "Lululemon", "Gap", "Tesla", "SAP", "Oracle", "Microsoft", "Google", "Home Depot", "Lowe's", "Primark"]
PARTS = {"region": ["Scotland", "Wales", "Midlands", "Victoria", "Queensland", "Tasmania", "Ontario", "Quebec", "Bavaria", "Central", "Coastal", "Highlands", "Metro", "Rural"],
         "category": ["Toys", "Kitchen", "Garden", "Beauty", "Books", "Furniture", "Lighting", "Sports", "Pets", "Stationery", "Jewellery", "Baby", "Grocery", "Bedding", "Tools", "Giftware"],
         "store": ["Leeds", "York", "Bristol", "Cardiff", "Glasgow", "Oxford", "Bath", "Toowoomba", "Ballarat", "Bendigo", "Launceston", "Wollongong", "Dublin", "Cork", "Toronto", "Munich", "Lyon", "Exeter"],
         "supplier": ["Acorn", "Brightwell", "Calder", "Dunmore", "Eastgate", "Fernhill", "Glenrock", "Hollis & Sons", "Ironbark", "Juniper", "Kestrel", "Lumen", "Marlowe", "Oakridge", "Pinnacle", "Quill"]}
ADJECTIVES = "Classic Red Large Mini Vintage Folding Glass Steel Bamboo Cotton Velvet Travel Garden Painted Solar Copper Woven Heavy-Duty Kids White".split()
NOUNS = "Lamp;Mug;Desk;Bowl;Blanket;Puzzle;Teapot;Shelf;Mirror;Candle;Cushion;Lantern;Notebook;Clock;Tray;Kettle;Planter;Hammer;Scarf;Doormat".split(";")
DOCUMENTS = [
    "what is our policy on {t}", "what does the {t} policy say", "summarise the rules on {t}", "who is responsible for {t}", "who can approve {t}", "do we have guidance about {t}", "how long do we keep {t}",
    "what are the steps for {t}", "is there a limit on {t}", "what happens if someone breaks the {t} rules", "what does the {s} contract say about {t}", "what are the payment terms with {s}", "what notice do we give {s} to end the agreement",
    "what did the {s} agreement promise on {t}", "what was recommended after the {c} review", "what actions came out of the {r} business review", "what did the incident report find about the {x}", "how was the {x} problem fixed",
    "is {t} allowed", "can staff handle {t} themselves", "when was the {t} policy last changed", "what must a manager check before {t}", "how do customers qualify for {t}", "tell me about our approach to {t}", "what compensation does {s} pay for {t}"]
TOPICS = ["gift cards", "exchanges", "price matching", "customer data", "staff discounts", "warranty claims", "damaged goods", "late deliveries", "promotions", "membership rewards", "refund approvals", "supplier audits", "marketing consent",
          "opened items", "clearance items", "privacy requests", "stock write-offs", "product recalls", "store closures", "freight costs", "points", "click and collect"]


def known_demo(rng):
    values = {"region": sorted(synthetic.REGIONS), "category": sorted(synthetic.CATALOGUE), "store": sorted(s[1] for s in synthetic.STORES), "product": sorted(p[1] for p in synthetic.PRODUCTS),
              "supplier": sorted({p[3] for p in synthetic.PRODUCTS}), "channel": ["Online", "Store"], "segment": ["Consumer", "Member", "Trade"], "return_reason": sorted(synthetic.REASONS)}
    return {"values": values, "first": synthetic.START, "last": synthetic.END if rng.random() < .6 else ending(rng, 2026)}


def ending(rng, year):
    day = date(year, rng.randint(1, 12), 1)
    return month_end(day) if rng.random() < .8 else day.replace(day=rng.randint(9, 28))


def known_invented(rng):
    values = {name: sorted(rng.sample(options, rng.randint(3, 8))) for name, options in PARTS.items()}
    values["product"] = sorted({f"{rng.choice(ADJECTIVES)} {rng.choice(NOUNS)}" for _ in range(rng.randint(12, 60))})
    values |= {"channel": ["Online", "Store"], "segment": ["Consumer", "Member", "Trade"], "return_reason": sorted(synthetic.REASONS)}
    values = {name: values[name] for name in ("region", "category", "store", "product", "supplier", "channel", "segment", "return_reason")}
    last = ending(rng, rng.randint(2022, 2027))
    return {"values": values, "first": date(last.year - rng.randint(1, 3), 1, 1), "last": last}


def period(rng, known, kinds=None):
    """(phrase, start, end, unit). The phrase starts with a space, or is empty."""
    first, last = known["first"], known["last"]
    year = rng.choice([last.year, last.year, last.year - 1])
    kind = kinds and rng.choice(kinds) or rng.choices(
        ("quarter", "month", "year", "relative", "recent", "since", "half", "days", "months", "none"), (22, 22, 10, 16, 8, 6, 5, 5, 5, 5))[0]
    if kind == "quarter":
        q = rng.randint(1, 4)
        start = date(year, q * 3 - 2, 1)
        phrase = rng.choice([f" in Q{q} {year}", f" in Q{q} {year}", f" Q{q} {year}", f" for Q{q} {year}", f" in the {ORDINALS[q - 1]} quarter of {year}", f" during {year} Q{q}",
                             f" from {MONTHS[start.month - 1]} to {MONTHS[start.month + 1]} {year}"])
        end = month_end(add_months(start, 2))
    elif kind == "month":
        m = rng.randint(1, 12)
        start, name = date(year, m, 1), MONTHS[m - 1]
        if rng.random() < .15 and m != 5:      # no year given: the most recent one in the data
            start = date(last.year if m <= last.month else last.year - 1, m, 1)
            phrase = rng.choice([f" in {name}", f" during {name}", f" for {name}"])
        else:
            phrase = rng.choice([f" in {name} {year}", f" in {name} {year}", f" during {name} {year}", f" for {name} {year}", f" {name} {year}", f" in {name[:3]} {year}"])
        end = month_end(start)
    elif kind == "year":
        start, end, phrase = date(year, 1, 1), date(year, 12, 31), rng.choice([f" in {year}", f" for {year}", f" during {year}", f" across {year}", f" over the whole of {year}"])
    elif kind == "relative":
        quarter = date(last.year, (last.month - 1) // 3 * 3 + 1, 1)
        phrase, start, end = rng.choice([
            (rng.choice([" last quarter", " in the last quarter", " in the previous quarter"]), add_months(quarter, -3), quarter - timedelta(days=1)), (rng.choice([" this quarter", " so far this quarter"]), quarter, last),
            (rng.choice([" last month", " this month", " in the latest month"]), last.replace(day=1), last), (rng.choice([" this year", " so far this year", " year to date", " YTD"]), date(last.year, 1, 1), last),
            (rng.choice([" last year", " over last year"]), date(last.year - 1, 1, 1), date(last.year - 1, 12, 31))])
        kind = "month" if "month" in phrase else "quarter" if "quarter" in phrase else "year"
    elif kind == "recent":
        n = rng.choice([2, 3, 4, 5, 6, 8, 9, 12])
        phrase = rng.choice([f" in the last {n} months", f" over the past {n} months", f" for the past {NUMBERS.get(n, n)} months", f" in the last {NUMBERS.get(n, n)} months"])
        start, end = add_months(last.replace(day=1), 1 - n), last
    elif kind == "since":
        start = date(year, rng.randint(1, 12), 1)
        phrase, end = rng.choice([f" since {MONTHS[start.month - 1]} {year}", f" from {MONTHS[start.month - 1]} {year} onwards", f" since the start of {MONTHS[start.month - 1]} {year}"]), last
    elif kind == "half":
        h = rng.randint(1, 2)
        start, end = date(year, h * 6 - 5, 1), month_end(date(year, h * 6, 1))
        phrase = rng.choice([f" in H{h} {year}", f" in the {ORDINALS[h - 1]} half of {year}", f" for the {ORDINALS[h - 1]} six months of {year}" if h == 1 else f" in the back half of {year}"])
    elif kind == "months":
        a = rng.randint(1, 11)
        b = min(12, a + rng.randint(1, 4))
        start, end = date(year, a, 1), month_end(date(year, b, 1))
        phrase = rng.choice([f" from {MONTHS[a - 1]} to {MONTHS[b - 1]} {year}", f" between {MONTHS[a - 1]} and {MONTHS[b - 1]} {year}", f" {MONTHS[a - 1]} through {MONTHS[b - 1]} {year}"])
    elif kind == "days":
        start = date(year, rng.randint(1, 12), rng.randint(1, 26))
        end = start + timedelta(days=rng.randint(2, 24))
        a, b = (f"{d.day} {MONTHS[d.month - 1]}" for d in (start, end))
        phrase = rng.choice([f" from {a} {start.year} to {b} {end.year}", f" from {a} to {b} {end.year}" if start.year == end.year else f" from {a} {start.year} to {b} {end.year}", f" between {start} and {end}"])
    else:
        quarter = date(last.year, (last.month - 1) // 3 * 3 + 1, 1)
        phrase, start, end = "", add_months(quarter, -3), quarter - timedelta(days=1)
    # Dates past the data are left alone: the metric compiler clips them and says so.
    return (phrase, start, end, kind) if start <= last and end >= first else period(rng, known, kinds)


def spoken(rng, name, value):
    if value in ALIASES:
        return rng.choice(ALIASES[value])
    if name == "product" and rng.random() < .4 and not value.endswith("s"):
        return value + "s"
    if name == "region" and value in ("North", "South", "East", "West"):
        return rng.choice([value, f"the {value}", f"the {value}ern region", f"{value} region"])
    return value


def filters(rng, known, names, count):
    """(phrase, filters). The phrase starts with a space, or is empty."""
    chosen, said = {}, []
    weights = {"region": 5, "category": 5, "store": 5, "product": 5, "supplier": 4, "channel": 3, "segment": 3, "return_reason": 1}
    pool = [n for n in names if n in weights]
    if not pool:
        return "", {}
    for name in dict.fromkeys(rng.choices(pool, [weights[n] for n in pool], k=count)):
        if name in ("category", "supplier", "product") and {"category", "supplier", "product"} & set(chosen) and (name == "product" or "product" in chosen):
            continue
        several = rng.random() < .1 and name not in ("channel", "return_reason")
        values = rng.sample(known["values"][name], 2 if several else 1)
        chosen[name] = values
        text = rng.choice([" and ", " and ", " plus "]).join(spoken(rng, name, v) for v in values)
        said.append({"region": rng.choice([" in ", " in ", " for ", " across "]), "store": rng.choice([" in ", " at ", " for "]), "channel": " " if text.startswith(("in ", "in-", "over")) else rng.choice([" through ", " from ", " for "]),
                     "segment": rng.choice([" from ", " for ", " to "]), "return_reason": rng.choice([" because of ", " marked "])}.get(name, rng.choice([" for ", " on ", " of ", " for "])) + text)
    rng.shuffle(said)
    return "".join(said), chosen


def available(metric):
    sources = ("sales", "targets") if metric == "target_attainment" else (semantic.metric(metric).source,)
    return [d for d in semantic.DIMENSIONS[sources[0]] if all(d in semantic.DIMENSIONS[s] for s in sources)]


def plan(metrics, start, end, by=(), where=None, **more):
    short = {"metrics": list(metrics), "by": list(by), "where": where or {}, "from": start.isoformat(), "to": end.isoformat()}
    return {k: v for k, v in short.items() if v} | {k: v for k, v in more.items() if v}


def pick(rng):
    name = rng.choices(list(WEIGHTS), list(WEIGHTS.values()))[0]
    return name, *METRICS[name]


def plural(word):
    return PLURAL.get(word, word + "s")


def join(rng, noun, w, p):
    """One noun phrase question. Short, typed-in-a-hurry forms are as common as full sentences."""
    return rng.choice([f"what was {noun}{w}{p}", f"what was our {noun}{w}{p}", f"{noun}{w}{p}", f"{noun}{w}{p}", f"show me {noun}{w}{p}", f"give me the {noun}{w}{p}", f"{p.strip()}: {noun}{w}" if p else f"{noun}{w}",
                       f"can you tell me the {noun}{w}{p}", f"I need {noun}{w}{p}", f"what's the {noun}{p}{w}", f"{noun}{p}{w}", f"{p.strip()}, what was {noun}{w}" if p else f"what is {noun}{w}"])


def simple(rng, known):
    metric, nouns, forms = pick(rng)
    w, where = filters(rng, known, available(metric), rng.choice([0, 1, 1, 1, 2, 2]))
    p, start, end, _ = period(rng, known)
    metrics = [metric]
    if rng.random() < .1:
        other = rng.choice([m for m in METRICS if m != metric and semantic.metric(m).source == semantic.metric(metric).source and m != "target_attainment"] or [metric])
        if other != metric and metric != "target_attainment":
            return join(rng, f"{rng.choice(nouns)} and {rng.choice(METRICS[other][0])}", w, p), plan([metric, other], start, end, where=where)
    question = rng.choice(forms).format(w=w, p=p) if rng.random() < .45 else join(rng, rng.choice(nouns), w, p)
    return question, plan(metrics, start, end, where=where)


def breakdown(rng, known):
    metric, nouns, _ = pick(rng)
    options = available(metric)
    if rng.random() < .1:
        metric, nouns, options = "returned_units", ["returns"], semantic.DIMENSIONS["returns"]
        w, where = filters(rng, known, ["region", "category", "store", "product", "supplier"], rng.randint(0, 1))
        p, start, end, _ = period(rng, known)
        return rng.choice([f"what are the main reasons for returns{w}{p}", f"return reasons{w}{p}", f"what reasons do customers give for returning things{w}{p}", f"split returns by reason{w}{p}", f"most common return reason{w}{p}"]), \
            plan([metric], start, end, ["return_reason"], where)
    noun, dimension = rng.choice(nouns), rng.choice([d for d in options if d != "return_reason"])
    word = rng.choice(DIMENSIONS[dimension])
    w, where = filters(rng, known, [d for d in options if d not in (dimension, "return_reason") and not (dimension == "category" and d == "product")], rng.choice([0, 0, 1, 1, 2]))
    if dimension in semantic.TIME:
        p, start, end, _ = period(rng, known, ("year", "half", "since", "recent") if dimension == "month" else ("year", "since"))
        ly = "monthly" if dimension == "month" else "quarterly"
        return rng.choice([f"{ly} {noun}{w}{p}", f"{noun} by {dimension}{w}{p}", f"show {noun} for each {dimension}{w}{p}", f"{noun} trend by {dimension}{w}{p}", f"plot {ly} {noun}{w}{p}", f"how has {noun} moved each {dimension}{w}{p}",
                           f"{noun}{w} {dimension} by {dimension}{p}"]), plan([metric], start, end, [dimension], where)
    p, start, end, _ = period(rng, known)
    if rng.random() < .15:
        second = rng.choice([d for d in options if d not in (dimension, "return_reason", *where)])
        other = rng.choice(DIMENSIONS[second])
        return rng.choice([f"{noun} by {word} and {other}{w}{p}", f"break {noun} down by {word} and {other}{w}{p}", f"{noun} for each {word} by {other}{w}{p}"]), plan([metric], start, end, [dimension, second], where)
    good = semantic.metric(metric).higher_is_better
    style = rng.choice(["plain", "plain", "best", "worst", "top", "bottom"])
    if style == "plain":
        return rng.choice([f"{noun} by {word}{w}{p}", f"show {noun} per {word}{w}{p}", f"split {noun} by {word}{w}{p}", f"{noun} for every {word}{w}{p}", f"compare {noun} across {plural(word)}{w}{p}",
                           f"rank our {plural(word)} by {noun}{w}{p}", f"how does {noun} differ between {plural(word)}{w}{p}", f"{word} breakdown of {noun}{w}{p}"]), plan([metric], start, end, [dimension], where)
    if style in ("top", "bottom"):
        n = rng.choice(list(NUMBERS))
        said = rng.choice([n, NUMBERS[n]])
        if style == "top":
            return rng.choice([f"top {said} {plural(word)} by {noun}{w}{p}", f"the {said} {plural(word)} with the most {noun}{w}{p}", f"which {said} {plural(word)} had the highest {noun}{w}{p}"]), plan([metric], start, end, [dimension], where, top=n)
        return rng.choice([f"bottom {said} {plural(word)} by {noun}{w}{p}", f"{said} {plural(word)} with the lowest {noun}{w}{p}", f"the {said} {plural(word)} with the least {noun}{w}{p}"]), plan([metric], start, end, [dimension], where, sort="asc", top=n)
    if style == "best" and good:
        return rng.choice([f"which {word} had the highest {noun}{w}{p}", f"what is our best {word} for {noun}{w}{p}", f"which {word} leads on {noun}{w}{p}", f"strongest {word} by {noun}{w}{p}"]), plan([metric], start, end, [dimension], where)
    if style == "best":
        return rng.choice([f"which {word} had the lowest {noun}{w}{p}", f"what is our best {word} for {noun}{w}{p}"]), plan([metric], start, end, [dimension], where, sort="asc")
    if good:
        return rng.choice([f"which {word} had the lowest {noun}{w}{p}", f"weakest {word} on {noun}{w}{p}", f"which {plural(word)} are struggling on {noun}{w}{p}"]), plan([metric], start, end, [dimension], where, sort="asc")
    return rng.choice([f"which {word} is worst for {noun}{w}{p}", f"where is {noun} highest by {word}{w}{p}", f"which {plural(word)} have the biggest problem with {noun}{w}{p}"]), plan([metric], start, end, [dimension], where)


def versus(rng, unit):
    """(phrase, compare) for a period of this kind."""
    if unit in ("quarter", "month") and rng.random() < .45:
        return rng.choice([f" compared with the previous {unit}", f" versus the {unit} before", f" {unit} on {unit}", f" against the prior {unit}", f" vs the previous {unit}"]), "previous_period"
    if rng.random() < .12:
        return rng.choice([" compared with the previous period", " against the period before it"]), "previous_period"
    return rng.choice([" compared with last year", " versus the same period last year", " year on year", " vs a year ago", " against the year before", " vs the previous year", " compared to twelve months earlier"]), "previous_year"


def compare(rng, known):
    metric, nouns, _ = pick(rng)
    noun, options = rng.choice(nouns), [d for d in available(metric) if d != "return_reason"]
    p, start, end, unit = period(rng, known, ("quarter", "month", "half", "relative", "quarter", "month"))
    v, how = versus(rng, unit)
    if rng.random() < .35:
        dimension = rng.choice([d for d in options if d not in semantic.TIME])
        word = rng.choice(DIMENSIONS[dimension])
        w, where = filters(rng, known, [d for d in options if d != dimension and not (dimension == "category" and d == "product")], rng.choice([0, 0, 1]))
        up = rng.random() < .5
        return rng.choice([f"which {plural(word)} {'gained' if up else 'lost'} the most {noun}{w}{p}{v}", f"change in {noun} by {word}{w}{p}{v}", f"{noun} by {word}{w}{p}{v}", f"where did {noun} {'rise' if up else 'fall'} most by {word}{w}{p}{v}"]), \
            plan([metric], start, end, [dimension], where, compare=how)
    w, where = filters(rng, known, options, rng.choice([0, 1, 1, 2]))
    return rng.choice([f"how did {noun} change{w}{p}{v}", f"{noun}{w}{p}{v}", f"is {noun} up or down{w}{p}{v}", f"what is the difference in {noun}{w}{p}{v}", f"has {noun} improved{w}{p}{v}", f"growth in {noun}{w}{p}{v}", f"{v.strip()}, how was {noun}{w}{p}"]), \
        plan([metric], start, end, where=where, compare=how)


def why(rng, known):
    metric, nouns, _ = pick(rng)
    while metric == "revenue_target":
        metric, nouns, _ = pick(rng)
    p, start, end, _ = period(rng, known, ("quarter", "month", "quarter", "month", "relative", "since", "half", "recent"))
    w, where = filters(rng, known, [d for d in available(metric) if d != "return_reason"], rng.choice([0, 1, 1, 2]))
    noun = rng.choice(nouns)
    down, up = rng.choice(["fall", "drop", "decline", "slip", "go down", "weaken"]), rng.choice(["rise", "increase", "climb", "go up", "grow", "spike"])
    move = rng.choice([down, up])
    places = [v for n in ("store", "region", "category", "supplier") for v in where.get(n, ())]
    if metric == "revenue" and len(places) == 1 and len(where) == 1 and rng.random() < .35:
        return rng.choice([f"why did {places[0]} do so badly{p}", f"what went wrong in {places[0]}{p}", f"why did {places[0]} have such a poor result{p}", f"what is going on with {places[0]}{p}", f"why was {places[0]} so strong{p}"]), plan([metric], start, end, where=where, why=True)
    return rng.choice([f"why did {noun}{w} {move}{p}", f"why did {noun} {move}{w}{p}", f"what caused {noun} to {move}{w}{p}", f"what is the reason {noun}{w} moved{p}", f"what explains the change in {noun}{w}{p}", f"{noun}{w} got worse{p}, what happened",
                       f"what drove {noun}{w}{p}", f"give me the reasons for the {rng.choice(['fall', 'drop', 'rise', 'increase'])} in {noun}{w}{p}", f"help me understand the {rng.choice(['dip', 'slide', 'surge', 'swing'])} in {noun}{w}{p}", f"{noun} {rng.choice(['fell', 'rose', 'dropped', 'climbed'])}{w}{p}. why"]), \
        plan([metric], start, end, where=where, why=True)


def followup(rng, known):
    _, before = rng.choice([simple, simple, breakdown])(rng, known)
    before = {k: v for k, v in before.items() if k not in ("top", "sort")}
    after = json.loads(json.dumps(before))
    metric, options = before["metrics"][0], available(before["metrics"][0])
    by, where = before.get("by", []), before.get("where", {})
    change = rng.choice(["swap", "swap", "add", "period", "period", "metric", "by", "by", "compare"])
    if change == "swap" and where:
        name = rng.choice(list(where))
        value = rng.choice([v for v in known["values"][name] if v not in where[name]])
        after["where"][name], said = [value], spoken(rng, name, value)
        return rng.choice([f"what about {said}", f"how about {said}", f"and {said}", f"and for {said}", f"now {said}", f"same for {said}", f"do {said} instead"]), after, before
    if change == "add":
        w, extra = filters(rng, known, [d for d in options if d not in (*where, *by, "return_reason") and not (d == "product" and {"category", "supplier"} & {*where, *by})], 1) if len(where) < 2 else ("", {})
        if extra:
            after["where"] = where | extra
            said = " and ".join(spoken(rng, n, v) for n, values in extra.items() for v in values)
            return rng.choice([f"only {said}", f"just {said}", f"narrow it to {said}", f"limit that to {said}", f"only{w}", f"now only show {said}"]), after, before
    if change == "metric":
        same = [m for m in METRICS if m != metric and set(by) | set(where) <= set(available(m))]
        if same:
            other = rng.choice(same)
            after["metrics"], said = [other], rng.choice(METRICS[other][0])
            return rng.choice([f"and {said}", f"what about {said}", f"now show {said}", f"same but for {said}", f"how about the {said}", f"and the {said}"]), after, before
    if change == "by" and not by:
        dimension = rng.choice([d for d in options if d not in where and d != "return_reason" and not (d == "category" and "product" in where)])
        after["by"], word = [dimension], rng.choice(DIMENSIONS[dimension])
        return rng.choice([f"break it down by {word}", f"split that by {word}", f"by {word}", f"per {word} please", f"can I see it by {word}", f"now by {word}", f"which {word} is that mostly"]), ordered(after), before
    if change == "compare" and not set(by) & set(semantic.TIME):
        phrase, how = rng.choice([("compared with last year", "previous_year"), ("versus the same period last year", "previous_year"), ("is that better than last year", "previous_year"), ("compared with the period before", "previous_period"), ("against the previous period", "previous_period")])
        return rng.choice([phrase, f"and {phrase}", f"show that {phrase}"]), after | {"compare": how}, before
    p, start, end, _ = period(rng, known, ("quarter", "month", "year", "relative", "half", "recent"))
    after["from"], after["to"] = start.isoformat(), end.isoformat()
    return rng.choice([f"and{p}", f"what about{p}", f"now{p}", f"same{p}", f"how about{p}", f"do that{p}"]), after, before


def ordered(short):
    keys = ("metrics", "by", "where", "from", "to", "compare", "sort", "top", "why")
    return {k: short[k] for k in keys if short.get(k)}


def documents(rng, known):
    values = known["values"]
    text = rng.choice(DOCUMENTS).format(t=rng.choice(TOPICS), s=rng.choice(values["supplier"]), c=rng.choice(values["category"]), r=rng.choice(values["region"]), x=rng.choice(values["product"]))
    return text, {"documents": True}


def outside(rng, known):
    name, noun = rng.choice(RIVALS), rng.choice([n for m in ("revenue", "units", "orders", "return_rate", "gross_profit", "gross_margin") for n in METRICS[m][0]])
    p = period(rng, known)[0]
    own = name + ("'" if name.endswith("s") else "'s")
    return rng.choice([f"what was {own} {noun}{p}", f"{own} {noun}{p}", f"how is {name} performing{p}", f"{noun} for {name}{p}", f"how much did {name} sell{p}", f"tell me about {own} {noun}{p}", f"what is the {noun} of {name}{p}"]), {"outside": name}


KINDS = {simple: 30, breakdown: 24, compare: 12, why: 10, followup: 14, documents: 7, outside: 5}


def untidy(rng, question, names):
    """Real typing: capitals, question marks and the odd slip."""
    if rng.random() < .12:
        tokens = question.split(" ")
        spots = [i for i, t in enumerate(tokens) if len(t) > 4 and t.isalpha() and t.islower() and t not in names]
        if spots:
            i = rng.choice(spots)
            j = rng.randint(1, len(tokens[i]) - 2)
            tokens[i] = tokens[i][:j] + (tokens[i][j + 1] + tokens[i][j] + tokens[i][j + 2:] if rng.random() < .5 else tokens[i][j + 1:])
            question = " ".join(tokens)
    question = question.lower() if rng.random() < .3 else question[0].upper() + question[1:]
    return question + ("?" if rng.random() < .6 else "")


class Overlap:
    """Refuses a question that shares five words in a row with an evaluation question, once names, dates and numbers are masked."""

    def __init__(self, names):
        self.names = sorted({n.lower() for n in names}, key=len, reverse=True)
        folder = config.HERE / "eval"
        asked = [c.get("question") or c.get("q") for f in ("golden", "holdout", "planner_test") for c in json.loads((folder / f"{f}.json").read_text(encoding="utf-8"))]
        masked = [self.mask(q) for q in asked]
        self.whole, self.runs = {tuple(m) for m in masked}, {run for m in masked for run in self.grams(m)}

    def mask(self, text):
        text = text.lower()
        for name in self.names:
            text = text.replace(name, " # ")
        text = re.sub(r"\b(q[1-4]|\d+|" + "|".join(m.lower() for m in MONTHS) + r")\b", " # ", text)
        return re.sub(r"(# ?)+", "# ", " ".join(re.findall(r"[a-z]+|#", text))).split()

    @staticmethod
    def grams(tokens, size=5):
        return {tuple(tokens[i:i + size]) for i in range(len(tokens) - size + 1)}

    def __call__(self, question):
        tokens = self.mask(question)
        return tuple(tokens) in self.whole or bool(self.grams(tokens) & self.runs)


def write(count, seed):
    rng, rows, seen, dropped = random.Random(seed), [], set(), Counter()
    demo = known_demo(random.Random(0))
    overlap = Overlap(v for values in demo["values"].values() for v in values)
    while len(rows) < count:
        known = known_demo(rng) if rng.random() < .5 else known_invented(rng)
        kind = rng.choices(list(KINDS), list(KINDS.values()))[0]
        question, answer, *before = kind(rng, known)
        question = untidy(rng, " ".join(question.split()), {v.lower() for values in known["values"].values() for v in values})
        if overlap(question):
            dropped["close to an evaluation question"] += 1
            continue
        if (question.lower(), compact.dump(before)) in seen:
            dropped["repeated"] += 1
            continue
        seen.add((question.lower(), compact.dump(before)))
        compact.expand(answer, question, known)       # every training plan must be one the service accepts
        rows.append({"kind": kind.__name__, "messages": compact.prompt(question, known, before[0] if before else None), "answer": compact.dump(answer)})
    return rows, dropped


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--train", type=int, default=4800)
    parser.add_argument("--check", type=int, default=200)
    parser.add_argument("--seed", type=int, default=7)
    options = parser.parse_args()
    folder = config.HERE / "var" / "train"
    for name, count, seed in (("train", options.train, options.seed), ("check", options.check, options.seed + 1)):
        rows, dropped = write(count, seed)
        (folder / f"{name}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        print(name, len(rows), dict(Counter(r["kind"] for r in rows)), "left out:", dict(dropped))


if __name__ == "__main__":
    main()
