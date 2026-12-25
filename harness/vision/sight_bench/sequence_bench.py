"""Does the graphics card beat the processor on a run of frames, start to finish?

    python sequence_bench.py                                48 made-up frames at 3840x2160
    python sequence_bench.py --before D:/r/a.$F4.exr --after D:/r/b.$F4.exr --first 1 --last 48
    options: --job change|fireflies|both  --frames N  --size 3840x2160  --repeat 3  --out FILE

Run it with the worker's Python. Every run is a new process, so loading OpenCV and
starting CUDA are in the time. Each side may split the frames over processes and
threads as suits it best; the best of each is run again and those medians are compared.
The pass mark is in the 5.109 plan: the card has to be at least 1.5 times faster.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT), str(HERE)]

import cv2  # noqa: E402
import numpy as np  # noqa: E402

import scenes  # noqa: E402
from retina import sequence  # noqa: E402
from retina.backend_cuda import cuda_status  # noqa: E402

MARK = 1.5
# (processes, threads in each)
CPU = ((1, 4), (1, 8), (1, 16), (4, 2), (4, 4), (8, 2))
CARD = ((1, 2), (1, 4), (1, 8), (2, 4), (4, 2))

_RUN = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
from retina import change_cuda, sequence
change_cuda.MIN_PIXELS = 1       # the bench measures the card where SYNAPSE would not use it
from retina.firefly_scan import require_numpy
from retina.worker_entrypoint import _read_exr
asked = json.loads(sys.argv[2])
print(json.dumps(sequence.run(asked["job"], asked["patterns"], asked["first"], asked["last"],
      read=lambda p: _read_exr(require_numpy(), p), backend=asked["backend"], workers=asked["threads"])))
"""


def made_up(folder, size, frames, distinct=8):
    """Frames of a lump that slides, and the same with a change from the middle on.
    ``distinct`` pictures are drawn and the rest are links to them."""
    import OpenImageIO as oiio

    w, h = size
    for end, extra in (("before", 0.0), ("after", 0.03)):
        for i in range(distinct):
            late = max(0, i - distinct // 2 + 1)
            picture = scenes.noisy(scenes.scene(w, h, y=.35 + .02 * i + extra * late, r=.15), seed=2 * i + (extra > 0), level=.08)
            path = str(folder / f"{end}_{i}.exr")
            spec = oiio.ImageSpec(w, h, 3, "half")
            spec.attribute("compression", "zips")
            out = oiio.ImageOutput.create(path)
            if not (out and out.open(path, spec) and out.write_image(picture) and out.close()):
                raise SystemExit(f"could not write {path}: {oiio.geterror()}")
        for f in range(1, frames + 1):
            os.link(folder / f"{end}_{(f - 1) * distinct // frames}.exr", folder / f"{end}.{f:04d}.exr")
    return [str(folder / "before.$F4.exr"), str(folder / "after.$F4.exr")]


def whole_run(job, patterns, first, last, backend, processes, threads):
    """``(seconds, rows, where it ran, why not the card)`` for new processes that share the frames."""
    count = last - first + 1
    cuts = [first + count * i // processes for i in range(processes + 1)]
    started = time.perf_counter()
    running = [subprocess.Popen(
        [sys.executable, "-E", "-s", "-B", "-c", _RUN, str(ROOT), json.dumps({
            "job": job, "patterns": patterns, "first": a, "last": b - 1, "backend": backend, "threads": threads})],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for a, b in zip(cuts, cuts[1:]) if b > a]
    rows, on, why = [], set(), ""
    for process in running:
        out, err = process.communicate(timeout=3600)
        if process.returncode:
            raise SystemExit("a run failed:\n" + err[-2000:])
        got = json.loads(out.splitlines()[-1])
        rows += got["frames"]
        on.add(got["ran_on"])
        why = why or got["why_cpu"]
    return time.perf_counter() - started, rows, "both" if len(on) > 1 else on.pop(), why


def same(a, b) -> list:
    """Frames where the two sides answer differently. Shares may differ in the last digits."""
    def told(row):
        return row["status"], row.get("count"), [(r["kind"], [round(v, 2) for v in r["box"]]) for r in row.get("regions", ())]
    return [x["frame"] for x, y in zip(a, b) if told(x) != told(y)]


def best(name, job, patterns, first, last, backend, choices, repeat):
    tried, rows, problem = [], [], ""
    for processes, threads in choices:
        seconds, rows, on, why = whole_run(job, patterns, first, last, backend, processes, threads)
        tried.append({"processes": processes, "threads": threads, "seconds": round(seconds, 2), "ran_on": on})
        print(f"  {name:9} {processes} x {threads:<2} {seconds:8.2f} s  {on}  {why[:90] if backend == 'auto' else ''}", flush=True)
        if backend == "auto" and on != "gpu":
            tried[-1]["why_cpu"] = why
            problem = problem or why
    usable = [t for t in tried if t["ran_on"] == ("gpu" if backend == "auto" else "cpu")]
    if not usable:
        return {"tried": tried, "seconds": None, "why": problem}, rows
    top = min(usable, key=lambda t: t["seconds"])
    again = [whole_run(job, patterns, first, last, backend, top["processes"], top["threads"]) for _ in range(repeat)]
    return {"tried": tried, "best": top, "again": [round(a[0], 2) for a in again],
            "seconds": round(statistics.median(a[0] for a in again), 2)}, again[-1][1]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--job", choices=("change", "fireflies", "both"), default="both")
    parser.add_argument("--before")
    parser.add_argument("--after")
    parser.add_argument("--first", type=int, default=1)
    parser.add_argument("--last", type=int)
    parser.add_argument("--frames", type=int, default=48)
    parser.add_argument("--size", default="3840x2160")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--out", type=Path, default=HERE / "results" / "sequence_bench.json")
    parser.add_argument("--folder", help="where made-up frames go, deleted afterwards (default: the temp folder)")
    args = parser.parse_args()
    if bool(args.before) != bool(args.after):
        parser.error("--before and --after go together")
    last = args.last or args.first + args.frames - 1
    ok, why = cuda_status()
    scratch = Path(tempfile.mkdtemp(prefix="sequence-bench-", dir=args.folder))
    try:
        if args.before:
            patterns = [args.before, args.after]
        else:
            args.first, last = 1, args.frames
            print("drawing frames", flush=True)
            patterns = made_up(scratch, tuple(int(v) for v in args.size.split("x")), args.frames)
        for pattern in patterns:                 # so the first run does not pay for a cold disk
            for frame in range(args.first, last + 1):
                if not os.path.isfile(sequence.frame_path(pattern, frame)):
                    continue                     # reported as missing by the run itself
                with open(sequence.frame_path(pattern, frame), "rb") as fh:
                    while fh.read(1 << 24):
                        pass
        result = {"schema": "sequence-bench/1", "when": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "computer": platform.processor(), "threads": os.cpu_count(), "cv2": cv2.__version__, "numpy": np.__version__,
                  "frames": last - args.first + 1, "source": "real" if args.before else f"made up, {args.size}", "mark": MARK, "jobs": {}}
        if ok:
            result["card_mb_free"] = int(cv2.cuda.DeviceInfo().freeMemory()) // 2**20
        for job in ("change", "fireflies") if args.job == "both" else (args.job,):
            ends = patterns if job == "change" else patterns[1:]
            print(job, flush=True)
            cpu, cpu_rows = best("processor", job, ends, args.first, last, "cpu", CPU, args.repeat)
            row = {"cpu": cpu, "card": None, "judged": sum(r["status"] not in ("missing", "unread") for r in cpu_rows)}
            if ok:
                row["card"], card_rows = best("card", job, ends, args.first, last, "auto", CARD, args.repeat)
                row["different_answers"] = same(cpu_rows, card_rows)
            result["jobs"][job] = row
            if not row["card"]:
                says = f"processor {cpu['seconds']} s. No card was timed: {why}"
            elif row["card"]["seconds"] is None:
                says = f"processor {cpu['seconds']} s. The card did not do all of it: {row['card']['why']}"
            else:
                row["times_faster"] = round(cpu["seconds"] / row["card"]["seconds"], 2)
                row["passes"] = row["times_faster"] >= MARK and not row["different_answers"]
                says = (f"processor {cpu['seconds']} s, card {row['card']['seconds']} s: {row['times_faster']} times. "
                        f"{'PASS' if row['passes'] else 'The processor stays'} (mark {MARK})")
                if row["different_answers"]:
                    says += f" The answers differ on frames {row['different_answers']}."
            print(f"{job}: {says}", flush=True)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
