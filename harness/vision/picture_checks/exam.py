"""Score the picture checks against PASS_MARK.md.

    python exam.py                 the exam: run once, when the checks are finished
    python exam.py --practice      the pictures used for tuning
    python exam.py --clean FILE    also a real finished picture (repeat for more)
    python exam.py --empty FILE    also a real picture of an empty view

Run it with the worker's Python (OpenCV, NumPy, OpenImageIO).
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE)]

import cv2  # noqa: E402
import numpy as np  # noqa: E402

import cases  # noqa: E402
from retina import picture_checks  # noqa: E402
from retina.worker_entrypoint import _read_exr, _read_png  # noqa: E402


def answers(picture, mode, box=None, display=None):
    got = picture_checks.look(picture, mode=mode, subject=box, display=display)
    return {c["name"]: c["answer"] for c in got["checks"]}, got


def score(rows, verbose):
    caught, silent, planted, clean, false, unsure = 0, 0, 0, 0, 0, 0
    by_kind, wrong = defaultdict(Counter), []
    for case in rows:
        got, whole = answers(case.picture, case.mode, case.box)
        faults = {n for n, a in got.items() if a == "fault"}
        unsures = {n for n, a in got.items() if a == "unsure"}
        if case.fault:
            planted += 1
            right = bool(faults & set(case.fault.split("|")))
            quiet = not faults and not unsures
            caught, silent = caught + right, silent + quiet
            kind, result = case.fault, "caught" if right else "looks fine" if quiet else "other or unsure"
        else:
            clean += 1
            false, unsure = false + bool(faults), unsure + bool(unsures)
            kind, result = "clean", "false fault" if faults else "unsure" if unsures else "fine"
        by_kind[kind][result] += 1
        if result not in ("caught", "fine"):
            wrong.append(f"{case.name}: {sorted(faults)} {sorted(unsures)}")
            if verbose:
                print(wrong[-1], [c for c in whole["checks"] if c["name"] in faults | unsures | {case.fault}])
    marks = {"planted faults caught": (caught / planted, ">=", .90), "planted faults that look fine": (silent / planted, "<=", .02),
             "clean with a false fault": (false / clean, "<=", .02), "clean with a could not tell": (unsure / clean, "<=", .10)}
    return marks, {k: dict(v) for k, v in by_kind.items()}, wrong


def read(path):
    return _read_exr(np, path) if path.lower().endswith(".exr") else _read_png(np, cv2, path)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--practice", action="store_true")
    parser.add_argument("--first", type=int, default=1000, help="first seed; a second exam needs new ones")
    parser.add_argument("--clean", action="append", default=[])
    parser.add_argument("--empty", action="append", default=[])
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--out")
    args = parser.parse_args()
    marks, by_kind, wrong = score(cases.practice() if args.practice else cases.exam(args.first), args.verbose)
    passed = True
    for name, (value, sign, mark) in marks.items():
        good = value >= mark if sign == ">=" else value <= mark
        passed &= good
        print(f"{'pass' if good else 'FAIL'}  {name}: {value:.1%} (mark {sign} {mark:.0%})")
    for kind, counts in sorted(by_kind.items()):
        print(f"      {kind}: {counts}")
    real = []
    for want, paths in (("clean", args.clean), ("empty", args.empty)):
        for path in paths:
            whole = read(path)
            for part, size in (("full", 1), ("half", 2)):
                h, w = whole.shape[:2]
                picture = whole if size == 1 else cv2.resize(whole, (w // 2, h // 2), interpolation=cv2.INTER_AREA)
                display = not path.lower().endswith(".exr")
                got, _ = answers(np.ascontiguousarray(picture), "render", display=display)
                good = "fault" not in got.values() if want == "clean" else got.get("empty") == "fault"
                passed &= good
                real.append({"picture": Path(path).name, "size": part, "want": want, "good": good, "got": got})
                print(f"{'pass' if good else 'FAIL'}  real, {want}, {part}: {got}")
    print("PASSED" if passed else "FAILED")
    if args.out:
        Path(args.out).write_text(json.dumps({"exam": "practice" if args.practice else args.first, "passed": passed, "marks": marks,
                                              "by_kind": by_kind, "wrong": wrong, "real": real}, indent=2) + "\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
