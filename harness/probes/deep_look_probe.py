"""Does the every-level read hold in real Houdini? Run with hython, no window:

    hython harness/probes/deep_look_probe.py --out deep_look_probe.json

Builds its own scene in its own process; opens, saves and renders nothing. The
stand-in tests (tests/test_deep_look.py) cannot settle how Houdini reports a
broken shader, so each question here records what Houdini answered, and PASS or
FAIL only where the code depends on the answer.
"""
import argparse
import json
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "python"))

import hou  # noqa: E402
from pxr import UsdGeom  # noqa: E402

from synapse.server import introspection, shader_read  # noqa: E402

RESULTS = []


def ask(name, fn):
    began = time.time()
    try:
        answer = fn()
    except Exception as exc:  # noqa: BLE001 -- the answer is that it raised
        answer = {"pass": False, "raised": "%s: %s" % (type(exc).__name__, exc)}
    answer["question"], answer["seconds"] = name, round(time.time() - began, 3)
    RESULTS.append(answer)
    print(json.dumps(answer, default=str), flush=True)


def material(library, name, folder):
    """The stand-in's copper material, built with real nodes."""
    mat = library.createNode("subnet", name)
    for child in mat.children():
        child.destroy()
    good = os.path.join(folder, "col.exr").replace("\\", "/")
    open(good, "wb").close()

    def image(node_name, path, space=""):
        node = mat.createNode("mtlximage", node_name)
        node.parm("file").set(path)
        node.parm("filecolorspace").set(space)
        return node
    std = mat.createNode("mtlxstandard_surface", "std1")
    remap = mat.createNode("mtlxremap", "remap1")
    remap.setNamedInput("in", image("rough_tex", good, "srgb_texture"), "out")
    std.setNamedInput("base_color", image("col_tex", good), "out")
    std.setNamedInput("specular_roughness", remap, "out")
    std.setNamedInput("metalness", image("metal_tex", folder.replace("\\", "/") + "/gone.exr", "Raw"), "out")
    std.setNamedInput("normal", image("nrm_tex", good, "Raw"), "out")
    image("disp_tex", good, "Raw")
    out = mat.createNode("subnetconnector", "surface_output")
    out.parm("connectorkind").set("output")
    out.parm("parmname").set("surface")
    out.parm("parmtype").set("surface")
    out.setInput(0, std, 0)
    mat.setMaterialFlag(True)
    return mat


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    folder = tempfile.mkdtemp(prefix="synapse_deep_look_")
    stage = hou.node("/stage")
    library = stage.createNode("materiallibrary", "materiallibrary1")
    mat = material(library, "copper", folder)

    def from_stage():
        result = introspection.inspect_scene(root="/")
        paths = sorted(i["path"] for i in result["issues"])
        want = {mat.path() + "/" + n for n in ("rough_tex", "metal_tex", "nrm_tex")} | {mat.path()}
        return {"pass": want <= set(paths), "issues": result["issues"], "note": result.get("search_note")}
    ask("asked from the top: the four silent faults, four levels down", from_stage)

    def from_inside():
        result = introspection.inspect_scene(root=mat.path())
        lines = result.get("shader_nodes") or []
        text = "\n".join(lines)
        return {"pass": "base_color: col_tex" in text and "specular_roughness: remap1" in text,
                "shader_nodes": lines, "library": result.get("library"), "issues": result["issues"]}
    ask("asked with the material open: input names and sources are right", from_inside)

    def builder():
        # The Tab menu's own builder. Its Python entry point has not been
        # checked on this build, so a failure here means "not run", not "failed".
        try:
            import voptoolutils
            node = voptoolutils._setupMtlXBuilderSubnet(
                destination_node=library, name="builder1", mask=voptoolutils.MTLX_TAB_MASK,
                folder_label="MaterialX Builder") or library.node("builder1")
            node.children()
        except (ImportError, AttributeError, TypeError, hou.Error) as exc:
            return {"not_run": "%s: %s" % (type(exc).__name__, exc)}
        ends = [n.name() for n in shader_read.outputs_of(node.children())]
        return {"pass": bool(ends), "outputs": ends, "children": [
            (n.name(), n.type().name()) for n in node.children()],
            "checks": [(n.name(), t) for n, t in shader_read.checks(node.children(), shader_read.Disk())]}
    ask("the stock MaterialX builder: its output is recognised, and it raises no false alarm", builder)

    def broken_wire():
        bad = mat.createNode("mtlxadd", "bad_sig")
        bad.parm("signature").set("no_such_signature")
        library.cook(force=True)
        return {"bad_node_errors": list(bad.errors()), "bad_node_warnings": list(bad.warnings()),
                "material_errors": list(mat.errors()), "library_errors": list(library.errors()),
                "library_warnings": list(library.warnings())}
    ask("where Houdini reports a broken shader node: node, material or library", broken_wire)

    def inner_error():
        sop = hou.node("/obj").createNode("geo", "geo1").createNode("subnet", "outer")
        wrangle = sop.createNode("attribwrangle", "bad_vex")
        wrangle.parm("snippet").set("this is not vex;")
        wrangle.setDisplayFlag(True)
        try:
            sop.cook(force=True)
        except hou.OperationFailed:
            pass
        result = introspection.inspect_scene(root="/", max_depth=2)
        first = result["issues"][0]["path"] if result["issues"] else ""
        return {"pass": first.startswith(wrangle.path()), "first": first,
                "container_errors": list(sop.errors()), "issues": result["issues"][:5]}
    ask("a VEX error two levels down is listed before the subnet around it", inner_error)

    def cooks():
        before = {n.path(): n.cookCount() for n in library.allSubChildren() + stage.allSubChildren()
                  if hasattr(n, "cookCount")}
        introspection.inspect_scene(root="/")
        after = {p: hou.node(p).cookCount() for p in before}
        moved = {p: (before[p], after[p]) for p in before if before[p] != after[p]}
        return {"pass": not moved, "cooked_by_reading": moved}
    ask("reading cooks nothing", cooks)

    def expressions():
        hou.session.deep_look_ran = 0
        parm = mat.node("std1").parm("specular_roughness")
        parm.setExpression("setattr(hou.session, 'deep_look_ran', hou.session.deep_look_ran + 1) or 0.4",
                           hou.exprLanguage.Python)
        # Houdini runs a changed shader expression itself, once, when any node around
        # it is asked for its errors (measured on 22.0.508). So the
        # first look may run it once. SYNAPSE's own reading may add none.
        hou.session.deep_look_ran = 0
        introspection.inspect_scene(root="/stage")
        first = hou.session.deep_look_ran
        introspection.inspect_scene(root="/stage")
        introspection.inspect_scene(root=mat.path())
        ran = hou.session.deep_look_ran
        parm.deleteAllKeyframes()
        return {"pass": first <= 1 and ran == first, "first_look": first, "times_run": ran}
    ask("reading a material runs no expression beyond Houdini's own error check", expressions)

    def locked():
        rows = []
        for kind in ("sopcreate", "karmarendersettings", "componentgeometry", "karmaphysicalsky"):
            try:
                node = stage.createNode(kind)
            except hou.OperationFailed as exc:
                rows.append({"type": kind, "missing": str(exc)})
                continue
            rows.append({"type": kind, "locked": node.isLockedHDA(), "inside": len(node.allSubChildren()),
                         "inner_errors": sum(1 for n in node.allSubChildren() if n.errors())})
        leaf = mat.node("std1")
        result = introspection.inspect_scene(root="/stage")
        return {"assets": rows, "leaf_shader_is_locked_hda": leaf.isLockedHDA(),
                "note": result.get("search_note"), "issues": result["issues"][:8]}
    ask("healthy locked assets: how much is inside, and does it stay quiet", locked)

    def subnet():
        from synapse.server.handlers_node import NodeHandlerMixin
        geo = hou.node("/obj").createNode("geo", "collapse_check")
        grid = geo.createNode("grid")
        noise, mask, merge = (geo.createNode(kind) for kind in ("mountain", "attribblur", "merge"))
        noise.setInput(0, grid)
        mask.setInput(0, noise)
        merge.setInput(0, mask)
        merge.setInput(1, noise)
        merge.setInput(2, grid)
        merge.setDisplayFlag(True)
        points = len(merge.geometry().points())
        shader = material(library, "collapse", folder)
        inner = [shader.node("remap1"), shader.node("metal_tex")]     # wires in and out
        create = NodeHandlerMixin()._handle_create_node
        lops = hou.node("/obj").createNode("lopnet", "collapse_stage")
        cube, move, turn, layers = (lops.createNode(kind) for kind in ("cube", "xform", "xform", "merge"))
        move.setInput(0, cube)
        turn.setInput(0, move)
        layers.setInput(0, turn)
        layers.setInput(1, move)
        layers.setDisplayFlag(True)
        move.parm("tx").set(3)

        def staged():
            return [(str(p.GetPath()), str(UsdGeom.XformCache().GetLocalToWorldTransform(p)))
                    for p in lops.displayNode().stage().Traverse()]
        prims = staged()
        objects = hou.node("/obj").createNode("subnet", "collapse_rig")
        top, middle, last = (objects.createNode("null", name) for name in ("top", "middle", "last"))
        middle.setInput(0, top)
        last.setInput(0, middle)
        top.parm("tx").set(2)
        middle.parm("ry").set(30)
        last.parm("tz").set(1)
        world = last.worldTransform()
        rows, undone = {}, {}
        for label, parent, nodes in (("sop", geo, [noise, mask]), ("material", shader, inner),
                                     ("lop", lops, [move, turn]), ("lop_end", lops, [turn, layers]),
                                     ("object", objects, [middle])):
            before = sorted(n.path() for n in parent.children())
            rows[label] = create({"parent": parent.path(), "type": "subnet", "name": "packed",
                                  "contents": [n.path() for n in nodes]})
            if label == "sop":
                rows["same_points"] = len(merge.geometry().points()) == points
            elif parent is lops:
                rows["same_stage_" + label] = bool(prims) and staged() == prims
            elif parent is objects:
                rows["same_place"] = last.worldTransform().isAlmostEqual(world)
            hou.undos.performUndo()      # this scratch session only
            undone[label] = sorted(n.path() for n in parent.children()) == before
        clean = all("wire_errors" not in rows[k] and "note" not in rows[k] for k in undone)
        same = all(rows[k] for k in ("same_points", "same_stage_lop", "same_stage_lop_end", "same_place"))
        return {"pass": clean and same and all(undone.values()),
                "rows": rows, "one_undo_restores": undone}
    ask("collapsing keeps every wire, in geometry, a material, Solaris and objects, and undoes in one step", subnet)

    def repair():
        from synapse.server.handlers import SynapseHandler
        handler = SynapseHandler.__new__(SynapseHandler)      # no server: the write path only
        shader = material(library, "repair", folder)
        tex, remap = shader.node("rough_tex"), shader.node("remap1")
        space, rows = tex.parm("filecolorspace"), {}
        rows["menu"] = list(space.menuItems())
        rows["raw"] = handler._handle_set_parm({"node": tex.path(), "repair": True})
        landed = space.evalAsString()
        hou.undos.performUndo()      # this scratch session only
        rows["raw_undone"] = space.evalAsString() == "srgb_texture"
        remap.bypass(True)
        rows["bypass"] = handler._handle_set_parm({"node": remap.path(), "repair": True})
        on = not remap.isBypassed()
        hou.undos.performUndo()
        rows["bypass_undone"] = remap.isBypassed()
        return {"pass": landed == "Raw" and on and rows["raw"]["repaired"] and rows["bypass"]["repaired"]
                and rows["raw_undone"] and rows["bypass_undone"], "rows": rows}
    ask("a shader repair lands, is read back, and one undo takes it back", repair)

    def report():
        from synapse.panel import report_action
        text = report_action.make(lambda fn, **_kw: fn())
        saved = text.rsplit("Full report: `", 1)[-1].rstrip("`")
        page = open(saved, encoding="utf-8").read()
        os.remove(saved)
        return {"pass": "every level" in text and mat.path() + "/rough_tex" in page
                and page.rstrip().endswith("</html>"), "chat": text}
    ask("the scene report names the planted faults and says what it did not read", report)

    def speed():
        hou.setUpdateMode(hou.updateMode.Manual)      # else every new node recooks the library: 12 minutes
        for n in range(200):
            material(library, "mat%03d" % n, folder)
        count = len(stage.allSubChildren())
        began = time.time()
        result = introspection.inspect_scene(root="/stage")
        took = time.time() - began
        return {"pass": took < 2.0 and "every level" in result["search_note"],
                "nodes": count, "read_seconds": round(took, 3), "note": result["search_note"]}
    ask("200 materials are read in under 2 seconds on the main thread", speed)

    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump({"build": hou.applicationVersionString(), "results": RESULTS}, handle,
                  indent=1, default=str)
    failed = [r["question"] for r in RESULTS if r.get("pass") is False]
    print("FAILED: %s" % failed if failed else "ALL PASSED")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
