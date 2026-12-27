"""The fire's controls: what each does, its value now, and moving one of them a step.

The machinery is the smoke's (``pyro_guide``). Four controls are the fire's own overview: Flames, Smoke,
Rise and Churn. Fade and Detail can be asked for and stepped too, and aren't in the overview.

Shredding is left out on purpose: from 0 to 2 it changed the flames less than another noise seed did.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Dict

from . import pyro_guide
from .pyro_guide import Book, Control

MARK = "synapse_fire"
ROW = ("Fire", "make a fire test", "A small ring on the floor burns, with flames and their smoke.")
#: As in ``pyro_guide``: probe row -> whether it passed in Houdini 22.0.508. Filled from scripts/fire_probe.py by hand.
#: ``fade`` and ``half_life`` are the smoke's, on the same solver. ``churn`` rests
#: on one drawing at 0.5, where the flames sway twice as far as in four without it. Whether smaller voxels look finer isn't measured.
PROVEN_ROWS: Dict[str, bool] = dict.fromkeys(("flames", "smoke", "rise", "churn", "fade", "half_life", "cost"), True)

_FADE, _DETAIL = pyro_guide.CONTROLS["fade"], pyro_guide.CONTROLS["detail"]

CONTROLS: Dict[str, Control] = {
    "flames": Control(
        "Flames", r"flames?|flame (?:lifespan|height|size)|lifespan", "flames_lifespan", "Flame Lifespan", "", 1.5, 0.3,
        (("flames", "Flame Lifespan is how many seconds a flame burns after it leaves the source."),),
        (("flames", "With more of it the flames reach higher before they burn out."),),
        (("flames", "With less of it they burn out lower down."),),
        (("flames", "A longer burn also makes more heat and more smoke, because both come from the flame."),)),
    "smoke": Control(
        "Smoke", r"smoke|soot|smok(?:iness|ey|y)", "soot_amount", "Emission Scale", "soot_doemit", 2.0, 0.5,
        (("smoke", "Smoke sets how much soot the flames leave behind."),),
        (("smoke", "With more of it the smoke is thicker."),),
        (("smoke", "With less of it the smoke is thinner, and you see more of the flames."),),
        (("smoke", "The amount follows the flame, so there is no smoke without a flame to make it."),)),
    "rise": replace(
        pyro_guide.CONTROLS["rise"],
        what=(("rise", "The flame heats the air, heat lifts it, and Rise sets how hard."),),
        more=(("rise", "With more Rise the flames climb faster and stretch taller."),),
        less=(("rise", "With less Rise they climb slower and stay lower."),),
        watch=(("rise", "Slow flames read as large, and quick ones as small."),)),
    "churn": replace(
        pyro_guide.CONTROLS["churn"],
        what=(("churn", "Churn rolls the flames about, so that they don't burn as straight streaks."),),
        more=(("churn", "With more Churn they sway and break up more."),),
        less=(("churn", "With less Churn they burn straighter."),)),
    "fade": _FADE,
    "detail": replace(
        _DETAIL, what=(("detail", "Voxel Size is the size of the smallest cube the fire is made of."),),
        watch=(("cost", "Half the voxel size puts eight times the voxels in the same space. The solver only works where the fire is, so a small "
                         "test took 1.1 times as long. Its flames also came out about a quarter taller, so check their height again after a change."),)),
}


def book() -> Book:
    return Book("fire", MARK, CONTROLS, PROVEN_ROWS, "make the flames taller", ("fade", "detail"))


def control(said: str) -> str:
    """The control these words name, or ""."""
    return pyro_guide.control(said, CONTROLS)


def explain(home: Any, asked: str = "") -> str:
    return pyro_guide.explain(home, asked, book())


def step(home: Any, hou: Any, key: str, up: bool) -> Dict[str, Any]:
    return pyro_guide.step(home, hou, key, up, book())
