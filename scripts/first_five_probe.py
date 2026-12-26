"""Measure, in real Houdini, what the first-five-minutes repairs had to guess.

    hython scripts/first_five_probe.py --out first_five.json

No window, no GPU, no network, under a minute. Run it in a hython of its own: it works in new,
empty scenes, saves two throwaway ones in a temporary folder that it deletes, and opens none of
yours. Each item says what was expected and what was seen. One that fails doesn't stop the rest.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
CLIENT = "Zorblaxfirstfive"     # stands for a client's name; no node or setting is called that
CHECKS = []


def check(name, expected):
    def mark(function):
        CHECKS.append((name, expected, function))
        return function
    return mark


def _geo(hou, name="work"):
    hou.hipFile.clear(suppress_save_prompt=True)
    return hou.node("/obj").createNode("geo", name)


def _organise(hou, parent, nodes):
    from synapse.panel import organise_hook
    made = [n.path() for n in nodes]
    return organise_hook.organise_after_turn({"made": made, "request": CLIENT}, hou, enabled=True)


@check("F1 the note counts the box", "one note of ours, saying 4 nodes")
def count_in_box(hou, folder):
    geo = _geo(hou)
    nodes = [geo.createNode("box", "part%d" % i) for i in range(4)]
    result = _organise(hou, geo, nodes)
    notes = [n.text() for n in geo.stickyNotes()]
    return {"notes": notes, "result": result}, len(notes) == 1 and "4 nodes" in notes[0]


@check("F2 a box inside our box", "the count after a second tidy is still 4")
def nested_box(hou, folder):
    geo = _geo(hou)
    nodes = [geo.createNode("box", "part%d" % i) for i in range(4)]
    _organise(hou, geo, nodes)
    ours = geo.networkBoxes()[0]
    inner = geo.createNetworkBox("artists_box")
    for node in nodes[:2]:
        inner.addItem(node)
    ours.addItem(inner)
    _organise(hou, geo, nodes[2:])
    items = [i.name() for i in ours.items()]
    notes = [n.text() for n in geo.stickyNotes()]
    return {"notes": notes, "items() of our box": items}, any("4 nodes" in n for n in notes)


@check("F3 two nodes get no box", "no box and no note")
def two_nodes(hou, folder):
    geo = _geo(hou)
    _organise(hou, geo, [geo.createNode("box", "part%d" % i) for i in range(2)])
    seen = {"boxes": len(geo.networkBoxes()), "notes": len(geo.stickyNotes())}
    return seen, not any(seen.values())


@check("F4 the request isn't in the saved scene", "the name is nowhere in the .hip")
def not_in_the_hip(hou, folder):
    geo = _geo(hou)
    _organise(hou, geo, [geo.createNode("box", "part%d" % i) for i in range(4)])
    path = folder / "request.hip"
    hou.hipFile.save(str(path))
    found = CLIENT.encode() in path.read_bytes()
    return {"found": found, "kept beside the notes": geo.userData("synapse.network_organise.v1")}, not found


@check("F5 undo step names aren't saved", "after save and reopen the undo list is empty and the name isn't in the file")
def undo_names(hou, folder):
    geo = _geo(hou)
    with hou.undos.group("SYNAPSE: " + CLIENT):
        geo.createNode("box")
    before = list(hou.undos.undoLabels())
    path = folder / "labels.hip"
    hou.hipFile.save(str(path))
    found = CLIENT.encode() in path.read_bytes()
    hou.hipFile.load(str(path), suppress_save_prompt=True, ignore_load_warnings=True)
    after = list(hou.undos.undoLabels())
    return {"in the file": found, "before": before[:3], "after": after[:3]}, not found and not after


@check("F6 a node wired into a chain", "it sits between or beside, no artist node moves, and one undo takes back wire and place")
def seated(hou, folder):
    from synapse.server import node_placement as place
    geo = _geo(hou)
    chain = [geo.createNode("box", "first"), geo.createNode("xform", "second"), geo.createNode("null", "third")]
    for a, b in zip(chain, chain[1:]):
        b.setInput(0, a)
    for i, node in enumerate(chain):
        node.setPosition(hou.Vector2(0, -i))
    where = [tuple(n.position()) for n in chain]
    new = geo.createNode("color", "tint")
    place.place_node(new)
    made = tuple(new.position())
    with hou.undos.group("SYNAPSE: wire"):
        new.setInput(0, chain[0])
        place.replace_after_connect(chain[0], new, own=lambda p: p == new.path())
        chain[1].setInput(0, new)
        place.replace_after_connect(new, chain[1], own=lambda p: p == new.path())
    seated_at = tuple(new.position())
    stayed = where == [tuple(n.position()) for n in chain]
    hou.undos.performUndo()
    back = tuple(new.position()) == made and not new.inputs() and chain[1].inputs()[0] == chain[0]
    seen = {"made at": made, "seated at": seated_at, "artist's nodes": where, "artist's nodes stayed": stayed, "one undo took it back": back}
    return seen, stayed and back and seated_at != made


def _seen(hou):
    """What the two tidied networks show, down to colors, boxes, notes and data on nodes."""
    out = {}
    for net in [hou.node("/obj"), *hou.node("/obj").children()]:
        out[net.path()] = {
            "nodes": {n.name(): [[round(v, 3) for v in (*n.position(), *n.color().rgb())], dict(n.userDataDict()),
                                 [i.name() for i in n.inputs() if i]] for n in net.children()},
            "boxes": [b.name() for b in net.networkBoxes()], "notes": [m.text() for m in net.stickyNotes()],
            "data": dict(net.userDataDict())}
    return out


def _undo_road(hou, nodes):
    """A new geo with *nodes* in it, one tool call each, then the tidy pass, then every step undone,
    redone and undone again. Undo here can only reach this scene, which the probe made."""
    from synapse.server.handlers_node import NodeHandlerMixin
    hands = type("Hands", (NodeHandlerMixin,), {"_get_bridge": lambda self: None, "_session_id": None})()
    hou.hipFile.clear(suppress_save_prompt=True)
    hou.node("/obj").createNode("geo", "artists")
    start, below = _seen(hou), len(hou.undos.undoLabels())
    made = []

    def call(do, **given):              # the bridge puts one group around each tool call
        with hou.undos.group("SYNAPSE: call"):
            return do(given)

    def steps():
        return len(hou.undos.undoLabels()) - below
    made.append(call(hands._handle_create_node, parent="/obj", type="geo", name="made")["path"])
    for i in range(nodes):
        made.append(call(hands._handle_create_node, parent=made[0], type="box", name="part%d" % i)["path"])
    calls = steps()
    result = _organise(hou, None, [hou.node(p) for p in made])
    tidied, total, on = _seen(hou), steps(), hou.undos.areEnabled()
    first = None
    for i in range(total):
        hou.undos.performUndo()
        first = first or _seen(hou)
    undone = _seen(hou)
    redone_steps = len(hou.undos.redoLabels())
    for i in range(redone_steps):
        hou.undos.performRedo()
    redone = _seen(hou)
    for i in range(redone_steps):
        hou.undos.performUndo()
    return {"calls": len(made), "steps before the tidy": calls, "steps after it": total, "undo still on": on,
            "result": result, "start": start, "tidied": tidied, "after one undo": first, "after them all": undone,
            "redo steps": redone_steps, "after redo": redone, "undone again as at the start": _seen(hou) == start}


def _whole(seen):
    return (seen["undo still on"] and seen["after them all"] == seen["start"] and seen["undone again as at the start"]
            and seen["steps before the tidy"] == seen["calls"] and seen["redo steps"] == seen["steps after it"]
            and seen["after redo"].keys() == seen["tidied"].keys())


# These two go last: if undoing after unrecorded moves takes Houdini down, the rows above are already saved.
@check("F7 make a box", "two steps, none from the tidy; the first undo takes the box, two leave the scene as it was, redo brings "
       "both nodes back (places and colors after redo may differ from the tidied ones: compare 'tidied' and 'after redo')")
def make_a_box(hou, folder):
    seen = _undo_road(hou, 1)
    gone = not seen["after one undo"].get("/obj/made", {"nodes": True})["nodes"]
    return seen, _whole(seen) and seen["steps after it"] == 2 and gone


@check("F8 five nodes and a tidy that boxes them", "seven steps, one from the tidy; the first undo takes the box and the note, "
       "all seven leave the scene as it was, redo works")
def five_nodes(hou, folder):
    seen = _undo_road(hou, 5)
    after = seen["after one undo"]["/obj/made"]
    return seen, (_whole(seen) and seen["steps after it"] == 7 and bool(seen["tidied"]["/obj/made"]["boxes"])
                  and not after["boxes"] and not after["notes"] and len(after["nodes"]) == 5)


def main() -> int:
    options = argparse.ArgumentParser()
    options.add_argument("--out", required=True)
    out = Path(options.parse_args().out).resolve()
    import hou
    if hou.isUIAvailable():
        print("Run this in hython, not in an open Houdini: it clears the scene.")
        return 2
    rows = []
    with tempfile.TemporaryDirectory() as folder:
        for name, expected, function in CHECKS:
            try:
                seen, right = function(hou, Path(folder))
            except Exception:  # noqa: BLE001 -- the next item still runs
                seen, right = traceback.format_exc(limit=4), None
            rows.append({"item": name, "expected": expected, "seen": seen, "matches": right})
            print("%-8s %s" % ({True: "match", False: "differ", None: "failed"}[right], name), flush=True)
            # Saved after each item: an item with no row took Houdini down.
            out.write_text(json.dumps({"build": hou.applicationVersionString(), "items": rows}, indent=1, default=str) + "\n", encoding="utf-8")
        hou.hipFile.clear(suppress_save_prompt=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
