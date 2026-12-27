"""The fine-tuned planner, run inside the API process on a CPU.

The model is Qwen2.5 0.5B trained to write one short plan (see ``tuning``). It
is small, so its plan is a proposal: ``compact.settle`` checks it against the
words of the question before anything is queried, and any failure falls back to
the rules.
"""
import hashlib
import json
import threading
import time
from functools import lru_cache

import numpy as np

from insight import compact, config, planner
from insight.planner import PlanError

LONGEST = 140           # tokens in a reply; the longest training answer is about 100
_lock = threading.Lock()        # one reply already uses every core, so two at once would only be slower


def ready():
    return (config.planner_dir() / "sha256.json").exists()


@lru_cache(maxsize=1)
def load():
    import onnxruntime as ort
    from tokenizers import Tokenizer
    root = config.planner_dir()
    if not ready():
        raise PlanError("The local planner model is missing. Run: python -m insight.tuning.export")
    for name, expected in json.loads((root / "sha256.json").read_text(encoding="utf-8")).items():
        with (root / name).open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != expected:
                raise PlanError(f"Checksum mismatch for {name}")
    session = ort.InferenceSession(str(root / "model.onnx"), providers=["CPUExecutionProvider"])
    shape = json.loads((root / "genai_config.json").read_text(encoding="utf-8"))["model"]["decoder"]
    empty = np.zeros((1, shape["num_key_value_heads"], 0, shape["head_size"]), np.float32)
    return Tokenizer.from_file(str(root / "tokenizer.json")), session, {i.name: empty for i in session.get_inputs() if i.name.startswith("past_key_values")}


def chat(messages):
    # A question must not be able to close its own turn and open another.
    return "".join(f"<|im_start|>{m['role']}\n{m['content'].replace('<|', '< |')}<|im_end|>\n" for m in messages) + "<|im_start|>assistant\n"


def reply(messages, seconds=15):
    """The model's most likely reply. Raises PlanError when it takes too long."""
    deadline = time.monotonic() + seconds
    if not _lock.acquire(timeout=seconds):
        raise PlanError("The local planner is busy")
    try:
        tokenizer, session, kept = load()
        end = tokenizer.token_to_id("<|im_end|>")
        ids = tokenizer.encode(chat(messages), add_special_tokens=False).ids
        names, outputs = [o.name for o in session.get_outputs()], []
        step, seen = ids, len(ids)
        while len(outputs) < LONGEST:
            if time.monotonic() > deadline:
                raise PlanError("The local planner ran out of time")
            values = dict(zip(names, session.run(None, {"input_ids": np.array([step], np.int64), "attention_mask": np.ones((1, seen), np.int64), **kept})))
            token = int(values["logits"][0, -1].argmax())
            if token == end:
                break
            outputs.append(token)
            kept = {name: values[name.replace("past_key_values", "present")] for name in kept}
            step, seen = [token], seen + 1
        return tokenizer.decode(outputs)
    finally:
        _lock.release()


def plan(question, known, history, vocabulary, seconds=15):
    """A checked Plan. Raises PlanError when the rules should plan instead."""
    turn = next((t["plan"]["metrics"][0] for t in reversed(history) if t.get("plan", {}).get("metrics")), None)
    previous = compact.shorten(turn) if turn and compact.follows(question, known) else None
    short = compact.read(reply(compact.prompt(question, known, previous), seconds))
    return planner.usable(compact.expand(compact.settle(short, question, known, previous, vocabulary), question, known), known)
