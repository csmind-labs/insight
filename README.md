# CSMind Insight

Ask a question about a shop's sales in plain English. Get an answer where every figure links to the query or document it came from.

**[Open the live site](https://bfasyovw66.execute-api.ap-southeast-2.amazonaws.com)** (sign-in needed, see [Live deployment](#live-deployment)) · **[Full technical documentation](docs/TECHNICAL.md)** · **[Engineering decisions](insight/DECISIONS.md)**

![Asking why West electronics revenue fell, with the answer and its evidence](insight/docs/answer.jpg)

**Contents:** [Problem](#problem) · [Approach](#approach) · [Solution](#solution) · [Architecture](#architecture) · [Impact](#impact) · [Challenges](#challenges) · [Live deployment](#live-deployment) · [Future plan](#future-plan) · [Run it yourself](#run-it-yourself)

## Problem

A small shop's sales sit in an export from its till or online store. To find out what is going wrong, the owner scrolls a spreadsheet or guesses.

AI chat tools look like the answer, but they have two faults that matter here:

- **They can be confidently wrong.** A model that writes its own SQL can join tables badly and still return a believable number.
- **They often don't show their work.** The owner has no easy way to check a figure before acting on it.

This problem statement is still an assumption. It has not been tested with shop owners yet.

## Approach

**Let models understand language, and let code handle facts.** Each part does only the job it is reliable at.

| Job | Done by |
| --- | --- |
| Work out what is being asked | A small model, fine-tuned for this project |
| Read dates, products and countries | Code, because small models copy facts badly |
| Calculate the figures | Code, with one fixed definition for each measure |
| Decide what this person may see | The database, not a prompt |
| Write the sentence | A hosted model |
| Check every number in that sentence | Code, before the user sees it |

## Solution

- **Answers with evidence.** Every statement links to its table and SQL, or to the document passage behind it.
- **Sales and documents together.** The tables show *what* fell. A report may say *why*. One answer uses both.
- **Follow-up questions.** "And the month before?" works, because the last few questions are remembered.
- **Plain refusals.** If the data has no costs, no staff names or nothing about another company, the app says so.
- **It keeps working.** If a model is slow or down, rules and templates answer instead, and the answer says which was used.

<img src="insight/product/screenshots/1-real-shop.png" alt="The app on a phone, answering a question about a real UK gift shop" width="260">

*The same app on a real UK gift shop with 1,067,371 rows of public sales data.*

## Architecture

```mermaid
flowchart LR
  U[Browser] -->|sign in| C[Cognito]
  U -->|question + ID token| G[API Gateway<br/>checks the token]
  G --> A[API Lambda<br/>FastAPI, LangGraph,<br/>fine-tuned planner]
  P[SSM<br/>Groq key] --> A
  T[Timer, every 5 min] -->|keeps one copy warm| A
  S3[(S3 bucket<br/>sales files, databases,<br/>planner model)] -->|copied at start| A
  A <--> D[(DynamoDB<br/>memory, audit trail)]
  A <-->|question + evidence| Q[Groq<br/>writes the answer]
  S3 -->|new file arrives| L[Loader Lambda<br/>check, build, publish]
  L -->|new database| S3
```

What happens to one question:

1. **Sign-in is checked**, and the user's role decides which rows and columns exist for them.
2. **The fine-tuned model writes a short plan**, such as "revenue, October, compared with September".
3. **Code corrects the plan** against the words of the question.
4. **Code runs the query** and searches the documents where they could help.
5. **The hosted model writes the answer** from those results only.
6. **Code checks every figure.** A bad draft is rewritten once, then replaced by a template.
7. **The audit record is saved**, and only then is the answer shown.

**Built with:** Python, FastAPI, LangGraph, SQLite, ONNX Runtime, React, TypeScript and AWS (Lambda, S3, DynamoDB, Cognito, CloudFormation). The model is Qwen2.5 0.5B, trained with LoRA on a 4 GB laptop GPU.

The agent graph, data loading, security and failure handling are in the [technical documentation](docs/TECHNICAL.md).

## Impact

**There are no real users yet, so no business impact is claimed.** This is what has been measured.

| Measured | Result |
| --- | --- |
| Planning questions right, small model before and after training | 0 of 60, then **52 of 60** |
| Fresh planning questions, rules compared with the trained model | 30 of 50, against **43 of 50** |
| 40 prepared questions about the real shop, first run | **32 of 40** |
| 100 questions in everyday wording, first run | **52 of 100** |
| The same 100 after fixing the app (no longer a fair test) | 94 of 100 |
| Security questions | 7 of 7 |
| Time for a whole answer on AWS, first six questions | 6.4 to 9.6 seconds |

Another 100 everyday questions are locked away and have never been asked. They will give one fair final score.

The measure that will count is shop owners who changed something because of an answer, such as a price or an order.

## Challenges

| Challenge | What I did |
| --- | --- |
| The small model dropped names. "Voltaic in the West" became all of the West | Code compares each plan with the question, and puts back or refuses what does not match |
| Every number was right, but about the wrong company. A question about SAP got the sample shop's figures | Names are now checked as well as numbers |
| 40 tidy questions passed after fixes, then only 52 of 100 everyday ones did | Dates, products and sorting are now read by code for every question |
| The model is 402 MB, and a Lambda package may be 250 MB | It is stored in S3, checked against a fingerprint, and loaded while the server starts |
| A crafted query could read hidden costs | Base tables now sit behind names that change on every connection, and the attack is a permanent test |
| On the live site, "September to October" lost September when asked after "sales by month" | Both periods are always shown, and that conversation is now a test |
| "Top products" ranked only the first 200 names when tested at 2 million sales | Monthly summary tables now rank all of them |

## Live deployment

**https://bfasyovw66.execute-api.ap-southeast-2.amazonaws.com**

- **Access:** the site needs an account, which I create on request. You can also [run it yourself](#run-it-yourself) without one.
- **Data:** the live site has a fictional retailer, "Harbour & Pine". All of its data is generated.
- **Where it runs:** AWS Sydney, on services billed by use. There is no server to manage, and a timer keeps one copy of the app warm so the first question is not slow.

| Try asking | What it shows |
| --- | --- |
| Why did West electronics revenue fall in Q3 2026? | Sales figures and documents in one answer |
| Sales by month in 2026, then: September to October comparison | A follow-up question |
| What was SAP's revenue last quarter? | A refusal, instead of a wrong answer |

[Deployment steps](docs/TECHNICAL.md#deploy-it)

## Future plan

| Order | Next | Why |
| --- | --- | --- |
| 1 | **Look for the problem in public:** 20 real posts by shop owners | To test the assumption this project rests on |
| 2 | **Upload your own sales file** | Nobody can use it on their own shop yet |
| 3 | **Keep each shop's data apart,** with deletion | Needed before anyone's real data goes in |
| 4 | **Public API** | So a shop's other tools can ask questions |
| 5 | **MCP server** | So AI assistants can ask questions |

### Public API

The website already uses an HTTP API, but it only accepts a signed-in user of the site:

```http
POST /v1/ask
Authorization: Bearer <Cognito ID token>
Content-Type: application/json

{"question": "What was total revenue in Q3 2026?", "thread_id": "demo"}
```

It returns the answer, a status such as `answered` or `denied`, the evidence with its SQL, and which planner and writer were used.

**Still to build:** a key for each shop that can be cancelled, a daily limit for each key, published API documentation, and an endpoint for sending a sales file.

### MCP server

MCP (Model Context Protocol) is an open standard that lets AI assistants use outside tools. With it, an owner could ask about their shop inside the assistant they already use.

**Planned tools:**

| Tool | What it would do |
| --- | --- |
| `ask_sales` | Answer a question, with evidence |
| `list_measures` | List what can be asked, such as revenue or returns |
| `data_status` | Say which dates are loaded and which rows were held back |

The assistant would get checked answers and never the raw database. The same access rules, limits and audit trail would apply. The API comes first, because the MCP server will be a thin layer on top of it.

## Run it yourself

Needs Python 3.12 or later and Node 22. No account or API key is needed. In PowerShell:

```powershell
git clone https://github.com/csmind-labs/insight.git
cd insight
py -m venv insight/.venv
insight/.venv/Scripts/python -m pip install -r insight/requirements-dev.txt
insight/.venv/Scripts/python -m insight.cli models
insight/.venv/Scripts/python -m insight.cli seed
insight/.venv/Scripts/python -m insight.cli ingest
npm --prefix insight/web ci
npm --prefix insight/web run build
$env:INSIGHT_AUTH = "dev"
insight/.venv/Scripts/python -m uvicorn insight.api:app --port 8770
```

Then open http://localhost:8770. This uses the rules and templates. The trained model is not in the repository because of its size: [how to train it](insight/eval/tuning.md#training).

## More detail

| Document | What is in it |
| --- | --- |
| [Technical documentation](docs/TECHNICAL.md) | Every component, security, failure handling, scale, tests and deployment |
| [Engineering decisions](insight/DECISIONS.md) | 15 choices, with the options, costs and limits |
| [Fine-tuning](insight/eval/tuning.md) | Data, training, results and mistakes |
| [Everyday questions test](insight/eval/wide.md) | All the misses, and what caused each one |
| [Product plan](insight/product/PLAN.md) | Steps, and how each one is judged done |

Real shop data: Chen, D. (2012), [Online Retail II](https://doi.org/10.24432/C5CG6D), UCI Machine Learning Repository, CC BY 4.0.
