# Product decisions

Technical decisions are in [../DECISIONS.md](../DECISIONS.md).

## D-1: Make a useful product, not only a portfolio piece

Date: 27 December 2026 | Decided by: owner | Status: active

- **Signal:** offered a plan to stop and send the project to the recruiter, the owner said "no I wanna connect it and make a useful product"
- **Options:** finish as a portfolio piece; build for real users
- **Decision:** build for real users. The portfolio pack comes out of the same work.
- **Why:** the owner wants the project to be useful
- **Trade-off:** it takes longer to be ready to show
- **Would change if:** the job application has a deadline

## D-2: Small shop owners first

Date: 27 December 2026 | Decided by: Claude, owner can overrule | Status: active

- **Signal:** none from real users. This is a judgement.
- **Options:** small shop owners; retail analysts in large companies; keep the made-up retailer
- **Decision:** small shop owners
- **Why:** they can be reached without a sales process, one exported file is enough to start, and the real dataset we hold is from one small online retailer
- **Trade-off:** the large-company features already built, such as regional access and the 10-million-row work, matter less
- **Would change if:** the owner can reach a different group more easily, or shop owners will not share a file

## D-3: No more model training or scale work for now

Date: 27 December 2026 | Decided by: Claude, owner can overrule | Status: active

- **Signal:** the owner said twice that the direction was unclear, after a run of technical experiments
- **Options:** keep improving the model; test on real data and real people
- **Decision:** real data and real people first
- **Why:** nobody outside the project has used it, so we cannot tell which improvement matters
- **Trade-off:** known planner mistakes stay for now
- **Would change if:** step 1 shows the planner is the main cause of wrong answers

## D-4: Build before validation, using open data and an open release

Date: 27 December 2026 | Decided by: owner | Status: active

- **Signal:** the owner has no contact with shop owners: "we need to rely on oprnsource"
- **Options:** find shop owners to interview; use open data and public posts, then release openly; stop
- **Decision:** open data to prove the answers are right, public posts to look for the problem, then an open release so strangers can try it
- **Why:** it needs no contacts and every step can still fail visibly
- **Trade-off:** public posts are weak evidence, so most of the product is built before anyone is known to want it
- **Would change if:** the owner meets a shop owner willing to try it

## D-5: Quote the first-run score, not the score after fixes

Date: 27 December 2026 | Decided by: Claude, owner can overrule | Status: active

- **Signal:** the first run scored 32 of 40, then 40 of 40 once its mistakes had been seen and fixed (`insight/eval/retail.md`)
- **Options:** quote 40; quote 38, with the answer key corrected; quote 32
- **Decision:** quote 32 of 40, and publish the other two with the reasons
- **Why:** a score on questions already seen does not say how the app does on new ones
- **Trade-off:** the headline looks weaker than the app may be
- **Would change if:** new questions, on shops the app has not seen, give a fresh first-run score (step 3)

## D-6: Without dates, use all the data and say so

Date: 27 December 2026 | Decided by: Claude, owner can overrule | Status: active

- **Signal:** the owner asked to compare two countries without a date and got one quarter, unexplained (medium: a real use of the app)
- **Options:** keep the latest full quarter and say so; use all the data and say so; ask for dates every time
- **Decision:** use all the data and say so. "Why" and comparison questions keep the latest full quarter, and say so
- **Why:** "compare Norway and Sweden sales" reads as all sales, and asking every time is slow
- **Trade-off:** old sales weigh as much as recent ones, so "best seller" may not mean best seller now
- **Would change if:** people often add a date straight afterwards
