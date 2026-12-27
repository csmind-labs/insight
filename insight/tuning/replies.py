"""Remembers the model's replies while scoring, so a change to the app is checked again in seconds.

The model always gives the same reply to the same prompt, so a saved reply is
as good as a new one. Replies are filed by the model's own checksum: a new
model starts with an empty file.
"""
import hashlib
import json

from insight import config, local


def remember():
    model = hashlib.sha256((config.planner_dir() / "sha256.json").read_bytes()).hexdigest()[:12]
    folder = config.HERE / "var" / "train" / "replies"
    folder.mkdir(parents=True, exist_ok=True)
    path, ask = folder / f"{model}.jsonl", local.reply
    known = dict(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()) if path.exists() else {}

    def reply(messages, seconds=15):
        key = hashlib.sha256(json.dumps(messages, ensure_ascii=False).encode()).hexdigest()
        if key not in known:
            known[key] = ask(messages, 60)
            with path.open("a", encoding="utf-8") as out:
                out.write(json.dumps([key, known[key]], ensure_ascii=False) + "\n")
        return known[key]
    local.reply = reply
