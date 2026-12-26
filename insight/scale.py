"""Load and concurrency test. Run: python -m insight.scale --lines 1000000

Builds a large retailer in a temporary folder, loads it through the real
ingestion path, checks the totals against an independent sum, then measures
queries, document search and many users at once. No model and no AWS: it finds
the limits of this code, not of a provider or an account.
"""
import argparse
import contextlib
import csv
import io
import json
import random
import shutil
import sqlite3
import statistics
import tempfile
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import psutil

from insight import access, ingest, models, planner, retrieval, semantic, service, snapshot, split, state
from insight.synthetic import CATALOGUE, HEADERS, REASONS, REGIONS

# What template.yaml gives each function.
LIMITS = {"loader seconds": 600, "loader memory MB": 1769, "loader disk MB": 6144, "api memory MB": 1769, "api disk MB": 3072, "answer seconds": 24}
START, DAYS = date(2025, 1, 1), 699       # to 30 November 2026
WHO = access.principal("scale", ["executive"])
QUERIES = {
    "total, one quarter": dict(metrics=["revenue"], start="2026-07-01", end="2026-09-30", compare="previous_year"),
    "by region, two years": dict(metrics=["revenue", "orders"], dimensions=["region"], start="2025-01-01", end="2026-11-30"),
    "by product, one quarter": dict(metrics=["revenue"], dimensions=["product"], start="2026-07-01", end="2026-09-30", limit=10),
    "by store and category, year on year": dict(metrics=["revenue"], dimensions=["store", "category"], start="2026-01-01", end="2026-09-30", compare="previous_year", sort="asc"),
    "monthly trend": dict(metrics=["revenue"], dimensions=["month"], start="2025-01-01", end="2026-11-30"),
    "orders by category, two years": dict(metrics=["orders"], dimensions=["category"], start="2025-01-01", end="2026-11-30"),
    "worst case: orders by supplier, two years": dict(metrics=["orders"], dimensions=["supplier"], start="2025-01-01", end="2026-11-30"),
    "part of a month, by region": dict(metrics=["revenue"], dimensions=["region"], start="2026-09-10", end="2026-09-24"),
    "stock-outs by category": dict(metrics=["out_of_stock_rate"], dimensions=["category"], start="2026-07-01", end="2026-09-30"),
}
QUESTIONS = ("What was revenue in Q3 2026?", "Why did West electronics revenue fall in Q3 2026?", "Revenue by region in Q2 2026",
             "Which products had the highest return rate in Q3 2026?", "What is the returns policy?", "Compare online and in-store revenue in Q3 2026")


class Peak:
    """Highest memory of this process while the block runs. Stops the test before the machine runs out."""

    def __enter__(self):
        self.process, self.high, self.done = psutil.Process(), 0, threading.Event()
        self.base = self.process.memory_info().rss
        self.thread = threading.Thread(target=self.watch, daemon=True)
        self.thread.start()
        return self

    def watch(self):
        while not self.done.wait(.05):
            self.high = max(self.high, self.process.memory_info().rss)
            if psutil.virtual_memory().available < 700 << 20:
                print("STOPPED: this machine is nearly out of memory", flush=True)
                import os
                os._exit(3)

    def __exit__(self, *_):
        self.done.set()
        self.thread.join()
        self.mb = round(self.high / 1e6)


def write(folder, tables):
    folder.mkdir(parents=True)
    files = {}
    for name, rows in tables.items():
        with (folder / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(HEADERS[name])
            count = 0
            for row in rows:
                writer.writerow(row)
                count += 1
        files[f"{name}.csv"] = {"rows": count}
    (folder / "manifest.json").write_text(json.dumps({"batch": folder.name, "files": files}))


def generate(root, lines, stores, products, customers):
    """Two batches: history, then a day of new orders. Returns the expected net revenue per region."""
    rng = random.Random(5)
    shops = [(f"S{n:05d}", f"Store {n:05d}", REGIONS[n % 4]) for n in range(stores)]
    goods = []
    for n in range(products):
        category = tuple(CATALOGUE)[n % len(CATALOGUE)]
        price = round(rng.uniform(20, 400), 2)
        goods.append((f"P{n:06d}", f"{category} Item {n:06d}", category, f"Supplier {n % max(10, products // 50):04d}", price, round(price * .5, 2)))
    expected, days = defaultdict(float), [(START + timedelta(days=n)).isoformat() for n in range(DAYS)]

    def trade(first, count, dates):
        """Order rows and their lines. Two lines an order, so ids stay simple."""
        orders, items, back = [], [], []
        for n in range(first, first + count):
            shop, day, status = rng.choice(shops), rng.choice(dates), "cancelled" if rng.random() < .02 else "completed"
            orders.append((f"O{n:09d}", day, shop[0], "Online" if rng.random() < .3 else "Store", f"C{rng.randrange(customers):07d}", status, f"{day}T20:00:00"))
            for line in (1, 2):
                product, quantity, discount = rng.choice(goods), rng.randint(1, 3), rng.choice((0, 0, 0, 10, 20))
                items.append((f"O{n:09d}", line, product[0], quantity, product[4], discount))
                if status == "completed":
                    expected[shop[2]] += quantity * product[4] * (1 - discount / 100)
                if rng.random() < .05:
                    back.append((f"R{n:09d}{line}", f"O{n:09d}", line, day, 1, rng.choice(REASONS)))
        return {"orders": orders, "order_lines": items, "returns": back}

    weeks = [(START + timedelta(days=n)).isoformat() for n in range(DAYS - 126, DAYS, 7)]
    shelf = max(1, lines // 4 // (len(weeks) * stores))
    months = sorted({d[:7] for d in days})
    history = {
        "stores": shops, "products": goods, "customers": ((f"C{n:07d}", ("Consumer", "Trade", "Member")[n % 3], f"c{n}@example.com") for n in range(customers)),
        **trade(0, lines // 2, days[:-1]),
        "stock": ((week, shop[0], goods[(k * 7 + int(shop[0][1:])) % products][0], rng.randint(0, 60), rng.choice((0, 0, 0, 1)))
                  for week in weeks for shop in shops for k in range(min(shelf, products))),
        "targets": ((m, r, c, 100000) for m in months for r in REGIONS for c in CATALOGUE)}
    write(root / "landing" / "0001_history", history)
    del history
    write(root / "landing" / "0002_day", trade(lines, max(1000, lines // 2 // DAYS), days[-1:]))
    return expected


def add_passages(path, count):
    """Fill the document index directly. Vectors are random: this measures speed, not relevance."""
    rng = np.random.default_rng(3)
    vocabulary = "stock supply delay returns policy store region review product customer discount approval freight quality margin plan quarter supplier team report".split()
    with closing(sqlite3.connect(path)) as db, db:
        for n in range(max(1, count // 10)):
            db.execute("INSERT INTO documents VALUES(?,?,?,?,?,0,?,?)", (f"d{n}", f"Review {n}", "business_review", "ALL", "2026-10-01", '["ALL"]', str(n)))
        vectors = rng.normal(size=(count, models.DIMENSION)).astype(np.float32)
        vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
        for n in range(count):
            text = " ".join(rng.choice(vocabulary, 60))
            row = db.execute("INSERT INTO chunks(doc_id,position,section,page,text,vector_key,vector) VALUES(?,?,?,1,?,?,?)",
                             (f"d{n // 10 % max(1, count // 10)}", n, "Stock and supply", text, str(n), vectors[n].tobytes())).lastrowid
            db.execute("INSERT INTO chunk_text(rowid,title,section,text) VALUES(?,?,?,?)", (row, "Review", "Stock and supply", text))


def spread(samples):
    ordered = sorted(samples)
    return {"p50 ms": round(statistics.median(ordered) * 1000), "p95 ms": round(ordered[min(len(ordered) - 1, int(len(ordered) * .95))] * 1000)}


def timed(work, times):
    samples = []
    for _ in range(times):
        started = time.perf_counter()
        work()
        samples.append(time.perf_counter() - started)
    return spread(samples)


def quiet(work):
    with contextlib.redirect_stdout(io.StringIO()):
        return work()


def crowd(path, users, seconds):
    """Many users asking at once through the whole graph, with rules in place of the model."""
    memory, stop = state.LocalState(Path(tempfile.mkdtemp()) / "state.db"), time.perf_counter() + seconds
    outcomes, samples = Counter(), []

    def user(number):
        who, n = access.principal(f"user{number}", ["executive"]), number
        while time.perf_counter() < stop:
            started = time.perf_counter()
            try:
                result = service.ask(QUESTIONS[n % len(QUESTIONS)], f"t{n}", who, path, "scale", memory, llm=False)
                outcomes[result["status"]] += 1
                outcomes["evidence failed"] += sum(e["status"] == "failed" for e in result["evidence"])
            except Exception as exc:
                outcomes[f"error {type(exc).__name__}"] += 1
            samples.append(time.perf_counter() - started)
            n += 1
    with ThreadPoolExecutor(users) as pool:
        list(pool.map(user, range(users)))
    return {"users": users, "answers per second": round(len(samples) / seconds, 1), **spread(samples), **outcomes}


ROW_QUERIES = {      # no summary has these, so a split snapshot reads its monthly files
    "product by channel, one quarter": dict(metrics=["revenue", "orders"], dimensions=["product", "channel"], start="2026-07-01", end="2026-09-30", limit=100),
    "part of a month, year on year": dict(metrics=["revenue", "orders"], dimensions=["store"], start="2026-09-10", end="2026-09-24", compare="previous_year"),
    "all rows: supplier by channel, two years": dict(metrics=["orders"], dimensions=["supplier", "channel"], start="2025-01-01", end="2026-11-30"),
}


def compare(root):
    """One landing batch loaded whole, then split. Both must give the same answers. Run: python -m insight.scale --compare FOLDER

    FOLDER holds clean files: python -m insight.messy make --dirt 0 --lines 10000000 --root FOLDER
    """
    def show(name, value):
        print(f"{name}: {json.dumps(value)}", flush=True)
    store, truth = snapshot.LocalStore(root), json.loads((root / "summary.json").read_text())
    if not store.current()[0]:
        threshold, split.THRESHOLD = split.THRESHOLD, 1 << 60
        with Peak() as peak:
            report, = quiet(lambda: ingest.ingest(store, only="0001_history"))
        split.THRESHOLD = threshold
        show("load as one file", {"seconds": round(report["ms"] / 1000), "rows": sum(t["rows"] for t in report["tables"].values()), "peak MB": peak.mb})
    whole = store.path(store.current()[0])
    folder, copy = store.snapshots / f"{whole.stem}{split.SUFFIX}", root / "copy.db"
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copyfile(whole, copy)
    started = time.perf_counter()
    with Peak() as peak, closing(sqlite3.connect(copy)) as db:
        split.build(db, folder)
    copy.unlink()
    serve, months = folder / split.SERVE, [p.stat().st_size / 1e6 for p in folder.glob("????-??.db")]
    show("split", {"seconds": round(time.perf_counter() - started), "peak MB": peak.mb, "one file MB": round(whole.stat().st_size / 1e6), "small file MB": round(serve.stat().st_size / 1e6),
                   "monthly files": len(months), "largest month MB": round(max(months)), "all months MB": round(sum(months))})

    def run(path, fields):
        known = semantic.catalogue(path, WHO)
        with closing(access.restricted(path, WHO)) as db:
            return semantic.execute(db, semantic.MetricQuery(**fields), WHO, known)

    def measure(path, fields):
        try:
            return run(path, fields), timed(lambda: run(path, fields), 5)["p50 ms"]
        except access.QueryError as exc:
            return None, f"FAILED: {exc}"
    for name, fields in {**QUERIES, **ROW_QUERIES}.items():
        (one, before), (other, after) = measure(whole, fields), measure(serve, fields)
        same = None
        if one and other:
            wanted = fields["metrics"][0]
            same = len(one["rows"]) == len(other["rows"]) and all(abs((a[wanted] or 0) - (b[wanted] or 0)) <= 1e-9 * abs(a[wanted] or 1) for a, b in zip(one["rows"], other["rows"]))
        show(name, {"one file ms": before, "split ms": after, "same answer": same, "monthly files read": sum(s.get("files", 0) for s in other["statements"]) if other else None})
    found = {r["region"]: r["revenue"] for r in run(serve, dict(metrics=["revenue"], dimensions=["region"], start="2025-01-01", end="2026-11-30"))["rows"]}
    show("largest error against the generator's own totals, in dollars", max(abs(found[r] - v) for r, v in truth["history revenue"].items()))
    add_passages(serve, 5000)
    for users in (1, 10):
        with Peak() as peak:
            result = quiet(lambda: crowd(serve, users, 8))
        show("whole questions on the split", result | {"peak MB": peak.mb})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--compare", type=Path)
    for name, default in dict(lines=200_000, stores=300, products=5000, customers=100_000, passages=5000, seconds=8).items():
        parser.add_argument(f"--{name}", type=int, default=default)
    parser.add_argument("--users", type=int, nargs="+", default=[1, 10])
    options = parser.parse_args()
    if options.compare:
        return compare(options.compare)

    def show(name, value):
        print(f"{name}: {json.dumps(value) if isinstance(value, dict) else value}", flush=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        root = Path(folder)
        expected = generate(root, options.lines, options.stores, options.products, options.customers)
        store = snapshot.LocalStore(root)
        for batch in ("0001_history", "0002_day"):
            with Peak() as peak:
                started = time.perf_counter()
                report, = quiet(lambda: ingest.ingest(store, only=batch))
                elapsed = time.perf_counter() - started
            rows = sum(t["rows"] for t in report["tables"].values())
            show(f"load {batch}", {"rows": rows, "rejected": sum(t["rejected"] for t in report["tables"].values()), "seconds": round(elapsed, 1),
                                   "rows per second": round(rows / elapsed), "peak MB": peak.mb, "before MB": round(peak.base / 1e6)})
        path = store.serving(store.current()[0])
        show("file a server downloads first, MB", round(path.stat().st_size / 1e6))
        known = semantic.catalogue(path, WHO)

        def run(fields):
            with closing(access.restricted(path, WHO)) as db:
                return semantic.execute(db, semantic.MetricQuery(**fields), WHO, known)
        found = {r["region"]: r["revenue"] for r in run(dict(metrics=["revenue"], dimensions=["region"], start="2025-01-01", end="2026-11-30"))["rows"]}
        show("totals match an independent sum", all(abs(found[r] - expected[r]) < .01 * max(1, expected[r] / 1e6) for r in REGIONS))
        for name, fields in QUERIES.items():
            try:
                show(f"query {name}", timed(lambda: run(fields), 7) | {"notes": run(fields)["notes"]})
            except access.QueryError as exc:
                show(f"query {name}", f"FAILED: {exc}")
        show("planner prompt characters", len(json.dumps(planner.describe(known, WHO))))
        add_passages(path, options.passages)
        with Peak() as peak:
            try:
                started = time.perf_counter()
                retrieval.search(path, "supplier delay", WHO)
                first = round(time.perf_counter() - started, 2)
                show(f"search {options.passages} passages", {"first seconds": first} | timed(lambda: retrieval.search(path, "why was stock delayed", WHO), 7))
            except sqlite3.Error as exc:
                show(f"search {options.passages} passages", f"FAILED: {exc}")
        for users in options.users:
            with Peak() as peak:
                result = quiet(lambda: crowd(path, users, options.seconds))
            show("crowd", result | {"peak MB": peak.mb})
        show("limits", LIMITS)


if __name__ == "__main__":
    main()
