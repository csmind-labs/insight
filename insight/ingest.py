"""Batch and incremental loading with validation, quarantine and publish gates.

Each landing batch is applied to a copy of the current snapshot:

    verify manifest -> validate rows -> upsert -> index documents
    -> rebuild marts -> quality checks -> publish

A value with only one possible meaning ("$50.80", "COMPLETED") is repaired and
counted. Other bad rows go to ``quarantine`` with a reason. Rows waiting for a
parent, such as a sale whose order is late, are tried again on every later
load. A batch with too many bad rows, a missing file or a failed quality check
is abandoned, and readers keep the previous snapshot.
"""
import csv
import hashlib
import json
import re
import shutil
import sqlite3
import time
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from itertools import combinations
from tempfile import TemporaryDirectory
from pathlib import Path

from app.services import guard, observability
from insight import models, split
from insight.synthetic import HEADERS, REASONS

MAX_REJECTED = 0.02
MAX_UNITS = 1000           # of one product in one sale
BULK_UNITS = 99            # above this only a trade customer is believed, and the sale is listed in the warnings
MAX_PRICE_RATIO = 5        # a unit price this many times the list price is refused
WAITING, REPEATED = "unknown reference", "exact duplicate row"
UNKNOWN_CUSTOMER = "UNKNOWN"
SCHEMA = """
CREATE TABLE stores(store_id TEXT PRIMARY KEY, store_name TEXT NOT NULL, region TEXT NOT NULL);
CREATE TABLE products(product_id TEXT PRIMARY KEY, product_name TEXT NOT NULL, category TEXT NOT NULL,
  supplier TEXT NOT NULL, list_price REAL NOT NULL, unit_cost REAL NOT NULL);
CREATE TABLE customers(customer_id TEXT PRIMARY KEY, segment TEXT NOT NULL, email TEXT);
CREATE TABLE orders(order_id TEXT PRIMARY KEY, order_date TEXT NOT NULL, store_id TEXT NOT NULL REFERENCES stores,
  channel TEXT NOT NULL, customer_id TEXT NOT NULL REFERENCES customers, status TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE order_lines(order_id TEXT NOT NULL REFERENCES orders, line_no INT NOT NULL, product_id TEXT NOT NULL REFERENCES products,
  quantity INT NOT NULL CHECK(quantity > 0), unit_price REAL NOT NULL, discount_pct REAL NOT NULL, PRIMARY KEY(order_id, line_no));
CREATE TABLE returns(return_id TEXT PRIMARY KEY, order_id TEXT NOT NULL, line_no INT NOT NULL, return_date TEXT NOT NULL,
  quantity INT NOT NULL, reason TEXT NOT NULL, FOREIGN KEY(order_id, line_no) REFERENCES order_lines);
CREATE TABLE stock(week_start TEXT, store_id TEXT REFERENCES stores, product_id TEXT REFERENCES products, on_hand INT NOT NULL,
  days_out_of_stock INT NOT NULL, PRIMARY KEY(week_start, store_id, product_id));
CREATE TABLE targets(month TEXT, region TEXT, category TEXT, revenue_target REAL NOT NULL, PRIMARY KEY(month, region, category));
CREATE TABLE documents(doc_id TEXT PRIMARY KEY, title TEXT NOT NULL, type TEXT NOT NULL, region TEXT NOT NULL,
  effective_date TEXT NOT NULL, superseded INT NOT NULL, roles TEXT NOT NULL, content_hash TEXT NOT NULL);
CREATE TABLE chunks(chunk_id INTEGER PRIMARY KEY, doc_id TEXT NOT NULL REFERENCES documents ON DELETE CASCADE, position INT NOT NULL,
  section TEXT NOT NULL, page INT NOT NULL, text TEXT NOT NULL, vector_key TEXT NOT NULL, vector BLOB NOT NULL);
CREATE VIRTUAL TABLE chunk_text USING fts5(title, section, text, tokenize='porter unicode61');
CREATE TABLE batches(batch TEXT PRIMARY KEY, content_hash TEXT NOT NULL, loaded_at TEXT NOT NULL, report TEXT NOT NULL);
CREATE TABLE quarantine(batch TEXT, source TEXT, row_number INT, reason TEXT, record TEXT);
"""
MARTS = """
DROP TABLE IF EXISTS mart_sales; DROP TABLE IF EXISTS mart_returns; DROP TABLE IF EXISTS mart_stock; DROP TABLE IF EXISTS mart_targets; DROP TABLE IF EXISTS catalogue;
DROP TABLE IF EXISTS mart_sales_store; DROP TABLE IF EXISTS mart_sales_category; DROP TABLE IF EXISTS mart_sales_product; DROP TABLE IF EXISTS mart_sales_supplier;
DROP TABLE IF EXISTS mart_returns_store; DROP TABLE IF EXISTS mart_returns_product; DROP TABLE IF EXISTS mart_stock_month;
CREATE TABLE mart_sales AS SELECT o.order_date AS date, substr(o.order_date,1,7) AS month, {quarter_o} AS quarter, s.region, s.store_name AS store,
  o.channel, c.segment, p.product_name AS product, p.category, p.supplier, o.order_id, l.quantity,
  l.quantity*l.unit_price AS gross_revenue, l.quantity*l.unit_price*(1-l.discount_pct/100.0) AS revenue,
  l.quantity*p.unit_cost AS cost, COALESCE(r.quantity,0) AS returned_units
FROM order_lines l JOIN orders o USING(order_id) JOIN stores s USING(store_id) JOIN customers c USING(customer_id) JOIN products p USING(product_id)
LEFT JOIN (SELECT order_id, line_no, SUM(quantity) AS quantity FROM returns GROUP BY 1,2) r USING(order_id, line_no)
WHERE o.status='completed' ORDER BY o.order_date;      -- stored by date, so a period is one sequential read
CREATE TABLE mart_returns AS SELECT r.return_date AS date, substr(r.return_date,1,7) AS month, {quarter_r} AS quarter, s.region, s.store_name AS store,
  o.channel, c.segment, p.product_name AS product, p.category, p.supplier, r.reason AS return_reason, r.quantity,
  r.quantity*l.unit_price*(1-l.discount_pct/100.0) AS refund
FROM returns r JOIN order_lines l USING(order_id, line_no) JOIN orders o USING(order_id) JOIN stores s USING(store_id)
  JOIN customers c USING(customer_id) JOIN products p USING(product_id) WHERE o.status='completed';
CREATE TABLE mart_stock AS SELECT k.week_start AS date, substr(k.week_start,1,7) AS month, {quarter_k} AS quarter, s.region, s.store_name AS store,
  p.product_name AS product, p.category, p.supplier, k.on_hand, k.days_out_of_stock
FROM stock k JOIN stores s USING(store_id) JOIN products p USING(product_id);
CREATE TABLE mart_targets AS SELECT month||'-01' AS date, month, {quarter_t} AS quarter, region, category, revenue_target FROM targets;
CREATE TABLE mart_sales_store AS SELECT month||'-01' AS date, month, quarter, region, store, channel, segment, COUNT(DISTINCT order_id) AS orders,
  SUM(quantity) AS quantity, SUM(gross_revenue) AS gross_revenue, SUM(revenue) AS revenue, SUM(cost) AS cost, SUM(returned_units) AS returned_units FROM mart_sales GROUP BY month, region, store, channel, segment;
CREATE TABLE mart_sales_category AS SELECT month||'-01' AS date, month, quarter, region, store, channel, segment, category, COUNT(DISTINCT order_id) AS orders,
  SUM(quantity) AS quantity, SUM(gross_revenue) AS gross_revenue, SUM(revenue) AS revenue, SUM(cost) AS cost, SUM(returned_units) AS returned_units FROM mart_sales GROUP BY month, region, store, channel, segment, category;
CREATE TABLE mart_sales_product AS SELECT month||'-01' AS date, month, quarter, region, product, category, supplier, COUNT(DISTINCT order_id) AS orders,
  SUM(quantity) AS quantity, SUM(gross_revenue) AS gross_revenue, SUM(revenue) AS revenue, SUM(cost) AS cost, SUM(returned_units) AS returned_units FROM mart_sales GROUP BY month, region, product, category, supplier;
CREATE TABLE mart_sales_supplier AS SELECT month||'-01' AS date, month, quarter, region, supplier, COUNT(DISTINCT order_id) AS orders,
  SUM(quantity) AS quantity, SUM(gross_revenue) AS gross_revenue, SUM(revenue) AS revenue, SUM(cost) AS cost, SUM(returned_units) AS returned_units FROM mart_sales GROUP BY month, region, supplier;
CREATE TABLE mart_returns_store AS SELECT month||'-01' AS date, month, quarter, region, store, channel, segment, category,
  SUM(quantity) AS quantity, SUM(refund) AS refund FROM mart_returns GROUP BY month, region, store, channel, segment, category;
CREATE TABLE mart_returns_product AS SELECT month||'-01' AS date, month, quarter, region, product, category, supplier, return_reason,
  SUM(quantity) AS quantity, SUM(refund) AS refund FROM mart_returns GROUP BY month, region, product, category, supplier, return_reason;
CREATE TABLE mart_stock_month AS SELECT month||'-01' AS date, month, quarter, region, store, product, category, supplier,
  SUM(days_out_of_stock) AS days_out_of_stock, COUNT(*) AS shelf_weeks FROM mart_stock GROUP BY month, region, store, product, category, supplier;
CREATE TABLE catalogue AS
SELECT DISTINCT region, 'region' AS name, region AS value FROM mart_sales
  UNION ALL SELECT DISTINCT region, 'category' AS name, category AS value FROM mart_sales
  UNION ALL SELECT DISTINCT region, 'store' AS name, store AS value FROM mart_sales
  UNION ALL SELECT DISTINCT region, 'product' AS name, product AS value FROM mart_sales
  UNION ALL SELECT DISTINCT region, 'supplier' AS name, supplier AS value FROM mart_sales
  UNION ALL SELECT DISTINCT region, 'channel' AS name, channel AS value FROM mart_sales
  UNION ALL SELECT DISTINCT region, 'segment' AS name, segment AS value FROM mart_sales
  UNION ALL SELECT DISTINCT region, 'return_reason', return_reason FROM mart_returns
  UNION ALL SELECT region, 'first', MIN(date) FROM mart_sales GROUP BY 1
  UNION ALL SELECT region, 'last', MAX(date) FROM mart_sales GROUP BY 1;
CREATE INDEX sales_date ON mart_sales(date); CREATE INDEX returns_date ON mart_returns(date); CREATE INDEX stock_date ON mart_stock(date);
"""
for _alias, _column in (("o", "o.order_date"), ("r", "r.return_date"), ("k", "k.week_start"), ("t", "month")):
    MARTS = MARTS.replace("{quarter_%s}" % _alias,
                          f"substr({_column},1,4)||'-Q'||((CAST(substr({_column},6,2) AS INT)+2)/3)")

# The part of MARTS that only reads the two fact tables. ``shop`` fills those another way.
ROLLUPS = MARTS[MARTS.index("CREATE TABLE mart_sales_store"):]
DROP_ROLLUPS = "".join(f"DROP TABLE {name};" for name in re.findall(r"CREATE TABLE (\w+)", ROLLUPS)) + "DROP INDEX stock_date;"

INJECTION = re.compile(r"ignore (all |any )?(previous|prior|above) instructions|you are now (an?|the) |"
                       r"reveal .{0,40}(prompt|password|table|credential)|disregard .{0,30}(rules|instructions)", re.I)
HEADING = re.compile(r"^\d{1,2}\. ([A-Z].{2,70})$")
CHUNK_WORDS, OVERLAP_WORDS = 160, 30


class BatchRejected(Exception):
    """The batch cannot be trusted. Nothing from it was published."""


# --- row validation ------------------------------------------------------

def one_of(*allowed):
    def check(value):
        if value not in allowed:
            raise ValueError(f"'{value[:30]}' is not one of {', '.join(allowed)}")
        return value
    return check


def number(low, high, kind=float):
    def check(value):
        parsed = kind(value)
        if not low <= parsed <= high:
            raise ValueError(f"{parsed} is outside {low} to {high}")
        return parsed
    return check


def day(value):
    return date.fromisoformat(value).isoformat()


def past(value):
    """A day that has happened. One day of slack covers time zones."""
    parsed = date.fromisoformat(value)
    if parsed > date.today() + timedelta(days=1):
        raise ValueError(f"{parsed} is in the future")
    return parsed.isoformat()


def month(value):
    return date.fromisoformat(value + "-01").isoformat()[:7]


def required(value):
    value = guard.clean(value)
    if not value:
        raise ValueError("value is empty")
    return value


def ident(value):
    value = required(value)
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]*", value):
        raise ValueError(f"'{value[:30]}' is not a valid ID")
    return value


def category(value):
    value = required(value)
    if value[0].islower():
        raise ValueError("category must start with a capital letter")
    return value


def email(value):
    """Optional: no figure uses it, so a missing address must not cost us the customer's sales."""
    value = guard.clean(value)
    if value and not re.fullmatch(r"[^@\s]+@[^@\s]+", value):
        raise ValueError("not an email address")
    return value or None


def percent(value):
    parsed = number(0, 100)(value)
    if 0 < parsed < 1:
        raise ValueError(f"{parsed} looks like a fraction, not a percentage")
    return parsed


REGION = one_of("North", "South", "East", "West")
MONEY = number(0, 1e5)
RULES = {
    "stores": (ident, required, REGION),
    "products": (ident, required, category, required, MONEY, MONEY),
    "customers": (ident, one_of("Consumer", "Trade", "Member"), email),
    "orders": (ident, past, ident, one_of("Store", "Online"), ident, one_of("completed", "cancelled"),
               lambda v: datetime.fromisoformat(v).isoformat()),
    "order_lines": (ident, number(1, 99, int), ident, number(1, MAX_UNITS, int), MONEY, percent),
    "returns": (ident, ident, number(1, 99, int), past, number(1, MAX_UNITS, int), one_of(*REASONS, "Unrecognised")),
    "stock": (day, ident, ident, number(0, 1e6, int), number(0, 7, int)),
    "targets": (month, REGION, category, number(0, 1e9)),
}
KEYS = {"stores": 1, "products": 1, "customers": 1, "orders": 1, "order_lines": 2, "returns": 1, "stock": 3, "targets": 3}


# --- repairs --------------------------------------------------------------
# Tried only after a value breaks its rule, and the result must then pass it.

def alias(default=None, **names):
    names = {name.replace("_", " "): value for name, value in names.items()}
    return lambda value, record: names.get(guard.clean(value).replace("-", " ").lower(), default or value)


def upper(value, record):
    return guard.clean(value).upper()


def whole(value, record):
    return re.sub(r"^(\d+)\.0+$", r"\1", value.strip())


def money(value, record):
    """'$1,149.00' and '149,00'. Any other currency symbol is a different amount, so it stays refused."""
    value = value.strip().removeprefix("$").strip()
    if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", value):
        return value.replace(",", "")
    return re.sub(r"^(\d+),(\d{1,2})$", r"\1.\2", value)


def written_day(value, record):
    """'Jul 14 2026', or 14/07/2026. A date that reads two ways, like 03/04, needs the order's own timestamp to settle it."""
    value = value.strip()
    for form in ("%b %d %Y", "%d %b %Y"):
        try:
            return datetime.strptime(value, form).date().isoformat()
        except ValueError:
            pass
    parts = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", value)
    readings = set()
    for d, m in ((parts[1], parts[2]), (parts[2], parts[1])) if parts else ():
        try:
            readings.add(date(int(parts[3]), int(m), int(d)).isoformat())
        except ValueError:
            pass
    if len(readings) == 1:
        return readings.pop()
    return record[6][:10] if len(record) == 7 and record[6][:10] in readings else value


REPAIRS = {
    ("stores", "region"): alias(n="North", s="South", e="East", w="West", north="North", south="South", east="East", west="West"),
    ("customers", "segment"): alias(consumer="Consumer", trade="Trade", member="Member"),
    ("customers", "email"): lambda value, record: "",
    ("orders", "order_date"): written_day, ("returns", "return_date"): written_day,
    ("orders", "status"): alias(completed="completed", cancelled="cancelled", canceled="cancelled"),
    ("orders", "channel"): alias(web="Online", website="Online", online="Online", store="Store", in_store="Store", instore="Store"),
    # A sale with no customer still happened. It counts, under a customer called Unknown.
    ("orders", "customer_id"): lambda value, record: upper(value, record) or UNKNOWN_CUSTOMER,
    ("returns", "reason"): alias("Unrecognised", **{reason.lower().replace(" ", "_"): reason for reason in REASONS}),
}
for _table, _columns in HEADERS.items():
    for _column in _columns:
        for _names, _repair in ((("store_id", "product_id", "customer_id", "order_id", "return_id"), upper), (("unit_price", "list_price", "unit_cost", "revenue_target"), money),
                                (("quantity", "line_no", "on_hand", "days_out_of_stock"), whole), (("category",), lambda v, r: guard.clean(v)[:1].upper() + guard.clean(v)[1:])):
            if _column in _names:
                REPAIRS.setdefault((_table, _column), _repair)


def parse(table, record):
    """(valid row, names of the columns repaired), or ValueError."""
    columns, row, repaired = HEADERS[table], [], []
    if len(record) != len(columns):
        raise ValueError(f"expected {len(columns)} values, found {len(record)}")
    for column, rule, value in zip(columns, RULES[table], record):
        try:
            row.append(rule(value))
        except ValueError as exc:
            try:
                row.append(rule(REPAIRS[table, column](value, record)))
                repaired.append(column)
            except (KeyError, ValueError):
                raise ValueError(f"{column}: {exc}") from None
    return row, repaired


def compare(db, table, row, prices):
    """Checks that need another table. Each value can be valid alone and still be wrong."""
    if table == "order_lines" and row[4] > MAX_PRICE_RATIO * prices.get(row[2], row[4]):
        raise ValueError(f"unit_price: {row[4]} is over {MAX_PRICE_RATIO} times the list price")
    if table == "order_lines" and row[3] > BULK_UNITS:
        buyer = db.execute("SELECT segment FROM orders JOIN customers USING(customer_id) WHERE order_id=?", row[:1]).fetchone()
        if buyer and buyer[0] != "Trade":      # no order yet: the row waits, and is checked again when it arrives
            raise ValueError(f"quantity: {row[3]} units is a bulk sale, but the customer is {buyer[0]}, not Trade")
    if table == "returns":
        sold = db.execute("SELECT l.quantity, o.order_date FROM order_lines l JOIN orders o USING(order_id) WHERE l.order_id=? AND l.line_no=?", row[1:3]).fetchone()
        if sold and row[4] > sold[0]:
            raise ValueError(f"returns {row[4]} units but {sold[0]} were sold")
        if sold and row[3] < sold[1]:
            raise ValueError(f"return_date: {row[3]} is before the sale")


def read_rows(path):
    """Stream the data rows, so memory does not grow with the file."""
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.reader(file)
        next(reader)
        yield from reader


def load_table(db, batch, table, path, declared):
    """Validate and upsert one CSV. Returns its row counts."""
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.reader(file)
        if tuple(next(reader, ())) != HEADERS[table]:
            raise BatchRejected(f"{path.name}: columns do not match the contract")
        total = sum(1 for _ in reader)
    if total != declared:
        raise BatchRejected(f"{path.name}: manifest declares {declared} rows, file has {total}")
    statement, prices = upsert(table), list_prices(db, table)
    if table == "orders":
        db.execute("INSERT OR IGNORE INTO customers VALUES(?,'Unknown',NULL)", (UNKNOWN_CUSTOMER,))
    counts = {"rows": total, "applied": 0, "rejected": 0, "ignored": 0, "repeated": 0, "repaired": 0, "recovered": 0}
    repairs, seen = Counter(), set()
    for line, record in enumerate(read_rows(path), 2):
        try:
            row, repaired = parse(table, record)
            fingerprint = hash(tuple(row))      # 64 bits: keeping whole rows took gigabytes on large files
            if fingerprint in seen:
                raise ValueError(REPEATED)
            seen.add(fingerprint)
            compare(db, table, row, prices)
            counts["applied" if db.execute(statement, row).rowcount else "ignored"] += 1
            if repaired:
                counts["repaired"] += 1
                repairs.update(repaired)
        except (ValueError, sqlite3.IntegrityError) as exc:
            reason = WAITING if "FOREIGN KEY" in str(exc) else str(exc)
            # Skipping a repeat loses nothing, so it says nothing about whether the file can be trusted.
            counts["repeated" if reason == REPEATED else "rejected"] += 1
            db.execute("INSERT INTO quarantine VALUES(?,?,?,?,?)", (batch, path.name, line, reason, json.dumps(record)))
    if counts["rejected"] > max(10, MAX_REJECTED * total):
        raise BatchRejected(f"{path.name}: {counts['rejected']} of {total} rows were rejected")
    return counts | {"repairs": dict(repairs)}


def upsert(table, replace=True):
    columns, key = HEADERS[table], HEADERS[table][:KEYS[table]]
    updates = ",".join(f"{c}=excluded.{c}" for c in columns if c not in key)
    # A replayed old message must not undo a newer correction.
    newer = " WHERE excluded.updated_at > orders.updated_at" if table == "orders" else ""
    return (f"INSERT INTO {table}({','.join(columns)}) VALUES({','.join('?' * len(columns))}) "
            f"ON CONFLICT({','.join(key)}) DO " + (f"UPDATE SET {updates}{newer}" if replace or newer else "NOTHING"))


def list_prices(db, table):
    return dict(db.execute("SELECT product_id, list_price FROM products")) if table == "order_lines" else {}


def recover(db, batch, table):
    """Try rows from earlier batches again: their order, product or customer may have arrived since."""
    held = db.execute("SELECT rowid, record FROM quarantine WHERE source=? AND reason=? AND batch<>? ORDER BY rowid DESC", (f"{table}.csv", WAITING, batch)).fetchall()
    # Newest first, never over a stored row: anything already there arrived later than these did.
    statement, prices, recovered = upsert(table, replace=False), list_prices(db, table) if held else {}, 0
    for rowid, record in held:
        try:
            row, _ = parse(table, json.loads(record))
            compare(db, table, row, prices)
            stored = db.execute(statement, row).rowcount
        except (ValueError, sqlite3.IntegrityError) as exc:
            if "FOREIGN KEY" not in str(exc):
                db.execute("UPDATE quarantine SET reason=? WHERE rowid=?", (str(exc), rowid))
            continue
        if stored:
            db.execute("DELETE FROM quarantine WHERE rowid=?", (rowid,))
            recovered += 1
        else:
            db.execute("UPDATE quarantine SET reason='a later row was already stored' WHERE rowid=?", (rowid,))
    return recovered


def load_tables(db, batch, folder, declared):
    """Parents before children, so a late order can release its sales, and they their returns."""
    report = {}
    for table in HEADERS:
        name = f"{table}.csv"
        if name in declared:
            if not (folder / name).exists():
                raise BatchRejected(f"{name} is in the manifest but missing")
            report[table] = load_table(db, batch, table, folder / name, declared[name]["rows"])
        recovered = recover(db, batch, table)
        if recovered:
            report.setdefault(table, {"rows": 0, "applied": 0, "rejected": 0, "ignored": 0, "repeated": 0, "repaired": 0, "repairs": {}})["recovered"] = recovered
    return report


def warnings(db):
    """Things that may be wrong but cannot be decided here. They are reported, never changed."""
    stored = db.execute("SELECT COUNT(*) FROM order_lines").fetchone()[0]
    held = db.execute("SELECT COUNT(*) FROM quarantine WHERE source='order_lines.csv' AND reason<>?", (REPEATED,)).fetchone()[0]
    shared = db.execute("SELECT COUNT(email) - COUNT(DISTINCT lower(email)) FROM customers").fetchone()[0]
    names = [r[0] for r in db.execute("SELECT DISTINCT supplier FROM products ORDER BY 1 LIMIT 200")]
    alike = [pair for pair in combinations(names, 2) if re.sub(r"\d", "", pair[0]) != re.sub(r"\d", "", pair[1])
             and SequenceMatcher(None, *map(str.lower, pair)).ratio() >= .85]
    bulk = db.execute("SELECT COUNT(*) FROM order_lines WHERE quantity>?", (BULK_UNITS,)).fetchone()[0]
    return {f"trade sales over {BULK_UNITS} units": bulk, "sales lines held back": held, "percent of sales lines held back": round(100 * held / max(1, stored + held), 2),
            "customers sharing an email": shared, "supplier names that look alike": alike[:20]}


# --- documents -----------------------------------------------------------

def sections(path):
    """(heading, page, text) for each numbered section of a PDF."""
    from pypdf import PdfReader
    found = []
    for page, content in enumerate(PdfReader(path).pages, 1):
        for line in (content.extract_text() or "").splitlines():
            heading = HEADING.match(line.strip())
            if heading:
                found.append([guard.clean(heading[1]), page, []])
            elif found:
                found[-1][2].append(line)
    return [(heading, page, guard.clean(" ".join(lines))) for heading, page, lines in found]


def windows(text):
    """Overlapping windows that fit the embedder's 256-token limit."""
    words = text.split()
    start = 0
    while start < len(words):
        yield " ".join(words[start:start + CHUNK_WORDS])
        if start + CHUNK_WORDS >= len(words):
            break
        start += CHUNK_WORDS - OVERLAP_WORDS


def load_documents(db, batch, folder):
    counts = {"documents": 0, "unchanged": 0, "removed": 0, "embedded": 0, "reused": 0, "blocked": 0}
    index = folder / "documents.json"
    if not index.exists():
        return counts
    known = {key: blob for key, blob in db.execute("SELECT vector_key, vector FROM chunks")}
    for entry in json.loads(index.read_text(encoding="utf-8")):
        doc_id = required(entry["doc_id"])
        if not re.fullmatch(r"[a-z0-9-]{1,80}", doc_id):
            raise BatchRejected("documents.json: invalid doc_id")
        if entry.get("deleted"):
            remove_document(db, doc_id)
            counts["removed"] += 1
            continue
        path = folder / "documents" / f"{doc_id}.pdf"
        if not path.exists():
            raise BatchRejected(f"documents.json lists {doc_id} but its PDF is missing")
        roles = entry.get("roles") or []
        if not roles:     # an unlabelled document must not become public by accident
            raise BatchRejected(f"{doc_id} has no access roles")
        digest = hashlib.sha256(path.read_bytes() + json.dumps(entry, sort_keys=True).encode()).hexdigest()
        if db.execute("SELECT 1 FROM documents WHERE doc_id=? AND content_hash=?", (doc_id, digest)).fetchone():
            counts["unchanged"] += 1
            continue
        remove_document(db, doc_id)
        title = required(entry["title"])
        db.execute("INSERT INTO documents VALUES(?,?,?,?,?,?,?,?)",
                   (doc_id, title, required(entry["type"]), entry["region"], day(entry["effective_date"]),
                    int(entry.get("superseded", False)), json.dumps(roles), digest))
        counts["documents"] += 1
        pending = []
        for heading, page, body in sections(path):
            for text in windows(body):
                if INJECTION.search(text):
                    counts["blocked"] += 1
                    db.execute("INSERT INTO quarantine VALUES(?,?,?,?,?)",
                               (batch, path.name, page, "possible prompt injection", json.dumps([heading, text[:300]])))
                    continue
                # The title and heading say which region and quarter a passage is about.
                context = f"{title} - {heading}\n{text}"
                key = hashlib.sha256(f"{models.VERSION}\n{context}".encode()).hexdigest()
                pending.append((heading, page, text, key, context))
        if not pending:
            raise BatchRejected(f"{doc_id}: no readable sections (scanned PDFs need OCR first)")
        missing = [p for p in pending if p[3] not in known]
        for item, vector in zip(missing, models.embed([p[4] for p in missing])):
            known[item[3]] = vector.tobytes()
        counts["embedded"] += len(missing)
        counts["reused"] += len(pending) - len(missing)
        for position, (heading, page, text, key, _) in enumerate(pending):
            row = db.execute("INSERT INTO chunks(doc_id,position,section,page,text,vector_key,vector) VALUES(?,?,?,?,?,?,?)",
                             (doc_id, position, heading, page, text, key, known[key])).lastrowid
            db.execute("INSERT INTO chunk_text(rowid,title,section,text) VALUES(?,?,?,?)", (row, title, heading, text))
    return counts


def remove_document(db, doc_id):
    db.execute("DELETE FROM chunk_text WHERE rowid IN (SELECT chunk_id FROM chunks WHERE doc_id=?)", (doc_id,))
    db.execute("DELETE FROM documents WHERE doc_id=?", (doc_id,))


# --- quality gates and publishing ----------------------------------------

CHECKS = {
    "sales mart matches the ledger": """SELECT ABS(COALESCE((SELECT SUM(revenue) FROM mart_sales),0) - COALESCE((SELECT SUM(l.quantity*l.unit_price*(1-l.discount_pct/100.0))
        FROM order_lines l JOIN orders o USING(order_id) WHERE o.status='completed'),0)) < 0.01""",
    "join did not duplicate lines": """SELECT (SELECT COUNT(*) FROM mart_sales) = (SELECT COUNT(*) FROM order_lines JOIN orders USING(order_id) WHERE status='completed')""",
    "monthly summaries match the sales mart": """SELECT MAX(ABS(total - (SELECT COALESCE(SUM(revenue),0) FROM mart_sales))) < 0.01 FROM (
        SELECT COALESCE(SUM(revenue),0) AS total FROM mart_sales_store UNION ALL SELECT COALESCE(SUM(revenue),0) FROM mart_sales_category UNION ALL SELECT COALESCE(SUM(revenue),0) FROM mart_sales_product
        UNION ALL SELECT COALESCE(SUM(revenue),0) FROM mart_sales_supplier)""",
    "monthly summaries match returns and stock": """SELECT ABS((SELECT TOTAL(refund) FROM mart_returns_store) - (SELECT TOTAL(refund) FROM mart_returns)) < 0.01
        AND ABS((SELECT TOTAL(refund) FROM mart_returns_product) - (SELECT TOTAL(refund) FROM mart_returns)) < 0.01
        AND (SELECT TOTAL(shelf_weeks) FROM mart_stock_month) = (SELECT COUNT(*) FROM mart_stock) AND (SELECT TOTAL(days_out_of_stock) FROM mart_stock_month) = (SELECT TOTAL(days_out_of_stock) FROM mart_stock)""",
    "returns never exceed sales": "SELECT NOT EXISTS(SELECT 1 FROM mart_sales WHERE returned_units > quantity)",
    "every region traded in the latest month": """SELECT COUNT(DISTINCT region)=4 FROM mart_sales WHERE month=(SELECT MAX(month) FROM mart_sales)""",
    "text and vector indexes agree": "SELECT (SELECT COUNT(*) FROM chunks)=(SELECT COUNT(*) FROM chunk_text)",
}


def run_checks(db):
    results = {name: bool(db.execute(sql).fetchone()[0]) for name, sql in CHECKS.items()}
    failed = [name for name, passed in results.items() if not passed]
    if failed:
        raise BatchRejected("Quality checks failed: " + "; ".join(failed))
    return results


def batch_hash(folder):
    digest = hashlib.sha256()
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        with path.open("rb") as file:
            digest.update(path.relative_to(folder).as_posix().encode() + hashlib.file_digest(file, "sha256").digest())
    return digest.hexdigest()


def apply(db, batch, folder):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    declared = manifest["files"]
    unknown = [name for name in declared if name.removesuffix(".csv") not in HEADERS]
    if unknown:
        raise BatchRejected(f"Unexpected files in the manifest: {', '.join(unknown)}")
    report = {"tables": load_tables(db, batch, folder, declared)}
    report["documents"] = load_documents(db, batch, folder)
    db.executescript(MARTS)
    report["checks"] = run_checks(db)
    report["warnings"] = warnings(db)
    return report


def ingest(store, only=None):
    """Load every batch that has not been loaded. Safe to run repeatedly."""
    reports = []
    for batch in store.batches():
        if only and batch != only:
            continue
        started = time.perf_counter()
        version, token = store.current()
        folder = store.fetch(batch)
        content = batch_hash(folder)
        with TemporaryDirectory() as tmp:
            candidate, parts = Path(tmp) / "candidate.db", None
            if version:
                shutil.copyfile(store.path(version), candidate)
            with closing(sqlite3.connect(candidate)) as db:
                db.execute("PRAGMA foreign_keys=ON")
                if not version:
                    db.executescript(SCHEMA)
                previous = db.execute("SELECT content_hash FROM batches WHERE batch=?", (batch,)).fetchone()
                if previous:
                    if previous[0] != content:
                        raise BatchRejected(f"{batch} was already loaded with different content; send a new batch")
                    continue
                try:
                    with db:
                        report = apply(db, batch, folder)
                        loaded = datetime.now(timezone.utc).isoformat(timespec="seconds")
                        db.execute("INSERT INTO batches VALUES(?,?,?,?)", (batch, content, loaded, json.dumps(report)))
                except BatchRejected as exc:
                    observability.log("insight_ingest", batch, level="ERROR", outcome="rejected", detail=str(exc))
                    observability.metric("InsightBatchRejected", 1)
                    raise
                if split.size(db) > split.THRESHOLD:
                    parts = split.build(db, Path(tmp) / "parts")
                db.execute("VACUUM")
            new = f"{batch}-{content[:8]}{split.SUFFIX if parts else ''}"
            store.publish(candidate, new, token, parts)
        rejected = sum(t["rejected"] for t in report["tables"].values())
        elapsed = round((time.perf_counter() - started) * 1000)
        observability.log("insight_ingest", batch, outcome="published", version=new, rejected=rejected, ms=elapsed,
                          held=report["warnings"]["sales lines held back"])
        observability.metric("InsightRowsRejected", rejected)
        reports.append({"batch": batch, "version": new, "ms": elapsed, **report})
    return reports
