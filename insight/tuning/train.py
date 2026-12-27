"""LoRA training on one small GPU. Run with the training environment: python -m insight.tuning.train

Measured on a 4 GB GTX 1650, which has no native BF16: full precision with one
example at a time is stable and fits. Half precision was slower there, and
larger batches ran out of memory.
"""
import argparse
import json
import math
import random
import time
from pathlib import Path

import torch
from peft import LoraConfig, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer

ROOT = Path(__file__).resolve().parent.parent / "var" / "train"
MODULES = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]


def load(path, tokenizer, longest):
    """[(ids, answer length)]. Only the answer is scored, so the prompt is never learned."""
    rows, long = [], 0
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        prompt = tokenizer(tokenizer.apply_chat_template(row["messages"], tokenize=False, add_generation_prompt=True)).input_ids
        answer = tokenizer(row["answer"] + "<|im_end|>").input_ids
        if len(prompt) + len(answer) > longest:
            long += 1
            continue
        rows.append((prompt + answer, len(answer)))
    print(f"{path.name}: {len(rows)} examples, {long} left out for length", flush=True)
    return rows


def loss_of(model, ids, size):
    batch = torch.tensor([ids], device="cuda")
    logits = model(input_ids=batch, logits_to_keep=size + 1).logits[0, :-1]
    return torch.nn.functional.cross_entropy(logits.float(), batch[0, -size:])


@torch.no_grad()
def check(model, rows):
    model.eval()
    value = sum(loss_of(model, *row).item() for row in rows) / len(rows)
    model.train()
    return value


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--epochs", type=int, default=1)
    parser.add_argument("--rate", type=float, default=2e-4)
    parser.add_argument("--rank", type=int, default=16)
    parser.add_argument("--accumulate", type=int, default=16)
    parser.add_argument("--longest", type=int, default=400)
    parser.add_argument("--steps", type=int, help="stop early, for a trial run")
    parser.add_argument("--seed", type=int, default=3407)
    parser.add_argument("--output", type=Path, default=ROOT / "adapter")
    options = parser.parse_args()
    random.seed(options.seed), torch.manual_seed(options.seed)
    tokenizer = AutoTokenizer.from_pretrained(ROOT / "model")
    rows, held = load(ROOT / "train.jsonl", tokenizer, options.longest), load(ROOT / "check.jsonl", tokenizer, options.longest)[:60]
    model = AutoModelForCausalLM.from_pretrained(ROOT / "model", dtype=torch.float32, attn_implementation="sdpa").to("cuda")
    model.config.use_cache = False
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    model.enable_input_require_grads()
    model = get_peft_model(model, LoraConfig(r=options.rank, lora_alpha=2 * options.rank, lora_dropout=0, bias="none", task_type="CAUSAL_LM", target_modules=MODULES))
    weights = [p for p in model.parameters() if p.requires_grad]
    print(f"training {sum(p.numel() for p in weights):,} of {sum(p.numel() for p in model.parameters()):,} weights", flush=True)
    optimiser = torch.optim.AdamW(weights, lr=options.rate, weight_decay=0.01)
    total = options.steps or options.epochs * len(rows) // options.accumulate
    warm = max(1, total // 20)
    schedule = torch.optim.lr_scheduler.LambdaLR(optimiser, lambda n: min(1, (n + 1) / warm) * (.05 + .95 * (1 + math.cos(math.pi * min(1, n / total))) / 2))
    order, log = [], (ROOT / "log.jsonl").open("a", encoding="utf-8")

    def note(**fields):
        print(json.dumps(fields), flush=True)
        log.write(json.dumps(fields) + "\n"), log.flush()

    note(start=vars(options) | {"output": options.output.name}, examples=len(rows), steps=total, check_loss=round(check(model, held), 4))
    started = time.time()
    for step in range(1, total + 1):
        running = 0
        for _ in range(options.accumulate):
            order = order or random.sample(range(len(rows)), len(rows))
            loss = loss_of(model, *rows[order.pop()]) / options.accumulate
            loss.backward()
            running += loss.item()
        if not math.isfinite(running):
            raise SystemExit(f"loss is {running} at step {step}; stopping before the weights are ruined")
        norm = torch.nn.utils.clip_grad_norm_(weights, 1.0).item()
        optimiser.step(), schedule.step(), optimiser.zero_grad()
        if step % 10 == 0 or step == total:
            fields = {"step": step, "loss": round(running, 4), "norm": round(norm, 2), "minutes": round((time.time() - started) / 60, 1), "peak_mb": torch.cuda.max_memory_reserved() >> 20}
            if step % 50 == 0 or step == total:
                fields["check_loss"] = round(check(model, held), 4)
                model.save_pretrained(options.output)
            note(**fields)


if __name__ == "__main__":
    main()
