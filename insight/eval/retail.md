# Test on a real shop

The app was connected to a real UK online gift shop: 1,067,371 rows of sales from 1 December 2009 to 9 December 2011. Forty questions were written before the shop was connected, and the pass mark was set at 32.

| Run, 27 December 2026 | Score |
| --- | --- |
| **First run, as marked on the day** | **32 of 40** |
| First run, same answers, after an error in the answer key was fixed | 38 of 40 |
| After fixing the two wrong answers | 40 of 40 |
| Rules only, without the trained model, after all fixes | 31 of 40 |

**The first run is the result to quote.** The 40 of 40 was reached after the mistakes had been seen and fixed, so it shows the fixes work. It does not show how the app does on new questions.

## How the answers were checked

Expected answers were worked out from the raw file by separate SQL in a different database engine (`tuning/score_shop.py`). They do not use the app's tables. After the key was corrected, both sides agree on every total: 1,013,748 sales lines worth £19,317,311.50 and 16,732 return lines worth £380,440.94.

Both sides follow the same written cleaning rules. The test shows that the rules are applied correctly, not that they are the only sensible rules.

## What went wrong in the first run

- **Six misses were the answer key's fault.** It overlooked 12 sales that were cancelled the same day (£93.83 in total). All 12 were looked up in the raw file, and the app was right on each.
- **"How many T-light holders sold"** gave revenue instead of units. The model misspelt the product name, and the rules that took over misread the question.
- **"Which country buys the most from us outside the UK"** gave no answer, because leaving something out was not supported.

Fixing those showed four more faults, now fixed and tested:

- "from us" was read as the United States
- "Outside the UK, France and Ireland" left out only the UK
- when several products fitted a name equally well, the app kept a guess; it now asks
- a user with access to everything was refused a simple count of rows

## Five more questions, tried by the owner

Five new questions were written after the fixes above, with answers from the same SQL. As written, **4 of 5 were right the first time**. The owner found both faults below in the running app.

- **"How many Jumbo Bag Red Retrospot did we sell"** gave £20,783 instead of 11,107 units. "How many" can no longer be answered with money.
- **"Compare Norway and Sweden sales"**, asked without a year, silently used one quarter. The app now uses all the data and says so. For "why" questions it uses the latest full quarter and says that.

Checking those showed a third: "how many mugs did Germany buy" ignored "mugs" and counted every product. The app now asks which product is meant.

None of the 40 questions could have shown the second fault, because every sales question that started a conversation had a date in it.

## Cleaning

| What | Rows | Value |
| --- | --- | --- |
| Removed: the same rows in both yearly sheets | 22,523 | £377,488 |
| Left out: postage, fees, vouchers, tests and corrections | 5,813 | −£71,499 |
| Left out: stock corrections with no price | 5,973 | £0 |
| Held back: price more than 20 times the usual one | 108 | £44,391 |
| Cancelled the same day, so counted as never sold | 1,237 | £339,017 |
| Kept, but no customer recorded | 227,112 | £2,564,386 |

A further 11,491 repeated rows (£53,000) were kept, because they look like the same item scanned twice in one order. The Data quality page shows the table above to the user.

## Limits

- The app cannot add up a group of products, such as all mugs, or count customers. It says so.
- One shop, and one person wrote all the questions.
- The shop has no costs, stock, targets or categories. The app says so when asked.
- With rules only, some wrong answers look right. "Takings between 1 March 2011 and 15 March 2011" gives the whole of March. The trained model should stay on for a real shop.
- An answer took about 1.6 seconds in the test, and 5.8 seconds with three browsers open at once on the same laptop.

## Repeat it

```
python -m insight.tuning.retail --shop
python -m insight.tuning.score_shop --planner local --name my-run
```

Questions: `eval/retail_questions.json`, SHA-256 `7622b55244802ef9c8aac570b6625cf920d3bd8012f4fd8771959a63e0511d42`.

Data: Chen, D. (2012). *Online Retail II*. UCI Machine Learning Repository, [doi.org/10.24432/C5CG6D](https://doi.org/10.24432/C5CG6D). Licensed under CC BY 4.0.
