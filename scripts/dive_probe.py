"""Measure, in real Houdini, what the dive code had to guess.

    hython scripts/dive_probe.py --out dive_probe.json

No window, no GPU, no network. It runs only in a hython with a new and empty scene, builds its own
small scenes there and writes one JSON file. None of your scenes is opened or saved. The items about
the second Houdini save a throwaway scene and start one more hython (a second licence). Everything it
saves, Houdini's backup copies too, goes into one temporary folder that is deleted afterwards. Each
item says what was expected, what was seen and whether they match, and one that fails does not stop
the rest. After HARD_LIMIT seconds it writes what it has and ends, even in the middle of an item; "ended"
in the file says how, and "still running" there means it was cut off inside a Houdini call. The
lines it answers are in tests/dive/ASSUMPTIONS.md.

It runs on Houdini 22.0.508 only; ``--any-build`` lifts that.
"""
from __future__ import annotations

import argparse
import faulthandler
import hashlib
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

BUILD = "22.0.508"
ROOT = Path(__file__).resolve().parents[1]
ASSUMPTIONS = ROOT / "tests/dive/ASSUMPTIONS.md"
TIME_LIMIT = 170.0          # seconds; items not started by then are reported as skipped
HARD_LIMIT = 300.0          # seconds; the run writes what it has and ends, whatever it is doing
LAST_RESORT = 15.0          # seconds after that; ends a Houdini call that lets no other thread run
ONLY: list = []              # begins of the ids to measure, [] for all
RUNNING: list = []          # programs this run started and that are still going
CHECKS: list = []           # (id, expected, function)
FOLDER = [""]               # the run's own temporary folder, "" outside of a run
if str(ROOT / "python") not in sys.path:        # the package under measurement, from this checkout, also with --only
    sys.path.insert(0, str(ROOT / "python"))


def check(ids, expected):
    """Register a measurement. ``ids`` are the ASSUMPTIONS.md lines it answers. The function
    gives (what was seen, matches), with matches None when this run can't tell."""
    def mark(function):
        CHECKS.append((ids.split(), expected, function))
        return function
    return mark


class Kit:
    """Small scenes, one network per item, all removed afterwards."""

    def __init__(self, hou):
        self.hou = hou
        self.made = []
        self.number = 0

    def name(self, stem):
        self.number += 1
        return f"dp_{stem}_{self.number}"

    def node(self, parent, kind, *inputs, **parms):
        node = parent.createNode(kind, self.name(re.sub(r"\W", "", kind.split("::")[0])))
        if parent.path() in ("/obj", "/stage"):
            self.made.append(node)
        for index, source in enumerate(inputs):
            if source is not None:
                node.setInput(index, source)
        for key, value in parms.items():
            self.set(node, key, value)
        return node

    def set(self, node, name, value):
        target = node.parmTuple(name) if isinstance(value, (tuple, list)) else node.parm(name)
        if target is None:
            raise LookupError(f"{node.type().name()} has no parameter {name}")
        target.set(value)

    def geo(self):
        return self.node(self.hou.node("/obj"), "geo")

    def lop(self, kind, *inputs, **parms):
        return self.node(self.hou.node("/stage"), kind, *inputs, **parms)

    def clean(self):
        for node in reversed(self.made):
            try:
                node.destroy()
            except Exception:  # noqa: BLE001 -- a leftover node must not stop the next item
                pass
        self.made = []


def refusal(hou) -> str:
    """Why this Houdini is not the place to run in, "" when it is."""
    if hou.isUIAvailable():
        return "This Houdini has a window. Run the probe with hython, so that it can't touch a scene you work in."
    if not hou.hipFile.isNewFile():
        return "A scene file is open here. Run the probe in a new hython with no file."
    for network in ("/obj", "/stage", "/out", "/mat"):
        place = hou.node(network)
        if place is not None and place.children():
            return (f"{network} already holds {len(place.children())} nodes. Run the probe in a new hython with an empty scene. "
                    "A startup script can add nodes too.")
    return ""


class Report:
    """The JSON file, written whole each time, by the run or by its watchdog."""

    def __init__(self, out: Path, build: str):
        self.out, self.started, self.lock = out, time.monotonic(), threading.Lock()
        self.closed = False                 # the watchdog wrote the last word
        self.data = {"build": build, "seconds": 0.0, "ended": "still running", "items": []}

    @property
    def seconds(self) -> float:
        return time.monotonic() - self.started

    def write(self, ended: str = "", wait: float = -1, last: bool = False) -> None:
        held = self.lock.acquire(timeout=wait)
        try:
            if self.closed:
                return
            self.closed = last
            data = self.data
            data["seconds"], data["ended"] = round(self.seconds, 2), ended or data["ended"]
            items = data["items"]
            data["summary"] = {
                "match": sum(i["matches"] is True for i in items),
                "differ": [n for i in items if i["matches"] is False for n in i["ids"]],
                "not measured": [n for i in items if i["matches"] is None for n in i["ids"]]}
            part = self.out.with_name(self.out.name + ".part")
            part.write_text(json.dumps(data, indent=1, default=str) + "\n", encoding="utf-8")
            os.replace(part, self.out)          # whoever ends the run, the file is never half written
        finally:
            if held:
                self.lock.release()


class Watchdog:
    """Ends the run at HARD_LIMIT. A thread writes the answers so far and leaves; if Houdini is in a call that lets no
    other thread run, Python's own C timer ends the process a little later, and the file from before that item stands."""

    def __init__(self, report: Report, leave=os._exit):
        self.report, self.leave, self.done = report, leave, threading.Event()

    def __enter__(self):
        try:
            faulthandler.dump_traceback_later(HARD_LIMIT + LAST_RESORT, exit=True, file=sys.__stderr__)
        except (AttributeError, OSError, RuntimeError, ValueError):     # no real stderr to write to
            print("The last resort timer could not be set. The watchdog thread still ends the run.", flush=True)
        threading.Thread(target=self._watch, daemon=True).start()
        return self

    def __exit__(self, *_error):
        self.done.set()
        if self.report.closed:                  # the watchdog is about to end the process; nothing may overtake it
            time.sleep(LAST_RESORT)
        faulthandler.cancel_dump_traceback_later()

    def _watch(self):
        if self.done.wait(HARD_LIMIT):
            return
        try:
            self.report.write(f"stopped at the limit of {HARD_LIMIT:g} seconds", wait=5.0, last=True)
            print(f"Stopped after {HARD_LIMIT:g} seconds. The answers so far are in {self.report.out}", flush=True)
            for process in list(RUNNING):
                process.kill()
            if FOLDER[0]:
                shutil.rmtree(FOLDER[0], ignore_errors=True)
        finally:
            self.leave(3)


def run_program(command, timeout):
    """subprocess.run, with the program on a list so that the watchdog can end it too."""
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    RUNNING.append(process)
    try:
        out, err = process.communicate(timeout=timeout)
        return subprocess.CompletedProcess(command, process.returncode, out, err)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
        RUNNING.remove(process)


class Place:
    """One temporary folder for everything this run saves, Houdini's own backup copies included."""

    def __init__(self, hou):
        self.hou = hou

    def __enter__(self):
        FOLDER[0], self.temp = tempfile.mkdtemp(prefix="dive_probe_"), tempfile.tempdir
        tempfile.tempdir = FOLDER[0]
        backups = os.path.join(FOLDER[0], "backup")
        os.makedirs(backups)
        self.before = self.hou.getenv("HOUDINI_BACKUP_DIR")
        self.hou.putenv("HOUDINI_BACKUP_DIR", backups.replace(os.sep, "/"))
        return self

    def __exit__(self, *_error):
        if self.before is None:
            self.hou.unsetenv("HOUDINI_BACKUP_DIR")
        else:
            self.hou.putenv("HOUDINI_BACKUP_DIR", self.before)
        tempfile.tempdir = self.temp
        shutil.rmtree(FOLDER[0], ignore_errors=True)


def cooked(node):
    node.cook(force=True)
    return node


def data_id(node, name):
    attrib = node.geometry().findPointAttrib(name)
    return None if attrib is None else attrib.dataId()


def light(kit, exposure, source=None, path="/lights/key"):
    return kit.lop("light", source, primpath=path, xn__inputsexposure_vya=exposure)


def exposure_of(stage, path="/lights/key"):
    prim = stage.GetPrimAtPath(path)
    return prim.GetAttribute("inputs:exposure").Get() if prim else None


# == data ids =====================================================================================
@check("A01-ids-pass", "every node here keeps the data ids of P and Cd it got from its input")
def ids_pass_through(hou, kit):
    net = kit.geo()
    box = kit.node(net, "box")
    base = kit.node(net, "color", box)
    cooked(base)
    want = (data_id(base, "P"), data_id(base, "Cd"))
    wrappers = {"null": {}, "output": {}, "switch": {}, "subnet": {}, "attribwrangle":
                {"snippet": "f@dive_other = 1;"}, "merge": {}, "attribcreate": {"name1": "other"},
                "xform": {}}
    seen = {}
    for kind, parms in wrappers.items():
        try:
            node = kit.node(net, kind, base, **parms)
            if kind == "subnet":
                output = node.node("output0") or node.createNode("output", "output0")
                output.setInput(0, node.indirectInputs()[0])
            cooked(node)
            seen[kind] = [data_id(node, "P") == want[0], data_id(node, "Cd") == want[1]]
        except Exception as error:  # noqa: BLE001
            seen[kind] = f"not measured: {error}"
    try:
        other = kit.node(kit.geo(), "object_merge", objpath1=base.path())
        cooked(other)
        seen["object_merge"] = [data_id(other, "P") == want[0], data_id(other, "Cd") == want[1]]
    except Exception as error:  # noqa: BLE001
        seen["object_merge"] = f"not measured: {error}"
    try:
        begin = kit.node(net, "compile_begin", base)
        end = kit.node(net, "compile_end", begin)
        kit.set(begin, "blockpath", begin.relativePathTo(end))
        cooked(end)
        seen["compile_block"] = [data_id(end, "P") == want[0], data_id(end, "Cd") == want[1]]
    except Exception as error:  # noqa: BLE001
        seen["compile_block"] = f"not measured: {error}"
    measured = [v for v in seen.values() if isinstance(v, list)]
    return {"same [P, Cd] as the input": seen}, bool(measured) and all(all(v) for v in measured)


IN_PLACE = {
    "python": {"python": "geo = hou.pwd().geometry()\nvalues = geo.pointFloatAttribValues('Cd')\n"
                         "geo.setPointFloatAttribValues('Cd', [v * 0.5 for v in values])\n"},
    "opencl": {"usecode": 1, "atbinding": 1,
               "kernelcode": "#bind point &Cd float3\n\n@KERNEL\n{\n    @Cd.set(@Cd * 0.5f);\n}\n"}}


@check("A02-ids-change", "an edited attribute gets a new data id; an untouched one keeps its id")
def ids_change(hou, kit):
    net = kit.geo()
    base = kit.node(net, "color", kit.node(net, "box"))
    edit = kit.node(net, "attribwrangle", base, snippet="@Cd *= 0.5;")
    move = kit.node(net, "xform", base, tx=1.0)
    cooked(edit), cooked(move), cooked(base)
    seen = {"wrangle edits Cd: Cd id changed": data_id(edit, "Cd") != data_id(base, "Cd"),
            "wrangle edits Cd: P id changed": data_id(edit, "P") != data_id(base, "P"),
            "transform: P id changed": data_id(move, "P") != data_id(base, "P"),
            "transform: Cd id changed": data_id(move, "Cd") != data_id(base, "Cd")}
    ids = data_id(edit, "Cd")
    kit.set(edit, "snippet", "@Cd *= 0.25;")
    cooked(edit)
    seen["same node recooked with new values: Cd id changed"] = data_id(edit, "Cd") != ids
    others = []
    for kind, parms in IN_PLACE.items():        # these two write into the geometry they were handed
        try:
            node = cooked(kit.node(net, kind, base, **parms))
            if colors_of(node) == colors_of(base):
                seen[kind] = "not measured: it changed no values"
                continue
            others.append(data_id(node, "Cd") != data_id(base, "Cd"))
            seen[kind] = {"Cd id changed": others[-1], "P id changed": data_id(node, "P") != data_id(base, "P")}
        except Exception as error:  # noqa: BLE001 -- no OpenCL device, say
            seen[kind] = f"not measured: {error}"
    return seen, (seen["wrangle edits Cd: Cd id changed"] and seen["transform: P id changed"]
                  and seen["same node recooked with new values: Cd id changed"]
                  and not seen["wrangle edits Cd: P id changed"] and all(others))


# == cooking ======================================================================================
@check("A04-upstream-recook", "geometry() on a clean, not displayed node does not cook it again")
def upstream_recook(hou, kit):
    net = kit.geo()
    box = kit.node(net, "box")
    color = kit.node(net, "color", box)
    end = kit.node(net, "null", color)
    end.setDisplayFlag(True)
    cooked(end)
    seen = {}
    for label, node in (("middle", color), ("source", box)):
        before = node.cookCount()
        node.geometry(), node.geometry()
        seen[f"cooks added by two geometry() calls on the {label} node"] = node.cookCount() - before
    return seen, not any(seen.values())


@check("A05-needs-cook-time", "needsToCook() is False on a clean time-dependent node")
def needs_cook_time(hou, kit):
    net = kit.geo()
    move = kit.node(net, "xform", kit.node(net, "box"))
    move.parm("tx").setExpression("$F")
    end = kit.node(net, "null", move)
    end.setDisplayFlag(True)
    frame = hou.frame()
    try:
        cooked(end)
        seen = {"time dependent": [move.isTimeDependent(), end.isTimeDependent()],
                "needsToCook right after a cook": [move.needsToCook(), end.needsToCook()]}
        hou.setFrame(frame + 4)
        seen["needsToCook after changing frame"] = [move.needsToCook(), end.needsToCook()]
    finally:
        hou.setFrame(frame)
    return seen, not any(seen["needsToCook right after a cook"])


# == LOPs =========================================================================================
@check("A03-stage-rewinds", "asking an upstream LOP for stage() changes the stage already in hand")
def stage_rewinds(hou, kit):
    key = light(kit, 3.0)
    below = kit.lop("camera", key, primpath="/cameras/dive")
    below.setDisplayFlag(True)
    held = below.stage()
    before = bool(held.GetPrimAtPath("/cameras/dive"))
    key.stage()
    try:
        after = bool(held.GetPrimAtPath("/cameras/dive"))
    except Exception as error:  # noqa: BLE001
        after = f"error: {error}"
    seen = {"camera in the held stage before": before, "after asking upstream": after}
    return seen, before is True and after is False


@check("A06-merge-order", "in a Merge LOP the last input wins")
def merge_order(hou, kit):
    merge = kit.lop("merge", light(kit, 1.0), light(kit, 2.0))
    value = exposure_of(merge.stage())
    return {"inputs": [1.0, 2.0], "composed": value}, value == 2.0


@check("A07-active-layer", "LOPs in a row edit one layer: activeLayer() holds the edits of the nodes above too, under one name")
def active_layer(hou, kit):
    key = light(kit, 3.0)
    camera = kit.lop("camera", key, primpath="/cameras/dive")
    camera.setDisplayFlag(True)
    camera.stage()
    layer = camera.activeLayer()
    seen = {"has the camera": layer.GetPrimAtPath("/cameras/dive") is not None,
            "has the light from the node above": layer.GetPrimAtPath("/lights/key") is not None,
            "one name for both nodes": layer.identifier == key.activeLayer().identifier,
            "lastModifiedPrims": [str(p) for p in camera.lastModifiedPrims()]}
    return seen, all(v for v in seen.values() if isinstance(v, bool))


# == wires and links ==============================================================================
@check("A08-indirect-input", "a wire from a subnet input reports the node outside as inputNode()")
def indirect_input(hou, kit):
    net = kit.geo()
    box = kit.node(net, "box")
    subnet = kit.node(net, "subnet", box)
    inner = subnet.createNode("null", "dp_inner")
    inner.setInput(0, subnet.indirectInputs()[0])
    wire = inner.inputConnections()[0]
    source = wire.inputNode()
    dot = wire.subnetIndirectInput()
    seen = {"inputNode": None if source is None else source.path(),
            "inputs": [None if n is None else n.path() for n in inner.inputs()],
            "subnetIndirectInput number": None if dot is None else dot.number(),
            "inputName": wire.inputName(), "outputName": wire.outputName(),
            "box": box.path(), "subnet": subnet.path()}
    return seen, seen["inputNode"] == box.path()


@check("A09-dependents-wires", "dependents() does not list a node that is only wired below")
def dependents(hou, kit):
    net = kit.geo()
    box = kit.node(net, "box")
    wired = kit.node(net, "null", box)
    other = kit.node(net, "box")
    other.parm("sizex").setExpression(f'ch("../{box.name()}/sizex")')
    names = [n.path() for n in box.dependents()]
    seen = {"dependents": names, "wired": wired.path(), "referencing": other.path(),
            "references of the referencing node": [n.path() for n in other.references()]}
    return seen, wired.path() not in names and other.path() in names


@check("A13-conn-index", "inputIndex() is the receiving input, outputIndex() the source's output")
def connection_index(hou, kit):
    net = kit.geo()
    a, b = kit.node(net, "box"), kit.node(net, "box")
    merge = kit.node(net, "merge", a, b)
    wire = [c for c in merge.inputConnections() if c.inputNode().path() == b.path()][0]
    seen = {"inputIndex": wire.inputIndex(), "outputIndex": wire.outputIndex(),
            "inputName": wire.inputName(), "outputName": wire.outputName()}
    return seen, (seen["inputIndex"], seen["outputIndex"]) == (1, 0)


# == failures =====================================================================================
def broken(kit):
    """A wrangle whose code can't be compiled, and a null below it. A missing path on an Object Merge is no error."""
    net = kit.geo()
    bad = kit.node(net, "attribwrangle", kit.node(net, "box"), snippet="this is not code;")
    end = kit.node(net, "null", bad)
    end.setDisplayFlag(True)
    try:
        end.cook(force=True)
    except Exception:  # noqa: BLE001 -- that is what is being looked at
        pass
    return bad, end


@check("A10-error-geometry", "geometry() of a node that failed to cook returns None, and the node goes on saying that it needs to cook")
def error_geometry(hou, kit):
    bad, end = broken(kit)
    seen = {}
    for label, node in (("failing", bad), ("below", end)):
        try:
            geo = node.geometry()
            seen[label] = "None" if geo is None else f"{len(geo.points())} points"
        except Exception as error:  # noqa: BLE001
            seen[label] = f"raised {type(error).__name__}"
    seen["errors"], seen["warnings"] = list(bad.errors()), list(bad.warnings())
    seen["needsToCook after it failed"] = [bad.needsToCook(), end.needsToCook()]
    before = bad.cookCount()
    bad.errors(), bad.errors()
    seen["cooks added by errors()"] = bad.cookCount() - before
    if not seen["errors"]:
        return seen, None                   # nothing failed, so nothing was measured
    return seen, seen["failing"] == "None" and seen["needsToCook after it failed"][0] and not seen["cooks added by errors()"]


@check("A18-errors-raise", "cook() below a failed node raises OperationFailed and leaves errors")
def error_raise(hou, kit):
    bad, end = broken(kit)
    try:
        end.cook(force=True)
        raised = None
    except hou.OperationFailed:
        raised = "OperationFailed"
    except Exception as error:  # noqa: BLE001
        raised = type(error).__name__
    seen = {"raised": raised, "errors below": list(end.errors()), "errors": list(bad.errors())}
    if not seen["errors"]:
        return seen, None
    return seen, raised == "OperationFailed" and bool(seen["errors"] or seen["errors below"])


# == parameters ===================================================================================
@check("A11-vector-names", "x y z for vectors, r g b for colors, 1 to 4 for attribcreate values")
def vector_names(hou, kit):
    net = kit.geo()
    wanted = (("box", "size", ["sizex", "sizey", "sizez"]),
              ("box", "divrate", ["divrate1", "divrate2", "divrate3"]),
              ("grid", "size", ["sizex", "sizey"]),
              ("color", "color", ["colorr", "colorg", "colorb"]),
              ("attribcreate", "value1v", [f"value1v{i}" for i in range(1, 5)]),
              ("light", "xn__inputscolor_zta", [f"xn__inputscolor_zta{c}" for c in "rgb"]),
              ("karmarendersettings", "resolution", ["resolutionx", "resolutiony"]))
    seen, ok = {}, True
    for kind, name, names in wanted:
        lop = kind in ("light", "karmarendersettings")
        node = kit.lop(kind) if lop else kit.node(net, kind)
        group = node.parmTuple(name)
        found = None if group is None else [p.name() for p in group]
        seen[f"{kind}.{name}"] = found
        ok = ok and found == names
    return seen, ok


@check("A12-newest-version", "createNode of an unversioned name makes the newest version")
def newest_version(hou, kit):
    net = kit.geo()
    seen = {kind: kit.node(net, kind).type().name()
            for kind in ("scatter", "attribcreate", "copytopoints", "filecache")}
    seen.update({kind: kit.lop(kind).type().name() for kind in ("light", "domelight")})
    want = {"scatter": "scatter::2.0", "attribcreate": "attribcreate::2.0",
            "copytopoints": "copytopoints::2.0", "filecache": "filecache::2.0",
            "light": "light::2.0", "domelight": "domelight::3.0"}
    return seen, seen == want


@check("A14-attrib-bytes", "pointFloatAttribValuesAsString gives float32 values as bytes")
def attrib_bytes(hou, kit):
    geo = cooked(kit.node(kit.geo(), "box")).geometry()
    raw = geo.pointFloatAttribValuesAsString("P")
    seen = {"type": type(raw).__name__, "length": len(raw), "points": len(geo.points())}
    return seen, seen["type"] == "bytes" and seen["length"] == 12 * seen["points"]


@check("A15-menu-int", "a menu that is kept as a whole number gives that number both ways, and menuItems() names it")
def menu_values(hou, kit):
    color = kit.node(kit.geo(), "color")
    parm = color.parm("class")
    seen = {"eval": parm.eval(), "evalAsString": parm.evalAsString(), "menuItems": list(parm.menuItems())}
    return seen, seen == {"eval": 2, "evalAsString": "2", "menuItems": ["detail", "primitive", "point", "vertex"]}


@check("A16-referenced-parm", "getReferencedParm() on a plain parameter returns that parameter")
def referenced_parm(hou, kit):
    net = kit.geo()
    box = kit.node(net, "box")
    plain = box.parm("sizex").getReferencedParm()
    other = kit.node(net, "box")
    other.parm("sizex").setExpression(f'ch("../{box.name()}/sizey")')
    linked = other.parm("sizex").getReferencedParm()
    seen = {"plain": None if plain is None else plain.path(), "linked": linked.path(),
            "parmsReferencingThis": [p.path() for p in box.parm("sizey").parmsReferencingThis()]}
    return seen, seen["plain"] == box.parm("sizex").path() \
        and seen["linked"] == box.parm("sizey").path()


@check("A17-subnet-output", "a SOP subnet gives its output node's geometry, not the display node's")
def subnet_output(hou, kit):
    subnet = kit.node(kit.geo(), "subnet")
    for child in subnet.children():
        child.destroy()
    box = subnet.createNode("box", "dp_box")
    grid = subnet.createNode("grid", "dp_grid")
    output = subnet.createNode("output", "output0")
    output.setInput(0, box)
    grid.setDisplayFlag(True)
    count = len(cooked(subnet).geometry().points())
    return {"points": count, "output node (box)": 8, "display node (grid)": 100}, count == 8


# == learning from a branch (dive/learn) ===========================================================
def dive_learn():
    """The package under measurement, from this checkout."""
    from synapse.dive.learn import job, network, store, worker, xray  # noqa: PLC0415
    return job, network, store, worker, xray


@check("L01-vex L07-spare-sliders L09-output-sop L10-file-read L14-speed",
       "a preview of a small two-slider branch is learned, built and matches the branch")
def fast_copy(hou, kit):
    _, network, store, worker, xray = dive_learn()
    net = kit.geo()
    move = kit.node(net, "xform", kit.node(net, "grid", rows=30, cols=30))
    move.setDisplayFlag(True)
    folder = tempfile.mkdtemp(prefix="dive_probe_")
    sliders = [{"parm": move.parm(name).path(), "name": name, "lo": -1.0, "hi": 1.0, "value": 0.0}
               for name in ("tx", "ty")]
    store.write_json(os.path.join(folder, "job.json"),
                     {"mode": "learn", "node": move.path(), "frame": hou.frame(), "steps": xray.STEPS,
                      "sliders": sliders, "expect": {}, "min_speedup": 0.0})
    try:
        result = worker.run_job(folder, hou, build=network.prove)
        seen = {k: result.get(k) for k in ("state", "message", "speedup", "fast_seconds",
                                           "slow_seconds", "network_worst")}
        copies = [n for n in net.children() if n.type().name() == "subnet"]
        if copies:
            seen["sliders on the copy"] = [copies[0].parm(n) is not None for n in ("s0", "s1")]
            kit.fast = copies[0]
            seen["warning inside range, past range"] = range_warning(copies[0])
        kit.learned = seen
        return seen, result.get("state") == "done"
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def range_warning(copy):
    """Whether the copy's Error SOP speaks up only past the learned range."""
    warn, out, out_of = copy.node("range_warning"), copy.node("OUT_PREVIEW"), []
    for value in (0.0, 5.0):
        copy.parm("s0").set(value)
        out.cook(force=True)
        out_of.append(list(warn.warnings()))
    return out_of


@check("L08-range-warning", "the preview warns past the learned range and not inside it")
def warning(hou, kit):
    seen = getattr(kit, "learned", {}).get("warning inside range, past range")
    if seen is None:
        return "no preview was built (see L01)", None
    return seen, not seen[0] and bool(seen[1])


@check("L06-time-flag", "isTimeDependent() is True for a $F branch before anything cooks it")
def time_flag(hou, kit):
    net = kit.geo()
    move = kit.node(net, "xform", kit.node(net, "box"))
    move.parm("tx").setExpression("$F")
    end = kit.node(net, "null", move)
    seen = {"before a cook": end.isTimeDependent()}
    cooked(end)
    seen["after a cook"] = end.isTimeDependent()
    return seen, seen["before a cook"]


@check("L11-array-detail", "a 100k value float array survives a detail attribute round trip")
def array_detail(hou, kit):
    geo = hou.Geometry()
    geo.addArrayAttrib(hou.attribType.Global, "big", hou.attribData.Float)
    values = tuple(float(i % 1000) for i in range(100000))
    geo.setGlobalAttribValue("big", values)
    back = geo.floatListAttribValue("big")
    seen = {"stored": len(back), "equal": tuple(back) == values}
    return seen, seen["equal"]


@check("L12-onnx-sop", "model.onnx loads in an ONNX SOP (comparing its output is by hand)")
def onnx_sop(hou, kit):
    node = kit.node(kit.geo(), "onnx")
    return {"the ONNX SOP exists": node.type().name(),
            "note": "nothing uses it yet; loading and comparing model.onnx is not automated"}, None


@check("L13-template-range", "a float template's minValue()/maxValue() give the shown range")
def template_range(hou, kit):
    net = kit.geo()
    template = kit.node(net, "xform", kit.node(net, "box")).parm("tx").parmTemplate()
    seen = {"min": template.minValue(), "max": template.maxValue()}
    return seen, seen["max"] > seen["min"]


CHILD = """import hashlib, json, sys
sys.path.insert(0, sys.argv[1])
import hou
import synapse.dive.learn
hou.hipFile.load(sys.argv[2], suppress_save_prompt=True, ignore_load_warnings=True)
geo = hou.node(sys.argv[3]).geometry()
raw = geo.pointFloatAttribValuesAsString("P")
with open(sys.argv[4], "w") as f:
    json.dump({"sha": hashlib.sha256(raw).hexdigest(), "hip": hou.expandString("$HIP"),
               "value": hou.node(sys.argv[3]).parm("ty").eval()}, f)
"""


@check("L02-hython-run L03-backup-copy L04-hip-load L05-same-bytes",
       "a copy made with saveAsBackup keeps the scene's name, opens in a second hython with the "
       "same $HIP and cooks the same bytes")
def second_hython(hou, kit):
    if refusal(hou):
        return "not run: this needs a fresh, unsaved hython, so that nothing of yours is saved", None
    job, _, _, _, _ = dive_learn()
    folder = FOLDER[0] or tempfile.mkdtemp(prefix="dive_probe_")    # Houdini's backup folder is in there
    try:
        net = kit.geo()
        noisy = kit.node(net, "attribwrangle", kit.node(net, "grid", rows=50, cols=50),
                         snippet="@P.y = noise(@P * 3.1) + sin(@P.x * 7.0);")
        move = kit.node(net, "xform", noisy)
        kit.set(move, "ty", 0.25)
        move.setDisplayFlag(True)
        scene = os.path.join(folder, "probe.hip").replace(os.sep, "/")
        keep(hou, scene)
        here = hashlib.sha256(
            cooked(move).geometry().pointFloatAttribValuesAsString("P")).hexdigest()
        value = move.parm("ty").eval()
        copy = job._scene_copy(hou, "probe")
        seen = {"name kept": hou.hipFile.path() == scene, "copy beside the scene":
                os.path.dirname(copy) == os.path.dirname(scene) and os.path.isfile(copy)}
        kit.set(move, "ty", 0.5)                    # an unsaved change, for L16
        before = hou.hipFile.hasUnsavedChanges()
        job._scene_copy(hou, "probe_unsaved")
        kit.unsaved = {"before": before, "after": hou.hipFile.hasUnsavedChanges()}
        script, out = os.path.join(folder, "child.py"), os.path.join(folder, "child.json")
        Path(script).write_text(CHILD, encoding="utf-8")
        run = run_program([job.hython_path(hou), script, str(ROOT / "python"), copy, move.path(), out], timeout=90)
        seen["second hython exit code"] = run.returncode
        if not os.path.exists(out):
            seen["second hython said"] = (run.stderr or run.stdout)[-600:]
            return seen, False
        child = json.loads(Path(out).read_text(encoding="utf-8"))
        seen["same $HIP results"] = (child["value"] == value
                                     and os.path.samefile(child["hip"], folder))
        seen["same float32 bytes"] = child["sha"] == here
        seen["note"] = ("bytes are hython against hython; the artist's window was not measured, "
                        "nor what happens with no free licence")
        good = all(seen[k] for k in ("name kept", "copy beside the scene", "same $HIP results",
                                     "same float32 bytes"))
        return seen, None if good else False
    finally:
        if folder != FOLDER[0]:
            shutil.rmtree(folder, ignore_errors=True)


# == why a change doesn't show (dive/why) ==========================================================
def points_of(node):
    return len(node.geometry().points())


def colors_of(node):
    geo = node.geometry()
    return [] if geo.findPointAttrib("Cd") is None else list(geo.pointFloatAttribValues("Cd"))


def everything(geo, without=""):
    """A hash of what a SOP made: counts, groups and every attribute value but ``without``."""
    digest = hashlib.sha256()
    elements = {"point": geo.points(), "prim": geo.prims()}
    for cls, attribs, items in (("point", geo.pointAttribs(), elements["point"]),
                                ("prim", geo.primAttribs(), elements["prim"])):
        digest.update(f"{cls}{len(items)}".encode())
        for attrib in attribs:
            if attrib.name() == without:
                continue
            digest.update(attrib.name().encode())
            digest.update(repr([item.attribValue(attrib) for item in items]).encode())
    for attrib in geo.globalAttribs():
        digest.update(repr((attrib.name(), geo.attribValue(attrib))).encode())
    digest.update(repr([(g.name(), len(g.points())) for g in geo.pointGroups()]).encode())
    digest.update(repr([(g.name(), len(g.prims())) for g in geo.primGroups()]).encode())
    return digest.hexdigest()


@check("W01-bypass-first", "a bypassed SOP or LOP passes on input 1 only, unchanged")
def bypass_first(hou, kit):
    net = kit.geo()
    box, grid = kit.node(net, "box"), kit.node(net, "grid")
    merge = kit.node(net, "merge", box, grid)
    merge.bypass(True)
    seen = {"SOP merge points": points_of(merge), "input 1": points_of(box),
            "input 2": points_of(grid)}
    lops = kit.lop("merge", light(kit, 1.0, path="/lights/one"), light(kit, 2.0, path="/lights/two"))
    lops.bypass(True)
    stage = lops.stage()
    seen["LOP merge lights"] = [bool(stage.GetPrimAtPath(f"/lights/{n}")) for n in ("one", "two")]
    return seen, seen["SOP merge points"] == seen["input 1"] \
        and seen["LOP merge lights"] == [True, False]


@check("W02-hard-lock", "a hard locked node keeps its geometry after a change above it")
def hard_lock(hou, kit):
    net = kit.geo()
    box = kit.node(net, "box")
    end = kit.node(net, "null", box)
    end.setHardLocked(True)
    before = list(cooked(end).geometry().pointFloatAttribValues("P"))
    kit.set(box, "sizex", 5.0)
    seen = {"isHardLocked": end.isHardLocked(),
            "unchanged": list(cooked(end).geometry().pointFloatAttribValues("P")) == before,
            "a node without the lock": kit.node(net, "null", box).isHardLocked()}
    end.setHardLocked(False)
    return seen, seen["isHardLocked"] and seen["unchanged"] and not seen["a node without the lock"]


GREYED_NODES = ("box grid sphere tube torus line circle color xform normal sort blast scatter "
                "attribcreate attribpromote groupcreate attribwrangle merge switch fuse::2.0 clean "
                "mountain::2.0 peak resample polyextrude::2.0 subdivide clip::2.0 facet reverse "
                "copytopoints").split()


def other_value(hou, parm):
    """A different value for a number, toggle or menu parameter; None for the rest."""
    kind = parm.parmTemplate().type()
    if kind == hou.parmTemplateType.Toggle:
        return 1 - parm.eval()
    if kind == hou.parmTemplateType.Menu:
        return (parm.eval() + 1) % max(1, len(parm.menuItems()))
    if kind == hou.parmTemplateType.Int:
        return parm.eval() + 1
    if kind == hou.parmTemplateType.Float:
        return parm.eval() + 0.37
    return None


#: The one greyed out setting that did something in the first run: subdivide goes on using it.
USED_WHILE_GREY = {"subdivide.outputcrease"}


def greyed_out(hou, kit, kinds, make, result, limit):
    """Change every greyed out setting of a new node of each kind and compare what the node gives."""
    tried, used, unread, stale, begun = [], [], [], 0, time.monotonic()
    for kind in kinds:
        try:
            node = make(kind)
            before = result(node)
            shown = {p.name() for p in node.parms() if p.isDisabled()}
            node.updateParmStates()             # without a pane nobody has worked them out yet
            greyed = [p for p in node.parms() if p.isDisabled()]
            stale += len(shown ^ {p.name() for p in greyed})
            for parm in greyed:
                if time.monotonic() - begun > limit:
                    unread.append(f"{kind}.{parm.name()} and after: out of time")
                    break
                value = other_value(hou, parm)
                if value is None:
                    continue
                name, old = f"{kind}.{parm.name()}", parm.eval()
                try:
                    parm.set(value)
                    tried.append(name)
                    if result(node) != before:
                        used.append(name)
                    parm.set(old)
                except Exception as error:  # noqa: BLE001 -- a locked setting, or a value the node refuses
                    unread.append(f"{name}: {error}"[:120])
        except Exception as error:  # noqa: BLE001
            unread.append(f"{kind}: {error}"[:120])
    seen = {"greyed out settings changed": len(tried), "that changed the result": used, "not read": unread,
            "isDisabled() answers that updateParmStates() changed": stale, "which": tried}
    return seen, False if set(used) - USED_WHILE_GREY else (True if tried else None)


@check("W03-disabled-unused", "changing a greyed out setting of a SOP changes nothing it makes, but for subdivide's outputcrease")
def disabled_unused(hou, kit):
    net = kit.geo()
    source, second = kit.node(net, "color", kit.node(net, "grid")), kit.node(net, "box")

    def make(kind):
        node = kit.node(net, kind)
        for index, feed in enumerate((source, second)[:node.type().maxNumInputs()]):
            node.setInput(index, feed)
        return node
    return greyed_out(hou, kit, GREYED_NODES, make, lambda node: everything(cooked(node).geometry()), 25.0)


@check("W32-greyed-elsewhere", "some greyed out settings of a LOP still change what is on the stage")
def greyed_elsewhere(hou, kit):
    seen, _none = greyed_out(
        hou, kit, ("light", "distantlight::2.0", "domelight::3.0", "camera", "karmarendersettings", "xform", "cube", "sphere"),
        lambda kind: kit.lop(kind, light(kit, 1.0, path="/lights/other")),
        lambda node: cooked(node).stage().Flatten().ExportToString(), 20.0)
    return seen, bool(seen["that changed the result"]) if seen["greyed out settings changed"] else None


@check("W04-conditionals", "parmTemplate().conditionals() has a DisableWhen key naming parameters")
def conditionals(hou, kit):
    net, rules, agree, unread = kit.geo(), {}, {}, []
    for kind in GREYED_NODES:
        try:
            node = kit.node(net, kind)
            node.updateParmStates()
            for parm in node.parms():
                for key, text in parm.parmTemplate().conditionals().items():
                    rules.setdefault(str(key).rsplit(".", 1)[-1], {})[f"{kind}.{parm.name()}"] = str(text)
                    if "DisableWhen" in str(key):
                        agree[f"{kind}.{parm.name()}"] = parm.isDisabled()
        except Exception as error:  # noqa: BLE001
            unread.append(f"{kind}: {error}"[:120])
    seen = {"settings with a rule": {key: len(found) for key, found in rules.items()},
            "examples": {key: dict(list(found.items())[:6]) for key, found in rules.items()},
            "greyed out now": dict(list(agree.items())[:12]), "not read": unread}
    return seen, any("DisableWhen" in key for key in rules)


@check("W05-control-tokens",
       "the menu beside a Solaris value holds set, setexisting, block, none; with none nothing is written")
def control_tokens(hou, kit):
    node = light(kit, 3.0)
    control = node.parm("xn__inputsexposure_control_wcb")
    seen = {"tokens": list(control.menuItems())}
    for token in ("set", "setexisting", "block", "none"):
        control.set(token)
        prim = node.stage().GetPrimAtPath("/lights/key")
        attr = prim.GetAttribute("inputs:exposure")
        seen[token] = {"authored": bool(attr) and attr.HasAuthoredValue(),
                       "value": attr.Get() if attr else None}
    return seen, seen["set"]["value"] == 3.0 and not seen["none"]["authored"]


@check("W06-object-displayed",
       "isObjectDisplayed() is False when the display flag is off on the object or on a parent")
def object_displayed(hou, kit):
    outer = kit.node(hou.node("/obj"), "subnet")
    inner = kit.node(outer, "geo")
    seen = {"both on": inner.isObjectDisplayed()}
    outer.setDisplayFlag(False)
    seen["parent off"] = inner.isObjectDisplayed()
    outer.setDisplayFlag(True)
    inner.setDisplayFlag(False)
    seen["itself off"] = inner.isObjectDisplayed()
    return seen, seen == {"both on": True, "parent off": False, "itself off": False}


@check("W07-manual", "in Manual update mode a changed node says needsToCook(), also after it was updated by hand")
def manual_mode(hou, kit):
    net = kit.geo()
    box = kit.node(net, "box")
    end = kit.node(net, "null", box)
    end.setDisplayFlag(True)
    cooked(end)
    before = hou.updateModeSetting()
    try:
        hou.setUpdateMode(hou.updateMode.Manual)
        kit.set(box, "sizex", 3.0)
        seen = {"mode": str(hou.updateModeSetting()), "needsToCook after a change": end.needsToCook()}
        cooked(end)
        seen["needsToCook after a cook"] = end.needsToCook()
        kit.set(box, "sizex", 4.0)
        xs = end.geometry().pointFloatAttribValues("P")[::3]
        seen["width that geometry() gives after a change to 4"] = max(xs) - min(xs)
    finally:
        hou.setUpdateMode(before)
    return seen, seen["needsToCook after a change"] and seen["needsToCook after a cook"]


@check("W08-take-parms",
       "Take.hasParmTuple() tells whether a take holds a setting, and a ROP names its take in 'take'")
def take_parms(hou, kit):
    box = kit.node(kit.geo(), "box")
    root = hou.takes.rootTake()
    take = root.addChildTake("dp_take")
    try:
        hou.takes.setCurrentTake(take)
        take.addParmTuple(box.parmTuple("t"))
        box.parm("tx").set(4.0)
        seen = {"held by the take": take.hasParmTuple(box.parmTuple("t")),
                "held by the take, another setting": take.hasParmTuple(box.parmTuple("size")),
                "value in the take": box.parm("tx").eval()}
        hou.takes.setCurrentTake(root)
        seen["value in Main"] = box.parm("tx").eval()
        rop = hou.node("/out").createNode("geometry", kit.name("rop"))
        kit.made.append(rop)
        seen["a ROP has a take parameter"] = rop.parm("take") is not None
    finally:
        hou.takes.setCurrentTake(root)
        take.destroy()
    return seen, (seen["held by the take"] and not seen["held by the take, another setting"]
                  and seen["value in the take"] != seen["value in Main"]
                  and seen["a ROP has a take parameter"])


@check("W09-key-dropped",
       "a value that a script puts over keys with setPending() is there again when the frame is; parm.set() adds a key "
       "or keeps the value the same way (typing by hand can only be looked at in a window)")
def key_dropped(hou, kit):
    box = kit.node(kit.geo(), "box")
    parm = box.parm("sizex")
    for frame, value in ((1.0, 1.0), (10.0, 2.0)):
        key = hou.Keyframe()
        key.setFrame(frame)
        key.setValue(value)
        parm.setKeyframe(key)
    before = hou.frame()
    try:
        hou.setFrame(5.0)
        parm.setPending(7.0)
        seen = {"typed": parm.eval(), "keys then": len(parm.keyframes())}
        hou.setFrame(6.0)
        seen["on the next frame"] = parm.eval()
        hou.setFrame(5.0)
        seen["after leaving the frame and back"] = parm.eval()
        parm.set(7.0)
        seen["keys after parm.set() by a script"] = len(parm.keyframes())
        seen["frames with a key"] = [k.frame() for k in parm.keyframes()]
    finally:
        hou.setFrame(before)
    return seen, seen["typed"] == 7.0 and seen["keys then"] == 2 and seen["on the next frame"] != 7.0 \
        and seen["after leaving the frame and back"] == 7.0


@check("W10-empty-group", "a group pattern that matches nothing changes nothing")
def empty_group(hou, kit):
    net = kit.geo()
    green = kit.node(net, "color", kit.node(net, "box"), color=(0.0, 1.0, 0.0))
    red = kit.node(net, "color", green, color=(1.0, 0.0, 0.0), group="dp_nothing_here")
    seen = {"before": colors_of(green)[:3], "after": colors_of(cooked(red))[:3],
            "errors": list(red.errors()), "warnings": list(red.warnings())}
    return seen, colors_of(red) == colors_of(green)


@check("W11-color-replaces", "a constant Color SOP with no group replaces every old Cd of its class")
def color_replaces(hou, kit):
    net = kit.geo()
    green = kit.node(net, "color", kit.node(net, "box"), color=(0.0, 1.0, 0.0))
    red = kit.node(net, "color", green, color=(1.0, 0.0, 0.0))
    first = colors_of(cooked(red))
    kit.set(green, "color", (0.0, 0.0, 1.0))
    seen = {"all red": set(zip(first[0::3], first[1::3], first[2::3])) == {(1.0, 0.0, 0.0)},
            "unchanged by the node above": colors_of(cooked(red)) == first}
    return seen, all(seen.values())


@check("W12-switch-clamps T06-sop-switch-clamp", "past its last input a Switch SOP takes the last one, and a Switch LOP gives nothing")
def switch_clamps(hou, kit):
    net = kit.geo()
    box, grid = kit.node(net, "box"), kit.node(net, "grid")
    switch = kit.node(net, "switch", box, grid)
    switch.parm("input").set(9)
    seen = {"SOP points": points_of(cooked(switch)), "last input": points_of(grid),
            "SOP errors": list(switch.errors())}
    lop = kit.lop("switch", light(kit, 1.0, path="/lights/one"), light(kit, 2.0, path="/lights/two"))
    for number in (0, 1, 9):
        lop.parm("input").set(number)
        stage = lop.stage()
        seen[f"LOP lights at {number}"] = None if stage is None else \
            [bool(stage.GetPrimAtPath(f"/lights/{n}")) for n in ("one", "two")]
    seen["LOP errors"] = list(lop.errors())
    if (seen["LOP lights at 0"], seen["LOP lights at 1"]) != ([True, False], [False, True]):
        return seen, None                       # the switch itself wasn't set up right
    return seen, seen["SOP points"] == seen["last input"] and seen["LOP lights at 9"] == [False, False]


@check("W13-last-modified",
       "lastModifiedPrims() lists what the node's last cook wrote, without cooking it")
def last_modified(hou, kit):
    node = light(kit, 3.0)
    node.stage()
    before = node.cookCount()
    seen = {"light": [str(p) for p in node.lastModifiedPrims()]}
    seen["cooks added"] = node.cookCount() - before
    edit = kit.lop("edit", node, primpattern="/nothing/here", t=(1.0, 0.0, 0.0))
    edit.stage()
    seen["edit that matches nothing"] = [str(p) for p in edit.lastModifiedPrims()]
    return seen, ("/lights/key" in seen["light"] and seen["cooks added"] == 0
                  and not seen["edit that matches nothing"])


@check("W14-light-off",
       "an invisible, inactive or unlinked light gives no light in Karma")
def light_off(hou, kit):
    return ("not run: the probe renders nothing. By hand: render one lit box small four times, with "
            "the light on, invisible, inactive and with an empty lightLink; the last three must be "
            "black", None)


@check("W15-material-fallback",
       "only materials bound to something visible to the render show in the picture")
def material_fallback(hou, kit):
    return ("not run: the probe renders nothing. By hand: add a material nothing uses, render small, "
            "change it, render again; the pictures must be equal", None)


@check("W16-poly-order", "countPrimType(\"Poly\") counts polygons and cooks nothing")
def poly_count(hou, kit):
    net = kit.geo()
    box = kit.node(net, "box")
    geo = cooked(box).geometry()
    before = box.cookCount()
    seen = {"box": geo.countPrimType("Poly"), "cooks added": box.cookCount() - before}
    for label, kind, feed in (("volume", "volume", None), ("packed", "pack", box)):
        try:
            other = cooked(kit.node(net, kind, feed)).geometry()
            seen[label] = [other.countPrimType("Poly"), len(other.prims())]
        except Exception as error:  # noqa: BLE001
            seen[label] = f"not measured: {error}"[:160]
    others = [seen[k] for k in ("volume", "packed") if isinstance(seen[k], list)]
    good = seen["box"] == 6 and seen["cooks added"] == 0 and all(o[0] == 0 for o in others)
    return seen, False if not good else (True if len(others) == 2 else None)


@check("W17-definition", "matchesCurrentDefinition() is False for every unlocked asset, changed or not, and True for a locked one")
def definition(hou, kit):
    subnet = kit.node(kit.geo(), "subnet")
    subnet.createNode("box", "dp_box")
    folder = tempfile.mkdtemp(prefix="dive_probe_")
    library = os.path.join(folder, "dp.hda").replace(os.sep, "/")
    try:
        asset = subnet.createDigitalAsset("dp::probe_asset", library, "Probe Asset",
                                          ignore_external_references=True)
        seen = {"as it is made": asset.matchesCurrentDefinition()}
        asset.matchCurrentDefinition()          # a new asset is made unlocked
        seen["fresh"] = asset.matchesCurrentDefinition()
        asset.allowEditingOfContents()
        seen["unlocked, not changed"] = asset.matchesCurrentDefinition()
        asset.node("dp_box").parm("sizex").set(3.0)
        seen["unlocked and changed"] = asset.matchesCurrentDefinition()
        return seen, seen["fresh"] and not seen["unlocked, not changed"] and not seen["unlocked and changed"]
    finally:
        kit.clean()
        try:
            hou.hda.uninstallFile(library)
        except Exception:  # noqa: BLE001 -- never installed, or already gone
            pass
        shutil.rmtree(folder, ignore_errors=True)


@check("W18-shipped-defaults",
       "a default expression in a shipped node reads only through that node's other settings")
def shipped_defaults(hou, kit):
    seen = {}
    for kind, node in (("karmarendersettings LOP", kit.lop("karmarendersettings")),
                       ("usdrender ROP", hou.node("/out").createNode("usdrender", kit.name("rop")))):
        if node.parent().path() == "/out":
            kit.made.append(node)
        found = {}
        for parm in node.parms():
            try:
                text = parm.expression()
            except Exception:  # noqa: BLE001 -- no expression
                text = parm.rawValue()
            if isinstance(text, str) and re.search(r"\bnode\(|\bop[a-z]*\(", text):
                found[parm.name()] = text[:200]
        seen[kind] = dict(list(found.items())[:12])
    seen["note"] = "for a person to read: does any of these reach a node outside its own settings?"
    return seen, None


# == running ======================================================================================
# == tracing ======================================================================================
def careful(function):
    """An item that can't be set up here says so and why, and counts as not measured."""
    def run(hou, kit):
        try:
            return function(hou, kit)
        except Exception as error:  # noqa: BLE001
            return {"not measured": f"{type(error).__name__}: {error}", "said": errors_of(kit)}, None
    return run


def two_outputs(hou, kit, parent, first, second, **more):
    subnet = kit.node(parent, "subnet")
    outputs = []
    for index, (kind, parms) in enumerate((first, second)):
        source = subnet.createNode(kind, f"source{index}")
        for key, value in parms.items():
            kit.set(source, key, value)
        output = subnet.node(f"output{index}") or subnet.createNode("output", f"output{index}")
        output.setInput(0, source)
        kit.set(output, "outputidx", index)
        outputs.append(output)
    return subnet, outputs


@check("T01-later-output T05-outputidx",
       "an Output node's outputidx picks the output that geometry(1) and stage(output_index=1) read")
@careful
def later_output(hou, kit):
    subnet, outputs = two_outputs(hou, kit, kit.geo(), ("box", {}), ("grid", {}))
    cooked(subnet)
    seen = {"outputidx": [o.evalParm("outputidx") if hasattr(o, "evalParm")
                          else o.parm("outputidx").eval() for o in outputs]}
    second = len(subnet.geometry(1).points())
    seen["SOP points on output 0 and 1"] = [len(subnet.geometry(0).points()), second]
    good = second == len(outputs[1].geometry().points()) != len(outputs[0].geometry().points())
    try:
        lops, _ = two_outputs(hou, kit, hou.node("/stage"),
                              ("light", {"primpath": "/lights/first"}),
                              ("light", {"primpath": "/lights/second"}))
        cooked(lops)
        stage = lops.stage(output_index=1)
        seen["LOP output 1 has only the second light"] = [
            bool(stage.GetPrimAtPath("/lights/second")), bool(stage.GetPrimAtPath("/lights/first"))]
        good = good and seen["LOP output 1 has only the second light"] == [True, False]
    except Exception as error:  # noqa: BLE001
        seen["LOP"] = f"not measured: {error}"
        good = None if good else good
    return seen, good


@check("T02-indirect-order", "indirectInputs() lists a subnet's inputs in input order")
@careful
def indirect_order(hou, kit):
    net = kit.geo()
    subnet = kit.node(net, "subnet", kit.node(net, "box"), None, kit.node(net, "grid"))
    numbers = [item.number() for item in subnet.indirectInputs()]
    return {"number() of each, in list order": numbers}, numbers == sorted(numbers) and bool(numbers)


@check("T03-dots", "a network dot can be walked through to the node above it")
@careful
def dots(hou, kit):
    net = kit.geo()
    box = kit.node(net, "box")
    dot = net.createNetworkDot()
    dot.setInput(box)
    merge = kit.node(net, "merge")
    merge.setInput(0, dot)
    item = merge.inputConnections()[0].inputItem()
    seen = {"inputs(merge)": [n.name() for n in merge.inputs() if n is not None],
            "inputItem() of the wire": item.path()}
    reached = item
    if reached.path() == dot.path():
        wires = getattr(dot, "inputConnections", lambda: ())()
        seen["dot.inputConnections()"] = len(wires)
        reached = wires[0].inputItem() if wires else dot.inputItem()
    seen["reached"] = reached.path()
    return seen, reached.path() == box.path()


@check("T04-blockpath",
       "both ends of a for-each have blockpath; of a compiled block only the begin node does")
@careful
def block_paths(hou, kit):
    net = kit.geo()
    seen = {}
    for kind in ("block_begin", "block_end", "compile_begin", "compile_end"):
        seen[f"{kind} has blockpath"] = kit.node(net, kind).parm("blockpath") is not None
    seen["by hand"] = ("make a for-each from the Tab menu and print blockpath on both ends: "
                       "each should name the other")
    shape = [seen[f"{kind} has blockpath"] for kind in
             ("block_begin", "block_end", "compile_begin", "compile_end")]
    return seen, None if shape == [True, True, True, False] else False


@check("T07-layer-identity",
       "a layer keeps its identifier() one LOP further down, and no two layers share one")
@careful
def layer_identity(hou, kit):
    first = light(kit, 1.0)
    second = light(kit, 1.0, first, path="/lights/fill")

    def specs(node, path):
        stage = cooked(node).stage()
        attr = stage.GetPrimAtPath(path).GetAttribute("inputs:exposure")
        stack = [spec.layer.identifier for spec in attr.GetPropertyStack()]
        return stack, [layer.identifier for layer in stage.GetLayerStack()]

    above, _ = specs(first, "/lights/key")
    below, layers = specs(second, "/lights/key")
    fill, _ = specs(second, "/lights/fill")
    seen = {"key on the first node": above, "key one node down": below, "fill": fill,
            "layers one node down": len(layers), "different identifiers": len(set(layers))}
    return seen, above == below and len(layers) == len(set(layers))


@check("T08-active-layer-id", "activeLayer().identifier is the one in the property stack")
@careful
def active_layer_id(hou, kit):
    edit = light(kit, 2.0, light(kit, 1.0))
    cooked(edit)
    active = edit.activeLayer().identifier
    attr = edit.stage().GetPrimAtPath("/lights/key").GetAttribute("inputs:exposure")
    stack = [spec.layer.identifier for spec in attr.GetPropertyStack()]
    return {"activeLayer": active, "property stack, strongest first": stack}, \
        bool(stack) and stack[0] == active


@check("T09-modified-prims", "lastModifiedPrims() of a Python LOP is empty, whatever it edited")
@careful
def modified_prims(hou, kit):
    script = kit.lop("pythonscript", light(kit, 0.0), python=(
        "stage = hou.pwd().editableStage()\n"
        "stage.GetPrimAtPath('/lights/key').GetAttribute('inputs:exposure').Set(1.0)\n"))
    cooked(script)
    paths = [str(path) for path in script.lastModifiedPrims()]
    wrangle = kit.lop("attribwrangle", light(kit, 0.0, path="/lights/two"), primpattern="/lights/two",
                      snippet="f@inputs:exposure = 1;")
    seen = {"lastModifiedPrims": paths, "it did write": exposure_of(script.stage())}
    try:
        cooked(wrangle)
        seen["of an Attribute Wrangle LOP"] = [str(path) for path in wrangle.lastModifiedPrims()]
        seen["the wrangle did write"] = exposure_of(wrangle.stage(), "/lights/two")
    except Exception as error:  # noqa: BLE001
        seen["of an Attribute Wrangle LOP"] = f"not measured: {error}"
    return seen, None if seen["it did write"] != 1.0 else not paths


@check("T10-material-library-held",
       "stage() of a Material Library below which a node has cooked does not cook it again, whatever needsToCook() says")
@careful
def library_held(hou, kit):
    library = kit.lop("materiallibrary", light(kit, 0.0))
    below = kit.lop("null", library)
    cooked(below)
    wants = library.needsToCook()
    before = library.cookCount()
    library.stage()
    added = library.cookCount() - before
    library.setDisplayFlag(True)
    cooked(library)
    return {"needsToCook after cooking below": wants, "cooks added by stage()": added,
            "needsToCook when it is cooked and displayed": library.needsToCook()}, added == 0


@check("T11-usd-parm-names", "hou.text.decodeParm() gives back inputs:exposure")
@careful
def parm_names(hou, kit):
    text = hou.text.decodeParm("xn__inputsexposure_vya")
    return {"decodeParm": text}, text == "inputs:exposure"


@check("T12-hard-lock", "isHardLocked() is True on a locked SOP and False otherwise")
@careful
def is_hard_locked(hou, kit):
    net = kit.geo()
    color = kit.node(net, "color", kit.node(net, "box"))
    cooked(color)
    seen = [color.isHardLocked()]
    color.setHardLocked(True)
    try:
        seen.append(color.isHardLocked())
    finally:
        color.setHardLocked(False)
    return {"before and after locking": seen}, seen == [False, True]


@check("T13-packed", "containsPrimType(\"PackedGeometry\") is True for a packed box")
@careful
def packed(hou, kit):
    net = kit.geo()
    box = kit.node(net, "box")
    pack = cooked(kit.node(net, "pack", box))
    geometry = pack.geometry()
    seen = {}
    for name in ("PackedGeometry", "PackedFragment", "PackedDisk", "PackedDiskSequence",
                 "PackedAgent", "PackedUSD", "AlembicRef"):
        try:
            seen[name] = bool(geometry.containsPrimType(name))
        except Exception as error:  # noqa: BLE001
            seen[name] = f"not accepted: {error}"
    accepted = all(isinstance(v, bool) for v in seen.values())
    return seen, accepted and seen["PackedGeometry"]


@check("T14-object-merge-flag", "an Object Merge of an object brings its display node's geometry when no window is open")
@careful
def object_merge_flag(hou, kit):
    net = kit.geo()
    box, grid = kit.node(net, "box"), kit.node(net, "grid")
    box.setDisplayFlag(True)
    grid.setRenderFlag(True)
    merge = cooked(kit.node(kit.geo(), "object_merge", objpath1=net.path()))
    seen = {"points from the merge": len(merge.geometry().points()),
            "display node": len(cooked(box).geometry().points()),
            "render node": len(cooked(grid).geometry().points()),
            "display flag on": [box.isDisplayFlagSet(), grid.isDisplayFlagSet()],
            "render flag on": [box.isRenderFlagSet(), grid.isRenderFlagSet()]}
    if [box.isDisplayFlagSet(), grid.isRenderFlagSet(), grid.isDisplayFlagSet()] != [True, True, False]:
        return seen, None                   # the flags were not apart, so nothing was measured
    return seen, seen["points from the merge"] == seen["display node"]


@check("T15-chop-override", "overrideTrack() is None on a parameter no CHOP drives")
@careful
def chop_override(hou, kit):
    parm = kit.node(kit.geo(), "xform").parm("tx")
    seen = {"plain parameter": parm.overrideTrack(),
            "by hand": "add a motion effect to this parameter and print overrideTrack()"}
    return {k: str(v) for k, v in seen.items()}, None if seen["plain parameter"] is None else False


def attribute(kit, net, source, name, value, kind="float"):
    """An Attribute Create on points, holding one number (or a vector for a triple)."""
    values = value if isinstance(value, tuple) else (value,)
    node = kit.node(net, "attribcreate", source, name1=name, type1=kind, size1=len(values),
                    typeinfo1="none")
    for index, one in enumerate(values, 1):
        kit.set(node, f"value1v{index}", one)
    return node


def numbered(kit, net):
    """A small grid whose points and primitives carry their own number."""
    grid = kit.node(net, "grid", rows=5, cols=6)
    points = kit.node(net, "attribwrangle", grid, snippet="i@dp_id = @ptnum;")
    return kit.node(net, "attribwrangle", points, **{"class": "primitive"}, snippet="i@dp_id = @primnum;")


def over_nodes(kit, kinds, one, limit=25.0):
    """``one(kind)`` for each kind: (those it holds for, those it doesn't, what was not read)."""
    good, bad, unread, begun = [], [], [], time.monotonic()
    for kind in sorted(kinds):
        if time.monotonic() - begun > limit:
            unread.append(f"{kind} and after: out of time")
            break
        try:
            (good if one(kind) else bad).append(kind)
        except Exception as error:  # noqa: BLE001
            unread.append(f"{kind}: {error}"[:120])
    return {"holds for": good, "does not hold for": bad, "not read": unread}


def verdict(seen):
    return False if seen["does not hold for"] else (True if seen["holds for"] else None)


def dive(name):
    """One module of the engine, from this checkout."""
    dive_learn()
    return importlib.import_module(f"synapse.dive.{name}")


@check("T16-same-elements", "these SOPs give out every point and primitive in the order they came in")
@careful
def same_elements(hou, kit):
    net = kit.geo()
    source = numbered(kit, net)

    def ids(node):
        geo = cooked(node).geometry()
        return geo.pointIntAttribValues("dp_id"), geo.primIntAttribValues("dp_id")
    came = ids(source)

    def one(kind):
        node = kit.node(net, kind, source)
        for index in range(1, min(3, node.type().maxNumInputs())):
            node.setInput(index, source)
        try:
            return ids(node) == came
        finally:
            node.destroy()
    kinds = dive("trace_sop")._SAME_ELEMENTS - {"attribdelete"}     # with its defaults it may drop the ids
    seen = over_nodes(kit, kinds, one)
    return seen, verdict(seen)


@check("T17-merge-fills", "a Merge gives points from a branch without Cd the default value of Cd")
@careful
def merge_fills(hou, kit):
    net = kit.geo()
    box = kit.node(net, "box")
    red = kit.node(net, "color", box, color=(1.0, 0.0, 0.0))
    geo = cooked(kit.node(net, "merge", red, kit.node(net, "grid"))).geometry()
    first = len(box.geometry().points())
    default = list(geo.findPointAttrib("Cd").defaultValue())
    filled = {tuple(p.attribValue("Cd")) for p in geo.points()[first:]}
    seen = {"default of Cd": default, "on the points that had none": sorted(filled)}
    return seen, filled == {tuple(default)}


@check("T18-object-merge-turns",
       "Object Merge with Transform on changes P and what turns, and leaves Cd and a plain vector alone")
@careful
def object_merge_turns(hou, kit):
    net = kit.geo()
    colored = kit.node(net, "color", kit.node(net, "grid"), color=(0.2, 0.4, 0.6))
    normals = kit.node(net, "normal", colored, type="typepoint")
    plain = attribute(kit, net, normals, "dp_plain", (1.0, 2.0, 3.0), "vector")
    kit.set(net, "r", (0.0, 0.0, 90.0))
    kit.set(net, "t", (1.0, 0.0, 0.0))
    there = cooked(kit.node(kit.geo(), "object_merge", objpath1=plain.path(), xformtype="local")).geometry()
    here, seen, good = cooked(plain).geometry(), {}, True
    turning = dive("trace_sop")
    for attrib in here.pointAttribs():
        name, kind = attrib.name(), attrib.qualifier()
        changed = any(abs(a - b) > 1e-5 for a, b in zip(here.pointFloatAttribValues(name),
                                                       there.pointFloatAttribValues(name)))
        expected = name in turning._TURNS or kind.lower() in turning._TURNING_KINDS
        seen[name] = {"kind": kind, "changed": changed, "expected to turn": expected}
        good = good and (expected or not changed)
    seen["note"] = "a plain vector may turn too when its kind says vector; the code goes by the kind"
    return seen, good and seen["P"]["changed"]


@check("T19-object-color", "use_dcolor and dcolor on an object color its geometry in the viewport")
@careful
def object_color(hou, kit):
    net = kit.geo()
    return {"settings there": [net.parm("use_dcolor") is not None, net.parmTuple("dcolor") is not None],
            "by hand": "put a box in an object, turn on its Display Color, pick red and look at the viewport"}, None


@check("T20-stash", "a Stash gives its stored copy whatever comes in, also when it holds nothing")
@careful
def stash(hou, kit):
    net = kit.geo()
    box = kit.node(net, "box")
    keep = kit.node(net, "stash", box, useinputwhenempty=0)
    seen = {"points while empty": len(cooked(keep).geometry().points())}
    keep.parm("stashinput").pressButton()
    before = everything(cooked(keep).geometry())
    kit.set(box, "sizex", 7.0)
    seen["same after a change above"] = everything(cooked(keep).geometry()) == before
    empty = kit.node(net, "stash", box, useinputwhenempty=1)
    seen["points while empty, with Use Input When Stash Is Empty"] = len(cooked(empty).geometry().points())
    return seen, seen["same after a change above"] and seen["points while empty"] == 0


@check("T21-usd-same-layer", "a light brought elsewhere by Duplicate keeps the layer and place of its value")
@careful
def usd_same_layer(hou, kit):
    key = light(kit, 3.0)
    top = key.stage().GetPrimAtPath("/lights/key").GetAttribute("inputs:exposure").GetPropertyStack()[0]
    came = (top.layer.identifier, str(top.path))
    twice = kit.lop("duplicate", key, sourceprims="/lights/key")
    found = {}
    for prim in cooked(twice).stage().Traverse():
        attr = prim.GetAttribute("inputs:exposure")
        if attr and attr.HasAuthoredValue() and str(prim.GetPath()) != "/lights/key":
            found[str(prim.GetPath())] = [(s.layer.identifier, str(s.path)) for s in attr.GetPropertyStack()]
    return {"on the light": came, "on the copies": found}, \
        all(came in stack for stack in found.values()) if found else None


@check("T22-lights-read-inputs", "a renderer uses inputs:exposure on a light and not a plain exposure")
def lights_read_inputs(hou, kit):
    return ("not run: the probe renders nothing. By hand: on one light set inputs:exposure to 0 and, with an "
            "Edit Properties, a plain exposure to 10; the picture must not get brighter", None)


@check("T23-caches", "with Load from Disk on, a cache gives the file and nothing of its input")
@careful
def caches(hou, kit):
    folder = tempfile.mkdtemp(prefix="dive_probe_")
    try:
        net = kit.geo()
        path = os.path.join(folder, "held.bgeo.sc").replace(os.sep, "/")
        cooked(kit.node(net, "grid", rows=3, cols=3)).geometry().saveToFile(path)

        def one(kind):
            box = kit.node(net, "box")
            cache = kit.node(net, kind, box, loadfromdisk=1)
            if cache.parm("filemethod") is not None:
                kit.set(cache, "filemethod", "explicit")
            kit.set(cache, "file", path)
            before = everything(cooked(cache).geometry())
            count = len(cache.geometry().points())
            kit.set(box, "sizex", 4.0)
            return everything(cooked(cache).geometry()) == before and count != 8
        kinds = {name for category, name in dive("walk")._WHOLE_CACHES if category == "Sop"}
        seen = over_nodes(kit, kinds, one)
        for mode in ("auto", "read"):
            file = kit.node(net, "file", kit.node(net, "box"), filemode=mode, file=path)
            seen[f"File SOP, {mode}, with an input: points"] = len(cooked(file).geometry().points())
        seen["note"] = ("the file holds 9 points and the box 8; the saved file is " + (
            "unchanged" if len(hou_file_points(kit, net, path)) == 9 else "changed by a File SOP in auto"))
        return seen, verdict(seen)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def hou_file_points(kit, net, path):
    return cooked(kit.node(net, "file", filemode="read", file=path)).geometry().points()


@check("T24-shader-places", "a shader inside a subnet of a Material Library is written under its own name in its "
       "material, and the subnet's name is nowhere")
@careful
def shader_places(hou, kit):
    library = kit.lop("materiallibrary")
    box = library.createNode("subnet", "holder")
    look = box.createNode("mtlxstandard_surface", "look")
    kit.set(look, "base", 0.37)
    look.setMaterialFlag(True)
    if library.parm("matnode1") is not None:
        kit.set(library, "matnode1", "holder/look")
    else:
        library.parm("fillmaterials").pressButton()
    paths = [str(p.GetPath()) for p in cooked(library).stage().TraverseAll()]
    seen = {"on the stage": paths}
    return seen, any(p.endswith("/look/look") for p in paths) and not any("holder" in p for p in paths) \
        if len(paths) > 1 else None


@check("T44-first-entry", "a Material Library's first entry puts nothing on the stage when its shader sits in a subnet with its "
       "Material flag off, the library shows no error, a second entry and a set flag do put it there, and SYNAPSE says the same")
@careful
def first_entry(hou, kit):
    from synapse.dive import material_entries  # noqa: PLC0415
    seen, good = {}, True
    for name, order, flag in (("first, new shader", ("holder/look",), None), ("first, flag off", ("holder/look",), False),
                              ("first, flag on", ("holder/look",), True), ("second, flag off", ("top", "holder/look"), False)):
        library = kit.lop("materiallibrary")
        library.createNode("mtlxstandard_surface", "top")
        look = library.createNode("subnet", "holder").createNode("mtlxstandard_surface", "look")
        if flag is not None:
            look.setMaterialFlag(flag)
        kit.set(library, "materials", len(order))
        for number, source in enumerate(order, 1):
            kit.set(library, "matnode%d" % number, source)
        below = kit.lop("null", library)
        paths = [str(p.GetPath()) for p in cooked(below).stage().TraverseAll()]
        there = "/materials/look" in paths
        says = [e.state for e in material_entries.entries(library) if e.shader == look.path()]
        seen[name] = {"on the stage": there, "SYNAPSE says": says, "Material flag": look.isMaterialFlagSet(),
                      "errors": list(library.errors()), "warnings": list(library.warnings())}
        good = good and says == ["there" if there else "lost"] and not library.errors()
        if flag is not None:
            good = good and there == (flag or len(order) == 2)
    return seen, good


ROCKS = 56                  # networks in the big scene, about 90 nodes each
HOLD = 0.6                  # seconds; the longest that the reading before an answer should hold Houdini's window
BIG_LINES = ("why is nothing showing?", "is anything wrong in here?", "where does tx on move12 in part_2 of rock_1 come from?",
             "what uses move1 in part_3 of rock_1?", "why does part_1 in rock_0 do nothing?", "where is the gravel?")


def big_scene(hou, rocks=0) -> int:
    """Fill a new, empty scene with about 90 nodes a rock, several levels deep, and give the number of nodes. For
    timing in a window too: ``import dive_probe; dive_probe.big_scene(hou)`` in the Python Shell."""
    if not hou.hipFile.isNewFile() or hou.node("/obj").children():
        raise RuntimeError("This scene is not new and empty. Nothing was made.")
    count = 0
    for rock in range(rocks or ROCKS):
        geo = hou.node("/obj").createNode("geo", "rock_%d" % rock)
        for part in range(4):
            network = geo.createNode("subnet", "part_%d" % part)
            last = network.createNode("box", "slab")
            for step in range(20):
                node = network.createNode("xform", "move%d" % step)
                node.setInput(0, last)
                last = node
            last.parm("tx").setExpression("ch('../move1/ty')")
            network.node("move12").parm("tx").setExpression("ch('../move1/ty') * 2")
            last.setDisplayFlag(True)
            count += 22
        network.setDisplayFlag(True)
        count += 1
    return count


@check("T45-window-hold", "the reading before an answer holds Houdini for %g seconds at most at a time, in a scene of about 5,000 nodes" % HOLD)
def window_hold(hou, kit):
    from synapse.panel import read_first  # noqa: PLC0415
    try:
        begun = time.perf_counter()
        read_first.load()                       # as in the panel, where this happens before the window is held
        seen, longest = {"loading, not a hold": round(time.perf_counter() - begun, 3), "nodes": big_scene(hou)}, 0.0
        for line in BIG_LINES:
            found = read_first.Found(network="/obj")
            pieces, holds, more = read_first.in_pieces(hou, line, found), [], True
            while more:
                begun = time.perf_counter()
                more = next(pieces, found) is None
                holds.append(time.perf_counter() - begun)
            longest = max(longest, *holds)
            seen[line] = {"pieces": len(holds), "longest": round(max(holds), 3), "all": round(sum(holds), 3), "holds": [round(h, 3) for h in holds],
                          "not read": found.not_read, "read": read_first.line_for_model(found)[:600]}
        return seen, longest <= HOLD
    finally:
        for node in hou.node("/obj").children():
            node.destroy()


@check("T25-connector-settings", "a Subnet Connector says its kind and its name in connectorkind and parmname; "
       "an MtlX Constant holds a color in value_color3")
@careful
def connector_settings(hou, kit):
    library = kit.lop("materiallibrary")
    box = library.createNode("subnet", "holder")
    joint = box.createNode("subnetconnector", "joint")
    kit.set(joint, "connectorkind", "output")
    kit.set(joint, "parmname", "dp_out")
    constant = box.createNode("mtlxconstant", "paint")
    kit.set(constant, "signature", "color3")
    seen = {"outputs of the subnet": list(box.outputNames()), "kind": joint.parm("connectorkind").evalAsString(),
            "color setting": constant.parmTuple("value_color3") is not None}
    return seen, "dp_out" in seen["outputs of the subnet"] and seen["kind"] == "output" and seen["color setting"]


@check("P01-primpath", "a light names its prim in primpath, and Edit Properties in primpattern")
@careful
def primpath(hou, kit):
    key = light(kit, 1.0)
    edit = kit.lop("editproperties", key, primpattern="/lights/key")
    seen = {"light": key.parm("primpath").evalAsString(), "edit": edit.parm("primpattern").evalAsString()}
    return seen, seen == {"light": "/lights/key", "edit": "/lights/key"}


@check("P02-is-spare", "isSpare() is True on a slider somebody added and False on the node's own")
@careful
def is_spare(hou, kit):
    node = kit.node(kit.geo(), "xform")
    node.addSpareParmTuple(hou.FloatParmTemplate("dp_extra", "Extra", 1))
    seen = {"added": node.parm("dp_extra").isSpare(), "its own": node.parm("tx").isSpare()}
    return seen, seen == {"added": True, "its own": False}


@check("P03-usd-setting-names", "a light setting is spelled xn__inputs<name>_xxx, and its menu has _control in the name")
@careful
def usd_setting_names(hou, kit):
    names = [p.name() for p in light(kit, 1.0).parms() if "exposure" in p.name()]
    plain = [n for n in names if re.fullmatch(r"xn__inputsexposure_\w{2,4}", n)]
    menus = [n for n in names if "_control" in n]
    return {"names": names}, bool(plain) and bool(menus)


@check("W19-class-order", "vertices, then points, then primitives, then the detail decide a color")
def class_order(hou, kit):
    return ("not run: the probe draws nothing. By hand: give a grid red points and blue vertices, then red points and "
            "blue primitives; the viewport and Karma must show blue first and red second", None)


@check("W20-shadow-default", "shadows count as on when a light doesn't say")
def shadow_default(hou, kit):
    return ("not run: the probe renders nothing. By hand: render a light with only Shadow Distance set, then with "
            "Enable Shadows set to on; the pictures must be equal", None)


@check("W21-named-only", "these SOPs do nothing with an attribute that no setting of theirs names")
@careful
def named_only(hou, kit):
    net = kit.geo()
    grid = numbered(kit, net)
    low, high = attribute(kit, net, grid, "dp_odd", 0.0), attribute(kit, net, grid, "dp_odd", 1.0)

    def made(kind, source):
        node = kit.node(net, kind, source)
        return everything(cooked(node).geometry(), without="dp_odd")

    if everything(cooked(low).geometry()) == everything(cooked(high).geometry()):
        return {"not measured": "the two branches came out the same"}, None
    needs_more = {"object_merge"}                   # it takes nothing in by a wire
    seen = over_nodes(kit, dive("why_data")._READS_WHAT_IT_NAMES - needs_more,
                      lambda kind: made(kind, low) == made(kind, high))
    return seen, verdict(seen)


@check("W22-export-list", "with * in Attributes to Create a wrangle writes every attribute its code sets")
@careful
def export_list(hou, kit):
    net = kit.geo()
    grid = kit.node(net, "grid")
    wrangle = kit.node(net, "attribwrangle", grid, snippet="f@dp_a = 1; f@dp_b = 1;")
    name = next(n for n in ("exportlist", "vex_exportlist") if wrangle.parm(n) is not None)
    seen = {"setting": name, "as it comes": wrangle.parm(name).evalAsString()}
    for text in ("*", "dp_a"):
        kit.set(wrangle, name, text)
        try:
            geo = cooked(wrangle).geometry()
            seen[text] = [geo.findPointAttrib(n) is not None for n in ("dp_a", "dp_b")]
        except hou.OperationFailed:             # one left out may be an error and not a silence
            seen[text] = {"errors": list(wrangle.errors())}
    # With *, all is written. What a shorter list does with the rest is told, and decides nothing.
    return seen, seen["*"] == [True, True]


@check("W23-assign-prims", "lastModifiedPrims() of an Assign Material holds the primitive it binds")
@careful
def assign_prims(hou, kit):
    library = kit.lop("materiallibrary", light(kit, 1.0, path="/things/one"))
    kit.node(library, "mtlxstandard_surface")
    use = cooked(kit.lop("assignmaterial", library, primpattern1="/things/one",
                         matspecpath1=f"/materials/{library.children()[0].name()}"))
    prims = [str(p) for p in use.lastModifiedPrims()]
    bound = use.stage().GetPrimAtPath("/things/one").GetRelationship("material:binding")
    if not bound or not bound.GetTargets():
        return {"lastModifiedPrims": prims, "bound": "nothing was bound, so this measured nothing"}, None
    return {"lastModifiedPrims": prims}, "/things/one" in prims


@check("W24-render-purpose", "a render uses an object's material for full, else the one without a purpose")
def render_purpose(hou, kit):
    return ("not run: the probe renders nothing. By hand: bind a red material plainly and a blue one for the full "
            "purpose, render with Karma: it must be blue, and red once the full one is gone", None)


@check("W25-flag-moves", "a null, a merge and an output show the change when the display flag is put on them")
@careful
def flag_moves(hou, kit):
    seen = {}
    for kind in ("null", "merge", "output"):
        net = kit.geo()
        box = kit.node(net, "box")
        tint = kit.node(net, "color", box, color=(1.0, 0.0, 0.0))
        box.setDisplayFlag(True)
        end = kit.node(net, kind, tint)
        before = net.displayNode().path() == end.path()
        end.setDisplayFlag(True)
        shown = net.displayNode()
        seen[kind] = [before, shown.path() == end.path(), cooked(shown).geometry().findPointAttrib("Cd") is not None]
    return seen, all(v == [False, True, True] for v in seen.values())


@check("R01-code-followers", "whether a setting lists the code that reads it (either answer is allowed for)")
@careful
def code_followers(hou, kit):
    slider = kit.geo().parm("tx")
    net = kit.geo()
    readers = {"wrangle": kit.node(net, "attribwrangle", kit.node(net, "box"),
                                   snippet=f'@P.y += chf("{slider.path()}");').parm("snippet"),
               "python sop": kit.node(net, "python", python=f'hou.parm("{slider.path()}").eval()').parm("python")}
    listed = {p.path() for p in slider.parmsReferencingThis()}
    return {name: "listed" if parm.path() in listed else "not listed" for name, parm in readers.items()}, True


@check("R02-relative-ch", "a relative path in chf() starts at the wrangle that holds the text")
@careful
def relative_ch(hou, kit):
    control = kit.geo()
    control.parm("tx").set(3.0)
    net = kit.geo()
    wrangle = kit.node(net, "attribwrangle", kit.node(net, "box"),
                       snippet=f'f@dp_v = chf("../../{control.name()}/tx");')
    value = cooked(wrangle).geometry().points()[0].attribValue("dp_v")
    return {"value read": value, "value set": 3.0}, abs(value - 3.0) < 1e-6


@check("R03-all-parms", "reading every parameter of 5,000 real nodes fits in 6 seconds")
def all_parms(hou, kit):
    return ("not run: the probe makes no big scenes. By hand: open a big scene, ask what a slider reaches, and read "
            "the time and the list of what was not read", None)


@check("R04-shipped-inside", "no asset that came with Houdini reads a fixed path of the artist's inside")
def shipped_inside(hou, kit):
    return ("not run: it would have to make every asset. By hand: search the code inside the shipped assets for chf "
            "and hou.parm with a path that starts at /obj or /stage", None)


@check("R05-off-entry", "nothing of an Object Merge entry that is off comes out (whether it is listed is allowed for)")
@careful
def off_entry(hou, kit):
    one, two = kit.geo(), kit.geo()
    sources = [kit.node(net, "box") for net in (one, two)]
    take = kit.node(kit.geo(), "object_merge", numobj=2, objpath1=sources[0].path(), objpath2=sources[1].path())
    both = len(cooked(take).geometry().points())
    take.parm("enable1").set(0)
    left = len(cooked(take).geometry().points())
    listed = "objpath1" in [p.name() for p in sources[0].parmsReferencingThis()]
    return {"points with both": both, "with one off": left, "the off entry is listed": listed}, left * 2 == both


@check("R06-dependents-own", "dependents(False) of an object leaves out what depends on the nodes inside it")
@careful
def dependents_own(hou, kit):
    home, other = kit.geo(), kit.geo()
    take = kit.node(other, "object_merge", objpath1=kit.node(home, "box").path())
    own, whole = ([n.path() for n in home.dependents(deep)] for deep in (False, True))
    return {"False": own, "True": whole}, take.path() not in own


@check("W26-frame-only", "reading $F > 20 on a switch cooks nothing")
@careful
def frame_only(hou, kit):
    net = kit.geo()
    inputs = [kit.node(net, "box"), kit.node(net, "sphere")]
    pick = kit.node(net, "switch", *inputs)
    pick.parm("input").setExpression("$F > 20")
    before = [n.cookCount() for n in (*inputs, pick)]
    value = pick.parm("input").eval()
    after = [n.cookCount() for n in (*inputs, pick)]
    return {"value": value, "cooks before": before, "after": after}, before == after


@check("W27-null-control", "a null object moves its children and shows nothing itself")
@careful
def null_control(hou, kit):
    null = kit.node(hou.node("/obj"), "null")
    child = kit.geo()
    child.setInput(0, null)
    null.parm("tx").set(2.0)
    return ({"what the null displays": null.displayNode() and null.displayNode().path(),
             "the child's place": child.worldTransform().extractTranslates()[0]},
            abs(child.worldTransform().extractTranslates()[0] - 2.0) < 1e-6)


@check("W28-added-slider", "which added sliders a new geometry object has (a renderer may use those)")
@careful
def added_slider(hou, kit):
    return [p.name() for p in kit.geo().parms() if p.isSpare()][:40], True


@check("W29-states-asked", "updateParmStates() leaves the scene as it is: nothing cooks, no undo step, not marked as changed")
@careful
def states_asked(hou, kit):
    net = kit.geo()
    far, node = kit.node(net, "box"), kit.node(net, "color", kit.node(net, "grid"))
    node.parm("colortype").setExpression(f'npoints("../{far.name()}") > 100')
    before = {p.name(): (p.isDisabled(), p.isHidden()) for p in node.parms()}
    kept = saved(hou)
    cooks, undos, marked = [node.cookCount(), far.cookCount()], hou.undos.undoLabels(), hou.hipFile.hasUnsavedChanges()
    node.updateParmStates()
    seen = {"scene saved first": kept, "marked as changed": [marked, hou.hipFile.hasUnsavedChanges()],
            "undo steps added": len(hou.undos.undoLabels()) - len(undos), "cooks of the node": node.cookCount() - cooks[0],
            "cooks of the node a rule's expression asks (allowed for)": far.cookCount() - cooks[1],
            "settings whose answer changed": sum(before[p.name()] != (p.isDisabled(), p.isHidden()) for p in node.parms())}
    seen["note"] = "a Houdini without a window may say unsaved changes at all times; then only undo and cooks are judged"
    quiet = not seen["undo steps added"] and not seen["cooks of the node"]
    return seen, False if not quiet or (not marked and seen["marked as changed"][1]) else None if marked else True


#: Calls asked, one by one, of LOPs that never cooked: of the node, and of each of its settings.
ABOUT_A_STAGE = (("updateParmStates",), ("lastModifiedPrims",), ("isTimeDependent",), ("isTimeDependent", True), ("errors",),
                 ("warnings",), ("needsToCook",), ("cookCount",), ("outputs",), ("parms",), ("isDisplayFlagSet",), ("isBypassed",),
                 ("children",), ("isDelayedDefinition",), ("inputConnections",), ("dependents",), ("parmsReferencingThis",))
ABOUT_A_SETTING = (("menuItems",), ("menuLabels",), ("isDisabled",), ("isAtDefault",), ("isAtDefault", True, True), ("rawValue",),
                   ("keyframes",), ("expression",), ("expressionLanguage",), ("unexpandedString",), ("parmTemplate",), ("eval",),
                   ("evalAsString",), ("isLocked",), ("overrideTrack",), ("isOverrideTrackActive",))


#: The file of Houdini's own Python module.
HOUDINIS_MODULE = "hou" + ".py"


def spelled(call):
    return f"{call[0]}({', '.join(map(str, call[1:]))})"


class CookedBy:
    """While it is on, names each Houdini call after which one of ``nodes`` has cooked: the call, what it was asked of,
    and the line of SYNAPSE that asked. Houdini's own Python module wraps every call, so a profiler sees them all."""

    def __init__(self, nodes):
        self.nodes, self.calls, self.found = nodes, 0, []
        self.count = self.cooks()

    def cooks(self):
        return sum(n.cookCount() for n in self.nodes)

    @staticmethod
    def houdinis(filename):
        return os.path.basename(filename) == HOUDINIS_MODULE or "stand_in" in filename

    def seen(self, frame, event, _arg):
        if event != "return" or not self.houdinis(frame.f_code.co_filename):
            return
        asker = frame.f_back
        if asker is not None and self.houdinis(asker.f_code.co_filename):
            return                      # a call inside of a call: the outer one is told
        self.calls += 1
        now = self.cooks()
        if now == self.count:
            return
        self.count = now
        thing, where = frame.f_locals.get("self"), []
        while asker is not None and len(where) < 4:
            where.append(f"{os.path.basename(asker.f_code.co_filename)}:{asker.f_lineno} {asker.f_code.co_name}")
            asker = asker.f_back
        try:
            of = thing.path()
        except Exception:  # noqa: BLE001 -- not everything has a path
            of = type(thing).__name__
        self.found.append({"call": frame.f_code.co_name, "of": of, "asked by": where})

    def __enter__(self):
        sys.setprofile(self.seen)
        return self

    def __exit__(self, *_error):
        sys.setprofile(None)


@check("W33-stage-asked", "no question about a box or a light cooks anything in a /stage that was never cooked")
def stage_asked(hou, kit):
    """Which call makes Houdini compose a stage it doesn't hold. Each one gets nodes that never cooked."""
    from synapse.dive import reach, trace, why  # noqa: PLC0415

    def fresh():
        kit.clean()
        first = light(kit, 1.0)
        last = kit.lop("karmarendersettings", first)
        last.setDisplayFlag(True)
        return first, last

    def cooks(nodes):
        return sum(n.cookCount() for n in nodes)

    seen, composing, errors = {}, {}, {}
    for which in (0, 1):
        for call in ABOUT_A_STAGE:
            nodes = fresh()
            before = cooks(nodes)
            try:
                getattr(nodes[which], call[0])(*call[1:])
            except Exception as error:  # noqa: BLE001
                errors[spelled(call)] = str(error)[:120]
            if cooks(nodes) != before:
                composing.setdefault(nodes[which].type().name(), []).append(spelled(call))
        for call in ABOUT_A_SETTING:
            nodes = fresh()
            before = cooks(nodes)
            for parm in nodes[which].parms():
                try:
                    getattr(parm, call[0])(*call[1:])
                except Exception:  # noqa: BLE001 -- not a menu, no expression
                    pass
                if cooks(nodes) != before:      # the first one is enough: from here on the node is cooked
                    composing.setdefault(nodes[which].type().name(), []).append(
                        f"parm.{spelled(call)} of {parm.name()}, which holds {str(parm.rawValue())[:80]!r}")
                    break
    seen["cook an uncooked stage"] = composing
    if errors:
        seen["refused"] = errors
    quiet = True
    for label, asked in (("a box", "box"), ("its size", "sizex"), ("a light", "light"), ("its exposure", "exposure")):
        for question, answer in (("why", why.why), ("reach", reach.reach), ("trace", trace.trace)):
            nodes, box = fresh(), cooked(kit.node(kit.geo(), "box"))
            thing = {"box": box, "sizex": box.parm("sizex"), "light": nodes[0],
                     "exposure": nodes[0].parm("xn__inputsexposure_vya")}[asked]
            was, said = cooks(nodes), ""
            with CookedBy(nodes) as watch:
                try:
                    answer(thing.path(), hou=hou)
                except Exception as error:  # noqa: BLE001
                    said = f"{type(error).__name__}: {error}"[:120]
            made = cooks(nodes) - was
            quiet = quiet and not made and not said
            seen[f"{question}, about {label}"] = {"cooks": made, "calls watched": watch.calls, **({"by": watch.found[:6]} if made else {}),
                                                  **({"error": said} if said else {})}
    return seen, quiet


@check("W34-hand-keys", "keys set by hand on a box that never cooked are called keys, one or several, alike or not, and nothing cooks")
@careful
def hand_keys(hou, kit):
    from synapse.dive import reach, trace, walk, why  # noqa: PLC0415
    cases = {"one key": (None,), "two alike": (None, None), "mixed kinds": (None, "linear()", "constant()"),
             "an expression over all frames": ("$F * 2",)}
    seen, good, mode = {}, True, hou.updateModeSetting()
    try:
        hou.setUpdateMode(hou.updateMode.Manual)
        for label, texts in cases.items():
            box = kit.node(kit.geo(), "box")
            for number, text in enumerate(texts):
                key = hou.Keyframe()
                key.setFrame(1 + 9 * number)
                if text is None:
                    key.setValue(1.0 + number)
                else:
                    key.setExpression(text, hou.exprLanguage.Hscript)
                box.parm("sizex").setKeyframe(key)
            box.setDisplayFlag(True)
            parm, was = box.parm("sizex"), box.cookCount()
            said = {name: str(ask(parm.path(), hou=hou)) for name, ask in (("why", why.why), ("reach", reach.reach), ("trace", trace.trace))}
            driven, made = walk.holder(parm).driven, box.cookCount() - was
            wrong = [w for w in ("driven by an expression", "different expressions", "one of them an expression", "bezier()")
                     if any(w in text for text in said.values())]
            seen[label] = {"called": driven, "cooks": made, "never cooked": not was, "raw": parm.rawValue(), "wrong words": wrong}
            keys = label != "an expression over all frames"
            good = good and not made and driven == ("keyframes" if keys else "an expression") and not (keys and wrong)
    finally:
        hou.setUpdateMode(mode)
    return seen, good


@check("W35-inside-assets", "a node named inside a locked asset is answered about itself, never the asset around it, and nothing cooks")
@careful
def inside_assets(hou, kit):
    from synapse.server import dive_read  # noqa: PLC0415
    folder, libraries = tempfile.mkdtemp(prefix="dive_probe_"), []

    def asset(subnet, name):
        libraries.append(os.path.join(folder, name + ".hda").replace(os.sep, "/"))
        made = subnet.createDigitalAsset("dp::" + name, libraries[-1], name, ignore_external_references=True)
        made.matchCurrentDefinition()
        return made

    try:
        rig = kit.node(kit.geo(), "subnet")
        core = rig.createNode("subnet", "core")
        lift = core.createNode("xform", "lift")
        lift.setInput(0, core.createNode("box", "box1"))
        end = core.createNode("null", "result")
        end.setInput(0, lift)
        end.setDisplayFlag(True)
        asset(core, "probe_core").setDisplayFlag(True)
        rig = asset(rig, "probe_rig")
        seen, good = {"locked": rig.isLockedHDA()}, rig.isLockedHDA()
        for kind in ("reach", "why"):
            was = rig.cookCount()
            reply = dive_read.read(hou, kind, rig.path(), "lift")
            text = str(reply.answer)
            about = rig.path() + "/core/lift"
            seen[kind] = {"about lift": about in text, "says": reply.says, "asked": list(reply.options), "cooks": rig.cookCount() - was}
            good = good and about in text and not reply.says and rig.cookCount() == was
        return seen, good
    finally:
        kit.clean()
        for library in libraries:
            try:
                hou.hda.uninstallFile(library)
            except Exception:  # noqa: BLE001 -- never installed, or already gone
                pass
        shutil.rmtree(folder, ignore_errors=True)


@check("W30-asked-again", "on a node that is up to date, an expression that asks another node cooks nothing")
@careful
def asked_again(hou, kit):
    net = kit.geo()
    far, node = kit.node(net, "box"), kit.node(net, "sphere")
    node.parm("tx").setExpression(f'npoints("../{far.name()}")')
    cooked(node)
    seen = {}
    for label in ("cooks when it is up to date", "cooks after a change above (allowed for)"):
        before = [far.cookCount(), node.cookCount()]
        seen["needsToCook, " + label] = node.needsToCook()
        node.parm("tx").eval()
        seen[label] = [far.cookCount() - before[0], node.cookCount() - before[1]]
        kit.set(far, "sizex", 3.0)
    return seen, not any(seen["cooks when it is up to date"]) and not seen["needsToCook, cooks when it is up to date"]


@check("W31-pending", "isPending() is True for a value typed over keys without a key, and only until the frame changes")
@careful
def pending(hou, kit):
    parm, now = kit.node(kit.geo(), "box").parm("sizex"), hou.frame()
    seen = {"typed, no animation": [parm.isPending(), parm.set(3.0), parm.isPending()][::2]}
    for frame, value in ((1.0, 1.0), (10.0, 2.0)):
        key = hou.Keyframe()
        key.setFrame(frame), key.setValue(value)
        parm.setKeyframe(key)
    try:
        hou.setFrame(5.0)
        seen["between keys"] = parm.isPending()
        parm.setPending(7.0)
        seen["typed over it"], seen["the value then"] = parm.isPending(), parm.eval()
        hou.setFrame(6.0)
        seen["after a change of frame"] = parm.isPending()
    finally:
        hou.setFrame(now)
    return seen, seen == {"typed, no animation": [False, False], "between keys": False, "typed over it": True,
                          "the value then": 7.0, "after a change of frame": False}


def keep(hou, path):
    """Save the throwaway scene, and leave the list of recent files alone where this build can."""
    try:
        hou.hipFile.save(path, save_to_recent_files=False)
    except TypeError:
        hou.hipFile.save(path)


def saved(hou):
    """Save the throwaway scene in the run's own folder, so that a later change can be told from an earlier one."""
    if not FOLDER[0] or hou.isUIAvailable():
        return False
    keep(hou, os.path.join(FOLDER[0], "probe.hip").replace(os.sep, "/"))
    return True


def wrote(kit, node, path):
    """Whether cooking the node makes the file."""
    if os.path.exists(path):
        os.remove(path)
    try:
        cooked(node)
    except Exception:  # noqa: BLE001 -- reading a file that isn't there fails, and writes nothing
        pass
    return os.path.exists(path)


@check("L15-file-auto", "a File SOP writes on cook in write mode and in auto mode with an input, never in the others")
@careful
def file_auto(hou, kit):
    folder = tempfile.mkdtemp(prefix="dive_probe_")
    try:
        net, seen = kit.geo(), {}
        for mode in ("auto", "read", "write", "none"):
            path = os.path.join(folder, f"{mode}.bgeo.sc").replace(os.sep, "/")
            seen[mode] = wrote(kit, kit.node(net, "file", kit.node(net, "box"), filemode=mode, file=path), path)
        return seen, seen == {"auto": True, "read": False, "write": True, "none": False}
    finally:
        shutil.rmtree(folder, ignore_errors=True)


@check("L18-cache-writers", "a File Cache writes nothing just by being cooked, whichever way it is set")
@careful
def cache_writers(hou, kit):
    folder = tempfile.mkdtemp(prefix="dive_probe_")
    try:
        net, seen = kit.geo(), {}
        for on in (0, 1):
            path = os.path.join(folder, f"cache{on}.bgeo.sc").replace(os.sep, "/")
            cache = kit.node(net, "filecache", kit.node(net, "box"), loadfromdisk=on, filemethod="explicit", file=path)
            seen[f"Load from Disk {'on' if on else 'off'}"] = wrote(kit, cache, path)
        seen["files left"] = os.listdir(folder)
        return seen, not any(seen.values())
    finally:
        shutil.rmtree(folder, ignore_errors=True)


@check("L16-backup-unsaved", "saveAsBackup() leaves the scene marked as unsaved")
def backup_unsaved(hou, kit):
    seen = getattr(kit, "unsaved", None)
    if seen is None:
        return "not run: this needs a fresh, unsaved hython (see L02)", None
    return seen, seen == {"before": True, "after": True}


@check("L17-locked-asset", "a node inside a shipped asset says isInsideLockedHDA(), and its settings can't be changed")
@careful
def locked_asset(hou, kit):
    asset = kit.node(kit.geo(), "filecache")
    short, todo = len(asset.allSubChildren()), [asset]
    while todo:                                 # nested assets are loaded only when somebody asks
        node = todo.pop()
        if node.isDelayedDefinition():
            node.syncDelayedDefinition()
        todo += node.children()
    inner = next(n for n in asset.allSubChildren() if any(other_value(hou, p) is not None for p in n.parms()))
    parm = next(p for p in inner.parms() if other_value(hou, p) is not None)
    seen = {"nodes inside, before and after loading them": [short, len(asset.allSubChildren())],
            "node": inner.path(), "isInsideLockedHDA": inner.isInsideLockedHDA(),
            "isEditableInsideLockedHDA": inner.isEditableInsideLockedHDA()}
    try:
        parm.set(other_value(hou, parm))
        seen["a change was refused"] = False
    except hou.PermissionError:
        seen["a change was refused"] = True
    return seen, seen["isInsideLockedHDA"] and seen["a change was refused"] != seen["isEditableInsideLockedHDA"]


def assumption_lines(path=ASSUMPTIONS):
    """id -> text of each line, so a line nobody wrote a check for is still reported."""
    if not path.exists():
        return {}
    out = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.startswith("- "):
            continue
        found = re.match(r"- \[([^\]]+)\]\s*", line)
        key = found.group(1) if found else f"line {number}"
        out[key] = line[found.end():] if found else line[2:]
    return out


def errors_of(kit):
    """What the nodes of this item said, since a failed cook itself says only that it failed."""
    said = {}
    for made in kit.made:
        try:
            for node in (made, *made.allSubChildren()):
                if node.errors() and len(said) < 12:
                    said[node.path()] = " ".join(node.errors())[:400]
        except Exception:  # noqa: BLE001 -- a node that is already gone
            continue
    return said


def measure(hou, out: Path, build: str, leave=os._exit):
    report = Report(out, build)
    with Place(hou), Watchdog(report, leave):
        _measure(hou, report)
    return report.data


def _measure(hou, report: Report):
    items, lines, kit = report.data["items"], assumption_lines(), Kit(hou)
    wanted = tuple(ONLY) or ("",)
    lines = {key: text for key, text in lines.items() if key.startswith(wanted)}
    for ids, expected, function in CHECKS:
        if not any(i.startswith(wanted) for i in ids):
            continue
        item = {"ids": ids, "assumption": [lines.get(i, "") for i in ids],
                "expected": expected, "seen": "started and not finished", "matches": None}
        items.append(item)
        if report.seconds > TIME_LIMIT:
            item["seen"] = "skipped: out of time"
        else:
            report.write()      # so that an end in the middle of this one leaves its name in the file
            begun = time.monotonic()
            try:
                seen, matches = function(hou, kit)
                item.update(seen=seen, matches=None if matches is None else bool(matches))
            except Exception as error:  # noqa: BLE001 -- one item must not stop the rest
                item.update(seen=f"error: {type(error).__name__}: {error}", traceback=traceback.format_exc(limit=4),
                            said=errors_of(kit))
            finally:
                kit.clean()
            item["seconds"] = round(time.monotonic() - begun, 2)
        print(f"{' '.join(ids):32} {item['matches']}", flush=True)
        report.write()

    answered = {i for ids, _, _ in CHECKS for i in ids}
    for key, text in lines.items():
        if key not in answered:
            items.append({"ids": [key], "assumption": [text], "expected": None,
                          "seen": "no check for this line in the probe", "matches": None})
    report.write("finished")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", required=True, type=Path, help="the JSON file to write")
    parser.add_argument("--any-build", action="store_true", help=f"run on a build other than {BUILD}")
    parser.add_argument("--only", default="", help="measure only the lines that begin so, as W33 or W33,W30")
    args = parser.parse_args(argv)
    ONLY[:] = [part.strip() for part in args.only.split(",") if part.strip()]
    import hou  # noqa: PLC0415 -- only inside hython
    build = hou.applicationVersionString()
    if build != BUILD and not args.any_build:
        print(f"This is Houdini {build}. The probe is for {BUILD}; add --any-build to run anyway.")
        return 2
    why_not = refusal(hou)
    if why_not:
        print(why_not)
        return 2
    report = measure(hou, args.out, build)
    print(json.dumps(report["summary"]))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
