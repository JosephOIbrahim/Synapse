"""A File Cache after a simulation that has none, once the artist said yes.

"Cache the sim" writes through a File Cache node. A scene without one used to send the line to
the model. This puts the node in: wired after the solver, with what read the solver now reading
the cache. It cooks nothing and writes nothing; ``cache_control`` asks before it writes.
Runs on Houdini's main thread.
"""
from __future__ import annotations

from typing import Any, Dict

from synapse.core import undo_record
from synapse.server.node_placement import place_node
from synapse.touched import capture

from . import h22_recipes as recipes


def _wire(node, index, source, stream):
    node.setInput(index, source, stream) if stream else node.setInput(index, source)


def add(path: str, hou: Any) -> Dict[str, Any]:
    solver = hou.node(path)
    if solver is None:
        raise recipes.RecipeError(f"{path} is no longer in the scene, so nothing was added")
    vellum = solver.type().name().split("::")[0] == "vellumsolver"      # geometry, constraints and colliders
    streams = 3 if vellum else 1
    start, end = (int(f) for f in hou.playbar.frameRange())
    shown, rendered = solver.isDisplayFlagSet(), solver.isRenderFlagSet()
    wires = [(c.outputNode(), c.inputIndex(), c.outputIndex()) for c in solver.outputConnections()]
    before = {n.path() for n in solver.parent().children()}
    with undo_record.build("SYNAPSE: File Cache", hou.undos) as step:
        try:
            made = recipes.cache_sim_versioned(solver, frame_range=(start, end),
                                               cache_type="vellumio" if vellum else "filecache",
                                               streams=streams, rewire_outputs=False, hou_module=hou)
            cache = hou.node(made["cache_node"])
            for node, index, stream in wires:       # what reads another output still reads the solver
                if stream < streams:
                    _wire(node, index, cache, stream)
            # The view keeps showing the same thing, now through the cache.
            if shown:
                cache.setDisplayFlag(True)
            if rendered:
                cache.setRenderFlag(True)
        except Exception:
            for node in solver.parent().children():
                if node.path() not in before:
                    node.destroy()
            for node, index, stream in wires:       # what read the solver reads it again
                _wire(node, index, solver, stream)
            raise
        place_node(cache)
        step.made = undo_record.ids(cache)
        # The solver gave up the view, and what read it now reads the cache.
        changed = [solver] * bool(shown or rendered) + [n for n, _, stream in wires if stream < streams]
        capture.made(cache, "cache_add", hou)
        if changed:
            capture.step("cache_add", [n.path() for n in changed], hou)
    return {"cache": cache.path(), "sim": path, "frames": (start, end), "kind": "Vellum I/O" if vellum else "File Cache"}


def words(made: Dict[str, Any]) -> str:
    return ("Added %s, a %s right after %s, set to frames %d to %d. Nothing was simulated or written yet.\n\n"
            "Say \"cache the sim\" to write it. SYNAPSE tells you the frames and the folder first, and waits for your yes."
            % (made["cache"], made["kind"], made["sim"], *made["frames"]))
