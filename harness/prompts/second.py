"""Score the second reading: rules first, then one small question to the local model.

    python harness/prompts/second.py --base-url http://127.0.0.1:18442/v1 --model NAME --rows FILE [--quiet]

``--quiet`` prints counts and row ids only, for a file nobody who tunes may read.
Nothing runs in Houdini. Limits, set on Dec 23, 2026 before any model run, all needed:
at least 85 of 120 requests right and 12 more than the rules alone; no trap acted on and
at most 3 of 60 asked about; at most 6 requests given the wrong job; no broken answer;
a median call of at most 2.5 seconds and none over 6. 102 of 120 stays the goal for typed
requests as a whole, and a run below it is reported as below it.
"""
import argparse
import json
import statistics
import sys
import time
import urllib.request
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run  # noqa: E402

from synapse.prompts import reader, second  # noqa: E402


def ask(base_url, model, line):
    system, said, schema = second.request(line)
    body = {"model": model, "max_tokens": 200, "temperature": 0, "stream": False, "cache_prompt": True,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": said}],
            "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {"type": "json_schema", "json_schema": {"name": "job", "strict": True, "schema": schema}}}
    call = urllib.request.Request(base_url.rstrip("/") + "/chat/completions", json.dumps(body).encode(),
                                  {"Content-Type": "application/json"})
    with urllib.request.urlopen(call, timeout=60) as reply:  # noqa: S310 -- loopback only, checked in main
        return json.loads(json.load(reply)["choices"][0]["message"]["content"])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--rows", required=True)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()
    if not args.base_url.startswith(("http://127.0.0.1", "http://localhost")):
        parser.error("this machine only")
    scenes, took, broke = run.common.load_scenes(), [], Counter()
    rules = reader.read

    def both(line, world):
        first = rules(line, world)
        if not second.worth(first, line):
            return first
        began = time.time()
        try:
            answer = ask(args.base_url, args.model, line)
        except Exception as exc:  # noqa: BLE001 -- counted: a broken answer leaves the first reading
            broke[type(exc).__name__] += 1
            return first
        took.append(time.time() - began)
        return second.reading(answer, line, world, first) or first
    cases = run.rows(Path(args.rows))
    after = {}
    before = {}
    for kind in ("request", "trap"):
        chosen = [r for r in cases if r["kind"] == kind]
        run.report("rules only, %ss" % kind, [(r, run.judge(r, scenes)) for r in chosen], False, None) if not args.quiet else print(
            "rules only, %ss:" % kind, dict(Counter(run.judge(r, scenes)[0] for r in chosen)))
        before[kind] = Counter(run.judge(r, scenes)[0] for r in chosen)
        reader.read = both
        after[kind] = run.report("with the model, %ss" % kind, [(r, run.judge(r, scenes)) for r in chosen], not args.quiet)
        reader.read = rules
    print("model calls %d, seconds each: median %.1f, slowest %.1f, broken %s" % (
        len(took), statistics.median(took or [0]), max(took or [0]), dict(broke)))
    good = [c["request"]["right"] + c["request"]["right, asks first"] for c in (before, after)]
    checks = {"requests right": good[1] >= 85 and good[1] >= good[0] + 12, "traps acted on": not after["trap"]["unasked"],
              "traps asked about": after["trap"]["asked"] <= 3, "wrong job": after["request"]["wrong action"] <= 6,
              "broken answers": not broke, "speed": bool(took) and statistics.median(took) <= 2.5 and max(took) <= 6}
    print("right: %d with rules alone, %d with the model" % tuple(good))
    print("PASS" if all(checks.values()) else "FAIL: " + ", ".join(k for k, ok in checks.items() if not ok))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
