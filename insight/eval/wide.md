# 200 questions in everyday wording

The earlier 40 questions were too tidy: every one that started a conversation had a date, and the wording was neat. This test has 200 new questions about the same real shop, written the way people type. They have missing dates, slips, slang, short forms and groups of products.

All 200 true answers are SQL on the raw file. The questions, true answers and marking rules were fixed before the app saw any of them. The questions were then split by a fixed random draw:

- **100 open questions**, used to find and fix faults
- **100 locked questions**, not yet asked, kept for one final check

## First run, open half, 27 December 2026

| | Right | Declined | Wrong |
| --- | --- | --- | --- |
| **With the trained model** | **52** | **22** | **26** |
| Rules only | 39 | 40 | 21 |

"Declined" means the app asked back or said it couldn't answer. That is safe, but no help. "Wrong" is the serious one: a confident answer to a different question.

| Kind of question, with the model | Right | Declined | Wrong |
| --- | --- | --- | --- |
| One figure, with dates | 17 | 2 | 3 |
| One figure, no dates | 8 | 1 | 1 |
| Best, worst and lists | 7 | 5 | 6 |
| Groups, such as all mugs | 0 | 9 | 1 |
| One against another | 5 | 0 | 4 |
| Over time, and why | 4 | 1 | 2 |
| Follow-up questions | 5 | 0 | 4 |
| In the file, but not offered by the app | 0 | 4 | 1 |
| Cannot be answered from the file | 6 | 0 | 4 |

## What caused the 48 misses

| Cause | Misses | Of those, wrong |
| --- | --- | --- |
| The app's code, or something it cannot do yet | 29 | 15 |
| The trained model | 19 | 11 |

A miss counts against the model only if the app could have given the right answer from a better plan. This was sorted by hand, and a few could go either way.

The rule set beforehand was: train again if the model causes more than 10 misses in the open 100. It caused 19.

## After fixing the app, 27 December 2026

The same model and the same 100 open questions. **This is not a fair score**, because the app was fixed using these questions. The fair score will come from the locked half, which has still not been asked.

| | Right | Declined | Wrong |
| --- | --- | --- | --- |
| **With the trained model** | **94** | **3** | **3** |
| Rules only | 68 | 26 | 6 |

The six that remain:

| | Question | Mark | Why |
| --- | --- | --- | --- |
| o054 | cushions sold in q3 2011 | wrong | misses one product whose name is misspelt "SQUARECUSHION" in the file |
| o057 | do magnets sell well | wrong | the true answer here also counts "magnetic" memo pads, which the app leaves out |
| o058 | how many aprons were returned | wrong | says 339, not 341: one apron was returned but never sold under that name, so the app does not know it |
| o086 | how many countries do we sell to | declined | cannot count countries |
| o089 | what share of revenue comes from our top 10 products in 2011 | declined | cannot work out a share |
| o090 | how many customers do we have | declined | cannot count customers |

The true answers were not changed, even where the app's answer is arguably better.

Most of the model's 19 misses are now put right by code, which reads dates, countries, products and sorting from the question itself. None of the six above comes from the model.

## Limits

- One person wrote all 200 questions, copying everyday wording. Real shop owners will ask differently.
- One shop. The score says nothing about other shops' files.
- All 100 open answers were read by hand, and none was marked wrongly.

## The model's misses

| | Question | Mark | What went wrong |
| --- | --- | --- | --- |
| o007 | how much did the germans spend with us in 2010 | declined | took "the germans" for another company |
| o021 | how much did we sell on 5 december 2011 | wrong | one day became five days |
| o023 | how much does japan buy from us | declined | looked in documents instead of sales |
| o038 | where do we get the most returns from, not counting the uk | declined | grouped by store instead of country |
| o039 | give me the top 3 items by quantity for q3 2011 | wrong | sorted from smallest |
| o041 | top seller in ireland last year | declined | "seller" is not a grouping |
| o043 | top 5 sellers for xmas 2010 | declined | "seller" is not a grouping |
| o044 | what are people buying in france | wrong | left out the product list |
| o045 | top 3 countries for the regency cakestand 3 tier | declined | garbled the product name |
| o046 | hot sellers in sept 2011 | declined | "hot sellers" became a hot water bottle |
| o061 | how much more did we sell in nov than oct 2010 | wrong | compared with last year, not last month |
| o062 | how did september 2011 compare to august | wrong | left out the comparison |
| o063 | did we get more orders in q3 2011 than q2 2011 | wrong | compared with last year, not last quarter |
| o065 | sweden denmark norway sales 2011 | wrong | added three countries together |
| o073 | sales trend | wrong | left out the months |
| o074 | why did france go up in q3 2011 | declined | used profit instead of sales |
| o078 | sales in 2011 → compare that to 2010 | wrong | left out the comparison |
| o092 | what did we spend on ads in 2011 | wrong | answered with sales |
| o098 | what stock is running low | wrong | answered with average order value |

## The app's misses

| | Question | Mark | What went wrong |
| --- | --- | --- | --- |
| o002 | how much did we make from overseas customers in 2011 | declined | does not know "overseas" |
| o006 | aussie sales q1 2011 | wrong | rejected the model's correct "Australia" for "aussie" |
| o016 | how many orders came in last month | wrong | counts the current month as last month |
| o027 | how many gin and tonic signs have we sold | wrong | matched "and" and picked a mug |
| o034 | which quarter was strongest | wrong | one quarter used when no dates were given |
| o036 | busiest month for party bunting | wrong | one quarter used when no dates were given |
| o037 | best day of sales in 2011 | wrong | no sales by day |
| o050 | what sold most last month | wrong | counts the current month as last month |
| o051 | whats our best selling mug | declined | cannot add up a group of products |
| o052 | how many mugs did we sell in 2011 | declined | cannot add up a group of products |
| o053 | doormat sales in 2010 | declined | cannot add up a group of products |
| o054 | cushions sold in q3 2011 | declined | cannot add up a group of products |
| o055 | top 3 lunch bags by units | declined | cannot add up a group of products |
| o056 | which teapot sells best | declined | cannot add up a group of products |
| o057 | do magnets sell well | declined | cannot add up a group of products |
| o058 | how many aprons were returned | declined | cannot add up a group of products |
| o059 | how much do we make from umbrellas | wrong | chose one umbrella without asking |
| o060 | how many clocks did we sell to australia | declined | cannot add up a group of products |
| o070 | weekly sales in november 2011 | wrong | no sales by week |
| o077 | best selling products by units in october 2011 → top 3 only | wrong | did not pass on the earlier question |
| o079 | chilli lights revenue in 2011 → how many units | wrong | did not pass on the earlier question |
| o083 | sales to japan in 2011 → what did they buy most | wrong | did not pass on the earlier question |
| o086 | how many countries do we sell to | declined | cannot count countries |
| o087 | sales after refunds in 2011 | wrong | cannot take refunds off sales |
| o088 | which day of the week is busiest | declined | no days of the week |
| o089 | what share of revenue comes from our top 10 products in 2011 | declined | cannot work out a share |
| o090 | how many customers do we have | declined | cannot count customers |
| o093 | which staff member sold the most | wrong | fallback rules gave the total |
| o100 | why do people return the regency cakestand 3 tier | wrong | did not say that reasons are not recorded |

## Repeat it

```
python -m insight.tuning.score_wide --check
python -m insight.tuning.score_wide --half open --planner local --name my-run
```

SHA-256 of `wide_open.json`: `fa76b7009c37c34ed8434a02520a60e4138a39da6e34e5ab05cdf4ac7dbdf7de`

SHA-256 of `wide_locked.json`: `eda0b8229708ba8c155a24b1461c3d2b3587c44a25a3b98f8632888ade8e5522`
