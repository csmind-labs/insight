"""Scores planners on eval/planner_test.json or eval/planner_fresh.json, which training never sees.

  python -m insight.tuning.score --rules              the planner the service uses without a model
  python -m insight.tuning.score --model [--adapter]  the small model, before or after training
  python -m insight.tuning.score --cpu                the exported model alone, on the CPU
  python -m insight.tuning.score --service            what the service does with INSIGHT_PLANNER=local
"""
import argparse
import json
import time
from collections import Counter
from datetime import date

from insight import access, config, planner, semantic
from insight.tuning import replies as replies_file
from insight import compact
from insight.tuning.examples import known_demo

ROOT = config.HERE / "var" / "train"


class Fixed:
    """The demo catalogue with its real last day."""
    @staticmethod
    def random():
        return 0


def previous(case):
    """The earlier turn of a follow-up, as the conversation stores it."""
    if "after" not in case:
        return None
    first = case["after"]["metrics"][0]
    return {"metrics": first["m"], **{k: first[k] for k in ("by", "where") if k in first}, "from": first["from"], "to": first["to"]}


def problems(case, plan, known):
    """What is wrong with a plan. An empty list is a pass."""
    kind = case["kind"]
    if kind == "outside":
        return [] if plan.outside else ["answered with our own figures"]
    if plan.outside:
        return [f"refused as {plan.outside}"]
    if kind == "documents":
        return [] if plan.documents and not plan.metrics else ["planned figures for a document question"]
    if not plan.metrics:
        return ["no figures planned"]
    query, found = plan.metrics[0], []
    if not (set(query.metrics) & set(case["m"]) if case.get("any") else set(query.metrics) == set(case["m"])):
        found.append(f"metrics {query.metrics}")
    if set(query.dimensions) != set(case.get("by", [])):
        found.append(f"breakdown {query.dimensions}")
    if {k: set(v) for k, v in query.filters.items()} != {k: set(v) for k, v in case.get("where", {}).items()}:
        found.append(f"filters {query.filters}")
    clip = lambda a, b: (max(date.fromisoformat(str(a)), known["first"]), min(date.fromisoformat(str(b)), known["last"]))
    if clip(query.start, query.end) != clip(case["from"], case["to"]):
        found.append(f"period {query.start} to {query.end}")
    if kind == "why":
        if not plan.documents:
            found.append("no document search")
    elif query.compare != case.get("vs", "none"):
        found.append(f"comparison {query.compare}")
    return found


def words(known, who):
    from insight import retrieval, snapshot
    return planner.vocabulary(known, retrieval.words(snapshot.store().path(snapshot.store().current()[0]), who))


def cpu(cases, known):
    from insight import local
    for case in cases:
        reply = local.reply(compact.prompt(case["q"], known, previous(case)))
        try:
            yield compact.expand(compact.read(reply), case["q"], known), reply
        except planner.PlanError as exc:
            yield exc, reply


def service(cases, known):
    from insight import local
    vocabulary = words(known, access.principal("score", ["executive"]))
    for case, (fallback, _) in zip(cases, rules(cases, known)):
        before = previous(case)
        history = [{"question": "", "plan": compact.expand(before, "", known).model_dump(mode="json")}] if before else []
        try:
            yield local.plan(case["q"], known, history, vocabulary), "local model"
        except planner.PlanError as exc:
            yield fallback, f"rules, because: {exc}"


def rules(cases, known):
    """What the service does without a model, including its check for other companies."""
    who = access.principal("score", ["executive"])
    vocabulary = words(known, who)
    for case in cases:
        before = previous(case)
        history = [{"question": "", "plan": compact.expand(before, "", known).model_dump(mode="json")}] if before else []
        names = planner.strangers(case["q"], vocabulary)
        yield planner.Plan(outside=names[0][:80]) if names else planner.rules(case["q"], known, who, history), ""


# The short prompt relies on training for the format. This spells it out, so an untrained model gets a fair try.
FORMAT = f"""
Reply with JSON only. Keys: "metrics" (from {", ".join(semantic.NAMES)}), "by" (breakdown: month, quarter, region, category, store, product, supplier, channel, segment, return_reason), "where" (filters, such as {{"region":["West"]}}), "from" and "to" (dates), "compare" ("previous_year" or "previous_period"), "why" (true when asked for a cause), "sort" ("asc" for lowest first), "top" (a number). Leave out keys that are not needed.
Questions about policies, contracts or reviews: {{"documents":true}}. Questions about another company: {{"outside":"its name"}}.
Example: units by store in May 2026 for Home -> {{"metrics":["units"],"by":["store"],"where":{{"category":["Home"]}},"from":"2026-05-01","to":"2026-05-31"}}
Example: why did profit fall in Q1 2026 -> {{"metrics":["gross_profit"],"from":"2026-01-01","to":"2026-03-31","why":true}}"""


def model(cases, known, adapter, explained=False):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    tokenizer = AutoTokenizer.from_pretrained(ROOT / "model")
    network = AutoModelForCausalLM.from_pretrained(ROOT / "model", dtype=torch.float32, attn_implementation="sdpa").to("cuda")
    if adapter:
        from peft import PeftModel
        network = PeftModel.from_pretrained(network, adapter)
    network.eval()
    for case in cases:
        messages = compact.prompt(case["q"], known, previous(case))
        messages[0]["content"] += FORMAT if explained else ""
        text = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        ids = tokenizer(text, return_tensors="pt").to("cuda")
        with torch.no_grad():
            reply = tokenizer.decode(network.generate(**ids, max_new_tokens=140, do_sample=False, temperature=None, top_p=None, top_k=None)[0, ids.input_ids.shape[1]:], skip_special_tokens=True)
        try:
            yield compact.expand(compact.read(reply), case["q"], known), reply
        except planner.PlanError as exc:
            yield exc, reply


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rules", action="store_true")
    parser.add_argument("--model", action="store_true")
    parser.add_argument("--cpu", action="store_true")
    parser.add_argument("--service", action="store_true")
    parser.add_argument("--test", choices=("planner_test", "planner_fresh"), default="planner_test")
    parser.add_argument("--adapter", nargs="?", const=str(ROOT / "adapter"))
    parser.add_argument("--explained", action="store_true", help="describe the plan format in the prompt")
    parser.add_argument("--name", required=True, help="the result is written to var/train/score-NAME.json")
    parser.add_argument("--fresh", action="store_true", help="ask the model again, to measure speed")
    options = parser.parse_args()
    if options.service and not options.fresh:
        replies_file.remember()
    known = known_demo(Fixed)
    cases = json.loads((config.HERE / "eval" / f"{options.test}.json").read_text(encoding="utf-8"))
    planned = rules(cases, known) if options.rules else cpu(cases, known) if options.cpu else service(cases, known) if options.service else model(cases, known, options.adapter, options.explained)
    rows, right, total, started = [], Counter(), Counter(), time.time()
    for case, (plan, reply) in zip(cases, planned):
        wrong = [f"unusable: {plan}"] if isinstance(plan, Exception) else problems(case, plan, known)
        rows.append({"id": case["id"], "kind": case["kind"], "question": case["q"], "problems": wrong, "reply": reply})
        total[case["kind"]] += 1
        right[case["kind"]] += not wrong
    for row in rows:
        if row["problems"]:
            print(row["id"], row["question"], "|", "; ".join(row["problems"])[:150], f"[{row['reply'][:110]}]" if options.service else "")
    print({k: f"{right[k]}/{n}" for k, n in total.items()}, f"all {sum(right.values())}/{len(rows)}", f"{(time.time() - started) / len(rows):.2f} s each")
    (ROOT / f"score-{options.name}.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
