"""The messy data is only useful if its answer key is right, so the key is tested against the files."""
import csv
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import duckdb

from insight import access, ingest, messy, snapshot
from insight.tests import support


def digest(root):
    return [ingest.batch_hash(folder) for folder in sorted((root / "landing").iterdir())]


class MessyDataTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        cls.options = dict(lines=20_000, stores=40, products=600)
        cls.summary = messy.make(cls.root / "a", **cls.options)
        cls.result = messy.check(cls.root / "a")
        with closing(duckdb.connect()) as con:
            cls.errors = con.execute(f"FROM '{(cls.root / 'a' / 'errors.parquet').as_posix()}'").fetchall()

    def test_the_key_points_at_the_faulty_line(self):
        checked = 0
        for table, columns in messy.HEADERS.items():
            with (self.root / "a" / "landing" / "0001_history" / f"{table}.csv").open(newline="", encoding="utf-8") as file:
                lines = list(csv.reader(file))
            self.assertEqual(len(lines) - 1, self.summary["rows"][table])
            for name, line, _, _, column, original, written in self.errors:
                if name != table or line is None:
                    continue
                checked += 1
                if written is None:
                    self.assertEqual(len(lines[line - 1]), len(columns) - 1)
                else:
                    self.assertEqual(lines[line - 1][columns.index(column)], written)
        self.assertGreater(checked, 500)

    def test_the_same_seed_gives_the_same_files(self):
        messy.make(self.root / "b", **self.options)
        messy.make(self.root / "c", **self.options, seed=12)
        self.assertEqual(digest(self.root / "a"), digest(self.root / "b"))
        self.assertNotEqual(digest(self.root / "a"), digest(self.root / "c"))

    def test_only_a_missing_parent_refuses_a_good_row(self):
        reasons = {name.split(": ", 1)[1] for name in self.result["good rows refused"]}
        self.assertEqual(reasons, {"parent row missing or refused"})

    def test_the_loader_refuses_messy_history_and_changed_columns(self):
        self.assertIn("rows were rejected", self.result["normal load"])
        self.assertIn("columns do not match", self.result["changed columns"])
        self.assertEqual(ingest.MAX_REJECTED, .02)      # check() lifts the limit and must put it back

    def test_the_check_reports_what_the_loader_misses(self):
        faults = self.result["faults"]
        self.assertIn("stored right", faults["order_lines.price_with_symbol"])
        self.assertIn("stored right", faults["orders.store_spaces"])
        # Each of these is listed in the load's warnings: the loader cannot tell a trade customer's typing error from a bulk sale.
        self.assertLessEqual({name for name, seen in faults.items() if "STORED WRONG" in seen},
                             {"customers.same_person_new_id", "products.supplier_misspelt", "order_lines.quantity_times_100"})

    def test_late_orders_release_their_sales(self):
        self.assertGreater(self.result["late batch"]["order_lines"]["recovered"], 0)

    def test_clean_files_load_and_match_the_true_revenue(self):
        root = self.root / "clean"
        summary = messy.make(root, **self.options, dirt=0)
        self.assertEqual((summary["faults"], summary["rows"]["order_lines"]), (0, 20_000))
        store = snapshot.LocalStore(root)
        ingest.ingest(store, only="0001_history")
        ingest.ingest(store, only="0002_late")
        with closing(access.restricted(store.path(store.current()[0]), support.EXECUTIVE)) as db:
            found = dict(tuple(r) for r in db.execute("SELECT region, SUM(revenue) FROM sales GROUP BY 1"))
        for region, revenue in json.loads((root / "summary.json").read_text())["true revenue"].items():
            self.assertAlmostEqual(found[region], revenue, places=2)


if __name__ == "__main__":
    unittest.main()
