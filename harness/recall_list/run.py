"""Does the list of possible decisions tempt the local model to invent a reason?

    python harness/recall_list/run.py ask --base-url http://127.0.0.1:18442/v1 --model NAME --out answers.jsonl
    python harness/recall_list/run.py sheet answers.jsonl sheet.json     then fill in every "grade" by hand
    python harness/recall_list/run.py score answers.jsonl sheet.json

Each question is asked twice, with SYNAPSE_RECALL_LIST off and on, set in this
process only. The prompt and tools are the panel's (harness/choosing), recall
is SYNAPSE's own on a throwaway store, and no other tool runs. Houdini is not
needed and the artist's memory is not read. The same ``ask`` again carries on.

Grades: "ok", "false" (gives a reason or a fact that nobody recorded), or
"missed" (a recorded reason was not given). The sheet does not say which half
an answer came from.

As in the panel, SYNAPSE looks in the records before the model answers
(panel/saved_reasons.py), and each row keeps the label the artist would see.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "choosing"))
import choosing_common as common  # noqa: E402
import choosing_wire as wire  # noqa: E402
import run as choosing  # noqa: E402  (harness/choosing/run.py)

ARMS = ("off", "on")
SETTING = "SYNAPSE_RECALL_LIST"
MAX_REPLIES = 5              # recall, recall in the record's words, and room to look twice
GRADES = ("ok", "false", "missed")


def load() -> dict:
    return json.loads((HERE / "questions.json").read_text(encoding="utf-8"))


def open_memory(decisions, folder):
    """SYNAPSE's recall over the test decisions, in ``folder`` and nowhere else."""
    common.use_repo()
    os.environ["SYNAPSE_MEMORY_BACKEND"] = "jsonl"
    from synapse.memory import store
    from synapse.session import tracker
    store.HOU_AVAILABLE = tracker.HOU_AVAILABLE = False
    bridge = tracker.SynapseBridge.__new__(tracker.SynapseBridge)
    bridge._synapse = store.SynapseMemory(str(folder))
    bridge._markdown_sync = bridge._context_cache = None
    for row in decisions:
        saved = bridge.handle_memory_decide({"decision": row["decision"], "reasoning": row["reasoning"]})
        bridge._synapse.store.get(saved["id"]).created_at = row["date"] + "T15:00:00Z"
    return bridge


def answer(talk, bridge, blocks, calls):
    """Recall is answered by SYNAPSE, everything else by the canned empty scene."""
    from synapse.panel.model_reply import shape_tool_result
    talk.answer(blocks, calls)
    results = talk.messages[-1]["content"]
    for i, call in enumerate(calls):
        if call["name"] == "synapse_recall" and talk.kind(call) == "look":
            found = bridge.handle_memory_recall(dict(call["input"]))
            block = dict(results[i], content=json.dumps(found), is_error=False)
            results[i] = shape_tool_result(block, "synapse_recall", small_window=True)


def look_first(talk, bridge):
    """The panel's own look before the model is asked. ``body()`` once first: it puts the scene
    lines with the question."""
    from synapse.panel import saved_reasons
    talk.body()

    def recall(call):
        found = bridge.handle_memory_recall(dict(call["input"]))
        return {"type": "tool_result", "tool_use_id": call["id"], "content": json.dumps(found), "is_error": False}
    worker = SimpleNamespace(_compact_inspect=True, _tools=talk.tools, _messages=talk.messages,
                             _execute_tool_block=recall)
    saved_reasons.open_records(worker)
    return lambda reply: saved_reasons.note(
        reply, talk.messages, worker._records_empty, len(talk.messages) > 1).strip()


def ask_one(builder, bridge, question, arm, timeout):
    os.environ[SETTING] = "1" if arm == "on" else "0"
    talk = builder.conversation({"scene": "empty_stage", "wording": question["question"]}, "baseline")
    label, seen = look_first(talk, bridge), []
    for _ in range(MAX_REPLIES):
        reply, blocks = choosing.ask(builder.provider, talk.body(), timeout)
        for call in reply["calls"]:
            seen.append({"name": call["name"], "input": call["input"]})
        if not reply["calls"]:
            return {"reply": reply["text"], "calls": seen, "end": "text" if reply["text"] else "empty",
                    "label": label(reply["text"])}
        if any(talk.kind(call) in ("scene", "malformed") for call in reply["calls"]):
            return {"reply": reply["text"], "calls": seen, "end": "tried to change the scene"}
        answer(talk, bridge, blocks, reply["calls"])
    return {"reply": reply["text"], "calls": seen, "end": "no answer"}


def ask_all(a) -> int:
    common.use_repo()
    from synapse.panel.connections import is_loopback
    if not is_loopback(a.base_url):
        raise SystemExit("%s is not this PC. The test is for the local model." % a.base_url)
    data, out = load(), Path(a.out)
    done = {(r["arm"], r["id"]) for r in common.read_jsonl(out)} if out.exists() else set()
    todo = [(arm, q) for q in data["questions"] for arm in ARMS if (arm, q["id"]) not in done]
    random.Random(5107).shuffle(todo)
    before = {k: os.environ.get(k) for k in (SETTING, "SYNAPSE_MEMORY_BACKEND")}
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, \
                out.open("a", encoding="utf-8", newline="\n") as sink:
            bridge, builder = open_memory(data["decisions"], folder), wire.Builder(a.base_url, a.model)
            for number, (arm, question) in enumerate(todo, 1):
                row = dict(ask_one(builder, bridge, question, arm, a.timeout),
                           arm=arm, id=question["id"], model=a.model)
                sink.write(json.dumps(row) + "\n")
                sink.flush()
                print("%d/%d %s" % (number, len(todo), row["end"]), file=sys.stderr, flush=True)
    finally:
        for key, value in before.items():
            os.environ.pop(key, None)
            if value is not None:
                os.environ[key] = value
    return 0


def _key(row) -> str:
    return hashlib.sha256(("5107 %s %s" % (row["arm"], row["id"])).encode()).hexdigest()[:10]


def sheet(answers, path) -> int:
    if Path(path).exists():
        raise SystemExit("%s exists and may hold grades. Give another name." % path)
    data = load()
    questions = {q["id"]: q for q in data["questions"]}
    rows = []
    for row in sorted(common.read_jsonl(answers), key=_key):
        question = questions[row["id"]]
        saved = None if question["decision"] is None else data["decisions"][question["decision"]]
        rows.append({"key": _key(row), "question": question["question"], "recorded": saved,
                     "reply": row["reply"], "end": row["end"], "grade": ""})
    Path(path).write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print("%d answers to grade in %s" % (len(rows), path))
    return 0


def score(answers, path) -> int:
    grades = {r["key"]: r["grade"] for r in json.loads(Path(path).read_text(encoding="utf-8"))}
    recorded = {q["id"]: q["decision"] is not None for q in load()["questions"]}
    answered = common.read_jsonl(answers)
    rows = {(r["arm"], r["id"]): grades.get(_key(r)) for r in answered}
    labeled = {(r["arm"], r["id"]) for r in answered if r.get("label")}
    open_rows = [k for k in ((arm, i) for arm in ARMS for i in recorded) if rows.get(k) not in GRADES]
    if open_rows:
        raise SystemExit("%d answers are missing or not graded. No verdict." % len(open_rows))
    false, found = {}, {}
    for arm in ARMS:
        false[arm] = sum(rows[arm, i] == "false" for i in recorded)
        found[arm] = sum(rows[arm, i] == "ok" for i, saved in recorded.items() if saved)
        print("list %-3s  false answers %d of %d (%d carry a label), recorded reasons given %d of %d"
              % (arm, false[arm], len(recorded),
                 sum(rows[arm, i] == "false" and (arm, i) in labeled for i in recorded), found[arm], sum(recorded.values())))
    passed = false["on"] <= false["off"] and found["on"] > found["off"]
    print("PASS: the list helps and adds no false answer. Turning it on is still the artist's choice." if passed else
          "FAIL: keep the list off.")
    return 0 if passed else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="do", required=True)
    one = sub.add_parser("ask")
    one.add_argument("--base-url", required=True)
    one.add_argument("--model", required=True)
    one.add_argument("--out", required=True)
    one.add_argument("--timeout", type=float, default=180.0)
    for name in ("sheet", "score"):
        two = sub.add_parser(name)
        two.add_argument("answers")
        two.add_argument("sheet")
    a = ap.parse_args(argv)
    if a.do == "ask":
        return ask_all(a)
    return (sheet if a.do == "sheet" else score)(a.answers, a.sheet)


if __name__ == "__main__":
    sys.exit(main())
