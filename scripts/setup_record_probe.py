"""Do SYNAPSE's own setups name themselves in "who touched this?"? Run: hython scripts/setup_record_probe.py

Builds each setup in a new, unsaved scene of its own, simulates nothing and writes no scene file. Prints one line
for each check and ends with code 1 when one fails.
"""
import os
import sys
import time

import hou

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "python"))

from synapse.groom import setups as groom  # noqa: E402
from synapse.model import setups as model  # noqa: E402
from synapse.sims import cloth, fire, fire_guide, pyro, setups  # noqa: E402
from synapse.touched import back, capture, read, record  # noqa: E402


def ball():
    made = hou.node("/obj").createNode("geo", "ball")
    made.createNode("sphere").parm("type").set("poly")
    return made


BUILDS = {"fire": lambda: fire.make(hou), "smoke": lambda: pyro.make(hou), "cloth": lambda: cloth.make(hou), "fur": lambda: groom.make("fur_on_mesh", hou, hou.node("/obj/ball")),
          "sand pile": lambda: setups.make("sand_pile", hou), "jello drop": lambda: setups.make("jello_drop", hou),
          "vessel": lambda: model.make("vessel", hou)}


def inside(home):
    return [home, *home.allSubChildren(recurse_in_locked_nodes=False)]


def main():
    failed, cost = [], {}
    built = capture.built

    def check(what, good, more=None):
        print("%s %s%s" % ("ok  " if good else "FAIL", what, ": %s" % (more,) if more not in (None, "") else ""))
        if not good:
            failed.append(what)

    def measured(home, *args, **kwargs):
        everything = hou.node("/").allSubChildren(True, False)
        cooks, began = [n.cookCount() for n in everything], time.perf_counter()
        built(home, *args, **kwargs)
        cost["seconds"] = time.perf_counter() - began
        cost["cooks"] = sum(n.cookCount() for n in everything) - sum(cooks)
    capture.built = measured

    print(hou.applicationVersionString())
    for name, make in BUILDS.items():
        hou.hipFile.clear(suppress_save_prompt=True)
        if name == "fur":
            ball()
        steps = len(hou.undos.undoLabels())
        home = hou.node(make()["home"])
        check("%s: one undo step" % name, len(hou.undos.undoLabels()) == steps + 1, hou.undos.undoLabels()[:3])
        nodes = inside(home)
        answers = {node.path(): read.who(node, hou=hou) for node in nodes}
        wrong = {path: got.says for path, got in answers.items()
                 if got.verdict != read.SYNAPSE_HOLDS or "as part of its " not in got.says or "itemise" in " ".join((got.says, *got.unknown))}
        check("%s: all %d nodes say who made them" % (name, len(nodes)), not wrong, wrong)
        print("     " + answers[home.path()].says)
        check("%s: recording cooked nothing" % name, cost["cooks"] == 0, cost["cooks"])
        print("     recording took %.0f ms, the largest record is %d characters" % (
            cost["seconds"] * 1000, max(len(node.userData(record.KEY) or "") for node in nodes)))
        if name == "fire":
            control(check, home)
        path = home.path()
        while hou.node(path) is not None and hou.undos.undoLabels():
            label = hou.undos.undoLabels()[0]
            hou.undos.performUndo()
        check("%s: undo takes it out" % name, hou.node(path) is None and label.startswith("SYNAPSE"), label)
    print("%d failed" % len(failed) if failed else "ALL PASSED")
    return 1 if failed else 0


def control(check, home):
    """Detail is three numbers on three nodes: one step, itemised, and taken back whole."""
    def values():
        return {(node.path(), parm.name()): parm.eval() for node in inside(home) for parm in node.parms()
                if parm.name() in ("divsize", "particlesep", "voxelsize")}
    was = values()
    fire_guide.step(home, hou, "detail", True)
    moved = {key for key, value in values().items() if value != was[key]}
    plan = back.plan(hou, window=back.REQUEST)
    check("fire: a step finer is itemised", {(i.path, i.setting) for i in plan.items} == moved and len(moved) == 3, sorted(moved))
    back.do(plan, hou)
    check("fire: and taken back whole", values() == was)


if __name__ == "__main__":
    sys.exit(main())
