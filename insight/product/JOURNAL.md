# Journal

## 27 December 2026: plan written

- Built: scope, plan and decision log
- Done check: not applicable
- Surprise: a lot of tested engineering, and no evidence yet from anyone who would use it
- Decisions: D-1, D-2, D-3
- Screenshot: none

## 27 December 2026: step 1, a real shop

- Built: a real UK gift shop (1,067,371 rows) cleaned and connected; the screens now follow the shop's name, currency and missing data
- Done check: passed. 40 questions locked first; first run 32 of 40, the pass mark. After fixes 40 of 40, on questions already seen
- Surprise: six of the eight misses were errors in the answer key. The worst real fault was "buys the most from us", read as the United States
- Decisions: D-5
- Screenshot: screenshots/1-real-shop.png (public data)

## 27 December 2026: step 1, the owner's own test

- Built: "how many" always gives a count; a question without dates says what was assumed; an ignored product word leads to a question back
- Done check: 152 Insight tests pass, the 40 questions still score 40, the evaluation gate still passes
- Surprise: the owner found two faults in minutes that the 40 questions missed, because those were all written by one person and all had dates
- Decisions: D-6
- Screenshot: none

## 27 December 2026: a wider test, asked for by the owner

- Built: 200 questions in everyday wording, with answers from SQL; 100 open, 100 locked
- Done check: passed. All 200 true answers were checked before the run; the open half ran once and the locked half has not been asked
- Surprise: 52 of 100 right, against 40 of 40 on the earlier questions after fixes. The owner was right that we did not know how many faults there were
- Decisions: D-7
- Screenshot: none

## 27 December 2026: the app fixed after the wider test

- Built: product groups, days, weeks and weekdays, sales after refunds, two periods side by side, better follow-ups, and a plain reply to words the data cannot explain
- Done check: 162 Insight tests pass; the 40 shop questions score 40; the evaluation gate passes with the model and with the rules; both apps were opened in a browser
- Surprise: 3,000 generated questions with known plans found about ten faults that no test had, such as "April to June, compared with last year" read as two months. Trying the app by hand then found three more, including "top 3 only" forgetting the product group
- Decisions: D-8
- Screenshot: none

## 27 December 2026: the trained model on AWS

- Built: the live site now runs the fixed app and plans with the trained model; the engineering decisions are written up in `insight/DECISIONS.md`, sections 11 to 15
- Done check: partly passed. The update finished, the model loaded, the data is unchanged and signed-out requests are refused. A signed-in question has not been asked since the update
- Surprise: none
- Decisions: none new
- Screenshot: none

## 27 December 2026: first questions on the live site

- Built: a comparison of two periods now always shows both; the README is now full technical documentation
- Done check: passed for the trained model on AWS. The owner asked six signed-in questions, which took 6.4 to 9.6 seconds, and the model planned five. For the fix, 171 Insight tests pass and no score fell
- Surprise: "September to October", asked after "sales by month", lost September and called October both highest and lowest. Every prepared test asked such comparisons on their own, and none after a monthly question
- Decisions: none new
- Screenshot: none
