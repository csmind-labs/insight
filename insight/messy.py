"""Messy test data at scale, with an answer key. Run:

    python -m insight.messy make --lines 10000000
    python -m insight.messy check

``make`` writes the CSV files a careless upstream system would send, plus
``errors.parquet``: every planted fault with its file, line number, original
value and written value. ``check`` runs the real loader over the files and
compares what it did with that key, so a fault it misses cannot go unnoticed.

Rows are computed in DuckDB, which spills to disk, so memory does not grow
with the row count. Each value is a hash of the row number and a seed, so the
same options always give the same files.
"""
import argparse
import csv
import json
import shutil
import sqlite3
import time
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import duckdb

from app.services import guard
from insight import config, ingest, snapshot
from insight.synthetic import CATALOGUE, HEADERS, REASONS, REGIONS, STORES

START, DAYS = date(2025, 1, 1), 699       # to 30 November 2026
RESENT = 50_000                           # a repeated row turns up this many rows later
KEYS = {table: HEADERS[table][:count] for table, count in ingest.KEYS.items()}

# (name, column, share of rows, SQL for the written value, condition). A NULL value leaves the field out.
CHANGES = {
    "stores": [("region_alias", "region", 1, "upper(left(region, 1))", "n = 7")],
    "products": [("supplier_misspelt", "supplier", .01, "left(supplier, 2) || substr(supplier, 4)", None),
                 ("category_case", "category", .005, "lower(category)", None),
                 ("name_spacing", "product_name", .01, "'  ' || replace(product_name, ' ', '  ')", None),
                 ("cost_blank", "unit_cost", .002, "''", None)],
    "customers": [("email_blank", "email", .01, "''", None), ("email_malformed", "email", .005, "replace(email, '@', ' at ')", None),
                  ("segment_case", "segment", .005, "upper(segment)", None)],
    "orders": [("date_day_first", "order_date", .006, "strftime(order_date::DATE, '%d/%m/%Y')", None),
               ("date_in_words", "order_date", .002, "strftime(order_date::DATE, '%b %d %Y')", None),
               ("date_compact", "order_date", .002, "replace(order_date, '-', '')", None),
               ("date_blank", "order_date", .001, "''", None),
               ("date_ten_years_out", "order_date", .0005, "'203' || substr(order_date, 4)", None),
               ("status_case", "status", .004, "upper(status)", None), ("status_unknown", "status", .001, "'pending'", None),
               ("channel_alias", "channel", .003, "CASE channel WHEN 'Online' THEN 'web' ELSE 'In-store' END", None),
               ("customer_blank", "customer_id", .006, "''", None), ("customer_unknown", "customer_id", .002, "'X' || customer_id", None),
               ("store_spaces", "store_id", .004, "' ' || store_id || '  '", None)],
    "order_lines": [("quantity_negative", "quantity", .002, "'-' || quantity", None), ("quantity_zero", "quantity", .001, "'0'", None),
                    ("quantity_decimal", "quantity", .003, "quantity || '.0'", None), ("quantity_in_words", "quantity", .0005, "'one'", "quantity = '1'"),
                    ("quantity_times_100", "quantity", .0003, "quantity || '00'", "quantity::INT <= 10"),
                    ("price_with_symbol", "unit_price", .004, "'$' || unit_price", None),
                    ("price_decimal_comma", "unit_price", .002, "replace(unit_price, '.', ',')", None),
                    ("price_blank", "unit_price", .002, "''", None), ("price_nan", "unit_price", .0005, "'NaN'", None),
                    ("price_in_cents", "unit_price", .0003, "(unit_price::DECIMAL(12,2) * 100)::BIGINT::VARCHAR", None),
                    ("product_unknown", "product_id", .002, "'X' || product_id", None), ("product_lower_case", "product_id", .003, "lower(product_id)", None),
                    ("product_hidden_character", "product_id", .003, "left(product_id, 3) || chr(8203) || substr(product_id, 4)", None),
                    ("discount_as_fraction", "discount_pct", .006, "(discount_pct::DOUBLE / 100)::VARCHAR", "discount_pct <> '0'"),
                    ("discount_over_100", "discount_pct", .0005, "'150'", None), ("field_missing", "quantity", .001, "NULL", None)],
    "returns": [("returned_before_sale", "return_date", .003, "(return_date::DATE - 60)::VARCHAR", None),
                ("returned_more_than_sold", "quantity", .003, "'50'", None), ("return_negative", "quantity", .003, "'-1'", None),
                ("reason_free_text", "reason", .01, "lower(left(reason, 6))", None), ("line_unknown", "line_no", .002, "'9'", None)],
    "stock": [("stock_negative", "on_hand", .005, "'-5'", None), ("days_impossible", "days_out_of_stock", .001, "'9'", None)],
}
# An extra row: a plain repeat, or a copy that disagrees with the first one.
COPIES = {
    "customers": [("repeated_row", "customer_id", .003, "customer_id", None), ("same_person_new_id", "customer_id", .01, "'D' || customer_id", None)],
    "orders": [("repeated_row", "order_id", .005, "order_id", None),
               ("conflicting_copy", "status", .001, "CASE status WHEN 'completed' THEN 'cancelled' ELSE 'completed' END", None)],
    "order_lines": [("repeated_row", "order_id", .008, "order_id", None)],
    "returns": [("repeated_row", "return_id", .005, "return_id", None)],
}
# A row that never arrives. Late order headers come in the second batch, after their lines were refused.
DROPS = {"orders": [("header_late", "order_id", .002, "NULL", None)], "order_lines": [("line_lost", "order_id", .002, "NULL", None)]}


def pick(name, options):
    """SQL choosing one of the options evenly. Repeat an option to weight it."""
    return f"[{', '.join(repr(str(o)) for o in options)}][1 + floor(u(n, '{name}') * {len(options)})::INT]"


def connect(root, memory):
    root.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(root / "build.duckdb"))
    for name, value in dict(memory_limit=memory, temp_directory=str(root / "spill"), threads=8, enable_progress_bar=False).items():
        con.execute(f"SET {name}='{value}'")
    return con


def clean_tables(con, lines, stores, products, customers, seed):
    """The correct data, every column as text. Uneven like real trade: few products, stores and customers dominate."""
    con.execute(f"CREATE MACRO u(n, tag) AS (hash(n, tag, {seed}) >> 11)::DOUBLE / 9007199254740992")
    con.execute(f"""CREATE TABLE stores AS SELECT range AS n, printf('S%05d', range) AS store_id,
        {[s[1] for s in STORES]!r}[1 + range % {len(STORES)}] || printf(' %03d', range) AS store_name, {list(REGIONS)!r}[1 + range % 4] AS region FROM range({stores})""")
    items = [(name, category, supplier, price, cost) for category, rows in CATALOGUE.items() for name, supplier, price, cost in rows]
    con.execute("CREATE TABLE items(name TEXT, category TEXT, supplier TEXT, price DOUBLE, cost DOUBLE)")
    con.executemany("INSERT INTO items VALUES(?,?,?,?,?)", items)
    con.execute(f"""CREATE TABLE products AS SELECT n, product_id, product_name, category, supplier, price::VARCHAR AS list_price, (price * cost)::DECIMAL(12,2)::VARCHAR AS unit_cost
        FROM (SELECT r.range AS n, printf('P%06d', r.range) AS product_id, i.name || printf(' %05d', r.range) AS product_name, i.category, i.supplier, i.cost,
              (i.price * (.6 + .8 * u(r.range, 'price')))::DECIMAL(12,2) AS price FROM range({products}) r JOIN items i ON i.rowid = r.range % {len(items)}) ORDER BY n""")
    con.execute(f"""CREATE TABLE customers AS SELECT n, printf('C%07d', n) AS customer_id, {pick('segment', ['Consumer'] * 11 + ['Member'] * 6 + ['Trade'] * 3)} AS segment,
        'customer' || n || '@example.com' AS email FROM (SELECT range AS n FROM range({customers}))""")

    calendar = []       # each day appears in proportion to how busy it is
    for day in (START + timedelta(days=n) for n in range(DAYS)):
        busy = 10 * (1 + .1 * (day - START).days / 365) * (1.25 if day.weekday() >= 5 else 1) * (1.6 if day.month in (11, 12) else 1)
        calendar += [day] * round(busy)
    con.execute("CREATE TABLE calendar AS SELECT unnest(?::DATE[]) AS day", [calendar])
    count = lines // 2      # ten orders in a block share twenty lines, so the total is exact
    con.execute(f"""CREATE TABLE orders AS SELECT n, printf('O%09d', n) AS order_id, day::VARCHAR AS order_date, printf('S%05d', floor(pow(u(n, 'store'), 1.8) * {stores})::INT) AS store_id,
        CASE WHEN u(n, 'channel') < .35 THEN 'Online' ELSE 'Store' END AS channel, printf('C%07d', floor(pow(u(n, 'customer'), 1.5) * {customers})::INT) AS customer_id,
        CASE WHEN u(n, 'status') < .03 THEN 'cancelled' ELSE 'completed' END AS status,
        strftime(day + to_seconds(28800 + (u(n, 'time') * 43200)::BIGINT), '%Y-%m-%dT%H:%M:%S') AS updated_at,
        [1,1,1,1,1,2,2,3,3,5][1 + ((n + hash(n // 10) % 10) % 10)::BIGINT] AS size, u(n, 'later') < .002 AS corrected, u(n, 'later') BETWEEN .002 AND .004 AS replayed
        FROM (SELECT range AS n FROM range({count})) JOIN calendar c ON c.rowid = n * {len(calendar)} // {count} ORDER BY n""")
    con.execute(f"""CREATE TABLE order_lines AS SELECT s.n, s.order_id, s.line_no, p.product_id, s.quantity, p.list_price AS unit_price, s.discount_pct FROM (
          SELECT n, order_id, line_no, floor(pow(u(n, 'product'), 2.5) * {products})::BIGINT AS product,
            CASE WHEN u(n, 'bulk') < .02 THEN 4 + floor(u(n, 'units') * 9) ELSE {pick('units', [1] * 8 + [2] * 2 + [3])}::INT END::INT::VARCHAR AS quantity,
            {pick('discount', [0, 0, 0, 0, 5, 10, 20])} AS discount_pct
          FROM (SELECT n * 8 + line AS n, order_id, line::VARCHAR AS line_no FROM (SELECT n, order_id, unnest(range(1, size + 1)) AS line FROM orders))) s
        JOIN products p ON p.n = s.product ORDER BY s.n""")
    last = START + timedelta(days=DAYS - 1)
    con.execute(f"""CREATE TABLE returns AS SELECT n, printf('R%011d', n) AS return_id, order_id, line_no, least(order_date::DATE + 3 + floor(u(n, 'wait') * 21)::INT, DATE '{last}')::VARCHAR AS return_date,
        '1' AS quantity, {pick('reason', REASONS)} AS reason FROM (SELECT l.n, order_id, l.line_no, o.order_date FROM order_lines l JOIN orders o USING(order_id)
        WHERE o.status = 'completed' AND u(l.n, 'returned') < .05) ORDER BY n""")
    con.execute(f"""CREATE TABLE stock AS SELECT w.range * {stores * 30} + s.n * 30 + k.range AS n, (DATE '{last}' - (7 * (25 - w.range))::INT)::VARCHAR AS week_start, s.store_id,
        printf('P%06d', (k.range * 7 + s.n) % {products}) AS product_id, floor(u(w.range * {stores * 30} + s.n * 30 + k.range, 'shelf') * 60)::INT::VARCHAR AS on_hand,
        CASE WHEN u(w.range * {stores * 30} + s.n * 30 + k.range, 'out') < .06 THEN '1' ELSE '0' END AS days_out_of_stock
        FROM range(26) w, stores s, range({min(30, products)}) k ORDER BY n""")
    con.execute(f"""CREATE TABLE targets AS SELECT row_number() OVER (ORDER BY month, region, category) AS n, month, region, category, '100000' AS revenue_target
        FROM (SELECT DISTINCT strftime(day, '%Y-%m') AS month FROM calendar), (SELECT unnest({list(REGIONS)!r}) AS region), (SELECT DISTINCT category FROM items)""")


def export(con, query, columns, path):
    """Write rows as text we build ourselves, so a row can have the wrong number of fields."""
    fields = ", ".join(f"""CASE WHEN contains({c}, ',') THEN '"' || {c} || '"' ELSE {c} END""" for c in columns)
    con.execute(f"""COPY (SELECT concat_ws(',', {fields}) AS "{','.join(columns)}" FROM {query}) TO '{path.as_posix()}'
        (FORMAT csv, HEADER true, DELIMITER '\t', QUOTE '', ESCAPE '')""")


def soil(con, table, folder, dirt):
    """Plant this table's faults, write its file and add each fault to the answer key. At most one fault a row."""
    columns, edits = HEADERS[table], CHANGES.get(table, [])
    copies, drops = COPIES.get(table, []), DROPS.get(table, [])
    draw, total = "CASE", 0
    for name, _, share, _, condition in edits + copies + drops:
        total += share * dirt
        draw += f" WHEN r < {total} THEN " + (f"CASE WHEN {condition} THEN '{name}' END" if condition else f"'{name}'")
    draw = draw + " END" if total else "NULL::VARCHAR"

    def values(faults):
        """Each column as written, then the original and written value of the faulty one."""
        written = {c: " ".join(["CASE fault", *(f"WHEN '{f[0]}' THEN {f[3]}" for f in faults if f[1] == c), f"ELSE {c} END"])
                   if any(f[1] == c for f in faults) else c for c in columns}
        def of(value):
            return " ".join(["CASE fault", *(f"WHEN '{f[0]}' THEN {value(f)}" for f in faults), "END"]) if faults else "NULL::VARCHAR"
        return ", ".join(f"{written[c]} AS {c}" for c in columns) + f", {of(lambda f: f[1])} AS original, {of(lambda f: f[3])} AS written"

    def names(faults):
        return "(" + ", ".join(repr(f[0]) for f in faults + [("",)]) + ")"
    key = f"concat_ws('|', {', '.join(KEYS[table])})"
    con.execute(f"CREATE TABLE drawn AS SELECT *, {draw} AS fault, {key} AS id FROM (SELECT *, u(n, 'fault {table}') AS r FROM {table})")
    con.execute(f"""CREATE TABLE sent AS SELECT * FROM (
        SELECT n AS place, 0 AS copy, id, CASE WHEN fault NOT IN {names(copies)} THEN fault END AS fault, {values(edits)} FROM drawn WHERE fault IS NULL OR fault NOT IN {names(drops)}
        UNION ALL SELECT n + {RESENT}, 1, id, fault, {values(copies)} FROM drawn WHERE fault IN {names(copies)}) ORDER BY place, copy""")
    export(con, "sent", columns, folder / f"{table}.csv")
    where = " ".join(["CASE fault", *(f"WHEN '{f[0]}' THEN '{f[1]}'" for f in edits + copies + drops), "END"]) if total else "NULL"
    con.execute(f"""INSERT INTO errors SELECT '{table}', rowid + 2, id, fault, {where}, original, written FROM sent WHERE fault IS NOT NULL
        UNION ALL SELECT '{table}', NULL, id, fault, {where}, NULL, NULL FROM drawn WHERE fault IN {names(drops)}""")
    rows = con.execute("SELECT COUNT(*) FROM sent").fetchone()[0]
    if table == "orders":
        con.execute("CREATE TABLE late AS SELECT order_id FROM drawn WHERE fault = 'header_late'")
    con.execute("DROP TABLE drawn; DROP TABLE sent")
    return rows


def manifest(folder, files):
    (folder / "manifest.json").write_text(json.dumps({"batch": folder.name, "files": {f"{t}.csv": {"rows": n} for t, n in files.items()}}))


def make(root, lines=1_000_000, stores=300, products=5000, customers=None, dirt=1.0, seed=11, memory="2GB"):
    """Three batches: messy history, late and corrected orders, and a file whose columns changed."""
    lines = -(-lines // 20) * 20
    shutil.rmtree(root / "landing", ignore_errors=True)
    for leftover in ("build.duckdb", "build.duckdb.wal"):
        (root / leftover).unlink(missing_ok=True)
    folders = [root / "landing" / name for name in ("0001_history", "0002_late", "0003_columns")]
    for folder in folders:
        folder.mkdir(parents=True)
    with closing(connect(root, memory)) as con:
        clean_tables(con, lines, stores, products, customers or max(1000, lines // 50), seed)
        con.execute('CREATE TABLE errors("table" TEXT, line BIGINT, id TEXT, fault TEXT, "column" TEXT, original TEXT, written TEXT)')
        files = {table: soil(con, table, folders[0], dirt) for table in HEADERS}
        manifest(folders[0], files)
        # A correction is newer than the stored order and must win. A replay is older and must not.
        con.execute("""CREATE TABLE second AS SELECT * REPLACE (CASE WHEN corrected OR (replayed AND status = 'completed') THEN 'cancelled' WHEN replayed THEN 'completed' ELSE status END AS status,
            CASE WHEN corrected THEN strftime(updated_at::TIMESTAMP + INTERVAL 5 DAY, '%Y-%m-%dT%H:%M:%S') WHEN replayed THEN strftime(updated_at::TIMESTAMP - INTERVAL 5 DAY, '%Y-%m-%dT%H:%M:%S') ELSE updated_at END AS updated_at)
            FROM orders WHERE ((corrected OR replayed) AND order_id NOT IN (FROM late)) OR (NOT corrected AND NOT replayed AND order_id IN (FROM late)) ORDER BY n""")
        export(con, "second", HEADERS["orders"], folders[1] / "orders.csv")
        manifest(folders[1], {"orders": con.execute("SELECT COUNT(*) FROM second").fetchone()[0]})
        con.execute("CREATE TABLE renamed AS SELECT order_id, line_no, product_id, quantity AS qty, unit_price, discount_pct, 'AUD' AS currency FROM order_lines LIMIT 1000")
        export(con, "renamed", ("order_id", "line_no", "product_id", "qty", "unit_price", "discount_pct", "currency"), folders[2] / "order_lines.csv")
        manifest(folders[2], {"order_lines": 1000})

        con.execute(f"""COPY (SELECT * FROM errors ORDER BY "table", line) TO '{(root / 'errors.parquet').as_posix()}' (FORMAT parquet)""")
        con.execute(f"""COPY (SELECT * FROM (SELECT *, row_number() OVER (PARTITION BY "table", fault ORDER BY line) AS example FROM errors) WHERE example <= 3
            ORDER BY "table", fault, line) TO '{(root / 'examples.csv').as_posix()}' (HEADER)""")
        revenue = dict(con.execute("""SELECT region, SUM(quantity::INT * unit_price::DOUBLE * (1 - discount_pct::DOUBLE / 100)) FROM order_lines JOIN orders USING(order_id)
            JOIN stores USING(store_id) WHERE status = 'completed' AND NOT (corrected AND order_id NOT IN (FROM late)) GROUP BY 1 ORDER BY 1""").fetchall())
        # Before the second batch arrives, so a load of the history alone can be checked too.
        history = dict(con.execute("""SELECT region, SUM(quantity::INT * unit_price::DOUBLE * (1 - discount_pct::DOUBLE / 100)) FROM order_lines JOIN orders USING(order_id)
            JOIN stores USING(store_id) WHERE status = 'completed' GROUP BY 1 ORDER BY 1""").fetchall())
        summary = {"options": dict(lines=lines, stores=stores, products=products, dirt=dirt, seed=seed, duckdb=duckdb.__version__), "rows": files,
                   "faults": con.execute("SELECT COUNT(*) FROM errors").fetchone()[0], "true revenue": revenue, "history revenue": history,
                   "MB": round(sum(p.stat().st_size for p in (root / "landing").rglob("*.csv")) / 1e6)}
    (root / "build.duckdb").unlink()
    shutil.rmtree(root / "spill", ignore_errors=True)
    (root / "summary.json").write_text(json.dumps(summary, indent=2))
    return summary


# --- comparing the loader with the answer key ----------------------------

def verdict(db, table, id, column, original, written):
    """Did a row the loader accepted end up with the right value?"""
    if column in KEYS[table]:
        return "stored right" if written is not None and guard.clean(written) == original else "STORED WRONG"
    row = db.execute(f"SELECT {column} FROM {table} WHERE {' AND '.join(f'{k}=?' for k in KEYS[table])}", id.split("|")).fetchone()
    if not row:
        return "STORED WRONG"
    if row[0] in (None, ingest.UNKNOWN_CUSTOMER, "Unrecognised"):
        return "stored as unknown"
    right = abs(row[0] - float(original)) < 1e-9 if isinstance(row[0], (int, float)) else row[0] == original
    return "stored right" if right else "STORED WRONG"


def check(root):
    """What the normal loader does, then what its row rules do with the 2% limit lifted."""
    result, landing, limit = {}, root / "landing", ingest.MAX_REJECTED
    truth = json.loads((root / "summary.json").read_text())
    trial = root / "trial"
    shutil.rmtree(trial, ignore_errors=True)
    store = snapshot.LocalStore(trial)
    store.batches, store.fetch = lambda: ["0001_history"], lambda batch: landing / batch
    try:
        ingest.ingest(store)
        result["normal load"] = "published"
    except ingest.BatchRejected as exc:
        result["normal load"] = f"refused: {exc}"
    shutil.rmtree(trial, ignore_errors=True)

    work, refused = root / "check.db", root / "refused.csv"
    work.unlink(missing_ok=True)
    with closing(sqlite3.connect(work)) as db, closing(duckdb.connect()) as con:
        # Keep the journal: without it SQLite cannot undo a refused row, and the row stays in the table.
        db.executescript("PRAGMA synchronous=OFF; PRAGMA cache_size=-300000; PRAGMA foreign_keys=ON;" + ingest.SCHEMA)
        def load(batch):
            return ingest.load_tables(db, batch, landing / batch, json.loads((landing / batch / "manifest.json").read_text())["files"])
        ingest.MAX_REJECTED = 1
        try:
            started = time.perf_counter()
            counts = load("0001_history")
            result["seconds"], result["rows"] = round(time.perf_counter() - started), counts
            with refused.open("w", newline="", encoding="utf-8") as file:
                writer = csv.writer(file)
                writer.writerow(("table", "line", "reason"))
                writer.writerows((s.removesuffix(".csv"), n, r) for s, n, r in db.execute("SELECT source, row_number, reason FROM quarantine"))
            con.execute(f"CREATE TABLE refused AS FROM read_csv('{refused.as_posix()}', header=true, columns={{'table': 'TEXT', 'line': 'BIGINT', 'reason': 'TEXT'}})")
            con.execute(f"CREATE TABLE errors AS FROM '{(root / 'errors.parquet').as_posix()}'")
            outcome = defaultdict(Counter)
            for table, fault, line, number in con.execute("""SELECT "table", fault, line IS NULL, COUNT(*) FROM errors e WHERE line IS NULL
                    OR EXISTS(FROM refused r WHERE r."table" = e."table" AND r.line = e.line) GROUP BY ALL""").fetchall():
                outcome[f"{table}.{fault}"]["never arrived" if line else "refused"] += number
            for table, fault, *rest in con.execute("""SELECT "table", fault, id, "column", original, written FROM errors e WHERE line IS NOT NULL
                    AND NOT EXISTS(FROM refused r WHERE r."table" = e."table" AND r.line = e.line)""").fetchall():
                outcome[f"{table}.{fault}"][verdict(db, table, *rest)] += 1
            result["faults"] = {name: dict(outcome[name]) for name in sorted(outcome)}
            result["good rows refused"] = {f"{t}: {r}": n for t, r, n in con.execute("""SELECT "table", CASE WHEN reason = 'unknown reference' THEN 'parent row missing or refused' ELSE reason END, COUNT(*)
                FROM refused r WHERE NOT EXISTS(FROM errors e WHERE r."table" = e."table" AND r.line = e.line) GROUP BY ALL ORDER BY ALL""").fetchall()}

            result["late batch"], result["warnings"] = load("0002_late"), ingest.warnings(db)
            try:
                load("0003_columns")
                result["changed columns"] = "ACCEPTED"
            except ingest.BatchRejected as exc:
                result["changed columns"] = f"refused: {exc}"
        finally:
            ingest.MAX_REJECTED = limit
        found = dict(db.execute("""SELECT region, SUM(quantity * unit_price * (1 - discount_pct / 100.0)) FROM orders CROSS JOIN order_lines USING(order_id)
            JOIN stores USING(store_id) WHERE status = 'completed' GROUP BY 1"""))
        # An impossible unit price or a hundredfold quantity can be recognised by comparing with the price list.
        wrong = db.execute("""SELECT COALESCE(SUM(quantity * unit_price * (1 - discount_pct / 100.0)), 0) FROM order_lines JOIN orders USING(order_id) JOIN products USING(product_id)
            WHERE status = 'completed' AND (unit_price > 10 * list_price OR quantity >= 100)""").fetchone()[0]
    work.unlink()
    refused.unlink()
    true = sum(truth["true revenue"].values())
    result["revenue"] = {"true": round(true), "stored": round(sum(found.values())), "of which hundredfold errors": round(wrong),
                         "good sales missing": round(true - sum(found.values()) + wrong), "by region": {r: [round(v), round(found.get(r, 0))] for r, v in truth["true revenue"].items()}}
    (root / "check.json").write_text(json.dumps(result, indent=2))
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("make", "check"))
    parser.add_argument("--lines", type=int, default=1_000_000)
    parser.add_argument("--dirt", type=float, default=1.0, help="multiplies every error rate; 0 gives clean files")
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--memory", default="2GB")
    parser.add_argument("--root", type=Path, default=config.var_dir() / "messy")
    options = parser.parse_args()
    from insight.scale import Peak
    started = time.perf_counter()
    with Peak() as peak:
        result = make(options.root, options.lines, dirt=options.dirt, seed=options.seed, memory=options.memory) if options.command == "make" else check(options.root)
    print(json.dumps(result | {"total seconds": round(time.perf_counter() - started, 1), "peak MB": peak.mb}, indent=2))


if __name__ == "__main__":
    main()
