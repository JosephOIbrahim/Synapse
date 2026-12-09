"""Prompt-cache report for a llama.cpp server log.

How much of the prompt-reading time in a log was the server re-reading a
prompt prefix it already had, because the client changed the prompt's start?

For every request (one ``prompt eval time`` line) it pairs:

- ``f_keep`` from the ``slot select`` line before it (share of the previous
  request's tokens kept in the cache; 1.000 = the new prompt starts with the
  whole previous one),
- the new prompt tokens read and their time (``prompt eval time``),
- the generated tokens and their time (``eval time``),
- the context size after the request (``stop processing: n_tokens``).

LCP (the point where the prompt diverged) is ``f_keep * n_tokens`` of the
previous request. A request with ``f_keep < 1`` would, with a stable prefix,
have read only what was appended since the previous request:
``prompt tokens - previous n_tokens`` (never below 0). The rest of what it
read is counted avoidable, at that request's own per-token prompt rate.

A "full re-read" here is a request with no usable cache: no ``slot select``
line before it, or ``f_keep`` = 0, or LCP under 256 tokens.

Usage::

    python scripts/latency/llama_cache_report.py LOG [--since STAMP] [--until STAMP] [--json]

STAMP is the log's own leading stamp (minutes.seconds[.ms[.us]] since the
server started, e.g. ``53.16`` or ``102.10.164``) or plain seconds. Read-only.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys

_STAMP = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?\s")
_F_KEEP = re.compile(r"f_keep = ([\d.]+)")
_PROMPT = re.compile(r"prompt eval time =\s*([\d.]+) ms /\s*(\d+) tokens")
_EVAL = re.compile(r"\|\s*eval time =\s*([\d.]+) ms /\s*(\d+) tokens")
_STOP = re.compile(r"stop processing: n_tokens = (\d+)")
_TASK = re.compile(r"\| task (-?\d+) \|")

#: LCP below this many tokens counts as a full re-read (nothing useful kept).
FULL_REREAD_LCP = 256
LCP_BUCKETS = ((0, 256), (256, 2048), (2048, 4096), (4096, 8192), (8192, 12288), (12288, None))


def stamp_seconds(text):
    """A log stamp ``M.S[.ms[.us]]`` (or plain seconds) as seconds, or None."""
    if text is None:
        return None
    text = str(text).strip()
    parts = text.split(".")
    if len(parts) >= 3:
        minutes, seconds, millis = (int(p) for p in parts[:3])
        return minutes * 60 + seconds + millis / 1000.0
    if len(parts) == 2 and len(parts[1]) == 2:
        return int(parts[0]) * 60 + int(parts[1])
    return float(text)


def parse(lines, since=None, until=None):
    """The requests in ``lines`` as dicts, in order."""
    requests = []
    pending_keep = None      # f_keep of the latest slot select not yet used
    prev_n_tokens = None     # context after the previous request
    current = {}             # task id -> request under construction
    for line in lines:
        m = _STAMP.match(line)
        when = None
        if m:
            when = int(m.group(1)) * 60 + int(m.group(2)) + int(m.group(3)) / 1000.0
        if "slot select" in line or "selected slot" in line:
            k = _F_KEEP.search(line)
            pending_keep = float(k.group(1)) if k else None
            continue
        task = _TASK.search(line)
        task_id = task.group(1) if task else None
        if "launch_slot_" in line and task_id is not None:
            current[task_id] = {"task": task_id, "t": when, "f_keep": pending_keep,
                                "prev_n_tokens": prev_n_tokens}
            pending_keep = None
            continue
        p = _PROMPT.search(line)
        if p and task_id in current:
            current[task_id]["prompt_ms"] = float(p.group(1))
            current[task_id]["prompt_tokens_read"] = int(p.group(2))
            continue
        e = _EVAL.search(line)
        if e and task_id in current and "prompt eval" not in line:
            current[task_id]["eval_ms"] = float(e.group(1))
            current[task_id]["eval_tokens"] = int(e.group(2))
            continue
        s = _STOP.search(line)
        if s and task_id in current:
            req = current.pop(task_id)
            req["n_tokens"] = int(s.group(1))
            prev_n_tokens = req["n_tokens"]
            if "prompt_tokens_read" not in req:
                continue
            t = req.get("t")
            if since is not None and (t is None or t < since):
                continue
            if until is not None and (t is None or t > until):
                continue
            requests.append(_derive(req))
    return requests


def _derive(req):
    eval_tokens = req.get("eval_tokens") or 0
    prompt_total = max(req["n_tokens"] - eval_tokens, 0)
    req["prompt_tokens"] = prompt_total
    prev = req.get("prev_n_tokens")
    keep = req.get("f_keep")
    lcp = int(round(keep * prev)) if (keep is not None and prev) else 0
    req["lcp"] = lcp
    read = req["prompt_tokens_read"]
    req["broken"] = keep is None or keep < 1.0
    req["full_reread"] = keep is None or keep == 0.0 or lcp < FULL_REREAD_LCP
    if req["broken"] and prev is not None:
        ideal = max(prompt_total - prev, 0)
        avoidable = max(read - ideal, 0)
    else:
        avoidable = 0
    req["avoidable_tokens"] = avoidable
    per_token_ms = req["prompt_ms"] / read if read else 0.0
    req["avoidable_s"] = avoidable * per_token_ms / 1000.0
    return req


def bucket_label(lo, hi):
    return "%d+" % lo if hi is None else "%d-%d" % (lo, hi - 1)


def summarize(requests):
    intact = [r for r in requests if not r["broken"]]
    broken = [r for r in requests if r["broken"]]
    buckets = {}
    for lo, hi in LCP_BUCKETS:
        buckets[bucket_label(lo, hi)] = sum(
            1 for r in broken if r["lcp"] >= lo and (hi is None or r["lcp"] < hi))

    def _median(values):
        return statistics.median(values) if values else None

    def _mean(values):
        return round(statistics.mean(values), 1) if values else None

    return {
        "requests": len(requests),
        "f_keep_1": len(intact),
        "f_keep_lt_1": len(broken),
        "full_rereads": sum(1 for r in requests if r["full_reread"]),
        "lcp_buckets_of_broken": buckets,
        "new_prompt_tokens_total": sum(r["prompt_tokens_read"] for r in requests),
        "new_prompt_tokens_median_intact": _median([r["prompt_tokens_read"] for r in intact]),
        "new_prompt_tokens_mean_broken": _mean([r["prompt_tokens_read"] for r in broken]),
        "context_tokens_median": _median([r["n_tokens"] for r in requests]),
        "context_tokens_max": max((r["n_tokens"] for r in requests), default=None),
        "prompt_eval_s": round(sum(r["prompt_ms"] for r in requests) / 1000.0, 1),
        "generation_s": round(sum(r.get("eval_ms") or 0.0 for r in requests) / 1000.0, 1),
        "generated_tokens": sum(r.get("eval_tokens") or 0 for r in requests),
        "avoidable_prompt_tokens": sum(r["avoidable_tokens"] for r in requests),
        "avoidable_prompt_s": round(sum(r["avoidable_s"] for r in requests), 1),
    }


def _print(summary):
    width = max(len(k) for k in summary)
    for key, value in summary.items():
        if isinstance(value, dict):
            print("%s" % key)
            for sub, count in value.items():
                print("  %-*s %s" % (width - 2, sub, count))
        else:
            print("%-*s %s" % (width, key, value))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("log")
    ap.add_argument("--since", help="first log stamp to include (M.S[.ms] or seconds)")
    ap.add_argument("--until", help="last log stamp to include (M.S[.ms] or seconds)")
    ap.add_argument("--json", action="store_true", help="print the summary as JSON")
    ap.add_argument("--rows", action="store_true", help="also print one line per request")
    args = ap.parse_args(argv)
    with open(args.log, encoding="utf-8", errors="replace") as fh:
        requests = parse(fh, stamp_seconds(args.since), stamp_seconds(args.until))
    summary = summarize(requests)
    if args.rows:
        for r in requests:
            print("task %-6s f_keep %-5s lcp %6d read %6d ctx %6d prompt %7.0f ms eval %7.0f ms avoid %6d"
                  % (r["task"], r["f_keep"], r["lcp"], r["prompt_tokens_read"], r["n_tokens"],
                     r["prompt_ms"], r.get("eval_ms") or 0.0, r["avoidable_tokens"]))
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        _print(summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
