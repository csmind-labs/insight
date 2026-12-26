# Scale test, 26 December 2026

`python -m insight.scale --lines 2000000 --passages 40000 --users 1 10`, on a 16-thread Windows laptop with local files. It uses the real loader, access layer, queries, search and agent graph. It does **not** use a language model or AWS, so Lambda cold starts, S3 download time and provider limits are not measured.

Data: 2 million sales lines, 3.7 million rows in all, 300 stores, 5,000 products and 100,000 customers. Passages use random vectors, so search speed is measured but relevance is not.

| Measure | Before | After |
| --- | --- | --- |
| Revenue by region, two years | Failed (over 3 s) | 18 ms |
| Top products | Ranked only the first 200 names alphabetically | Ranks all 5,000, 107 ms |
| Planner prompt | 125,454 characters | 2,339 characters |
| Loader peak memory | 1,125 MB | 262 MB |
| Search, median | 1,335 ms at 5,000 passages | 147 ms at 40,000 passages |
| First load (3.7 million rows) | 89 s | 105 s |
| Daily load (4,437 rows) | 61 s | 60 s |
| Snapshot size | 681 MB | 761 MB |

The first load is slower and the snapshot larger because monthly summaries are now built. Region totals match a sum computed independently by the generator. The prompt figure is the same at both data sizes tested, because it depends on the catalogue.

| Users at once, one process | Answers per second | Median | 95th percentile | Errors |
| --- | --- | --- | --- | --- |
| 1 | 8.6 | 125 ms | 296 ms | 0 |
| 10 | 16.5 | 537 ms | 1,670 ms | 0 |

## Limits that remain

- **Slowest query measured:** orders by supplier over two years took 2.7 s against a 3 s limit. A slower machine would refuse it with an error, not return a partial answer.
- **Daily loads rebuild everything.** 4,437 new rows take 60 s because the whole snapshot is copied and its marts rebuilt. The time grows with history, not with the batch.
- **Every new API instance downloads the whole snapshot** before its first answer. At 761 MB this could exceed the 29 s request limit and needs measuring on Lambda.
- **Not tested above 2 million sales lines.** Well beyond that, move the tables to a warehouse (decision 5).
