"""Light rig and camera: the two recipes that place something by the subject's size.

Pure maths. Front is +Z on a Y-up stage and -Y on a Z-up one. Lights and
cameras point down their own -Z.
"""
from __future__ import annotations

import math
import re
from typing import Any, Mapping

from .appending import Chain, SceneRecipe, cannot_append, leaf, missing_prim, number
from .contract import BuildPlan, Refusal, SceneFacts, Slot

LIGHTS, CAMERAS = "/lights", "/cameras"
INTENSITY = "xn__inputsintensity_i0a"
EXPOSURE = "xn__inputsexposure_vya"
WIDTH, HEIGHT = "xn__inputswidth_zta", "xn__inputsheight_mva"
NORMALIZE = "xn__inputsnormalize_i0a"

# Distances and sizes are multiples of the subject's radius, so a light covers
# the same angle at any scene scale and its exposure does not depend on scale.
_DISTANCE = 3.0
_SIZE = 0.5             # of the distance
_DOME_EXPOSURE = -2.0
_RECTS = {              # name: (degrees round from the front, degrees up, exposure)
    "key_light": (-45.0, 35.0, 3.5),
    "fill_light": (50.0, 20.0, 1.5),        # two stops under the key, 4:1
    "rim_light": (150.0, 45.0, 3.0),
}
_DOME = "env_light"
_OWN_LIGHT = re.compile(r"(%s)\d*" % "|".join([_DOME, *_RECTS]))

_APERTURE = 20.955      # mm, Houdini's own default width
_ASPECT = 16.0 / 9.0
_MARGIN = 1.1

Vec = tuple[float, float, float]


def measure(bounds: Any) -> tuple[Vec, float] | None:
    """Centre and radius of a bounding box, or None when it is not a usable size.
    An empty USD box has its minimum above its maximum."""
    try:
        low, high = (tuple(float(v) for v in corner) for corner in bounds)
    except (TypeError, ValueError):
        return None
    if len(low) != 3 or len(high) != 3 or not all(map(math.isfinite, low + high)):
        return None
    if any(a > b for a, b in zip(low, high)):
        return None
    radius = math.dist(low, high) / 2.0
    if not math.isfinite(radius) or radius <= 0.0:
        return None
    return tuple((a + b) / 2.0 for a, b in zip(low, high)), radius


def around(centre: Vec, distance: float, azimuth: float, elevation: float, up: str) -> Vec:
    """A point ``distance`` from ``centre``: degrees round from the front, degrees up."""
    a, e = math.radians(azimuth), math.radians(elevation)
    side, forward, height = math.cos(e) * math.sin(a), math.cos(e) * math.cos(a), math.sin(e)
    offset = (side, -forward, height) if up == "Z" else (side, height, forward)
    return tuple(number(c + distance * o) for c, o in zip(centre, offset))


def aim(position: Vec, target: Vec, up: str) -> Vec:
    """rx, ry, rz in degrees (X first, then Y, then Z) that point -Z at ``target``, held level."""
    length = math.dist(position, target)
    x, y, z = ((t - p) / length for p, t in zip(position, target))
    if up == "Z":
        angles = math.acos(max(-1.0, min(1.0, -z))), 0.0, math.atan2(-x, y)
    else:
        angles = math.asin(max(-1.0, min(1.0, y))), math.atan2(-x, -z), 0.0
    return tuple(number(math.degrees(v)) for v in angles)


def _transform(position: Vec, target: Vec, up: str) -> dict[str, float]:
    return dict(zip(("tx", "ty", "tz", "rx", "ry", "rz"), position + aim(position, target, up)))


def _check_transform(chain: Chain, name: str, parms: Mapping[str, Any]) -> None:
    for parm in ("tx", "ty", "tz", "rx", "ry", "rz"):
        what = "position" if parm[0] == "t" else "rotation"
        chain.check("parm", "%s %s %s is %g" % (name, what, parm[1].upper(), parms[parm]),
                    path=chain.path(name), parm=parm, value=parms[parm])


def _subject(facts: SceneFacts, path: str | None) -> "tuple[Vec, float] | None | Refusal":
    """Centre and radius of the named prim or the whole stage; None when the stage has no size.
    A named prim that cannot be measured is refused: aiming at the origin instead would miss it."""
    if path is None:
        return measure(facts.bounds)
    refusal = missing_prim(facts, path)
    if refusal:
        return refusal
    return measure(facts.prim_bounds.get(path)) or Refusal(
        "scene.no_size", "SYNAPSE could not measure %s, so it cannot aim at it." % path,
        "Name a prim that holds visible geometry, or leave it out to use the whole stage.")


def _up(facts: SceneFacts, still_open: list[str]) -> str:
    if facts.up_axis not in ("Y", "Z") and facts.display is not None:
        still_open.append("The stage's up axis could not be read. Y-up was assumed.")
    return "Z" if facts.up_axis == "Z" else "Y"


def prepare_light_rig(facts: SceneFacts, values: Mapping[str, Any]) -> "BuildPlan | Refusal":
    refusal = cannot_append(facts)
    if refusal:
        return refusal
    lights = [p.path for p in facts.prims or () if "Light" in p.type and not p.type.endswith("Filter")]
    own = [path for path in lights if _OWN_LIGHT.fullmatch(leaf(path))]
    if own:
        return Refusal("light_rig.exists", "The stage already has this rig's lights: %s." % ", ".join(own[:4]),
                       "Adjust those lights, or display a node before them.")
    subject = _subject(facts, values["subject"])
    if isinstance(subject, Refusal):
        return subject

    still_open: list[str] = []
    up = _up(facts, still_open)
    centre, radius = subject or ((0.0, 0.0, 0.0), 1.0)
    target_name = values["subject"] or "the whole stage"
    chosen = ["Lights aim at the centre of %s" % target_name if subject else
              "Lights aim at the origin, sized for a subject 2 units across"]
    if subject is None:
        still_open.append("Nothing on the stage could be measured, so the lights are not fitted to a subject.")

    chain = Chain(facts)
    rects = [name for name in _RECTS if name != "rim_light" or values["rim"]]
    made: list[tuple[str, dict[str, float]]] = []
    dome = chain.free(_DOME, LIGHTS)
    chain.add("domelight", dome, {"primpath": LIGHTS + "/" + dome, INTENSITY: 1.0, EXPOSURE: _DOME_EXPOSURE})
    # The dome's prim type differs between node versions (DomeLight, DomeLight_1),
    # so its composed values stand in for a type check.
    made.append((dome, {"inputs:intensity": 1.0, "inputs:exposure": _DOME_EXPOSURE}))
    distance = _DISTANCE * radius
    size = number(_SIZE * distance)
    for base in rects:
        azimuth, elevation, exposure = _RECTS[base]
        name = chain.free(base, LIGHTS)
        parms = {"lighttype": "UsdLuxRectLight", "primpath": LIGHTS + "/" + name,
                 **_transform(around(centre, distance, azimuth, elevation, up), centre, up),
                 INTENSITY: 1.0, EXPOSURE: exposure, WIDTH: size, HEIGHT: size, NORMALIZE: 0}
        chain.add("light", name, parms)
        _check_transform(chain, name, parms)
        made.append((name, {"inputs:intensity": 1.0, "inputs:exposure": exposure,
                            "inputs:width": size, "inputs:height": size}))
    if values["output"]:
        chain.add("null", chain.free("OUTPUT"))

    at = chain.path(chain.tail)
    for name, attrs in made:
        prim = LIGHTS + "/" + name
        if name != dome:
            chain.check("prim", "%s is an area light on the stage" % name, at=at, prim=prim, type="RectLight")
        for attr, value in attrs.items():
            chain.check("prim_attr", "%s %s is %g" % (name, attr[7:], value),
                        at=at, prim=prim, attr=attr, value=value)
        chosen.append("%s exposure %g" % (name, attrs["inputs:exposure"]))
    chosen.append("Area lights %g wide, %g from the subject" % (size, number(distance)))
    if lights:
        still_open.append("The stage already has %d other light%s. The rig adds to %s." % (
            len(lights), "s"[:len(lights) != 1], "them" if len(lights) != 1 else "it"))
    still_open.append("Exposures are starting values. Judge them in a render.")
    return chain.finish("light_rig", LIGHT_RIG.title, values, still_open, chosen)


def prepare_camera(facts: SceneFacts, values: Mapping[str, Any]) -> "BuildPlan | Refusal":
    refusal = cannot_append(facts)
    if refusal:
        return refusal
    chain, chosen, still_open = Chain(facts), [], []
    name, focal = values["name"], values["focal_length"]
    if name is None:
        name = chain.free("camera", CAMERAS)
    else:
        refusal = chain.taken(name, CAMERAS)
        if refusal:
            return refusal
    subject = _subject(facts, values["look_at"])
    if isinstance(subject, Refusal):
        return subject
    if focal is None:
        focal = 50.0
        chosen.append("Focal length 50 mm")
    up = _up(facts, still_open)

    prim = CAMERAS + "/" + name
    parms = {"primpath": prim, "focalLength": focal, "horizontalAperture": _APERTURE}
    if subject:
        centre, radius = subject
        half = math.atan(_APERTURE / _ASPECT / 2.0 / focal)
        distance = _MARGIN * radius / math.sin(half)
        parms.update(_transform(around(centre, distance, 0.0, 10.0, up), centre, up))
        # Houdini's near clip would cut into a small subject.
        parms["clippingRange1"] = number((distance - radius) / 100.0)
        parms["clippingRange2"] = number((distance + radius) * 1000.0)
        chosen.append("Placed in front of %s, %g units from its centre" % (
            values["look_at"] or "the whole stage", number(distance)))
        still_open.append("Framed for a 16:9 picture. A narrower one may crop the subject.")
    else:
        still_open.append("Nothing on the stage could be measured, so the camera is at the origin and frames nothing.")

    at = chain.add("camera", name, parms)
    chain.check("prim", "%s is a camera on the stage" % prim, at=at, prim=prim, type="Camera")
    # Checked on the node: Houdini writes the USD value in scene units, not millimetres.
    chain.check("parm", "Focal length is %g mm" % focal, path=at, parm="focalLength", value=focal)
    chain.check("parm", "Aperture is %g mm wide" % _APERTURE, path=at,
                parm="horizontalAperture", value=_APERTURE)
    if subject:
        _check_transform(chain, name, parms)
        for parm, label in (("clippingRange1", "Near"), ("clippingRange2", "Far")):
            chain.check("parm", "%s clipping is %g" % (label, parms[parm]), path=at,
                        parm=parm, value=parms[parm])
    still_open.append("No render settings use this camera yet.")
    return chain.finish("camera", CAMERA.title, dict(values, name=name, focal_length=focal), still_open, chosen)


LIGHT_RIG = SceneRecipe(
    "light_rig", "Solaris light rig",
    "Dome, key and fill lights aimed at a subject. Not for changing existing lights.",
    (Slot("subject", "prim_path", "prim to light; default whole stage"),
     Slot("rim", "flag", "add a rim light", default=False),
     Slot("output", "flag", "end on an OUTPUT null; default true", default=True)),
    prepare_light_rig)

CAMERA = SceneRecipe(
    "camera", "Camera",
    "One new camera, placed to fit its subject. Not for moving an existing camera.",
    (Slot("focal_length", "number", "mm; default 50", minimum=4.0, maximum=1200.0),
     Slot("name", "name", "node name"),
     Slot("look_at", "prim_path", "prim to frame; default whole stage")),
    prepare_camera)
