"""One camera or one light, placed from what the model understood of a request.

The model says what the artist meant (this subject, from the left, low, looking up, a warm
sun); the arithmetic is done here, on the scene's own sizes. In a real shot the model
worked out positions and angles by itself: two cameras looked away from their subject,
one tilted up where the reply said down, a sky was a sphere light and a sun gave almost no
light. Behind ``synapse_place_camera`` and ``synapse_place_light``
(server/handlers_place.py). Pure: no hou, no pxr.
"""
from __future__ import annotations

import math
from typing import Any, Iterable, Mapping

from .appending import RENDER_ENDS, Chain, base_type, cannot_append, leaf, number, picture_end
from .contract import BuildPlan, Refusal, SceneFacts
from .rigging import (_APERTURE, _ASPECT, _RECTS, _SIZE, CAMERAS, EXPOSURE, HEIGHT, INTENSITY, LIGHTS, NORMALIZE, WIDTH,
                      Vec, _check_transform, _front, _up, aim, around, measure)

SIDES = ("front", "back", "left", "right", "front_left", "front_right", "back_left", "back_right")
HEIGHTS = ("low", "eye", "high", "top")
#: How much of the picture the subject takes: 1 touches the edges, more is cut off by them on purpose.
FRAMINGS = {"whole": .9, "close": 1.8, "wide": .4}
_ROUND = {"front": 0., "front_right": 45., "right": 90., "back_right": 135., "back": 180., "back_left": -135., "left": -90., "front_left": -45.}
_LENS = (10.0, 400.0)       # mm, for a lens worked out from a given distance
_OVER_GROUND = .06          # a low camera's height over the subject's foot, in subject heights

KINDS = {                   # kind: (node type, lighttype, USD type, node name, starting exposure)
    "sun": ("light", "UsdLuxDistantLight", "DistantLight", "sun", 2.5),      # normalized: what arrives is 2**2.5, over three times the sky's
    "sky": ("domelight", "", "", "sky", -1.0),
    "area": ("light", "UsdLuxRectLight", "RectLight", "area_light", 2.5),
    "disk": ("light", "UsdLuxDiskLight", "DiskLight", "disk_light", 2.5),
    "sphere": ("light", "UsdLuxSphereLight", "SphereLight", "sphere_light", 2.5),
}
_LIGHT_UP = {"low": 10.0, "eye": 20.0, "high": 50.0, "top": 88.0}
COLORS = {"warm": (1.0, .72, .45), "neutral": (1.0, 1.0, 1.0), "cool": (.62, .78, 1.0)}
PICTURE = "xn__inputstexturefile_r3ah"
COLOR = tuple("xn__inputscolor_zta" + part for part in "rgb")


# -- what a camera sees ----------------------------------------------------------

def corners(bounds) -> tuple:
    (x0, y0, z0), (x1, y1, z1) = bounds
    return tuple((x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1))


def join(boxes: Iterable) -> "tuple | None":
    """The box round all of ``boxes``, each (min, max), or None."""
    boxes = [b for b in boxes if b is not None]
    if not boxes:
        return None
    return tuple(min(b[0][i] for b in boxes) for i in range(3)), tuple(max(b[1][i] for b in boxes) for i in range(3))


def _axes(position: Vec, target: Vec, up: str) -> tuple:
    """Right, up and forward of a level camera at ``position`` that looks at ``target``."""
    forward = [t - p for p, t in zip(position, target)]
    length = math.hypot(*forward) or 1.0
    forward = [v / length for v in forward]
    sky = (0., 0., 1.) if up == "Z" else (0., 1., 0.)
    right = _cross(forward, sky)
    size = math.hypot(*right)
    right = [v / size for v in right] if size > 1e-9 else [1., 0., 0.]
    return right, _cross(right, forward), forward


def _cross(a, b) -> list:
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def takes(points, position: Vec, target: Vec, up: str, focal: float, wide: float = _APERTURE, high: float = _APERTURE / _ASPECT) -> float:
    """How much of half the picture the farthest point needs: 1 is the edge. Infinite when one is beside or behind the lens."""
    right, above, forward = _axes(position, target, up)
    most = 0.0
    for point in points:
        off = [p - e for p, e in zip(point, position)]
        depth = sum(a * b for a, b in zip(off, forward))
        if depth <= 1e-6 * (1.0 + math.dist(position, target)):
            return math.inf
        x, y = (abs(sum(a * b for a, b in zip(off, axis))) / depth * 2.0 * focal for axis in (right, above))
        most = max(most, x / wide, y / high)
    return most


def _least(fits, start: float) -> "float | None":
    """The smallest distance from ``start`` on where ``fits`` holds, or None."""
    far = start
    for _ in range(60):
        if fits(far):
            break
        far *= 1.5
    else:
        return None
    near = far / 1.5
    for _ in range(40):
        middle = (near + far) / 2.0
        near, far = (near, middle) if fits(middle) else (middle, far)
    return far


def _eye(bounds, distance: float, side: str, height: str, up: str) -> Vec:
    centre, _radius = measure(bounds)
    if height != "low":
        return around(centre, distance, _ROUND[side], {"eye": 8.0, "high": 35.0, "top": 89.0}[height], up)
    axis = 2 if up == "Z" else 1
    place = list(around(centre, distance, _ROUND[side], 0.0, up))
    tall = bounds[1][axis] - bounds[0][axis]
    place[axis] = number(bounds[0][axis] + _OVER_GROUND * (tall or max(b - a for a, b in zip(*bounds))))
    return tuple(place)


def tilt(position: Vec, target: Vec, up: str) -> float:
    """Degrees the view goes up; below zero it looks down."""
    axis = 2 if up == "Z" else 1
    return math.degrees(math.asin(max(-1.0, min(1.0, (target[axis] - position[axis]) / (math.dist(position, target) or 1.0)))))


def turned(bounds, position: Vec, up: str, focal: float, wide: float, high: float, fill: float,
           stay: bool = True) -> "tuple[Vec, Vec, bool] | None":
    """An existing camera on ``bounds``: ``(position, target, moved)``. It stays where it is when the subject fits
    from there, and else backs away level, so a low camera doesn't go under the ground.
    Without ``stay`` it also comes nearer, until the subject takes ``fill`` of the picture. None when nothing fits."""
    centre, radius = measure(bounds)
    points = corners(bounds)
    if stay and math.dist(position, centre) > 1e-6 * radius and takes(points, position, centre, up, focal, wide, high) <= max(fill, 1.0):
        return tuple(position), centre, False
    flat = (0, 1) if up == "Z" else (0, 2)
    away = [position[i] - centre[i] for i in flat]
    length = math.hypot(*away)
    if length < 1e-6 * radius:
        away, length = ([0., -1.] if up == "Z" else [0., 1.]), 1.0
        stay = False

    def at(distance):
        place = list(position)
        for i, v in zip(flat, away):
            place[i] = number(centre[i] + v / length * distance)
        return tuple(place)
    found = _least(lambda d: takes(points, at(d), centre, up, focal, wide, high) <= fill, length if stay else .05 * radius)
    return None if found is None else (at(found), centre, True)


# -- plans ---------------------------------------------------------------------------

def _start(facts: SceneFacts, after: str) -> "tuple[Chain, tuple | None, list] | Refusal":
    """The chain to add to, the wire it goes on, and what to say about its place."""
    end = picture_end(facts)
    refusal = cannot_append(facts)
    if refusal and not (end and refusal.code == "scene.display_rop" and facts.prims is not None):
        return refusal
    chain = Chain(facts)
    if after and after != facts.display:
        known = {n.path: n for n in facts.nodes}
        if after not in known:
            return Refusal("place.after", "There is no node %s in %s." % (after, facts.parent), "Leave after out to add it where the render gets it.")
        fed = [n for n in facts.nodes if any(path == after for _i, path, _o in n.inputs)]
        if len(fed) == 1 and len([1 for _i, path, _o in fed[0].inputs if path == after]) == 1:
            index, _path, stream = next(row for row in fed[0].inputs if row[1] == after)
            if index == 0 and stream == 0 and base_type(fed[0].type) not in ("merge", "sublayer", "switch"):
                return chain, (after, fed[0].path), []
        return Refusal("place.after", "%s %s, so a node after it isn't on one wire." % (
            leaf(after), "feeds %d nodes" % len(fed) if len(fed) > 1 else "feeds nothing and isn't on display" if not fed else
            "goes into another input of %s" % leaf(fed[0].path)), "Leave after out to add it where the render gets it.")
    if after and base_type(next((n.type for n in facts.nodes if n.path == after), "")) not in RENDER_ENDS:
        end = None                                      # the artist named the node on display
    return chain, end, []


def _add(chain: Chain, end, kind: str, name: str, parms: Mapping[str, Any]) -> str:
    if end:
        chain.go_before(*end)
    node = chain.add(kind, name, parms)
    if end:
        chain.close(end[1])
    return node


def prepare_camera(facts: SceneFacts, given: Mapping[str, Any], bounds) -> "tuple[BuildPlan, dict] | Refusal":
    """A new camera on ``bounds``. ``given``: name, side, height, framing, distance, focal_length, after."""
    started = _start(facts, given.get("after") or "")
    if isinstance(started, Refusal):
        return started
    chain, end, still_open = started
    name = given.get("name")
    if name:
        refusal = chain.taken(name, CAMERAS)
        if refusal:
            return refusal
    name = name or chain.free("camera", CAMERAS)
    up = _up(facts, still_open)
    centre, radius = measure(bounds)
    points, fill = corners(bounds), FRAMINGS[given.get("framing") or "whole"]
    side, height = given.get("side") or "front", given.get("height") or "eye"
    focal, distance = given.get("focal_length"), given.get("distance")
    wide, high = _APERTURE, _APERTURE / (given.get("aspect") or _ASPECT)
    if distance:
        place = _eye(bounds, distance, side, height, up)
        if not focal:                                   # so far away, with the subject in the picture: the lens does it
            needs = takes(points, place, centre, up, 50.0, wide, high)
            focal = number(round(min(_LENS[1], max(_LENS[0], 50.0 * fill / needs)), 1)) if needs > 0 else 50.0
    else:
        focal = focal or 50.0
        distance = _least(lambda d: takes(points, _eye(bounds, d, side, height, up), centre, up, focal, wide, high) <= fill, .05 * radius)
        if distance is None:
            return Refusal("place.no_fit", "No distance gets the subject into the picture with a %g mm lens." % focal, "Give a shorter lens.")
        place = _eye(bounds, distance, side, height, up)
    prim, away = CAMERAS + "/" + name, math.dist(place, centre)
    parms = {"primpath": prim, "focalLength": focal, "horizontalAperture": _APERTURE,
             **dict(zip(("tx", "ty", "tz", "rx", "ry", "rz"), tuple(place) + aim(place, centre, up))),
             # Houdini's near clip would cut into a small or a near subject.
             "clippingRange1": number(max(away - radius, away * .01) / 100.0), "clippingRange2": number((away + radius) * 1000.0)}
    node = _add(chain, end, "camera", name, parms)
    chain.check("prim", "%s is a camera on the stage" % prim, at=node, prim=prim, type="Camera")
    chain.check("parm", "Focal length is %g mm" % focal, path=node, parm="focalLength", value=focal)
    _check_transform(chain, name, parms)
    facts_ = {"camera": prim, "focal_length": focal, "distance": number(round(away, 4)), "tilt": round(tilt(place, centre, up), 1)}
    return chain.finish("place_camera", "Camera %s" % name, dict(given, name=name), still_open), facts_


def prepare_light(facts: SceneFacts, given: Mapping[str, Any], bounds) -> "tuple[BuildPlan, dict] | Refusal":
    """One new light. ``given``: kind, name, side, height, color (rgb), exposure, size, after. ``bounds`` may be None."""
    kind = given["kind"]
    started = _start(facts, given.get("after") or "")
    if isinstance(started, Refusal):
        return started
    chain, end, still_open = started
    node_type, light_type, usd_type, base, exposure = KINDS[kind]
    name = given.get("name")
    if name:
        refusal = chain.taken(name, LIGHTS)
        if refusal:
            return refusal
    name = name or chain.free(base, LIGHTS)
    if given.get("exposure") is not None:
        exposure = given["exposure"]
    color, prim = given.get("color") or COLORS["neutral"], LIGHTS + "/" + name
    parms = {"primpath": prim, INTENSITY: 1.0, EXPOSURE: exposure, **dict(zip(COLOR, map(float, color)))}
    if given.get("picture"):
        parms[PICTURE] = given["picture"]
        if given.get("exposure") is None:               # its own brightness, as it was taken
            parms[EXPOSURE] = exposure = 0.0
    attrs = {"inputs:intensity": 1.0, "inputs:exposure": exposure}
    said: dict = {"light": prim, "type": usd_type or "DomeLight", "exposure": exposure, "color": list(color)}
    if kind != "sky":
        up = _up(facts, still_open)
        centre, radius = (measure(bounds) if bounds else None) or ((0., 0., 0.), 1.)
        turned_, front = _front(facts, centre, up, still_open)
        side, height = given.get("side"), given.get("height") or ("high" if kind == "sun" else "eye")
        round_ = _ROUND[side] if side else _RECTS["key_light"][0]
        if side in ("left", "right"):                   # from the side, and still on the face that the camera sees
            round_ *= .75
        elevation, distance = _LIGHT_UP[height], 3.0 * radius
        place = around(centre, distance, turned_ + round_, elevation, up)
        parms.update({"lighttype": light_type, **dict(zip(("tx", "ty", "tz", "rx", "ry", "rz"), place + aim(place, centre, up)))})
        # Without it a sun's brightness is spread over its tiny disk in the sky, and next to nothing arrives.
        parms[NORMALIZE] = 1 if kind == "sun" else 0
        if kind == "sun":
            attrs["inputs:normalize"] = 1
        elif kind == "area":
            parms.update({WIDTH: number(_SIZE * distance), HEIGHT: number(_SIZE * distance)})
        else:
            parms["xn__inputsradius_mva"] = number(_SIZE * distance / 2.0)
        said.update(comes_from="%s, %g degrees up, as %s sees it" % ((side or "front_left").replace("_", " "), elevation, front))
        if not bounds:
            still_open.append("Nothing on the stage could be measured, so the light isn't fitted to a subject.")
    node = _add(chain, end, node_type, name, parms)
    if usd_type:
        chain.check("prim", "%s is a %s" % (prim, usd_type), at=node, prim=prim, type=usd_type)
        _check_transform(chain, name, parms)
    for attr, value in attrs.items():
        chain.check("prim_attr", "%s %s is %g" % (name, attr[7:], value), at=node, prim=prim, attr=attr, value=value)
    return chain.finish("place_light", "Light %s" % name, dict(given, name=name), still_open), said
