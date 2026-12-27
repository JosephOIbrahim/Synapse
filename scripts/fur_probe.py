"""Asks real Houdini whether typed fur works: the request, the build, one undo, and "check this fur".

    hython scripts/fur_probe.py --out fur_probe.json

Runs only without a window. It clears the scene, saves no .hip file and renders nothing.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

FLIES_OFF = ('if (@primnum == 0 && @Frame > 5) { int pts[] = primpoints(0, 0); '
             'setpointattrib(0, "P", pts[-1], {1000, 0, 0}); }')
#: A ball that bends a little on every frame, with the same points throughout.
BENDS = '@P.y += 0.15 * sin(3 * @P.x + 0.2 * (@Frame - 1));'


def ball(hou):
    obj = hou.node("/obj").createNode("geo", "creature")
    skin = obj.createNode("sphere", "skin")
    for name, value in (("type", "polymesh"), ("rows", 80), ("cols", 160)):
        skin.parm(name).set(value)
    bend = obj.createNode("attribwrangle", "bend")
    bend.setInput(0, skin)
    bend.parm("snippet").set(BENDS)
    bend.setDisplayFlag(True)
    bend.setRenderFlag(True)
    return obj


def timed(func):
    start = time.perf_counter()
    result = func()
    return result, round(time.perf_counter() - start, 2)


def pick(hou, node):
    hou.clearAllSelected()
    node.setSelected(True, clear_all_selected=True)


def ask(hou, facts, passed):
    from synapse.groom import selected, setups
    from synapse.prompts import reader
    from synapse.prompts.world import World

    facts["read_as"] = {line: reader.read(line, World()).action for line in ("add fur to this", "check this fur")}
    passed["both lines are read"] = list(facts["read_as"].values()) == ["fur_setup", "groom_check"]
    refused = facts["refused"] = {}
    for kind in ("cam", "hlight::2.0", "envlight"):
        other = hou.node("/obj").createNode(kind)
        pick(hou, other)
        try:
            setups.make("fur_on_mesh", hou)
            refused[kind] = None
        except setups.Refused as exc:
            refused[kind] = str(exc)
        other.destroy()
    passed["cameras and lights are refused"] = all("camera or a light" in (r or "") for r in refused.values())
    hou.setFrame(1)
    lines = hou.node("/obj").createNode("geo", "lines")
    lines.createNode("line", "line").setDisplayFlag(True)
    pick(hou, lines)
    was = list(hou.undos.undoLabels())
    try:
        setups.make("fur_on_mesh", hou)
        facts["refused_line"] = None
    except setups.Refused as exc:
        facts["refused_line"] = str(exc)
    facts["undo_steps_left_by_a_refusal"] = len(hou.undos.undoLabels()) - len(was)   # read it, no pass mark
    passed["open curves are refused"] = "only open curves" in (facts["refused_line"] or "")
    lines.destroy()
    obj = ball(hou)
    pick(hou, obj)
    before = [n.path() for n in hou.node("/obj").children()]
    made, facts["build_seconds"] = timed(lambda: setups.make("fur_on_mesh", hou))
    facts["words"] = setups.words("fur_on_mesh", made)
    home = hou.node(made["home"])
    hou.undos.performUndo()
    passed["one undo takes it away"] = [n.path() for n in hou.node("/obj").children()] == before
    pick(hou, obj)
    made = setups.make("fur_on_mesh", hou)
    home = hou.node(made["home"])
    controls = hou.node(made["home"] + "/CONTROLS")

    pick(hou, obj)
    said = facts["mesh_still_selected"] = selected.check_selected(hou)
    passed["with the mesh selected, its one fur is read and named"] = (
        "Groom check of %s/" % home.path() in said and "so I read %s," % home.path() in said
        and "hairs" in said and "No hair was read." not in said)
    passed["the mesh stays selected"] = [n.path() for n in hou.selectedNodes()] == [obj.path()]
    pick(hou, obj.displayNode())
    passed["the mesh node inside it finds the same fur"] = "so I read %s," % home.path() in selected.check_selected(hou)
    pick(hou, obj)
    second = hou.node(setups.make("fur_on_mesh", hou)["home"])
    pick(hou, obj)
    said = facts["two_furs"] = selected.check_selected(hou)
    passed["with two furs it asks which"] = all(
        words in said for words in ("built 2 furs", home.path(), second.path())) and "Groom check" not in said
    second.destroy()
    bare = ball(hou)
    pick(hou, bare)
    facts["mesh_without_fur"] = selected.check_selected(hou)
    passed["a mesh is not called a groom"] = "No hair was read." in facts["mesh_without_fur"]
    bare.destroy()
    pick(hou, home)
    hou.setFrame(10)
    checks = facts["checks"] = {}
    after = home.createNode("attribwrangle", "AFTER")         # one tip flies off, but not on the rest frame
    after.setInput(0, hou.node(made["output"]))
    after.parm("class").set("primitive")
    after.parm("snippet").set(FLIES_OFF)
    after.setDisplayFlag(True)
    said = checks["one_hair_flies_off_later"] = selected.check_selected(hou)
    passed["a node after the fur is still compared with the mesh"] = "against its live mesh" in said
    passed["a hair that flies off on frame 10 is not passed"] = "1 curve is more than twice" in said
    after.destroy()
    hou.node(made["output"]).setDisplayFlag(True)
    for label, hairs, preview in (("as_built", None, None), ("all_120000", 120000, 1.0)):
        if hairs:
            controls.parm("hairs").set(hairs)
            controls.parm("preview").set(preview)
        cook = timed(lambda: hou.node(made["output"]).cook(force=True))[1]
        said, seconds = timed(lambda: selected.check_selected(hou))
        checks[label] = {"cook_seconds": cook, "check_seconds": seconds, "said": said}
        passed[label + " check finds nothing wrong"] = "**Failed**" not in said and "Read " in said
        passed[label + " check compares with the skin"] = all(
            line in said for line in ("against its live mesh", "Every root read is within", "Roots hold their place"))
        passed[label + " check is under 30 s"] = seconds < 30
        passed[label + " playhead stays"] = hou.frame() == 10
    facts["node_errors"] = ["%s: %s" % (n.path(), e) for n in home.allSubChildren() for e in n.errors()]
    passed["no node errors"] = not facts["node_errors"]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    if args.out.exists() or args.out.suffix != ".json":
        ap.error("--out must be a new .json file")
    import hou
    if hou.isUIAvailable():
        raise SystemExit("Run this with hython, not in an open Houdini: it clears the scene.")
    data = {"houdini": hou.applicationVersionString(), "passed": {}, "facts": {}}
    try:
        hou.hipFile.clear(suppress_save_prompt=True)
        ask(hou, data["facts"], data["passed"])
    except Exception:  # noqa: BLE001 -- a failure is an answer too
        data["traceback"] = traceback.format_exc()
        print(data["traceback"])
    data["go"] = "traceback" not in data and all(data["passed"].values())
    args.out.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
    print(json.dumps(data["passed"], indent=1))
    print("go:", data["go"], "->", args.out)


if __name__ == "__main__":
    main()
