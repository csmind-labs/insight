"""Turns the trained adapter into one ONNX model that runs on a CPU. Run: python -m insight.tuning.export

The service already uses ONNX Runtime for search, so the planner adds no packages.
"""
import argparse
import hashlib
import json
import subprocess
import sys

import onnx
import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer

from insight import config

ROOT = config.HERE / "var" / "train"


# The runtime the service pins needs separate query, key and value steps. The builder has no option for that.
BUILD = """import importlib.util, os, runpy, sys
sys.path.insert(0, os.path.join(os.path.dirname(importlib.util.find_spec("onnxruntime_genai").origin), "models"))
from builders import base, qwen
for kind in (*vars(base).values(), *vars(qwen).values()):
    if isinstance(kind, type) and "is_packed_matmul_supported" in vars(kind):
        kind.is_packed_matmul_supported = lambda self: False
runpy.run_module("builder", run_name="__main__")"""


def stamp(path, opset=21, ir=10):
    """Label the model for the ONNX Runtime the service pins, which knows nothing newer than opset 21.

    The operators used here are the same in both versions. ``score --service`` checks the result.
    """
    model = onnx.load(str(path), load_external_data=False)
    for item in model.opset_import:
        if item.domain in ("", "ai.onnx"):
            item.version = min(item.version, opset)
    for node in model.graph.node:      # newer versions added optional parts; these are empty or switched off here
        while node.input and not node.input[-1]:
            node.input.pop()
        for unused in [a for a in node.attribute if a.name == "softcap" and a.f == 0]:
            node.attribute.remove(unused)
    model.ir_version = min(model.ir_version, ir)
    onnx.save(model, str(path))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--precision", choices=("int4", "fp32"), default="int4")
    parser.add_argument("--adapter", default="adapter", help="folder in var/train that holds the trained adapter")
    options = parser.parse_args()
    # INSIGHT_PLANNER_MODEL says where the result goes, so a new model can be tried beside the one in use.
    merged, output = ROOT / options.adapter.replace("adapter", "merged"), config.planner_dir()
    if not (merged / "config.json").exists():
        model = PeftModel.from_pretrained(AutoModelForCausalLM.from_pretrained(ROOT / "model", dtype=torch.float32), ROOT / options.adapter).merge_and_unload()
        model.save_pretrained(merged)
        AutoTokenizer.from_pretrained(ROOT / "model").save_pretrained(merged)
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()) and not (output / "genai_config.json").exists():
        sys.exit(f"{output} holds something else; choose an empty folder")
    (output / "sha256.json").unlink(missing_ok=True)       # a half-written model must not look ready
    (output / "model.onnx.data").unlink(missing_ok=True)
    subprocess.run([sys.executable, "-c", BUILD, "-i", str(merged), "-o", str(output), "-p", options.precision, "-e", "cpu",
                    "-c", str(ROOT / "cache"), "--extra_options", "accuracy_level=4", "shared_embeddings=false", "embedding_quant_type=int4"], check=True)
    stamp(output / "model.onnx")
    files = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(output.iterdir()) if f.suffix in (".onnx", ".data") or f.name == "tokenizer.json"}
    (output / "sha256.json").write_text(json.dumps(files, indent=1), encoding="utf-8")
    print({f.name: f"{f.stat().st_size / 1e6:.0f} MB" for f in output.iterdir()})


if __name__ == "__main__":
    main()
