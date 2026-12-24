"""Replay the smart cache's forecast against measured per-frame cache times.

Input: a CSV with frame and seconds columns (``cache_job_seconds`` or ``seconds``) and file
bytes (``file_bytes`` or ``bytes``). A ``step`` column splits it into runs; with ``points``,
runs are ordered by it and each run is also forecast with the next smaller run as its
previous version (an artist changing the grain size).

    python scripts/smart_cache_replay.py per_frame.csv

Prints, after 3, 10%, 25% and 50% of the frames, the low and high ends as errors against
the real totals and whether the real totals fell inside. Runs nothing in Houdini.
"""
import csv
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
from synapse.sims import smart_cache as S  # noqa: E402


def _col(row, *names):
    for n in names:
        if n in row and row[n] != "":
            return row[n]
    raise KeyError(names[0])


def load(path):
    runs = {}
    with open(path, newline="") as fh:
        for r in csv.DictReader(fh):
            runs.setdefault(r.get("step", "run"), []).append(r)
    out = []
    for step, rows in runs.items():
        rows.sort(key=lambda r: int(r["frame"]))
        m = [{"frame": int(r["frame"]), "startup": i == 0,
              "seconds": float(_col(r, "cache_job_seconds", "seconds")),
              "bytes": int(float(_col(r, "file_bytes", "bytes")))} for i, r in enumerate(rows)]
        out.append((int(rows[0].get("points") or 0), step, m))
    return sorted(out)


def _err(v, real):
    return "   -  " if v is None else f"{v / real - 1:+6.0%}"


def replay(m, previous=None):
    frames = [x["frame"] for x in m]
    t_real, b_real = sum(x["seconds"] for x in m), sum(x["bytes"] for x in m)
    n = len(m)
    cells = []
    for k in sorted({3, max(3, n // 10), max(3, n // 4), max(3, n // 2)}):
        fc = S.forecast(m[:k], frames, previous)
        inside = (fc["time_low"] <= t_real <= (fc["time_high"] or float("inf"))
                  and fc["disk_low"] <= b_real <= (fc["disk_high"] or float("inf")))
        cells.append(f"{k:>3}f time {_err(fc['time_low'], t_real)}/{_err(fc['time_high'], t_real)}"
                     f" disk {_err(fc['disk_low'], b_real)}/{_err(fc['disk_high'], b_real)}"
                     f" {'inside' if inside else 'MISS'}")
    return cells


def main(path):
    runs = load(path)
    print("No earlier cache (low/high error against the real total):")
    for pts, step, m in runs:
        print(f"  {step:>8} {pts:>9}  " + " | ".join(replay(m)))
    if len(runs) > 1 and all(p for p, _s, _m in runs):
        print("Previous version = the next smaller run:")
        for (_pp, ps, pm), (_p, step, m) in zip(runs, runs[1:]):
            print(f"  {ps:>8} -> {step:<8} " + " | ".join(replay(m, pm)))


if __name__ == "__main__":
    main(sys.argv[1])
