"""Does SYNAPSE read the graphics card's free memory right? Run with the worker's Python.

    <worker python> card_memory_probe.py

It reads the free memory three ways: as SYNAPSE does, as nvidia-smi does, and as OpenCV's
own call does. Then it takes 512 MB on the card for a moment, reads again, and gives it
back. PASS means SYNAPSE's number stays close to nvidia-smi's and sees the 512 MB go. It
doesn't take the memory when under 2 GB are free. Writes nothing.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import cv2  # noqa: E402

from retina.backend_cuda import cuda_status, free_memory  # noqa: E402

CLOSE = 200                # MB; other programs come and go between two readings
MB = 2**20


def smi() -> int:
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True, check=True, timeout=30).stdout
    return min(int(line) for line in out.split())


def reading(when):
    """``(as SYNAPSE reads it, how far that is from nvidia-smi at most)``, in MB."""
    before, ours, after = smi(), free_memory() // MB, smi()
    low, high = sorted((before, after))
    off = max(low - ours, ours - high, 0)
    print("%-22s SYNAPSE %6d MB   nvidia-smi %6d MB   OpenCV %6d MB" % (
        when, ours, after, int(cv2.cuda.DeviceInfo().freeMemory()) // MB))
    return ours, off


def main():
    ok, why = cuda_status()
    if not ok:
        print("FAILED: " + why)
        return 1
    start, off = reading("at the start")
    good = off <= CLOSE
    if start < 2048:
        print("Under 2 GB free, so nothing was put on the card.")
    else:
        cv2.cuda.GpuMat(16, 16, cv2.CV_8U).setTo((0,))
        empty, off = reading("OpenCV started")
        good &= off <= CLOSE
        taken = cv2.cuda.GpuMat(16384, 32768, cv2.CV_8U)        # 512 MB
        taken.setTo((1,))
        full, off = reading("512 MB taken")
        good &= off <= CLOSE and abs(empty - full - 512) <= CLOSE
        del taken
        good &= reading("given back")[1] <= CLOSE
    print("ALL PASS" if good else "FAILED")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
