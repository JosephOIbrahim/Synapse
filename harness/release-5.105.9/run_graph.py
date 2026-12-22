"""Run the 5.105.9 work graph: only ready jobs run, and results decide what is next.

    python harness/release-5.105.9/run_graph.py --plan
    python harness/release-5.105.9/run_graph.py --where cloud --out RESULTS.json
    python harness/release-5.105.9/run_graph.py --where pc --out RESULTS.json

Each job names an expert role, where it runs, and a check: a command that exits 0
only when the job is really done. A job is ready when every job it needs passed on
this same commit. A failed core job stops the release. A failed optional job drops
out together with the jobs that need it, and the core carries on. Take a dropped
job's commits out of the branch before the whole suite runs. A job at place
"owner" is never run here: it waits for the owner's own words.

Results name the commit they belong to. A different commit starts from nothing,
so run the cloud jobs again on the PC's commit before the PC jobs. Exit 0: every
core job for that place passed. 1: a core job failed. 3: core jobs still wait.
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
GROUPS = ("core", "optional")
PLACES = ("cloud", "pc", "owner")
PASSED, FAILED, DROPPED, WAITING = "passed", "failed", "dropped", "waiting"


class GraphError(ValueError):
    pass


def load(path=HERE / "graph.json"):
    jobs = json.loads(Path(path).read_text(encoding="utf-8"))["nodes"]
    return validate(jobs)


def validate(jobs):
    """Jobs in an order that respects every edge, or a GraphError naming the fault."""
    by_id = {}
    for job in jobs:
        if job["id"] in by_id:
            raise GraphError("two jobs named " + job["id"])
        if job["group"] not in GROUPS or job["place"] not in PLACES:
            raise GraphError(job["id"] + ": unknown group or place")
        if job["place"] != "owner" and not job.get("check"):
            raise GraphError(job["id"] + ": a job without a check cannot fail")
        by_id[job["id"]] = job
    for job in jobs:
        for need in job["needs"]:
            if need not in by_id:
                raise GraphError("%s needs unknown job %s" % (job["id"], need))
            if job["group"] == "core" and by_id[need]["group"] != "core":
                raise GraphError("core job %s must not wait for optional %s" % (job["id"], need))
    ordered, placed = [], set()
    while len(ordered) < len(jobs):
        ready = [j for j in jobs if j["id"] not in placed and placed.issuperset(j["needs"])]
        if not ready:
            raise GraphError("the graph has a cycle")
        ordered += ready
        placed.update(j["id"] for j in ready)
    return ordered


def states(jobs, results):
    """State of every job from recorded check results alone."""
    out = {}
    for job in jobs:
        needs = [out[n] for n in job["needs"]]
        if any(s in (FAILED, DROPPED) for s in needs):
            out[job["id"]] = DROPPED
        elif any(s != PASSED for s in needs):
            out[job["id"]] = WAITING
        else:
            record = results.get(job["id"])
            out[job["id"]] = WAITING if record is None else PASSED if record["exit"] == 0 else FAILED
    return out


def ready(jobs, results, where):
    now = states(jobs, results)
    return [j for j in jobs if j["place"] == where and now[j["id"]] == WAITING
            and all(now[n] == PASSED for n in j["needs"])]


def core_failed(jobs, results):
    now = states(jobs, results)
    return [j["id"] for j in jobs if j["group"] == "core" and now[j["id"]] == FAILED]


def run_check(job, env=None):
    """Run one check. An unset ${NAME} is a failure that says so, never a pass."""
    env = dict(os.environ if env is None else env)
    argv = []
    for part in shlex.split(job["check"]):
        while "${" in part:
            name = part.split("${", 1)[1].split("}", 1)[0]
            if not env.get(name):
                return {"exit": 2, "seconds": 0.0, "tail": "%s is not set" % name}
            part = part.replace("${%s}" % name, env[name])
        argv.append(part)
    if argv[0] == "python":
        argv[0] = sys.executable
    started = time.monotonic()
    try:
        done = subprocess.run(argv, cwd=REPO, env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=job.get("timeout", 1800))
        code, text = done.returncode, done.stderr + done.stdout
        if code == 0 and "pytest" in argv and " passed" not in done.stdout:
            code = 5                         # every test was skipped: nothing was checked
    except subprocess.TimeoutExpired:
        code, text = 124, "timed out"
    except OSError as exc:
        code, text = 127, str(exc)
    return {"exit": code, "seconds": round(time.monotonic() - started, 1), "tail": text[-600:]}


def commit():
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True)
    dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=REPO,
                           capture_output=True, text=True)
    if head.returncode or dirty.returncode or dirty.stdout.strip():
        raise GraphError("commit the tree first: a result belongs to one exact commit")
    return head.stdout.strip()


def run(jobs, where, results, save=lambda: None, checker=run_check):
    while not core_failed(jobs, results):
        batch = ready(jobs, results, where)
        if not batch:
            break
        job = min(batch, key=lambda j: j["group"] != "core")   # core before optional
        results[job["id"]] = checker(job)
        save()
    return results


def show(jobs, results):
    now = states(jobs, results)
    for job in jobs:
        print("%-8s %-8s %-5s %-22s %s  [%s]" % (now[job["id"]], job["group"], job["place"],
                                                job["id"], job["title"], job["role"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--plan", action="store_true", help="show the graph and run nothing")
    parser.add_argument("--where", choices=("cloud", "pc"))
    parser.add_argument("--out", type=Path, help="results file, outside the repository")
    args = parser.parse_args(argv)
    jobs = load()
    if args.plan or not args.where:
        show(jobs, {})
        return 0
    if args.out is None:
        parser.error("--out is needed to run checks")
    head, results = commit(), {}
    if args.out.is_file():
        saved = json.loads(args.out.read_text(encoding="utf-8"))
        if saved.get("commit") == head:
            results = saved["results"]
            for name in [n for n, r in results.items() if r["exit"]]:
                del results[name]            # try failures again, keep passes

    def save():
        args.out.write_text(json.dumps({"commit": head, "results": results}, indent=1),
                            encoding="utf-8")

    run(jobs, args.where, results, save)
    show(jobs, results)
    stopped = core_failed(jobs, results)
    if stopped:
        print("STOPPED: core job failed: " + ", ".join(stopped))
        return 1
    now = states(jobs, results)
    left = [j["id"] for j in jobs if j["group"] == "core" and j["place"] == args.where
            and now[j["id"]] != PASSED]
    if left:
        print("NOT DONE, still waiting: " + ", ".join(left))
    return 3 if left else 0


if __name__ == "__main__":
    raise SystemExit(main())
