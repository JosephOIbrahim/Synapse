"""Knobs-off base runs of probe_loop, inside a timing window: the three scored runs
and the three holdout runs one slot needs to fill every gate of the mission.

    python -B base_runs.py --stop-at 2026-12-08T04:30Z --repo <tree> --out-dir <dir>
                           [--runs 3] [--holdout-runs 3] [--reps 8] [--holdout-tasks FILE]

Scored runs are probe_loop --score with wide gates (nothing is gated: these runs
set the gates). Holdout runs are probe_loop --holdout-score on the holdout tasks.
Both run against the seat server with SYNAPSE_END_TURN_ON_BUILD and
SYNAPSE_CUSTOM_MAX_TOKENS removed from the environment, at the mission's rep
count (8). The output folder must be outside every repo.

- --stop-at is required, in UTC. It refuses to start when the window is shorter
  than the estimate (SECONDS_PER_TASK per task, from the 2026-12-08 runs), unless
  --allow-partial. A run still going at --stop-at is killed, and no run starts
  with less than a minute left.
- It refuses to start while Houdini is running (any houdini*.exe or hython*.exe,
  plus houdini_guard's list), or when the process list cannot be read, and checks
  again before every run: the seat model shares the GPU with Houdini.
- At the end it prints, and writes to summary.json, the gate values the mission's
  fill rules give (propose_fill). It never writes the mission: a person does that.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import statistics
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import houdini_guard  # noqa: E402

PROBE = os.path.join(HERE, "probe_loop.py")
KNOBS = ("SYNAPSE_END_TURN_ON_BUILD", "SYNAPSE_CUSTOM_MAX_TOKENS")
WIDE = ["--max-failed-creates", "999", "--min-completed", "0", "--min-correct", "0", "--max-p90", "1e9",
        "--max-bad-parms", "999", "--max-rig-s", "1e9"]
PREFIXES = ("houdini", "hython")
EVOLVE_TASKS, HOLDOUT_TASKS = 14, 6
SECONDS_PER_TASK = 5.5  # 2026-12-08: 28 tasks in 123-160 s, the tree's start-up included
STARTUP_S = 30
FAILED_SCORE = 1e9


def default_holdout_tasks() -> str:
    """${SUBSTRATE_ROOT}/loop-holdout/synapse_seat_holdout.json, as loop.py reads it."""
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
    root = os.environ.get("SUBSTRATE_ROOT", os.path.dirname(repo_root))
    return os.path.join(root, "loop-holdout", "synapse_seat_holdout.json")


def parse_utc(text: str) -> dt.datetime:
    """An ISO time that says it is UTC (Z or +00:00). A time with no zone is refused:
    the window is set in UTC, and a local reading would be off by hours."""
    t = dt.datetime.fromisoformat(text.strip().replace("Z", "+00:00").replace("z", "+00:00"))
    if t.tzinfo is None or t.utcoffset() != dt.timedelta(0):
        raise argparse.ArgumentTypeError(f"--stop-at must be UTC (end it with Z): {text!r}")
    return t


def houdini_running(lister=None) -> str:
    """'' when clear; otherwise why not to start (running, or the list could not be read)."""
    try:
        names = (lister or houdini_guard._list_process_names)()
    except Exception as exc:  # noqa: BLE001 - an unreadable list is never clear
        return f"could not read the process list ({type(exc).__name__}: {exc})"
    known = {n.lower() for n in houdini_guard.DEFAULT_PROCESSES}
    hits = sorted({n for n in names if n.startswith(PREFIXES) or n in known})
    return f"Houdini is running: {', '.join(hits)}" if hits else ""


def probe_cmd(server: str, repo: str, out_dir: str, label: str, reps: int) -> list[str]:
    return [sys.executable, "-B", PROBE, server, label, "--out-dir", out_dir, "--alias", "--reps", str(reps),
            "--repo", repo, "--score", *WIDE]


def holdout_cmd(server: str, repo: str, out_dir: str, label: str, reps: int, tasks: str) -> list[str]:
    return [sys.executable, "-B", PROBE, server, label, "--out-dir", out_dir, "--alias", "--reps", str(reps),
            "--repo", repo, "--tasks", tasks, "--holdout-score"]


def estimate_s(runs: int, holdout_runs: int, reps: int) -> float:
    tasks = runs * EVOLVE_TASKS * reps + holdout_runs * HOLDOUT_TASKS * reps
    return tasks * SECONDS_PER_TASK + (runs + holdout_runs) * STARTUP_S


def read_line(log_text: str, prefix: str) -> dict | None:
    """The last `prefix` line of a probe log as {field: value}; 'correct=21/28' reads 21.
    A GATED= field is kept as text."""
    lines = [ln for ln in log_text.splitlines() if ln.startswith(prefix)]
    if not lines:
        return None
    out: dict = {}
    for k, v in re.findall(r"(\w+)=([^\s/]+)", lines[-1]):
        try:
            out[k] = float(v)
        except ValueError:
            out[k] = v
    return out


def _spread(xs):
    return max(xs) - min(xs)


def propose_fill(scored: list[dict], holdout: list[dict]) -> dict:
    """The mission's fill rules (synapse_fewer_rounds.json, _gate_values_note), from
    the base runs' LOOP_SCORE and HOLDOUT_SCORE lines. A rule, never a raw extreme:
    max-type gates take the highest plus one spread (at least +1 for counts);
    completed takes the lowest minus one spread (at least -1); correct takes the
    lowest minus one task; nothing goes below 0. min_delta is 3x the spread of
    charged_rounds (at least 1), and the mission stops (widen the task set) when
    that is more than a quarter of the base median. Holdout: charged_rounds may
    be worse by one spread (at least 1), like the no-worse gates; mean_s by 3x
    its spread, a lax wall-time check; the counts by their largest spread."""
    out: dict = {"problems": []}
    if len(scored) < 3:
        out["problems"].append(f"{len(scored)} scored base runs, the rules need 3")
    elif any(s.get("charged_rounds") in (None, FAILED_SCORE) or "GATED" in s for s in scored):
        out["problems"].append("a scored base run read the failure score or was gated: no fill from these runs")
    else:
        def col(k):
            return [s[k] for s in scored]

        def up(k, step):
            return max(col(k)) + max(_spread(col(k)), step)
        charged = col("charged_rounds")
        out["gates"] = {
            "GATE_FAILED_CREATES": int(up("failed_creates", 1)),
            "GATE_BAD_PARMS": int(up("bad_parms", 1)),
            "GATE_P90_S": round(up("p90_done_s", 0), 2),
            "GATE_RIG_S": round(up("rig_s", 0), 2),
            "GATE_COMPLETED": int(max(0, min(col("completed")) - max(_spread(col("completed")), 1))),
            "GATE_CORRECT": int(max(0, min(col("correct")) - 1)),
        }
        base = statistics.median(charged)
        min_delta = max(1.0, 3 * _spread(charged))
        out.update(min_delta=min_delta, base_median=base, keep_needs_at_most=base - min_delta,
                   stop=min_delta > 0.25 * base)
        if out["stop"]:
            out["problems"].append(f"min_delta {min_delta:g} is more than a quarter of the base median "
                                   f"{base:g}: stop and widen the task set")
    if len(holdout) < 3:
        out["problems"].append(f"{len(holdout)} holdout base runs, the slack rules need 3")
    elif any(h.get(k) in (None, FAILED_SCORE) for h in holdout for k in ("charged_rounds", "mean_s")):
        out["problems"].append("a holdout base run read the failure score: no slack from these runs")
    else:
        def hc(k):
            return [h[k] for h in holdout]
        out["holdout"] = {
            "HOLDOUT_SLACK_ROUNDS": int(max(1, _spread(hc("charged_rounds")))),
            "HOLDOUT_SLACK_S": round(3 * _spread(hc("mean_s")), 3),
            "HOLDOUT_SLACK_COUNT": int(max(1, max(_spread(hc(k)) for k in ("correct", "completed",
                                                                           "failed_creates")))),
        }
    return out


def summarize(out: str, runs: int, holdout_runs: int) -> dict:
    def line(name, prefix):
        path = os.path.join(out, f"{name}.log")
        if not os.path.isfile(path):
            return None
        with open(path, encoding="utf-8", errors="replace") as f:
            return read_line(f.read(), prefix)
    scored = [s for s in (line(f"run{i}", "LOOP_SCORE") for i in range(1, runs + 1)) if s]
    holdout = [h for h in (line(f"holdout{i}", "HOLDOUT_SCORE") for i in range(1, holdout_runs + 1)) if h]
    summary = {"scored": scored, "holdout": holdout, "proposed": propose_fill(scored, holdout)}
    with open(os.path.join(out, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1)
    return summary


def main(argv=None, lister=None, now=None, popen=subprocess.Popen) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stop-at", required=True, type=parse_utc, help="UTC, e.g. 2026-12-08T04:30Z")
    ap.add_argument("--repo", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--server", default="http://127.0.0.1:18442")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--holdout-runs", type=int, default=3)
    ap.add_argument("--reps", type=int, default=8)
    ap.add_argument("--holdout-tasks", default=None, help="default: ${SUBSTRATE_ROOT}/loop-holdout/...")
    ap.add_argument("--allow-partial", action="store_true",
                    help="start even when the window is shorter than the estimate")
    a = ap.parse_args(argv)
    now = now or (lambda: dt.datetime.now(dt.timezone.utc))
    out = os.path.abspath(a.out_dir)
    repo = os.path.abspath(a.repo)
    if os.path.normcase(out).startswith(os.path.normcase(repo) + os.sep) or os.path.normcase(out) == os.path.normcase(repo):
        print(f"refused: --out-dir {out} is inside the repo", flush=True)
        return 2
    tasks = a.holdout_tasks or default_holdout_tasks()
    if a.holdout_runs and not os.path.isfile(tasks):
        print(f"refused: holdout tasks {tasks} not found", flush=True)
        return 5
    est = estimate_s(a.runs, a.holdout_runs, a.reps)
    window = (a.stop_at - now()).total_seconds()
    print(f"estimate: {est / 60:.0f} min for {a.runs} scored + {a.holdout_runs} holdout runs at {a.reps} reps; "
          f"window {window / 60:.0f} min", flush=True)
    if window < est and not a.allow_partial:
        print("refused: the window is shorter than the estimate (--allow-partial to start anyway)", flush=True)
        return 6
    env = {k: v for k, v in os.environ.items() if k not in KNOBS}
    os.makedirs(out, exist_ok=True)
    plan = ([(f"run{i}", probe_cmd(a.server, repo, out, f"base{i}", a.reps)) for i in range(1, a.runs + 1)]
            + [(f"holdout{i}", holdout_cmd(a.server, repo, out, f"hbase{i}", a.reps, tasks))
               for i in range(1, a.holdout_runs + 1)])
    for n, (name, cmd) in enumerate(plan):
        why = houdini_running(lister)
        if why:
            print(f"{name}: refused - {why}", flush=True)
            return 3
        left = (a.stop_at - now()).total_seconds()
        if left < 60:
            print(f"{name}: not started, {left:.0f}s to --stop-at", flush=True)
            if n == 0:
                return 4
            break
        t0 = time.time()
        with open(os.path.join(out, f"{name}.log"), "w", encoding="utf-8") as log:
            p = popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=env)
            try:
                p.wait(timeout=max(1.0, left))
                print(f"{name}: exit {p.returncode} in {time.time() - t0:.0f}s", flush=True)
            except subprocess.TimeoutExpired:
                p.kill()  # the probe this script started, nothing else
                p.wait(timeout=30)
                print(f"{name}: killed at --stop-at after {time.time() - t0:.0f}s", flush=True)
                break
    print(json.dumps(summarize(out, a.runs, a.holdout_runs)["proposed"], indent=1), flush=True)
    print("done", now().strftime("%H:%M:%SZ"), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
