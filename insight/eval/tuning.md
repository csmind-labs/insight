# Fine-tuning a small planner

Qwen2.5 0.5B Instruct was trained with LoRA to turn a question into a plan. It never sees or produces sales figures. Set `INSIGHT_PLANNER=local` to plan with it. The AWS deployment has used it since 27 December 2026.

## In the service

The model runs inside the API process on a CPU, with the ONNX Runtime version the service already pins, so it adds no packages. The exported model is 402 MB and takes about 1.6 seconds per question on a laptop CPU.

A fresh set of 50 questions, [planner_fresh.json](planner_fresh.json), was written and fixed (SHA-256 `f164513b…1bafba`) before the check below existed:

| Planner | Fresh set |
| --- | --- |
| Rules | 30/50 |
| Model alone | 40/50 |
| **Model with the check, as the service runs it** | **43/50** |

43 is the first run and the figure to quote. The check, [`compact.settle`](../compact.py), compares the plan with the words of the question before any query runs. It:

- puts back a store, product, supplier or region the plan left out, and moves one filed under the wrong heading
- refuses a filter the question does not mention
- counts "the last 3 months" in code
- refuses a company this business has no record of
- asks, instead of answering for the whole company, when a measure is not recorded that way, such as a sales target for one store.

If the plan is unusable or takes over 15 seconds, the rules plan the question. The answer always says which planner was used.

With this planner the application evaluation passes its gate: golden 30 of 31, holdout 17 of 21 (rules: 13), security 7 of 7. Two faults seen there were then fixed: comparing two named values now shows each one, and "the previous quarter" in a follow-up means the one before the last answer.

**Still wrong in the first fresh run:** two plans used a neighbouring measure (sales target for "did we make target", returned units for "returned a lot"). "Which stores dropped the most" was planned as stock shortages. "Q2 vs Q1" was planned as Q1 alone. The measure and period are shown with every answer, but nothing yet detects a wrong choice of measure.

# The training experiment

## Result

Each planner answered the same 60 questions in [planner_test.json](planner_test.json). A plan passes only if its metrics, breakdown, filters, period and comparison are all right. Sort order and row limits are not graded.

| Question type | Rules (used today without a model) | Small model, untrained | Small model, trained |
| --- | --- | --- | --- |
| Simple figures | 7/19 | 0/19 | 17/19 |
| Breakdowns | 6/13 | 0/13 | 11/13 |
| Comparisons | 2/5 | 0/5 | 5/5 |
| "Why" questions | 2/5 | 0/5 | 2/5 |
| Follow-ups | 5/7 | 0/7 | 7/7 |
| Policies and documents | 7/7 | 0/7 | 6/7 |
| Other companies | 3/4 | 0/4 | 4/4 |
| **All** | **32/60** | **0/60** | **52/60** |

- The trained model passed 23 questions the rules failed, and failed 3 the rules passed (exact McNemar test, p < 0.001). Its 95% interval is 76% to 93%.
- The untrained model scored 0 with the short prompt and 0 again with the format and examples spelled out. With instructions, 58 of its 60 replies were unusable. Some were cut off at the 140-token limit.
- The hosted model has not been scored on this set.

## What it gets wrong

- **Six plans were valid but wrong**, which is the serious kind, because a service without a check would answer them. Three dropped a name: "Voltaic sales tanked in the West" was planned for all of West. Two miscounted "the last N months". One chose orders instead of revenue.
- **Two were invalid**, so the service would reject them and use the rules.

## Limits

- One author wrote both the test and the training phrases, so expect a lower score from real users. The test was fixed before any training data existed (SHA-256 `5e94cdbf…64995877`), and training questions sharing five words in a row with any evaluation question are dropped.
- The errors above have now been read. They informed the check, so this set is no longer unbiased. The fresh set replaced it, and has now been read too.
- It takes 3.3 seconds per question on a GTX 1650. The rules take 0.02. On AWS the model is copied from S3 when a server starts ([measurements](../DECISIONS.md#13-the-trained-model-travels-separately-from-the-code)). The first six questions there took 6.4 to 9.6 seconds each, including the hosted model that writes the answer.

## Training

| | |
| --- | --- |
| Data | 4,795 generated questions, half on the demo catalogue and half on invented ones |
| Method | LoRA, rank 16, alpha 32, seven modules, 8.8 million trainable weights |
| Settings | learning rate 2e-4, batch 1 accumulated to 16, one pass, 299 steps, full precision |
| Hardware | GTX 1650 4 GB, 66 minutes, 2.7 GB peak |
| Loss on 60 held-back generated questions | 1.78 before, 0.007 after |

The low loss shows that it learned the generator's style. The 60 test questions are the better guide.

```powershell
insight/.venv/Scripts/python -m insight.tuning.examples
insight/var/train/.venv/Scripts/python -m insight.tuning.train
insight/var/train/.venv/Scripts/python -m insight.tuning.score --model --adapter --name tuned
insight/.venv/Scripts/python -m insight.tuning.score --rules --name rules
insight/var/train/.venv/Scripts/python -m insight.tuning.export
insight/.venv/Scripts/python -m insight.tuning.score --service --test planner_fresh --name fresh
```

The training environment needs `torch` (CUDA 11.8 build), `transformers`, `peft`, `accelerate`, `onnx`, `onnxruntime-genai` 0.20.0 and `openpyxl`. The model (Apache 2.0) goes in `insight/var/train/model`. Rules scoring needs a local snapshot.

## Real sales data

`python -m insight.tuning.retail` loads [Online Retail II](https://doi.org/10.24432/C5CG6D) (Chen, D., 2012, UCI Machine Learning Repository, CC BY 4.0). All 1,067,371 rows load, and two independent readings agree on a total of £19,287,250.57 net of cancellations. That total still includes 34,335 exact repeats. The data was not used in training. It has since been cleaned and connected to the app: see [retail.md](retail.md).
