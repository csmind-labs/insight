"""A split snapshot must give the same answers as a whole one, to the same people, from less data."""
import itertools
import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from unittest import mock

from insight import access, ingest, planner, retrieval, semantic, service, snapshot, split, state
from insight.tests import support

PERIODS = [dict(start=date(2026, 7, 1), end=date(2026, 9, 30)), dict(start=date(2026, 7, 10), end=date(2026, 9, 12)),
           dict(start=date(2025, 1, 1), end=date(2026, 12, 31)), dict(start=date(2026, 10, 5), end=date(2026, 10, 9), compare="previous_year")]
METRICS = {"sales": [["revenue", "orders"], ["average_order_value", "return_rate", "discount_rate"]], "returns": [["returned_units", "refunds"]],
           "stock": [["out_of_stock_rate"]], "targets": [["revenue_target"]]}


class SplitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        shutil.copytree(support.root() / "landing", cls.root / "landing")
        cls.store = snapshot.LocalStore(cls.root)
        with mock.patch.object(split, "THRESHOLD", 0):      # every load is split, and each is built on a split one
            ingest.ingest(cls.store)
        cls.version = cls.store.current()[0]
        cls.serve, cls.whole = cls.store.serving(cls.version), support.snapshot_path()

    def ask(self, path, who, fields):
        with closing(access.restricted(path, who)) as db:
            try:
                return semantic.execute(db, semantic.MetricQuery(**fields), who, semantic.catalogue(path, who))
            except access.QueryError as exc:
                return str(exc)

    def test_every_breakdown_gives_the_same_answer(self):
        compared = from_rows = 0
        for source, choices in METRICS.items():
            names = semantic.DIMENSIONS[source]
            for metrics, size in itertools.product(choices, (0, 1, 2)):
                for number, dimensions in enumerate(itertools.combinations(names, size)):
                    period, who = PERIODS[number % len(PERIODS)], (support.EXECUTIVE, support.ANALYST, support.WEST)[number % 3]
                    if source == "targets" and period["start"].day != 1:
                        continue
                    fields = dict(metrics=metrics, dimensions=list(dimensions), limit=100, **period)
                    with self.subTest(fields=fields, role=who.role):
                        one, other = self.ask(self.whole, who, fields), self.ask(self.serve, who, fields)
                        self.assertEqual(type(one), type(other), (one, other))
                        if isinstance(one, str):
                            self.assertEqual(one, other)
                            continue
                        self.assertEqual({k: one[k] for k in ("period", "previous_period", "notes", "ranking")}, {k: other[k] for k in ("period", "previous_period", "notes", "ranking")})
                        if one["ranking"] and "Showing" in " ".join(one["notes"]):      # ties at the cut may fall either way
                            one["rows"], other["rows"] = ([r[metrics[0]] for r in found["rows"]] for found in (one, other))
                            [self.assertAlmostEqual(a or 0, b or 0, places=6) for a, b in zip(one["rows"], other["rows"], strict=True)]
                        else:
                            def order(row):
                                return [str(row[d]) for d in dimensions]
                            for a, b in zip(sorted(one["rows"], key=order), sorted(other["rows"], key=order), strict=True):
                                for column, value in a.items():
                                    self.assertAlmostEqual(value, b[column], places=6) if isinstance(value, float) else self.assertEqual(value, b[column])
                        compared += 1
                        from_rows += any("files" in s for s in other["statements"])
        self.assertGreater(compared, 100)
        self.assertGreater(from_rows, 30)

    def test_common_questions_need_only_the_small_file(self):
        quarter = PERIODS[0] | {"compare": "previous_year"}
        with mock.patch.object(snapshot, "months", side_effect=AssertionError("fetched the rows")):
            for metrics, dimensions in ((["revenue", "orders"], ["region"]), (["revenue"], ["store"]), (["return_rate"], ["product"]), (["orders"], ["supplier"]),
                                        (["refunds"], ["return_reason"]), (["out_of_stock_rate"], ["category"]), (["revenue"], ["month"])):
                self.assertIsInstance(self.ask(self.serve, support.EXECUTIVE, dict(metrics=metrics, dimensions=dimensions, **quarter)), dict)

    def test_every_file_hides_the_same_rows_and_columns(self):
        for path in self.serve.parent.iterdir():
            with self.subTest(path.name), closing(access.restricted(path, support.WEST)) as db:
                view = "sales_by_store" if path.name == split.SERVE else "sales"
                self.assertEqual(access.run(db, f"SELECT DISTINCT region FROM {view}")[1], [["West"]])
                for sql in (f"SELECT cost FROM {view}", f"SELECT revenue FROM {access.VIEWS[view]}", f"WITH {view} AS (SELECT cost FROM {access.VIEWS[view]}) SELECT cost FROM {view}",
                            "SELECT sql FROM sqlite_master", "SELECT * FROM quarantine", "ATTACH DATABASE 'x.db' AS x"):
                    with self.assertRaises(access.QueryError):
                        access.run(db, sql)

    def test_customers_and_rejected_records_are_not_served(self):
        for path in self.serve.parent.iterdir():
            with closing(sqlite3.connect(path)) as db:
                tables = {n for n, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertFalse(tables & {"customers", "orders", "order_lines"}, path.name)
                self.assertFalse("quarantine" in tables and "record" in [c[1] for c in db.execute("PRAGMA table_info(quarantine)")])

    def test_documents_and_whole_questions_still_work(self):
        for query in ("return window days", "Voltaic late delivery credits"):
            self.assertEqual(*([h["text"] for h in retrieval.search(path, query, support.EXECUTIVE)] for path in (self.whole, self.serve)))
        memory = state.LocalState(self.root / "state.db")
        for question in ("Why did West electronics revenue fall in Q3 2026?", "Revenue by region from 10 July 2026 to 12 September 2026"):
            answers = [service.ask(question, f"t{n}", support.EXECUTIVE, path, "v", memory, llm=False) for n, path in enumerate((self.whole, self.serve))]
            self.assertEqual(answers[0]["answer"], answers[1]["answer"])

    def test_the_model_is_told_which_views_exist(self):
        views = planner.describe(semantic.catalogue(self.serve, support.ANALYST), support.ANALYST)["sql_views"]
        with closing(access.restricted(self.serve, support.ANALYST)) as db:
            for view, columns in views.items():
                access.run(db, f"SELECT {columns.replace(' (first of the month)', '')} FROM {view} LIMIT 1")
        self.assertNotIn("sales", views)

    def test_a_small_snapshot_stays_whole(self):
        self.assertFalse(support.store().current()[0].endswith(split.SUFFIX))
        self.assertEqual(support.store().serving("v1"), support.store().path("v1"))


class MonthlyDownloadTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.serve = Path(folder.name) / "v1-split" / split.SERVE
        self.serve.parent.mkdir()
        self.s3 = mock.MagicMock()
        self.s3.download_file.side_effect = lambda bucket, key, path: Path(path).write_bytes(b"x" * 100)
        for patch in (mock.patch.dict(os.environ, INSIGHT_BUCKET="bucket"), mock.patch("app.services.aws.client", return_value=self.s3)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_month_is_fetched_once(self):
        for _ in range(2):
            path, = snapshot.months(self.serve, ["2026-07"])
        self.assertTrue(path.exists())
        self.s3.download_file.assert_called_once_with("bucket", "snapshots/v1-split/2026-07.db", mock.ANY)

    def test_too_many_months_are_refused_before_any_download(self):
        with self.assertRaises(snapshot.TooMuch):
            snapshot.months(self.serve, [f"2026-{n:02d}" for n in range(1, 9)])
        self.s3.download_file.assert_not_called()

    def test_old_months_make_room_but_never_one_in_use(self):
        with mock.patch.object(snapshot, "MONTHS_ON_DISK", 150):
            first, = snapshot.months(self.serve, ["2026-01"])
            os.utime(first, (1, 1))
            second, = snapshot.months(self.serve, ["2026-02"])
            third = snapshot.months(self.serve, ["2026-02", "2026-03"])
        self.assertFalse(first.exists())
        self.assertTrue(second.exists() and all(p.exists() for p in third))

    def test_a_failed_download_is_retried_like_any_lost_connection(self):
        from botocore.exceptions import ClientError
        self.s3.download_file.side_effect = ClientError({"Error": {"Code": "500"}}, "GetObject")
        with self.assertRaises(OSError):
            snapshot.months(self.serve, ["2026-07"])

    def test_parts_are_uploaded_before_the_pointer(self):
        s3 = mock.MagicMock()
        with mock.patch.dict(os.environ, INSIGHT_VAR=str(self.serve.parent)):
            store = snapshot.S3Store("bucket", s3)
        self.serve.write_bytes(b"x")
        store.publish(self.serve, "v2-split", None, self.serve.parent)
        names = [c[0] for c in s3.method_calls]
        self.assertEqual(names[-1], "put_object")
        self.assertIn("snapshots/v2-split/serve.db", [c.args[2] for c in s3.upload_file.call_args_list])

    def test_a_new_version_replaces_the_old_files(self):
        with mock.patch.dict(os.environ, INSIGHT_VAR=str(self.serve.parent)):
            store = snapshot.S3Store("bucket", self.s3)
        first = store.serving("v1-split")
        second = store.serving("v2-split")
        self.assertTrue(second.exists())
        self.assertFalse(first.exists())


if __name__ == "__main__":
    unittest.main()
