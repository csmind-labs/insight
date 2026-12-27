# Split snapshot test, 27 December 2026

```
python -m insight.messy make --dirt 0 --lines 10000000 --root insight/var/split10
python -m insight.scale --compare insight/var/split10
```

A snapshot over 300 MB is now published in parts ([`split.py`](../split.py)): one small file with monthly summaries, names and documents, and one file of rows for each month. This test loads 10 million clean sales lines (15.9 million rows) through the real loader as one file, splits it, and asks both the same questions. It ran on a 16-thread Windows laptop with local files, no language model and no AWS.

| Size | MB |
| --- | --- |
| One file, which every new server had to download | 3,076 |
| **Small file, which it downloads now** | **134** |
| Largest monthly file, fetched only when needed | 111 |
| All 23 monthly files | 1,537 |

| Question (median ms) | One file | Split | Monthly files read |
| --- | --- | --- | --- |
| Revenue, one quarter | 2 | 2 | 0 |
| By region, two years | 21 | 19 | 0 |
| By product, one quarter | 128 | 125 | 0 |
| By store and category, year on year | 183 | 154 | 0 |
| Orders by category, two years | 109 | 96 | 0 |
| Orders by supplier, two years | 2 | 2 | 0 |
| Stock-outs by category | 20 | 17 | 0 |
| Part of a month, by region | 125 | 152 | 1 |
| Part of a month, year on year | 335 | 405 | 2 |
| Product by channel, one quarter | 1,708 | 635 | 3 |
| Supplier by channel, two years | Failed (over 3 s) | 2,154 | 23 |

Wherever both versions answered, the answers matched. Region totals match the generator's own sum to within a cent. With 10 users at once the split version gave 15.6 answers a second, with a median of 559 ms, a 95th percentile of 2,100 ms and no failed queries.

[`test_split.py`](../tests/test_split.py) compares over 100 breakdowns on the sample data for three roles, and checks that every file hides the same regions and columns. Customers and rejected records are no longer in any file the API reads.

## Limits that remain

- **Nothing here was run on AWS.** Download time and cold starts still need measuring there.
- **The loader does not fit on Lambda at this size.** The load took 567 s against a limit of 600 s, and needs more than the 6 GB of disk it is given, because it copies and compacts a 3 GB file. A daily load repeats most of that work. This size needs a container job, or a warehouse.
- **One question may fetch six monthly files on AWS.** The last row of the table would be refused there, with a message asking for a shorter period. It ran here because the files were already on disk.
- **The files were read by 16 threads.** Lambda has about one, so questions that read several months will be slower than this.
- **Model-written SQL sees only the summaries** in a split snapshot.
