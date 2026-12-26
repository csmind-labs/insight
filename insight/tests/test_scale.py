"""Defects found by the scale test, reproduced small enough to run on every change."""
import sqlite3
import tempfile
import unittest
from unittest import mock
from contextlib import closing
from datetime import date
from pathlib import Path

from insight import access, ingest, planner, retrieval, scale, semantic, snapshot
from insight.tests import support


class LargeCatalogueTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(cls.folder.name)
        cls.expected = scale.generate(root, 4000, stores=8, products=600, customers=200)
        store = snapshot.LocalStore(root)
        ingest.ingest(store)
        cls.path = store.path(store.current()[0])
        cls.known = semantic.catalogue(cls.path, support.EXECUTIVE)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def run_query(self, **fields):
        fields = dict(metrics=["revenue"], start=date(2025, 1, 1), end=date(2026, 11, 30)) | fields
        with closing(access.restricted(self.path, support.EXECUTIVE)) as db:
            return semantic.execute(db, semantic.MetricQuery(**fields), support.EXECUTIVE, self.known)

    def test_top_products_ranks_every_product(self):
        with closing(sqlite3.connect(self.path)) as db:
            best = db.execute("SELECT product FROM mart_sales GROUP BY 1 ORDER BY SUM(revenue) DESC LIMIT 5").fetchall()
        result = self.run_query(dimensions=["product"], limit=5)
        self.assertEqual([r["product"] for r in result["rows"]], [b[0] for b in best])
        self.assertAlmostEqual(result["totals"]["revenue"][0], sum(self.expected.values()), places=2)

    def test_summaries_give_the_same_answer_as_the_sales_rows(self):
        cases = [dict(metrics=["revenue", "orders", "average_order_value"], dimensions=["store"]), dict(metrics=["revenue", "orders"], dimensions=["category"]), dict(metrics=["orders"], filters={"category": ["Home", "Outdoor"]}),
                 dict(metrics=["orders"], dimensions=["product"], limit=100), dict(metrics=["orders"], dimensions=["supplier"]), dict(metrics=["orders"], filters={"category": ["Home"]}),
                 dict(metrics=["gross_margin", "return_rate", "discount_rate"], dimensions=["product"], limit=100), dict(metrics=["units"], dimensions=["channel", "category"]),
                 dict(metrics=["revenue"], dimensions=["quarter"], filters={"segment": ["Trade"]}), dict(metrics=["revenue"], dimensions=["region"], start=date(2026, 7, 1), end=date(2026, 9, 30), compare="previous_year"),
                 dict(metrics=["revenue"], dimensions=["region"], start=date(2026, 7, 10), end=date(2026, 9, 12)),
                 dict(metrics=["returned_units", "refunds"], dimensions=["store"]), dict(metrics=["refunds"], dimensions=["return_reason"]), dict(metrics=["out_of_stock_rate"], dimensions=["store", "category"])]
        used = set()
        for fields in cases:
            with self.subTest(fields):
                fast = self.run_query(**fields)
                used |= {s["sql"].split(" FROM ")[1].split()[0] for s in fast["statements"]}
                with mock.patch.object(semantic, "summary", lambda *_: None):
                    slow = self.run_query(**fields)
                key = lambda r: tuple(str(r[d]) for d in fast["dimensions"])
                for a, b in zip(sorted(fast["rows"], key=key), sorted(slow["rows"], key=key), strict=True):
                    for column, value in a.items():
                        self.assertAlmostEqual(value, b[column], places=6) if isinstance(value, float) else self.assertEqual(value, b[column])
        self.assertEqual(used, {"sales", *semantic.SUMMARIES})      # part of a month needs the rows

    def test_summaries_hide_the_same_rows_and_columns(self):
        with closing(access.restricted(self.path, support.WEST)) as db:
            for view in semantic.SUMMARIES:
                self.assertEqual(access.run(db, f"SELECT DISTINCT region FROM {view}")[1], [["West"]])
                for hidden in (f"SELECT cost FROM {view}", f"SELECT revenue FROM {access.VIEWS[view]}"):
                    with self.assertRaises(access.QueryError):
                        access.run(db, hidden)

    def test_too_many_groups_is_refused_not_cut(self):
        with mock.patch.object(access, "MAX_GROUPS", 100), self.assertRaisesRegex(access.QueryError, "Add a filter"):
            self.run_query(dimensions=["product"])

    def test_prompt_lists_only_the_products_asked_about(self):
        wanted = self.known["values"]["product"][321]
        values = planner.describe(self.known, support.EXECUTIVE, f"How did {wanted} sell?")["filter_values"]["product"]
        self.assertIn(wanted, values)
        self.assertLessEqual(len(values), 31)

    def test_trend_keeps_the_latest_month(self):
        self.assertEqual(self.run_query(dimensions=["month"])["rows"][-1]["month"], "2026-11")

    def test_search_works_past_the_sql_variable_limit(self):
        scale.add_passages(self.path, 300)
        limit = sqlite3.Connection.setlimit
        real = access.trusted

        def small(path):
            db = real(path)
            limit(db, sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 50)
            return db
        with mock.patch.object(access, "trusted", small):
            self.assertTrue(retrieval.search(self.path, "supplier delay", support.EXECUTIVE))


class StoredCatalogueTest(unittest.TestCase):
    def test_matches_the_views_for_every_reader(self):
        path = support.snapshot_path()
        for who in (support.EXECUTIVE, support.ANALYST, support.WEST):
            with closing(access.trusted(path)) as db, closing(access.restricted(path, who)) as views:
                self.assertEqual(semantic.stored_catalogue(db, who), {"summaries": set(semantic.SUMMARIES), **semantic.read_catalogue(views)})


if __name__ == "__main__":
    unittest.main()
