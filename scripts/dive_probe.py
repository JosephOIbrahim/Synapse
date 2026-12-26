"""Measure, in real Houdini, what the dive code had to guess.

    hython scripts/dive_probe.py --out dive_probe.json

No window, no GPU, no network. It builds its own small scenes, saves none of them and writes one
JSON file. Each item says what was expected, what was seen and whether they match, and one that
fails does not stop the rest. The lines it answers are in tests/dive/ASSUMPTIONS.md.

It runs on Houdini 22.0.508 only; ``--any-build`` lifts that.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import traceback
from pathlib import Path

BUILD = "22.0.508"
ASSUMPTIONS = Path(__file__).resolve().parents[1] / "tests/dive/ASSUMPTIONS.md"
TIME_LIMIT = 170.0          # seconds; items not started by then are reported as skipped
CHECKS: list = []           # (id, expected, function)


def check(ids, expected):
    """Register a measurement. ``ids`` are the ASSUMPTIONS.md lines it answers."""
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
    return seen, (seen["wrangle edits Cd: Cd id changed"] and seen["transform: P id changed"]
                  and seen["same node recooked with new values: Cd id changed"]
                  and not seen["wrangle edits Cd: P id changed"])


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


@check("A06-merge-order", "in a Merge LOP the first input wins")
def merge_order(hou, kit):
    merge = kit.lop("merge", light(kit, 1.0), light(kit, 2.0))
    value = exposure_of(merge.stage())
    return {"inputs": [1.0, 2.0], "composed": value}, value == 1.0


@check("A07-active-layer", "activeLayer() holds only this node's own edits")
def active_layer(hou, kit):
    key = light(kit, 3.0)
    camera = kit.lop("camera", key, primpath="/cameras/dive")
    camera.setDisplayFlag(True)
    camera.stage()
    layer = camera.activeLayer()
    seen = {"has the camera": layer.GetPrimAtPath("/cameras/dive") is not None,
            "has the light from the node above": layer.GetPrimAtPath("/lights/key") is not None,
            "lastModifiedPrims": [str(p) for p in camera.lastModifiedPrims()]}
    return seen, seen["has the camera"] and not seen["has the light from the node above"]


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
    net = kit.geo()
    bad = kit.node(net, "object_merge", objpath1="/obj/dive_probe_nothing")
    return bad, kit.node(net, "null", bad)


@check("A10-error-geometry", "geometry() of a node that failed to cook returns None")
def error_geometry(hou, kit):
    bad, end = broken(kit)
    seen = {}
    for label, node in (("failing", bad), ("below", end)):
        try:
            geo = node.geometry()
            seen[label] = "None" if geo is None else f"{len(geo.points())} points"
        except Exception as error:  # noqa: BLE001
            seen[label] = f"raised {type(error).__name__}"
    seen["errors on the failing node"] = list(bad.errors())
    return seen, seen["failing"] == "None"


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
    return seen, raised == "OperationFailed" and bool(seen["errors"] or seen["errors below"])


# == parameters ===================================================================================
@check("A11-vector-names", "x y z for vectors, r g b for colors, 1 to 4 for attribcreate values")
def vector_names(hou, kit):
    net = kit.geo()
    wanted = (("box", "size", ["sizex", "sizey", "sizez"]),
              ("box", "divrate", ["divratex", "divratey", "divratez"]),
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


@check("A15-menu-int", "a menu's eval() is its index and evalAsString() its token")
def menu_values(hou, kit):
    color = kit.node(kit.geo(), "color")
    parm = color.parm("class")
    seen = {"eval": parm.eval(), "evalAsString": parm.evalAsString()}
    return seen, seen == {"eval": 2, "evalAsString": "point"}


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


# == running ======================================================================================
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


def measure(hou, out: Path, build: str):
    started = time.monotonic()
    report = {"build": build, "seconds": 0.0, "items": []}
    lines = assumption_lines()

    def write():
        report["seconds"] = round(time.monotonic() - started, 2)
        items = report["items"]
        report["summary"] = {
            "match": sum(i["matches"] is True for i in items),
            "differ": [n for i in items if i["matches"] is False for n in i["ids"]],
            "not measured": [n for i in items if i["matches"] is None for n in i["ids"]]}
        out.write_text(json.dumps(report, indent=1, default=str) + "\n", encoding="utf-8")

    kit = Kit(hou)
    for ids, expected, function in CHECKS:
        item = {"ids": ids, "assumption": [lines.get(i, "") for i in ids],
                "expected": expected, "seen": None, "matches": None}
        report["items"].append(item)
        if time.monotonic() - started > TIME_LIMIT:
            item["seen"] = "skipped: out of time"
        else:
            begun = time.monotonic()
            try:
                seen, matches = function(hou, kit)
                item["seen"], item["matches"] = seen, bool(matches)
            except Exception as error:  # noqa: BLE001 -- one item must not stop the rest
                item["seen"] = f"error: {type(error).__name__}: {error}"
                item["traceback"] = traceback.format_exc(limit=4)
            finally:
                kit.clean()
            item["seconds"] = round(time.monotonic() - begun, 2)
        print(f"{' '.join(ids):32} {item['matches']}", flush=True)
        write()             # after every item, so a crash or a hang still leaves the answers so far

    answered = {i for ids, _, _ in CHECKS for i in ids}
    for key, text in lines.items():
        if key not in answered:
            report["items"].append({"ids": [key], "assumption": [text], "expected": None,
                                    "seen": "no check for this line in the probe",
                                    "matches": None})
    write()
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", required=True, type=Path, help="the JSON file to write")
    parser.add_argument("--any-build", action="store_true", help=f"run on a build other than {BUILD}")
    args = parser.parse_args(argv)
    import hou  # noqa: PLC0415 -- only inside hython
    build = hou.applicationVersionString()
    if build != BUILD and not args.any_build:
        print(f"This is Houdini {build}. The probe is for {BUILD}; add --any-build to run anyway.")
        return 2
    report = measure(hou, args.out, build)
    print(json.dumps(report["summary"]))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
