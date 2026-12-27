"""Governed metric definitions, and the compiler that turns a request into SQL.

The planner chooses metric and dimension names. This module owns the formulas,
joins and date arithmetic, so "revenue" means one thing in every answer and a
model cannot get a formula wrong.
"""
import calendar
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from insight import access, groups, shop, snapshot, split


@dataclass(frozen=True)
class Metric:
    label: str
    source: str
    sql: str
    unit: str            # currency, percent or count
    meaning: str
    finance: bool = False
    additive: bool = False
    higher_is_better: bool = True


METRICS = {
    "revenue": Metric("Revenue", "sales", "SUM(revenue)", "currency", "Net sales after discounts, before refunds", additive=True),
    "units": Metric("Units sold", "sales", "SUM(quantity)", "count", "Units on completed orders", additive=True),
    "orders": Metric("Orders", "sales", "COUNT(DISTINCT order_id)", "count", "Completed orders"),
    "average_order_value": Metric("Average order value", "sales", "SUM(revenue)/COUNT(DISTINCT order_id)", "currency", "Revenue per completed order"),
    "discount_rate": Metric("Discount rate", "sales", "1.0-SUM(revenue)/SUM(gross_revenue)", "percent", "Share of list value given away", higher_is_better=False),
    "return_rate": Metric("Return rate", "sales", "1.0*SUM(returned_units)/SUM(quantity)", "percent",
                          "Units returned so far, as a share of units sold in the period", higher_is_better=False),
    "gross_profit": Metric("Gross profit", "sales", "SUM(revenue)-SUM(cost)", "currency", "Revenue less product cost", finance=True, additive=True),
    "gross_margin": Metric("Gross margin", "sales", "1.0-SUM(cost)/SUM(revenue)", "percent", "Gross profit as a share of revenue", finance=True),
    "returned_units": Metric("Returned units", "returns", "SUM(quantity)", "count", "Units returned in the period, whenever sold", additive=True, higher_is_better=False),
    "refunds": Metric("Refunds", "returns", "SUM(refund)", "currency", "Value refunded in the period", additive=True, higher_is_better=False),
    "out_of_stock_rate": Metric("Out-of-stock rate", "stock", "SUM(days_out_of_stock)/(7.0*COUNT(*))", "percent",
                                "Share of product-days with nothing on the shelf", higher_is_better=False),
    "revenue_target": Metric("Revenue target", "targets", "SUM(revenue_target)", "currency", "Planned revenue", additive=True),
}
ATTAINMENT = Metric("Target attainment", "targets", "", "percent", "Revenue as a share of target")
# Worked out from two other measures, which may come from different tables.
DERIVED = {"target_attainment": (ATTAINMENT, ("revenue", "revenue_target"), lambda sold, target: (sold or 0) / target if target else None),
           "sales_after_refunds": (Metric("Sales after refunds", "sales", "", "currency", "Revenue less the refunds paid in the same period", additive=True),
                                   ("revenue", "refunds"), lambda sold, back: (sold or 0) - (back or 0))}
NAMES = (*METRICS, *DERIVED)
COMMON = ("month", "quarter", "region", "category")
DAYS = ("day", "week", "weekday")
DIMENSIONS = {
    "sales": (*COMMON, "store", "product", "supplier", "channel", "segment", *DAYS),
    "returns": (*COMMON, "store", "product", "supplier", "channel", "segment", "return_reason", *DAYS),
    "stock": (*COMMON, "store", "product", "supplier"),
    "targets": COMMON,
}
TIME = ("month", "quarter", "week", "day")
STORED_TIME = ("month", "quarter")       # the others are worked out from the date
# A week is named by its Monday.
WORKED_OUT = {"day": "date", "week": "date(date,'weekday 0','-6 days')",
              "weekday": "CASE strftime('%w',date) " + " ".join(f"WHEN '{n}' THEN '{name}'" for n, name in enumerate("Sunday Monday Tuesday Wednesday Thursday Friday Saturday".split())) + " END"}
# Smallest first. An order has one store, channel and segment, so its count adds up
# across those. It can span categories and products, so summaries by category or
# product may count orders only when the answer is for each one separately.
SUMMARIES = {"sales_by_supplier": ("sales", {*STORED_TIME, "region", "supplier"}),
             "sales_by_store": ("sales", {*STORED_TIME, "region", "store", "channel", "segment"}),
             "sales_by_category": ("sales", {*STORED_TIME, "region", "store", "channel", "segment", "category"}),
             "sales_by_product": ("sales", {*STORED_TIME, "region", "category", "product", "supplier"}),
             "returns_by_store": ("returns", {*STORED_TIME, "region", "store", "channel", "segment", "category"}),
             "returns_by_product": ("returns", {*STORED_TIME, "region", "category", "product", "supplier", "return_reason"}),
             "stock_by_month": ("stock", {*STORED_TIME, "region", "category", "store", "product", "supplier"})}
SEPARATE = {"sales_by_supplier": "supplier", "sales_by_category": "category", "sales_by_product": "product"}
COUNT_ORDERS = "COUNT(DISTINCT order_id)"
STORED = {COUNT_ORDERS: "SUM(orders)", "COUNT(*)": "SUM(shelf_weeks)"}      # what the summaries hold instead of a count
# Every formula is built from these, and each adds up across months: an order and a shelf-week have one date.
ADDS_UP = re.compile(r"SUM\(\w+\)|COUNT\(DISTINCT order_id\)|COUNT\(\*\)")
Dimension = Literal["month", "quarter", "region", "category", "store", "product", "supplier", "channel", "segment", "return_reason", "day", "week", "weekday"]


def metric(name):
    return DERIVED[name][0] if name in DERIVED else METRICS[name]


class MetricQuery(BaseModel):
    """What the planner may ask for. Unknown fields and names are rejected."""
    model_config = ConfigDict(extra="forbid")
    metrics: list[Literal[NAMES]] = Field(min_length=1, max_length=4)
    dimensions: list[Dimension] = Field(default_factory=list, max_length=2)
    filters: dict[Dimension, list[str]] = Field(default_factory=dict)
    start: date
    end: date
    compare: Literal["none", "previous_period", "previous_year"] = "none"
    sort: Literal["desc", "asc", "largest_change"] = "desc"
    limit: int = Field(default=20, ge=1, le=100)

    @model_validator(mode="after")
    def coherent(self):
        if self.start > self.end:
            raise ValueError("start must not be after end")
        for source in self.sources():
            unsupported = [d for d in (*self.dimensions, *self.filters) if d not in DIMENSIONS[source]]
            if unsupported:
                raise ValueError(f"{', '.join(unsupported)} is not available for {source} metrics; use {', '.join(DIMENSIONS[source])}")
        return self

    def base_metrics(self):
        names = []
        for name in self.metrics:
            names += DERIVED[name][1] if name in DERIVED else [name]
        return list(dict.fromkeys(names))

    def sources(self):
        return list(dict.fromkeys(METRICS[name].source for name in self.base_metrics()))


_catalogues = {}


def catalogue(path, who):
    """Filter values and date coverage this principal can see in one snapshot."""
    key = (str(path), who.regions)
    if key not in _catalogues:
        if len(_catalogues) > 32:
            _catalogues.clear()
        with closing(access.trusted(path)) as db:
            stored = db.execute("SELECT 1 FROM sqlite_master WHERE name='catalogue'").fetchone()
            if stored:
                _catalogues[key] = stored_catalogue(db, who) | ({"split": path} if str(path).endswith(split.SERVE) else {})
        if not stored:       # a snapshot from before the loader wrote this table
            with closing(access.restricted(path, who)) as db:
                _catalogues[key] = read_catalogue(db)
    return _catalogues[key]


def stored_catalogue(db, who):
    """The same result as read_catalogue without scanning the sales."""
    values = {name: [] for name in Dimension.__args__ if name not in (*TIME, "weekday")}
    dates = []
    everything = who.regions == access.REGIONS
    rows = "1=1" if everything else f"region IN ({','.join('?' * len(who.regions))})"
    for name, value in db.execute(f"SELECT DISTINCT name, value FROM catalogue WHERE {rows} ORDER BY 1, 2", () if everything else who.regions):
        (dates if name in ("first", "last") else values[name]).append(value)
    tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not dates:
        raise access.Denied("Your role covers none of this shop's data")
    return {"shop": shop.read(db), "summaries": {view for view in SUMMARIES if access.VIEWS[view] in tables}, "values": values, "first": date.fromisoformat(min(dates)), "last": date.fromisoformat(max(dates))}


def read_catalogue(db):
    values = {name: [r[0] for r in db.execute(f"SELECT DISTINCT {name} FROM sales ORDER BY 1")]
              for name in ("region", "category", "store", "product", "supplier", "channel", "segment")}
    values["return_reason"] = [r[0] for r in db.execute("SELECT DISTINCT return_reason FROM returns ORDER BY 1")]
    first, last = db.execute("SELECT MIN(date), MAX(date) FROM sales").fetchone()
    return {"shop": shop.DEMO, "values": values, "first": date.fromisoformat(first), "last": date.fromisoformat(last)}


def scope(path, who, question):
    """Regions and stores named in the question: (outside this principal's access, inside it).

    Checked before planning. Dropping an unknown store would answer a question
    about Sydney with the West total, which is worse than refusing.
    """
    if who.regions == access.REGIONS:
        return [], []
    with closing(access.trusted(path)) as db:
        places = {name: region for name, region in db.execute("SELECT store_name, region FROM stores")}
    places |= {f"{region}(?:ern)?": region for region in access.REGIONS}
    named = {(pattern.replace("(?:ern)?", ""), region) for pattern, region in places.items() if re.search(rf"\b{pattern}\b", question, re.I)}
    return sorted(n for n, r in named if r not in who.regions), sorted(n for n, r in named if r in who.regions)


def month_end(day):
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def add_months(day, count):
    index = day.year * 12 + day.month - 1 + count
    year, month = index // 12, index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def comparison_window(start, end, compare):
    """The earlier window. Whole months move by months, so quarters line up."""
    if compare == "previous_year":
        shifted = add_months(end, -12)
        return add_months(start, -12), month_end(shifted) if end == month_end(end) else shifted
    if start.day == 1 and end == month_end(end):
        months = (end.year - start.year) * 12 + end.month - start.month + 1
        return add_months(start, -months), start - timedelta(days=1)
    return start - (end - start) - timedelta(days=1), start - timedelta(days=1)


def summary(source, names, query, start, end, known):
    """A monthly summary that gives exactly the same answer as the rows, if there is one."""
    whole = (start.day == 1 or start <= known["first"]) and (end == month_end(end) or end >= known["last"])
    if not whole or not known.get("summaries"):
        return None
    ordered = any(COUNT_ORDERS in METRICS[n].sql for n in names)
    single = {*query.dimensions, *(name for name, values in query.filters.items() if len(values) == 1)}
    return next((view for view, (origin, columns) in SUMMARIES.items() if origin == source and view in known["summaries"]
                 and {*query.dimensions, *query.filters} <= columns and (not ordered or SEPARATE.get(view) in {None, *single})), None)


def summary_views(who):
    """What a model may query in a split snapshot, where the rows are not in the file it reads."""
    measures = {"sales": "orders, quantity, gross_revenue, revenue, returned_units", "returns": "quantity, refund", "stock": "days_out_of_stock, shelf_weeks"}
    return {view: f"date (first of the month), {', '.join(sorted(columns))}, {measures[source]}" for view, (source, columns) in SUMMARIES.items()} | {
        "targets": "date, month, quarter, region, category, revenue_target"}


def compile_sql(source, names, query, start, end, known):
    formulas = {n: METRICS[n].sql for n in names}
    if view := summary(source, names, query, start, end, known):
        source, start = view, start.replace(day=1)      # summary rows are dated the first of the month
        for count, stored in STORED.items():
            formulas = {n: sql.replace(count, stored) for n, sql in formulas.items()}
    return statement(source, [f"{sql} AS {n}" for n, sql in formulas.items()], query, start, end)


def by_month(source, names, query, start, end, who, known):
    """Rows of a split snapshot: the same query on each month's file, then the parts added up."""
    formulas = [METRICS[n].sql for n in names]
    parts = list(dict.fromkeys(ADDS_UP.findall(" ".join(formulas))))
    sql, params = statement(source, parts, query, start, end)
    count = (end.year - start.year) * 12 + end.month - start.month + 1
    try:
        paths = snapshot.months(known["split"], [add_months(start.replace(day=1), n).isoformat()[:7] for n in range(count)])
    except snapshot.TooMuch as exc:
        raise access.QueryError("That needs every sale over too many months. Ask about fewer months, or whole months with one breakdown") from exc

    def read(path):
        with closing(access.restricted(path, who)) as db:
            return access.run(db, sql, params, access.MAX_GROUPS)
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(read, paths))
    columns = [f"d{n}" for n in range(len(query.dimensions))]
    keys, held = ", ".join(columns), columns + [f"p{n}" for n in range(len(parts))]
    combined = [ADDS_UP.sub(lambda m: f"SUM(p{parts.index(m[0])})", formula) for formula in formulas]
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute(f"CREATE TABLE parts({', '.join(held)})")
        for _, rows, _ in results:
            db.executemany(f"INSERT INTO parts VALUES({', '.join('?' * len(held))})", rows)
        rows = db.execute(f"SELECT {', '.join([*columns, *combined])} FROM parts" + (f" GROUP BY {keys}" if keys else "")).fetchmany(access.MAX_GROUPS + 1)
    return {"sql": sql, "params": params, "files": len(paths)}, [list(r) for r in rows], len(rows) > access.MAX_GROUPS or any(cut for *_, cut in results)


def statement(source, measures, query, start, end):
    dimensions = query.dimensions
    selected = [*(f"{WORKED_OUT[d]} AS {d}" if d in WORKED_OUT else d for d in dimensions), *measures]
    where, params = ["date BETWEEN ? AND ?"], [start.isoformat(), end.isoformat()]
    for name, values in query.filters.items():
        where.append(f"{name} IN ({','.join('?' * len(values))})")
        params += values
    sql = f"SELECT {', '.join(selected)} FROM {source} WHERE {' AND '.join(where)}"
    if dimensions:
        sql += f" GROUP BY {', '.join(str(n) for n in range(1, len(dimensions) + 1))}"
    return sql, params


def execute(db, query, who, known):
    """Run a metric query. Returns a table with its SQL, period and caveats."""
    hidden = [metric(n).label for n in query.metrics if metric(n).finance and not who.finance]
    if hidden:
        raise access.Denied(f"{', '.join(hidden)} is limited to the finance and executive role")
    filters, shown, notes = {}, {}, []
    for name, values in query.filters.items():
        options = {v.lower(): v for v in known["values"].get(name, ())}
        if name == "region":
            outside = [v for v in values if v.title() in access.REGIONS and v.title() not in who.regions]
            if outside:
                raise access.Denied(f"Your access covers {who.scope}, not {', '.join(v.title() for v in outside)}")
        if name in (*TIME, "weekday"):
            raise access.QueryError(f"Use start and end instead of a {name} filter")
        shown[name] = [options.get(v.lower(), v) for v in values]
        for group in [v for v in values if name == "product" and groups.is_group(v)]:
            found = groups.matching(group, known["values"]["product"])
            if not found:
                raise access.QueryError(f'No product has "{group.strip("*")}" in the name')
            notes.append(f'This covers the {len(found)} products with "{group.strip("*")}" in the name.' if len(found) > 1 else f"This covers {found[0]}.")
            values = [v for v in values if v != group] + found
        missing = [v for v in values if v.lower() not in options]
        if missing or not values:
            raise access.QueryError(f"Unknown {name}: {', '.join(missing) or 'empty list'}")
        filters[name] = list(dict.fromkeys(options[v.lower()] for v in values))
    query = query.model_copy(update={"filters": filters})
    start, end = max(query.start, known["first"]), min(query.end, known["last"])
    if start > end:
        raise access.QueryError(f"No data for that period. Data covers {known['first']} to {known['last']}")
    if end < query.end:
        notes.append(f"Data ends on {end}, so this period is incomplete.")
    previous = None
    if query.compare != "none":
        previous = comparison_window(start, end, query.compare)
        if previous[0] < known["first"]:
            notes.append(f"No comparison: data starts on {known['first']}.")
            previous = None

    statements = []

    def fetch(first, last):
        merged = {}
        for source in query.sources():
            names = [n for n in query.base_metrics() if METRICS[n].source == source]
            if known.get("split") and source != "targets" and not summary(source, names, query, first, last, known):
                ran, rows, truncated = by_month(source, names, query, first, last, who, known)
            else:
                sql, params = compile_sql(source, names, query, first, last, known)
                ran, (_, rows, truncated) = {"sql": sql, "params": params}, access.run(db, sql, params, access.MAX_GROUPS)
            statements.append(ran)
            if truncated:      # ranking part of the groups would give a wrong answer, not a partial one
                raise access.QueryError(f"That breakdown has more than {access.MAX_GROUPS:,} groups. Add a filter or use one dimension")
            for row in rows:
                size = len(query.dimensions)
                merged.setdefault(tuple(row[:size]), {}).update(zip(names, row[size:]))
        for values in merged.values():
            for name in set(query.metrics) & set(DERIVED):
                values[name] = DERIVED[name][2](*(values.get(part) for part in DERIVED[name][1]))
        return merged

    current = fetch(start, end)
    timed = any(d in TIME for d in query.dimensions)
    earlier = fetch(*previous) if previous and not timed else {}
    rows = []
    for key in sorted({**current, **earlier}, key=str):
        row = dict(zip(query.dimensions, key))
        for name in query.metrics:
            now, before = current.get(key, {}).get(name), earlier.get(key, {}).get(name)
            if metric(name).additive and earlier:     # absent group means zero sales, not unknown
                now, before = now or 0, before or 0
            row[name] = now
            if earlier:
                row[f"{name}_previous"] = before
                row[f"{name}_change"] = None if now is None or before is None else now - before
        rows.append(row)
    if not timed:
        lead = query.metrics[0]
        rank = f"{lead}_change" if earlier and query.dimensions else lead
        # "largest_change" puts the groups that moved with the overall direction first.
        rising = sum(r[rank] or 0 for r in rows) >= 0 if query.sort == "largest_change" else query.sort == "desc"
        rows.sort(key=lambda r: (r[rank] is None, (r[rank] or 0) * (-1 if rising else 1)))
    totals = {}
    for name in query.metrics:
        if metric(name).additive:
            totals[name] = [sum(r[name] or 0 for r in rows), sum(r.get(f"{name}_previous") or 0 for r in rows) if earlier else None]
    total, limit = len(rows), max(query.limit, 1000) if timed else query.limit      # never cut the latest months off a trend
    ranking = None
    if query.dimensions and not timed:
        ranking = f"{'largest rise' if rising else 'largest fall'} first" if earlier else f"{'highest' if rising else 'lowest'} first"
        ranking = f"All {total} groups were ranked by {metric(query.metrics[0]).label.lower()}, {ranking}. The top {min(total, limit)} are listed."
    if total > limit:
        notes.append(f"Showing {limit} of {total} groups.")
    if all(row[name] is None for row in rows for name in query.metrics):
        raise access.QueryError("No matching records")
    return {"metrics": query.metrics, "dimensions": query.dimensions, "filters": shown, "rows": rows[:limit], "totals": totals, "ranking": ranking,
            "period": [start.isoformat(), end.isoformat()],
            "previous_period": [d.isoformat() for d in previous] if previous and earlier else None,
            "statements": statements, "notes": notes}
