"""Tidy after ten builds, the two small simulations, and a heavy scene. No window, no model:

    hython harness/release-5.108/scene_probe.py scene.json
"""
import os
import sys
import time

from probe import ask, did, finish, hou, out_path
from synapse.panel.organise_hook import organise_after_turn
from synapse.scene_recipes import reader
from synapse.sims import setups

HEAVY = 5000
LONGEST = 1.5        # seconds one read may hold Houdini


def places(net):
    return {n.path(): tuple(n.position()) for n in net.children()}


def tidy(number):
    """One build beside the artist's nodes, then the tidy step the panel runs after a turn."""
    def run():
        sop = number % 2 == 0
        net = hou.node("/obj").createNode("geo", "prop") if sop else hou.node("/stage")
        kinds = ("box", "xform", "null") if sop else ("cube", "xform", "null")
        for i in range(4):
            net.createNode(kinds[0], "artist%d" % i).setPosition(hou.Vector2(i * 1.7 - number, (i * number) % 5))
        mine = places(net)
        made, last = [], None
        for i in range(2 + number % 4):
            new = did("create_node", parent=net.path(), type=kinds[min(i, 2)], name="new%d" % i)["path"]
            if last:
                did("connect_nodes", source=last, target=new)
            made.append(new)
            last = new
        before = places(net)
        before_boxes = len(net.networkBoxes()), len(net.stickyNotes())
        results = organise_after_turn({"made": made}, "build a prop", hou, enabled=True)
        after = places(net)
        hou.undos.performUndo()      # this scratch session only
        undone = places(net) == before and (len(net.networkBoxes()), len(net.stickyNotes())) == before_boxes
        tidied = any(r.get("status") == "updated" for r in results)
        return {"pass": tidied and any(after[p] != before[p] for p in made)
                and all(r.get("status") != "failed" for r in results)
                and all(after[p] == at for p, at in mine.items()) and undone,
                "artist_nodes_moved": [p for p, at in mine.items() if after[p] != at],
                "one_undo_restores": undone, "status": [r.get("status") for r in results]}
    return run


def simulation(which):
    def run():
        before = [n.path() for n in hou.node("/obj").children()]
        made = setups.make(which, hou)
        sim, cache = hou.node(made["sim"]), hou.node(made["cache"])
        files = cache.parm("sopoutput").eval() if cache.parm("sopoutput") else ""
        out = {"made": made, "sim_type": sim.type().name(), "would_write": files,
               "wrote": bool(files) and os.path.exists(files),
               "missing_inputs": [i for i, n in enumerate(sim.inputs()) if n is None]}
        out["errors"] = {n.path(): list(n.errors()) for n in (sim, cache) if n.errors()}
        fed = bool(sim.inputs()) and sim.inputs()[0] is not None and bool(cache.inputs()) and cache.inputs()[0] is not None
        out["fed"] = fed
        hou.undos.performUndo()
        out["one_undo_removes"] = [n.path() for n in hou.node("/obj").children()] == before
        out["pass"] = (out["one_undo_removes"] and not out["wrote"] and bool(files) and fed and not out["errors"])
        return out
    return run


def heavy():
    """A scene of 5,000 nodes in 25 objects, read as the panel reads it: once by the model's tool,
    and before and after a turn for the receipt."""
    with hou.undos.disabler():
        for i in range(25):
            net, last = hou.node("/obj").createNode("geo", "prop%d" % i), None
            for _ in range(HEAVY // 25):
                node = net.createNode("null")
                if last is not None:
                    node.setInput(0, last)
                last = node
    times = {}

    def timed(name, fn):
        began = time.perf_counter()
        out = fn()
        times[name] = round(time.perf_counter() - began, 3)
        return out
    read = timed("inspect_scene", lambda: did("inspect_scene", root="/"))
    shot = timed("receipt_before", lambda: reader.snapshot(hou))
    hou.node("/obj/prop3").createNode("null", "added")
    after = timed("receipt_after", lambda: reader.snapshot(hou))
    timed("receipt_compare", lambda: reader.diff(shot, after))
    whole = read.get("complete") is True and not read.get("truncated")
    said = {k: read.get(k) for k in ("truncated", "truncated_reason", "omitted_count", "complete", "node_ceiling")}
    return {"pass": max(times.values()) <= LONGEST and (whole or bool(said["omitted_count"] or said["truncated_reason"])),
            "seconds_held": times, "nodes": HEAVY, "says_what_it_left_out": said,
            "receipt_complete": [shot.complete, after.complete]}


if __name__ == "__main__":
    for n in range(10):
        ask("tidy after build %d" % (n + 1), tidy(n))
    for name in setups.SETUPS:
        ask("simulation: " + name, simulation(name))
    ask("%d nodes, no read over %.1f s" % (HEAVY, LONGEST), heavy)
    sys.exit(finish(out_path()))
