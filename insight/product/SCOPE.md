# Scope: CSMind Insight

Status: LOCKED on 27 December 2026. Changes need an entry in [DECISIONS.md](DECISIONS.md).

**Goal:** a small shop owner uploads their sales file, asks a question in plain English, and gets an answer they can check.

**Problem:** small shop owners struggle to find out what is going wrong in their sales when they only have an export from their till or online shop, so they scroll a spreadsheet or guess.

**First users:** people running a small shop or online store who can export a sales file. We have no direct contacts, so they are reached by releasing the project openly.

**Evidence so far:** none from real users. The problem statement is our assumption.

**Core journey:** upload a sales file > ask a question > see the answer with its figures, dates and source > act on it

## In scope

1. Real sales data from one shop, cleaned, with a report of what was changed or held back
2. Questions about sales, units, orders, average order value, returns, products, countries and months
3. A clear "your file does not contain that" for profit, stock, targets or reasons it has no data for
4. Upload of one CSV or Excel file, with the columns matched by the app and confirmed by the user
5. Each shop sees only its own data and can delete it

## Out of scope

| Not building | Why | Revisit when |
| --- | --- | --- |
| More model training | 43 of 50 is enough to learn from users | Real questions show the model is the main cause of wrong answers |
| Data beyond 1 million rows | A small shop has far less. 10 million was tested already | A real user has more |
| Live links to Shopify, Square or SAP | A file export tests the same need | Three users ask unprompted |
| Forecasts | Not needed for the core journey | Users act on past figures and ask what comes next |
| Phone app, billing, team accounts | No users yet | The pilot passes |
| New dashboards | Asking a question is the product | Users keep asking the same questions |

## Success

- North star: shop owners who changed something because of an answer, such as a price, an order or a product
- Guardrail: wrong answers that looked right, per 100 questions
- Pass mark on open data: 32 of 40 questions right on the first real shop
- Pass mark after release: 3 people we do not know run it on their own file
- Stop if: public posts show shop owners already solve this well another way, or nobody tries it within 60 days of release

## Untested assumptions, riskiest first

1. Shop owners want this: looked for in step 2, and really tested only by step 5
2. Answers are right on real, messy data: tested by step 1
3. Different export formats can be matched without help: tested by step 3
