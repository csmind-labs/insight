import json
import os
import tempfile
import unittest
from contextlib import closing
from unittest import mock

from fastapi.testclient import TestClient

from insight import access, api, compact, graph, ingest, local, planner, semantic, shop, snapshot, writer
from insight.tests import support
from insight.tuning import retail

INFO = {"name": "Corner Shop", "currency": "£", "place": "country", "lacks": shop.NEEDS, "words": retail.WORDS}
LINES = [("sale", "1", "2025-04-02", "RED MUG", 10, 2.0, "United Kingdom"), ("sale", "1", "2025-04-02", "BLUE MUG", 1, 5.0, "United Kingdom"), ("sale", "2", "2025-05-03", "RED MUG", 4, 2.0, "France"),
         ("sale", "3", "2025-06-09", "TEA TOWEL", 3, 4.0, "Ireland"), ("return", "C1", "2025-06-10", "RED MUG", 2, 2.0, "United Kingdom")]


class Shop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        cls.folder, cls.store = folder.name, snapshot.LocalStore(folder.name)
        cls.version, cls.report = shop.build(cls.store, LINES, INFO, [{"what": "Removed repeats", "rows": 1, "value": 9}], 6)
        cls.path = cls.store.path(cls.version)
        cls.known = semantic.catalogue(cls.path, support.EXECUTIVE)

    def ask(self, question, who=support.EXECUTIVE):
        return graph.run(question, graph.Context(who=who, path=self.path, run_id="t", llm=False, local=False))

    def test_sales_and_refunds_are_added_up_in_the_shops_currency(self):
        self.assertIn("£45", self.ask("What was revenue in Q2 2025?")["answer"])
        self.assertIn("£4.00", self.ask("How much was refunded in June 2025? refunds")["answer"])
        self.assertIn("Orders were 3", self.ask("how many orders in Q2 2025")["answer"])

    def test_people_say_countries_their_own_way(self):
        self.assertIn("£25", self.ask("UK revenue in Q2 2025")["answer"])
        self.assertIn("£12", self.ask("irish revenue in Q2 2025")["answer"])
        self.assertTrue(self.ask("revenue by country in Q2 2025")["answer"].startswith("Revenue in 2 April 2025 to 9 June 2025: United Kingdom £25"))

    def test_a_country_can_be_left_out(self):
        self.assertTrue(self.ask("revenue by country outside the UK in Q2 2025")["answer"].startswith("Revenue in 2 April 2025 to 9 June 2025 for all countries except United Kingdom: Ireland £12"))
        self.assertEqual(planner.exclusions("sales without a break", self.known), ("sales without a break", {}))
        self.assertEqual(planner.exclusions("sales except United Kingdom, France in May", self.known), ("sales in May", {"region": ["United Kingdom", "France"]}))
        self.assertEqual(planner.exclusions("excluding United Kingdom, what did France buy", self.known)[1], {"region": ["United Kingdom"]})
        self.assertIn("can't leave out single products", self.ask("revenue in Q2 2025 excluding red mug")["answer"])

    def test_us_is_a_country_only_in_capitals(self):
        known = {"shop": INFO}
        self.assertEqual(planner.reword("who buys the most from us?", known), "who buys the most from us?")
        self.assertEqual(planner.reword("US and U.S. sales, usa sales", known), "United States and United States sales, United States sales")

    def test_leaving_out_everything_is_said_plainly(self):
        state = self.ask("revenue in Q2 2025 outside the UK, France and Ireland")
        self.assertEqual(state["status"], "clarify")
        self.assertIn("nothing left to show", state["answer"])

    def test_a_question_without_dates_says_what_was_assumed(self):
        answer = self.ask("revenue by country")["answer"]
        self.assertIn("Revenue in 2 April 2025 to 9 June 2025: United Kingdom £25", answer)
        self.assertIn("You gave no dates, so this covers all the data.", answer)
        self.assertNotIn("no dates", self.ask("revenue by country in Q2 2025")["answer"])

    def plan(self, metric, start="2025-01-01", end="2025-03-31", **more):
        return planner.Plan(metrics=[{"metrics": [metric], "start": start, "end": end, **more}])

    def test_which_dates_are_assumed(self):
        first, last = self.known["first"], self.known["last"]
        for question, wide in (("compare France and Ireland sales", True), ("sales by month", True), ("sales in Nov", False), ("how are sales lately", False)):
            plan = self.plan("revenue")
            note = planner.dates(plan, question, self.known)
            self.assertEqual((plan.metrics[0].start, plan.metrics[0].end) == (first, last), wide, question)
            self.assertIn("all the data" if wide else "latest full quarter", note)
        plan = self.plan("revenue", compare="previous_period")
        self.assertIn("latest full quarter", planner.dates(plan, "why did sales drop", self.known))
        history = [{"plan": {"metrics": [{"start": "2025-04-02", "end": "2025-04-30"}]}}]
        kept = self.plan("revenue", "2025-04-02", "2025-04-30")
        self.assertIn("last question", planner.dates(kept, "compare France and Ireland sales", self.known, history))
        self.assertEqual(planner.dates(kept, "and France?", self.known, history), "")

    def test_how_many_is_never_answered_with_money(self):
        for question, count in (("how many Jumbo Bag Red Retrospot did we sell in Q1 2025", "units"), ("how many orders in Q1", "orders"), ("how many mugs were refunded", "returned_units"), ("how many pounds did we make", "revenue"), ("how much did we sell", "revenue")):
            self.assertEqual(planner.counted(self.plan("revenue"), question).metrics[0].metrics, [count], question)
        for question in ("how many customers bought from us", "how many different products did we sell"):
            self.assertIn("can't count that", planner.counted(self.plan("revenue"), question).clarification)

    def test_what_the_shop_never_recorded_is_said_plainly(self):
        for question, thing in (("profit in Q2 2025", "what products cost you"), ("out of stock rate in Q2 2025", "stock levels"), ("did we hit target in Q2 2025", "sales targets"), ("revenue by category in Q2 2025", "product categories")):
            state = self.ask(question)
            self.assertEqual(state["status"], "clarify", question)
            self.assertIn(f"does not include {thing}", state["answer"])

    def test_another_company_is_refused_in_the_shops_name(self):
        answer = self.ask("What was Walmart's revenue in Q2 2025?")["answer"]
        self.assertIn("Corner Shop", answer)
        self.assertNotIn("Harbour", answer)

    def test_a_regional_manager_role_sees_none_of_it(self):
        with self.assertRaises(access.Denied):
            semantic.catalogue(self.path, support.WEST)
        with closing(access.restricted(self.path, support.WEST)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sales").fetchone()[0], 0)

    def test_rows_can_be_counted_without_opening_the_tables(self):
        with closing(access.restricted(self.path, support.EXECUTIVE)) as db:
            self.assertEqual(access.run(db, "SELECT COUNT(*) FROM sales")[1], [[4]])
            for sql in ("SELECT COUNT(*) FROM mart_sales", "SELECT COUNT(*) FROM orders", "WITH sales AS (SELECT cost FROM mart_sales) SELECT COUNT(*) FROM sales"):
                with self.subTest(sql), self.assertRaises(access.QueryError):
                    access.run(db, sql)

    def test_a_file_that_cannot_be_trusted_is_not_published(self):
        for lines in ([], [LINES[4]], [("sale", "1", "2025-04-02", "", 1, 2.0, "France")]):
            with self.assertRaises(ingest.BatchRejected):
                shop.build(self.store, lines, INFO)
        self.assertEqual(self.store.current()[0], self.version)

    def test_the_screens_get_only_what_the_shop_has(self):
        with mock.patch.dict(os.environ, {"INSIGHT_VAR": self.folder, "INSIGHT_AUTH": "dev", "INSIGHT_PLANNER": "rules"}), mock.patch.dict(api._current, clear=True):
            client = TestClient(api.app)
            me, overview, data = (client.get(f"/v1/{name}").json() for name in ("me", "overview", "data"))
        self.assertEqual((me["shop"]["name"], me["shop"]["currency"], me["documents"]), ("Corner Shop", "£", False))
        self.assertEqual((me["scope"], me["finance"]), ("all countries", False))
        self.assertNotIn("gross_margin", [m["name"] for m in me["metrics"]])
        self.assertIsNone(overview["stock"])
        self.assertEqual(data["batches"][0]["cleaning"][0]["rows"], 1)

    def test_the_demo_keeps_its_own_name_and_currency(self):
        self.ask("UK revenue in Q2 2025")
        state = graph.run("What was total revenue in Q3 2026?", graph.Context(who=support.EXECUTIVE, path=support.snapshot_path(), run_id="t", llm=False, local=False))
        self.assertIn("$", state["answer"])
        self.assertIn("Harbour & Pine", graph.run("What was SAP's revenue?", graph.Context(who=support.EXECUTIVE, path=support.snapshot_path(), run_id="t", llm=False, local=False))["answer"])


class LongCatalogue(unittest.TestCase):
    KNOWN = {"shop": INFO, "values": {"region": ["France"], "product": ["REGENCY CAKESTAND 3 TIER", "PARTY BUNTING", "VINTAGE PARTY BUNTING", "WHITE HANGING HEART T-LIGHT HOLDER", *(f"PLAIN ITEM {n}" for n in range(40))]},
             "first": semantic.date(2025, 1, 1), "last": semantic.date(2025, 12, 31)}

    def product(self, question, planned):
        return compact.settle({"metrics": ["units"], "where": {"product": [planned]}, "from": "2025-01-01", "to": "2025-12-31"}, question, self.KNOWN)

    def test_the_product_that_fits_best_is_used(self):
        self.assertEqual(self.product("regency cakestand units", "PARTY BUNTING")["where"], {"product": ["REGENCY CAKESTAND 3 TIER"]})
        self.assertEqual(self.product("white hanging heart t-light holders sold", "WHITE HANGING HEART T-LIGHTHOLDER")["where"], {"product": ["WHITE HANGING HEART T-LIGHT HOLDER"]})
        self.assertEqual(self.product("vintage party buntings", "PARTY BUNTING")["where"], {"product": ["VINTAGE PARTY BUNTING"]})

    def test_a_product_word_is_never_dropped(self):
        known = {**self.KNOWN, "values": {"region": ["Germany"], "product": ["RED RETRO MUG", "BLUE SPOT MUG", "TEA TOWEL BREAK TIME", *(f"PLAIN ITEM {n}" for n in range(100))]}}

        def check(question, **filters):
            return planner.overlooked(planner.Plan(metrics=[{"metrics": ["units"], "start": "2025-01-01", "end": "2025-03-31", "filters": filters}]), question, known).clarification
        self.assertIn('2 products have "mugs" in the name', check("how many mugs did Germany buy"))
        self.assertIn("TEA TOWEL", check("how many towels did we sell"))
        self.assertIsNone(check("break that down by country"))
        self.assertIsNone(check("how many items did Germany buy"))
        self.assertIsNone(check("how many blue spot mugs did we sell", product=["BLUE SPOT MUG"]))

    def test_it_asks_when_several_fit(self):
        self.assertIn("Which product", self.product("plain item sales", "PLAIN ITEM 3")["clarification"])


class Cleaning(unittest.TestCase):
    def row(self, invoice, code, quantity, at, price="2.0", customer=1, name="MUG", country="EIRE"):
        return (invoice, code, name, quantity, at, price, customer, country)

    def test_each_rule(self):
        first = [self.row("1", "11111", 5, "2010-12-01 09:00:00"), self.row("2", "11111", 1, "2010-12-02 09:00:00"), self.row("2", "11111", 1, "2010-12-02 09:00:00")]
        second = [first[0], first[1], first[2],                                      # the same days again in the next sheet
                  self.row("3", "POST", 1, "2010-12-03 09:00:00"), self.row("4", "11111", 9, "2010-12-03 09:00:00", price="0"), self.row("5", "11111", 1, "2010-12-03 09:00:00", price="900"),
                  self.row("6", "11111", 80, "2010-12-04 09:00:00"), self.row("C7", "11111", -80, "2010-12-04 09:10:00"),        # cancelled in minutes
                  self.row("C8", "11111", -5, "2010-12-20 09:00:00"), self.row("9", "11111", 2, "2010-12-21 09:00:00", customer=None)]
        lines, done = retail.clean(first + second)
        self.assertEqual([(kind, sale, quantity) for kind, sale, _, _, quantity, *_ in lines], [("sale", "1", 5), ("sale", "2", 1), ("sale", "2", 1), ("return", "C8", 5), ("sale", "9", 2)])
        self.assertEqual([d["rows"] for d in done], [3, 1, 1, 1, 1, 1])
        self.assertEqual(lines[0][6], "Ireland")


if __name__ == "__main__":
    unittest.main()
