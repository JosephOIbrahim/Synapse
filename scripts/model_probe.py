"""Asks real Houdini whether the typed modeling works: the vessels, the cut, and "check this mesh".

    hython scripts/model_probe.py --out model_panel_probe.json
    hython scripts/model_probe.py --out model_panel_repeat.json --check-only      without the vessels and cuts

Runs only without a window. It clears the scene, saves no .hip file and renders nothing. The check is
tried on Houdini's own shapes and test characters, where a warning is probably a false alarm, and on
faults planted in them.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

LINES = {"make a glass": "vessel", "make a bottle": "vessel", "make a bowl": "vessel",
         "cut and bevel these": "cut_and_bevel", "check this mesh": "model_check"}
BALL = ("sphere", {"type": "polymesh", "rows": 24, "cols": 48})
BODY = ("box", {"sizex": 2.0, "sizey": 0.4, "sizez": 1.0})
CUTTER = ("tube", {"type": "poly", "cap": 1, "rad1": 0.08, "rad2": 0.08, "height": 1.0, "cols": 32})
WITH_UVS = (BALL, ("uvunwrap", {}), ("normal", {"type": "typevertex"}))
SHEET = ("grid", {"sizex": 1.0, "sizey": 1.0})
#: Corners in another order than they are stored: (chain, faces to ask Houdini about one by one).
ORDERS = {
    "one face turned over": (WITH_UVS + (("reverse", {"group": "500"}),), (499, 500, 501)),
    "a third of the faces turned over": (WITH_UVS + (("reverse", {"group": "0-1000:1/3"}),), (0, 1, 2, 3, 600, 1000)),
    "one face started at another corner": (
        WITH_UVS + (("reverse", {"group": "500", "vtxsort": "shift", "vtxuoff": 1}),), (499, 500, 501)),
    "every face turned over": (WITH_UVS + (("reverse", {}),), (0, 500, 1000)),
}
#: Chains of (node type, parms) whose result is clean.
SHAPES = {
    "box": (("box", {}),), "ball": (BALL,), "triangle ball": (("sphere", {"type": "poly"}),),
    "capped tube": (("tube", {"type": "poly", "cap": 1}),), "open tube": (("tube", {"type": "poly"}),),
    "ring": (("torus", {"type": "poly"}),), "grid": (("grid", {}),), "dodecahedron": (("platonic", {"type": 4}),),
    "teapot": (("platonic", {"type": 6}),), "letters": (("font", {"text": "ABO&g8"}),),
    "thick letters": (("font", {"text": "ABO&g8"}), ("polyextrude::2.0", {"dist": 0.2, "outputback": 1})),
    "smoothed box": (("box", {}), ("subdivide", {"iterations": 3})),
    "remeshed ball": (BALL, ("remesh::2.0", {})),
    "mesh from a volume": (BALL, ("vdbfrompolygons", {"voxelsize": 0.05}), ("convertvdb", {"conversion": "poly"})),
}
CHARACTERS = ("testgeometry_pighead", "testgeometry_rubbertoy", "testgeometry_squab", "testgeometry_tommy",
              "testgeometry_crag", "testgeometry_shaderball::2.0", "testgeometry_templatebody",
              "testgeometry_templatehead", "testgeometry_capybara", "testgeometry_electra::2.0",
              "testgeometry_otto")
#: Fault: (what runs after the ball, words the check must use).
FAULTS = {
    "one face turned over": (("reverse", {"group": "500"}), "disagree about which side"),
    "whole ball inside out": (("reverse", {}), "inside out"),
    "a face missing": (("attribwrangle", {"class": "detail", "snippet": "removeprim(0, 500, 0);"}), "no bigger than a face"),
    "a face twice": (("attribwrangle", {"class": "detail", "snippet": (
        'int p[] = primpoints(0, 500); addprim(0, "poly", p);')}), "more than two faces"),
    "a stray point": (("attribwrangle", {"class": "detail", "snippet": "addpoint(0, {0, 0, 0});"}), "no face"),
    "a face crushed to a point": (("attribwrangle", {"class": "detail", "snippet": (
        'int p[] = primpoints(0, 500); foreach (int n; p) setpointattrib(0, "P", n, vector(point(0, "P", p[0])));')}),
        "almost no area"),
    "a point dragged past the next one": (("attribwrangle", {"class": "detail", "snippet": (
        'int p[] = primpoints(0, 500); vector a = point(0, "P", p[0]); vector b = point(0, "P", p[1]); '
        'setpointattrib(0, "P", p[0], a + 2.5 * (b - a));')}), "bow tie"),
    "faces not joined": (("attribwrangle", {"class": "detail", "snippet": (
        'int p[] = primpoints(0, 500); int q[]; foreach (int n; p) append(q, addpoint(0, vector(point(0, "P", n)))); '
        'removeprim(0, 500, 0); addprim(0, "poly", q);')}), "without being joined"),
}


def timed(func):
    start = time.perf_counter()
    result = func()
    return result, round(time.perf_counter() - start, 2)


def obj_of(hou, name, chain):
    obj = hou.node("/obj").createNode("geo", name)
    node = None
    for kind, parms in chain:
        last, node = node, obj.createNode(kind)
        if last is not None:
            node.setInput(0, last)
        for parm, value in parms.items():
            node.parm(parm).set(value)
    node.setDisplayFlag(True)
    node.setRenderFlag(True)
    return obj


def pick(hou, *nodes):
    hou.clearAllSelected()
    for node in nodes:
        node.setSelected(True)


def warnings(report):
    return ["%s: %s" % (key, line) for key in ("failed", "unsure") for line in report[key]]


def build(hou, facts, passed, name, make, which):
    """Build it, undo it, build it again, and keep what the panel would say."""
    from synapse.model import setups
    before = [n.path() for n in hou.node("/obj").children()]
    make()
    hou.undos.performUndo()
    passed[name + ": one undo takes it away"] = [n.path() for n in hou.node("/obj").children()] == before
    made, seconds = timed(make)
    said = setups.words(which, made)
    facts[name] = {"seconds": seconds, "said": said}
    passed[name + ": the check runs and finds nothing wrong"] = (
        bool(made.get("check")) and "Failed: " not in said and "Unsure: " not in said)
    return made


def ask_the_setups(hou, facts, passed):
    from synapse.model import setups
    from synapse.prompts import reader
    from synapse.prompts.world import World

    facts["read_as"] = {line: reader.read(line, World()).action for line in LINES}
    passed["every line is read"] = facts["read_as"] == LINES
    for shape in ("glass", "bottle", "bowl"):
        hou.clearAllSelected()
        build(hou, facts, passed, shape, lambda: setups.make("vessel", hou, shape=shape), "vessel")

    body = obj_of(hou, "body", (BODY,))
    tools = [obj_of(hou, "cutter%d" % n, (CUTTER,)) for n in (0, 1)]
    for tool, x in zip(tools, (-0.5, 0.5)):
        tool.parm("tx").set(x)
    pick(hou, body, *tools)
    made = build(hou, facts, passed, "cut", lambda: setups.make("cut_and_bevel", hou), "cut_and_bevel")
    corners = {n: hou.node("%s/%s" % (made["home"], n)).geometry().intrinsicValue("primitivecount")
               for n in ("BODY", "CUT", "OUT")}
    facts["cut"].update(faces=corners, edges_found=made.get("edges_found"))
    passed["cut: two holes go right through"] = "Holes right through: 2 in" in facts["cut"]["said"]
    passed["cut: the edges are beveled"] = bool(made.get("edges_found")) and corners["OUT"] > corners["CUT"]
    sheet = obj_of(hou, "sheet", (SHEET,))
    pick(hou, body, sheet)
    try:
        setups.make("cut_and_bevel", hou)
        facts["open_cutter"] = None
    except setups.Refused as exc:
        facts["open_cutter"] = str(exc)
    passed["an open cutter is refused"] = "open edges" in (facts["open_cutter"] or "")


def ask_the_check(hou, facts, passed):
    """The mesh check on Houdini's own shapes, on planted faults and on test characters."""
    from synapse.model import mesh_check

    shapes = facts["shapes"] = {}
    for name, chain in SHAPES.items():
        obj = obj_of(hou, "shape", chain)
        report = mesh_check.check_model(obj.displayNode(), hou=hou)
        shapes[name] = {"read": report["read"], "warnings": warnings(report), "notes": report["notes"],
                        "not_checked": report["not_checked"]}
        obj.destroy()
    passed["every polygon shape is read"] = all(
        s["read"].startswith("Read ") and not any("Not read" in line for line in s["not_checked"])
        for name, s in shapes.items() if name != "teapot")
    # Houdini makes the teapot from Bezier surfaces, which the check doesn't read
    passed["the teapot is named as not read"] = "Not read: 33 BezierSurface primitives." in shapes["teapot"]["not_checked"]
    passed["no warning on Houdini's own shapes"] = not any(
        s["warnings"] for name, s in shapes.items() if name != "teapot")

    found = facts["planted"] = {}
    for name, (fault, words) in FAULTS.items():
        obj = obj_of(hou, "planted", (BALL, fault))
        report = mesh_check.check_model(obj.displayNode(), hou=hou)
        found[name] = warnings(report) + report["notes"]
        passed["planted, " + name] = any(words in line for line in found[name])
        obj.destroy()

    characters = facts["characters"] = {}                    # read these, no pass mark: they may have real faults
    for kind in CHARACTERS:
        try:
            obj = obj_of(hou, "character", ((kind, {}), ("unpack", {})))
            node = obj.displayNode()
            _, cook = timed(lambda: node.cook(force=True))
            report, seconds = timed(lambda: mesh_check.check_model(node, hou=hou))
            characters[kind] = {"cook_seconds": cook, "check_seconds": seconds, "read": report["read"],
                                "warnings": warnings(report), "notes": report["notes"],
                                "not_checked": report["not_checked"], "way": report["way"]}
            if report["way"] == "bulk" and report["facts"]["faces"] < 30_000:           # asking takes a while
                one, other = mesh_check.read_houdini(node, hou=hou), mesh_check.read_houdini(node)
                passed["both reads agree on " + kind] = (
                    (one.faces, one.uv, one.normals, one.sign) == (other.faces, other.uv, other.normals, other.sign))
            obj.destroy()
        except hou.Error as exc:
            characters[kind] = {"error": str(exc)}


def ask_the_order(hou, facts, passed):
    """Whether points, UVs and normals stay on their corners when faces were reversed, in both reads."""
    from synapse.model import mesh_check

    orders, compare = facts["orders"] = {}, mesh_check._unsettled_order
    for name, (chain, some) in ORDERS.items():
        obj = obj_of(hou, "order", chain)
        node, one_by_one = obj.displayNode(), []

        def counted(*args):
            found = compare(*args)
            one_by_one.append(len(found))
            return found

        mesh_check._unsettled_order = counted
        try:
            quick, slow = mesh_check.read_houdini(node, hou=hou), mesh_check.read_houdini(node)
        finally:
            mesh_check._unsettled_order = compare
        geo, starts = node.geometry(), [0]
        for face in slow.faces:
            starts.append(starts[-1] + len(face))
        right = {}
        for k in some:                                       # each corner asked by itself
            corners, at = geo.prim(k).vertices(), slice(starts[k], starts[k + 1])
            for read, mesh in (("bulk", quick), ("face by face", slow)):
                right["face %d, %s" % (k, read)] = (
                    mesh.faces[k] == [v.point().number() for v in corners]
                    and bool(mesh.uv) and mesh.uv[at] == [tuple(v.attribValue("uv")) for v in corners]
                    and bool(mesh.normals) and mesh.normals[at] == [tuple(v.attribValue("N")) for v in corners])
        orders[name] = {"way": quick.way, "right": right, "asked_one_by_one": one_by_one,
                        "stored": [v.linearNumber() for v in geo.prim(some[1]).vertices()],
                        "stored_after_sort": after_sort(hou, geo, some[1])}
        passed["corners, %s: the bulk read works" % name] = quick.way == "bulk"
        passed["corners, %s: points, UVs and normals are Houdini's own" % name] = all(right.values())
        passed["corners, %s: both reads agree" % name] = (
            (quick.faces, quick.uv, quick.normals, quick.sign) == (slow.faces, slow.uv, slow.normals, slow.sign))
        obj.destroy()


def after_sort(hou, geo, face):
    """Where Sort stores this face's corners: in a row is right. Or why it couldn't be told."""
    from synapse.model import mesh_check
    try:
        done = mesh_check._verb(hou, "sort", mesh_check.ORDER, geo)
        return [v.linearNumber() for v in done.prim(face).vertices()]
    except Exception as exc:  # noqa: BLE001 -- the reason is the answer
        return "%s: %s" % (type(exc).__name__, exc)


def scene(hou, node):
    """What an artist could notice after a check: nodes, undo list, selection, flags and the mesh itself.

    The mark for unsaved changes isn't here: hython always says there are some.
    """
    geo = node.geometry()
    return {"attributes": [[a.name() for a in of()] for of in (
                geo.pointAttribs, geo.primAttribs, geo.vertexAttribs, geo.globalAttribs)],
            "counts": [geo.intrinsicValue(n) for n in ("pointcount", "primitivecount", "vertexcount")],
            "positions": hash(geo.pointFloatAttribValues("P")), "cooks": node.cookCount(),
            "nodes": [n.path() for n in hou.node("/").allSubChildren()], "undo": list(hou.undos.undoLabels()),
            "selected": [n.path() for n in hou.selectedNodes()], "display": node.isDisplayFlagSet(),
            "render": node.isRenderFlagSet(), "shown": node.parent().displayNode().path(),
            "frame": hou.frame()}


def without(hou, **changed):
    """hou for the reader, with some of its names replaced."""
    names = {n: getattr(hou, n) for n in ("Geometry", "primType", "attribType", "sopNodeTypeCategory")}
    return SimpleNamespace(**dict(names, **changed))


class Stops:
    """A verb that takes its settings and then fails, halfway through the read."""

    def setParms(self, _parms):
        pass

    def execute(self, _out, _inputs):
        raise RuntimeError("stopped by the probe")


def ask_the_read(hou, facts, passed):
    """The bulk read: right, fast, said, and with nothing left in the scene, also when it fails."""
    from synapse.model import mesh_check, selected

    big = obj_of(hou, "big", (("sphere", {"type": "polymesh", "rows": 317, "cols": 632}),))
    node = big.displayNode()
    node.cook(force=True)
    pick(hou, big)
    before = scene(hou, node)
    quick, facts["read_seconds_bulk"] = timed(lambda: mesh_check.read_houdini(node, hou=hou))
    facts["read_way"] = quick.way
    passed["the bulk read works"] = quick.way == "bulk"
    after = scene(hou, node)
    facts["scene_changes"] = {k: [before[k], after[k]] for k in before if before[k] != after[k]}
    passed["the read leaves the scene as it was"] = before == after
    slow, facts["read_seconds_face_by_face"] = timed(lambda: mesh_check.read_houdini(node))
    passed["both reads agree"] = (quick.points, quick.faces, quick.sign) == (slow.points, slow.faces, slow.sign)

    said, facts["check_seconds"] = timed(lambda: selected.check_selected(hou))
    facts["check_said"], facts["check_faces"] = said, len(slow.faces)
    passed["the check says what it read"] = "Nothing looked wrong" in said and "Read " in said
    passed["200,000 faces take under 20 s"] = facts["check_seconds"] < 20

    small = obj_of(hou, "small", (BALL,))
    node = small.displayNode()
    broken = facts["broken_read"] = {}
    node.cook(force=True)
    before = scene(hou, node)
    right = mesh_check.read_houdini(node)
    for name, category in (
            ("no verb", lambda: SimpleNamespace(nodeVerb=lambda _name: None)),
            ("a verb that stops", lambda: SimpleNamespace(nodeVerb=lambda _name: Stops()))):
        mesh = mesh_check.read_houdini(node, hou=without(hou, sopNodeTypeCategory=category))
        broken[name] = mesh.way
        passed["a failed read, %s: said, still right, scene as it was" % name] = (
            mesh.way.startswith("face by face: ") and mesh.faces == right.faces and scene(hou, node) == before)
    uv = obj_of(hou, "uv", WITH_UVS).displayNode()
    one, other = mesh_check.read_houdini(uv, hou=hou), mesh_check.read_houdini(uv)
    passed["UVs and normals stay on their corners"] = (
        one.way == "bulk" and bool(one.uv) and bool(one.normals) and (one.uv, one.normals) == (other.uv, other.normals))
    pick(hou, hou.node("/obj").createNode("cam"))
    facts["camera"] = selected.check_selected(hou)
    passed["a camera is not called a mesh"] = "Nothing looked wrong" not in facts["camera"]


def ask_the_seam(hou, facts):
    """The test character's edges that meet without being joined: what differs between the two sides."""
    from synapse.model import mesh_check
    node = obj_of(hou, "seam", (("testgeometry_tommy", {}), ("unpack", {}))).displayNode()
    geo = node.geometry()
    mesh = mesh_check.read_houdini(node, hou=hou)
    m = mesh_check.measure(mesh.points, mesh.faces, mesh.sign)
    piece = {i: n for n, shell in enumerate(m["shells"], 1) for i in shell["faces"]}
    sides = Counter(" and ".join(sorted("piece %d" % piece[i] for _, i in same)) for same in m["unjoined"])
    ends = [mesh.points[p] for same in m["unjoined"] for pair, _ in same for p in pair]
    differ = {}
    for attr in geo.primAttribs():
        pairs = Counter(str([geo.prim(mesh.numbers[i]).attribValue(attr) for _, i in same]) for same in m["unjoined"])
        differ[attr.name()] = dict(pairs.most_common(6))
    facts["seam"] = {
        "places": len(m["unjoined"]), "sides": dict(sides), "face_attributes_on_the_two_sides": differ,
        "faces_a_piece": {str(n): len(shell["faces"]) for n, shell in enumerate(m["shells"], 1)},
        "bounds_a_piece": {str(n): [shell["low"], shell["high"]] for n, shell in enumerate(m["shells"], 1)},
        "from": [min(c) for c in zip(*ends)] if ends else None, "to": [max(c) for c in zip(*ends)] if ends else None,
        "size": m["size"], "some": [[(pair, i) for pair, i in same] for same in m["unjoined"][:12]],
        "groups": {g.name(): g.primCount() for g in geo.primGroups()}}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--check-only", action="store_true", help="leave out the vessels and cuts")
    args = ap.parse_args(argv)
    if args.out.exists() or args.out.suffix != ".json":
        ap.error("--out must be a new .json file")
    import hou
    if hou.isUIAvailable():
        raise SystemExit("Run this with hython, not in an open Houdini: it clears the scene.")
    data = {"houdini": hou.applicationVersionString(), "passed": {}, "facts": {}}
    try:
        hou.hipFile.clear(suppress_save_prompt=True)
        if not args.check_only:
            ask_the_setups(hou, data["facts"], data["passed"])
        ask_the_check(hou, data["facts"], data["passed"])
        ask_the_order(hou, data["facts"], data["passed"])
        ask_the_read(hou, data["facts"], data["passed"])
        ask_the_seam(hou, data["facts"])
    except Exception:  # noqa: BLE001 -- a failure is an answer too
        data["traceback"] = traceback.format_exc()
        print(data["traceback"])
    data["go"] = "traceback" not in data and all(data["passed"].values())
    args.out.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
    print(json.dumps(data["passed"], indent=1))
    print("go:", data["go"], "->", args.out)


if __name__ == "__main__":
    main()
