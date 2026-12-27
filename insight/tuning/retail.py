"""Loads the real Online Retail II sales into SQLite and checks the totals two ways.

Data: Chen, D. (2012), Online Retail II, UCI Machine Learning Repository,
https://doi.org/10.24432/C5CG6D, licensed CC BY 4.0. Unzip nothing: point it at
the zip. Run: python -m insight.tuning.retail, then the same with --shop to clean
it and publish it as a shop in var/shops/retail.
"""
import argparse
import io
import re
import statistics
import sqlite3
import time
from collections import Counter, defaultdict
from decimal import Decimal
from xml.etree.ElementTree import iterparse
from zipfile import ZipFile

from insight import config, shop, snapshot

FOLDER = config.HERE / "var" / "train" / "retail"
ROWS = 1_067_371        # published by the source


def rows(book):
    import openpyxl
    for sheet in openpyxl.load_workbook(io.BytesIO(book), read_only=True).worksheets:
        body = sheet.iter_rows(values_only=True)
        assert next(body)[:6] == ("Invoice", "StockCode", "Description", "Quantity", "InvoiceDate", "Price")
        for invoice, code, name, quantity, at, price, customer, country in body:
            if invoice is not None:
                yield str(invoice), str(code), name and str(name).strip(), int(quantity), at.isoformat(sep=" "), str(price), customer and int(customer), country


def from_xml(book):
    """The same total read straight from the spreadsheet's XML, sharing no code with ``rows``."""
    count, total = 0, Decimal(0)
    with ZipFile(io.BytesIO(book)) as parts:
        for name in sorted(n for n in parts.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)):
            cells = {}
            for _, item in iterparse(parts.open(name)):
                tag = item.tag.rpartition("}")[2]
                if tag == "c":
                    cells[re.match("[A-Z]+", item.get("r"))[0]] = item.findtext("{*}v")
                elif tag == "row":
                    if item.get("r") != "1" and cells.get("D"):
                        count, total = count + 1, total + Decimal(cells["D"]) * round(Decimal(cells["F"]), 4)
                    cells = {}
                    item.clear()
    return count, total


def main():
    started = time.time()
    with ZipFile(FOLDER / "online_retail_II.zip") as outer:
        book = outer.read(next(n for n in outer.namelist() if n.endswith(".xlsx")))
    path = FOLDER / "retail.db"
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE lines(invoice TEXT, code TEXT, product TEXT, quantity INT, at TEXT, price TEXT, customer INT, country TEXT)")
        db.executemany("INSERT INTO lines VALUES(?,?,?,?,?,?,?,?)", rows(book))
        count = db.execute("SELECT COUNT(*) FROM lines").fetchone()[0]
        total = sum((q * round(Decimal(p), 4) for q, p in db.execute("SELECT quantity, price FROM lines")), Decimal(0))
        kinds = db.execute("""SELECT SUM(invoice LIKE 'C%'), SUM(price+0<=0), SUM(customer IS NULL), SUM(product IS NULL), COUNT(DISTINCT code), COUNT(DISTINCT country), MIN(at), MAX(at) FROM lines""").fetchone()
        repeats = count - db.execute("SELECT COUNT(*) FROM (SELECT DISTINCT * FROM lines)").fetchone()[0]
    print(f"loaded {count:,} rows, total {total:,.2f} pounds, {time.time() - started:.0f} s", flush=True)
    print(dict(zip(("cancellation rows", "zero or negative price", "no customer", "no product name", "product codes", "countries", "first", "last"), kinds)), "exact repeats", repeats, flush=True)
    other, check = from_xml(book)
    print(f"straight from the XML: {other:,} rows, total {check:,.2f} pounds")
    print("matches" if (count, total) == (other, check) and count == ROWS else "DOES NOT MATCH", f"({time.time() - started:.0f} s)")


# --- cleaning, with each choice counted ----------------------------------

PRODUCT = re.compile(r"\d{5}|DCGS|PADS$|SP1002$")      # everything else is postage, fees, vouchers, tests and corrections
COUNTRIES = {"EIRE": "Ireland", "RSA": "South Africa", "USA": "United States", "Unspecified": "Unknown country"}
# How people say it, and how the data says it.
WORDS = {"countries": "regions", "country": "region", "uk|u\\.k\\.|britain|great britain|england|british": "United Kingdom", "eire|irish": "Ireland", "usa|(?-i:US|U\\.S\\.)|america|american": "United States", "uae": "United Arab Emirates",
         "german": "Germany", "french": "France", "dutch|holland": "Netherlands", "spanish": "Spain", "belgian": "Belgium", "swiss": "Switzerland", "australian": "Australia", "italian": "Italy", "swedish": "Sweden", "norwegian": "Norway",
         "danish": "Denmark", "finnish": "Finland", "portuguese": "Portugal", "japanese": "Japan", "austrian": "Austria", "polish": "Poland", "greek": "Greece", "canadian": "Canada"}
INFO = {"name": "Online Retail II", "currency": "£", "place": "country", "words": WORDS, "lacks": shop.NEEDS}


def clean(lines):
    """(lines for ``shop.build``, what was done). ``lines`` is every row in file order."""
    done, value = [], lambda some: round(sum(r[3] * float(r[5]) for r in some))

    def note(what, some):
        done.append({"what": what, "rows": len(some), "value": value(some)})
    turn = next((n for n in range(1, len(lines)) if lines[n][4][:10] < lines[n - 1][4][:10]), len(lines))      # the second sheet starts again earlier
    last = lines[turn - 1][4]
    seen, kept, twice = Counter(r for r in lines[:turn] if turn < len(lines) and r[4] >= lines[turn][4][:10]), lines[:turn], []
    for row in lines[turn:]:
        if row[4] <= last and seen[row]:
            seen[row] -= 1
            twice.append(row)
        else:
            kept.append(row)
    note("Removed: the same rows in both yearly sheets", twice)
    note("Left out: postage, fees, gift vouchers, tests and accounting corrections", [r for r in kept if not PRODUCT.match(r[1].upper())])
    kept = [r for r in kept if PRODUCT.match(r[1].upper())]
    note("Left out: stock corrections with no price", [r for r in kept if float(r[5]) <= 0])
    kept = [r for r in kept if float(r[5]) > 0]
    prices = defaultdict(list)
    for r in kept:
        prices[r[1].upper()].append(float(r[5]))
    usual = {code: statistics.median(some) for code, some in prices.items()}
    note("Held back: price more than 20 times the usual one", [r for r in kept if float(r[5]) > 20 * usual[r[1].upper()]])
    kept = [r for r in kept if float(r[5]) <= 20 * usual[r[1].upper()]]
    open_sales, gone = defaultdict(list), set()
    for n, r in enumerate(kept):
        if r[3] > 0 and r[6]:
            open_sales[r[6], r[1], r[3], r[5], r[4][:10]].append(n)
    for n, r in sorted(((n, r) for n, r in enumerate(kept) if r[3] < 0 and r[6]), key=lambda x: x[1][4]):
        match = next((m for m in open_sales[r[6], r[1], -r[3], r[5], r[4][:10]] if m not in gone and kept[m][4] <= r[4]), None)
        if match is not None:
            gone |= {n, match}
    note("Cancelled the same day, so counted as never sold", [kept[n] for n in gone if kept[n][3] > 0])
    kept = [r for n, r in enumerate(kept) if n not in gone]
    note("Kept, but no customer recorded", [r for r in kept if not r[6]])
    names = defaultdict(Counter)
    for r in kept:
        if r[2]:
            names[r[1].upper()][" ".join(r[2].upper().split())] += 1
    chosen = {code: some.most_common(1)[0][0] for code, some in names.items()}
    shared = Counter(chosen.values())
    label = {code: f"{name} ({code})" if shared[name] > 1 else name for code, name in chosen.items()}
    result = [("sale" if r[3] > 0 else "return", r[0], r[4][:10], label.get(r[1].upper(), r[1].upper()), abs(r[3]), float(r[5]), COUNTRIES.get(r[7], r[7])) for r in kept]
    return result, done


def publish():
    started = time.time()
    with sqlite3.connect(f"file:{(FOLDER / 'retail.db').as_posix()}?mode=ro", uri=True) as db:
        lines = db.execute("SELECT * FROM lines ORDER BY rowid").fetchall()
    cleaned, done = clean(lines)
    version, _ = shop.build(snapshot.LocalStore(config.HERE / "var" / "shops" / "retail"), cleaned, INFO, done, len(lines))
    for item in done:
        print(f"{item['rows']:>9,} rows  £{item['value']:>12,}  {item['what']}")
    for kind in ("sale", "return"):
        some = [r for r in cleaned if r[0] == kind]
        print(f"{len(some):>9,} rows  £{sum(r[4] * r[5] for r in some):>12,.0f}  loaded as {kind}s")
    print(version, f"{time.time() - started:.0f} s")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--shop", action="store_true")
    publish() if parser.parse_args().shop else main()
