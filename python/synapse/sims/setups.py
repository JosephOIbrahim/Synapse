"""The simulations an artist can ask for by name: a sand pile and a soft-body drop.

:func:`make` builds one in its own geometry object under ``/obj``, with a File
Cache after it, as one undo step. It cooks nothing and writes nothing. "Cache the
sim" goes through ``cache_control``, which asks first. Runs on Houdini's main thread.
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from . import h22_recipes as recipes
from ..core import undo_record
from ..server.node_placement import arrange_children, place_node
from ..touched import capture

logger = logging.getLogger(__name__)

#: The frames both setups were cooked over in Houdini 22.0.508.
FRAMES = (1, 24)
SETUPS = {
    "sand_pile": ("Sand pile", recipes.mpm_sand_pile,
                  "A block of sand falls on a slab and spreads into a pile."),
    "jello_drop": ("Soft-body drop", recipes.mpm_jello_drop,
                   "A soft block falls, squashes and settles on the ground."),
}


def make(which: str, hou: Any) -> Dict[str, Any]:
    """Build one setup. When a step fails, what it made is removed and the error is raised."""
    title, build, _says = SETUPS[which]
    with undo_record.build("SYNAPSE: " + title, hou.undos) as step:
        home = hou.node("/obj").createNode("geo", which)
        try:
            built = build(home, hou_module=hou)
            # The new node is on display. Past the first frame Houdini would simulate
            # every frame up to the playhead to draw it, before anyone pressed play.
            shows = hou.frame() <= FRAMES[0]
            cache = recipes.cache_sim_versioned(hou.node(built["sim_node"]), name=which + "_cache",
                                                frame_range=FRAMES, hou_module=hou)
            shown = hou.node(cache["cache_node"])
            home.setDisplayFlag(shows)
            shown.setDisplayFlag(True)
            shown.setRenderFlag(True)
            arrange_children(home)
            place_node(home)
            step.made = undo_record.ids(home)
        except Exception:
            home.destroy()
            raise
        capture.step("sim_setup", [home.path()], hou)
        return {"home": home.path(), "sim": built["sim_node"], "cache": shown.path(), "frames": list(FRAMES),
                "hidden": not shows}


def words(which: str, made: Dict[str, Any]) -> str:
    title, _build, says = SETUPS[which]
    return ("%s: built in %s, as one undo step. %s\n\n"
            "Go to frame %d%s and press play. Nothing was simulated or written yet. It is small on purpose, "
            "about 1,000 points, so it is a start and not a final look.\n\n"
            "To write frames %d to %d to disk, say \"cache the sim\". SYNAPSE asks before it writes."
            % (title, made["home"], says, made["frames"][0],
               ", turn on the display flag of %s" % made["home"] if made.get("hidden") else "", *made["frames"]))
