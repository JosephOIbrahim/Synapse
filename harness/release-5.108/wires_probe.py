"""Flow's smooth wires on Houdini's own wire setting. No window, no model:

    hython harness/release-5.108/wires_probe.py wires.json
"""
import sys

from probe import ask, finish, hou, out_path
from synapse.server import network_flow

STYLES = hou.nodeConnectionDrawStyle


def network(where):
    """A small tangle: five nodes piled up, wired across each other."""
    net = hou.node("/obj").createNode("geo", "prop") if where == "sop" else hou.node(where)
    kinds = ("box", "merge") if where == "sop" else ("cube", "merge") if where == "/stage" else ("null", "null")
    tops = [net.createNode(kinds[0], "top%d" % i) for i in range(3)]
    ends = [net.createNode(kinds[1], "end%d" % i) for i in range(2)]
    for end in ends:
        for i, top in enumerate(reversed(tops) if kinds[1] == "merge" else tops[:1]):
            end.setInput(i, top)
    return net, [n.path() for n in tops + ends]


def places(net):
    return {n.path(): tuple(n.position()) for n in net.children()}


def flow(where):
    def run():
        net, paths = network(where)
        net.setConnectionDrawStyle(STYLES.Straight)
        before, steps = places(net), len(hou.undos.undoLabels())
        out = network_flow.apply_flow(hou, net.path(), paths, "vertical")
        rounded, added = net.connectionDrawStyle() == STYLES.Rounded, len(hou.undos.undoLabels()) - steps
        again = network_flow.apply_flow(hou, net.path(), paths, "vertical")
        moved = places(net) != before
        hou.undos.performUndo()      # this scratch session only
        back = {"places": places(net) == before, "wires": net.connectionDrawStyle() == STYLES.Straight}
        return {"pass": out["smoothed"] and rounded and added == 1 and moved and all(back.values())
                and again["status"] == "unchanged",
                "rounded": rounded, "undo_steps": added, "one_undo_restores": back, "again": again["status"]}
    return run


def alone():
    """Only the wires change, by the menu or a typed line."""
    net, _paths = network("sop")
    net.setConnectionDrawStyle(STYLES.Straight)
    before = places(net)
    on = network_flow.set_wires(hou, net.path(), True)["status"]
    rounded = net.connectionDrawStyle() == STYLES.Rounded
    hou.undos.performUndo()
    undone = net.connectionDrawStyle() == STYLES.Straight
    network_flow.set_wires(hou, net.path(), True)
    off = network_flow.set_wires(hou, net.path(), False)["status"]
    return {"pass": (on, off) == ("updated", "updated") and rounded and undone and places(net) == before
            and net.connectionDrawStyle() == STYLES.Straight,
            "rounded": rounded, "one_undo_restores": undone, "nothing_moved": places(net) == before}


def scope():
    """One network's style is its own: not its parent's, its neighbour's or a new one's."""
    one, two = (hou.node("/obj").createNode("geo", n) for n in ("one", "two"))
    was = {n.path(): str(n.connectionDrawStyle()) for n in (hou.node("/obj"), two)}
    network_flow.set_wires(hou, one.path(), True)
    now = {n.path(): str(n.connectionDrawStyle()) for n in (hou.node("/obj"), two)}
    new = hou.node("/obj").createNode("geo", "three")
    return {"pass": was == now, "others": now, "a_new_network_starts_as": str(new.connectionDrawStyle())}


if __name__ == "__main__":
    for place in ("/stage", "/obj", "sop"):
        ask("flow in " + place, flow(place))
    ask("wires alone", alone)
    ask("only this network", scope)
    sys.exit(finish(out_path()))
