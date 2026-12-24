"""Flow's untangled layout on Houdini's own node sizes. No window, no model:

    hython harness/release-5.108/tangle_probe.py tangle.json

It can't see how Houdini draws a wire: that needs a look at the network editor.
"""
import sys
import time

from probe import ask, finish, hou, out_path
from synapse.server import network_flow
from synapse.server.flow_untangle import cost
from synapse.server.node_placement import drawn_rect


def shot():
    """Four assets with materials, four lights and a camera, in one stage."""
    net, made = hou.node("/stage"), {}

    def node(name, *inputs, kind="null"):
        made[name] = net.createNode(kind, name)
        for i, source in enumerate(inputs):
            made[name].setInput(i, made[source])

    for name in ("hero", "set", "props", "extra", "matlib", "key", "fill", "rim", "dome", "camera"):
        node(name)
    for name in ("hero", "set", "props", "extra"):
        node(name + "_look", name, "matlib", kind="merge")
    node("assets", "hero_look", "set_look", "props_look", "extra_look", kind="merge")
    node("lights", "key", "fill", "rim", "dome", kind="merge")
    node("shot", "assets", "lights", "camera", kind="merge")
    node("settings", "shot", "camera", kind="merge")
    node("render", "settings")
    return net, [n.path() for n in made.values()]


def counted(net):
    rects = {n.path(): drawn_rect(n) for n in net.children()}
    wires = [{"from": c.inputNode().path(), "to": n.path(), "input": c.inputIndex()}
             for n in net.children() for c in n.inputConnections()]
    return cost({p: r[:2] for p, r in rects.items()}, {p: r[2:] for p, r in rects.items()}, wires)


def places(net):
    return {n.path(): tuple(n.position()) for n in net.children()}


def untangles(direction):
    def run():
        net, paths = shot()
        limit, network_flow.MAX_WIRES = network_flow.MAX_WIRES, -1      # the plain layout
        try:
            network_flow.apply_flow(hou, net.path(), paths, direction)
        finally:
            network_flow.MAX_WIRES = limit
        before, plain, steps = places(net), counted(net), len(hou.undos.undoLabels())
        start = time.perf_counter()
        network_flow.apply_flow(hou, net.path(), paths, direction)
        seconds = round(time.perf_counter() - start, 2)
        now, added = counted(net), len(hou.undos.undoLabels()) - steps
        again = network_flow.apply_flow(hou, net.path(), paths, direction)["status"]
        hou.undos.performUndo()      # this scratch session only
        back = places(net) == before
        for path in paths:
            hou.node(path).destroy()
        return {"pass": now < plain and added == 1 and again == "unchanged" and back and seconds < 2,
                "tangle_before": plain, "tangle_after": now, "undo_steps": added, "again": again,
                "one_undo_restores": back, "seconds": seconds}
    return run


if __name__ == "__main__":
    for way in ("vertical", "horizontal"):
        ask("untangles " + way, untangles(way))
    sys.exit(finish(out_path()))
