# Plan: CSMind Insight

One step at a time. A step is ticked only when its check has been run and passed.

## Done before this plan

- [x] Question answering with checked figures, on a made-up shop
- [x] Live demo on AWS (made-up shop, planning with the trained model since 27 December 2026)
- [x] Loader for messy data, tested to 10 million rows on a laptop
- [x] Small trained planner with a safety check: 43 of 50 on new questions, made-up shop

## Now

- [x] **1. Answer questions about a real shop.** Clean Online Retail II and connect it as a second shop.
  - Done when: 40 questions, written before the first run, are scored against answers worked out separately from the raw file, and the score is recorded whatever it is
  - Result: 32 of 40 on the first run, which was the pass mark. Details in `insight/eval/retail.md`
- [ ] **2. Look for the problem in public.** Search open forums and reviews of similar tools for shop owners describing it in their own words.
  - Done when: 20 real posts are logged with links and dates, sorted into "supports", "contradicts" and "different problem"

## Next

- [ ] **3. Upload your own file.**
  - Done when: three open shop datasets that the app has never seen, each with different columns, load and answer 10 questions each, with the scores recorded
- [ ] **4. Keep shops apart.** Private data and deletion.
  - Done when: tests pass for a signed-out visitor, the owner of the data and a different user
- [ ] **5. Release it as open source and let strangers try it.** Needs the owner's approval: a licence and a public post.
  - Done when: a person we do not know has run it on their own file and told us what happened
- [ ] **6. Public API.** A shop's other tools can ask questions.
  - Done when: a key made for one shop gets a checked answer, cannot read another shop, and stops working once cancelled
- [ ] **7. MCP server.** AI assistants can ask questions through the API.
  - Done when: an assistant gets the same answer and evidence as the website for 10 questions, under the same access rules

## Can be shown at any time

- [ ] **Portfolio pack:** merge the open pull requests, update the live demo, and write a short case study with a 3-minute demo script
  - Done when: a stranger can follow the README, open the demo and get a correct answer
