import json
import random
import unittest

from insight import config
from insight.planner import PlanError
from insight import compact
from insight.tuning import examples, score

KNOWN = examples.known_demo(score.Fixed)
PERIOD = {"from": "2026-07-01", "to": "2026-09-30"}


class Compact(unittest.TestCase):
    def test_a_short_plan_becomes_the_service_plan(self):
        plan = compact.expand({"metrics": ["revenue"], "by": ["region"], "where": {"category": ["home"]}, **PERIOD, "sort": "asc", "top": 3}, "q", KNOWN)
        query = plan.metrics[0]
        self.assertEqual((query.metrics, query.dimensions, query.filters, query.sort, query.limit), (["revenue"], ["region"], {"category": ["Home"]}, "asc", 3))
        self.assertEqual(plan.documents, [])

    def test_why_adds_a_breakdown_a_comparison_and_a_document_search(self):
        plan = compact.expand({"metrics": ["revenue"], "where": {"region": ["West"]}, **PERIOD, "why": True}, "why?", KNOWN)
        self.assertEqual([q.dimensions for q in plan.metrics], [[], ["category"]])
        self.assertEqual({q.compare for q in plan.metrics}, {"previous_year"})
        self.assertEqual(plan.documents, ["why?"])

    def test_anything_outside_the_catalogue_is_refused(self):
        for short in ({"metrics": ["revenue"], "where": {"region": ["Mars"]}, **PERIOD}, {"metrics": ["share_price"], **PERIOD}, {"metrics": ["revenue"], "where": {"colour": ["red"]}, **PERIOD},
                      {"metrics": ["revenue"]}, {"metrics": ["out_of_stock_rate"], "by": ["channel"], **PERIOD}, {"metrics": ["revenue"], "from": "2026-09-30", "to": "2026-07-01"}, {}):
            with self.subTest(short), self.assertRaises(PlanError):
                compact.expand(short, "q", KNOWN)
        for text in ("no plan here", "{broken", "}{"):
            with self.subTest(text), self.assertRaises(PlanError):
                compact.read(text)

    def test_reply_that_is_not_an_object_is_refused(self):
        with self.assertRaises(PlanError):
            compact.expand([], "q", KNOWN)

    def test_a_long_product_list_is_cut_to_those_the_question_names(self):
        text = compact.prompt("how many Camp Stoves did we sell", KNOWN)[1]["content"]
        self.assertIn("Camp Stove", text)
        self.assertNotIn("Wool Rug", text)


class Examples(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.dropped = examples.write(1500, 11)

    def test_no_question_is_close_to_an_evaluation_question(self):
        overlap = examples.Overlap(v for values in KNOWN["values"].values() for v in values)
        asked = [r["messages"][1]["content"].split("question: ")[-1] for r in self.rows]
        self.assertFalse([q for q in asked if overlap(q)])
        for case in json.loads((config.HERE / "eval" / "planner_test.json").read_text(encoding="utf-8")):
            self.assertTrue(overlap(case["q"]), case["q"])

    def test_every_kind_is_written_and_every_answer_is_json(self):
        self.assertEqual({r["kind"] for r in self.rows}, {k.__name__ for k in examples.KINDS})
        for row in self.rows:
            json.loads(row["answer"])

    def test_same_seed_gives_the_same_examples(self):
        self.assertEqual(examples.write(50, 3)[0], examples.write(50, 3)[0])

    def test_relative_periods_follow_the_data(self):
        for _ in range(200):
            _, start, end, _ = examples.period(random.Random(_), KNOWN, ("relative",))
            self.assertLessEqual(end, KNOWN["last"])
            self.assertLessEqual(start, end)


class Scoring(unittest.TestCase):
    def test_the_expected_plan_passes_and_a_wrong_one_does_not(self):
        cases = json.loads((config.HERE / "eval" / "planner_test.json").read_text(encoding="utf-8"))
        for case in cases:
            short = {"documents": True} if case["kind"] == "documents" else {"outside": "X"} if case["kind"] == "outside" else {
                "metrics": case["m"][:1] if case.get("any") else case["m"], "by": case.get("by", []), "where": case.get("where", {}), "from": case["from"], "to": case["to"], "compare": case.get("vs", "previous_year" if case["kind"] == "why" else "none"), "why": case["kind"] == "why"}
            self.assertEqual(score.problems(case, compact.expand(short, case["q"], KNOWN), KNOWN), [], case["id"])
            wrong = {"metrics": ["discount_rate"], **PERIOD} if case["kind"] in ("documents", "outside") else {**short, "from": "2025-02-03", "to": "2025-02-04"}
            self.assertTrue(score.problems(case, compact.expand(wrong, case["q"], KNOWN), KNOWN), case["id"])


if __name__ == "__main__":
    unittest.main()
