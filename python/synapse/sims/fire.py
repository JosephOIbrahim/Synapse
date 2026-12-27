"""Set one object or SOP on fire, or make a small ring that burns, on the smoke's chain (``sims/pyro.py``).

The source gives off one thing, flame. In the solver a flame has a lifetime: it is used up as it rises,
and while it burns it makes heat, which lifts it, and soot, which is the smoke. So nothing
else has to be kept in step with it.

Names, menus and defaults are from the 22.0.508 catalogue, what the values do is from SideFX's pages on
flames, and scripts/fire_probe.py measures it. ``hou`` is passed in. Main thread only.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

from . import pyro
from .cloth import find as _find
from .h22_recipes import set_menu, set_parm

#: True puts the row in Commands. It passed in Houdini 22.0.508 on 2026-12-27, and an artist picked its look from a
#: rendered clip and drawn previews.
PROVEN_IN_HOUDINI = True
KEY = "synapse_fire"
FRAMES, SOURCE_FRAMES = pyro.FRAMES, pyro.SOURCE_FRAMES
#: The test ring's average on the processor, from scripts/fire_probe.py.
SECONDS_PER_FRAME: Optional[float] = 0.039
#: ``flames`` is the lifespan in seconds for a source one unit across. A flame climbs with the square root of its
#: size, so its lifespan follows the same root. Measured for sources 0.25, 1 and 2 units across, the flames got 2.1, 2.5
#: and 2.6 times as tall as the source. ``heating`` is how fast the heat follows the flame: at Houdini's 1 it takes
#: seconds, and the flames stay low.
CONTROLS_AT_START = {"flames": 0.6, "smoke": 1.0, "rise": 0.4, "churn": 0.5, "heating": 20.0,
                     "detail": pyro.CONTROLS_AT_START["detail"], "fade": 0.1, "cooling": 0.5}

SmokeRefusal = pyro.SmokeRefusal


def lifespan(size: float) -> float:
    """Seconds a flame of 1 burns, for a source of this size."""
    return CONTROLS_AT_START["flames"] * math.sqrt(size)


def _volumes(node, size: float, voxel: float, rec, hou):
    """The smoke's points and volumes, with the moving noise on ``burn``: how much flame each spot gives off."""
    # Density stays on the points: it is how much each one covers. A spot with less flame burns out lower down.
    return pyro._volumes(node, size, voxel, rec, hou, "fire", "burn", "uneven_flame", 0.8)


def _solver(volumes, size: float, voxel: float, box, floor: Optional[float], start: int, until: int, rec, hou):
    solver = pyro._solver(volumes, size, voxel, box, floor, start, until, rec, hou, "fire")
    at = CONTROLS_AT_START
    values: Dict[str, Any] = {
        "numsources": 1, "numfields": 4,
        "addflamefield": 1, "flames_lifespan": lifespan(size),
        # Heat is there within a few frames of the flame, and cools once the flame is gone.
        "temperature_doadd": 1, "temperature_pullstrength": at["heating"], "temperature_amount": 1.0, "temperature_controlrange": [0.0, 1.0],
        # Smoke comes off the flame. "max" fills up to the amount, and never piles up.
        "soot_doemit": 1, "soot_amount": at["smoke"], "soot_controlrange": [0.2, 0.5],
        "buoyancylift": at["rise"], "tempcooling": at["cooling"], "dissipation": at["fade"],
        # Shredding from 0 to 2 changed the flame less than another noise seed did, so it stays off.
        "enable_shredding": 0,
        # Without it the flames are straight streaks.
        "enable_turbulence": 1, "turbulence": at["churn"]}
    for name, value in values.items():
        set_parm(solver, name, value, rec.parms)
    set_menu(solver, "temperature_mergemethod", "pull", rec.parms)
    set_menu(solver, "soot_mergemethod", "max", rec.parms)
    set_parm(solver, "source_volume1", "burn", rec.parms)
    set_parm(solver, "source_vfield1", "flame", rec.parms)
    set_parm(solver, "export_enable4", 1, rec.parms)
    set_parm(solver, "export_fieldname4", "flame", rec.parms)
    set_menu(solver, "export_visible4", "invisible", rec.parms)
    return solver


def _look(cache, rec, hou):
    look = pyro._look(cache, rec, hou, "fire")
    for name, value in (("enablefire", 1), ("firek_volumename", "flame"), ("firecolor_volumename", "flame"),
                        ("firekrange", [0.0, 1.0]), ("firecolorrange", [0.0, 1.0])):
        set_parm(look, name, value, rec.parms)
    return look


def _notes(source: pyro.Source) -> List[str]:
    says = pyro._shared_notes(source, "fire")
    if source.size <= 0.5 or source.size >= 2.0:
        says.append(f"The source is {source.size:.3g} m across at Houdini's scale of one unit per meter. Flame Lifespan is set to "
                    f"{lifespan(source.size):.2g} seconds for that size. " + (
                        "Small flames are quick and flicker." if source.size <= 0.5 else
                        "Large flames are slow, and that slowness is what makes them look large."))
    if source.size < 0.02 or source.size > 100.0:
        says.append("That is an unusual size for something that burns, so check the scale first.")
    return says


FIRE = pyro.Kind("fire", KEY, _volumes, _solver, _look, _notes)


def make(hou, source: str = "") -> Dict[str, Any]:
    """Build the fire. ``source`` "" is the test ring. As ``pyro.make``."""
    return pyro.make(hou, source, FIRE)


def words(made: Dict[str, Any]) -> str:
    """What was built, how long to wait, and what the artist should know about it."""
    first = (f"Fire: {made['source']} burns in {made['home']}, as one undo step. The object itself isn't changed or burnt away."
             if made["source"] else f"Fire test: a small ring on the floor burns in {made['home']}, as one undo step.")
    first += f" The flames get no more fuel after frame {made['source_until']}, and what is left fades until frame {made['frames'][1]}."
    return pyro._reply(made, first, "fire", SECONDS_PER_FRAME)


def find(hou, path: str = "") -> Any:
    """The fire object at or above ``path``, else the only one in /obj, else None."""
    return _find(hou, path, KEY)
