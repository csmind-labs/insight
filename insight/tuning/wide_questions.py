"""Writes the 200-question test about the real shop: 100 open questions and 100 locked ones.

The questions copy how people type: no dates, slips, slang, short forms and
groups of products. Every true answer is SQL on the raw file (views ``s`` for
sales and ``r`` for refunds in ``score_shop``), written before the app was asked.

Fixed before the first run:
- sales are product sales before refunds, cleaned as in eval/retail.md
- "best seller" may be by units or by revenue
- no dates means all the data (D-6), or the latest full quarter for "why"
- today is the last day of the data, 9 December 2011: this year is 2011, last month is November 2011
- right: every true figure is stated. Declined: the app asks back or says it can't. Wrong: anything else
- asking back counts as right only where a person would also have to ask (``ask``)

Run: python -m insight.tuning.wide_questions
"""
import json
import random
from calendar import monthrange

from insight import config

ALL = "d IS NOT NULL"
CASES = []


def per(a, b=None):
    """2011, 2011-05, 2011Q3, or two days."""
    if b:
        return f"d BETWEEN '{a}' AND '{b}'"
    if "Q" in a:
        year, q = int(a[:4]), int(a[5])
        return f"d BETWEEN '{year}-{q * 3 - 2:02}-01' AND '{year}-{q * 3:02}-{monthrange(year, q * 3)[1]}'"
    return f"strftime(d,'%Y-%m')='{a}'" if "-" in a else f"year(d)={a}"


WHAT = {"revenue": ("SUM(val)", "s"), "units": ("SUM(quantity)", "s"), "orders": ("COUNT(DISTINCT invoice)", "s"), "aov": ("SUM(val)/COUNT(DISTINCT invoice)", "s"),
        "refunds": ("SUM(val)", "r"), "returned": ("SUM(quantity)", "r")}


def quoted(text):
    return "'" + text.replace("'", "''") + "'"


def cond(when, country=None, product=None, like=None, no=None):
    parts = [when]
    parts += [f"country={quoted(country)}"] if country else []
    parts += [f"name={quoted(product)}"] if product else []
    parts += [f"name LIKE '%{like}%'"] if like else []
    parts += [f"country NOT IN ({','.join(map(quoted, no))})"] if no else []
    return " AND ".join(parts)


def val(what, when=ALL, **where):
    expression, table = WHAT[what]
    return f"SELECT {expression} FROM {table} WHERE {cond(when, **where)}"


def top(by, what, when=ALL, n=1, order="DESC", **where):
    """The n-th row of a ranking. The marker also reads the rows after it, to check the order."""
    expression, table = WHAT[what]
    key = {"month": "strftime(d,'%Y-%m')", "product": "name", "country": "country", "day": "d", "weekday": "dayname(d)", "quarter": "concat(year(d),'-Q',quarter(d))"}[by]
    return f"SELECT {key} k,{expression} v FROM {table} WHERE {cond(when, **where)} GROUP BY 1 ORDER BY v {order},k LIMIT 1 OFFSET {n - 1}"


def add(kind, question, *truths, either=None, after=None, ask=False):
    """truths: every one must be stated. either: other full sets of truths that are also right."""
    case = {"kind": kind, "question": question}
    if after:
        case["after"] = after
    if truths:
        case["accept"] = [list(truths), *(e if isinstance(e, list) else [e] for e in either or ())]
    if ask:
        case["ask"] = True
    CASES.append(case)


CAKE, HEART, JUMBO, PARTY, BIRD, PAPER, CHILLI, POPCORN = "REGENCY CAKESTAND 3 TIER", "WHITE HANGING HEART T-LIGHT HOLDER", "JUMBO BAG RED RETROSPOT", "PARTY BUNTING", "ASSORTED COLOUR BIRD ORNAMENT", "PAPER CHAIN KIT 50'S CHRISTMAS", "CHILLI LIGHTS", "SMALL POPCORN HOLDER"
RABBIT, UNION, BLACKBOARD, GLIDER, GIN = "RABBIT NIGHT LIGHT", "DOORMAT UNION FLAG", "WOOD BLACK BOARD ANT WHITE FINISH", "WORLD WAR 2 GLIDERS ASSTD DESIGNS", "GIN + TONIC DIET METAL SIGN"

# --- one figure, with dates ----------------------------------------------
add("dated", "how much did we take in march 2011", val("revenue", per("2011-03")))
add("dated", "whats our total for october 2010", val("revenue", per("2010-10")))
add("dated", "sales last month?", val("revenue", per("2011-11")))
add("dated", "how did we do this month so far", val("revenue", per("2011-12")))
add("dated", "revenue this quarter", val("revenue", per("2011Q4")))
add("dated", "how much money came in last quarter", val("revenue", per("2011Q3")))
add("dated", "total sales last year", val("revenue", per("2010")))
add("dated", "what did we turn over in 2010", val("revenue", per("2010")))
add("dated", "sales for the first half of 2011", val("revenue", per("2011-01-01", "2011-06-30")))
add("dated", "second half of 2010 sales", val("revenue", per("2010-07-01", "2010-12-31")))
add("dated", "how much did we sell on 5 december 2011", val("revenue", per("2011-12-05", "2011-12-05")))
add("dated", "takings between 10 and 20 june 2011", val("revenue", per("2011-06-10", "2011-06-20")))
add("dated", "sales in the week starting 14 november 2011", val("revenue", per("2011-11-14", "2011-11-20")))
add("dated", "sales from april to july 2011", val("revenue", per("2011-04-01", "2011-07-31")))
add("dated", "how much have we made since september", val("revenue", per("2011-09-01", "2011-12-09")))
add("dated", "nov 2011 revenue pls", val("revenue", per("2011-11")))
add("dated", "revnue in agust 2011", val("revenue", per("2011-08")))
add("dated", "Q2 2010 orders", val("orders", per("2010Q2")))
add("dated", "number of sales we made in april 2010", val("orders", per("2010-04")), either=[val("units", per("2010-04"))], ask=True)
add("dated", "how many orders came in last month", val("orders", per("2011-11")))
add("dated", "how many items did we ship in july 2011", val("units", per("2011-07")))
add("dated", "units sold feb 2010", val("units", per("2010-02")))
add("dated", "whats the average spend per order in 2011", val("aov", per("2011")))
add("dated", "average basket in november 2010", val("aov", per("2010-11")))
add("dated", "how much did we give back in refunds in q3 2011", val("refunds", per("2011Q3")))
add("dated", "refunds in june 2010?", val("refunds", per("2010-06")))
add("dated", "how many things got sent back in 2010", val("returned", per("2010")))
add("dated", "how much did the germans spend with us in 2010", val("revenue", per("2010"), country="Germany"))
add("dated", "french sales 2011", val("revenue", per("2011"), country="France"))
add("dated", "what did we sell to holland in 2011", val("revenue", per("2011"), country="Netherlands"))
add("dated", "how much did we sell to the states in 2011", val("revenue", per("2011"), country="USA"))
add("dated", "orders from spain in 2010", val("orders", per("2010"), country="Spain"))
add("dated", "aussie sales q1 2011", val("revenue", per("2011Q1"), country="Australia"))
add("dated", "switzerland units 2011", val("units", per("2011"), country="Switzerland"))
add("dated", "sales outside the uk in 2010", val("revenue", per("2010"), no=["United Kingdom"]))
add("dated", "how much did we make from overseas customers in 2011", val("revenue", per("2011"), no=["United Kingdom"]))
add("dated", "how many rabbit night lights went in november 2011", val("units", per("2011-11"), product=RABBIT))
add("dated", "chilli lights sales in 2010", val("revenue", per("2010"), product=CHILLI))
add("dated", "how many regancy cakestands did we sell in 2011", val("units", per("2011"), product=CAKE), ask=True)
add("dated", "cakestand revenue in q4 2010", val("revenue", per("2010Q4"), product=CAKE), ask=True)
add("dated", "how many bird ornaments did we sell in 2011", val("units", per("2011"), product=BIRD), either=[val("units", per("2011"), like="BIRD ORNAMENT")], ask=True)
add("dated", "party bunting orders in may 2011", val("orders", per("2011-05"), product=PARTY))
add("dated", "how much did the small popcorn holders bring in this year", val("revenue", per("2011"), product=POPCORN))
add("dated", "union flag doormat units in 2010", val("units", per("2010"), product=UNION))

# --- one figure, no dates ------------------------------------------------
add("undated", "how much have we sold", val("revenue"))
add("undated", "total revenue", val("revenue"))
add("undated", "how many orders have we had", val("orders"))
add("undated", "whats our average order value", val("aov"))
add("undated", "how much have we refunded", val("refunds"))
add("undated", "how many items have been returned", val("returned"))
add("undated", "sales in germany", val("revenue", country="Germany"))
add("undated", "how much does japan buy from us", val("revenue", country="Japan"))
add("undated", "how many orders from italy", val("orders", country="Italy"))
add("undated", "belgium refunds", val("refunds", country="Belgium"))
add("undated", "how many party buntings have we sold", val("units", product=PARTY))
add("undated", "revenue from chilli lights", val("revenue", product=CHILLI))
add("undated", "how many wwii gliders did we sell", val("units", product=GLIDER), ask=True)
add("undated", "how much did we make on the white hanging heart t light holder", val("revenue", product=HEART))
add("undated", "how many gin and tonic signs have we sold", val("units", product=GIN), ask=True)
add("undated", "how many jumbo bag red retrospot went to france", val("units", country="France", product=JUMBO))
add("undated", "what do irish customers spend per order", val("aov", country="EIRE"))
add("undated", "sales everywhere except the uk", val("revenue", no=["United Kingdom"]))
add("undated", "hong kong total", val("revenue", country="Hong Kong"))
add("undated", "units sold to denmark and norway", "SELECT SUM(quantity) FROM s WHERE country IN ('Denmark','Norway')", either=[[top("country", "units", "country IN ('Denmark','Norway')"), top("country", "units", "country IN ('Denmark','Norway')", 2)]])

# --- best, worst and lists -----------------------------------------------
add("ranking", "whats our best seller", top("product", "units"), either=[top("product", "revenue")])
add("ranking", "best selling item this year", top("product", "units", per("2011")), either=[top("product", "revenue", per("2011"))])
add("ranking", "what sold most last month", top("product", "units", per("2011-11")), either=[top("product", "revenue", per("2011-11"))])
add("ranking", "top 5 products in 2010 by money", top("product", "revenue", per("2010")), top("product", "revenue", per("2010"), 5))
add("ranking", "give me the top 3 items by quantity for q3 2011", top("product", "units", per("2011Q3")), top("product", "units", per("2011Q3"), 3))
add("ranking", "which product makes us the most money", top("product", "revenue"))
add("ranking", "what are people buying in france", top("product", "units", country="France"), either=[top("product", "revenue", country="France")])
add("ranking", "most popular product in germany 2011", top("product", "units", per("2011"), country="Germany"), either=[top("product", "revenue", per("2011"), country="Germany")])
add("ranking", "top seller in ireland last year", top("product", "units", per("2010"), country="EIRE"), either=[top("product", "revenue", per("2010"), country="EIRE")])
add("ranking", "what gets returned the most", top("product", "returned"), either=[top("product", "refunds")])
add("ranking", "which item did we refund the most money on in 2011", top("product", "refunds", per("2011")))
add("ranking", "worst items for returns in 2010", top("product", "returned", per("2010")), either=[top("product", "refunds", per("2010"))])
add("ranking", "who are our top 5 countries", top("country", "revenue"), top("country", "revenue", n=5))
add("ranking", "biggest market after the uk", top("country", "revenue", no=["United Kingdom"]))
add("ranking", "which country orders most often outside the uk in 2011", top("country", "orders", per("2011"), no=["United Kingdom"]))
add("ranking", "which country spends the most per order in 2011", top("country", "aov", per("2011")))
add("ranking", "smallest country by sales in 2011", top("country", "revenue", per("2011"), order="ASC"))
add("ranking", "where do we get the most returns from, not counting the uk", top("country", "returned", no=["United Kingdom"]), either=[top("country", "refunds", no=["United Kingdom"])])
add("ranking", "what was our best month ever", top("month", "revenue"))
add("ranking", "worst month in 2011 for sales", top("month", "revenue", per("2011"), order="ASC"), either=[top("month", "revenue", per("2011-01-01", "2011-11-30"), order="ASC")])
add("ranking", "which month had the most orders in 2010", top("month", "orders", per("2010")))
add("ranking", "busiest month for party bunting", top("month", "units", product=PARTY), either=[top("month", "revenue", product=PARTY), top("month", "orders", product=PARTY)])
add("ranking", "best day of sales in 2011", top("day", "revenue", per("2011")))
add("ranking", "which quarter was strongest", top("quarter", "revenue"))
add("ranking", "sales by country last month", top("country", "revenue", per("2011-11")), top("country", "revenue", per("2011-11"), 2))
add("ranking", "break down 2011 refunds by country", top("country", "refunds", per("2011")), top("country", "refunds", per("2011"), 2))
add("ranking", "top 3 countries for the regency cakestand 3 tier", top("country", "revenue", product=CAKE), top("country", "revenue", n=3, product=CAKE), either=[[top("country", "units", product=CAKE), top("country", "units", n=3, product=CAKE)]])
add("ranking", "who buys the most rabbit night lights apart from the uk", top("country", "units", product=RABBIT, no=["United Kingdom"]), either=[top("country", "revenue", product=RABBIT, no=["United Kingdom"])])
add("ranking", "top 5 sellers for xmas 2010", top("product", "units", per("2010-12")), either=[top("product", "revenue", per("2010-12")), top("product", "units", per("2010Q4")), top("product", "revenue", per("2010Q4"))], ask=True)
add("ranking", "what sells best in the netherlands", top("product", "units", country="Netherlands"), either=[top("product", "revenue", country="Netherlands")])
add("ranking", "highest earning products q1 2011", top("product", "revenue", per("2011Q1")), top("product", "revenue", per("2011Q1"), 2))
add("ranking", "list the 4 biggest countries by orders in 2010", top("country", "orders", per("2010")), top("country", "orders", per("2010"), 4))
add("ranking", "what did sweden buy most of", top("product", "units", country="Sweden"), either=[top("product", "revenue", country="Sweden")])
add("ranking", "hot sellers in sept 2011", top("product", "units", per("2011-09")), either=[top("product", "revenue", per("2011-09"))])
add("ranking", "which countrys refunds are highest", top("country", "refunds"))
add("ranking", "what was the lowest month for orders in 2010", top("month", "orders", per("2010"), order="ASC"))

# --- groups of products --------------------------------------------------
add("group", "how many mugs did we sell in 2011", val("units", per("2011"), like="MUG"))
add("group", "how much do we make from umbrellas", val("revenue", like="UMBRELLA"))
add("group", "sales of lunch bags last month", val("revenue", per("2011-11"), like="LUNCH BAG"))
add("group", "how many lunch boxes went to germany", val("units", country="Germany", like="LUNCH BOX"))
add("group", "doormat sales in 2010", val("revenue", per("2010"), like="DOORMAT"))
add("group", "how many hot water bottles did we sell last winter", val("units", per("2010-12-01", "2011-02-28"), like="HOT WATER BOTTLE"))
add("group", "whats our best selling mug", top("product", "units", like="MUG"), either=[top("product", "revenue", like="MUG")])
add("group", "which teapot sells best", top("product", "units", like="TEAPOT"), either=[top("product", "revenue", like="TEAPOT")])
add("group", "total for all jumbo bags in 2011", val("revenue", per("2011"), like="JUMBO BAG"), either=[val("units", per("2011"), like="JUMBO BAG")])
add("group", "how are the spaceboy products doing", val("revenue", like="SPACEBOY"), either=[val("revenue", per("2011Q3"), like="SPACEBOY"), val("units", like="SPACEBOY")])
add("group", "cushions sold in q3 2011", val("units", per("2011Q3"), like="CUSHION"), either=[val("revenue", per("2011Q3"), like="CUSHION")])
add("group", "how many clocks did we sell to australia", val("units", country="Australia", like="CLOCK"))
add("group", "revenue from bunting in may 2011", val("revenue", per("2011-05"), like="BUNTING"), either=[val("revenue", per("2011-05"), product=PARTY)])
add("group", "how many aprons were returned", val("returned", like="APRON"))
add("group", "do magnets sell well", val("revenue", like="MAGNET"), either=[val("units", like="MAGNET")])
add("group", "parasols sold in june 2011", val("units", per("2011-06"), like="PARASOL"), either=[val("revenue", per("2011-06"), like="PARASOL")])
add("group", "how many jigsaws have we shifted", val("units", like="JIGSAW"))
add("group", "sales of anything retrospot in 2011", val("revenue", per("2011"), like="RETROSPOT"))
add("group", "tea towel orders in 2010", val("orders", per("2010"), like="TEA TOWEL"))
add("group", "top 3 lunch bags by units", top("product", "units", like="LUNCH BAG"), top("product", "units", n=3, like="LUNCH BAG"))

# --- one against another -------------------------------------------------
Y10, Y11, SAME10 = per("2010"), per("2011"), per("2010-01-01", "2010-12-09")
add("compare", "are we doing better than last year", val("revenue", Y11), either=[val("revenue", per("2011Q3")), val("revenue", per("2011Q4"))])
add("compare", "2010 vs 2011 sales", val("revenue", Y10), val("revenue", Y11), either=[[val("revenue", SAME10), val("revenue", Y11)]])
add("compare", "compare october and november 2011", val("revenue", per("2011-10")), val("revenue", per("2011-11")))
add("compare", "was november 2011 better than november 2010", val("revenue", per("2011-11")), val("revenue", per("2010-11")))
add("compare", "germany or france, who spends more", val("revenue", country="Germany"), val("revenue", country="France"))
add("compare", "spain vs portugal orders 2011", val("orders", Y11, country="Spain"), val("orders", Y11, country="Portugal"))
add("compare", "uk compared to everyone else in 2011", val("revenue", Y11, country="United Kingdom"), val("revenue", Y11, no=["United Kingdom"]))
add("compare", "did we get more orders in q3 2011 than q2 2011", val("orders", per("2011Q3")), val("orders", per("2011Q2")))
add("compare", "did refunds go up in 2011", val("refunds", Y11))
add("compare", "party bunting vs chilli lights, which sells more", val("units", product=PARTY), val("units", product=CHILLI), either=[[val("revenue", product=PARTY), val("revenue", product=CHILLI)]])
add("compare", "average order in the uk compared to germany for 2011", val("aov", Y11, country="United Kingdom"), val("aov", Y11, country="Germany"))
add("compare", "how did september 2011 compare to august", val("revenue", per("2011-09")), val("revenue", per("2011-08")))
add("compare", "netherlands sales this year against last year", val("revenue", Y11, country="Netherlands"))
add("compare", "how much more did we sell in nov than oct 2010", val("revenue", per("2010-11")), val("revenue", per("2010-10")))
add("compare", "sweden denmark norway sales 2011", val("revenue", Y11, country="Sweden"), val("revenue", Y11, country="Denmark"), val("revenue", Y11, country="Norway"))
add("compare", "which sold more in 2011, the regency cakestand 3 tier or party bunting", val("revenue", Y11, product=CAKE), val("revenue", Y11, product=PARTY), either=[[val("units", Y11, product=CAKE), val("units", Y11, product=PARTY)]])
add("compare", "is france growing", val("revenue", Y11, country="France"), either=[val("revenue", per("2011Q3"), country="France"), val("revenue", per("2011Q4"), country="France")])
add("compare", "december 2009 against december 2010", val("revenue", per("2009-12")), val("revenue", per("2010-12")))

# --- over time and why ---------------------------------------------------
add("trend", "show me sales by month for 2010", top("month", "revenue", Y10))
add("trend", "monthly orders this year", top("month", "orders", Y11))
add("trend", "how have sales in germany changed month by month in 2011", top("month", "revenue", Y11, country="Germany"))
add("trend", "sales trend", top("month", "revenue"), either=[top("quarter", "revenue")])
add("trend", "quarterly sales for 2010", top("quarter", "revenue", Y10))
add("trend", "refunds per month in 2011", top("month", "refunds", Y11))
add("trend", "how did chilli lights sell over 2011 by month", top("month", "revenue", Y11, product=CHILLI), either=[top("month", "units", Y11, product=CHILLI)])
add("trend", "weekly sales in november 2011", "SELECT NULL, SUM(val) FROM s WHERE d BETWEEN '2011-11-14' AND '2011-11-20'")
add("trend", "why were sales down in april 2011", val("revenue", per("2011-04")))
add("trend", "why was november 2011 so good", val("revenue", per("2011-11")))
add("trend", "what happened to sales in january 2011", val("revenue", per("2011-01")))
add("trend", "why did france go up in q3 2011", val("revenue", per("2011Q3"), country="France"))
add("trend", "sales dropped in february 2010, why", val("revenue", per("2010-02")))
add("trend", "whats behind the jump in september 2011", val("revenue", per("2011-09")))

# --- follow-ups ----------------------------------------------------------
add("followup", "what about germany", val("revenue", Y11, country="Germany"), after="sales in france in 2011")
add("followup", "and in 2010?", val("revenue", Y10, country="France"), after="sales in france in 2011")
add("followup", "how many orders was that", val("orders", per("2011-03")), after="how much did we sell in march 2011")
add("followup", "just the uk", val("revenue", per("2011-10"), country="United Kingdom"), after="revenue in october 2011")
add("followup", "by month please", top("month", "revenue", Y11), after="total sales in 2011")
add("followup", "which country was biggest", top("country", "revenue", per("2011Q2")), after="sales in q2 2011")
add("followup", "and refunds?", val("refunds", per("2010-11")), after="sales in november 2010")
add("followup", "same for last year", val("orders", Y10), after="how many orders did we get in 2011")
add("followup", "top 3 only", top("product", "units", per("2011-10")), top("product", "units", per("2011-10"), 3), after="best selling products by units in october 2011")
add("followup", "what about just november", val("revenue", per("2011-11"), country="Spain"), after="spain sales in 2011")
add("followup", "how many units", val("units", Y11, product=CHILLI), after="chilli lights revenue in 2011")
add("followup", "and the month before", val("revenue", per("2011-08")), after="sales in september 2011")
add("followup", "without the uk", val("orders", Y11, no=["United Kingdom"]), after="orders in 2011")
add("followup", "now show that by country", top("country", "returned", Y10), after="how many items were returned in 2010")
add("followup", "ok and belgium", val("aov", Y11, country="Belgium"), after="average order value for spain in 2011")
add("followup", "what did they buy most", top("product", "units", Y11, country="Japan"), either=[top("product", "revenue", Y11, country="Japan")], after="sales to japan in 2011")
add("followup", "compare that to 2010", val("revenue", Y11), val("revenue", Y10), either=[[val("revenue", Y11), val("revenue", SAME10)]], after="sales in 2011")
add("followup", "party bunting instead", val("units", Y11, product=PARTY), after="how many chilli lights did we sell in 2011")

# --- in the raw file, though the app may not offer it --------------------
add("extra", "how many customers do we have", "SELECT COUNT(DISTINCT customer) FROM raw", either=["SELECT COUNT(DISTINCT customer) FROM c WHERE quantity>0"])
add("extra", "how many customers bought something in november 2011", "SELECT COUNT(DISTINCT customer) FROM c WHERE quantity>0 AND strftime(t,'%Y-%m')='2011-11'")
add("extra", "which day of the week is busiest", top("weekday", "revenue"), either=[top("weekday", "orders"), top("weekday", "units")])
add("extra", "what percentage of our sales are outside the uk in 2011", "SELECT 100.0*SUM(CASE WHEN country<>'United Kingdom' THEN val END)/SUM(val) FROM s WHERE year(d)=2011")
add("extra", "how many different products did we sell in 2011", "SELECT COUNT(DISTINCT name) FROM s WHERE year(d)=2011", either=["SELECT COUNT(DISTINCT code) FROM s WHERE year(d)=2011"])
add("extra", "how many countries do we sell to", "SELECT COUNT(DISTINCT country) FROM s", either=["SELECT COUNT(DISTINCT country)-1 FROM s"])
add("extra", "what was our biggest single order in 2011", "SELECT MAX(v) FROM (SELECT SUM(val) v FROM s WHERE year(d)=2011 GROUP BY invoice)")
add("extra", "sales after refunds in 2011", "SELECT (SELECT SUM(val) FROM s WHERE year(d)=2011)-(SELECT SUM(val) FROM r WHERE year(d)=2011)")
add("extra", "what share of revenue comes from our top 10 products in 2011", "SELECT 100.0*(SELECT SUM(v) FROM (SELECT SUM(val) v FROM s WHERE year(d)=2011 GROUP BY name ORDER BY 1 DESC LIMIT 10))/(SELECT SUM(val) FROM s WHERE year(d)=2011)")
add("extra", "whats the average price of an item in 2011", "SELECT SUM(val)/SUM(quantity) FROM s WHERE year(d)=2011")

# --- nothing in the file can answer these --------------------------------
for question in ("are we making a profit", "whats our margin on mugs", "what stock is running low", "how much stock of party bunting is left", "did we beat our target last month", "how many people visited the website in november",
                 "what did we spend on ads in 2011", "which staff member sold the most", "how much vat do we owe for q3 2011", "whats our best selling category", "how many five star reviews did we get", "how much will we sell next month",
                 "what will sales be in 2012", "how do we compare to amazon", "what did john lewis sell in 2011", "how long does delivery take", "why do people return the regency cakestand 3 tier", "which supplier is cheapest", "whats the weather going to be like for the christmas market", "how much rent did we pay in october 2011"):
    add("cannot", question)


def main():
    assert len(CASES) == len({c["question"] + c.get("after", "") for c in CASES}) == 200, len(CASES)
    kinds = {}
    for case in CASES:
        kinds.setdefault(case["kind"], []).append(case)
    chosen, halves = random.Random(20111209), {"open": [], "locked": []}
    for cases in kinds.values():             # each half gets the same mix
        chosen.shuffle(cases)
        halves["open"] += cases[:len(cases) // 2]
        halves["locked"] += cases[len(cases) // 2:]
    for name, cases in halves.items():
        rows = [{"id": f"{name[0]}{n:03}", **case} for n, case in enumerate(cases, 1)]
        (config.HERE / "eval" / f"wide_{name}.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        print(name, len(rows), {k: sum(c["kind"] == k for c in rows) for k in kinds})


if __name__ == "__main__":
    main()
