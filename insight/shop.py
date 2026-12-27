"""Builds a snapshot from one shop's sales, when that is all the shop has.

The demo retailer has stores, costs, stock and targets. A small shop has a list
of sales. The same tables are filled with what exists, and ``lacks`` records the
rest, so the service says "your data does not include costs" and never guesses.
"""
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

DEMO = {"name": "Harbour & Pine", "currency": "$", "place": "region", "lacks": {}, "words": {}, "sample": True}
# What each measure or breakdown needs, in words a shop owner would use.
NEEDS = {"gross_profit": "what products cost you", "gross_margin": "what products cost you", "discount_rate": "discounts", "out_of_stock_rate": "stock levels",
         "revenue_target": "sales targets", "target_attainment": "sales targets", "return_rate": "which sale each return belongs to",
         "category": "product categories", "store": "separate stores", "supplier": "suppliers", "channel": "where each sale was made", "segment": "customer types", "return_reason": "reasons for returns"}
# How people ask for those things. A question that does is told so, whatever the planner made of it.
NAMED = {"gross_profit": r"profits?|profitab\w+|margins?|mark-?ups?", "discount_rate": r"discount(?:s|ed|ing)?|markdowns?", "out_of_stock_rate": r"stock|inventory|sold out|restock\w*", "revenue_target": r"targets?|budgets?|goals?|quotas?",
         "category": r"categor(?:y|ies)|departments?", "store": r"branch(?:es)?|stores?", "supplier": r"suppliers?|vendors?|wholesalers?", "segment": r"customer (?:types?|groups?|segments?)",
         "return_reason": r"reasons? .{0,40}(?:return|sent back|refund)\w*|return reasons?|why (?:do|did|are|were) .{0,40}(?:return|sen[dt]|bring|brought|refund)\w*"}
# "French sales", "the Germans". Used when a shop's places are countries.
PEOPLE = {"Australia": "australians?|aussies?", "Austria": "austrians?", "Belgium": "belgians?", "Brazil": "brazilians?", "Canada": "canadians?", "Cyprus": "cypriots?", "Czech Republic": "czechs?", "Denmark": "danish|danes?",
          "Finland": "finnish|finns?", "France": "french", "Germany": "germans?", "Greece": "greeks?", "Iceland": "icelandic", "India": "indians?", "Ireland": "irish|eire", "Israel": "israelis?", "Italy": "italians?", "Japan": "japanese",
          "Lebanon": "lebanese", "Lithuania": "lithuanians?", "Netherlands": "dutch|holland", "New Zealand": "new zealanders?|kiwis?", "Nigeria": "nigerians?", "Norway": "norwegians?", "Poland": "(?-i:Polish|Poles?)", "Portugal": "portuguese",
          "South Africa": "south africans?", "Spain": "spanish|spaniards?", "Sweden": "swedish|swedes?", "Switzerland": "swiss", "Thailand": "thais?", "United Arab Emirates": "uae|emirates",
          "United Kingdom": "uk|u\\.k\\.|great britain|britain|british|brits?|england|english", "United States": "usa|(?-i:US|U\\.S\\.)|the states|america|americans?"}
ABROAD = r"overseas|abroad|foreign|international|internationally|exports?|exported|non-uk"
FACTS = """
DROP TABLE mart_sales; DROP TABLE mart_returns;
CREATE TABLE mart_sales AS SELECT date, substr(date,1,7) AS month, substr(date,1,4)||'-Q'||((CAST(substr(date,6,2) AS INT)+2)/3) AS quarter, place AS region, '' AS store,
  '' AS channel, '' AS segment, product, '' AS category, '' AS supplier, sale AS order_id, quantity, quantity*price AS gross_revenue, quantity*price AS revenue, NULL AS cost, 0 AS returned_units
FROM lines WHERE kind='sale' ORDER BY date;
CREATE TABLE mart_returns AS SELECT date, substr(date,1,7) AS month, substr(date,1,4)||'-Q'||((CAST(substr(date,6,2) AS INT)+2)/3) AS quarter, place AS region, '' AS store,
  '' AS channel, '' AS segment, product, '' AS category, '' AS supplier, '' AS return_reason, quantity, quantity*price AS refund
FROM lines WHERE kind='return' ORDER BY date;
"""


def build(store, lines, info, cleaning=(), read=0):
    """Publish ``lines`` of (kind, sale, date, product, quantity, price, place).

    ``kind`` is "sale" or "return", and quantities are positive for both.
    """
    from insight import ingest      # only a load needs it, and the API imports this module
    lines = list(lines)
    if not any(line[0] == "sale" for line in lines):
        raise ingest.BatchRejected("The file has no sales")
    with TemporaryDirectory() as folder:
        candidate = Path(folder) / "candidate.db"
        with closing(sqlite3.connect(candidate)) as db:
            db.executescript(ingest.SCHEMA)
            db.executescript(ingest.MARTS)
            db.execute("CREATE TEMP TABLE lines(kind TEXT, sale TEXT, date TEXT, product TEXT, quantity INT, price REAL, place TEXT)")
            db.executemany("INSERT INTO lines VALUES(?,?,?,?,?,?,?)", lines)
            db.executescript(ingest.DROP_ROLLUPS + FACTS + ingest.ROLLUPS)
            db.execute("DELETE FROM catalogue WHERE value=''")
            db.execute("CREATE TABLE shop(info TEXT NOT NULL)")
            db.execute("INSERT INTO shop VALUES(?)", (json.dumps({**DEMO, "sample": False, **info}),))
            stored = db.execute("SELECT (SELECT SUM(revenue) FROM mart_sales), (SELECT SUM(revenue) FROM mart_sales_product), COALESCE((SELECT SUM(refund) FROM mart_returns),0)").fetchone()
            given = [sum(q * p for kind, _, _, _, q, p, _ in lines if kind == wanted) for wanted in ("sale", "sale", "return")]
            checks = {"sales and refunds match the cleaned file": all(abs(a - b) < .01 for a, b in zip(stored, given)),
                      "every sale has a product, place and date": not any(None in line or "" in line for line in lines)}
            if not all(checks.values()):
                raise ingest.BatchRejected("Quality checks failed: " + "; ".join(name for name, passed in checks.items() if not passed))
            taken = len(lines)
            report = {"tables": {"sales_lines": {"rows": read or taken, "applied": taken, "rejected": (read or taken) - taken, "ignored": 0}},
                      "documents": {"documents": 0, "embedded": 0, "blocked": 0}, "checks": checks, "warnings": {}, "cleaning": list(cleaning)}
            now = datetime.now(timezone.utc)
            db.execute("INSERT INTO batches VALUES(?,?,?,?)", (info["name"], "", now.isoformat(timespec="seconds"), json.dumps(report)))
            db.commit()
            db.execute("VACUUM")
        version = f"shop-{now:%Y%m%d%H%M%S}"
        store.publish(candidate, version, store.current()[1])
    return version, report


def of(known):
    return known.get("shop", DEMO)


def read(db):
    """The shop a snapshot belongs to. A snapshot without one is the demo retailer."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='shop'").fetchone():
        return DEMO
    return json.loads(db.execute("SELECT info FROM shop").fetchone()[0])
