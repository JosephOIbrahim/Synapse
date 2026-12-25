"""What does a firefly check do when the graphics card is nearly full? Run with the worker's Python.

    <worker python> card_full_probe.py [--folder WHERE THE FRAMES GO] [--frames 48]

It draws frames at 3840x2160 and checks them three times, each in a new process, one
process with 8 threads as SYNAPSE runs it: on the processor, on the card as it is now, and
on a card that another program fills up partway. That other program is this file too: it
takes memory in 256 MB steps, stops with at least 1.3 GB free, and gives it all back.

PASS means all three give the same answers, the full card's later frames move to the
processor and say why, and no less than 750 MB was ever left free. It needs
about 2.4 GB free to start with; with less it checks only that the processor does it all.
The seconds are printed and judge nothing.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[2]), str(HERE.parents[1] / "vision" / "sight_bench")]

from retina import backend_cuda, fireflies_cuda, sequence  # noqa: E402

MB = 2**20
SIZE = (3840, 2160)
STEP, KEEP = 256, 1300          # MB
LEAST = 750                     # a frame let onto the card just before it filled up may still take 500
NEED = (SIZE[0] * SIZE[1] * fireflies_cuda._BYTES_PER_PIXEL + fireflies_cuda._MEMORY_MARGIN + backend_cuda.LEAVE_FREE) // MB
START = NEED + 350              # OpenCV's own start on the card took about 340 MB


def free() -> int:
    return backend_cuda.free_memory() // MB


def fill() -> None:
    """The other program: fill the card on "go", hold it until the input closes."""
    import cv2
    sys.stdin.readline()
    held = [cv2.cuda.GpuMat(16, 16, cv2.CV_8U)]
    held[0].setTo((0,))                     # OpenCV's own start takes memory too, so before the count
    while free() >= KEEP + STEP:
        held.append(cv2.cuda.GpuMat(STEP * 1024, 1024, cv2.CV_8U))
        held[-1].setTo((1,))
    print((len(held) - 1) * STEP, free(), flush=True)
    sys.stdin.read()


def check(pattern: str, frames: int, backend: str, fill_at: int) -> None:
    """One run, as SYNAPSE's worker does it. Before frame ``fill_at`` is read the card is filled."""
    import numpy as np

    from retina.worker_entrypoint import _read_exr
    said, lock = {}, threading.Lock()
    other = subprocess.Popen([sys.executable, "-B", str(HERE), "--fill"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             text=True) if fill_at else None

    def read(path):
        with lock:
            if other and not said and path == sequence.frame_path(pattern, fill_at):
                other.stdin.write("go\n")
                other.stdin.flush()
                said["held"], said["left"] = map(int, other.stdout.readline().split())
        return _read_exr(np, path)

    try:
        got = sequence.run("fireflies", [pattern], 1, frames, read=read, backend=backend, workers=8)
    finally:
        if other:
            other.stdin.close()
            other.wait(60)
    print(json.dumps(dict(got, **said)))


def whole_run(pattern, frames, backend, fill_at=0):
    """``(the run's answer, seconds, the least that was free meanwhile)``."""
    done, least = threading.Event(), [free()]

    def watch():
        while not done.wait(.05):
            least.append(free())
    watcher = threading.Thread(target=watch)
    watcher.start()
    started = time.perf_counter()
    try:
        out = subprocess.run([sys.executable, "-B", str(HERE), "--check", pattern, str(frames), backend, str(fill_at)],
                             capture_output=True, text=True, timeout=900)
    finally:
        done.set()
        watcher.join()
    if out.returncode:
        raise SystemExit("FAILED: a run stopped:\n" + out.stderr[-2000:])
    return json.loads(out.stdout.splitlines()[-1]), time.perf_counter() - started, min(least)


def answers(got):
    return [(row["frame"], row["status"], row.get("count")) for row in got["frames"]]


def judge(cpu, card, full, start, least) -> list:
    """What is wrong, in words. ``least``: the least free memory in the card's own run and in the full one."""
    wrong = []
    if any(row["status"] in ("missing", "unread") for row in cpu["frames"]):
        wrong.append("the processor could not read every frame")
    if answers(cpu) != answers(card) or answers(cpu) != answers(full):
        wrong.append("the answers are not the same")
    if start >= START:
        if card["ran_on"] != "gpu":
            wrong.append("there was room, but the card did not do every frame: %s" % card["why_cpu"])
        if full["ran_on"] != "both":
            wrong.append("the card filled up partway, but the frames ran on: %s" % full["ran_on"])
    elif card["ran_on"] == "gpu" and start < NEED:
        wrong.append("there was no room, and the card was used all the same")
    if (full["ran_on"] != "gpu") and "MB free" not in full["why_cpu"]:
        wrong.append("the move to the processor gives no reason: %r" % full["why_cpu"])
    if start >= START and min(least) < LEAST:
        wrong.append("only %d MB were left free" % min(least))
    return wrong


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--folder")
    parser.add_argument("--frames", type=int, default=48, help="32 or more, or the card fills up before a frame is done")
    args = parser.parse_args()
    from sequence_bench import made_up
    ok, why = backend_cuda.cuda_status()
    if not ok:
        print("FAILED: " + why)
        return 1
    scratch = Path(tempfile.mkdtemp(prefix="card-full-", dir=args.folder))
    try:
        pattern = made_up(scratch, SIZE, args.frames)[1]
        cpu, cpu_s, _ = whole_run(pattern, args.frames, "cpu")
        start = free()
        card, card_s, least = whole_run(pattern, args.frames, "auto")
        full, full_s, least_full = whole_run(pattern, args.frames, "auto", fill_at=args.frames // 2)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    print("%d MB free at the start. A 3840x2160 frame needs %d MB free, 1024 of them left for other programs." % (start, NEED))
    on_card = sum(row.get("ran_on") == "gpu" for row in full["frames"])
    print("processor          %6.2f s" % cpu_s)
    print("card               %6.2f s  on %s, least free %d MB. %s" % (card_s, card["ran_on"], least, card["why_cpu"]))
    print("card, filled up    %6.2f s  %d frames on the card, %d on the processor, least free %d MB. %s" % (
        full_s, on_card, args.frames - on_card, least_full, full["why_cpu"]))
    print("the other program  took %s MB and left %s MB" % (full.get("held"), full.get("left")))
    wrong = judge(cpu, card, full, start, (least, least_full))
    if start < START and not wrong:
        print("NOT TESTED: a card filling up partway. It needs %d MB free at the start." % START)
        return 1
    print("\n".join("- " + w for w in wrong) + "\nFAILED" if wrong else "ALL PASS")
    return 1 if wrong else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--fill"]:
        fill()
    elif sys.argv[1:2] == ["--check"]:
        check(sys.argv[2], int(sys.argv[3]), sys.argv[4], int(sys.argv[5]))
    else:
        sys.exit(main())
