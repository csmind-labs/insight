"""What code can read in a question without a model: dates, product names and words it does not know.

A small model reads intent well and copies facts badly. So the facts are read
here, for every planner, and anything that cannot be read is said, not ignored.
"""
import calendar
import re
from datetime import date, timedelta
from difflib import SequenceMatcher

from insight import groups
from insight.semantic import add_months, comparison_window, month_end

MONTHS = {name.lower(): n for n, name in enumerate(calendar.month_name) if n}
SHORT = {name[:3]: n for name, n in MONTHS.items()} | {"sept": 9}
NUMBERS = {w: n for n, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
MON = rf"(?P<mon>{'|'.join(MONTHS)}|{'|'.join(sorted(SHORT, key=len, reverse=True))})\b\.?"
YEAR = r"(?:,? (?:of |in )?(?P<year>20\d\d)\b)"
DAY = r"(?P<day>[12]\d|3[01]|0?[1-9])(?:st|nd|rd|th)?"
COUNT = rf"(?P<n>\d{{1,2}}|{'|'.join(NUMBERS)})"
# Tried in this order at each place in the text. A month without a year takes one from later in the question.
POINTS = [
    ("iso", r"(?P<year>20\d\d)-(?P<m>\d\d)-(?P<day>\d\d)"),
    ("slash", r"(?P<day>\d{1,2})/(?P<m>\d{1,2})/(?P<year>20\d\d)"),
    ("day", rf"{DAY} (?:of )?{MON}{YEAR}?"),
    ("day", rf"{MON} {DAY}(?!\d){YEAR}?"),
    ("quarter", rf"q(?P<q>[1-4])\b{YEAR}?"),
    ("quarter", r"(?P<year>20\d\d)[- ]?q(?P<q>[1-4])\b"),
    ("quarter", rf"(?P<nth>first|second|third|fourth|final|last|1st|2nd|3rd|4th) quarter{YEAR}"),
    ("half", rf"h(?P<h>[12])\b{YEAR}?"),
    ("half", rf"(?P<nth>first|second|back|last|1st|2nd) (?:half|six months)(?: of)?(?: (?P<this>this|last) year|{YEAR})"),
    ("recent", rf"(?:last|past|previous) {COUNT} (?P<unit>day|week|month|quarter|year)s?\b"),
    ("relative", r"(?P<which>this|current|latest|last|previous) (?:full )?(?P<unit>week|month|quarter|year)\b"),
    ("todate", r"(?:year to date|ytd|so far this year)\b"),
    ("today", r"(?P<which>today|yesterday)\b"),
    ("month", rf"{MON}{YEAR}?"),
    ("year", r"(?P<year>20\d\d)\b"),
]
POINTS = [(kind, re.compile(rf"\b{pattern}")) for kind, pattern in POINTS]
NTH = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "back": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "final": 4, "last": 4}
# "Better than last year" names what to compare with, not the period asked about.
REFERENCE = [("previous_year", r"(?:\b(?:compared?|against|than|versus|vs|with|to|on|from)\W+(?:the |it was )*(?:same \w+ |(?:january|february|march|april|may|june|july|august|september|october|november|december|q[1-4]) )?(?:(?:last|previous|prior) year|a year (?:ago|earlier|before)|(?:12|twelve) months (?:ago|earlier|before)|the year before))|year[- ]on[- ]year|\byoy\b|the year before\b"),
             ("previous_period", r"(?:quarter[- ]on[- ]quarter|month[- ]on[- ]month|week[- ]on[- ]week|\b(?:than|against|versus|vs|with|to|from) (?:the )?(?:(?:previous|prior) (?:quarter|month|week|period)|(?:quarter|month|week|period) before(?: it)?))")]
COMPARING = r"\b(vs|versus|against|than|compar\w+|better|worse|up on|down on)\b"


def plain(question):
    return " ".join(question.lower().replace("?", " ").replace(",", " ").split())


JOINING = ("since", "through", "onwards", "between", "until", "quarter", "month", "months", "first", "second", "third", "fourth", "previous", "before", "period", "against", "compared")


def near(word, targets, least=.8):
    """The target this word is a typing slip of, or None. The first letter is nearly always right."""
    if word in targets:
        return word
    close = [(SequenceMatcher(None, word, t).ratio() + (sorted(word) == sorted(t)), t) for t in targets if t[0] == word[0] and len(word) > 3 and len(t) > 3]
    return max(close)[1] if close and max(close)[0] >= least else None


def spelled(text):
    """The text with slips in month names and date words put right: "agust" is August."""
    def fix(match):
        word = match[0]
        if len(word) > 3 and word not in ("moth", "moths") and word not in ASKING and (known := near(word, JOINING, .88)):
            return known
        if word in MONTHS or word in SHORT or len(word) < 5:
            return word
        return next((name for name in MONTHS if len(name) > 5 and name[0] == word[0] and SequenceMatcher(None, word, name).ratio() >= .85), word)
    return re.sub(r"\b((?:this|last|past|previous|\d+) )moth(s?)\b", r"\1month\2", re.sub(r"[a-z]+", fix, text))


def week_of(day):
    return day - timedelta(days=day.weekday())


def latest_month(last):
    """First day of the last complete month: a month that has only begun is not "last month"."""
    return last.replace(day=1) if last == month_end(last) else add_months(last.replace(day=1), -1)


def resolve(kind, found, last, year):
    """(start, end) of one date expression. ``year`` is used when it names none."""
    part = {k: v for k, v in found.groupdict().items() if v}
    stated = int(part["year"]) if "year" in part else None

    def dated(month):
        return stated or year or (last.year if month <= last.month else last.year - 1)
    if kind in ("iso", "slash"):
        day = date(stated, int(part["m"]), int(part["day"]))
        return day, day
    if kind in ("day", "month"):
        month = MONTHS.get(part["mon"]) or SHORT[part["mon"]]
        first = date(dated(month), month, 1)
        if kind == "month":
            return first, month_end(first)
        day = first.replace(day=int(part["day"]))
        return day, day
    if kind == "quarter":
        q = int(part["q"]) if "q" in part else NTH[part["nth"]]
        first = date(dated(q * 3 - 2), q * 3 - 2, 1)
        return first, month_end(add_months(first, 2))
    if kind == "half":
        half = int(part["h"]) if "h" in part else min(2, NTH[part["nth"]])
        first = date(last.year - (part["this"] == "last") if "this" in part else dated(half * 6 - 5), half * 6 - 5, 1)
        return first, month_end(add_months(first, 5))
    if kind == "recent":
        n = NUMBERS.get(part["n"]) or max(1, int(part["n"]))
        if part["unit"] in ("day", "week"):
            return last - timedelta(days=n * (7 if part["unit"] == "week" else 1) - 1), last
        if part["unit"] == "year":
            return add_months(last, -12 * n) + timedelta(days=1), last
        return add_months(last.replace(day=1), 1 - n * (3 if part["unit"] == "quarter" else 1)), last
    if kind == "todate":
        return date(last.year, 1, 1), last
    if kind == "today":
        day = last - timedelta(days=part["which"] == "yesterday")
        return day, day
    if kind == "year":
        return date(stated, 1, 1), date(stated, 12, 31)
    current = part["which"] in ("this", "current")
    if part["unit"] == "week":
        first = week_of(last) if current or last.weekday() == 6 else week_of(last) - timedelta(days=7)
        return first, min(last, first + timedelta(days=6))
    if part["unit"] == "month":
        first = last.replace(day=1) if current else latest_month(last)
        return first, min(last, month_end(first))
    if part["unit"] == "quarter":
        first = date(last.year, (last.month - 1) // 3 * 3 + 1, 1)
        return (first, last) if current else (add_months(first, -3), first - timedelta(days=1))
    return (date(last.year, 1, 1), last) if current else (date(last.year - 1, 1, 1), date(last.year - 1, 12, 31))


def periods(question, known):
    """([(start, end)], comparison or None): each period the question names, in order.

    An expression this cannot read is left for the planner, so an empty list
    means "none found", not "none given".
    """
    text, last, compare = spelled(plain(question)), known["last"], None
    for name, pattern in REFERENCE:
        if re.search(pattern, text):
            text, compare = re.sub(pattern, " | ", text, count=1), name
            break
    # "10 and 20 june": the first day borrows its month.
    text = re.sub(rf"\b{DAY} (to|and|until|till|-) (?=(\d{{1,2}})(?:st|nd|rd|th)? (?:of )?({'|'.join(MONTHS)}|{'|'.join(SHORT)})\b)", lambda m: f"{m['day']} {m[4]} {m[2]} ", text)
    found, place = [], 0
    while place < len(text):
        hits = [(m.start(), n, kind, m) for n, (kind, pattern) in enumerate(POINTS) if (m := pattern.search(text, place)) and not vague(kind, m, text)]
        if not hits:
            break
        _, _, kind, match = min(hits, key=lambda h: h[:2])
        found.append((kind, match))
        place = match.end()
    result, before = [], 0
    for n, (kind, match) in enumerate(found):
        year = next((int(m["year"]) for _, m in found[n:] if m.groupdict().get("year")), None) or next((int(m["year"]) for _, m in reversed(found[:n]) if m.groupdict().get("year")), None)
        try:
            start, end = resolve(kind, match, last, year)
        except ValueError:       # 31 June
            return [], compare
        lead, between = text[max(0, match.start() - 28):match.start()], text[before:match.start()]
        if kind in ("day", "iso", "slash") and re.search(r"week (?:starting|beginning|commencing|of|from)(?: on)?(?: the)?(?: monday)? $", lead):
            end = start + timedelta(days=6)
        # "Change from May to June" sets two months side by side. "April to June, compared with last year" is one period.
        apart = compare is None and (re.search(r"\b(?:change\w*|gr[eo]w\w*|r[io]se|f[ae]ll|drop\w*|went|improve\w*|difference)\b", text) or "compar" in text and between == " to " and not re.search(r"\bfrom (?:the )?$", text[:found[n - 1][1].start()])) if n else False
        joined = n and re.fullmatch(r" (?:to|until|till|through|-|up to)(?: the)? ", between) and not apart
        spans = n and re.fullmatch(r" and(?: the)? ", between) and re.search(r"(?<!difference )\bbetween (?:the )?$", text[:found[n - 1][1].start()])
        if result and (joined or spans) and result[-1][0] <= end:
            result[-1] = (result[-1][0], end)
        elif re.search(r"\b(?:since|from)(?: the start of| the beginning of| about)? $", lead) and (lead.rstrip().endswith("since") or "since the" in lead or re.match(r" (?:onwards?|on|till now|to date|until now)\b", text[match.end():])):
            result.append((start, last))
        elif re.search(r"\b(?:until|up to)(?: the end of)? $", lead):
            result.append((known["first"], end))
        else:
            result.append((start, end))
        before = match.end()
    return list(dict.fromkeys(result)), compare


def undated(text):
    """The question without its dates or the period it is compared with."""
    for _, pattern in REFERENCE:
        text = re.sub(rf"(?:\bcompared? )?(?:{pattern})", " | ", text)
    for kind, pattern in POINTS:
        text = pattern.sub(lambda m: m[0] if vague(kind, m, text) else " | ", text)
    text = re.sub(r"\b(?:versus|vs|against|to) (?:the |our |its |their )?(?:plan|target|budget)\b", " ", " ".join(text.split()))
    return " ".join(re.sub(r"\b(?:between|from) \|(?: (?:and|to) \|)?|\|(?: (?:vs|versus|against|compared (?:to|with)|than|or|to|and|than in) (?:in )?\|)", " | ", text).split())


def vague(kind, match, text):
    """True for a word that only looks like a date: "may" the verb, or "mar" inside other wording."""
    if kind != "month" or match["year"]:
        return False
    if match["mon"] == "may":
        return not re.search(r"\b(?:in|for|since|during|to|from|of|and|last|vs|versus|than|early|late|between|until|against|before) $", text[:match.start()]) and not re.match(rf" (?:to|through|until|till|and|or|vs|versus|-) (?:{'|'.join(MONTHS)}|{'|'.join(SHORT)})\b", text[match.end():])
    return False


# "And the month before?" means before the last answer, not before today.
EARLIER = r"\b(?:(?:previous|prior|preceding) (?:quarter|month|period|week)|(?:quarter|month|period|week) before)\b"


def earlier(question):
    text = spelled(plain(question))
    return bool(re.search(EARLIER, text)) and not re.search(r"\b(vs|versus|compar\w+|than|against)\b", text) and len(re.findall(r"\b20\d\d\b", text)) == 0


def timing(short, question, known, previous=None):
    """The plan with its dates taken from the question, where code can read them."""
    found, compare = periods(question, known)
    text, short = plain(question), dict(short)
    if previous and earlier(question) and len(found) < 2:
        start, end = comparison_window(date.fromisoformat(previous["from"]), date.fromisoformat(previous["to"]), "previous_period")
        short.pop("compare", None)
        return short | {"from": start.isoformat(), "to": end.isoformat()}
    if short.get("why") or not found and not compare:
        if len(found) == 1:
            short |= {"from": found[0][0].isoformat(), "to": found[0][1].isoformat()}
        elif previous and not found:
            short |= {k: previous[k] for k in ("from", "to")}
        return short
    if compare:
        short["compare"] = compare
    if not found:
        if previous:
            return short | {k: previous[k] for k in ("from", "to")}
        # "Better than last year" is about this year so far.
        return short | ({"from": date(known["last"].year, 1, 1).isoformat(), "to": known["last"].isoformat()} if compare == "previous_year" else {})
    comparing = bool(re.search(COMPARING, text))
    if len(found) == 1 and previous and comparing and not compare and (previous["from"], previous["to"]) != tuple(d.isoformat() for d in found[0]):
        found = [found[0], (date.fromisoformat(previous["from"]), date.fromisoformat(previous["to"]))]       # "compare that to 2010"
    if len(found) == 2:
        early, late = sorted(found)
        short |= {"from": late[0].isoformat(), "to": late[1].isoformat()}
        short.pop("compare", None), short.pop("sort", None)
        aligned = next((how for how in ("previous_year", "previous_period") if comparison_window(*late, how) == early), None)
        if late[0].year - early[0].year == 1 and early == (date(early[0].year, 1, 1), date(early[0].year, 12, 31)) and late[0] == date(late[0].year, 1, 1) and late[1] > known["last"]:
            aligned = None        # a year that has not finished is shown beside the whole of the last one
        return short | ({"compare": aligned} if aligned and early[0] >= known["first"] else {"also": [d.isoformat() for d in early]})
    if len(found) == 1:
        short |= {"from": found[0][0].isoformat(), "to": found[0][1].isoformat()}
    return short


# --- products ------------------------------------------------------------

LONG_CATALOGUE = 100         # a shorter one is shown to the planner whole
# Words that ask, count or describe selling. They never name a product.
ASKING = set("""a about above across add after again all almost also am amount an and any anything apart are around as ask at average away back bad badly be because been before behind being below best better between big biggest both bottom
bought break breakdown bring brings broken brought busiest busy but buy buyer buyers buying buys by came can cash change changed cheapest come comes coming common compare compared comparison cost could count country countries customer customers
data date day days did difference different do does doing done down drop dropped during each earn earned earning earnings else end ended enough even ever every everyone everything everywhere example except explain fall far fast favourite fell few
fewest figure figures find first for from full gave get gets getting give given go goes going gone good goods got great grew grow growing grown growth had half happen happened happening has have having hear help here high higher highest hold how i
if in into is isnt it item items its just keep kept kind know large largest last late lately latest least less let like line lines list little long look looking lot lots love low lower lowest made main make makes making many market me mean money
month monthly months more most mostly moved much my name near need never next no not nothing now number numbers of off often ok okay old on once one ones only open or order ordered ordering orders other our out over overall own part pay people per
percent percentage period place please pls popular possible price prices product products purchase purchased purchases quantity quarter quarterly quarters quick quickly quiet range rank rate really reason reasons recent recently record refund refunded
refunds region regions related report return returned returning returns revenue rise rose run running said sale sales same saw say see seem sell seller sellers selling sells send sent separate share she shift shifted ship shipped shop shopper shoppers
shops should show since single slow slowest small smallest so sold some something spend spending spends spent split start stand still stop strong strongest such sum take taken takes taking takings tell than thanks that the their them then there these
they thing things think this those though through time times to today together told too took top total totals towards trade trading trend trends turn turned turnover two type under unit units until up us use usually value versus very via volume vs
want wanted was way we weak weakest week weekly weeks well went were what whats when where which while who whole whos why will with within without won work worked worse worst worth would year yearly years yes yesterday yet you your aov transaction
transactions basket baskets three four five six seven eight nine ten monday tuesday wednesday thursday friday saturday sunday weekday weekdays weekend online instead previous prior preceding earlier later hows im ive id lets heres theres didnt dont doesnt wasnt werent hot bestseller bestsellers
bestselling came sum summary overview performance perform performed performing business bringing generate generated generates income receive received net gross daily""".split())
MONEY_WORDS = {"pound", "pounds", "dollar", "dollars", "euro", "euros", "quid", "bucks", "gbp", "usd", "eur"}
# Everyday words that are also part of product names: they narrow a product down but do not name one alone.
NARROWING = {groups.plain_word(w) for w in "light sign box set card gift paper pack home house hand print point phone shelf new large small mini little hot long time world place design case bag glass tea".split()} - {"bag", "glass", "tea"}


def quiet(text, known, filters):
    """The question without its dates and the names already read from it."""
    text = spelled(text)
    for name, values in filters.items():
        for value in values if name != "product" else ():
            text = re.sub(rf"\b{re.escape(value.lower())}\b", " | ", text)
    for name in ("region", "store", "supplier", "category"):
        for value in known["values"].get(name, ()):
            if value.lower() in text:
                text = re.sub(rf"\b{re.escape(value.lower())}\b", " | ", text)
    return undated(text)


SLOT = r"\b(?:how many|of|for|on|sell|sold|buy|bought|from|our|are|is|do|did|with) (?:the |our |any |all |more )?(?:\w+ )?"


def product_words(text, count):
    """(words that name a product, words that only narrow one down), as typed, in order."""
    strong, narrow = [], []
    for word in re.findall(r"[a-z0-9]+", text):
        own = groups.plain_word(word)
        if own not in count or len(own) < 3 and not own.isdigit() or word.isdigit() and len(word) > 2:
            continue
        slot = re.search(rf"{SLOT}{word}\b", text) or re.search(rf"\b{word} (?:sales|revenue|orders|units|refunds|returns)\b", text)
        if own in NARROWING or own.isdigit():
            narrow.append(word)
        elif word not in ASKING and own not in ASKING and (count[own] > 1 or slot):
            strong.append(word)
    if not strong:       # "white hanging heart": two or more name words side by side
        typed = [w if groups.plain_word(w) in count and w not in ASKING and groups.plain_word(w) not in ASKING and not w.isdigit() else "" for w in re.findall(r"[a-z0-9|]+", text)]
        strong = [w for n, w in enumerate(typed) if w and (n and typed[n - 1] or n + 1 < len(typed) and typed[n + 1])]
        strong = strong if any(w not in narrow for w in strong) else []
    if strong:       # "regency cakestand": a word used by one product counts when it stands beside a product word
        typed = re.findall(r"[a-z0-9|]+", text)
        narrow += [w for n, w in enumerate(typed) if w not in strong + narrow and groups.plain_word(w) in count and w not in ASKING and groups.plain_word(w) not in ASKING and {*typed[max(0, n - 1):n], *typed[n + 1:n + 2]} & set(strong)]
    if not strong:       # "how much paper did we sell"
        strong = [w for w in narrow if not w.isdigit() and re.search(rf"\b(?:how many|how much|sales of|sold|sell) (?:\w+ )?{w}\b|\b{w} (?:sales|revenue|orders)\b", text)]
    return strong, narrow


def one_product(text, products, ranking):
    """A product name, a *group*, a list to choose from, or None when the text names nothing."""
    count, split = groups.index(products)
    strong, narrow = product_words(text, count)
    if not strong:
        return None
    asked = {groups.plain_word(w) for w in strong}
    said = {groups.plain_word(w) for w in re.findall(r"[a-z0-9]+", text)}
    hits = [(p, own) for p, own in split if asked <= set(own)]
    if not hits:
        return []
    used = list(strong)
    for word in narrow:       # "gin and tonic signs" is the sign, not the mug
        kept = [(p, own) for p, own in hits if groups.plain_word(word) in own]
        if kept and word not in used:
            hits, used = kept, used + [word]
    whole = [(len(own), p) for p, own in hits if {w for w in own if len(w) > 1} <= said]
    if whole and (len(hits) == 1 or not ranking) and sum(size == max(whole)[0] for size, _ in whole) == 1 and max(whole)[0] > 1:
        return max(whole)[1]
    if len(hits) == 1:
        return hits[0][0]
    if len(hits) <= 3 and not ranking:
        return [p for p, _ in hits]
    order = [w for w in dict.fromkeys(re.findall(r"[a-z0-9]+", text)) if w in used]
    return f"*{' '.join(order)}*"


SEASON = r"\b(?:(?:at|over|during|last|this|for|in) )(christmas|xmas|easter|halloween)(?: (?:of )?20\d\d)\b|\b(?:at|over|during|last|this) (christmas|xmas|easter|halloween)\b"


def products(question, known, filters, ranking=False):
    """(filter values, None) or (None, a question to ask back) or (None, None) when no product is named."""
    names = tuple(known["values"].get("product", ()))
    if len(names) <= LONG_CATALOGUE:
        return None, None
    if filters.get("product"):      # named in full
        return filters["product"], None
    if season := re.search(SEASON, plain(question)):
        word = season[1] or season[2]
        return None, f'Do you mean a time or products with "{word}" in the name? For a time, please give the months, such as "November to December 2010".'
    text = quiet(plain(question), known, filters)
    found = one_product(text, names, ranking)
    if found == []:
        parts = [one_product(p, names, ranking) for p in re.split(r"\b(?:vs|versus|or|and|compared (?:to|with)|against|than)\b", text)]
        parts = [p for p in parts if p is not None]
        if len(parts) > 1 and all(isinstance(p, str) for p in parts):
            return parts, None
        strong, _ = product_words(text, groups.index(names)[0])
        near = sorted(names, key=lambda p: -len({groups.plain_word(w) for w in strong} & set(groups.words(p))))[:3]
        return None, f'No product has "{" ".join(strong)}" in its name. Did you mean {" or ".join(near)}?'
    if isinstance(found, list):
        return None, f"Which product do you mean: {', '.join(found)}?"
    return ([found], None) if found else (None, None)


# --- words the app does not know -----------------------------------------

def unknown(question, known, filters, also=frozenset()):
    """The first word that means nothing here, such as "staff" when the data has no staff. None when all are known."""
    count, _ = groups.index(tuple(known["values"].get("product", ())))
    text = quiet(plain(question), known, filters)
    familiar = ASKING | also | MONEY_WORDS | {groups.plain_word(w) for w in ASKING | also}
    for word in re.findall(r"[a-z]{3,}", text):
        own = groups.plain_word(word)
        if own in familiar or word in familiar or own in count or own in NARROWING:
            continue
        if any(len(w) > 3 and w[0] == word[0] and SequenceMatcher(None, word, w).ratio() >= .8 for w in familiar):
            continue
        return word
    return None
