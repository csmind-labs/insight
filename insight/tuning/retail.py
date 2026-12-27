"""Loads the real Online Retail II sales into SQLite and checks the totals two ways.

Data: Chen, D. (2012), Online Retail II, UCI Machine Learning Repository,
https://doi.org/10.24432/C5CG6D, licensed CC BY 4.0. Unzip nothing: point it at
the zip. Run: python -m insight.tuning.retail
"""
import io
import re
import sqlite3
import time
from collections import Counter
from decimal import Decimal
from xml.etree.ElementTree import iterparse
from zipfile import ZipFile

import openpyxl

from insight import config

FOLDER = config.HERE / "var" / "train" / "retail"
ROWS = 1_067_371        # published by the source


def rows(book):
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


if __name__ == "__main__":
    main()
