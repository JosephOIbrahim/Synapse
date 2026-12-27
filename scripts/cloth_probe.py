"""Measure, in real Houdini 22.0.508, what the Vellum cloth code had to guess.

    hython scripts/cloth_probe.py --out cloth_probe.json

No window and no rendering. It runs only in a hython with an empty scene and a user folder of its own
(HOUDINI_USER_PREF_DIR), saves its scene and one small cache into a temporary folder beside the JSON
file and deletes that at the end. The steps run in the order they stand here, the ones that decide most
first. A step's time limit is looked at between frames; the whole run ends after HARD_LIMIT seconds
even in the middle of a cook. The JSON file is written after every step and every simulation, so a
crash keeps what was found. Judge a run by that file and not by its exit code: Houdini 22.0.508 can crash as a
script ends it, after everything is written. Each step says ok, differ (it works, but not as the code assumed) or failed,
with the numbers. The exit code is 0 only when nothing failed or was skipped. ``--only a,g`` runs some
steps. With HOUDINI_OCL_DEVICETYPE=CPU it stops at once when the session isn't on the processor, since
the graphics card may be in use.
"""
from __future__ import annotations

import argparse
import contextlib
import ctypes
import faulthandler
import importlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from synapse.sims import cache_control as CC  # noqa: E402
from synapse.sims import cache_job as J  # noqa: E402
from synapse.sims import cloth as C  # noqa: E402
from synapse.sims import cloth_check as K  # noqa: E402
from synapse.sims import h22_recipes as R  # noqa: E402
from synapse.sims import qc as Q  # noqa: E402
from synapse.sims import receipt as RC  # noqa: E402

BUILD = "22.0.508"
HARD_LIMIT = 470.0          # seconds, whatever the run is doing
LAST_RESORT = 15.0          # later still, for a Houdini call that lets no other thread run
FRAMES, MARKS, RUNS = 48, (12, 24, 48), 3
BALL, RADIUS = (0.0, 0.5, 0.0), 0.5            # the test scene's ball, and step k's
CACHE_FRAMES = 8
BEND_FORMULA = "int(round(-4 - math.log10(scale)))"     # SideFX's Configure Cloth; ours is cloth._bend_power
STEPS: list = []            # (letter, seconds, what is expected, function)


class OutOfTime(Exception):
    """This step used up its seconds."""


def step(letter, seconds, expected):
    def mark(function):
        STEPS.append((letter, seconds, expected, function))
        return function
    return mark


# == the run ======================================================================================

class Run:
    """The JSON file, the time limits and the few Houdini calls every step needs."""

    ROLES = ("constraints", "solver", "cache")      # the nodes make() names that the steps use

    def __init__(self, hou, cloth, out: Path, work: str):
        self.hou, self.cloth, self.out, self.work = hou, cloth, out, work
        self.begun, self.end, self.lock, self.closed = time.monotonic(), 0.0, threading.Lock(), False
        self.kept = {}                          # what one step leaves for a later one
        self.seen = {}                          # what this step found so far; it is in the file already
        self.data = {"build": "", "ended": "still running", "seconds": 0.0, "opencl": {}, "notes": [], "steps": []}

    def write(self, ended="", last=False):
        with self.lock:
            if self.closed:
                return
            self.closed = last
            self.data["seconds"] = round(time.monotonic() - self.begun, 1)
            self.data["ended"] = ended or self.data["ended"]
            self.data["summary"] = {s: [i["step"] for i in self.data["steps"] if i["status"] == s]
                                    for s in ("ok", "differ", "failed", "skipped", "running")}
            text = json.dumps(self.data, indent=1, default=str)
            clean = RC.redact(json.loads(text), {"<WORK>": self.work, "<REPO>": str(ROOT),
                                                 "<HOME>": os.path.expanduser("~")})
            part = self.out.with_name(self.out.name + ".part")
            part.write_text(json.dumps(clean, indent=1) + "\n", encoding="utf-8")
            for wait in (0.2, 0.5, 1.0, 0.0):   # never half written; a virus scanner may hold the file for a moment
                try:
                    os.replace(part, self.out)
                    break
                except PermissionError:
                    if not wait:
                        print(f"{self.out} could not be replaced; the newest answers are in {part}", flush=True)
                    time.sleep(wait)

    def note(self, text):
        print(text, flush=True)
        if text not in self.data["notes"]:
            self.data["notes"].append(text)

    def in_time(self):
        if time.monotonic() > self.end:
            raise OutOfTime

    def make(self, **kwargs):
        self.hou.setFrame(1)                    # past the start frame make() leaves the cloth hidden
        made = self.cloth.make(self.hou, **kwargs)
        home = self.node(made["home"])
        return made, home, {role: self.node(made[role], home) for role in self.ROLES}

    def node(self, value, home=None):
        if value is None or hasattr(value, "path"):
            return value
        return self.hou.node(value) or (home.node(value) if home is not None else None)

    def reset(self, solver):
        """Reset Simulation. Its script may ask which keys are held, or may not run without a window."""
        for keys in ((), ({"ctrl": False, "shift": False, "alt": False, "cmd": False},)):
            try:
                return solver.parm("resimulate").pressButton(*keys)
            except Exception as error:  # noqa: BLE001 -- noted, and there is another way
                self.note(f"Reset Simulation{' with its keys' if keys else ''} raised {type(error).__name__}: {error}")
        passes = solver.parm("niter")
        before = passes.eval()
        passes.set(before + 1)                  # Automatic Resimulation is on, so a change starts it over
        passes.set(before)

    def play(self, nodes, last, first=1, at=None):
        """Cook frame by frame from a fresh reset. Gives the seconds each frame took."""
        self.reset(nodes["solver"])
        seconds = []
        for frame in range(first, last + 1):
            self.in_time()
            begun = time.perf_counter()
            self.hou.setFrame(frame)
            nodes["cache"].geometry()
            seconds.append(round(time.perf_counter() - begun, 3))
            if at is not None:
                at(frame)
        return seconds


def places(node, output=0):
    geo = node.geometry(output)
    return [] if geo is None else Q.vectors_from_flat(geo.pointFloatAttribValues("P"))


def holds(node, output):
    """What one output carries: counts, attributes and groups."""
    geo = node.geometry(output)
    if geo is None:
        return None
    return {"points": geo.intrinsicValue("pointcount"), "prims": geo.intrinsicValue("primitivecount"),
            "point": sorted(a.name() for a in geo.pointAttribs()), "prim": sorted(a.name() for a in geo.primAttribs()),
            "vertex": sorted(a.name() for a in geo.vertexAttribs()),
            "detail": sorted(a.name() for a in geo.globalAttribs()),
            "point groups": sorted(g.name() for g in geo.pointGroups())}


def says(rows):
    return [f"{r['name']}, {r['state']}: {r['says']}" for r in rows]


def troubles(nodes):
    return [f"{n.name()}: {' '.join(n.errors())[:300]}" for n in nodes.values() if n is not None and n.errors()]


class Cooked:
    """A node that never says it needs to cook, so that the check can be graded when needsToCook() can't be trusted."""

    def __init__(self, node):
        self.node_itself = node

    def __getattr__(self, name):
        return getattr(self.node_itself, name)

    def needsToCook(self):
        return False


class CookedHome(Cooked):
    def node(self, path):
        found = self.node_itself.node(path)
        return None if found is None else Cooked(found)


def graded(run, home, nodes):
    """(the check's rows, problems). The rows come also when the check itself would refuse to read."""
    read, problems = K.sample(home, run.hou), []
    if read.get("needs_cook"):
        dirty = [k for k, n in nodes.items() if n.needsToCook()]
        problems.append(f"the check would not read this cooked frame: needsToCook() is True on {dirty}, "
                        f"hidden is {bool(read.get('hidden'))}")
        read = K.sample(CookedHome(home), run.hou)
    if read.get("needs_cook") or read.get("missing"):
        return [], problems + [f"nothing could be checked: {read}"]
    rows = K.judge(read)
    return rows, problems + [f"{r['name']} {r['says']}" for r in rows if r["state"] == "failed"]


def on_the_ball(points):
    """(numbers, problems): the cloth lies on top of the ball, hangs down its sides and is not in it."""
    if not points:
        return {}, ["there is no cloth"]
    top = (BALL[0], BALL[1] + RADIUS, BALL[2])
    seen = {"nearest to the ball's top": min(math.dist(p, top) for p in points),
            "nearest to the ball's center": min(math.dist(p, BALL) for p in points),
            "highest": max(p[1] for p in points), "lowest": min(p[1] for p in points)}
    problems = []
    if seen["nearest to the ball's top"] > 0.1 or seen["highest"] > top[1] + 0.1:
        problems.append("the cloth doesn't lie on top of the ball")
    if seen["lowest"] > top[1] - 0.4:
        problems.append("the cloth doesn't hang down the ball's sides")
    if seen["nearest to the ball's center"] < RADIUS - 0.02:
        problems.append("the cloth is in the ball")
    return seen, problems


def verdict(problems, differs=()):
    return "failed" if problems else "differ" if differs else "ok"


def drift(before, after, numbers):
    return max((math.dist(before[n], after[n]) for n in numbers), default=0.0)


def fall(before, after, numbers):
    """How far these points went down on average, in the world's up."""
    numbers = list(numbers)
    return sum(before[n][1] - after[n][1] for n in numbers) / max(1, len(numbers))


def mesh(run, name, kind, wrangle="", after=None, **parms):
    """A small source object. Gives the object and its display node."""
    hou = run.hou
    obj = hou.node("/obj").createNode("geo", name)
    node = obj.createNode(kind, "shape")
    for key, value in parms.items():
        (node.parmTuple(key) if isinstance(value, tuple) else node.parm(key)).set(value)
    if wrangle:
        code = obj.createNode("attribwrangle", "marks")
        code.setInput(0, node)
        code.parm("snippet").set(wrangle)
        node = code
    if after:
        moved = obj.createNode("xform", "moves")
        moved.setInput(0, node)
        moved.parm("ty").setExpression(after)
        node = moved
    node.setDisplayFlag(True)
    node.setRenderFlag(True)
    return obj, node


def facts(home):
    """What make wrote down about the cloth."""
    return json.loads(home.userData(K.USER_DATA) or "{}")


def group_numbers(node, name):
    group = node.geometry().findPointGroup(name)
    return [] if group is None else [p.number() for p in group.points()]


# == the steps ====================================================================================

def simulate(run, label, number, made, home, nodes):
    """One simulation of all frames, checked on the way. Gives (its numbers, its problems, the last points)."""
    one, problems = {"cloth": label, "run": number, "checks": {}}, []
    run.seen.setdefault("runs", []).append(one)

    def look(frame):
        if frame in MARKS:
            rows, wrong = graded(run, home, nodes)
            one["checks"][frame] = says(rows)
            problems.extend(f"{label}, run {number}, frame {frame}: {w}" for w in wrong)

    begun, seconds, end = time.monotonic(), None, []
    try:
        seconds = run.play(nodes, FRAMES, at=look)
    except OutOfTime:
        problems.append(f"{label}: out of time in run {number} at frame {run.hou.frame():g}")
    one["seconds"] = round(time.monotonic() - begun, 1)
    problems += [f"{label}, run {number}: {t}" for t in troubles(nodes)]
    if seconds:
        one["seconds per frame"] = {"mean": round(sum(seconds) / len(seconds), 3), "worst": max(seconds),
                                    "first": seconds[0], "all": round(sum(seconds), 1)}
        end = places(nodes["cache"])
        one["on the ball at the end"], wrong = on_the_ball(end)
        problems += [f"{label}, run {number}: {w}" for w in wrong]
    run.write()
    return one, problems, end


@step("b", 25, "distance prims carry stiffness 1e10 and bend prims 1e-4; solver and cache give cloth, constraints and collider; "
               "a flat sheet falls without pushing itself apart")
def authored(run):
    made, home, nodes = run.kept["test scene"] = run.make()
    seen, problems, differs = run.seen, [], []
    seen.update(problems=problems, differs=differs, substeps=nodes["solver"].evalParm("substeps"),
                niter=nodes["solver"].evalParm("niter"), notes=made.get("notes"))
    begun = time.perf_counter()
    first = places(nodes["cache"])
    seen["seconds of frame 1"] = round(time.perf_counter() - begun, 2)
    run.write()
    run.hou.setFrame(2)
    begun = time.perf_counter()
    now = places(nodes["cache"])
    seen["seconds of frame 2"] = round(time.perf_counter() - begun, 2)
    problems += troubles(nodes)
    for role in ("solver", "cache"):            # before anything else is read
        node, begun = nodes[role], time.perf_counter()
        dirty, before = node.needsToCook(), node.cookCount()
        node.geometry(1)
        seen[f"{role} after a cook"] = {"needsToCook": dirty, "after reading output 1": node.needsToCook(),
                                        "cooks added by reading output 1": node.cookCount() - before,
                                        "seconds": round(time.perf_counter() - begun, 4)}
        if dirty:
            problems.append(f"{role}: needsToCook() is True right after a cook, so the check would never read it")
    if len(first) != len(now) or not now:
        problems.append(f"{len(first)} points at frame 1 and {len(now)} at frame 2")
    else:                                       # the ball is 10 cm below, so nothing but the cloth itself can push it
        sizes = nodes["constraints"].geometry().pointFloatAttribValues("pscale")
        thick = max(sizes)
        sideways = max(math.hypot(a[0] - b[0], a[2] - b[2]) for a, b in zip(first, now))
        seen["frame 2"] = {"thickness": [min(sizes), thick], "thickness make worked out": facts(home).get("thickness"), "moved sideways by": sideways, "went down by": fall(first, now, range(len(now))),
                           "first frame is off the source by": drift(places(nodes["constraints"]), first, range(len(first)))}
        if sideways > thick:
            problems.append("the sheet pushes itself apart as it starts")
        elif sideways > 0.1 * thick:
            differs.append("the sheet moves sideways as it starts")
        if not math.isclose(thick, facts(home)["thickness"], rel_tol=0.05):
            differs.append(f"the cloth's thickness is {thick}, and the check and the ground use {facts(home)['thickness']}")
        if seen["frame 2"]["went down by"] <= 1e-4:
            problems.append("the sheet doesn't fall")
    for role in ("constraints", "solver", "cache"):
        lines, kinds = nodes[role].geometry(1), {}
        if lines is None or lines.findPrimAttrib("type") is None:
            problems.append(f"{role}: no constraint type on its second output")
            continue
        types = lines.primStringAttribValues("type")
        for kind in set(types):
            kinds[kind] = {"prims": types.count(kind)}
        kinds["groups"] = [g.name() for g in lines.primGroups()]
        if role == "constraints" and not {"stretch", "bend"} <= set(kinds["groups"]):
            differs.append(f"the constraint groups stretch and bend are not both there: {kinds['groups']}")
        for name in ("stiffness", "compressstiffness", "restlength", "dampingratio"):
            if lines.findPrimAttrib(name) is None:
                differs.append(f"{role}: no {name} on the constraints")
                continue
            for kind, value in zip(types, lines.primFloatAttribValues(name)):
                lo, hi = kinds[kind].get(name, (value, value))
                kinds[kind][name] = (min(lo, value), max(hi, value))
        seen[f"{role} constraints"] = kinds
        for kind, want in (("distance", 1e10), ("bend", 1e-4)):
            got = kinds.get(kind, {}).get("stiffness")
            if role == "constraints" and (got is None or not all(math.isclose(g, want, rel_tol=0.01) for g in got)):
                differs.append(f"{kind} stiffness is {got}, not {want:g}")
    for role in ("solver", "cache"):
        seen[role] = [holds(nodes[role], output) for output in range(3)]
        for output in ((0, 1, 2) if made.get("collider") else (0, 1)):
            if not (seen[role][output] or {}).get("points"):
                problems.append(f"{role}: output {output} is empty")
    counts = [[(seen[role][n] or {}).get("points") for n in (0, 1)] for role in ("solver", "cache")]
    if counts[0] != counts[1]:
        problems.append(f"the solver gives {counts[0]} points and the cache node {counts[1]}, so it may be packed")
    if seen["solver"][0] and seen["solver"][1]:
        same = seen["solver"][0]["points"] == seen["solver"][1]["points"]
        near = drift(places(nodes["solver"]), places(nodes["solver"], 1), range(seen["solver"][0]["points"])) if same else None
        seen["constraint points"] = {"as many as the cloth's": same, "furthest from the cloth's": near}
        if not same or near > 1e-4:
            differs.append("the constraint stream's points are not the cloth's points at the cloth's places")
    return verdict(problems, differs), seen


@step("a", 110, "the test sheet lands on the ball, hangs down its sides and lies on it at frame 48, with no failed check")
def lands(run):
    made, home, nodes = run.kept["test scene"] = run.kept.get("test scene") or run.make()
    _one, problems, end = simulate(run, "test scene", 1, made, home, nodes)
    run.kept["first end"] = end
    return verdict(problems), dict(run.seen, problems=problems)


@step("i", 20, "a check of a cooked frame takes under 2 seconds and simulates nothing, and it refuses a frame that isn't cooked")
def timing(run):
    seen, problems, differs = run.seen, [], []
    _made, home, nodes = run.kept.get("test scene") or run.make()
    nodes["cache"].geometry()                   # at the frame step a left, which is cooked already
    before = {k: n.cookCount() for k, n in nodes.items()}
    begun = time.perf_counter()
    answer = K.check(home, run.hou)
    seconds = round(time.perf_counter() - begun, 2)
    added = {k: n.cookCount() - before[k] for k, n in nodes.items()}
    seen.update({"frame": run.hou.frame(), "seconds": seconds, "cooks added": added, "says": answer["says"].splitlines()})
    if not answer["rows"]:
        problems.append("the check read nothing")
    if seconds > 2.0 or any(added.values()):
        differs.append(f"{seconds} s, cooks added {added}")
    run.hou.setFrame(run.hou.frame() + 1)
    if not K.sample(home, run.hou).get("needs_cook"):
        problems.append("a frame that isn't simulated was read")
    return verdict(problems, differs), dict(seen, problems=problems, differs=differs)


def moved_apart(want, got):
    return Q.max_displacement(want, got) if len(got) == len(want) else f"{len(got)} points, not {len(want)}"


def write_and_load(run, node, live, read=places, compare=moved_apart, outputs=(0, 1)):
    """Cache this node through cache_control, load it back and compare with the live solve."""
    hou, seen, path = run.hou, {}, node.path()
    for part in node.parmTuple("f"):
        part.deleteAllKeyframes()
    node.parmTuple("f").set((1.0, float(CACHE_FRAMES), 1.0))
    node.parm("trange").set("normal")
    seen["estimate"] = CC.estimate(path).get("says")
    asked = CC.start(path)
    seen["without a yes"] = asked.get("state")
    begun = time.monotonic()
    reply = CC.start(path, confirmed=True) if asked.get("state") == "needs_yes" else asked
    while reply.get("state") == "running":      # not over until Houdini's cook has closed (cache_job)
        if time.monotonic() > run.end:
            run.note(f"the cache of {path} ran out of time: {reply.get('says')}")
            CC.stop(path)
            while CC.status(path).get("state") == "running" and time.monotonic() < run.end + 10:
                time.sleep(0.5)
            if CC.status(path).get("state") == "running":
                run.note(f"the cache of {path} could not be stopped, so later times are too long")
            raise OutOfTime
        time.sleep(0.5)
        reply = CC.status(path)
    seen.update({"state": reply.get("state"), "says": reply.get("says"), "seconds": round(time.monotonic() - begun, 1)})
    folder = node.evalParm("cachedir")
    files = sorted(os.listdir(folder)) if os.path.isdir(folder) else []
    seen["files"] = {"count": len(files), "first": files[:2], "bytes": sum(os.path.getsize(os.path.join(folder, f)) for f in files)}
    problems = []
    if seen["without a yes"] != "needs_yes":
        problems.append("it did not ask first")
    if seen["state"] != "complete" or len(files) != CACHE_FRAMES:
        problems.append(f"{seen['state']} with {len(files)} of {CACHE_FRAMES} files")
        return problems, seen
    seen["written"] = True
    node.parm("loadfromdisk").set(1)
    apart = {}
    for frame, want in live.items():
        hou.setFrame(frame)
        apart[frame] = compare(want, read(node))
    seen["loaded frames are off the live solve by"] = apart
    seen["loaded outputs"] = [holds(node, output) for output in outputs]
    if not all(isinstance(d, float) and d < 1e-2 for d in apart.values()):
        problems.append("the loaded frames differ from the live solve")
    return problems, seen


@step("g", 120, "the vellumio node caches through cache_control, and the files give the live solve and its constraints "
                "back, so that the check can read them")
def cached(run):
    made, home, nodes = run.make()
    live = {}
    run.play(nodes, CACHE_FRAMES, at=lambda f: live.update({f: places(nodes["cache"])}))
    lines = (holds(nodes["cache"], 1) or {}).get("prims")
    run.hou.hipFile.save()
    seen = run.seen
    try:
        problems, seen["vellumio"] = write_and_load(run, nodes["cache"], live)
        problems += troubles(nodes)
        if not problems:
            before = nodes["solver"].cookCount()
            loaded = (seen["vellumio"]["loaded outputs"][1] or {}).get("prims")
            answer = K.check(home, run.hou)
            seen["check on the loaded cache"] = answer["says"].splitlines()
            states = {r["name"]: r["state"] for r in answer["rows"]}
            if loaded != lines:
                problems.append(f"{loaded} constraints came back from disk, not {lines}")
            if states.get("stretch", "not checked") == "not checked" or "failed" in states.values():
                problems.append(f"the check on the loaded cache says {states or answer['says']}")
            if nodes["solver"].cookCount() != before:
                problems.append("checking the loaded cache cooked the solver")
    except OutOfTime:
        raise
    except Exception as error:  # noqa: BLE001 -- reported, and the other node gets its turn
        traceback.print_exc()
        problems, seen["vellumio stopped at"] = [f"{type(error).__name__}: {error}"], traceback.format_exc(limit=3)
    seen["vellumio problems"] = problems
    if not problems:
        return "ok", dict(seen, worked="vellumio::2.0")
    if seen.get("vellumio", {}).get("written"):     # so File Cache would answer nothing new
        return "failed", dict(seen, worked="vellumio::2.0 writes, but what it loads is not the live cloth")
    nodes["cache"].parm("loadfromdisk").set(0)
    made = R.cache_sim_versioned(nodes["solver"], name="plain_cache", frame_range=(1, CACHE_FRAMES), rewire_outputs=False)
    other, seen["filecache"] = write_and_load(run, run.hou.node(made["cache_node"]), live)
    seen.update({"filecache problems": other, "worked": "neither" if other else "filecache::2.0"})
    return verdict(other, problems), seen


@step("c", 30, "a turned and scaled object keeps its place in the world, its top is held and the rest goes down")
def turned(run):
    obj, node = mesh(run, "probe_turned", "grid", orient="xy", size=(1.0, 1.0), rows=31, cols=31)
    for name, value in (("t", (0.5, 3.0, -1.0)), ("r", (20.0, 40.0, 0.0)), ("s", (2.0, 1.0, 1.0))):
        obj.parmTuple(name).set(value)
    made, home, nodes = run.make(source="/obj/probe_turned", pin="top")
    turn = obj.worldTransform()
    world = [tuple(run.hou.Vector3(p) * turn) for p in places(node)]
    start = places(nodes["constraints"])
    run.play(nodes, 12)
    now = places(nodes["cache"])
    top, low = max(p[1] for p in start), min(p[1] for p in start)
    pinned = [n for n, p in enumerate(start) if p[1] >= top - 0.02 * (top - low)]
    free = sorted(set(range(len(start))) - set(pinned))
    seen = {"furthest from its place in the world at the start": drift(world, start, range(min(len(world), len(start)))),
            "pinned": len(pinned), "make said": made.get("pinned"), "pinned points moved by": drift(start, now, pinned),
            "others went down by": fall(start, now, free), "lowest before and after": [low, min(p[1] for p in now)],
            "notes": made.get("notes"), "errors": troubles(nodes)}
    problems = list(seen["errors"])
    if len(world) == len(start) and seen["furthest from its place in the world at the start"] > 1e-3:
        problems.append("the cloth doesn't start where the object is")
    if not pinned or seen["pinned points moved by"] > 1e-3:
        problems.append("pinned points moved")
    if seen["others went down by"] <= 0.001:
        problems.append("the cloth didn't fall")
    differs = [] if made.get("pinned") == len(pinned) else ["make() counts other pins"]
    return verdict(problems, differs), dict(seen, problems=problems, differs=differs)


def between(points, a, b):
    """The numbers of the points on the straight line from one place to another, ends included."""
    whole = math.dist(a, b)
    return [n for n, p in enumerate(points) if math.dist(a, p) + math.dist(p, b) < whole + 1e-6]


@step("d", 60, "a face made finer is held only at the chosen points and on the edge between them, still, moving and "
               "remeshed, and the check fails when the pins spread")
def coarse(run):
    seen, problems, differs = run.seen, [], []
    seen.update(problems=problems, differs=differs)
    mark = "v@uv = set(@P.x, @P.z, 0); if (%s) setpointgroup(0, 'pins', @ptnum, 1);"
    quad = dict(kind="grid", size=(1.0, 1.0), t=(0.0, 2.0, 0.0), rows=2, cols=2)
    disc = dict(kind="circle", type="poly", orient="zx", divs=40, t=(0.0, 2.0, 0.0))
    for name, parms, chosen, moves in (("edge", quad, "@ptnum < 2", None), ("corners", quad, "@ptnum == 0 || @ptnum == 3", None),
                                       ("moving edge", quad, "@ptnum < 2", "($F-1)*0.02"), ("disc", disc, "@ptnum < 2", None)):
        label = name.replace(" ", "_")
        _obj, node = mesh(run, f"probe_{label}", wrangle=mark % chosen, after=moves, **parms)
        run.hou.setFrame(1)                     # the moving one is read where it starts
        before, wanted = places(node), group_numbers(node, "pins")
        made, home, nodes = run.make(source=f"/obj/probe_{label}", pin="group")
        start, carried = places(nodes["constraints"]), group_numbers(nodes["constraints"], "pins")
        ends = [before[n] for n in wanted]
        right = between(start, *ends) if name != "corners" else [n for n, p in enumerate(start) if min(math.dist(p, e) for e in ends) < 1e-5]
        run.play(nodes, 12)
        now, rise = places(nodes["cache"]), 0.02 * 11 if moves else 0.0
        off = max((math.dist((start[n][0], start[n][1] + rise, start[n][2]), now[n]) for n in carried), default=None)
        answer = K.check(home, run.hou)
        row = next((r for r in answer["rows"] if r["name"] == "pins"), None)
        carries = holds(nodes["constraints"], 0)
        one = seen[name] = {
            "points": [len(before), len(start)], "chosen": wanted, "held": len(carried), "should be held": len(right),
            "make expected": facts(home).get("pins"), "held wrongly": sorted(set(carried) - set(right))[:10],
            "not held": sorted(set(right) - set(carried))[:10], "pins away from where they belong at frame 12": off,
            "others went down by": fall(start, now, set(range(len(start))) - set(carried)),
            "uv": [k for k in ("point", "vertex") if "uv" in carries[k]], "left behind": "synapse_pin" in carries["point"],
            "check": says(answer["rows"]) or answer["says"], "notes": made.get("notes")}
        run.write()
        problems += [f"{name}: {e}" for e in troubles(nodes)]
        if len(start) <= len(before):
            problems.append(f"{name}: the face was not made finer")
        if not carried or set(carried) != set(right):
            problems.append(f"{name}: {len(carried)} points are held, not the {len(right)} that should be")
        if off is None or off > 2e-3:
            problems.append(f"{name}: pins are away from where they belong")
        if one["others went down by"] <= 0.001:
            problems.append(f"{name}: the cloth didn't fall")
        if row is None or row["state"] != "passed":
            problems.append(f"{name}: the check doesn't pass the pins: {row}")
        if not one["uv"]:
            problems.append(f"{name}: uv is gone")
        if one["left behind"]:
            differs.append(f"{name}: the helper attribute is still on the cloth")
        if name == "edge":                      # the fault of the first run, brought back on purpose
            home.node("keep_pins").bypass(True)
            run.play(nodes, 2)
            row = next((r for r in K.check(home, run.hou)["rows"] if r["name"] == "pins"), None)
            seen["pins spread on purpose"] = {"held": len(group_numbers(nodes["constraints"], "pins")), "check": row}
            if row is None or row["state"] != "failed":
                problems.append(f"the check doesn't fail when the pins spread: {row}")
    return verdict(problems, differs), seen


@step("e", 20, "a cloth pinned by its point group holds exactly those points")
def by_group(run):
    _obj, node = mesh(run, "probe_group", "grid", size=(1.0, 1.0), t=(0.0, 2.0, 0.0), rows=30, cols=30,
                      wrangle="if (@ptnum % 30 == 0) setpointgroup(0, 'pins', @ptnum, 1);")
    wanted = group_numbers(node, "pins")
    made, _home, nodes = run.make(source="/obj/probe_group", pin="group")
    start = places(nodes["constraints"])
    run.play(nodes, 12)
    now, free = places(nodes["cache"]), sorted(set(range(len(start))) - set(wanted))
    still = [n for n in range(len(start)) if math.dist(start[n], now[n]) < 1e-5]
    seen = {"pins": len(wanted), "make said": made.get("pinned"), "pins moved by": drift(start, now, wanted),
            "points that held still": len(still), "others went down by": fall(start, now, free), "notes": made.get("notes")}
    problems = troubles(nodes)
    if not wanted or seen["pins moved by"] > 1e-4:
        problems.append("the pins moved")
    if seen["others went down by"] <= 0.001:
        problems.append("the cloth didn't fall")
    differs = [] if made.get("pinned") == len(wanted) == len(still) else ["other points are held than the group's"]
    return verdict(problems, differs), dict(seen, problems=problems, differs=differs)


@step("f", 20, "a face with 40 corners is remeshed and still has its uv")
def many_sided(run):
    mesh(run, "probe_disc", "circle", type="poly", orient="zx", divs=40, t=(0.0, 1.0, 0.0),
         wrangle="v@uv = set(@P.x, @P.z, 0);")
    made, home, nodes = run.make(source="/obj/probe_disc")
    carries = holds(nodes["constraints"], 0)
    seen = {"nodes": sorted(n.type().name() for n in home.children()), "points": carries["points"],
            "point attributes": carries["point"], "vertex attributes": carries["vertex"], "notes": made.get("notes")}
    run.play(nodes, 4)
    problems, differs = troubles(nodes), []
    if carries["points"] < 200:
        problems.append("the mesh stayed coarse")
    if not any(n.startswith("remesh") for n in seen["nodes"]):
        differs.append("no remesh node was used")
    if "uv" not in carries["point"] + carries["vertex"]:
        differs.append("uv did not survive")
    return verdict(problems, differs), dict(seen, problems=problems, differs=differs)


SETS = re.compile(r"""parm(?:Tuple)?\(\s*['"](\w+)['"]\s*\)\s*\.set\(\s*([^()\n]{1,60}|\([^()\n]{1,60}\))\s*\)"""
                  r"""|opparm\s+\S+\s+(\w+)\s+\(\s*([^)\n]{1,60}?)\s*\)"""
                  r"""|['"](\w+)['"]\s*:\s*(['"]?[-\w.]+['"]?)""")


def settings_in(script):
    """Only the parameter names and values a tool script sets, not the script."""
    found = {}
    for a, x, b, y, c, z in SETS.findall(script):
        found[a or b or c] = (x or y or z).strip().strip("'\"")
    return found


def as_number(text):
    try:
        return round(float(text), 9)
    except ValueError:
        return None


def worked_out(script, value):
    """The values a tool script gives a variable it then sets a parameter to, [value] for a plain one."""
    if not value.isidentifier() or value in ("True", "False"):
        return [value]
    return [v.strip().strip("'\"") for v in re.findall(rf"(?m)\b{value}\s*=(?!=)\s*([^#\n]{{1,80}})", script)] or [value]


def tool_scripts(hou, word="vellum", base="vellumconstraints", about="cloth"):
    """name -> script text of the tools that make ``base``, and of the functions about it in the modules they call."""
    out = {}
    try:
        for name, tool in hou.shelves.tools().items():
            if word in name.lower():
                out[f"tool {name}"] = tool.script()
    except Exception as error:  # noqa: BLE001 -- shelves may not load without a window
        print(f"shelf tools not read: {error}", flush=True)
    kind = hou.nodeType(hou.sopNodeTypeCategory(), R.resolve_type("Sop", base, hou))
    definition = kind.definition()
    for name, section in (definition.sections() if definition else {}).items():
        if name.endswith(".shelf"):
            for tool in re.findall(r"<tool\b.*?</tool>", section.contents(), re.S):
                label = re.search(r'label="([^"]*)"', tool)
                out[f"asset {label.group(1) if label else name}"] = tool
    for text in list(out.values()):
        for module in set(re.findall(r"(?:import|from)\s+(\w*(?:vellum|pyro|dop|sop)\w*tool\w*)", text)):
            try:
                source = Path(importlib.import_module(module).__file__).read_text(encoding="utf-8", errors="replace")
            except Exception as error:  # noqa: BLE001 -- a module we can't read is just not compared
                print(f"module {module} not read: {error}", flush=True)
                continue
            for part in re.split(r"(?m)^(?=def )", source):
                if word in part.lower() and about in part.lower():
                    out[f"module {module}, {part.split('(')[0].replace('def ', '').strip()[:60]}"] = part
    return out


@step("h", 15, "SideFX's own cloth tool sets the same values as ours")
def shelf_tool(run):
    _made, _home, nodes = run.kept.get("test scene") or run.make()
    ours, seen, differs = nodes["constraints"], {}, []
    for name, text in tool_scripts(run.hou).items():
        values = {k: v for k, v in settings_in(text).items() if ours.parm(k) is not None}
        if "cloth" not in (name + " ".join(values.values())).lower() or not values:
            continue
        rows = seen[name] = {}
        for key, value in values.items():
            mine, theirs = ours.parm(key).evalAsString(), worked_out(text, value)
            theirs = [C._bend_power(run.hou) if v == BEND_FORMULA else v for v in theirs]
            rows[key] = {"theirs": theirs, "ours": mine}
            same = {"True": ("on", "1"), "False": ("off", "0")}
            if not any(mine == v or mine in same.get(v, ()) or as_number(mine) is not None and as_number(mine) == as_number(v) for v in theirs):
                differs.append(f"{name}: {key} is {theirs} there and {mine} here")
        rows["scale"] = re.findall(r"(?m)^\s*(scale\s*=[^#\n]{1,120})", text)[:5]
        rows["values it works out"] = re.findall(r"(?m)^\s*(\w*(?:bend|stretch|compress|thick)\w*)\s*=\s*([^#\n]{1,80})", text)[:20]
    if not seen:
        return "differ", {"found": sorted(tool_scripts(run.hou))[:40], "differs": ["no cloth tool that sets values was found"]}
    return verdict([], differs), dict(seen, differs=differs)


@step("j", 10, "the inside test finds the points inside a ball and no others")
def inside_a_ball(run):
    _obj, ball = mesh(run, "probe_round", "sphere", type="polymesh", rad=(1.0, 1.0, 1.0), rows=25, cols=48)
    ball.geometry()
    dice = random.Random(1)
    points = [tuple(dice.uniform(-1.2, 1.2) for _ in range(3)) for _ in range(500)]
    begun = time.perf_counter()
    read = K._read_collider(ball, points, 2.4, run.hou)
    seen = {"seconds": round(time.perf_counter() - begun, 3), "why not": read.get("why"), "tested": len(read.get("depths", ()))}
    if "depths" not in read:
        return "failed", dict(seen, problems=["nothing was tested"])
    order = list(range(len(points)))
    random.Random(0).shuffle(order)             # the order _read_collider goes in
    wrong = [n for n, depth in zip(order, read["depths"])
             if abs(math.hypot(*points[n]) - 1.0) > 0.03 and (depth > 0) != (math.hypot(*points[n]) < 1.0)]
    seen.update({"wrong": len(wrong), "deepest": max(read["depths"])})
    return verdict(["points on the wrong side"] if wrong else []), seen


@step("k", 300, "both mesh sizes simulate 48 frames three times, with step a's run, with no failed check at frames 12, 24 and 48")
def repeats(run):
    """What is left of the time goes here. The runs take turns, so a run cut short still has both sizes."""
    mesh(run, "probe_ball", "sphere", type="polymesh", rad=(RADIUS,) * 3, t=BALL, rows=25, cols=48)
    mesh(run, "probe_fine", "grid", size=(1.6, 1.6), t=(0.0, 1.2, 0.0), rows=71, cols=71)
    ends, firsts, seen, problems, differs = {}, {}, run.seen, [], []
    seen.update(problems=problems, differs=differs)
    small, fine = "test scene", "71 by 71 grid"
    if run.kept.get("first end"):
        ends[small] = [run.kept["first end"]]
    cloths = {fine: run.make(source="/obj/probe_fine", collider="/obj/probe_ball"),
              small: run.kept.get(small) or run.make()}
    seen["sizes"] = {k: {"points": m.get("points"), "notes": m.get("notes"), "niter": n["solver"].evalParm("niter")}
                     for k, (m, _h, n) in cloths.items()}
    for _turn in range(RUNS):
        for label, (made, home, nodes) in cloths.items():
            done = ends.setdefault(label, [])
            if len(done) >= RUNS:
                continue
            one, wrong, end = simulate(run, label, len(done) + 1, made, home, nodes)
            problems += wrong
            if not end:
                break                           # out of time
            done.append(end)
            cost = one["seconds per frame"]["all"]
            if cost < 0.2 * firsts.setdefault(label, cost):
                differs.append(f"{label}, run {one['run']} took {cost} s after {firsts[label]} s: it may be the old run from memory")
        else:
            continue
        break
    for label, done in ends.items():
        seen[label] = {"passed": f"{len(done)} of {RUNS} runs reached frame {FRAMES}", "runs end apart by":
                       [round(Q.max_displacement(done[0], e), 5) for e in done[1:] if len(e) == len(done[0])]}
    return verdict(problems, differs), seen


# == start and end ================================================================================

def refusal(hou) -> str:
    """Why this Houdini is not the place to run in, "" when it is."""
    if hou.isUIAvailable():
        return "This Houdini has a window. Run the probe with hython, so that it can't touch a scene you work in."
    if not os.environ.get("HOUDINI_USER_PREF_DIR"):
        return "Set HOUDINI_USER_PREF_DIR to a temporary folder first, so that your own Houdini settings are left alone."
    if not hou.hipFile.isNewFile() or hou.node("/obj").children():
        return "This scene isn't empty. Run the probe in a new hython with no file."
    return ""


def device(hou):
    """The OpenCL device of this session, which decides how fast a cloth is."""
    seen = {"HOUDINI_OCL_DEVICETYPE": os.environ.get("HOUDINI_OCL_DEVICETYPE")}
    for key in ("CL_DEVICE_TYPE", "CL_DEVICE_NAME", "CL_DEVICE_VENDOR"):
        try:
            seen[key] = hou.hscriptExpression(f'ocldeviceinfo("{key}")')
        except Exception as error:  # noqa: BLE001 -- reported as it is
            seen[key] = f"error: {type(error).__name__}: {error}"
            print(f"{key} not read: {error}", flush=True)
    return seen


def wrong_device(seen) -> str:
    """Why this run would use the graphics card though the processor was asked for, "" when it won't."""
    kind = str(seen["CL_DEVICE_TYPE"]).split(".")[0]
    if (seen["HOUDINI_OCL_DEVICETYPE"] or "").upper() != "CPU" or kind == "2":      # 2 is CL_DEVICE_TYPE_CPU
        return ""
    return f"OpenCL was asked to run on the processor, but its device type is {kind!r}, not 2. Nothing was simulated."


def timeline(run):
    """The frame range the cloth is built for. A playbar call may not be there without a window."""
    hou = run.hou
    for call in (lambda: hou.playbar.setFrameRange(1, FRAMES), lambda: hou.playbar.setPlaybackRange(1, FRAMES)):
        try:
            call()
        except Exception as error:  # noqa: BLE001 -- noted, and read back below
            run.note(f"the playbar call raised {type(error).__name__}: {error}")

    def now():
        return [round(float(hou.text.expandString(v))) for v in ("$FSTART", "$FEND")]
    if now() != [1, FRAMES]:
        hou.hscript(f"tset 0 `{FRAMES}/$FPS`")
    run.data["timeline"] = now()


#: A Vellum solver made and cooked by plain Houdini calls, with nothing of SYNAPSE loaded.
BARE = """
import os, sys, hou
home = hou.node("/obj").createNode("geo", "bare")
grid, con, solver = (home.createNode(kind) for kind in ("grid", "vellumconstraints", "vellumsolver"))
con.setInput(0, grid)
solver.setInput(0, con, 0)
solver.setInput(1, con, 1)
for frame in range(1, 7):
    hou.setFrame(frame)
    solver.geometry()
print("cooked", solver.geometry().intrinsicValue("pointcount"), "points, synapse loaded:",
      any(name.split(".")[0] == "synapse" for name in sys.modules), flush=True)
"""
ENDINGS = {"the usual way": "sys.exit(0)", "os._exit, as the first run ended": "os._exit(0)"}


@step("x", 130, "a hython without any of our code, which cooks a Vellum solver, crashes as it ends too")
def endings(run):
    """The first run crashed as it ended, after its results were written. This asks whether that crash is
    Houdini's own. No answer here fails the run: a run is judged by the results in its file, which are written
    before anything ends, and not by its exit code."""
    seen, differs = run.seen, []
    hython = Path(os.environ.get("HFS") or run.hou.text.expandString("$HFS")) / "bin" / ("hython.exe" if os.name == "nt" else "hython")
    script = Path(run.work, "bare_vellum.py")
    crashed = {}
    for way, code in ENDINGS.items():
        script.write_text(BARE + code + "\n", encoding="utf-8")
        child = subprocess.Popen([str(hython), str(script)], text=True, errors="replace", stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"})
        try:
            said, ended = child.communicate(timeout=60)[0], child.returncode
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(child.pid)], check=False)
            child.kill()
            said, ended = child.communicate()[0], "still running after 60 seconds"
        crashed[way] = ended != 0 or "Fatal error" in said
        seen[way] = {"cooked": "cooked" in said and "synapse loaded: False" in said, "exit code": ended, "crashed": crashed[way],
                     "says": [line[:200] for line in said.splitlines() if line.strip()][:30]}
        if not seen[way]["cooked"]:
            differs.append(f"{way}: it didn't cook a cloth without SYNAPSE, so it says nothing about the crash")
        run.write()
    if not any(crashed.values()):
        differs.append("Houdini ended cleanly both times without our code, so the first run's crash is not explained")
    seen["differs"] = differs
    return verdict([], differs), seen


def leave(code):
    """End now, from the time limit, when a cook may still be running. A finished run doesn't come here: in 22.0.508
    a script that just returns ends cleanly, and os._exit crashes, with or without our code (step x of the repeat)."""
    sys.stdout.flush()
    sys.stderr.flush()
    if os.name == "nt":
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.TerminateProcess.argtypes = (ctypes.c_void_p, ctypes.c_uint)
        kernel.TerminateProcess(kernel.GetCurrentProcess(), code)
    os._exit(code)


def end_everything():
    """Ends this process and the background cache it started."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(os.getpid())], check=False)
    leave(3)


def measure(hou, cloth, out: Path, only=(), stop=end_everything, steps=None, kind=Run, name="cloth_probe"):
    """Run ``steps`` (this file's own when None). scripts/pyro_probe.py passes its own, with its kind of Run."""
    work = tempfile.mkdtemp(prefix=name + "_", dir=out.parent)
    run, done = kind(hou, cloth, out, work), threading.Event()

    def watch():
        if not done.wait(HARD_LIMIT):
            try:
                with contextlib.suppress(RuntimeError):     # a step may be adding to its answers just now
                    run.write()
                run.write(f"stopped at the limit of {HARD_LIMIT:g} seconds", last=True)
                print(f"Stopped after {HARD_LIMIT:g} seconds. The answers so far are in {out}", flush=True)
            finally:
                stop()

    try:
        faulthandler.dump_traceback_later(HARD_LIMIT + LAST_RESORT, exit=True, file=sys.__stderr__)
    except (AttributeError, OSError, RuntimeError, ValueError):     # no real stderr to write to
        run.note("The last resort timer could not be set. The other time limit still ends the run.")
    threading.Thread(target=watch, daemon=True).start()
    try:
        run.data.update(build=hou.applicationVersionString(), opencl=device(hou))
        why_not = wrong_device(run.data["opencl"])
        if why_not:
            run.note(why_not)
            run.write(why_not, last=True)
            return run.data
        hou.putenv("HOUDINI_BACKUP_DIR", "backup")      # beside the scene, so in the temporary folder
        hou.hipFile.save(os.path.join(work, name + ".hip").replace(os.sep, "/"))
        timeline(run)
        hou.setFrame(1)
        for letter, seconds, expected, function in STEPS if steps is None else steps:
            if only and letter not in only:
                continue
            run.seen = {}
            item = {"step": letter, "expected": expected, "status": "running", "seen": run.seen}
            run.data["steps"].append(item)
            left = HARD_LIMIT - 10 - (time.monotonic() - run.begun)
            if left < 5:
                item["status"] = "skipped"
                run.write()
                continue
            run.end, begun = time.monotonic() + min(seconds, left), time.monotonic()
            run.write()                         # an end in the middle of this one leaves its name in the file
            try:
                item["status"], item["seen"] = function(run)
            except OutOfTime:
                item.update(status="failed", why=f"out of time after {time.monotonic() - begun:.0f} seconds")
            except Exception as error:  # noqa: BLE001 -- one step must not stop the rest
                traceback.print_exc()
                item.update(status="failed", why=f"{type(error).__name__}: {error}", traceback=traceback.format_exc(limit=6))
            item["seconds"] = round(time.monotonic() - begun, 1)
            print(f"{letter}  {item['status']:8} {item['seconds']:6.1f} s  {expected}", flush=True)
            run.write()
        run.data["opencl after"] = device(hou)
        run.write("finished", last=True)
    finally:
        done.set()
        faulthandler.cancel_dump_traceback_later()
        if not CC.writing():                    # a job that can't be stopped still needs its folder
            shutil.rmtree(work, ignore_errors=True)
    return run.data


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", required=True, type=Path, help="the JSON file to write")
    parser.add_argument("--only", default="", help="some steps only, as a,g")
    args = parser.parse_args(argv)
    import hou  # noqa: PLC0415 -- only inside hython
    from synapse.sims import cloth  # noqa: PLC0415
    build = hou.applicationVersionString()
    why_not = refusal(hou) if build == BUILD else f"This is Houdini {build}. The probe is for {BUILD}."
    if why_not:
        print(why_not)
        return 2
    data = measure(hou, cloth, args.out.resolve(), tuple(p.strip() for p in args.only.split(",") if p.strip()))
    if not data["steps"]:
        return 2
    summary = data["summary"]
    print(json.dumps(summary))
    print(f"wrote {args.out}")
    return 1 if summary["failed"] or summary["skipped"] or not summary["ok"] + summary["differ"] else 0


if __name__ == "__main__":
    sys.exit(main())
