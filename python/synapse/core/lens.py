"""A USD camera's lens and film back in millimetres.

USD counts both in tenths of a scene unit. In a scene of 1 unit = 1 m an 85 mm lens is stored as
0.85, which read as millimetres is a lens that doesn't exist. Focus distance and clipping range
are in scene units, the f-stop has no unit: they aren't here.
"""
from __future__ import annotations

from typing import Any

NAMES = ("focalLength", "horizontalAperture", "verticalAperture", "horizontalApertureOffset", "verticalApertureOffset")


def factor(prim: Any, when: Any = None) -> float:
    """What to multiply this camera's stored numbers by. A camera brought in from a scene with
    other units keeps its numbers, and a stage may not say its units, so the film back tells which it is."""
    from pxr import Usd, UsdGeom  # noqa: PLC0415 -- only Houdini has it for sure

    scale = 100 * UsdGeom.GetStageMetersPerUnit(prim.GetStage())
    back = UsdGeom.Camera(prim).GetHorizontalApertureAttr().Get(Usd.TimeCode.Default() if when is None else when) or 0
    return next((s for s in (scale, 1.0, 100.0) if 1 <= back * s <= 200), 1.0)


def millimetres(prim: Any, name: str, value: Any, when: Any = None) -> "float | None":
    """This lens value in mm, or None when it isn't one."""
    if name not in NAMES or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if str(prim.GetTypeName()) != "Camera":
        return None
    return round(value * factor(prim, when), 4)


def stored(prim: Any, value: float, when: Any = None) -> float:
    """The number USD keeps for ``value`` mm on this camera."""
    return round(value / factor(prim, when), 6)
