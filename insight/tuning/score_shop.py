"""Asks the running service the 40 locked questions about the real shop, and grades the answers.

Expected values come from the raw file through DuckDB, sharing no code with
``retail.clean``. Run: python -m insight.tuning.score_shop --planner local
"""
import argparse
import contextlib
import csv
import io
import json
import os
import sqlite3
import tempfile
import time
from collections import Counter
from pathlib import Path

import duckdb

from insight import access, config, evaluate, service, snapshot, state
from insight.tuning import replies as replies_file

FOLDER = config.HERE / "var" / "train" / "retail"
SAME = {"EIRE": "Ireland", "RSA": "South Africa", "USA": "United States"}
CLEAN = """
CREATE TABLE raw AS SELECT * FROM read_csv('{file}', header=false, columns={{'n':'BIGINT','invoice':'VARCHAR','code':'VARCHAR','product':'VARCHAR','quantity':'BIGINT','t':'TIMESTAMP','price':'DOUBLE','customer':'BIGINT','country':'VARCHAR'}});
CREATE TABLE a AS SELECT *, n <= 525461 AS early, row_number() OVER (PARTITION BY n <= 525461, invoice, code, product, quantity, t, price, customer, country ORDER BY n) AS copy FROM raw;
CREATE TABLE b AS SELECT x.*, upper(x.code) AS item FROM a x WHERE (x.early OR NOT EXISTS (SELECT 1 FROM a y WHERE y.early AND y.t >= '2010-12-01' AND y.invoice=x.invoice AND y.code=x.code AND y.product IS NOT DISTINCT FROM x.product
  AND y.quantity=x.quantity AND y.t=x.t AND y.price=x.price AND y.customer IS NOT DISTINCT FROM x.customer AND y.country=x.country AND y.copy=x.copy))
  AND regexp_matches(upper(x.code), '^(\\d{{5}}|DCGS|PADS$|SP1002$)') AND x.price > 0;
CREATE TABLE c AS SELECT b.* FROM b JOIN (SELECT item, median(price) AS usual FROM b GROUP BY 1) USING (item) WHERE price <= 20*usual;
CREATE TABLE void(n BIGINT);
CREATE TABLE names AS SELECT item, mode(upper(trim(regexp_replace(product, '\\s+', ' ', 'g')))) AS name FROM c WHERE product IS NOT NULL GROUP BY 1;
CREATE VIEW s AS SELECT invoice, c.item AS code, name, quantity, quantity*price AS val, t::DATE AS d, country FROM c LEFT JOIN names USING (item) WHERE quantity > 0 AND n NOT IN (SELECT n FROM void);
CREATE VIEW r AS SELECT invoice, c.item AS code, name, -quantity AS quantity, -quantity*price AS val, t::DATE AS d, country FROM c LEFT JOIN names USING (item) WHERE quantity < 0 AND n NOT IN (SELECT n FROM void);
"""


def voided(db):
    """Sales cancelled later the same day, and their cancellations: replay each customer's day in time order."""
    waiting, day, gone = {}, None, []
    for n, customer, code, quantity, price, t in db.execute("SELECT n, customer, code, quantity, price, t FROM c WHERE customer IS NOT NULL ORDER BY t, quantity < 0, n").fetchall():
        if t.date() != day:
            waiting, day = {}, t.date()
        queue = waiting.setdefault((customer, code, abs(quantity), price), [])
        if quantity > 0:
            queue.append(n)
        elif queue:
            gone += [(n,), (queue.pop(0),)]
    return gone


def truth():
    with tempfile.TemporaryDirectory() as folder, sqlite3.connect(f"file:{(FOLDER / 'retail.db').as_posix()}?mode=ro", uri=True) as raw:
        file = Path(folder) / "raw.csv"
        with file.open("w", newline="", encoding="utf-8") as out:
            csv.writer(out).writerows(raw.execute("SELECT rowid, * FROM lines"))
        db = duckdb.connect()
        db.execute(CLEAN.format(file=file.as_posix()))
        db.executemany("INSERT INTO void VALUES (?)", voided(db))
    return db


def expected(db, sql):
    row = db.execute(sql).fetchone()
    return (None, float(row[0])) if len(row) == 1 else (SAME.get(row[0], row[0]), float(row[1]))


def problems(case, result, db):
    if case["kind"] == "cannot":
        return [] if result["status"] in ("clarify", "no_evidence", "out_of_scope") and "£" not in result["answer"] else [f"answered: {result['status']}"]
    found = []
    for name in ("truth", "also"):
        if name in case:
            label, value = expected(db, case[name])
            if not evaluate.states(result["answer"], label, value):
                found.append(f"expected {label + ' ' if label else ''}{value:,.2f}")
    return found


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--planner", choices=("local", "rules"), required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--again", action="store_true", help="mark the saved answers again without asking anything")
    parser.add_argument("--fresh", action="store_true", help="ask the model again, to measure speed")
    options = parser.parse_args()
    if options.planner == "local" and not options.again and not options.fresh:
        replies_file.remember()
    store = snapshot.LocalStore(config.HERE / "var" / "shops" / "retail")
    version = store.current()[0]
    path, who, db = store.path(version), access.principal("score", ["executive"]), truth()
    with contextlib.closing(access.trusted(path)) as app:
        for kind, table, column in (("sales", "s", "mart_sales"), ("refunds", "r", "mart_returns")):
            ours = app.execute(f"SELECT COUNT(*), SUM({'revenue' if kind == 'sales' else 'refund'}) FROM {column}").fetchone()
            theirs = db.execute(f"SELECT COUNT(*), SUM(val) FROM {table}").fetchone()
            print(f"{kind}: app {ours[0]:,} rows £{ours[1]:,.2f}; raw file {theirs[0]:,} rows £{theirs[1]:,.2f}")
    memory = state.LocalState(Path(tempfile.mkdtemp()) / "state.db")
    os.environ["INSIGHT_PLANNER"] = options.planner
    rows, started = [], time.time()
    saved = config.HERE / "var" / "train" / f"shop-{options.name}.json"
    if options.again:
        rows = [{**row, "problems": problems(row, row, db)} for row in json.loads(saved.read_text(encoding="utf-8"))]
    for case in () if options.again else json.loads((config.HERE / "eval" / "retail_questions.json").read_text(encoding="utf-8")):
        with contextlib.redirect_stdout(io.StringIO()):
            for question in filter(None, (case.get("after"), case["question"])):
                result = service.ask(question, case["id"], who, path, version, memory)
        rows.append({**case, "problems": problems(case, result, db), "answer": result["answer"], "status": result["status"], "planner": result["mode"]["planner"], "ms": result["ms"],
                     "note": next((s.get("fallback") for s in result["trace"] if s.get("fallback")), None)})
    for row in rows:
        if row["problems"]:
            print(f"{row['id']} {row['question']} | {'; '.join(row['problems'])} | [{row['planner']}, {row['status']}] {row['answer'][:170]!r} {row['note'] or ''}")
    kinds = Counter(r["kind"] for r in rows)
    print({k: f"{sum(not r['problems'] for r in rows if r['kind'] == k)}/{n}" for k, n in kinds.items()}, f"all {sum(not r['problems'] for r in rows)}/{len(rows)}", f"{(time.time() - started) / len(rows):.1f} s each")
    saved.write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
