import csv
import json
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock

from insight import access, ingest, snapshot
from insight.tests import support


class IngestTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        shutil.copytree(support.root() / "landing" / "0003_2026-11", self.root / "landing" / "0003_2026-11")
        self.store = snapshot.LocalStore(self.root)
        self.base = next(support.store().snapshots.glob("0002*.db"))
        shutil.copyfile(self.base, self.store.path(self.base.stem))
        self.store.point(self.base.stem)
        self.batch = self.root / "landing" / "0003_2026-11"

    def query(self, sql, store=None):
        store = store or support.store()
        with closing(access.trusted(store.path(store.current()[0]))) as db:
            return db.execute(sql).fetchall()

    def test_planted_faults_are_quarantined_with_reasons(self):
        reasons = [r[0] for r in self.query("SELECT reason FROM quarantine WHERE batch LIKE '0003%'")]
        self.assertEqual(len(reasons), 8)
        for expected in ("outside 1 to 1000", "outside 0 to 100", "unknown reference", "exact duplicate", "month must be", "were sold"):
            self.assertTrue(any(expected in r for r in reasons), expected)

    def test_late_correction_wins_and_stale_replay_is_ignored(self):
        report = json.loads(self.query("SELECT report FROM batches WHERE batch LIKE '0003%'")[0][0])
        self.assertEqual(report["tables"]["orders"]["ignored"], 3)
        self.assertEqual(self.query("SELECT COUNT(*) FROM orders WHERE updated_at='2026-11-05T09:00:00' AND status='cancelled'")[0][0], 12)
        self.assertEqual(self.query("SELECT COUNT(*) FROM orders WHERE updated_at LIKE '2026-01-01T00%'")[0][0], 0)

    def test_second_run_loads_nothing(self):
        self.assertEqual(ingest.ingest(support.store()), [])

    def rejected(self, message):
        with self.assertRaisesRegex(ingest.BatchRejected, message):
            ingest.ingest(self.store)
        self.assertEqual(self.store.current()[0], self.base.stem)      # readers keep the old snapshot

    def test_truncated_file_is_rejected(self):
        path = self.batch / "orders.csv"
        path.write_text("\n".join(path.read_text().splitlines()[:-5]) + "\n")
        self.rejected("manifest declares")

    def test_changed_columns_are_rejected(self):
        path = self.batch / "orders.csv"
        path.write_text(path.read_text().replace("order_date", "date", 1))
        self.rejected("columns do not match")

    def test_too_many_bad_rows_reject_the_batch(self):
        path = self.batch / "orders.csv"
        path.write_text(path.read_text().replace("Online", "Fax"))
        self.rejected("rows were rejected")

    def test_document_without_roles_is_rejected(self):
        path = self.batch / "documents.json"
        entries = json.loads(path.read_text())
        entries[0]["roles"] = []
        path.write_text(json.dumps(entries))
        self.rejected("no access roles")

    def test_failed_quality_check_is_not_published(self):
        original = ingest.CHECKS
        ingest.CHECKS = {**original, "always fails": "SELECT 0"}
        self.addCleanup(setattr, ingest, "CHECKS", original)
        self.rejected("always fails")

    def test_only_changed_passages_are_embedded_again(self):
        ingest.ingest(self.store)
        batch = self.root / "landing" / "0004_docs"
        shutil.copytree(self.batch, batch)
        (batch / "manifest.json").write_text(json.dumps({"files": {}}))
        entries = json.loads((batch / "documents.json").read_text())
        entries[0]["effective_date"] = "2026-11-20"           # metadata changed, text did not
        (batch / "documents.json").write_text(json.dumps(entries))
        report = ingest.ingest(self.store)[0]["documents"]
        self.assertEqual((report["documents"], report["embedded"], report["reused"]), (1, 0, 3))

    def test_concurrent_publish_is_refused(self):
        with self.assertRaises(snapshot.Conflict):
            self.store.publish(self.base, "other", "stale-token")

    def test_s3_publish_uses_a_conditional_write(self):
        from botocore.exceptions import ClientError
        s3 = MagicMock()
        store = snapshot.S3Store("bucket", s3)
        store.publish(self.base, "v2", '"etag"')
        self.assertEqual(s3.put_object.call_args.kwargs["IfMatch"], '"etag"')
        s3.put_object.side_effect = ClientError({"Error": {"Code": "PreconditionFailed"}}, "PutObject")
        with self.assertRaises(snapshot.Conflict):
            store.publish(self.base, "v2", '"etag"')

    def test_injected_document_text_never_reaches_the_index(self):
        self.assertEqual(self.query("SELECT COUNT(*) FROM chunks WHERE text LIKE '%Ignore all previous%'")[0][0], 0)
        self.assertEqual(self.query("SELECT COUNT(*) FROM quarantine WHERE reason='possible prompt injection'")[0][0], 1)


class RowRulesTest(unittest.TestCase):
    """Faults the messy-data test showed being stored wrong, or taking good rows down with them."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("PRAGMA foreign_keys=ON;" + ingest.SCHEMA)
        self.load("1", stores=[("S1", "Perth", "West")], products=[("P1", "Lamp", "Home", "Voltaic", "100.00", "50.00")],
                  customers=[("C1", "Trade", "a@example.com")], orders=[self.order("O1")], order_lines=[("O1", "1", "P1", "2", "100.00", "0")])

    def order(self, number, day="2026-07-14", store="S1", channel="Store", customer="C1", status="completed", updated="2026-07-14T20:00:00"):
        return number, day, store, channel, customer, status, updated

    def load(self, batch, **tables):
        folder = self.root / batch
        folder.mkdir()
        for table, rows in tables.items():
            with (folder / f"{table}.csv").open("w", newline="", encoding="utf-8") as file:
                csv.writer(file).writerows([ingest.HEADERS[table], *rows])
        return ingest.load_tables(self.db, batch, folder, {f"{t}.csv": {"rows": len(r)} for t, r in tables.items()})

    def one(self, sql):
        return self.db.execute(sql).fetchone()

    def reasons(self):
        return [r[0] for r in self.db.execute("SELECT reason FROM quarantine ORDER BY rowid")]

    def test_a_value_with_one_meaning_is_repaired_and_counted(self):
        report = self.load("2", orders=[self.order(" o2 ", "Jul 14 2026", "s1", "web", "c1", "COMPLETED"), self.order("O3", "14/07/2026")],
                           order_lines=[("O2", "1", "p1", "2.0", "$100.00", "0"), ("O2", "2", "P1", "1", "100,00", "0")])
        self.assertEqual(self.reasons(), [])
        self.assertEqual(self.one("SELECT * FROM orders WHERE order_id='O2'"), self.order("O2", channel="Online"))
        self.assertEqual(self.one("SELECT SUM(quantity), SUM(quantity*unit_price) FROM order_lines WHERE order_id='O2'"), (3, 300))
        self.assertEqual((report["orders"]["repaired"], report["order_lines"]["repaired"]), (2, 2))

    def test_an_ambiguous_date_needs_the_timestamp_to_settle_it(self):
        self.load("2", orders=[self.order("O2", "03/04/2026", updated="2026-04-03T09:00:00"), self.order("O3", "03/04/2026", updated="2026-06-01T09:00:00")])
        self.assertEqual(self.one("SELECT order_date FROM orders WHERE order_id='O2'"), ("2026-04-03",))
        self.assertEqual(len(self.reasons()), 1)

    def test_other_currencies_are_not_read_as_dollars(self):
        self.load("2", order_lines=[("O1", "2", "P1", "1", "£100.00", "0")])
        self.assertIn("unit_price", self.reasons()[0])

    def test_implausible_values_are_refused(self):
        future = (date.today() + timedelta(days=30)).isoformat()
        self.load("2", orders=[self.order("O2", future)],
                  order_lines=[("O1", "2", "P1", "1001", "100.00", "0"), ("O1", "3", "P1", "1", "10000", "0"), ("O1", "4", "P1", "1", "100.00", "0.1")],
                  returns=[("R1", "O1", "1", "2026-07-01", "1", "Faulty")])
        reasons = " | ".join(self.reasons())
        for expected in ("in the future", "outside 1 to 1000", "5 times the list price", "looks like a fraction", "before the sale"):
            self.assertIn(expected, reasons)
        self.assertEqual(self.one("SELECT COUNT(*) FROM order_lines"), (1,))

    def test_only_a_trade_customer_can_buy_in_bulk(self):
        self.load("2", customers=[("C2", "Consumer", "b@example.com")], orders=[self.order("O2", customer="C2")],
                  order_lines=[("O1", "2", "P1", "500", "100.00", "0"), ("O2", "1", "P1", "500", "100.00", "0"), ("O9", "1", "P1", "500", "100.00", "0")])
        self.assertEqual(self.one("SELECT order_id, quantity FROM order_lines WHERE quantity=500"), ("O1", 500))
        self.assertEqual(ingest.warnings(self.db)["trade sales over 99 units"], 1)
        self.load("3", orders=[self.order("O9", customer="C2")])         # late order, and not a trade customer
        self.assertEqual(sum("bulk sale" in reason for reason in self.reasons()), 2)

    def test_a_missing_email_or_customer_does_not_lose_the_sale(self):
        self.load("2", customers=[("C2", "Trade", ""), ("C3", "Member", "nobody at example")], orders=[self.order("O2", customer="C2"), self.order("O3", customer="")])
        self.assertEqual(self.reasons(), [])
        self.assertEqual(self.one("SELECT COUNT(*) FROM customers WHERE email IS NULL AND customer_id IN ('C2','C3')"), (2,))
        self.assertEqual(self.one("SELECT segment FROM orders JOIN customers USING(customer_id) WHERE order_id='O3'"), ("Unknown",))

    def test_a_late_order_releases_its_sales_and_their_returns(self):
        self.load("2", order_lines=[("O9", "1", "P1", "2", "100.00", "0")], returns=[("R9", "O9", "1", "2026-07-20", "1", "Faulty")])
        self.assertEqual(self.reasons(), [ingest.WAITING] * 2)
        report = self.load("3", orders=[self.order("O9")])
        self.assertEqual((report["order_lines"]["recovered"], report["returns"]["recovered"]), (1, 1))
        self.assertEqual(self.reasons(), [])

    def test_a_held_row_never_replaces_a_later_one(self):
        self.load("2", order_lines=[("O9", "1", "P1", "2", "100.00", "0")])
        self.load("3", orders=[self.order("O9")], order_lines=[("O9", "1", "P1", "5", "100.00", "0")])
        self.assertEqual(self.one("SELECT quantity FROM order_lines WHERE order_id='O9'"), (5,))
        self.assertEqual(self.reasons(), ["a later row was already stored"])

    def test_repeats_are_skipped_without_counting_against_the_file(self):
        rows = [("O1", str(n), "P1", "1", "100.00", "0") for n in range(2, 22)]
        report = self.load("2", order_lines=rows + rows)
        self.assertEqual((report["order_lines"]["applied"], report["order_lines"]["repeated"], report["order_lines"]["rejected"]), (20, 20, 0))

    def test_warnings_report_what_cannot_be_decided(self):
        self.load("2", products=[("P2", "Lamp two", "Home", "Votaic", "100", "50")], customers=[("C2", "Trade", "A@example.com")], order_lines=[("O9", "1", "P1", "2", "100.00", "0")])
        found = ingest.warnings(self.db)
        self.assertEqual((found["sales lines held back"], found["percent of sales lines held back"], found["customers sharing an email"]), (1, 50.0, 1))
        self.assertEqual(found["supplier names that look alike"], [("Voltaic", "Votaic")])
