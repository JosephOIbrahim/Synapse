"""What does a firefly check do when the graphics card is nearly full? Run with the worker's Python.

    <worker python> card_full_probe.py [--folder WHERE THE FRAMES GO] [--frames 48] [--take-up-to 2048]

It draws frames at 3840x2160 and checks them three times, each in a new process, one
process with 8 threads as SYNAPSE runs it: on the processor, on the card as it is now, and
on a card that another program fills up partway. That other program is this file too.

Windows doesn't refuse a program that asks for more than is free: it moves another program's
memory off the card, and "free" stays high. So the other program
- never takes more than 2048 MB (2 GiB) in all, unless --take-up-to names another ceiling,
- never holds more than was free at the start less 1.3 GB, whatever "free" says later,
- takes its memory in 64 MB steps while no frame is on the card, and stops at 1.7 GB free,
- gives everything back when the memory of the programs around it goes down by 100 MB.
The probe doesn't start while a model server runs or 3 GB of the card are in use, unless
--beside-a-model is given. The limits above hold with it too.

PASS means all three give the same answers, the full card's later frames move to the
processor and say why, no less than 900 MB was ever left free, and no other program's memory
left the card. It needs about 2.6 GB free to start with; with less it checks only that the
processor does it all. With so much free that the ceiling can't fill the card (about 4 GB or
more at the default), the filling up is NOT TESTED, no memory is taken for it, and the ceiling
it would take is printed. MB here are 2^20 bytes. The seconds are printed and judge nothing.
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
STEP, KEEP, LEFT = 64, 1300, 1700      # MB; LEFT is under NEED, so a card that full gets no more frames
CEILING = 2048                  # MB; the most the other program takes unless --take-up-to says more
FELL = 100                      # MB; less than this comes and goes by itself
IN_USE = 3000                   # MB; more than this at the start is taken for a model or a render
LEAST = 900                     # SYNAPSE leaves 1024, and other programs come and go a little
SERVERS = ("llama", "ollama", "lmstudio", "lm studio", "vllm", "koboldcpp")
NEED = (SIZE[0] * SIZE[1] * fireflies_cuda._BYTES_PER_PIXEL + fireflies_cuda._MEMORY_MARGIN + backend_cuda.LEAVE_FREE) // MB
START = NEED + 450              # OpenCV's own start on the card took about 340 MB


def free() -> int:
    return backend_cuda.free_memory() // MB


def used() -> int:
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True, check=True, timeout=30).stdout
    return max(int(line) for line in out.split())


def in_the_way() -> str:
    """Why this must not run now, or "". What can't be read counts as in the way."""
    try:
        names = subprocess.run(["nvidia-smi", "--query-compute-apps=process_name", "--format=csv,noheader"],
                               capture_output=True, text=True, check=True, timeout=30).stdout.lower()
        taken = used()
    except Exception as exc:  # noqa: BLE001 - said, and nothing is started
        return "nvidia-smi could not say what is on the card (%s)" % exc
    found = [name for name in SERVERS if name in names]
    if found:
        return "a model server is on the card (%s)" % found[0]
    return "%d MB of the card are in use, perhaps by a model or a render" % taken if taken > IN_USE else ""


def can_fill(start: int, ceiling: int) -> bool:
    """Whether taking up to ``ceiling`` MB can leave too little for a frame."""
    return start - ceiling + STEP <= NEED


def fill_up(start: int, take, room=free, ceiling: int = CEILING) -> tuple:
    """``(what is held, MB it takes, MB other programs lost)``. ``take(mb)`` puts memory on the
    card. ``start``: MB free before anything of this probe was on it. ``ceiling``: MB it never
    takes more than, OpenCV's own start included."""
    before = room()
    if before < LEFT + 350:                 # full enough as it is
        return [], 0, 0
    held = [take(0)]                        # OpenCV's own start takes memory too
    ours = own = max(before - room(), 0)
    base = room() + own                     # what would be free without this program
    while ours + STEP <= min(start - KEEP, ceiling) and room() >= LEFT + STEP:
        held.append(take(STEP))
        ours += STEP
        lost = room() + ours - base
        if lost >= FELL:
            held.clear()
            return held, 0, lost
    return held, ours, 0


def fill(start: int, ceiling: int) -> None:
    """The other program: fill the card on "go", hold it until the input closes."""
    import cv2

    def take(mb):
        image = cv2.cuda.GpuMat(max(mb, 1) * 1024, 1024, cv2.CV_8U)
        image.setTo((1,))
        return image
    sys.stdin.readline()
    held, ours, lost = fill_up(start, take, ceiling=ceiling)
    after = free()
    print(ours, after, lost, flush=True)
    done = threading.Event()
    threading.Thread(target=lambda: (sys.stdin.read(), done.set()), daemon=True).start()
    while held and not done.wait(.1):
        # Frames on the card only make this smaller, so a rise is another program's loss.
        if free() - after >= FELL:
            lost = free() - after
            held.clear()
    done.wait()
    print(lost, flush=True)


def check(pattern: str, frames: int, backend: str, fill_at: int, start: int, ceiling: int) -> None:
    """One run, as SYNAPSE's worker does it. Before frame ``fill_at`` is read the card is filled."""
    import numpy as np

    from retina.worker_entrypoint import _read_exr
    said, lock = {}, threading.Lock()
    other = subprocess.Popen([sys.executable, "-B", str(HERE), "--fill", str(start), str(ceiling)], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, text=True) if fill_at else None

    def read(path):
        with lock:
            if other and not said and path == sequence.frame_path(pattern, fill_at):
                with backend_cuda.CARD:         # no frame of this run is on the card meanwhile
                    other.stdin.write("go\n")
                    other.stdin.flush()
                    said["held"], said["left"], said["lost"] = map(int, other.stdout.readline().split())
        return _read_exr(np, path)

    try:
        got = sequence.run("fireflies", [pattern], 1, frames, read=read, backend=backend, workers=8)
    finally:
        if other:
            other.stdin.close()
            said["lost"] = int(other.stdout.readline() or 0) if said else 0
            other.wait(60)
    print(json.dumps(dict(got, **said)))


def whole_run(pattern, frames, backend, fill_at=0, start=0, ceiling=CEILING):
    """``(the run's answer, seconds, the least that was free meanwhile)``."""
    done, least = threading.Event(), [free()]

    def watch():
        while not done.wait(.05):
            least.append(free())
    watcher = threading.Thread(target=watch)
    watcher.start()
    started = time.perf_counter()
    try:
        out = subprocess.run([sys.executable, "-B", str(HERE), "--check", pattern, str(frames), backend, str(fill_at), str(start),
                              str(ceiling)],
                             capture_output=True, text=True, timeout=900)
    finally:
        done.set()
        watcher.join()
    if out.returncode:
        raise SystemExit("FAILED: a run stopped:\n" + out.stderr[-2000:])
    return json.loads(out.stdout.splitlines()[-1]), time.perf_counter() - started, min(least)


def answers(got):
    return [(row["frame"], row["status"], row.get("count")) for row in got["frames"]]


def judge(cpu, card, full, start, least, after=0) -> list:
    """What is wrong, in words. ``least``: the least free memory in the card's own run and in the
    full one. ``after``: the free memory once both were done. ``full`` is None when the card
    was not filled, and nothing is then judged about that."""
    wrong = []
    filled = full is not None
    full = full if filled else card
    if any(row["status"] in ("missing", "unread") for row in cpu["frames"]):
        wrong.append("the processor could not read every frame")
    if answers(cpu) != answers(card) or answers(cpu) != answers(full):
        wrong.append("the answers are not the same")
    if start >= START:
        if card["ran_on"] != "gpu":
            wrong.append("there was room, but the card did not do every frame: %s" % card["why_cpu"])
        if filled and full["ran_on"] != "both":
            wrong.append("the card filled up partway, but the frames ran on: %s" % full["ran_on"])
    elif card["ran_on"] == "gpu" and start < NEED:
        wrong.append("there was no room, and the card was used all the same")
    if filled and full["ran_on"] != "gpu" and "MB free" not in full["why_cpu"]:
        wrong.append("the move to the processor gives no reason: %r" % full["why_cpu"])
    lost = max(full.get("lost", 0), after - start)
    if lost >= FELL:
        wrong.append("%d MB of another program's memory left the card meanwhile" % lost)
    if start >= START and min(least) < LEAST:
        wrong.append("only %d MB were left free" % min(least))
    return wrong


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--folder")
    parser.add_argument("--frames", type=int, default=48, help="32 or more, or the card fills up before a frame is done")
    parser.add_argument("--beside-a-model", action="store_true", help="run although a model or a render is on the card")
    parser.add_argument("--take-up-to", type=int, default=CEILING, metavar="MB",
                        help="the most card memory the other program takes, in MB of 2^20 bytes "
                             "(default %(default)s, which is 2 GiB); the other limits still hold")
    args = parser.parse_args()
    from sequence_bench import made_up
    ok, why = backend_cuda.cuda_status()
    if not ok:
        print("FAILED: " + why)
        return 1
    why = "" if args.beside_a_model else in_the_way()
    if why:
        print("NOT RUN: %s. Close it, or give --beside-a-model." % why)
        return 1
    scratch = Path(tempfile.mkdtemp(prefix="card-full-", dir=args.folder))
    try:
        pattern = made_up(scratch, SIZE, args.frames)[1]
        cpu, cpu_s, _ = whole_run(pattern, args.frames, "cpu")
        start = free()
        card, card_s, least = whole_run(pattern, args.frames, "auto")
        between = free()
        if between - start >= FELL:
            print("STOPPED: %d MB of another program's memory left the card during SYNAPSE's own run.\nFAILED" % (between - start))
            return 1
        low = min(start, between)
        full = None
        if can_fill(low, args.take_up_to):
            full, full_s, least_full = whole_run(pattern, args.frames, "auto", args.frames // 2, low, args.take_up_to)
        after = free()
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    print("%d MB free at the start. A 3840x2160 frame needs %d MB free, 1024 of them left for other programs." % (start, NEED))
    print("processor          %6.2f s" % cpu_s)
    print("card               %6.2f s  on %s, least free %d MB. %s" % (card_s, card["ran_on"], least, card["why_cpu"]))
    if full is not None:
        on_card = sum(row.get("ran_on") == "gpu" for row in full["frames"])
        print("card, filled up    %6.2f s  %d frames on the card, %d on the processor, least free %d MB. %s" % (
            full_s, on_card, args.frames - on_card, least_full, full["why_cpu"]))
        print("the other program  took %s MB and left %s MB" % (full.get("held"), full.get("left")))
    wrong = judge(cpu, card, full, start, (least,) if full is None else (least, least_full), after)
    if full is None and not wrong:
        print("NOT TESTED: a card filling up partway. %d MB were free and at most %d MB may be taken. "
              "--take-up-to %d would reach it." % (low, args.take_up_to, low - NEED + 2 * STEP))
        return 1
    if start < START and not wrong:
        print("NOT TESTED: a card filling up partway. It needs %d MB free at the start." % START)
        return 1
    print("\n".join("- " + w for w in wrong) + "\nFAILED" if wrong else "ALL PASS")
    return 1 if wrong else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--fill"]:
        fill(int(sys.argv[2]), int(sys.argv[3]))
    elif sys.argv[1:2] == ["--check"]:
        check(sys.argv[2], int(sys.argv[3]), sys.argv[4], int(sys.argv[5]), int(sys.argv[6]), int(sys.argv[7]))
    else:
        sys.exit(main())
