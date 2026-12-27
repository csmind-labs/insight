"""Split a large snapshot: one small file every server needs, and one file of rows for each month.

A new server must not download every sale before its first answer. ``serve.db``
holds the monthly summaries, the catalogue and the documents. It grows with the
number of stores, products and months, not with the number of sales. The rows
sit in ``2026-07.db`` and so on, and are fetched only for a question that the
summaries cannot answer.

Each file keeps the table names of a whole snapshot, so ``access.restricted``
guards all of them with the same views and the same authoriser. Customers and
rejected records stay in the loader's own file and are never served.
"""
import sqlite3
from contextlib import closing

THRESHOLD = 300 << 20       # smaller snapshots stay in one file, where any question can read the rows
ROWS = ("mart_sales", "mart_returns", "mart_stock")
SUFFIX, SERVE = "-split", "serve.db"


def size(db):
    return db.execute("PRAGMA page_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]


def build(db, folder):
    """Write the files from a loaded candidate, then drop the marts from it: the next load rebuilds them."""
    folder.mkdir(parents=True)
    marts = [name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'mart\\_%' ESCAPE '\\'")]

    def write(name, statements):
        with closing(sqlite3.connect(folder / name)):
            pass
        db.execute("ATTACH ? AS part", (str(folder / name),))
        db.execute("PRAGMA part.synchronous=OFF")      # a half-written file is never published
        for sql, params in statements:
            db.execute(sql, params)
        db.commit()
        db.execute("DETACH part")

    copies = [*(m for m in marts if m not in ROWS), "catalogue", "stores", "documents", "batches"]
    write(SERVE, [(f"CREATE TABLE part.{name} AS SELECT * FROM main.{name}", ()) for name in copies] + [
        ("CREATE TABLE part.chunks(chunk_id INTEGER PRIMARY KEY, doc_id TEXT, position INT, section TEXT, page INT, text TEXT, vector_key TEXT, vector BLOB)", ()),
        ("INSERT INTO part.chunks SELECT * FROM main.chunks", ()),
        ("CREATE VIRTUAL TABLE part.chunk_text USING fts5(title, section, text, tokenize='porter unicode61')", ()),
        ("INSERT INTO part.chunk_text(rowid, title, section, text) SELECT rowid, title, section, text FROM main.chunk_text", ()),
        # Enough for the data page. The rejected records can hold personal data, so they are left behind.
        ("CREATE TABLE part.quarantine AS SELECT batch, source, row_number, reason FROM main.quarantine ORDER BY batch DESC, source, row_number LIMIT 100", ())])
    months = [m for m, in db.execute(" UNION ".join(f"SELECT DISTINCT month FROM {summary}" for summary in ("mart_sales_supplier", "mart_returns_store", "mart_stock_month")) + " ORDER BY 1")]
    for month in months:
        write(f"{month}.db", [(f"CREATE TABLE part.{table} AS SELECT * FROM main.{table} WHERE date BETWEEN ? AND ?", (f"{month}-01", f"{month}-31")) for table in ROWS])
    for name in marts:
        db.execute(f"DROP TABLE main.{name}")
    return folder
