"""Measure, in real Houdini 22.0.508, what the first smoke setup had to guess.

    hython scripts/pyro_probe.py --out pyro_probe_1.json --only a,b,c,d,l,m
    hython scripts/pyro_probe.py --out pyro_probe_2.json --only e,f,g,h,i,j,k
    hython scripts/pyro_probe.py --out pyro_repeat.json --only c,n,o,p,b,g,h,j,k,m    (after the first two)

Two runs, because all steps at their longest take more than HARD_LIMIT. Judge a run by its JSON and not
by the exit code: the file is complete when "ended" says "finished", and Houdini can crash after that.

It runs as scripts/cloth_probe.py does, whose file and time limits it uses: only in a hython with
an empty scene and a user folder of its own (HOUDINI_USER_PREF_DIR), no window, no rendering, everything
it writes in a temporary folder that is deleted, the JSON written after every step, the whole run ended
after HARD_LIMIT seconds. The steps run in the order they stand here, the ones that decide most first.
Each says ok, differ (it works, but not as the code or a sentence assumes) or failed, with the numbers.
``--only a,e`` runs some steps. The solver is a processor one; with HOUDINI_OCL_DEVICETYPE=CPU the run
stops at once when the session's OpenCL device is the graphics card.

Smoke is read from its volumes as whole arrays, never from a picture. Most rows use larger voxels and
fewer frames than the setup, the same on both sides of a comparison.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cloth_probe as P  # noqa: E402 -- the run and its limits; it also puts python/ on the path

from synapse.sims import h22_recipes as R  # noqa: E402

STEPS: list = []
COARSE = 5 / 3              # 12 voxels across the ring, not 20
FRAMES = 24                 # of a row's run
LIT = 0.1                   # a flame value that counts as flame
SEEN = 0.05                 # density that counts as smoke, ten times what the clean-up removes
MB = 1024 ** 2


def step(letter, seconds, expected):
    def mark(function):
        STEPS.append((letter, seconds, expected, function))
        return function
    return mark


class Run(P.Run):
    ROLES = ("points", "rasterize", "solver", "cache", "look")


# == reading smoke ================================================================================

class Grid:
    """One volume as an array [x, y, z], with the world place of its first voxel and the size of a voxel."""

    def __init__(self, prim):
        shape = tuple(prim.resolution())
        flat = np.frombuffer(prim.allVoxelsAsString(), dtype=np.float32)
        # The order of the array, settled on the voxel furthest from 0: x runs fastest, or z does.
        for order in ("F", "C"):
            self.a, self.order = flat.reshape(shape, order=order), order
            spot = tuple(int(i) for i in np.unravel_index(int(np.nanargmax(np.abs(self.a))), shape))
            if math.isclose(prim.voxel(spot), float(self.a[spot]), rel_tol=1e-5, abs_tol=1e-9):
                break
        else:
            raise ValueError("the array's order fits neither x first nor z first")
        self.at = np.array(prim.indexToPos((0, 0, 0)))
        self.step = float(prim.voxelSize()[0])

    def onto(self, other):
        """This array on another volume's voxels, 0 where it has none. vel can be half a voxel off (its faces)."""
        if not math.isclose(self.step, other.step, rel_tol=1e-3):
            raise ValueError(f"voxels of {self.step} and {other.step} can't be compared")
        off = np.floor((other.at - self.at) / self.step + 0.51).astype(int)
        out = np.zeros(other.a.shape, dtype=np.float32)
        lo, hi = np.maximum(0, -off), np.minimum(other.a.shape, np.array(self.a.shape) - off)
        if (hi > lo).all():
            here, there = [tuple(slice(l + o, h + o) for l, h, o in zip(lo, hi, by)) for by in (off, off * 0)]
            out[there] = self.a[here]
        return out


def grids(node):
    """name -> Grid. Volumes only: a VDB gives its values one by one, which is far too slow."""
    geo = node.geometry()
    if geo is None or geo.findPrimAttrib("name") is None:
        return {}
    named = [(name, geo.prim(n)) for n, name in enumerate(geo.primStringAttribValues("name"))]
    return {name: Grid(prim) for name, prim in named if hasattr(prim, "allVoxelsAsString") and all(prim.resolution())}


def kinds(node):
    """What comes out of a node: each primitive's name, type and size."""
    geo = node.geometry()
    if geo is None:
        return None
    names = geo.primStringAttribValues("name") if geo.findPrimAttrib("name") is not None else []
    out = {"points": geo.intrinsicValue("pointcount"), "prims": geo.intrinsicValue("primitivecount"), "fields": {}}
    for n, name in enumerate(names[:20]):
        prim = geo.prim(n)
        one = out["fields"][name] = {"type": prim.type().name()}
        if hasattr(prim, "resolution"):
            one.update(resolution=list(prim.resolution()), voxel=list(prim.voxelSize()))
        if hasattr(prim, "activeVoxelCount"):
            one["active voxels"] = prim.activeVoxelCount()
    return out


def look(node, facts, top):
    """One frame of smoke in numbers. ``top`` is the source's highest point."""
    got = grids(node)
    if "density" not in got:
        return {"smoke": 0.0, "voxels": 0, "top": None, "fields": sorted(got)}
    density = got["density"]
    d, size, cells = np.nan_to_num(density.a), density.step, density.a.shape
    x, y, z = (density.at[k] + density.step * np.arange(cells[k]) for k in range(3))
    seen, height = d > SEEN, y[None, :, None]
    rows = np.flatnonzero(seen.any(axis=(0, 2)))
    one = {"smoke": float(d.sum()) * size ** 3, "voxels": int((d > 0).sum()), "size": list(cells), "densest": float(d.max()),
           "broken": int(sum((~np.isfinite(g.a)).sum() for g in got.values())),
           "top": float(y[rows[-1]]) if rows.size else None, "lowest": float(y[rows[0]]) if rows.size else None}
    low, high = facts["box"]
    axes = [np.flatnonzero(seen.any(axis=tuple(k for k in range(3) if k != n))) for n in range(3)]
    one["at the limit"] = any(
        rows.size and (at[has[-1]] > high[n] - 1.5 * size or
                       at[has[0]] < low[n] + 1.5 * size and not (n == 1 and facts["floor"] is not None))
        for n, (at, has) in enumerate(zip((x, y, z), axes)))
    if all(f"vel.{c}" in got for c in "xyz") and rows.size:
        v = [np.nan_to_num(got[f"vel.{c}"].onto(density)) for c in "xyz"]
        speed = np.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2)
        one["fastest"] = float(speed[seen].max())
        above = d * (height > top + size)
        one["climb"] = float((above * v[1]).sum() / above.sum()) if above.sum() > 0 else 0.0
        upper = d * (height > 0.5 * (top + y[rows[-1]]))
        if upper.sum() > 0 and min(cells) > 2:
            turn = [np.gradient(v[b], size, axis=a) - np.gradient(v[a], size, axis=b) for a, b in ((1, 2), (2, 0), (0, 1))]
            one["swirl"] = float((upper * np.sqrt(turn[0] ** 2 + turn[1] ** 2 + turn[2] ** 2)).sum() / upper.sum())
            middle = [(upper * axis).sum() / upper.sum() for axis in (x[:, None, None], z[None, None, :])]
            away = (x[:, None, None] - middle[0]) ** 2 + (z[None, None, :] - middle[1]) ** 2
            one["spread"] = float(np.sqrt((upper * away).sum() / upper.sum()))
    if "flame" in got:
        one.update(burning(got["flame"], top))
    return one


def burning(flame, top):
    """The flame's numbers: its highest value, how far it reaches above the source, and how torn it is. ``ragged`` is
    the share of its voxels that lie on its surface, for the same amount of flame."""
    f = np.nan_to_num(flame.a)
    lit = f > LIT
    rows, count = np.flatnonzero(lit.any(axis=(0, 2))), int(lit.sum())
    one = {"flame": float(f.sum()) * flame.step ** 3, "hottest flame": float(f.max()), "flame height": 0.0, "ragged": 0.0}
    if count:
        inside = lit.copy()
        for axis in range(3):
            for by in (1, -1):
                inside &= np.roll(lit, by, axis=axis)
        one["flame height"] = float(flame.at[1] + flame.step * rows[-1] - top)
        one["ragged"] = float(1 - inside.sum() / count)
    return one


def memory():
    """The most memory this process has held so far, in MB."""
    if os.name != "nt":
        import resource  # noqa: PLC0415 -- not on Windows
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [(n, ctypes.c_size_t) for n in (
            "peak", "now", "a", "b", "c", "d", "pagefile", "peakpagefile")]
    seen, kernel = Counters(), ctypes.WinDLL("kernel32")
    seen.cb = ctypes.sizeof(seen)
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    kernel.K32GetProcessMemoryInfo.argtypes = (ctypes.c_void_p, ctypes.POINTER(Counters), wintypes.DWORD)
    kernel.K32GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(seen), seen.cb)
    return round(seen.peak / MB)


# == running smoke ================================================================================

def play(run, nodes, facts, last, at=None):
    """Cook frame by frame. Gives each frame's numbers with the seconds its cook took."""
    out = []
    for frame in range(1, last + 1):
        run.in_time()
        begun = time.perf_counter()
        run.hou.setFrame(frame)
        nodes["cache"].geometry()
        cooked = round(time.perf_counter() - begun, 3)
        if frame == 1:
            top = nodes["points"].geometry().boundingBox().maxvec()[1]
        out.append(dict(look(nodes["cache"], facts, top), frame=frame, seconds=cooked))
        if at is not None:
            at(frame)
    return out


def trial(run, name, last=FRAMES, coarse=COARSE, until=None, source="", stop="source_activate", offset=0.0, then=None,
          volumes=None, **values):
    """A fresh ring (or ``source``) with these solver values, and ``volumes`` on the node that makes the source's. Its frames, also kept in the file. A run asked for
    twice is made once."""
    key = json.dumps([run.hou.fps(), last, coarse, until, source, stop, offset, volumes, sorted(values.items())])
    if key not in run.kept:
        _made, home, nodes = run.make(source=source)
        try:
            facts, solver = json.loads(home.userData(run.cloth.KEY)), nodes["solver"]
            for role, parm in (("points", "particlesep"), ("rasterize", "voxelsize"), ("solver", "divsize")):
                R.set_parm(nodes[role], parm, facts["voxel"] * coarse)
            nodes["rasterize"].inputs()[0].parm("offset").set(offset)
            for node, some in ((nodes["rasterize"], volumes or {}), (solver, values)):
                for parm, value in some.items():
                    R.set_parm(node, parm, value)
            if until:
                if stop != "source_activate":
                    for n in range(1, solver.parm("numsources").eval() + 1):
                        solver.parm(f"source_activate{n}").deleteAllKeyframes()
                        solver.parm(f"source_activate{n}").set(1)
                run.cloth.stop_after(solver, until, run.hou, stop)
            frames = play(run, nodes, facts, last)
            wrong = P.troubles(nodes)
            if wrong:
                raise RuntimeError("; ".join(wrong))
            run.kept[key] = (frames, then(nodes) if then else None)
        finally:
            home.destroy()                      # with the simulation's own cache
    frames, _more = run.kept[key]
    run.seen[name] = {k: [None if f.get(k) is None else float(f"{f[k]:.4g}") for f in frames]
                      for k in ("smoke", "top", "climb", "swirl", "spread", "flame height", "ragged", "seconds") if any(k in f for f in frames)}
    run.write()
    return run.kept[key] if then else frames


def early(*runs):
    """The frames, by index, that every run shares before one of them reaches the limit. The first six are left
    out: the smoke has hardly left the source."""
    last = min(next((n for n, f in enumerate(frames) if f.get("at the limit")), len(frames)) for frames in runs)
    return range(6, last)


def mean(frames, what, when):
    return sum(frames[n].get(what) or 0.0 for n in when) / max(1, len(when))


NO_FADE = {"enable_dissipation": 0}
PLAIN = dict(NO_FADE, enable_turbulence=0)      # the setup starts with Churn, which would blur what these steps compare


def rows(run, runs, *what):
    """(means of each run over the frames they share, problems)."""
    when = early(*runs.values())
    seen = {name: {w: mean(frames, w, when) for w in what} for name, frames in runs.items()}
    run.seen.update({"frames compared": [when.start + 1, when.stop], "means": seen})
    problems = [] if len(when) >= 4 else ["the smoke reaches the limit too early to compare"]
    problems += [f"{name}: no smoke" for name, frames in runs.items() if not frames[-1]["smoke"]]
    return seen, problems


# == the steps ====================================================================================

@step("a", 60, "smoke appears, grows and moves up; density, temperature and vel come out as volumes that whole arrays can be read from")
def appears(run):
    hou, seen, problems, differs = run.hou, run.seen, [], []
    seen.update(problems=problems, differs=differs)
    bare = hou.node("/obj").createNode("geo", "bare")
    fresh = bare.createNode(R.resolve_type("Sop", "pyrosolver", hou), "fresh")
    count = {k: fresh.parm(k).eval() for k in ("numsources", "numfields")}
    seen["a new solver lists"] = dict(count, sources=[
        {k: fresh.parm(f"source_{k}{n}").evalAsString() for k in ("volume", "vfield", "voperator", "activate")}
        for n in range(1, count["numsources"] + 1)],
        fields=[fresh.parm(f"export_fieldname{n}").evalAsString() for n in range(1, count["numfields"] + 1)])
    bare.destroy()
    made, home, nodes = run.make()
    facts = json.loads(home.userData(run.cloth.KEY))
    run.write()
    frames = seen["frames"] = play(run, nodes, facts, 10)
    problems += P.troubles(nodes)
    for role in run.ROLES:
        seen[role] = kinds(nodes[role])
    got = grids(nodes["cache"])
    seen["array order"] = {name: "x runs fastest" if g.order == "F" else "z runs fastest" for name, g in got.items()}
    for want in ("density", "temperature", "vel.x", "vel.y", "vel.z"):
        if want not in got:
            problems.append(f"{want} does not come out as a volume")
        elif "density" in got and not np.allclose(got[want].at, got["density"].at, atol=1e-4):
            differs.append(f"{want} is on other voxels than density")
    if not frames[1]["smoke"]:
        problems.append("there is no smoke on the second frame")
    elif frames[9]["smoke"] <= frames[1]["smoke"]:
        problems.append("there isn't more smoke by the tenth frame")
    if not (frames[9].get("climb") or 0) > 0:
        problems.append("the smoke doesn't move up")
    if not (seen["look"] or {}).get("prims"):
        problems.append("the look node gives nothing")
    try:                                        # what the check can read when an artist turns this on
        nodes["solver"].parm("conv_vdb").set(1)
        seen["as VDB"] = kinds(nodes["solver"])
    finally:
        home.destroy()
    return P.verdict(problems, differs), seen


@step("b", 150, "the ring runs its 72 frames without reaching the limit, sinking or breaking, fades after its source stops, and "
                "\"check the smoke\" reads it without cooking and fails nothing")
def whole(run):
    from synapse.sims import pyro_check  # noqa: PLC0415 -- the other steps don't need it
    seen, problems, differs = run.seen, [], []

    def check(frame):
        if frame not in (10, 48, 72):
            return
        before = nodes["solver"].cookCount()
        answer = pyro_check.check(home, run.hou)
        seen.setdefault("check", {})[frame] = answer["says"].splitlines()
        if not answer["rows"]:
            problems.append(f"the check reads nothing at frame {frame}: {answer['says']}")
        if nodes["solver"].cookCount() != before:
            problems.append(f"the check cooked the solver at frame {frame}")
        problems.extend(f"frame {frame}, {r['name']}: {r['says']}" for r in answer["rows"]
                        if r["state"] == "failed" and r["name"] != "limit box")     # that one is judged below
    before = memory()
    made, home, nodes = run.make()
    facts = json.loads(home.userData(run.cloth.KEY))
    seen.update(problems=problems, differs=differs, said=run.cloth.words(made).split("\n"))
    try:
        frames = seen["frames"] = play(run, nodes, facts, run.cloth.FRAMES, at=check)
        problems += P.troubles(nodes)
        padding = nodes["solver"].parm("resize_padding").eval()
    finally:
        home.destroy()
    seconds, until = [f["seconds"] for f in frames], made["source_until"]
    seen["seconds per frame"] = {"mean": round(sum(seconds) / len(seconds), 3), "worst": max(seconds), "all": round(sum(seconds), 1)}
    seen["memory in MB"] = {"before": before, "most": memory()}
    seen["most voxels"] = max(f["voxels"] for f in frames)
    hit = next((f["frame"] for f in frames if f.get("at the limit")), None)
    furthest = max(f.get("fastest") or 0.0 for f in frames) / run.hou.fps()
    seen.update({"reaches the limit at frame": hit, "furthest in a frame": furthest, "padding": padding})
    if hit:
        differs.append(f"the smoke reaches the limit box at frame {hit}")
    if any(f.get("broken") for f in frames):
        problems.append("broken numbers")
    if any(f.get("lowest") is not None and f["lowest"] < -facts["voxel"] for f in frames):
        problems.append("smoke sinks through the floor")
    if not frames[until - 1]["smoke"]:
        problems.append(f"no smoke at frame {until}")
    elif frames[-1]["smoke"] >= frames[until - 1]["smoke"]:
        problems.append("the smoke doesn't fade after the source stops")
    return P.verdict(problems, differs), seen


#: Ways to turn overlapping points into a source's volumes.
VOLUMES = {"added up, as in the first run": {"normalize": 0}, "normalized": {"normalize": 1},
           "normalized, coverage 0.25": {"normalize": 1, "densityscale": 0.25}}


@step("c", 25, "the source's heat stays between 0 and 1; its density adds up where points overlap, normalized or not")
def source(run):
    _made, home, nodes = run.make()
    seen, problems, differs = run.seen, [], []
    seen.update(problems=problems, differs=differs)
    try:
        points = home.node("uneven_heat").geometry()
        for name in ("density", "temperature", "pscale"):
            values = points.pointFloatAttribValues(name)
            seen[f"points' {name}"] = [min(values), max(values), len(values)]
        volumes = nodes["rasterize"].geometry()
        names = volumes.primStringAttribValues("name")
        for n, name in enumerate(names):
            prim = volumes.prim(n)
            seen[name] = {"least": prim.volumeMin(), "most": prim.volumeMax(), "average": prim.volumeAverage()}
        problems += P.troubles(nodes)
    finally:
        home.destroy()
    if set(names) != {"density", "temperature"}:
        problems.append(f"the volumes are {names}")
        return "failed", seen
    seen["density with other settings"] = {}
    for name, some in VOLUMES.items():          # what each setting does to the volumes
        _made, home, nodes = run.make()
        try:
            for parm, value in some.items():
                R.set_parm(nodes["rasterize"], parm, value)
            geo = nodes["rasterize"].geometry()
            seen["density with other settings"][name] = {
                field: [round(v, 4) for v in (geo.prim(n).volumeMin(), geo.prim(n).volumeMax(), geo.prim(n).volumeAverage())]
                for n, field in enumerate(geo.primStringAttribValues("name"))}
        finally:
            home.destroy()
    low, high, _many = seen["points' temperature"]
    if low <= 0 or high > 1.001 or seen["temperature"]["most"] > 1.05:
        problems.append("the noise pushes the heat out of 0 to 1")
    elif high - low < 0.05:
        problems.append("the noise doesn't change the heat")
    if seen["density"]["most"] <= 0:
        problems.append("the source has no density")
    return P.verdict(problems, differs), seen


STILL = {"enable_buoyancy": 0, "enable_turbulence": 0}


@step("d", 30, "the expression on Activation stops the source")
def stops(run):
    """Still smoke that fades quickly. While the source refills it, it stays; six frames after a stop an eighth is left."""
    left = {}
    for stop in ("source_activate", "source_vscale"):
        frames = trial(run, stop, last=12, until=6, stop=stop, dissipation=0.3, **STILL)
        left[stop] = frames[11]["smoke"] / frames[5]["smoke"] if frames[5]["smoke"] else None
    run.seen["share left six frames after"] = left
    worked = {k: v is not None and v < 0.3 for k, v in left.items()}
    if worked["source_activate"]:
        return "ok", run.seen
    return ("differ" if worked["source_vscale"] else "failed",
            dict(run.seen, differs=["only Source Scale stops the source" if worked["source_vscale"] else "neither stops the source"]))


@step("e", 60, "more Rise, faster climb: 0.5, 1 and 2, each at least 10% faster")
def rise(run):
    runs = {f"rise {v:g}": trial(run, f"rise {v:g}", buoyancylift=v, **PLAIN) for v in (0.5, 1.0, 2.0)}
    seen, problems = rows(run, runs, "climb")
    speeds = [s["climb"] for s in seen.values()]
    if speeds[0] <= 0 or any(b < 1.1 * a for a, b in zip(speeds, speeds[1:])):
        problems.append(f"the climbing speeds are {[round(s, 3) for s in speeds]}")
    return P.verdict(problems), dict(run.seen, problems=problems)


@step("f", 75, "Fade is the share lost every 1/24 second, at 24 and at 30 frames per second; "
                "half is gone in 0.27 s at 0.1 and 1.4 s at 0.02")
def fade(run):
    seen, problems, until = run.seen, [], 4
    seen.update(problems=problems, loss={}, half={})
    was = run.hou.fps()
    try:
        for fps in (24.0, 30.0):
            run.hou.setFps(fps)
            P.timeline(run)                     # another rate may move the first playback frame
            for value in (0.1, 0.02, 0.3):
                last = until + 40 if (fps, value) == (24.0, 0.02) else until + 10
                frames = trial(run, f"{value:g} at {fps:g}", last=last, until=until, dissipation=value,
                               dissipation_doclamp=0, **STILL)
                smoke = [f["smoke"] for f in frames]
                a, b = until, until + 6             # frames until + 1 and until + 7: the source is off on both
                if smoke[b] <= 0:
                    problems.append(f"{value:g} at {fps:g}: no smoke is left to measure")
                    continue
                lost = 1 - (smoke[b] / smoke[a]) ** (fps / 24.0 / (b - a))
                seen["loss"][f"{value:g} at {fps:g}"] = round(lost, 4)
                if abs(lost - value) > 0.2 * value:
                    problems.append(f"{value:g} at {fps:g} frames per second loses {lost:.3g} every 1/24 second")
                want = math.log(0.5) / math.log(1 - value) / 24.0
                if fps == 24.0 and value < 0.3:
                    gone = next((n for n in range(a, len(smoke)) if smoke[n] <= 0.5 * smoke[a]), None)
                    if gone is None:
                        problems.append(f"at {value:g} half isn't gone by frame {len(smoke)}")
                        continue
                    part = math.log(2 * smoke[gone - 1] / smoke[a]) / math.log(smoke[gone - 1] / smoke[gone])
                    took = seen["half"][f"{value:g}"] = round((gone - 1 - a + part) / fps, 3)
                    if abs(took - want) > 0.2 * want:
                        problems.append(f"at {value:g} half is gone after {took} s, not {want:.2g}")
    finally:
        run.hou.setFps(was)
        P.timeline(run)
    return P.verdict(problems), seen


SEEDS = (0.0, 7.3, 19.1)
LADDER = (0.1, 0.25, 0.5, 1.0, 2.0)


@step("g", 110, "more Churn, more rolling: three noise seeds at each setting, and the lowest setting that stands clear of them")
def churn(run):
    """SideFX names no range and its default is 0.1. A setting shows when even its calmest seed swirls more than the
    wildest seed without Churn."""
    runs = {f"churn {value:g}, seed {seed:g}": trial(run, f"churn {value:g}, seed {seed:g}", offset=seed, enable_turbulence=int(value > 0),
                                                     turbulence=value or 0.1, **NO_FADE)
            for value in (0.0, *LADDER) for seed in SEEDS}
    seen, problems = rows(run, runs, "swirl", "spread", "climb")
    table = {f"{value:g}": {what: [round(seen[f"churn {value:g}, seed {seed:g}"][what], 4) for seed in SEEDS] for what in ("swirl", "spread", "climb")}
             for value in (0.0, *LADDER)}
    shows = {what: next((v for v in LADDER if min(table[f"{v:g}"][what]) > max(table["0"][what])), None) for what in ("swirl", "spread")}
    middles = [sum(row["swirl"]) for row in table.values()]
    run.seen.update({"each setting, by seed": table, "the lowest that shows": shows})
    if shows["swirl"] is None:
        problems.append("no setting stands clear of the noise")
    elif any(b <= a for a, b in zip(middles[LADDER.index(shows["swirl"]) + 1:], middles[LADDER.index(shows["swirl"]) + 2:])):
        problems.append("above the lowest setting that shows, more Churn doesn't always swirl more")
    return P.verdict(problems), dict(run.seen, problems=problems)


@step("n", 40, "how fast the smoke climbs follows its heat and not how dense the source is")
def dense(run):
    """The first run's source was 5.8 thick and its smoke ran into the box. This asks whether the one caused the other."""
    seen, problems, differs = run.seen, [], []
    runs = {f"{name}, rise {rise:g}": trial(run, f"{name}, rise {rise:g}", coarse=1.0, last=30, volumes=some, buoyancylift=rise, enable_turbulence=0)
            for rise in (1.0, run.cloth.CONTROLS_AT_START["rise"]) for name, some in list(VOLUMES.items())[:2]}
    seen["each run"] = {name: {"hits the box at frame": next((f["frame"] for f in frames if f.get("at the limit")), None),
                               "climb at the end": frames[-1].get("climb"), "top at the end": frames[-1].get("top"),
                               "fastest in a frame": max(f.get("fastest") or 0.0 for f in frames) / run.hou.fps(),
                               "densest": max(f.get("densest") or 0.0 for f in frames)} for name, frames in runs.items()}
    climbs = [s["climb"] for s in rows(run, runs, "climb")[0].values()]
    for (a, b), rise in zip((climbs[:2], climbs[2:]), ("1", "ours")):
        if a <= 0 or b <= 0:
            problems.append(f"rise {rise}: no smoke that climbs")
        elif abs(a - b) > 0.1 * a:
            differs.append(f"at rise {rise} the dense source climbs at {a:.3g} and the normalized one at {b:.3g}")
    return P.verdict(problems, differs), dict(seen, problems=problems, differs=differs)


@step("o", 60, "at the setup's Rise the ring's smoke stays in its box, and at half of it and twice it the climb still follows")
def pace(run):
    seen, problems, differs, ours = run.seen, [], [], run.cloth.CONTROLS_AT_START["rise"]
    runs = {f"rise {v:g}": trial(run, f"rise {v:g}", coarse=1.0, last=run.cloth.FRAMES, until=run.cloth.SOURCE_FRAMES, buoyancylift=v)
            for v in (0.5 * ours, ours, 2 * ours)}
    each = seen["each run"] = {name: {
        "hits the box at frame": next((f["frame"] for f in frames if f.get("at the limit")), None),
        "highest": max(f.get("top") or 0.0 for f in frames), "climb at frame 48": frames[47].get("climb"),
        "furthest in a frame": max(f.get("fastest") or 0.0 for f in frames) / run.hou.fps(),
        "seconds a frame": round(sum(f["seconds"] for f in frames) / len(frames), 3)} for name, frames in runs.items()}
    slow, middle, quick = each.values()
    if middle["hits the box at frame"]:
        differs.append(f"at the setup's Rise the smoke reaches the box at frame {middle['hits the box at frame']}")
    if not 0 < 1.1 * slow["climb at frame 48"] < 1.1 * middle["climb at frame 48"] / 1.1 or \
            quick["climb at frame 48"] < 1.1 * middle["climb at frame 48"]:
        problems.append("the climb doesn't follow Rise by at least a tenth a step")
    return P.verdict(problems, differs), dict(seen, problems=problems, differs=differs)


@step("p", 60, "the padding is wide enough: with twice as much the smoke is the same")
def padding(run):
    """Fast air in the middle may cross more than the padding in a frame. What counts is whether anything is cut off."""
    _made, home, nodes = run.make()
    ours = nodes["solver"].parm("resize_padding").eval()
    home.destroy()
    runs = {f"{by:g} times": trial(run, f"{by:g} times", coarse=1.0, last=48, resize_padding=by * ours) for by in (0.5, 1.0, 2.0)}
    seen, problems = rows(run, runs, "smoke", "top", "climb", "swirl", "seconds")
    run.seen["padding"] = ours
    half, one, two = seen.values()
    away = run.seen["away from twice as much"] = {
        name: {k: round(row[k] / two[k] - 1, 4) if two[k] else None for k in ("smoke", "top", "climb", "swirl")}
        for name, row in (("half", half), ("ours", one))}
    differs = [f"with twice the padding {k} is another by {v:.1%}" for k, v in away["ours"].items() if v is not None and abs(v) > 0.03]
    return P.verdict(problems, differs), dict(run.seen, problems=problems, differs=differs)


@step("h", 45, "smoke stops climbing as it cools: at Cooling 0.25 it still climbs when at 1 it has slowed")
def cooling(run):
    runs = {f"cooling {v:g}": trial(run, f"cooling {v:g}", last=36, until=8, tempcooling=v, **PLAIN) for v in (0.25, 1.0)}
    problems = []
    slow, fast = ([f.get("climb") or 0.0 for f in frames] for frames in runs.values())
    last = max(4, early(*runs.values()).stop)
    ends = {name: sum(c[last - 4:last]) / 4 for name, c in (("slow", slow), ("fast", fast))}
    run.seen.update({"climb over the last frames": ends, "best climb": {"slow": max(slow[:last]), "fast": max(fast[:last])}})
    if last < 20:
        problems.append("the smoke reaches the limit too early to compare")
    if ends["fast"] > 0.9 * max(fast[:last]):
        problems.append("the smoke that cools quickly has not slowed")
    if ends["slow"] <= 1.1 * ends["fast"]:
        problems.append("the smoke that cools slowly doesn't climb faster at the end")
    return P.verdict(problems), dict(run.seen, problems=problems)


@step("i", 25, "heat lifts it: with temperature at 0 the smoke barely climbs")
def heat(run):
    plain = dict(PLAIN, buoyancylift=1.0)
    runs = {"with heat": trial(run, "with heat", **plain), "without": trial(run, "without", source_vscale2=0.0, **plain)}
    seen, problems = rows(run, runs, "climb", "top")
    if seen["with heat"]["climb"] <= 0 or seen["without"]["climb"] > 0.1 * seen["with heat"]["climb"]:
        problems.append("the climbing speeds don't tell the two apart")
    return P.verdict(problems), dict(run.seen, problems=problems)


@step("j", 90, "what half the voxel size costs, twice over (reported as measured)")
def cost(run):
    def active(nodes):
        held = memory()
        nodes["solver"].parm("conv_vdb").set(1)
        return {"fields": (kinds(nodes["solver"]) or {}).get("fields"), "memory in MB": held}

    out = {}
    for name, coarse in (("large voxels", COARSE), ("half that", COARSE / 2), ("a quarter", COARSE / 4)):
        frames, more = trial(run, name, last=16, coarse=coarse, then=active, **PLAIN)
        out[name] = {"seconds": round(sum(f["seconds"] for f in frames), 2), "climb": mean(frames, "climb", range(6, 16)),
                     "voxels with smoke": frames[-1]["voxels"], "grid": frames[-1].get("size"), **more}
    each = list(out.values())
    run.seen.update(out, times=[{k: round(small[k] / big[k], 2) if big[k] else None for k in ("seconds", "climb", "voxels with smoke")}
                                for big, small in zip(each, each[1:])])
    return P.verdict([] if all(one["voxels with smoke"] for one in each) else ["no smoke"]), run.seen


@step("k", 75, "smoke stays where its source is at two sizes and inside its box, and with Rise set as the size note says it moves alike")
def sizes(run):
    """The same Rise makes small smoke quicker for its size. That is gravity, not a fault. The note names the Rise that evens it out."""
    seen, problems, differs, pace = run.seen, [], [], {}
    seen.update(problems=problems, differs=differs)
    ours = run.cloth.CONTROLS_AT_START["rise"]
    for name, scale, at in (("crate", 1.0, (6.0, 0.0, 6.0)), ("kettle", 0.25, (3.0, 0.9, -1.0)), ("doorway", 2.0, (-4.0, 0.0, 2.0))):
        obj, _node = P.mesh(run, name, "sphere", type="polymesh", rad=(0.5, 0.5, 0.5), t=(0.0, 0.5, 0.0))
        obj.parmTuple("t").set(at)
        obj.parm("scale").set(scale)

        def place(nodes):
            middle = nodes["rasterize"].geometry().boundingBox().center()
            return [middle[0] - at[0], middle[1] - at[1] - 0.5 * scale, middle[2] - at[2]]
        for way, value in (("our Rise", ours), ("Rise by the note", ours * scale)):
            frames, off = trial(run, f"{name}, {way}", source=f"/obj/{name}", then=place, last=48, buoyancylift=value)
            hit = next((f["frame"] for f in frames if f.get("at the limit")), None)
            pace[name, way] = mean(frames, "climb", range(6, 24)) / scale
            seen[f"{name}, {way}, more"] = {"off its place by": off, "climbs, in its own sizes a second": pace[name, way],
                                            "hits the box at frame": hit, "highest, in its own sizes": max((f.get("top") or 0) - at[1] for f in frames) / scale}
            if not frames[-1]["smoke"] or pace[name, way] <= 0:
                problems.append(f"{name}, {way}: no smoke that climbs")
            if max(map(abs, off)) > 0.1 * scale:
                problems.append(f"{name}, {way}: the smoke isn't where the source is")
            if hit:
                differs.append(f"{name}, {way}: reaches the limit box at frame {hit}")
    one = pace["crate", "our Rise"]
    for name in ("kettle", "doorway"):
        even = pace[name, "Rise by the note"] / one if one > 0 else 0.0
        seen[f"{name} against the crate"] = {"our Rise": pace[name, "our Rise"] / one if one > 0 else None, "Rise by the note": even}
        if not 0.85 < even < 1.15:
            differs.append(f"{name}: with the note's Rise it climbs {even:.2g} times as fast for its size as the crate")
    return P.verdict(problems, differs), seen


@step("l", 20, "the values SideFX's own smoke tools set are ours too")
def tools(run):
    """Values only. The Solver's own Quick Setup is pressed on a bare node, and tool scripts are read, not run."""
    hou, seen, differs = run.hou, run.seen, []
    seen["differs"] = differs
    _made, home, nodes = run.make()
    ours = [nodes[r] for r in ("solver", "points", "rasterize", "look")] + [home.node("uneven_heat")]
    theirs = {}
    try:
        bare = home.createNode(nodes["solver"].type().name(), "bare")
        def values_of(node):
            return {p.name(): p.evalAsString() for parms in node.parmTuples() for p in parms}
        before = values_of(bare)
        try:
            bare.parm("quicksetup").set("initsmoke")
            bare.parm("quicksetup").pressButton()
        except Exception as error:  # noqa: BLE001 -- noted, and the tool scripts are still read
            run.note(f"Quick Setup's smoke raised {type(error).__name__}: {error}")
        theirs["Quick Setup, smoke"] = {k: v for k, v in values_of(bare).items() if before.get(k) != v and k != "quicksetup"}
        for name, text in P.tool_scripts(hou, "billow", "pyrosolver", "billow").items():
            if "billow" in (name + text).lower():
                theirs[name] = {k: P.worked_out(text, v)[0] for k, v in P.settings_in(text).items()}
        for name, values in theirs.items():
            seen[name] = {}
            for key, value in values.items():
                mine = next((n.parm(key).evalAsString() for n in ours if n.parm(key) is not None), None)
                seen[name][key] = {"theirs": value, "ours": mine}
                same = mine == value or P.as_number(mine or "") is not None and P.as_number(mine) == P.as_number(value)
                if mine is not None and not same:
                    differs.append(f"{name}: {key} is {value} there and {mine} here")
    finally:
        home.destroy()
    if not any(theirs.values()):
        differs.append("no smoke tool that sets values was found")
    return P.verdict([], differs), seen


@step("m", 100, "a File Cache through cache_control asks first, writes, and loads the same smoke back")
def cached(run):
    _made, _home, nodes = run.make()
    live, seen = {}, run.seen

    def read(node):
        return {name: grid.a.copy() for name, grid in grids(node).items()}

    def apart(want, got):
        if set(want) != set(got) or any(want[k].shape != got[k].shape for k in want) or not want:
            return f"{({k: v.shape for k, v in got.items()})}, not {({k: v.shape for k, v in want.items()})}"
        return max(float(np.abs(want[k] - got[k]).max()) for k in want)
    for frame in range(1, P.CACHE_FRAMES + 1):
        run.in_time()
        run.hou.setFrame(frame)
        live[frame] = read(nodes["cache"])
    run.hou.hipFile.save()
    problems, seen["filecache"] = P.write_and_load(run, nodes["cache"], live, read, apart, outputs=(0,))
    problems += P.troubles(nodes)
    return P.verdict(problems), dict(seen, problems=problems)


def main(argv=None, setup=None, steps=None, name="pyro_probe") -> int:
    """Run the steps. scripts/fire_probe.py passes its own setup and steps."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path, required=True, help="the JSON file to write")
    parser.add_argument("--only", default="", help="some steps only, as a,e")
    args = parser.parse_args(argv)
    import hou  # noqa: PLC0415 -- only inside hython
    if setup is None:
        from synapse.sims import pyro as setup  # noqa: PLC0415
    build = hou.applicationVersionString()
    why_not = P.refusal(hou) if build == P.BUILD else f"This is Houdini {build}. The probe is for {P.BUILD}."
    if why_not:
        print(why_not)
        return 2
    only = tuple(p.strip() for p in args.only.split(",") if p.strip())
    data = P.measure(hou, setup, args.out.resolve(), only, steps=steps or STEPS, kind=Run, name=name)
    if not data["steps"]:
        return 2
    summary = data["summary"]
    print(json.dumps(summary))
    print(f"wrote {args.out}")
    return 1 if summary["failed"] or summary["skipped"] or not summary["ok"] + summary["differ"] else 0


if __name__ == "__main__":
    sys.exit(main())
