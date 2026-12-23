"""Do SYNAPSE's own handlers leave the artist's nodes alone, and which way do they build?

    hython scripts/live_probes/probe_node_placement.py [--out report.json]

Runs in any Houdini 22.0 build, in an empty session of its own. In SOP, LOP,
TOP, COP, VOP, OBJ and DOP networks holding artist nodes, a box and a note, it
runs the real create and connect handlers (plus the material, USD, Copernicus
and graph tools where they apply), once vertical and once horizontal, and
reports every artist item that moved, every overlap and the direction measured.

Overlap is judged by what the network editor draws, a node's name included: from
the editor itself when Houdini has a window, else from the rects measured there
on 22.0.508. In material networks the chain runs through a Standard Surface, a
tile nine units tall. The panel's Flow is then run on the same nodes.

Negative control: the native calls SYNAPSE used before (moveToGoodPosition,
layoutChildren) are run on scratch copies, to reproduce the shift and to record
which way Houdini itself lays out unwired nodes. They are evidence, not a gate.

The direction is read from a temporary file, so the artist's remembered choice
and Houdini preferences are neither read nor written. Nothing is saved.
Prints JSON, then PASS or FAIL. Exit 0 only when nothing moved.
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "python"), str(REPO)]
_TEMP = Path(tempfile.mkdtemp(prefix="synapse_placement_probe_"))
os.environ["SYNAPSE_LAYOUT_DIRECTION_FILE"] = str(_TEMP / "direction.json")

import hou  # noqa: E402

from synapse.core.layout_direction import set_direction  # noqa: E402
from synapse.server.handlers_cops import CopsHandlerMixin  # noqa: E402
from synapse.server.handlers_material import MaterialHandlerMixin  # noqa: E402
from synapse.server.handlers_node import NodeHandlerMixin  # noqa: E402
from synapse.server.handlers_solaris_graph import SolarisGraphMixin  # noqa: E402
from synapse.server.handlers_usd import UsdHandlerMixin  # noqa: E402
from synapse.server.network_flow import apply_flow  # noqa: E402


class Handlers(NodeHandlerMixin, MaterialHandlerMixin, UsdHandlerMixin,
               CopsHandlerMixin, SolarisGraphMixin):
    _session_id = None

    def _get_bridge(self):
        return None


# context: (parent path, container types to try or None, node types to try)
CONTEXTS = {
    "OBJ": ("/obj", ("subnet",), ("null",)),
    "SOP": ("/obj", ("geo",), ("null",)),
    "DOP": ("/obj", ("dopnet",), ("null", "merge")),
    "TOP": ("/obj", ("topnet",), ("null", "genericgenerator")),
    "COP": ("/obj", ("copnet",), ("null", "blur")),
    "VOP": ("/mat", ("subnet",), ("mtlxadd", "null")),
    "LOP": ("/stage", ("subnet",), ("null",)),
}


def pick(network, wanted):
    available = network.childTypeCategory().nodeTypes()
    return next((t for t in wanted if t in available), None)


def scratch(context, name):
    root, containers, node_types = CONTEXTS[context]
    parent = hou.node(root)
    container = pick(parent, containers)
    if container is None:
        raise RuntimeError("no %s container under %s" % (context, root))
    network = parent.createNode(container, name)
    for child in network.children():      # default contents are not the artist's
        try:
            child.destroy()
        except hou.Error:
            pass
    node_type = pick(network, node_types)
    if node_type is None:
        raise RuntimeError("none of %s exist in %s" % (node_types, context))
    return network, node_type


def artist_network(context, name):
    """a -> b, a -> c and a loose d, one of them boxed, with a note."""
    network, node_type = scratch(context, name)
    nodes = [network.createNode(node_type, "artist_" + n) for n in "abcd"]
    for node, spot in zip(nodes, ((0.13, 4.0), (0.13, 2.8), (3.77, 2.8), (-4.2, 1.1))):
        node.setPosition(hou.Vector2(*spot))
    for target in nodes[1:3]:
        try:
            target.setInput(0, nodes[0])
        except hou.Error:                 # a type without inputs stays loose
            pass
    box = network.createNetworkBox("artist_box")
    box.addItem(nodes[3])
    box.fitAroundContents()
    note = network.createStickyNote("artist_note")
    note.setPosition(hou.Vector2(-1.0, -1.5))
    note.setSize(hou.Vector2(3.0, 1.2))
    return network, node_type, nodes


def rects(network):
    items = [*network.children(), *network.networkBoxes(), *network.stickyNotes()]
    return {i.name(): (*i.position(), *i.size()) for i in items}


def drawn(item):
    """(x0, y0, x1, y1) on screen. Kept apart from the product's own measure."""
    (x, y), (w, h) = item.position(), item.size()
    if not isinstance(item, hou.Node):
        return x, y, x + w, y + h
    hanging = item.type().category().name() in ("Vop", "Cop")
    letters = 0.1 * max(len(item.name()), len(item.type().description()))
    if hou.isUIAvailable():
        editor = hou.ui.paneTabOfType(hou.paneTabType.NetworkEditor)
        editor.setPwd(item.parent())
        tile = editor.itemRect(item)
        x0, y0, x1, y1 = *tile.min(), *tile.max()
    elif hanging:       # itemRect: Standard Surface at (0, -11.9) is -20.42 to -11.6
        x0, y0, x1, y1 = x - 0.3, y + 0.3 - h, x + 1.3, y + 0.3
    else:
        x0, y0, x1, y1 = x, y, x + w, y + h
    return ((x0, y0, max(x1, x0 + letters), y1 + 0.45) if hanging     # two lines on top
            else (x0, y0, x1 + 0.12 + letters, y1))                   # two lines at the side


def changes(before, after):
    return [{"item": n, "before": before[n], "after": after.get(n)}
            for n in before if after.get(n) is None
            or any(abs(a - b) > 1e-6 for a, b in zip(before[n], after[n]))]


def overlaps(network, made):
    items = [*network.children(), *network.networkBoxes(), *network.stickyNotes()]
    now = {i.name(): drawn(i) for i in items}
    found = []
    for name in made:
        a = now.get(name)
        for other, b in now.items():
            if (a and other != name and a[0] < b[2] and b[0] < a[2]
                    and a[1] < b[3] and b[1] < a[3]):
                found.append([name, other])
    return found


def direction_of(nodes):
    spots = [n.position() for n in nodes]
    width = max(p[0] for p in spots) - min(p[0] for p in spots)
    height = max(p[1] for p in spots) - min(p[1] for p in spots)
    name = "single" if len(spots) < 2 else "vertical" if height > width else "horizontal"
    return {"measured": name, "width": round(width, 4), "height": round(height, 4),
            "tile": [round(v, 4) for v in nodes[0].size()]}


def run_context(context, way):
    network, node_type, artist = artist_network(context, "probe_%s_%s" % (context.lower(), way))
    handlers, path = Handlers(), network.path()
    steps = []

    def step(name, call):
        before = rects(network)
        try:
            result = call()
            error = None
        except Exception as exc:  # noqa: BLE001 -- the report carries it
            result, error = None, "%s: %s" % (type(exc).__name__, exc)
        after = rects(network)
        made = sorted(set(after) - set(before))
        steps.append({"step": name, "error": error, "moved": changes(before, after),
                      "created": made, "overlaps": overlaps(network, made)})
        return result

    made = []
    for i in range(6):
        kind = "mtlxstandard_surface" if context == "VOP" and i == 2 else node_type
        receipt = step("create_node %d" % i, lambda i=i: handlers._handle_create_node(
            {"parent": path, "type": kind, "name": "made_%d" % i}))
        if receipt:
            made.append(hou.node(receipt["path"]))
    loose = direction_of(made) if made else None

    # Wiring may re-place only SYNAPSE's own fresh target, never the artist's.
    def wire(source, target):
        guarded = {n: r for n, r in rects(network).items() if n.startswith("artist_")}
        step("connect %s -> %s" % (source.name(), target.name()),
             lambda: handlers._handle_connect_nodes(
                 {"source": source.path(), "target": target.path()}))
        steps[-1]["moved"] = changes(guarded, rects(network))

    if len(made) == 6:
        for source, target in zip(made[:5], made[1:5]):
            wire(source, target)
        wire(artist[0], made[5])
    chain = direction_of(made[:5]) if len(made) == 6 else None
    flowed = {}
    for compact in (False, True) if len(made) == 6 else ():
        names = [n.name() for n in made]
        step("flow", lambda: apply_flow(hou, path, [n.path() for n in made], way, compact=compact))
        steps[-1]["moved"] = [c for c in steps[-1]["moved"] if c["item"] not in names]
        steps[-1]["overlaps"] = overlaps(network, names)
        flowed["compact" if compact else way] = direction_of(made[:5])

    if context == "LOP":
        anchor = artist[1].path()
        step("create_material", lambda: handlers._handle_create_material(
            {"node": anchor, "name": "probe_mat"}))
        step("assign_material", lambda: handlers._handle_assign_material(
            {"node": anchor, "prim_pattern": "/*", "material_path": "/materials/probe_mat"}))
        step("create_usd_prim", lambda: handlers._handle_create_usd_prim(
            {"node": anchor, "prim_path": "/World/probe"}))
        step("build_graph", lambda: handlers._handle_solaris_build_graph(
            {"parent": path, "frame": False,
             "nodes": [{"id": "x", "type": "null"}, {"id": "y", "type": "null"}],
             "connections": [{"from": "x", "to": "y", "input": 0}]}))
        library = step("create_node materiallibrary", lambda: handlers._handle_create_node(
            {"parent": path, "type": "materiallibrary", "name": "probe_library"}))
        if library:
            steps[-1]["inside"] = direction_of(hou.node(library["path"]).children())
    if context == "COP":
        step("cops_create_node", lambda: handlers._handle_cops_create_node(
            {"parent": path, "type": node_type, "name": "cop_made"}))
        step("cops_create_solver", lambda: handlers._handle_cops_create_solver(
            {"parent": path, "name": "probe_solver"}))
    return {"node_type": node_type, "unwired": loose, "chain": chain, "flow": flowed, "steps": steps}


def native_control(context):
    """What the replaced native calls do in the same network."""
    network, node_type, artist = artist_network(context, "native_%s" % context.lower())
    before = rects(network)
    made = []
    for i in range(4):
        node = network.createNode(node_type, "native_%d" % i)
        node.moveToGoodPosition()
        made.append(node)
    report = {"moveToGoodPosition_moved": changes(before, rects(network)),
              "moveToGoodPosition_unwired": direction_of(made)}
    before = rects(network)
    network.layoutChildren()
    after = rects(network)
    report["layoutChildren_moved"] = len(changes(before, after))
    loose, node_type = scratch(context, "loose_%s" % context.lower())
    nodes = [loose.createNode(node_type) for _ in range(4)]
    loose.layoutChildren()
    report["layoutChildren_unwired"] = direction_of(nodes)
    for source, target in zip(nodes, nodes[1:]):
        try:
            target.setInput(0, source)
        except hou.Error:
            break
    loose.layoutChildren()
    report["layoutChildren_chain"] = direction_of(nodes)
    return report


def attempt(call, *args):
    try:
        return call(*args)
    except Exception:  # noqa: BLE001 -- one context must not hide the others
        return {"error": traceback.format_exc(limit=4)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", help="also write the JSON here")
    args = parser.parse_args()
    if hou.applicationVersion()[:2] != (22, 0):
        print("FAIL: this probe is for Houdini 22.0 builds, not " + hou.applicationVersionString())
        return 2
    report = {"build": hou.applicationVersionString(), "contexts": {}, "native_control": {}}
    problems = []
    for context in CONTEXTS:
        report["contexts"][context] = {}
        for way in ("vertical", "horizontal"):
            if not set_direction(way):
                raise RuntimeError("could not write the temporary direction file")
            result = attempt(run_context, context, way)
            report["contexts"][context][way] = result
            label = "%s %s" % (context, way)
            if "error" in result:
                problems.append(label + ": did not run")
                continue
            for name in ("unwired", "chain"):
                measured = (result[name] or {}).get("measured")
                if measured != way:
                    problems.append("%s: %s nodes came out %s" % (label, name, measured))
            for entry in result["steps"]:
                for key in ("error", "moved", "overlaps"):
                    if entry[key]:
                        problems.append("%s: %s: %s" % (label, entry["step"], key))
        report["native_control"][context] = attempt(native_control, context)
    report["problems"] = problems
    text = json.dumps(report, indent=2, default=str)
    print(text)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print("FAIL: %d problem(s)" % len(problems) if problems
          else "PASS: no artist item moved, and every network followed the setting")
    return 1 if problems else 0


if __name__ == "__main__":
    try:
        status = main()
    finally:
        shutil.rmtree(_TEMP, ignore_errors=True)
    raise SystemExit(status)
