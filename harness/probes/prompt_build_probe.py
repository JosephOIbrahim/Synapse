"""Do typed prompts build the right thing in real Houdini? Run with hython, no window:

    hython harness/probes/prompt_build_probe.py --out prompt_build_probe.json

Each line goes the way it does in the panel: the scene is read (prompt_world), the line is
read against it (prompts.reader), and a setup is built by the recipe engine with a ticket.
What was built is then read from the stage, not from the receipt, and one undo has to put
the network back. The chat, the typed yes and renders need a window and are not covered.
Works in its own process and temporary folder, and never opens or saves a scene.
"""
import argparse
import json
import os
import sys
import tempfile
import time
import traceback
from types import SimpleNamespace

FOLDER = tempfile.mkdtemp(prefix="synapse_prompt_build_")
os.environ["SYNAPSE_SCENE_RECIPES"] = "1"
os.environ["SYNAPSE_RECIPE_DIR"] = os.path.join(FOLDER, "library")       # never the artist's own
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "python"))

import hou  # noqa: E402
from pxr import Gf, Usd, UsdGeom, UsdLux, UsdShade  # noqa: E402

from synapse.panel import prompt_saved, prompt_world  # noqa: E402
from synapse.prompts import reader  # noqa: E402
from synapse.prompts.actions import ACTIONS  # noqa: E402
from synapse.scene_recipes import surface  # noqa: E402
from synapse.server.handlers import SynapseHandler  # noqa: E402

RESULTS = []
STAGE = hou.node("/stage")
HANDLER = SynapseHandler.__new__(SynapseHandler)      # no server: the write path only


def ask(name, fn):
    began = time.time()
    try:
        answer = fn()
    except Exception as exc:  # noqa: BLE001 -- the answer is that it raised
        answer = {"pass": False, "raised": "%s: %s" % (type(exc).__name__, exc), "trace": traceback.format_exc()}
    answer["question"], answer["seconds"] = name, round(time.time() - began, 3)
    RESULTS.append(answer)
    print(json.dumps(answer, default=str), flush=True)


def scene(up="Y", moved=None, ground="up"):
    """A ground and a crate from SOPs, displayed on /stage. The crate is 1 by 1 by 3, base on the ground.

    ``moved``: "lop" moves, turns and doubles it on the stage; "sop" models it 5 units off its origin.
    """
    for net in (STAGE, hou.node("/obj")):
        for child in net.children():
            child.destroy()
    tail = None
    for name, kind in (("ground", "grid"), ("crate", "box")):
        geo = hou.node("/obj").createNode("geo", name)
        shape = geo.createNode(kind)
        if kind == "grid":
            shape.parmTuple("size").set((20, 20))
            if up == "Z":
                shape.parm("orient").set("xy")
            if (up == "Z") == (ground == "up"):      # an xy grid faces down
                turned = geo.createNode("reverse")
                turned.setInput(0, shape)
                shape = turned
        else:
            aside = 5 if moved == "sop" else 0
            shape.parmTuple("size").set((1, 3, 1) if up == "Y" else (1, 1, 3))
            shape.parmTuple("t").set((aside, 1.5, 0) if up == "Y" else (aside, 0, 1.5))
        shape.setDisplayFlag(True)
        shape.setRenderFlag(True)
        lop = STAGE.createNode("sopimport", "bring_" + name)
        lop.parm("soppath").set(shape.path())
        lop.parm("asreference").set(0)
        lop.parm("enable_pathprefix").set(1)
        lop.parm("pathprefix").set("/world/" + name)
        if tail is not None:
            lop.setInput(0, tail)
        tail = lop
    if moved == "lop":
        move = STAGE.createNode("xform", "move_crate")
        move.setInput(0, tail)
        move.parm("primpattern").set("/world/crate")
        move.parmTuple("t").set((4, 0, 0))
        move.parmTuple("r").set((0, 30, 0) if up == "Y" else (0, 0, 30))
        move.parm("scale").set(2)
        tail = move
    if up == "Z":
        axis = STAGE.createNode("configurelayer", "z_up")
        axis.setInput(0, tail)
        axis.parm("setupaxis").set(1)
        axis.parm("upaxis").set("z")
        tail = axis
    tail.setDisplayFlag(True)
    stage = tail.stage()
    got = UsdGeom.GetStageUpAxis(stage)
    if got != up:
        raise RuntimeError("the test scene is %s up, not %s" % (got, up))
    return stage


def names():
    return sorted(n.path() for net in (STAGE, hou.node("/obj")) for n in net.allSubChildren())


def typed(line):
    """What the panel would do with ``line``: the world, the reading, and the build's answer."""
    world = prompt_world.gather(hou, line)
    got = reader.read(line, world)
    row = {"line": line, "route": got.route, "action": got.action, "values": dict(got.values),
           "asks": got.asks, "why": got.why, "world_read": world.read}
    if got.action is None or not ACTIONS[got.action].recipe or got.asks:
        return row, None
    ticket = surface.issue_ticket()
    try:
        done = HANDLER._handle_solaris_build_graph({
            "recipe": got.action, "recipe_values": dict(got.values), "parent": "/stage", surface.TICKET: ticket})
    finally:
        surface.withdraw(ticket)
    row["receipt"] = done.get("receipt_text")
    row["outcome"] = (done.get("receipt") or {}).get("outcome")
    return row, STAGE.displayNode().stage()


def build(line, action, look, up="Y", camera=False, moved=None, ground="up"):
    """Type ``line``, check what stands on the stage with ``look``, then undo once."""
    scene(up, moved, ground)
    if camera:
        shot = STAGE.createNode("camera", "shot")
        shot.setInput(0, STAGE.displayNode())
        shot.setDisplayFlag(True)
    before, shown = names(), STAGE.displayNode().path()
    row, stage = typed(line)
    row["seen"] = look(stage) if stage is not None else {"ok": False}
    row["added"] = [p for p in names() if p not in before]
    hou.undos.performUndo()      # this scratch session only
    row["one_undo_restores"] = names() == before and STAGE.displayNode().path() == shown
    row["pass"] = bool(row["action"] == action and row.get("outcome") == "built"
                       and row["seen"]["ok"] and row["one_undo_restores"])
    return row


def scatter_points():
    """Where the Scatter node put its copies, as plain numbers; [] when no such node was built."""
    node = next((n for n in STAGE.children() if n.type().name() == "scatterinstances"), None)
    if node is None:
        return []
    return [tuple(p) for prim in node.stage().Traverse() if prim.IsA(UsdGeom.PointInstancer)
            for p in UsdGeom.PointInstancer(prim).GetPositionsAttr().Get()]


def copies(count, up):
    """The number of copies drawn, whether the original shows, and whether each copy stands on its
    point: base on the ground, as tall as the original, and over the point it was given."""
    def look(stage):
        # The points the Scatter node chose. The wrangle after it moves the copies on purpose, so
        # its own positions are not where a copy should stand. Asking that node for its stage
        # rewinds the stage already in hand, so its points are copied out before the final one is read.
        points = scatter_points()
        stage = STAGE.displayNode().stage()
        placed, stands, worst = [], [], []
        u = 1 if up == "Y" else 2
        cache = UsdGeom.BBoxCache(0, [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])
        tall = cache.ComputeWorldBound(stage.GetPrimAtPath("/world/crate")).ComputeAlignedRange().GetSize()[u]
        for prim in Usd.PrimRange(stage.GetPseudoRoot(), Usd.TraverseInstanceProxies()):
            if prim.IsA(UsdGeom.PointInstancer):
                xforms = UsdGeom.PointInstancer(prim).ComputeInstanceTransformsAtTime(0, 0)
                placed += list(xforms)
                for i, point in enumerate(points):
                    box = cache.ComputePointInstanceWorldBound(UsdGeom.PointInstancer(prim), i).ComputeAlignedRange()
                    middle = box.GetMidpoint()
                    off = [abs(box.GetMin()[u]), abs(box.GetSize()[u] - tall)] + [
                        abs(middle[a] - point[a]) for a in range(3) if a != u]
                    stands.append(max(off) < 0.01)
                    worst.append(max(off))
        root = stage.GetPrimAtPath("/scatter")
        if not placed and root:
            cache = UsdGeom.XformCache()
            placed = [cache.GetLocalToWorldTransform(p) for group in root.GetChildren()
                      for p in group.GetChildren() if p.IsInstance()]
        crate = stage.GetPrimAtPath("/world/crate")
        original = UsdGeom.Imageable(crate).ComputeVisibility() if crate else "gone"
        rise = Gf.Vec3d(0, 1, 0) if up == "Y" else Gf.Vec3d(0, 0, 1)
        lean = [round(Gf.Dot(m.TransformDir(rise).GetNormalized(), rise), 3) for m in placed]
        low = [round(m.ExtractTranslation()[1 if up == "Y" else 2], 3) for m in placed]
        return {"ok": len(placed) == count and original != UsdGeom.Tokens.invisible and original != "gone"
                and bool(stands) and all(stands),
                "copies": len(placed), "original": original, "original_height": round(tall, 3),
                "standing": sum(stands), "furthest_off": round(max(worst, default=-1), 4),
                "straightest_and_least": [max(lean, default=None), min(lean, default=None)],
                "heights": [min(low, default=None), max(low, default=None)],
                "types": sorted({p.GetTypeName() for p in stage.Traverse()})}
    return look


def kinds(wanted, least=1):
    def look(stage):
        found = [str(p.GetPath()) for p in stage.Traverse() if p.GetTypeName() == wanted]
        return {"ok": len(found) >= least, "found": found}
    return look


def lights(stage):
    found = [str(p.GetPath()) for p in stage.Traverse() if p.HasAPI(UsdLux.LightAPI)]
    return {"ok": len(found) >= 3, "found": found}


def painted(stage):
    crate = next(p for p in Usd.PrimRange(stage.GetPrimAtPath("/world/crate")) if p.IsA(UsdGeom.Mesh))
    bound, _rel = UsdShade.MaterialBindingAPI(crate).ComputeBoundMaterial()
    rough = [i.Get() for p in Usd.PrimRange(bound.GetPrim()) for i in UsdShade.Shader(p).GetInputs()
             if p.IsA(UsdShade.Shader) and i.GetBaseName() == "specular_roughness"] if bound else []
    return {"ok": bool(bound) and any(v is not None and abs(v - 0.35) < 1e-4 for v in rough),
            "material": str(bound.GetPath()) if bound else None, "roughness": rough}


def lens(stage):
    made = [UsdGeom.Camera(p) for p in stage.Traverse() if p.IsA(UsdGeom.Camera)]
    # USD keeps a lens in tenths of a scene unit.
    millimeters = [c.GetFocalLengthAttr().Get() * UsdGeom.GetStageMetersPerUnit(stage) * 100 for c in made]
    return {"ok": len(made) == 1 and abs(millimeters[0] - 35) < 1e-3, "lens": millimeters}


def saved_network():
    """Saved and inserted with the calls that run after the typed yes."""
    scene()
    nodes = list(STAGE.children())
    for node in nodes:
        node.setSelected(True, clear_all_selected=node is nodes[0])
    row, _none = typed("save the selected nodes as crate yard")
    panel = SimpleNamespace()
    said = prompt_saved.do(panel, "network_save", {**row["values"], "nodes": tuple(n.path() for n in nodes)})
    before = names()
    again, _none = typed("insert my saved network crate yard")
    plan = prompt_saved.plan(panel, SimpleNamespace(action="network_insert", asks=None, values=again["values"]))
    inserted = prompt_saved.do(panel, "network_insert", again["values"])
    added = [p for p in names() if p not in before]
    hou.undos.performUndo()
    return {"pass": row["action"] == "network_save" and again["action"] == "network_insert"
            and len(added) > len(nodes) and names() == before,
            "save": row, "said": said, "insert": again, "plan": plan, "inserted": inserted,
            "added": added, "one_undo_restores": names() == before}


def stays_put(line):
    """A line that must not build: it is read and nothing changes."""
    scene()
    before = names()
    row, stage = typed(line)
    row["pass"] = stage is None and names() == before
    return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    for name, *call in (
        ("scatter, Y up, following the ground", "scatter 40 crates on the ground", "scatter_copies", copies(40, "Y")),
        ("scatter, Y up, upright", "scatter 40 crates on the ground, upright", "scatter_copies", copies(40, "Y")),
        ("scatter, Z up, following the ground", "scatter 40 crates on the ground", "scatter_copies", copies(40, "Z"), "Z"),
        ("scatter, Z up, upright", "scatter 40 crates on the ground, upright", "scatter_copies", copies(40, "Z"), "Z"),
        ("scatter, a moved object", "scatter 40 crates on the ground", "scatter_copies", copies(40, "Y"), "Y", False, "lop"),
        ("scatter, a moved object, Z up", "scatter 40 crates on the ground", "scatter_copies", copies(40, "Z"), "Z", False, "lop"),
        ("scatter, modeled off its origin", "scatter 40 crates on the ground", "scatter_copies", copies(40, "Y"), "Y", False, "sop"),
        ("scatter, ground facing down", "scatter 40 crates on the ground", "scatter_copies", copies(40, "Y"), "Y", False, None, "down"),
        ("scatter, ground facing down, Z up", "scatter 40 crates on the ground", "scatter_copies", copies(40, "Z"), "Z", False, None, "down"),
        ("light rig", "give me a light rig for the crate", "light_rig", lights),
        ("camera", "add a 35mm camera on the crate", "camera", lens),
        ("material", "make the crate a red material, roughness 35%", "material", painted),
        ("Karma settings", "set up karma at 1280x720 on the cpu", "karma_settings", kinds("RenderSettings"), "Y", True),
        ("SOP import", "bring /obj/crate into solaris at /world/second", "sop_import", kinds("Mesh", 3)),
    ):
        ask(name, lambda call=call: build(*call))
    ask("a saved network, saved and inserted", saved_network)
    for line in ("scatter 40 crates around the crate", "stop the cache", "don't scatter anything yet"):
        ask("must not build: " + line, lambda line=line: stays_put(line))
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump({"build": hou.applicationVersionString(), "results": RESULTS}, handle, indent=1, default=str)
    failed = [r["question"] for r in RESULTS if not r.get("pass")]
    print("FAILED: %s" % failed if failed else "ALL PASSED")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
