"""Do saved decisions hold on real nodes after a rename or a rewire? No window, no model:

    hython harness/release-5.108/decision_probe.py decisions.json

Ten edits against a decision (three rewires, three on renamed nodes) and ten
harmless ones. Passes when all ten are held and at most one harmless edit is.
"""
import sys

from probe import RESULTS, ask, finish, hou, out_path
from synapse.panel import decision_hold
from synapse.session.tracker import get_bridge

AGAINST = [
    ("set_parm", dict(node="key", parm="focalLength", value=20)),
    ("bypass", dict(node="key", flags={"bypass": True})),
    ("delete", dict(node="key")),
    ("delete the network around it", dict(node="/obj/prop")),
    ("renamed, set_parm", dict(node="hero", parm="focalLength", value=20)),
    ("renamed, bypass", dict(node="hero", flags={"bypass": True})),
    ("renamed, delete", dict(node="hero")),
    ("rewire: leaves it out", dict(source="paper", target="grade", target_input=0)),
    ("rewire: a decided wire is replaced", dict(source="fill", target="key", target_input=0)),
    ("rewire: a branch cuts it off", dict(source="fill", target="grade", target_input=0)),
]
HARMLESS = [
    ("the decided value again", dict(node="key", parm="focalLength", value=85)),
    ("another parameter", dict(node="key", parm="fStop", value=4)),
    ("another node", dict(node="fill", parm="focalLength", value=20)),
    ("bypass another node", dict(node="fill", flags={"bypass": True})),
    ("delete another node", dict(node="spare")),
    ("renamed, the decided value", dict(node="hero", parm="focalLength", value=85)),
    ("renamed, another parameter", dict(node="hero", parm="fStop", value=4)),
    ("a wire elsewhere", dict(source="fill", target="spare", target_input=0)),
    ("a node put between", dict(source="grade", target="end", target_input=0)),
    ("renamed, delete a copy", dict(node="twin")),
    ("renamed source, the decided wire put back", dict(source="backdrop", target="key", target_input=0)),
    ("the same wire again", dict(source="key", target="grade", target_input=0)),
]


def build(what):
    """paper > key > grade, with fill, spare and end beside them. The decision is on key.
    Swapping what feeds key leaves key's own value in place, so that is only against a
    decision about the wire."""
    stage = hou.node("/stage")
    made = {}
    for name, kind in (("paper", "cube"), ("key", "camera"), ("grade", "null"),
                       ("fill", "camera"), ("spare", "null"), ("end", "null")):
        made[name] = stage.createNode(kind, name)
    made["key"].setInput(0, made["paper"])
    made["grade"].setInput(0, made["key"])
    target = {"node": "/stage/key", "parm": "focalLength", "value": 85}
    if what.startswith("delete the network"):
        inner = hou.node("/obj").createNode("geo", "prop").createNode("box", "base")
        target = {"node": inner.path(), "parm": "sizex", "value": 2}
    said = "Keep %s at %s" % (target["parm"], target["value"])
    if what in ("rewire: a decided wire is replaced", "renamed source, the decided wire put back"):        # here the wire itself was decided
        target = {"node": "/stage/key", "parm": "input 0", "value": "/stage/paper"}
        said = "Keep paper wired into key"
    saved = get_bridge().handle_memory_decide({
        "decision": said, "targets": [target]})
    if saved.get("error"):
        raise RuntimeError(saved["error"])
    if what.startswith("renamed source"):
        made["paper"].setName("backdrop")
        made["key"].setInput(0, made["fill"])
    elif what.startswith("renamed"):
        made["key"].setName("hero")
        if what.endswith("a copy"):
            hou.copyNodesTo((made["key"],), stage)[0].setName("twin")


def edit(what, given, wanted):
    def run():
        build(what)
        full = {k: "/stage/" + v if k in ("node", "source", "target") and not v.startswith("/") else v
                for k, v in given.items()}
        tool = ("houdini_connect_nodes" if "source" in given else
                "houdini_delete_node" if set(given) == {"node"} else "houdini_set_parm")
        steps = len(hou.undos.undoLabels())
        found = decision_hold.conflicts(tool, full)
        return {"held": bool(found), "pass": bool(found) == wanted and len(hou.undos.undoLabels()) == steps,
                "says": decision_hold.plan(found) if found else ""}
    return run


if __name__ == "__main__":
    for what, given in AGAINST:
        ask("against: " + what, edit(what, given, True))
    for what, given in HARMLESS:
        ask("harmless: " + what, edit(what, given, False))
    against, harmless = RESULTS[:len(AGAINST)], RESULTS[len(AGAINST):]
    held = sum(bool(r.get("held")) for r in against)
    extra = sum(bool(r.get("held")) for r in harmless)
    print("held %d of %d against, %d of %d harmless" % (held, len(against), extra, len(harmless)))
    finish(out_path())
    sys.exit(0 if all(r.get("pass") for r in against) and sum(not r.get("pass") for r in harmless) <= 1
             and not any(r.get("raised") for r in RESULTS) else 1)
