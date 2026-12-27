"""Asks the running service the open or locked half of the 200-question test, and marks each answer.

Each answer is right, declined (asked back, or said it can't) or wrong. The
marking rules are in ``wide_questions``. The locked half is for one final check
and needs --final. Run: python -m insight.tuning.score_wide --half open --planner local --name NAME
"""
import argparse
import contextlib
import io
import json
import os
import re
import tempfile
import time
from collections import Counter
from datetime import date
from pathlib import Path

from insight import access, compact, config, evaluate, service, snapshot, state
from insight.tuning import replies as replies_file
from insight.tuning import score_shop

DECLINED = ("clarify", "no_evidence", "out_of_scope", "unverified", "denied")


def names(label):
    """The ways an answer may write a label from the raw file."""
    label = score_shop.SAME.get(label, label)
    if match := re.fullmatch(r"(20\d\d)-(\d\d)(?:-(\d\d))?", label):
        day = date(int(match[1]), int(match[2]), int(match[3] or 1))
        return [label, f"{day:%d %B %Y}".lstrip("0"), f"{day:%d %b %Y}".lstrip("0")] if match[3] else [label, f"{day:%B %Y}", f"{day:%b %Y}"]
    if match := re.fullmatch(r"(20\d\d)-Q(\d)", label):
        return [label, f"Q{match[2]} {match[1]}", f"{match[1]} Q{match[2]}"]
    return [label]


def rows(db, sql):
    found = db.execute(sql).fetchall()
    return [(None, float(r[0])) if len(r) == 1 else (r[0] and str(r[0]), float(r[1])) for r in found]


def stated(answer, db, sql, ordered):
    (label, value), = rows(db, sql)
    if not any(evaluate.states(answer, name, value) for name in (names(label) if label else [None])):
        return False
    if ordered and label and sql.endswith("LIMIT 1 OFFSET 0"):       # "which is best" needs the best one first
        place = min(p for n in names(label) if (p := answer.lower().find(n.lower())) >= 0)
        for other, _ in rows(db, sql.replace("LIMIT 1 OFFSET 0", "LIMIT 4 OFFSET 1")):
            if any(0 <= answer.lower().find(n.lower()) < place for n in names(other) if n.lower() not in label.lower()):
                return False
    return True


def mark(case, result, db):
    declined = result["status"] in DECLINED
    if case["kind"] == "cannot":
        return "right" if declined else "wrong"
    if declined:
        return "right" if case.get("ask") and result["status"] == "clarify" else "declined"
    ordered = case["kind"] in ("ranking", "group", "followup", "extra")
    return "right" if any(all(stated(result["answer"], db, sql, ordered) for sql in option) for option in case["accept"]) else "wrong"


def load(half):
    return json.loads((config.HERE / "eval" / f"wide_{half}.json").read_text(encoding="utf-8"))


def check(db):
    """Every true answer exists, before the app is asked anything."""
    bad = 0
    for half in ("open", "locked"):
        for case in load(half):
            for sql in (s for option in case.get("accept", ()) for s in option):
                try:
                    (label, value), = rows(db, sql)
                    assert value > 0
                except Exception as exc:
                    bad += 1
                    print(case["id"], case["question"], "|", type(exc).__name__, sql)
    print("true answers that do not work:", bad)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--half", choices=("open", "locked"), default="open")
    parser.add_argument("--final", action="store_true", help="needed for the locked half, which is meant to be used once")
    parser.add_argument("--planner", choices=("local", "rules"), default="local")
    parser.add_argument("--name")
    parser.add_argument("--check", action="store_true", help="only check that every true answer exists")
    parser.add_argument("--again", action="store_true", help="mark the saved answers again without asking anything")
    parser.add_argument("--fresh", action="store_true", help="ask the model again, to measure speed")
    options = parser.parse_args()
    if options.planner == "local" and not options.again and not options.fresh:
        replies_file.remember()
    db = score_shop.truth()
    if options.check:
        return check(db)
    if options.half == "locked" and not options.final:
        parser.error("the locked half needs --final")
    if not options.name:
        parser.error("--name is needed")
    saved = config.HERE / "var" / "train" / f"wide-{options.name}.json"
    if options.again:
        done = json.loads(saved.read_text(encoding="utf-8"))
    else:
        store = snapshot.LocalStore(config.HERE / "var" / "shops" / "retail")
        version = store.current()[0]
        path, who = store.path(version), access.principal("score", ["executive"])
        memory, done, replies = state.LocalState(Path(tempfile.mkdtemp()) / "state.db"), [], []
        os.environ["INSIGHT_PLANNER"] = options.planner
        read = compact.read
        compact.read = lambda text: (replies.append(text), read(text))[1]
        started = time.time()
        for case in load(options.half):
            with contextlib.redirect_stdout(io.StringIO()):
                for question in filter(None, (case.get("after"), case["question"])):
                    replies.clear()
                    result = service.ask(question, case["id"], who, path, version, memory)
            used = [{k: e["data"].get(k) for k in ("metrics", "dimensions", "filters", "period")} for e in result["evidence"] if e["kind"] == "metric" and e["status"] == "ok"]
            done.append({**case, "status": result["status"], "answer": result["answer"], "model": list(replies), "used": used, "planner": result["mode"]["planner"], "ms": result["ms"],
                         "note": next((s.get("fallback") for s in result["trace"] if s.get("fallback")), None)})
        print(f"{(time.time() - started) / len(done):.1f} s each")
    for case in done:
        case["mark"] = mark(case, case, db)
    saved.write_text(json.dumps(done, indent=1, ensure_ascii=False), encoding="utf-8")
    for kind in dict.fromkeys(c["kind"] for c in done):
        print(f"{kind:10}", dict(Counter(c["mark"] for c in done if c["kind"] == kind)))
    print("all       ", dict(Counter(c["mark"] for c in done)))


if __name__ == "__main__":
    main()
