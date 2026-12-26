"""Measure the model step for typed questions with the local model, without Houdini.

    python scripts/dive_pick_run.py --lines typed_lines.json --endpoint http://127.0.0.1:18442/v1 --model NAME --out dive_pick.json

Each line of the file is read twice against its small scene: as SYNAPSE reads it by itself (off), and with the
model picking a question where SYNAPSE can't (on). It prints totals and never a line, so that the file stays
sealed. Then it measures what the step costs: the wait on questions, on ordinary requests, and what the next
chat's first word pays when the step took the server's prompt cache. Only a server on this machine is asked,
and nothing is written but ``--out``. ``--check`` reads the file and stops.
"""
from __future__ import annotations

import argparse
import http.client
import json
import statistics
import sys
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from synapse.panel import dive_ask  # noqa: E402
from synapse.panel.connections import is_loopback  # noqa: E402
from synapse.panel.system_prompt_small import build_small_system_prompt  # noqa: E402
from synapse.prompts import dive, dive_pick, dive_plain  # noqa: E402
from synapse.prompts.world import World  # noqa: E402
from synapse.scene_recipes.names import NODE, Known  # noqa: E402

KINDS = {**dive_pick.PICKS, "none": ""}
#: What was agreed before the run, in seconds: half of the sorted lines, 95 of 100, all of them, and the next chat's first word.
MARKS = {"half": 0.8, "most": 1.5, "all": 2.75, "next_chat": 0.3}
#: Of the questions: at least so many more right. Of all lines: at most so many more wrong. Of the others: at most so many newly taken.
COUNTS = {"more_right": 20, "more_wrong": 3, "others_taken": 0}


def world_of(scene: dict) -> World:
    names = {path: frozenset(filter(None, map(dive_plain.spelled, keys))) for path, keys in scene.get("settings", {}).items()}
    return World(things=tuple(Known(path, kind, NODE) for path, kind in scene["nodes"]), selection=tuple(scene.get("selection", ())),
                 network=scene["network"], network_known=True, panes=names,
                 carries={path: tuple(held) for path, held in scene.get("attributes", {}).items()})


def faults(data: dict) -> list[str]:
    """What is wrong with the file itself, by scene and line number."""
    out = []
    for scene in data["scenes"]:
        paths = {p for p, _k in scene["nodes"]}
        out += ["%s: no node %s" % (scene["name"], p) for p in (*scene.get("selection", ()), *scene.get("settings", {}), *scene.get("attributes", {})) if p not in paths]
        for n, row in enumerate(scene["lines"]):
            if row["question"] not in KINDS:
                out.append("%s line %d: question is %r" % (scene["name"], n, row["question"]))
            elif row["question"] != "none" and (not row.get("node") or any(p not in paths and p != "/" for p in row["node"])):
                out.append("%s line %d: node is not in the scene" % (scene["name"], n))
            elif row["question"] == "trace" and not row.get("what"):
                out.append("%s line %d: a trace needs what" % (scene["name"], n))
    return out


def grade(found, row: dict) -> str:
    """RIGHT, ASKS (which node, with the right one on offer), WRONG, or CHAT."""
    if found is None or found.action not in dive.ACTIONS:
        return "CHAT"
    if row["question"] == "none" or found.action != KINDS[row["question"]]:
        return "WRONG"
    if found.asks:
        return "ASKS" if not found.options or set(found.options) & set(row["node"]) else "WRONG"
    if found.values.get("node") not in row["node"]:
        return "WRONG"
    said, meant = found.values.get("what"), {dive_plain.spelled(w) for w in row.get("what") or ()}
    if found.action == dive.MODEL or not said:
        return "RIGHT" if found.action in (dive.MODEL, dive.WHY) or not meant else "WRONG"
    return "RIGHT" if dive_plain.spelled(str(said)) in meant else "WRONG"


def first_word(endpoint: str, model: str, key: str, system: str, line: str) -> float:
    """Seconds until a chat turn's first word arrives."""
    at = urlsplit(endpoint)
    path = at.path.rstrip("/")
    path = path if path.endswith("/chat/completions") else (path or "/v1") + "/chat/completions"
    conn = http.client.HTTPConnection(at.netloc, timeout=120)
    headers = {"Content-Type": "application/json", **({"Authorization": "Bearer " + key} if key else {})}
    body = {"model": model, "stream": True, "temperature": 0, "max_tokens": 8, "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": line}]}
    began = time.monotonic()
    try:
        conn.request("POST", path, json.dumps(body).encode("utf-8"), headers)
        got = conn.getresponse()
        if got.status != 200:
            raise ValueError("the model server answered with HTTP %d" % got.status)
        for raw in got:
            if raw.startswith(b"data:") and b"[DONE]" not in raw:
                choice = (json.loads(raw[5:]).get("choices") or [{}])[0].get("delta", {})
                if choice.get("content") or choice.get("reasoning_content") or choice.get("tool_calls"):
                    return time.monotonic() - began
        raise ValueError("the server sent no word")
    finally:
        conn.close()


def spread(took: list[float]) -> dict:
    ordered = sorted(took)
    return {"count": len(took), **({"half": round(statistics.median(took), 3), "most": round(ordered[min(len(took) - 1, int(len(took) * .95))], 3),
                                    "longest": round(ordered[-1], 3)} if took else {})}


def run(data: dict, ask, next_chat=None, ordinary=()) -> dict:
    """``ask(line)`` is one call to the model. ``next_chat(sorted)`` times a chat's first word, after a sorted line or not."""
    off, on, took, late, rows = Counter(), Counter(), [], Counter(), []

    def sort(line: str):
        began = time.monotonic()
        try:
            return ask(line)
        except Exception as exc:  # noqa: BLE001 -- the panel would send the line to the chat
            late[type(exc).__name__] += 1
            return None
        finally:
            took.append(time.monotonic() - began)
    for scene in data["scenes"]:
        world = world_of(scene)
        for n, row in enumerate(scene["lines"]):
            line, kind = row["line"], "other" if row["question"] == "none" else "question"
            alone = dive.read(line, world)
            before = grade(alone, row)
            after, sorted_ = before, False
            if (alone is None or alone.action not in dive.ACTIONS) and dive_pick.worth(line) and dive_pick.has_subject(line, world):
                sorted_ = True
                after = grade(dive_pick.reading(sort(line), line, world), row)
            off[kind, before] += 1
            on[kind, after] += 1
            rows.append({"scene": scene["name"], "line": n, "off": before, "on": after, "sorted": sorted_})
    paying = [line for line in ordinary if dive_pick.worth(line)]
    plain, took = took, []
    for line in paying[:40]:
        sort(line)
    report = {"off": {"%s %s" % k: v for k, v in sorted(off.items())}, "on": {"%s %s" % k: v for k, v in sorted(on.items())},
              "sorted_lines": spread(plain), "ordinary_requests": {"looked_at": len(ordinary), "would_wait": len(paying), **{"waits": spread(took)}},
              "no_answer": dict(late), "lines": rows}
    if next_chat is not None:
        rest, after = [next_chat(False) for _ in range(5)], [next_chat(True) for _ in range(5)]
        report["next_chat"] = {"without": round(statistics.median(rest), 3), "after_a_sorted_line": round(statistics.median(after), 3),
                               "added": round(statistics.median(after) - statistics.median(rest), 3)}
    waits, more = report["sorted_lines"], report.get("next_chat", {}).get("added")
    report["marks"] = {"half": waits.get("half", 0) <= MARKS["half"], "most": waits.get("most", 0) <= MARKS["most"], "all": waits.get("longest", 0) <= MARKS["all"],
                       **({"next_chat": more <= MARKS["next_chat"]} if more is not None else {})}
    taken = [sum(v for (kind, got), v in side.items() if kind == "other" and got != "CHAT") for side in (off, on)]
    wrong = [sum(v for (_kind, got), v in side.items() if got == "WRONG") for side in (off, on)]
    report["counted"] = {"more_right": on["question", "RIGHT"] - off["question", "RIGHT"], "more_wrong": wrong[1] - wrong[0], "others_taken": taken[1] - taken[0]}
    report["marks"].update({"more_right": report["counted"]["more_right"] >= COUNTS["more_right"], "more_wrong": report["counted"]["more_wrong"] <= COUNTS["more_wrong"],
                            "others_taken": report["counted"]["others_taken"] <= COUNTS["others_taken"]})
    if len(plain) <= 2 * sum(late.values()):        # no line was sorted, or the server left half of them without an answer
        report["marks"] = dict.fromkeys(report["marks"], False)
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--lines", required=True, type=Path)
    parser.add_argument("--check", action="store_true", help="read the file, say what is wrong with it, and stop")
    parser.add_argument("--endpoint", default="http://127.0.0.1:18442/v1")
    parser.add_argument("--model", default="")
    parser.add_argument("--key", default="")
    parser.add_argument("--out", type=Path, default=Path("dive_pick.json"))
    args = parser.parse_args(argv)
    data = json.loads(args.lines.read_text(encoding="utf-8"))
    wrong = faults(data)
    lines = [row for scene in data["scenes"] for row in scene["lines"]]
    print("%d scenes, %d questions, %d other lines, %d faults" % (len(data["scenes"]), sum(r["question"] != "none" for r in lines),
                                                                 sum(r["question"] == "none" for r in lines), len(wrong)))
    print("\n".join(wrong))
    if args.check or wrong:
        return int(bool(wrong))
    if not is_loopback(args.endpoint) or not args.model:
        print("Give --model, and an --endpoint on this machine.")
        return 2
    practice = [json.loads(row)["text"] for row in (ROOT / "tests/data/prompts/practice.jsonl").read_text(encoding="utf-8").splitlines() if row.strip()]
    system = build_small_system_prompt({})
    ask = lambda line: dive_ask.ask(args.endpoint, args.model, line, args.key)  # noqa: E731
    first_word(args.endpoint, args.model, args.key, system, "Hello.")           # the first call loads the model
    ask("why is this grey")

    def next_chat(after_one: bool) -> float:
        first_word(args.endpoint, args.model, args.key, system, "Name one light.")
        if after_one:
            ask("why is this grey")
        return first_word(args.endpoint, args.model, args.key, system, "Name one camera.")
    report = run(data, ask, next_chat, practice)
    args.out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "lines"}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
