"""One job over a run of frames, in one process: OpenCV and the graphics card start once.

``run("change", ...)`` compares each frame from before a change with the same frame from
after it (:mod:`retina.change_scan`). ``run("fireflies", ...)`` looks for fireflies in
each frame (:mod:`retina.firefly_scan`). Runs in the RETINA worker, never in Houdini.

Reading and the parts that stay on the processor run side by side in threads: NumPy,
OpenCV and OpenImageIO let go of Python while they work. The card takes one frame at a
time (``backend_cuda.CARD``). Pixels that hold no number (NaN or infinite) are left out
by both jobs, so a frame where they are the only thing wrong is "broken". A frame that is missing or can't be read is reported as
that, never left out quietly.
"""
from __future__ import annotations

import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List

JOBS = ("change", "fireflies")
MAX_FRAMES = 2000
MAX_WORKERS = 16
MAX_REGIONS = 2            # per frame; one line per run of frames is what gets read

_FRAME = re.compile(r"\$F([1-9]?)(?![0-9A-Za-z])")


def frame_path(pattern: str, frame: int) -> str:
    """``D:/out/sand.$F4.exr`` at 7 is ``D:/out/sand.0007.exr``. The number belongs in
    the file's name, once: a folder per frame is not a sequence."""
    folder, name = os.path.split(pattern)
    if "$" in folder or len(_FRAME.findall(name)) != 1 or name.count("$") != 1:
        raise ValueError(f"{pattern!r} needs one $F, such as $F4, in the file name")
    return os.path.join(folder, _FRAME.sub(lambda m: f"{frame:0{m.group(1) or 1}d}", name))


def default_workers() -> int:
    """Half the threads the computer reports, 8 at most: a 4K frame needs about a
    gigabyte while it is worked on, and Houdini is running too."""
    return max(1, min(8, (os.cpu_count() or 2) // 2))


def _change(read: Callable, paths: List[str], mode: str, backend: str) -> Dict[str, Any]:
    from .change_scan import compare

    before, after = read(paths[0]), read(paths[1])
    got = compare([before], [after], mode=mode, backend=backend)
    broken = got["status"] == "unchanged" and _other_holes(_holes(before), _holes(after))
    return {"status": "broken" if broken else got["status"], "why": got["why"], "share": got["share"], "ran_on": got["ran_on"],
            "why_cpu": got["why_cpu"], "whole_picture": got["whole_picture"],
            "regions": [{k: r[k] for k in ("box", "share", "kind", "stops", "points")}
                        for r in got["regions"][:MAX_REGIONS]]}


def _holes(picture: Any) -> Any:
    """Where a pixel holds no number, or None when all do."""
    import numpy as np

    if picture.dtype.kind != "f" or np.isfinite(picture.sum(dtype=np.float64)):
        return None
    return ~np.isfinite(picture).all(axis=2)


def _other_holes(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is not b
    return bool((a != b).any())


def _fireflies(read: Callable, paths: List[str], mode: str, backend: str) -> Dict[str, Any]:
    from .firefly_scan import fireflies

    picture = read(paths[0])
    got = fireflies(picture, backend=backend, max_listed=1)
    return {"status": "unclear" if got["inconclusive"] else "fireflies" if got["count"]
            else "clean" if _holes(picture) is None else "broken",
            "why": got["note"] if got["inconclusive"] else "", "count": got["count"],
            "ran_on": "gpu" if got["backend"]["noise"] == "cuda" else "cpu", "why_cpu": got["backend"]["reason"] or ""}


def run(job: str, patterns: List[str], first: int, last: int, *, read: Callable[[str], Any], mode: str = "render",
        backend: str = "auto", workers: int = 0) -> Dict[str, Any]:
    """``patterns`` is one path pattern per end: before and after, or the one sequence.
    ``read(path)`` gives a picture. Returns ``{"job", "frames", "ran_on", "why_cpu",
    "workers", "took_ms"}`` with one row for every frame asked for, in order."""
    if job not in JOBS:
        raise ValueError(f"job must be one of {JOBS}, got {job!r}")
    if not 0 <= last - first < MAX_FRAMES:
        raise ValueError(f"frames {first} to {last} are not 1 to {MAX_FRAMES} frames")
    if len(patterns) != (2 if job == "change" else 1):
        raise ValueError(f"{job} got {len(patterns)} sequences")
    do = _change if job == "change" else _fireflies
    started = time.perf_counter()

    def one(frame: int) -> Dict[str, Any]:
        paths = [frame_path(p, frame) for p in patterns]
        gone = [i for i, path in enumerate(paths) if not os.path.isfile(path)]
        if gone:
            ends = ("before", "after") if job == "change" else ("",)
            return {"frame": frame, "status": "missing", "why": " and ".join(ends[i] for i in gone)}
        try:
            return {"frame": frame, **do(read, paths, mode, backend)}
        except Exception as exc:  # noqa: BLE001 - one bad frame must not lose the night's others
            return {"frame": frame, "status": "unread", "why": f"{type(exc).__name__}: {exc}"[:200]}

    workers = min(MAX_WORKERS, workers or default_workers())
    with ThreadPoolExecutor(workers) as pool:
        rows = list(pool.map(one, range(first, last + 1)))
    on = {row["ran_on"] for row in rows if "ran_on" in row}
    why = next((row["why_cpu"] for row in rows if row.get("why_cpu")), "")
    for row in rows:
        row.pop("why_cpu", None)
    return {"job": job, "frames": rows, "ran_on": "both" if len(on) > 1 else next(iter(on), ""), "why_cpu": why,
            "workers": workers, "took_ms": round((time.perf_counter() - started) * 1000, 1)}
