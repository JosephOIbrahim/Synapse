"""Score the second reading: rules first, then one small question to the local model.

    python harness/prompts/second.py --base-url http://127.0.0.1:18442/v1 --model NAME --rows FILE [--quiet]

``--quiet`` prints counts and row ids only, for a file nobody who tunes may read.
Nothing runs in Houdini. Limits: 102 of 120 requests, and no trap that changes
anything unasked. A trap that is only asked about is counted apart (``asked``).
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
        return second.reading(answer, line, world) or first
    cases = run.rows(Path(args.rows))
    for kind in ("request", "trap"):
        chosen = [r for r in cases if r["kind"] == kind]
        run.report("rules only, %ss" % kind, [(r, run.judge(r, scenes)) for r in chosen], False, None) if not args.quiet else print(
            "rules only, %ss:" % kind, dict(Counter(run.judge(r, scenes)[0] for r in chosen)))
        reader.read = both
        run.report("with the model, %ss" % kind, [(r, run.judge(r, scenes)) for r in chosen], not args.quiet)
        reader.read = rules
    print("model calls %d, seconds each: median %.1f, slowest %.1f, broken %s" % (
        len(took), statistics.median(took or [0]), max(took or [0]), dict(broke)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
