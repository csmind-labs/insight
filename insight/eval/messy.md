# Messy data test, 26 December 2026

`python -m insight.messy make --lines 10000000`, then `python -m insight.messy check`, on a 16-thread Windows laptop. [`messy.py`](../messy.py) invents a retailer's sales, plants 50 kinds of fault and records each one in an answer key. The check runs the real loader and compares what it did with that key.

Data: 10 million different sales lines, of which 19,877 are deliberately lost and 79,838 sent twice, so the file holds 10,059,961. With orders, returns, customers and stock there are 16 million rows, 737 MB and 593,402 faults. Generating them took under 40 s.

## Result

The test exposed four problems, which were then fixed. Both columns use the same files. A normal load refuses this data before and after, because too many rows are bad, and publishes nothing. The figures below lift that limit to see what each row rule does.

| 10 million sales lines | Before | After |
| --- | --- | --- |
| Faults stored with a wrong value | 41,615 | 2,525 |
| Faults repaired or harmless, stored correctly | 62,346 | 261,055 |
| Faults stored as unknown (no customer, email or recognised reason) | 0 | 36,416 |
| Faults refused, with a reason | 459,415 | 263,380 |
| Never in the first file, so no row rule can see them | 30,026 | 30,026 |
| **Good rows refused with a missing or refused parent** | 652,161 | 83,279 |
| Held sales lines recovered when their order arrived late | 0 | 20,015 |
| Sales on rows with a price or quantity 100 times too high | $112 million | $8.7 million |
| Net sales missing | $144 million | $38 million |
| Stored revenue against the true $1,958 million | 1.7% below | 1.5% below |

The last row barely moves, and that is the lesson: before, $112 million of inflated sales hid most of the missing ones. A total close to the truth proves little, so the load report now states that 1.8% of sales lines are held back.

The $8.7 million left is 446 trade sales typed 100 times too high. Trade customers do buy in bulk, so the loader accepts up to 1,000 units from them and lists the count in its warnings. Holding every sale over 99 units removed the $8.7 million, but would also have blocked genuine bulk sales.

All 79,838 repeated sales lines were refused both times. Older copies of an order did not overwrite newer ones, and a file whose columns had changed was refused.

## What changed

1. **Values with one possible meaning are repaired** and counted: `$50.80`, `COMPLETED`, `Jul 14 2026`, `web`.
2. **Implausible values are refused:** prices over 5 times the list price, more than 99 units unless the buyer is a trade customer, future dates, returns before the sale, and discounts between 0 and 1.
3. **Missing details no longer lose sales.** Email is optional, and a sale with no customer counts under "Unknown".
4. **Rows waiting for a parent are tried again** on every later load, and never replace a later row.
5. **The load report warns** about held-back sales, customers sharing an email and supplier names that look alike and large trade sales. The 2,525 faults still stored wrong are 2,035 customers with a second ID, 446 of those trade sales and 44 products with a misspelt supplier. All three appear in the warnings.

## Limits of this test

- The faults are the ones we thought of, and the fixes were written after seeing them. The "after" column shows those faults are handled, not how the loader would do on faults it has never met.
- The normal load is still refused: 15,795 of 487,235 returns (3.2%) were bad, against a limit of 2%.
- About 2% of sales are still missing. A sales line that never arrives can only be found by comparing with a control total from the source system, and the loader does not ask for one.
- The check uses faster SQLite settings than the live loader, so it does not measure load time. Summary tables, questions and search were not run at 10 million lines, and nothing was run on AWS.
- An early version of the check turned off SQLite's journal, which let refused rows stay in the test database and gave wrong revenue figures. Both columns were measured again after that was fixed.
