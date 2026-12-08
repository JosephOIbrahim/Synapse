"""Knobs-off base runs of probe_loop, inside a timing window.

    python -B base_runs.py --stop-at 2026-12-08T03:10Z --repo <tree> --out-dir <dir> [--runs 3]

Each run is probe_loop --score with wide gates (nothing is gated: these runs set
the gates), against the seat server, with SYNAPSE_END_TURN_ON_BUILD and
SYNAPSE_CUSTOM_MAX_TOKENS removed from the environment. The output folder must
be outside every repo.

- --stop-at is required, in UTC. A run still going at that time is killed, and
  no run starts with less than a minute left.
- It refuses to start while Houdini is running (any houdini*.exe or hython*.exe,
  plus houdini_guard's list), or when the process list cannot be read, and checks
  again before every run: the seat model shares the GPU with Houdini.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import houdini_guard  # noqa: E402

PROBE = os.path.join(HERE, "probe_loop.py")
KNOBS = ("SYNAPSE_END_TURN_ON_BUILD", "SYNAPSE_CUSTOM_MAX_TOKENS")
WIDE = ["--max-failed-creates", "999", "--min-completed", "0", "--min-correct", "0", "--max-p90", "1e9",
        "--max-rounds", "99999", "--max-bad-parms", "999", "--min-multi-set-pairs", "0", "--max-rig-s", "1e9"]
PREFIXES = ("houdini", "hython")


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


def main(argv=None, lister=None, now=None, popen=subprocess.Popen) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stop-at", required=True, type=parse_utc, help="UTC, e.g. 2026-12-08T03:10Z")
    ap.add_argument("--repo", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--server", default="http://127.0.0.1:18442")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--reps", type=int, default=2)
    a = ap.parse_args(argv)
    now = now or (lambda: dt.datetime.now(dt.timezone.utc))
    out = os.path.abspath(a.out_dir)
    repo = os.path.abspath(a.repo)
    if os.path.normcase(out).startswith(os.path.normcase(repo) + os.sep) or os.path.normcase(out) == os.path.normcase(repo):
        print(f"refused: --out-dir {out} is inside the repo", flush=True)
        return 2
    env = {k: v for k, v in os.environ.items() if k not in KNOBS}
    os.makedirs(out, exist_ok=True)
    for i in range(1, a.runs + 1):
        why = houdini_running(lister)
        if why:
            print(f"run{i}: refused - {why}", flush=True)
            return 3
        left = (a.stop_at - now()).total_seconds()
        if left < 60:
            print(f"run{i}: not started, {left:.0f}s to --stop-at", flush=True)
            return 4 if i == 1 else 0
        t0 = time.time()
        with open(os.path.join(out, f"run{i}.log"), "w", encoding="utf-8") as log:
            p = popen(probe_cmd(a.server, repo, out, f"base{i}", a.reps), stdout=log, stderr=subprocess.STDOUT,
                      env=env)
            try:
                p.wait(timeout=max(1.0, left))
                print(f"run{i}: exit {p.returncode} in {time.time() - t0:.0f}s", flush=True)
            except subprocess.TimeoutExpired:
                p.kill()  # the probe this script started, nothing else
                p.wait(timeout=30)
                print(f"run{i}: killed at --stop-at after {time.time() - t0:.0f}s", flush=True)
                return 0
    print("done", now().strftime("%H:%M:%SZ"), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
