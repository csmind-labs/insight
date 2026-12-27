# Implementation decisions

## 1. The model chooses metrics; code writes the SQL

The planner picks from named metrics and dimensions, and [`semantic.py`](semantic.py) compiles the query. Free text-to-SQL makes the model re-derive "revenue" on every question, and a wrong join still returns a plausible number. Governed definitions remove that class of error.

*Cost:* a question outside the catalogue needs the SQL analyst, where the model does write SQL. It runs inside the limits in decision 2.

## 2. The database enforces access, not the prompt

Each request opens a connection on which only the caller's regions and columns exist, as temporary views. SQLite's authoriser refuses any other read, any write and any function not on a list. A query that gets past the prompt still has nothing to steal.

Testing this found a real bypass. SQLite reports a CTE's name as the source of a read, so `WITH sales AS (SELECT cost FROM mart_sales) ...` could pose as the permitted `sales` view and return hidden costs. Base tables are now readable only through a view whose random name changes on every connection, and the attack is a regression test.

Document permissions are applied *before* ranking. Filtering afterwards would let hidden documents displace visible ones.

## 3. Every number is checked before it is returned

[`writer.py`](writer.py) extracts each figure and requires the cited evidence to contain it, to the precision shown. It also rejects "rose" when the cited data only fell. One failure goes back to the model with the reason. A second is replaced by a template built from the evidence.

The first live user asked for SAP's quarterly results and was given the sample retailer's figures under SAP's name: every number was right, and the owner was wrong. The planner can now mark a question as being about another company, the verifier rejects names that no document or catalogue entry contains, and the rules check the question the same way.

*Limit:* it checks figures, directions and names, not reasoning. A true number used in a misleading sentence can pass. The name check is a heuristic: without a model, a lower-case company name can be missed.

## 4. Two searches, because the first cannot know the cause

SQL and document search run in parallel for speed. In testing, the answer to "why did West electronics fall?" missed the port delay, because the search did not know that Voltaic was the product that fell. The investigator now searches again using the largest mover from the SQL result.

## 5. One immutable snapshot file for tables, text and vectors

Each load builds a new SQLite file and then swaps a pointer. SQL and documents always come from the same load, readers never see a partial one, rollback is a pointer change, and idle cost is close to zero. Exact vector search over about 100 passages takes around 2 ms, so a vector database would add cost and nothing else.

The [scale test](eval/scale.md) found that wide questions timed out at 2 million sales lines, and that a "top products" question ranked only the first 200 names. Monthly summary tables now answer whole-month questions, behind the same access rules, and tests check that they give the same answer as the sales rows.

Above 300 MB the snapshot is [published in parts](eval/split.md): a small file of summaries and documents that every server downloads, and a file of rows for each month, fetched only when a question needs them. Every file goes through the same access layer. The cost is that a question needing the rows of many months at once is refused on AWS.

*When to change it:* when the loader no longer fits on Lambda (it does not at 10 million sales lines), with several concurrent writers, or when loads must appear within seconds. Then move tables to Aurora PostgreSQL or Redshift and vectors to pgvector or OpenSearch. Row and column rules would become database policies. `snapshot.py`, `access.py` and `retrieval.py` are the modules that change.

## 6. LangGraph here, Step Functions for research jobs

CSMind's research jobs run for minutes and wait for people, which suits Step Functions. These questions take seconds and need parallel branches with bounded loops, which suits an in-process graph. LangGraph's own retry policy ends the run when attempts are exhausted, so tools use a small wrapper that turns failure into evidence and leaves a partial answer.

## 7. It keeps working when the model does not

If the provider is busy, slow or returns an invalid plan twice, rules plan the question and a template writes the answer. The response says which was used, and an alarm fires when most answers are degraded. The same path gives CI a deterministic evaluation.

## 8. Bad data stops at the door

A value with only one possible meaning, such as `$50.80` or `COMPLETED`, is repaired and counted. `03/04/2026` can mean two days, so it is accepted only if the order's own timestamp agrees with one of them. Anything else that breaks a rule goes to quarantine with a reason. A price over 5 times the list price is held as well, and so is a sale of more than 99 units unless the buyer is a trade customer. Trade bulk sales are stored and counted in the load report, because a real one and a typing error look the same.

A [10-million-line messy data test](eval/messy.md) shaped these rules. A sale with no customer now counts under "Unknown", because losing it understates revenue. A sale whose order is late is kept and tried again on every later load. Each load report states the share of sales lines held back.

A batch is abandoned if more than 2% of a file fails (with an allowance of 10 rows for small files), if a file does not match its manifest, or if the marts do not reconcile to the ledger. An older message cannot overwrite a newer correction. Documents without access roles are rejected, because the alternative is making them public by accident.

Instruction-like text in documents is quarantined. That pattern check is easy to evade, so the real protection is that the model can only fill in a typed plan, and decision 2 bounds what any plan can reach.

## 9. An audit trail that shows tampering

Each record includes the hash of the one before, so an edit or deletion breaks the chain. If the record cannot be written, the answer is not returned. Someone who can rewrite the whole table could still forge a complete chain. Closing that gap means exporting chain heads to S3 Object Lock in another account.

## 10. A small trained model proposes; code checks

A 0.5B model was [fine-tuned](eval/tuning.md) to plan on the server itself. Before training it could not do the task at all. Afterwards it beat the rules, but its typical mistake was to drop a name: "Voltaic in the West" became all of West, a plausible wrong answer. Names, relative dates and unknown companies can be found by code, so code now checks them against the question and corrects or refuses the plan.

*Limit:* the check cannot tell that the model chose a neighbouring measure, such as returned units for return rate.

## 11. Code reads facts, the model reads intent

A [200-question test](eval/wide.md) in everyday wording split the work differently from decision 10. Of 48 misses in the open half, 29 were the app's and 19 the model's. Small models copy facts badly: "5 december 2011" became five days, and "regency cakestand" came back garbled.

So [`reading.py`](reading.py) now reads dates, countries, product names, sorting and unknown words from the question, for every planner. The model decides only what is asked: which measure, what breakdown, a comparison or a reason. With the same model, the open half went from 52 to 94 right. Those questions guided the fixes, so 94 shows that the fixes work and does not predict new questions.

A word the data cannot explain, such as "staff", is named in the reply. Answering with a total would look right and be wrong.

*Cost:* the reader is a set of English patterns, and each has to be written and tested. Another language would need its own.

## 12. A product group is a pattern, not a list

"Mugs" covers 91 products in the test shop. The plan carries `*mugs*`, and [`groups.py`](groups.py) expands it when the query runs. A conversation stores one word, and the answer says how many products were counted.

*Limit:* matching uses words in the name. A name misspelt in the shop's file, such as "SQUARECUSHION", is missed. A category column would be better, and this shop has none.

## 13. The trained model travels separately from the code

The model is 402 MB and Lambda accepts [250 MB unpacked](https://docs.aws.amazon.com/lambda/latest/dg/gettingstarted-limits.html).

| Option | Why not, or why |
| --- | --- |
| Container image, up to 10 GB | Adds a registry and a second build path for one file |
| Shared file system (EFS) | Needs a private network, which then needs a paid route to reach other services |
| SageMaker or a server of its own | Costs money while idle, and there are few users |
| **Private S3 bucket, copied when a server starts** | **Chosen.** No new service, and the code package stays as it was |

- [`planner.sha256.json`](planner.sha256.json) in the code pins the exact model. Every file is checked before use, and each model has its own folder, so going back to older code also goes back to its model.
- Loading starts while Lambda is starting the function. A question waits up to 15 seconds and is then planned by the rules, so a slow start gives a plainer answer and not an error.
- A timer calls the function every five minutes to keep one copy ready. Provisioned concurrency would be firmer, but is charged by the hour.

Measured on AWS on 27 December 2026, from one cold start with 3,008 MB of memory: 9.7 seconds until the model was copied, checked and loaded, and 1.2 GB of memory used. The first six signed-in questions took 6.4 to 9.6 seconds each, including the hosted writer, with a peak of 1.7 GB. On two cores of a laptop, planning alone took 2.8 to 4.0 seconds.

*Limit:* the timer keeps one copy warm. A second person asking at the same moment may start a new one.

## 14. Test questions are written first and spent once

- Expected answers come from separate SQL on the raw file in a different database engine (DuckDB), and never from the app's own tables.
- The 200 questions were fixed before the app saw them, then split at random. The open half may guide fixes. The locked half needs a `--final` flag and is asked once.
- The first-run score is the one quoted, with later scores labelled as seen.
- A training example that shares five words in a row with any test question is dropped, once names and dates are masked.

*Limit:* one person wrote both halves and the training phrases.

## 15. Generated questions also test the code

The training generator writes a question together with its correct plan. Passing 3,000 of those through the checker should change nothing. It misjudged about a thousand, and the causes were real faults: "April to June 2014 compared with last year" was read as two separate months, and many new questions were taken for follow-ups. After the fixes about 30 differed, nearly all from random typing slips.

This found more than the hand-written tests did, for no extra data. Trying the app by hand still found three faults that neither had shown, so both are needed.

## Before production

| Gap | What I would do |
| --- | --- |
| The hosted model's planning is not measured (the first live run was spoiled by a since-fixed defect). The trained planner is ([results](eval/wide.md)) | Repeat the run, write a fresh holdout from real user questions, and gate releases on it |
| Load tested on a laptop at 2 million sales lines ([results](eval/scale.md)), not on AWS. The first page load took 5.5 s from a cold start with the small sample | Repeat it on Lambda with a large snapshot, measure cold starts, and add provisioned concurrency if needed |
| A daily load rebuilds the whole snapshot (60 s at that size). A first load of 10 million lines took 567 s, too close to Lambda's limit | Rebuild only the months that changed, in a container job, or move the tables to a warehouse |
| Answers must finish within the 30-second gateway limit | Move long questions to a job endpoint, as CSMind research already does |
| A failed batch blocks the ones after it | Keep the ordering, which corrections rely on, and add a replay tool and an on-call runbook |
| No personal spending limit | Add per-user daily token quotas on top of gateway throttling |
| Scanned PDFs are rejected | Add Textract as an earlier ingestion step |
| Audit records include question text | Agree a retention period and who may read it |
| Sign-in is a password form | Federate Cognito with the company identity provider and require MFA |

## Written for this project, and reused

- **Written here:** ingestion and quality gates, the metric compiler, the access layer, fusion and ranking, the agent graph, both planners, the verifier, the audit chain, the evaluation harness and the interface.
- **Reused from CSMind:** the Groq and Bedrock gateway, hidden-character filtering, structured logs and metrics, and the Cognito key cache.
- **Libraries and models:** LangGraph, FastAPI, SQLite FTS5 for BM25, ONNX Runtime, all-MiniLM-L6-v2 and ms-marco-MiniLM-L6-v2.
