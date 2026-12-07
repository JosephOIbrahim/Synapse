"""Summaries for probe_loop.py labels (and probe2 labels: the fields it reads are shared).

usage: python summ_loop.py <dir> <label> [<label> ...]
Per class: n, median and p90 task wall, mean rounds, failed creates, median time to a
wired network (first clean create; probe_loop rows only), and how turns ended.
"""
import collections
import json
import os
import statistics as st
import sys


def q(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))] if xs else None


def main():
    d = sys.argv[1]
    for lab in sys.argv[2:]:
        T = [json.loads(line) for line in open(os.path.join(d, "p2-%s-tasks.jsonl" % lab), encoding="utf-8")]
        print("==", lab, "tasks", len(T))
        by = collections.defaultdict(list)
        for t in T:
            by[t["cls"]].append(t)
        for c in ("one", "multi", "edit", "read"):
            ts = by.get(c) or []
            if not ts:
                continue
            w = [t["task_wall_s"] for t in ts]
            wired = [t["wired_s"] for t in ts if t.get("wired_s") is not None]
            ends = collections.Counter(t.get("ended_by", "?") for t in ts)
            print(f" {c:5} n={len(ts)} median={q(w, .5)} p90={q(w, .9)} "
                  f"rounds={st.mean(t['rounds'] for t in ts):.2f} failed={sum(t['failed_creates'] for t in ts)} "
                  f"wired_median={q(wired, .5)} ended={dict(ends)}")


if __name__ == "__main__":
    main()
