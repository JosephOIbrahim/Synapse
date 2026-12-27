"""Does /own-layer off take the whole light by role setup out? Run: hython scripts/own_layer_probe.py

Works in a new, unsaved scene of its own and writes no file. Prints one line for each check and ends with code 1 when one fails.
"""
import os
import sys

import hou

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "python"))

from synapse.core import request_scope  # noqa: E402
from synapse.panel import record_action  # noqa: E402
from synapse.scene_recipes import reader  # noqa: E402
from synapse.server import handlers_light_role as roles  # noqa: E402
from synapse.touched import layer, usd_history  # noqa: E402

PRIMS = """from pxr import UsdGeom
stage = hou.pwd().editableStage()
UsdGeom.Sphere.Define(stage, '/teapot')
UsdGeom.Sphere.Define(stage, '/floor')
"""


def flat(node):
    """The stage as text, without the prim Houdini keeps its own node numbers in."""
    held = node.stage().Flatten()
    if "HoudiniLayerInfo" in held.rootPrims:
        del held.rootPrims["HoudiniLayerInfo"]
    return held.ExportToString()


def main():
    failed = []

    def check(what, good, more=None):
        print("%s %s%s" % ("ok  " if good else "FAIL", what, ": %s" % (more,) if more else ""))
        if not good:
            failed.append(what)
    print(hou.applicationVersionString())
    hou.hipFile.clear(suppress_save_prompt=True)
    stage = hou.node("/stage")
    prims = stage.createNode("pythonscript", "prims")
    prims.parm("python").set(PRIMS)
    prims.setDisplayFlag(True)
    was = flat(prims)
    switch = layer.start(hou)
    check("the layer changes nothing", flat(switch) == was)

    before = reader.snapshot(hou)
    old = {n.path() for n in stage.children()}
    result = roles.build(hou, roles.validate({"subject": "teapot", "rule": "Set lights skip the teapot", "node": switch.path()}))
    new = {n.path() for n in stage.children()} - old
    made = request_scope.created_paths_from_result("synapse_light_by_role", result)
    check("every new node is recorded", new == set(made), sorted(new ^ set(made)))
    out = hou.node(result["display"])
    lit = flat(out)
    check("nothing is said to be left outside", record_action.after_turn(made, hou, before=before) == "")
    check("OUTPUT comes after the switch and is displayed", out.input(0) == switch and out.isDisplayFlagSet())
    inside = [n.name() for n in layer.chain(switch.input(1))]
    check("karma_settings is on the layer", "karma_settings" in inside, inside)
    check("on: the stage the setup made", flat(out) == lit)
    print("     " + record_action.do("own_layer_off", {}, hou).replace("\n", "\n     "))
    check("off: the stage it started with", flat(out) == was, [str(p.GetPath()) for p in out.stage().Traverse()])
    layer.flip(hou, True)
    check("on again", flat(out) == lit)

    before = reader.snapshot(hou)
    extra = stage.createNode("light::2.0", "nobody_said")
    extra.setInput(0, out)
    said = record_action.after_turn([], hou, before=before)
    check("a node that no tool reported is named", extra.path() in said, said)
    extra.destroy()

    node = usd_history.keep(hou)
    check("the history node cooks", not node.errors() and node.stage() is not None, node.errors())
    print("%d failed" % len(failed) if failed else "ALL PASSED")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
