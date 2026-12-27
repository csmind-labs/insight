import json
import os
import tempfile
import unittest
from contextlib import closing
from unittest import mock

from fastapi.testclient import TestClient

from insight import access, api, compact, graph, groups, ingest, local, planner, reading, semantic, shop, snapshot, writer
from insight.tests import support
from insight.tuning import retail

INFO = {"name": "Corner Shop", "currency": "£", "place": "country", "lacks": shop.NEEDS, "words": {}, "home": "United Kingdom"}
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
        known = {"shop": INFO, "values": {"region": ["United States", "France", "Germany"]}}
        self.assertEqual(planner.reword("what do the French and germans buy", known), "what do the France and Germany buy")
        emirates = {"shop": INFO, "values": {"region": ["United Arab Emirates"]}}
        self.assertEqual(planner.reword("UAE and United Arab Emirates sales", emirates), "United Arab Emirates and United Arab Emirates sales")
        self.assertEqual(planner.reword("sales overseas in May", known), "sales outside United Kingdom in May")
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
            self.assertEqual(note, {"sales in Nov": "", "how are sales lately": "You gave no dates, so this uses the latest full quarter."}.get(question, "You gave no dates, so this covers all the data."))
        plan = self.plan("revenue", compare="previous_period")
        self.assertIn("latest full quarter", planner.dates(plan, "why did sales drop", self.known))
        history = [{"plan": {"metrics": [{"start": "2025-04-02", "end": "2025-04-30"}]}}]
        kept = self.plan("revenue", "2025-04-02", "2025-04-30")
        self.assertIn("last question", planner.dates(kept, "compare France and Ireland sales", self.known, history))
        self.assertEqual(planner.dates(kept, "and France?", self.known, history), "")

    def test_how_many_is_never_answered_with_money(self):
        for question, count in (("how many Jumbo Bag Red Retrospot did we sell in Q1 2025", "units"), ("how many orders in Q1", "orders"), ("how many mugs were refunded", "returned_units"), ("how many pounds did we make", "revenue"), ("how much did we sell", "revenue")):
            self.assertEqual(planner.counted(self.plan("revenue"), question).metrics[0].metrics, [count], question)
        self.assertIn("share of the total", planner.counted(self.plan("revenue"), "what share of sales is France").clarification)
        for question in ("how many customers bought from us", "how many different products did we sell"):
            self.assertIn("can't count that", planner.counted(self.plan("revenue"), question).clarification)

    def test_new_ways_to_split_and_a_new_measure(self):
        self.assertIn("Revenue", self.ask("revenue by day of the week in Q2 2025")["answer"])
        self.assertIn("day", self.ask("best day of sales in Q2 2025")["evidence"][0]["data"]["dimensions"])
        self.assertIn("Sales after refunds", self.ask("sales after refunds in Q2 2025")["answer"])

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
    KNOWN = {"shop": INFO, "values": {"region": ["France"], "product": ["REGENCY CAKESTAND 3 TIER", "RETRO CAKESTAND", "PARTY BUNTING", "VINTAGE PARTY BUNTING", "WHITE HANGING HEART T-LIGHT HOLDER", *(f"PLAIN ITEM {n}" for n in range(110))]},
             "first": semantic.date(2025, 1, 1), "last": semantic.date(2025, 12, 31)}

    def find(self, question, ranking=False, known=None):
        return reading.products(question, known or self.KNOWN, {}, ranking)

    def test_the_product_that_fits_best_is_used(self):
        for question, name in (("regency cakestand units", "REGENCY CAKESTAND 3 TIER"), ("white hanging heart t-light holders sold", "WHITE HANGING HEART T-LIGHT HOLDER"), ("vintage party buntings", "VINTAGE PARTY BUNTING"), ("party bunting sales", "PARTY BUNTING")):
            self.assertEqual(self.find(question), ([name], None), question)

    KITCHEN = {**KNOWN, "values": {"region": ["Germany"], "product": ["RED RETRO MUG", "BLUE SPOT MUG", "GREEN MUG", "OWL MUG", "TEA TOWEL BREAK TIME", *(f"PLAIN ITEM {n}" for n in range(110))]}}

    def test_a_word_for_several_products_becomes_a_group(self):
        self.assertEqual(self.find("how many mugs did Germany buy", known=self.KITCHEN), (["*mugs*"], None))
        self.assertEqual(self.find("how many towels did we sell", known=self.KITCHEN), (["TEA TOWEL BREAK TIME"], None))
        for question in ("break that down by country", "how many items did Germany buy", "best sellers in June 2025", "sales last month"):
            self.assertEqual(self.find(question, known=self.KITCHEN), (None, None), question)

    def test_a_product_that_does_not_exist_is_said(self):
        self.assertIn('No product has "red towel"', self.find("sales of red towel mug", known=self.KITCHEN)[1].replace("towel mug", "towel"))

    def test_a_season_is_not_a_product(self):
        self.assertIn("Do you mean a time", self.find("top sellers for xmas 2025")[1] or "")

    def test_top_three_only_keeps_the_group(self):
        before = {"metrics": ["units"], "where": {"product": ["*mugs*"]}, "from": "2025-01-01", "to": "2025-12-31"}
        short = compact.settle({"metrics": ["units"], "by": ["product"], "from": "2025-07-01", "to": "2025-09-30", "top": 3}, "top 3 only", self.KITCHEN, before)
        self.assertEqual((short["where"], short["by"], short["top"], short["from"]), ({"product": ["*mugs*"]}, ["product"], 3, "2025-01-01"))

    def test_an_explanation_is_given_only_when_asked_for(self):
        short = {"metrics": ["revenue"], "from": "2025-05-01", "to": "2025-05-31", "why": True}
        self.assertNotIn("why", compact.settle(dict(short), "sales in may 2025", self.KITCHEN))
        self.assertTrue(compact.settle(dict(short), "why did sales drop in may 2025", self.KITCHEN)["why"])

    def test_amounts_below_nothing_read_well(self):
        self.assertTrue(writer.show(-204, "currency").startswith("-"))
        self.assertNotIn("%", writer.change({"revenue": 8460, "revenue_previous": -204}, "revenue"))

    def test_a_word_the_data_cannot_explain_is_named(self):
        self.assertEqual(reading.unknown("how much did our staff sell", self.KITCHEN, {}), "staff")
        for question in ("how much did we sell in Germany", "wich products sel best", "how many mugs went back"):
            self.assertIsNone(reading.unknown(question, self.KITCHEN, {}), question)


class Groups(unittest.TestCase):
    def test_words_side_by_side_come_first(self):
        names = ("LUNCH BAG RED", "JUMBO BAG LUNCH SCENE", "LUNCH BAG OWL", "GLASS BOXES")
        self.assertEqual(groups.matching("*lunch bags*", names), ["LUNCH BAG RED", "LUNCH BAG OWL"])
        self.assertEqual(groups.matching("*box*", names), ["GLASS BOXES"])
        self.assertEqual(groups.matching("*teapot*", names), [])


class Dates(unittest.TestCase):
    KNOWN = {"first": semantic.date(2009, 12, 1), "last": semantic.date(2011, 12, 9)}

    def test_each_way_of_writing_a_period(self):
        for question, expected in {
            "sales last month": ["2011-11-01 2011-11-30"], "this month": ["2011-12-01 2011-12-09"], "sales on 5 December 2011": ["2011-12-05 2011-12-05"],
            "from 3 to 9 june 2011": ["2011-06-03 2011-06-09"], "week starting 14 November 2011": ["2011-11-14 2011-11-20"], "revnue in agust 2011": ["2011-08-01 2011-08-31"],
            "since march": ["2011-03-01 2011-12-09"], "2011-Q2": ["2011-04-01 2011-06-30"], "september 2011 compared to august": ["2011-09-01 2011-09-30", "2011-08-01 2011-08-31"],
            "may we see sales": [], "31 june 2011": [], "first half of 2011": ["2011-01-01 2011-06-30"], "july to september 2010": ["2010-07-01 2010-09-30"],
        }.items():
            with self.subTest(question):
                self.assertEqual([f"{a} {b}" for a, b in reading.periods(question, self.KNOWN)[0]], expected)

    def timing(self, question, previous=None):
        short = reading.timing({"from": "2011-07-01", "to": "2011-09-30"}, question, self.KNOWN, previous)
        return short["from"], short["to"], short.get("compare") or short.get("also")

    def test_two_periods_are_compared(self):
        self.assertEqual(self.timing("october vs november 2011"), ("2011-11-01", "2011-11-30", "previous_period"))
        self.assertEqual(self.timing("june 2011 against june 2010"), ("2011-06-01", "2011-06-30", "previous_year"))
        self.assertEqual(self.timing("march 2011 or august 2011"), ("2011-08-01", "2011-08-31", ["2011-03-01", "2011-03-31"]))

    def test_a_follow_up_counts_from_the_last_answer(self):
        before = {"from": "2011-09-01", "to": "2011-09-30"}
        self.assertEqual(self.timing("and the month before", before), ("2011-08-01", "2011-08-31", None))
        self.assertEqual(self.timing("only france", before)[:2], ("2011-09-01", "2011-09-30"))


class SideBySide(unittest.TestCase):
    """Two periods are both shown, whatever was asked before. Found by the owner on the live site."""
    PATH = support.snapshot_path()

    def ask(self, question, before=None, reply=None):
        context = dict(who=support.EXECUTIVE, path=self.PATH, run_id="t", llm=False)
        history = [{"question": before, "plan": graph.run(before, graph.Context(**context, local=False))["plan"].model_dump(mode="json")}] if before else []
        with mock.patch.object(local, "reply", return_value=json.dumps(reply)):
            return graph.run(question, graph.Context(**context, local=bool(reply), history=history))

    def test_two_months_after_a_monthly_question(self):
        month_by_month = {"metrics": ["revenue"], "by": ["month"], "from": "2026-09-01", "to": "2026-10-31"}
        for reply in (None, month_by_month):
            for question in ("WHAT SEPTEMBER TO OCTOBER COMPARISON", "september vs october", "september and october by month"):
                with self.subTest(question, model=bool(reply)):
                    result = self.ask(question, "sales by month in 2026", reply)
                    self.assertEqual(result["planned_by"], "local model" if reply else "rules")
                    self.assertEqual(result["answer"], "Revenue was $449,656 in October 2026, up 2.1% from $440,572 in September 2026 [M1].")

    def test_a_comparison_that_names_no_measure_is_about_sales(self):
        self.assertIn("$449,656 in October 2026, up 2.1%", self.ask("september to october comparison")["answer"])
        self.assertTrue(self.ask("compare the september and october policy documents")["plan"].documents)

    def test_a_date_the_model_garbles_is_read_from_the_question(self):
        result = self.ask("september to october comparison", reply={"metrics": ["revenue"], "from": "2026-09-01", "to": "2026-0101"})
        self.assertEqual(result["planned_by"], "local model")
        self.assertIn("up 2.1% from $440,572", result["answer"])

    def test_both_years_are_shown_month_by_month(self):
        for question in ("compare 2026 and 2025 by month", "monthly sales this year vs last year"):
            with self.subTest(question):
                self.assertEqual([q.start.year for q in self.ask(question)["plan"].metrics], [2026, 2025])
        self.assertEqual(len(self.ask("sales by month in 2026")["plan"].metrics), 1)

    def test_one_month_has_no_highest_and_lowest(self):
        self.assertEqual(self.ask("sales by month in october 2026")["answer"], "Revenue was $449,656 in October 2026 [M1].")

    def test_a_wrong_direction_between_two_months_is_caught(self):
        evidence = self.ask("september and october by month", "sales by month in 2026")["final_evidence"]
        self.assertEqual(writer.verify("Revenue was $449,656 in October, up 2.1% [M1].", evidence), [])
        self.assertTrue(writer.verify("Revenue fell to $449,656 in October [M1].", evidence))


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
