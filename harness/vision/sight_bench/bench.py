"""Time sight's picture comparison and picture checks on the CPU and the graphics card, part by part.

    python bench.py [--frames DIR] [--out FILE] [--repeat N] [--accuracy N]

Run it with the worker's Python (OpenCV, NumPy, OpenImageIO). It works without CUDA and
then leaves the card's columns empty. README.md says how to read the table.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT), str(HERE)]

import cv2  # noqa: E402
import numpy as np  # noqa: E402

import scenes  # noqa: E402
from retina import change_cuda, change_scan, picture_checks, picture_cuda  # noqa: E402
from retina.backend_cuda import cuda_status  # noqa: E402
from retina.frame_reader import read_frame  # noqa: E402

SIZES = ((960, 540), (1920, 1080), (2560, 1440), (3840, 2160), (7680, 4320))

# One whole worker run in a new process, split where it matters. ``first`` holds what
# starting CUDA costs, which a warm loop hides.
_COLD = r"""
import json, sys, time
t0 = time.perf_counter()
sys.path.insert(0, sys.argv[1])
import cv2, numpy as np, OpenImageIO
from retina import change_scan, change_cuda
from retina.frame_reader import read_frame
change_cuda.MIN_PIXELS = 1
t1 = time.perf_counter()
a, b = read_frame(sys.argv[2])[0], read_frame(sys.argv[3])[0]
t2 = time.perf_counter()
r = change_scan.compare([a], [b], mode="render", backend=sys.argv[4])
t3 = time.perf_counter()
print(json.dumps({"load": 1000*(t1-t0), "read": 1000*(t2-t1), "first": 1000*(t3-t2), "ran_on": r["ran_on"], "why_cpu": r["why_cpu"]}))
"""


# The same for the checks on one picture.
_COLD_CHECK = r"""
import json, sys, time
t0 = time.perf_counter()
sys.path.insert(0, sys.argv[1])
import cv2, numpy as np, OpenImageIO
from retina import picture_checks, picture_cuda
from retina.frame_reader import read_frame
picture_cuda.MIN_PIXELS = 1
t1 = time.perf_counter()
a = read_frame(sys.argv[3])[0]
t2 = time.perf_counter()
r = picture_checks.look(a, mode="render", backend=sys.argv[4])
t3 = time.perf_counter()
print(json.dumps({"load": 1000*(t1-t0), "read": 1000*(t2-t1), "first": 1000*(t3-t2), "ran_on": r["ran_on"], "why_cpu": r["why_cpu"]}))
"""


def ms(fn, repeat):
    times = []
    for _ in range(repeat):
        started = time.perf_counter()
        fn()
        times.append((time.perf_counter() - started) * 1000)
    return round(statistics.median(times), 1)


def cold(before, after, backend, repeat, code=_COLD):
    rows = []
    for _ in range(repeat):
        started = time.perf_counter()
        done = subprocess.run([sys.executable, "-E", "-s", "-B", "-c", code, str(ROOT), before, after, backend],
                              capture_output=True, text=True, timeout=300)
        whole = (time.perf_counter() - started) * 1000
        if done.returncode:
            raise SystemExit("a timing run failed:\n" + done.stderr[-2000:])
        row = json.loads(done.stdout.splitlines()[-1])
        # Process start and exit: everything not timed inside.
        row["process"] = whole - row["load"] - row["read"] - row["first"]
        row["total"] = whole
        rows.append(row)
    out = {k: round(statistics.median(r[k] for r in rows), 1) for k in ("process", "load", "read", "first", "total")}
    return {**out, "ran_on": rows[-1]["ran_on"], "why_cpu": rows[-1]["why_cpu"]}


def upload(before, after):
    gpu_mat = getattr(cv2.cuda, "GpuMat", None) or cv2.cuda_GpuMat
    for picture in (before, after):
        gpu_mat().upload(picture)


def measure(name, before_path, after_path, gpu, repeat):
    before, after = read_frame(before_path)[0], read_frame(after_path)[0]
    if before.shape != after.shape:
        raise SystemExit(f"{before_path} and {after_path} are not the same size")
    h, w = before.shape[:2]
    row = {"name": name, "width": w, "height": h, "pixels": w * h}
    # The part that can move to the card, on sizes both paths accept.
    cell = max(1, round(max(h, w) / change_scan.WORK_LONG_SIDE))
    step = cell * change_scan.BLOCK
    a, b = (np.ascontiguousarray(np.clip(p[: h // step * step, : w // step * step], 0, change_scan.LARGEST))
            for p in (before, after))
    row["cpu"] = {**cold(before_path, after_path, "cpu", repeat),
                  "pixel_step": ms(lambda: change_scan.pixel_step(np, cv2, a, b, cell), repeat + 2),
                  "warm_compare": ms(lambda: change_scan.compare([before], [after], mode="render", backend="cpu"),
                                     repeat + 2)}
    row["gpu"] = None
    if gpu:
        try:
            change_cuda.pixel_step_cuda(np, cv2, a, b, cell)        # warm up
            row["gpu"] = {**cold(before_path, after_path, "auto", repeat),
                          "upload": ms(lambda: upload(a, b), repeat + 2),
                          "pixel_step": ms(lambda: change_cuda.pixel_step_cuda(np, cv2, a, b, cell), repeat + 2),
                          "warm_compare": ms(lambda: change_scan.compare([before], [after], mode="render"), repeat + 2)}
        except Exception as exc:  # noqa: BLE001 - the CPU numbers still count
            row["gpu_error"] = f"{type(exc).__name__}: {exc}"
    return row


def measure_check(name, path, gpu, repeat):
    """The picture checks, in the same columns; ``warm_compare`` is the whole check, warm."""
    picture = read_frame(path)[0]
    h, w = picture.shape[:2]
    row = {"name": name, "width": w, "height": h, "pixels": w * h, "gpu": None}
    warm = lambda backend: ms(lambda: picture_checks.look(picture, mode="render", backend=backend), repeat + 2)  # noqa: E731
    row["cpu"] = {**cold("", path, "cpu", repeat, _COLD_CHECK), "warm_compare": warm("cpu")}
    if gpu:
        got = picture_checks.look(picture, mode="render")                  # warm up
        if got["ran_on"] != "gpu":
            return {**row, "gpu_error": got["why_cpu"]}
        same = [c["answer"] for c in got["checks"]] == [
            c["answer"] for c in picture_checks.look(picture, mode="render", backend="cpu")["checks"]]
        row["gpu"] = {**cold("", path, "auto", repeat, _COLD_CHECK), "warm_compare": warm("auto"), "same_answers": same}
    return row


def crossover(rows, key):
    """Pixels where the card's ``key`` time drops under the CPU's, on a straight line
    between the sizes measured; None when it never does, 0 when it always does."""
    both = sorted((r["pixels"], r["cpu"][key] - r["gpu"][key]) for r in rows
                  if r["gpu"] and r["gpu"]["ran_on"] == "gpu")
    if not both:
        return None
    if both[0][1] > 0:
        return 0
    for (p0, d0), (p1, d1) in zip(both, both[1:]):
        if d1 > 0:
            return round(p0 + (p1 - p0) * (-d0) / (d1 - d0))
    return None


def write_exr(path, picture):
    import OpenImageIO as oiio

    h, w = picture.shape[:2]
    out = oiio.ImageOutput.create(str(path))
    if out is None or not out.open(str(path), oiio.ImageSpec(w, h, 3, "half")) or not out.write_image(picture):
        raise SystemExit(f"could not write {path}")
    out.close()


def generated(folder):
    for w, h in SIZES:
        before, after = folder / f"before_{w}.exr", folder / f"after_{w}.exr"
        write_exr(before, scenes.noisy(scenes.scene(w, h), 1))
        write_exr(after, scenes.noisy(scenes.scene(w, h, x=0.6), 2))
        yield f"{w}x{h}", str(before), str(after)


def from_folder(folder):
    """Neighbouring .exr files of the same size, one pair per size."""
    seen = {}
    for path in sorted(Path(folder).glob("*.exr")):
        shape = read_frame(str(path))[0].shape
        if shape in seen and isinstance(seen[shape], Path):
            pair, seen[shape] = seen[shape], True
            yield f"{shape[1]}x{shape[0]}", str(pair), str(path)
        else:
            seen.setdefault(shape, path)
    if True not in [v is True for v in seen.values()]:
        raise SystemExit(f"{folder} has no two .exr files of the same size")


LOOKS = {
    "viewport": (lambda p, k: [scenes.viewport(p, 2 * k), scenes.viewport(p, 2 * k + 1)], "viewport"),
    "monte carlo": (lambda p, k: [scenes.noisy(p, k)], "render"),
    "strong monte carlo": (lambda p, k: [scenes.noisy(p, k, 0.5, 1e-4)], "render"),
    "denoised": (lambda p, k: [scenes.denoised(p, k)], "render"),
    "strong denoised": (lambda p, k: [scenes.denoised(p, k, 0.4)], "render"),
}


def accuracy(count):
    """Known changes, found or not and called what; and noise-only pairs, on seeds the
    thresholds were not tuned on."""
    bases = [scenes.scene(**c) for c in ({}, {"floor": 0}, {"checker": False, "crate": False}, {"power": 0.1})]
    out = {}
    for look, (make, mode) in LOOKS.items():
        noise = Counter(change_scan.compare(make(bases[i % 4], 50_000 + 2 * i), make(bases[i % 4], 50_001 + 2 * i),
                                            mode=mode, backend="cpu")["status"] for i in range(count))
        missed, wrong = [], []
        for name in scenes.CHANGES:
            before, after, kinds = scenes.pair(name)
            for seed in (60_000, 60_010, 60_020):
                got = change_scan.compare(make(before, seed), make(after, seed + 1), mode=mode, backend="cpu")
                if got["status"] != "changed":
                    missed.append(f"{name}: {got['status']}")
                elif got["regions"][0]["kind"] not in kinds:
                    wrong.append(f"{name}: {got['regions'][0]['kind']}")
        out[look] = {"noise_pairs": count, "noise_answers": dict(noise), "changes": 3 * len(scenes.CHANGES),
                     "missed": dict(Counter(missed)), "wrong_kind": dict(Counter(wrong))}
    return out


def table(rows):
    names = ("process", "load", "read", "first", "total", "upload", "pixel_step", "warm_compare")
    lines = ["%-12s %-4s" % ("ms", "") + "".join("%13s" % n for n in names)]
    for row in rows:
        for where in ("cpu", "gpu"):
            got = row[where]
            cells = "".join("%13s" % (got.get(n, "-") if got else "-") for n in names)
            lines.append("%-12s %-4s%s%s" % (row["name"], where, cells, "" if got else "  " + row.get("gpu_error", "")))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--frames", help="folder of real .exr renders; neighbours of one size are paired")
    parser.add_argument("--out", help="where to write the JSON (default: beside this file, results/)")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--accuracy", type=int, default=0, metavar="N",
                        help="also check known changes and N noise-only pairs of each kind")
    args = parser.parse_args(argv)
    gpu, why = cuda_status()
    # The bench has to see both sides of the line it is there to place.
    line, change_cuda.MIN_PIXELS = change_cuda.MIN_PIXELS, 1
    check_line, picture_cuda.MIN_PIXELS = picture_cuda.MIN_PIXELS, 1
    with tempfile.TemporaryDirectory(prefix="sight-bench-") as scratch:
        pairs = list(from_folder(args.frames) if args.frames else generated(Path(scratch)))
        rows = [measure(name, a, b, gpu, max(1, args.repeat)) for name, a, b in pairs]
        checks = [measure_check(name, b, gpu, max(1, args.repeat)) for name, _, b in pairs]
    result = {
        "schema": "sight-bench/2", "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "opencv": cv2.__version__, "numpy": np.__version__, "python": platform.python_version(),
        "platform": platform.platform(terse=True), "processors": os.cpu_count(), "gpu": gpu, "gpu_note": why,
        "pictures": "real" if args.frames else "generated", "line_in_use": line, "rows": rows,
        "checks": checks, "checks_line_in_use": check_line,
        "crossover_total": crossover(rows, "total"), "crossover_warm": crossover(rows, "warm_compare"),
        "checks_crossover_total": crossover(checks, "total"), "checks_crossover_warm": crossover(checks, "warm_compare")}
    for title, got, prefix, limit in (("Comparing two pictures", rows, "", line),
                                      ("Checking one picture", checks, "checks_", check_line)):
        print(f"\n{title}\n{table(got)}")
        if not gpu:
            continue
        for key, label in (("crossover_total", "a whole worker run"), ("crossover_warm", "a worker that stays open")):
            at = result[prefix + key]
            print(f"The card is faster for {label} " + (
                "at no size measured." if at is None else "at every size measured." if at == 0
                else f"from about {at:,} pixels."))
        print(f"The line in use is {limit:,} pixels.")
        if any(r["gpu"] and r["gpu"].get("same_answers") is False for r in got):
            print("WARNING: the card and the CPU gave different answers. Do not move the line.")
    if not gpu:
        print(f"No card was timed: {why}")
    if args.accuracy:
        result["accuracy"] = accuracy(args.accuracy)
        for look, got in result["accuracy"].items():
            print(f"{look}: {got['noise_answers']} of {got['noise_pairs']} noise-only pairs; of {got['changes']} "
                  f"changes, missed {got['missed'] or 'none'}, wrong kind {got['wrong_kind'] or 'none'}")
    out = Path(args.out) if args.out else HERE / "results" / "bench.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
