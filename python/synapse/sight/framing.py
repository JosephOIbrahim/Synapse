"""What the camera can see, asked of the scene instead of the picture.

A camera can be aimed perfectly and still show nothing: its near clipping can cut the
subject away. Pixels only show that something is missing. The stage says what and why.

``see``   the checks for one camera on one stage. Reads, never writes or cooks.
``place`` where a set of points lies for one lens. Plain arithmetic, no pxr.

``pxr`` is imported when a stage is read, so the module loads anywhere. In Houdini it
runs on the main thread, on a stage the caller already has.

Known limits: it does not know whether something else stands in front of the subject.
A shape without points of its own (a sphere, a crowd of copies) is judged by its box,
which is larger, so a small overlap of the frame is "may be". Depth of field, lens
shaders, and a renderer that ignores clipping are not considered.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass

from .contract import FAULT, OK, UNSURE, Check

logger = logging.getLogger(__name__)

CHECKS = ("camera", "in_view", "clipping", "lights", "materials")

MAX_OBJECTS = 2000         # more and the stage is not read, never half read
MAX_POINTS = 4000          # of one mesh; taken evenly over it
EDGE = 0.002               # of the frame: touching the edge is not cut off
LOOSE = 0.15               # a box may stick out this far when the shape in it does not

# Where something is, in the order it is asked.
BEHIND, OUTSIDE, TOO_NEAR, TOO_FAR = "behind", "outside", "too_near", "too_far"
CUT_NEAR, CUT_FAR, CUT_EDGE, INSIDE = "cut_near", "cut_far", "cut_edge", "inside"
UNSEEN = (BEHIND, OUTSIDE, TOO_NEAR, TOO_FAR)


@dataclass(frozen=True)
class Lens:
    """A camera as it is at one frame. ``world`` is world to camera, 16 numbers in rows,
    points as rows; the camera looks down its own -Z. The window is at depth 1, or at
    every depth when ``flat`` (orthographic)."""

    world: tuple
    left: float
    right: float
    bottom: float
    top: float
    near: float
    far: float
    flat: bool = False


@dataclass(frozen=True)
class Place:
    where: str
    nearest: float             # depth in front of the camera; negative is behind it
    farthest: float
    box: tuple | None          # in the picture: (x0, y0, x1, y1), y from the top; None when unknown
    sides: tuple = ()          # of the frame it crosses or lies past
    over: float = 0.0          # how far past, in frames


def place(points, lens: Lens) -> Place:
    """Where ``points`` (world space, at least one) lie for ``lens``."""
    m = lens.world
    seen = []
    for x, y, z in points:
        cx, cy, cz = (x * m[c] + y * m[4 + c] + z * m[8 + c] + m[12 + c] for c in range(3))
        seen.append((cx, cy, -cz))
    depths = [p[2] for p in seen]
    nearest, farthest = min(depths), max(depths)
    if farthest <= 0:
        return Place(BEHIND, nearest, farthest, None)

    wide, high = lens.right - lens.left, lens.top - lens.bottom

    def past(point):
        """How far past each side, in frames at that depth. Holds behind the camera too."""
        x, y, d = point
        d = 1.0 if lens.flat else d
        return ((lens.left * d - x) / wide, (x - lens.right * d) / wide,
                (y - lens.top * d) / high, (lens.bottom * d - y) / high)

    names = ("left", "right", "top", "bottom")
    pasts = [past(p) for p in seen]
    out = tuple(n for i, n in enumerate(names) if all(p[i] > 0 for p in pasts))

    box = None
    if nearest > 1e-9:
        scale = [1.0 if lens.flat else p[2] for p in seen]
        xs = [(p[0] / d - lens.left) / wide for p, d in zip(seen, scale)]
        ys = [(lens.top - p[1] / d) / high for p, d in zip(seen, scale)]
        box = (min(xs), min(ys), max(xs), max(ys))
        over = {"left": -box[0], "right": box[2] - 1, "top": -box[1], "bottom": box[3] - 1}
        crossed = tuple(n for n in names if over[n] > EDGE)
        most = max(0.0, *over.values())
        if len(crossed) > 1 and not out and _passes_by(list(zip(xs, ys))):
            out = crossed
    else:       # part of it is beside or behind the lens, where a picture position means nothing
        crossed = tuple(n for i, n in enumerate(names) if any(p[i] > 0 for p in pasts))
        most = math.inf if crossed else 0.0

    def at(where, sides=()):
        return Place(where, nearest, farthest, box, sides, most)

    if out:
        return at(OUTSIDE, out)
    if farthest <= lens.near:
        return at(TOO_NEAR)
    if nearest >= lens.far:
        return at(TOO_FAR)
    if nearest < lens.near:
        return at(CUT_NEAR)
    if farthest > lens.far:
        return at(CUT_FAR)
    return at(CUT_EDGE, crossed) if crossed else at(INSIDE)


def _passes_by(points) -> bool:
    """Whether the outline of ``points`` misses the frame though its box does not: it
    lies past a corner. Then one side of the outline has the whole frame beyond it."""
    points = sorted(set(points))
    if len(points) < 3:
        return False
    outline = []
    for row in (points, points[::-1]):
        chain = []
        for p in row:
            while len(chain) > 1 and _turn(chain[-2], chain[-1], p) <= 0:
                chain.pop()
            chain.append(p)
        outline += chain[:-1]
    frame = ((0, 0), (1, 0), (0, 1), (1, 1))
    return any(all(_turn(a, b, c) < 0 for c in frame) for a, b in zip(outline, outline[1:] + outline[:1]))


def _turn(a, b, c) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


# -- reading a stage --------------------------------------------------------------

def see(stage, camera: str, *, frame=None, subject: str = "", aspect: float = 0.0,
        policy: str = "expandAperture") -> tuple:
    """The checks for ``camera``. ``subject`` is the prim the shot is about, "" when
    nobody said. ``aspect`` is the picture's width over height, 0 for the camera's own;
    ``policy`` is the render settings' aspectRatioConformPolicy. Never raises."""
    try:
        return _see(stage, camera, frame, subject, aspect, policy)
    except Exception:  # noqa: BLE001 -- "could not tell" is the answer
        logger.warning("the scene could not be checked against its camera", exc_info=True)
        return (Check("camera", UNSURE, {"camera": camera, "why": "the scene could not be read"}),)


def subject_box(checks) -> tuple | None:
    """Where the picture check should look for the subject, or None. Only for a subject
    the camera can see: with anything else its picture position means nothing."""
    for check in checks:
        box = check.facts.get("box") if check.name == "in_view" else None
        if box and check.answer != FAULT:
            return tuple(min(1.0, max(0.0, v)) for v in box)
    return None


def _see(stage, camera, frame, subject, aspect, policy) -> tuple:
    from pxr import Usd, UsdGeom

    when = Usd.TimeCode.Default() if frame is None else Usd.TimeCode(float(frame))
    prim = stage.GetPrimAtPath(camera) if camera else None
    if not prim or not prim.IsActive() or not prim.IsA(UsdGeom.Camera):
        return (Check("camera", FAULT, {"camera": camera}),)
    lens = _lens(prim, when, aspect, policy)
    objects, lights = _objects(stage, when)
    if objects is None:
        return (Check("in_view", UNSURE, {"camera": camera, "why": "the scene has too many objects to check"}),)

    boxes = UsdGeom.BBoxCache(when, [UsdGeom.Tokens.default_, UsdGeom.Tokens.render], useExtentsHint=True)
    checks = []
    if subject:
        checks.append(_subject(stage, subject, objects, boxes, when, lens, camera))
    else:
        checks += _everything(objects, boxes, when, lens, camera)
    return (*checks, _lights(lights, when), _materials(objects))


def _lens(prim, when, aspect, policy) -> Lens:
    from pxr import UsdGeom

    cam = UsdGeom.Camera(prim)
    flat = cam.GetProjectionAttr().Get(when) == UsdGeom.Tokens.orthographic
    focal = cam.GetFocalLengthAttr().Get(when)
    wide, high = cam.GetHorizontalApertureAttr().Get(when), cam.GetVerticalApertureAttr().Get(when)
    if not wide > 0 or not high > 0 or not (flat or focal > 0):
        raise ValueError("the camera's lens has no size")
    if aspect > 0:
        wide, high = _conform(wide, high, aspect, policy)
    # Lens numbers are in tenths of a scene unit; as angles the unit cancels out.
    size = 0.1 if flat else 1.0 / focal
    dx, dy = cam.GetHorizontalApertureOffsetAttr().Get(when), cam.GetVerticalApertureOffsetAttr().Get(when)
    near, far = cam.GetClippingRangeAttr().Get(when)
    place_ = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(when)
    # As a renderer does it: a scaled camera does not zoom.
    place_ = place_.GetOrthonormalized()
    return Lens(tuple(v for row in place_.GetInverse() for v in row),
                (dx - wide / 2) * size, (dx + wide / 2) * size, (dy - high / 2) * size, (dy + high / 2) * size,
                near, far, flat)


def _conform(wide, high, aspect, policy) -> tuple:
    if policy == "adjustApertureWidth" or (policy == "expandAperture") == (aspect > wide / high) \
            and policy in ("expandAperture", "cropAperture"):
        return high * aspect, high
    if policy in ("expandAperture", "cropAperture", "adjustApertureHeight"):
        return wide, wide / aspect
    return wide, high          # adjustPixelAspectRatio squeezes the picture and leaves the lens


def _objects(stage, when) -> tuple:
    """``(visible shapes, visible lights)``; ``(None, None)`` when there are too many."""
    from pxr import UsdGeom, UsdLux

    objects, lights = [], []
    walk = iter(stage.Traverse(_instances()))
    for prim in walk:
        if not prim.IsA(UsdGeom.Imageable):
            continue
        shape, light = prim.IsA(UsdGeom.Boundable), prim.HasAPI(UsdLux.LightAPI)
        if not shape and not light:
            continue
        image = UsdGeom.Imageable(prim)
        if image.ComputeVisibility(when) == UsdGeom.Tokens.invisible \
                or image.ComputePurpose() not in (UsdGeom.Tokens.default_, UsdGeom.Tokens.render):
            continue
        (lights if light else objects).append(prim)
        if prim.IsA(UsdGeom.PointInstancer):
            walk.PruneChildren()       # what it copies is not in the picture itself
        if len(objects) + len(lights) > MAX_OBJECTS:
            return None, None
    return objects, lights


def _instances():
    from pxr import Usd
    return Usd.TraverseInstanceProxies()


def _points(prims, boxes, when) -> tuple:
    """``(points in the world, True when they are the shape's own)``."""
    from pxr import UsdGeom

    points, own = [], True
    for prim in prims:
        mesh = UsdGeom.Mesh(prim) if prim.IsA(UsdGeom.Mesh) else None
        local = mesh.GetPointsAttr().Get(when) if mesh else None
        if local:
            move = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(when)
            step = max(1, math.ceil(len(local) / MAX_POINTS))
            own = own and step == 1
            points += [move.Transform(_double(p)) for p in local[::step]]
            if step == 1:
                continue
        bound = boxes.ComputeWorldBound(prim)
        if bound.GetRange().IsEmpty():
            continue
        own = False
        points += [bound.GetMatrix().Transform(bound.GetRange().GetCorner(i)) for i in range(8)]
    return points, own


def _double(p):
    from pxr import Gf
    return Gf.Vec3d(p[0], p[1], p[2])


def _facts(got: Place, name, camera, lens) -> dict:
    facts = {"object": name, "camera": camera, "where": got.where, "nearest": got.nearest,
             "farthest": got.farthest, "near": lens.near, "far": lens.far, "sides": got.sides}
    if got.box is not None:
        facts["box"] = got.box
    return facts


def _subject(stage, subject, objects, boxes, when, lens, camera) -> Check:
    root = stage.GetPrimAtPath(subject)
    if not root:
        return Check("in_view", UNSURE, {"object": subject, "camera": camera, "why": "it is not in the scene"})
    path = root.GetPath()
    mine = [p for p in objects if p.GetPath().HasPrefix(path)]
    points, own = _points(mine, boxes, when)
    if not points:
        return Check("in_view", FAULT, {"object": subject, "camera": camera, "where": "nothing"})
    got = place(points, lens)
    if got.where in UNSEEN:
        # A box can reach into view when the shape does not, never the other way round.
        answer = FAULT
    elif got.where == INSIDE:
        answer = OK
    elif got.where == CUT_EDGE:
        answer = UNSURE if not own and got.over < LOOSE else FAULT
    else:
        answer = FAULT if own else UNSURE
    return Check("clipping" if got.where in (TOO_NEAR, TOO_FAR, CUT_NEAR, CUT_FAR) else "in_view",
                 answer, _facts(got, subject, camera, lens))


def _everything(objects, boxes, when, lens, camera) -> list:
    """With no subject named: only what is wrong whatever the shot is about. Something
    out of frame or cut by its edge is normal; something in frame that clipping removes
    is not, and neither is a camera that sees nothing."""
    placed = []
    for prim in objects:
        points, _ = _points([prim], boxes, when)
        if points:
            placed.append((str(prim.GetPath()), place(points, lens)))
    if not placed:
        return [Check("in_view", FAULT, {"camera": camera, "count": 0})]
    checks = []
    visible = [name for name, got in placed if got.where not in UNSEEN]
    checks.append(Check("in_view", OK if visible else FAULT,
                        {"camera": camera, "count": len(placed), "visible": len(visible)}))
    lost = [(name, got) for name, got in placed if got.where in (TOO_NEAR, TOO_FAR)]
    if lost:
        name, got = min(lost, key=lambda item: (item[1].where != TOO_NEAR, item[1].nearest))
        checks.append(Check("clipping", FAULT, {**_facts(got, name, camera, lens), "more": len(lost) - 1}))
    return checks


def _lights(lights, when) -> Check:
    from pxr import UsdLux

    if not lights:
        return Check("lights", UNSURE, {"count": 0})
    untouched = 0
    for prim in lights:
        api = UsdLux.LightAPI(prim)
        at = [a for a in (prim.GetAttribute("inputs:intensity") or api.GetIntensityAttr(), api.GetExposureAttr()) if a]
        untouched += all(_fallback(prim, a, when) for a in at)
    return Check("lights", UNSURE if untouched == len(lights) else OK, {"count": len(lights), "default": untouched})


def _fallback(prim, attr, when) -> bool:
    if attr.GetConnections():
        return False
    rest = prim.GetPrimDefinition().GetAttributeFallbackValue(attr.GetName())
    if rest is None:
        rest = 0.0
    # A Houdini light writes 1 for its intensity, also where USD's own default differs.
    start = (rest, 1.0) if attr.GetName().endswith("intensity") else (rest,)
    return any(abs(attr.Get(when) - value) < 1e-6 for value in start)


def _materials(objects) -> Check:
    from pxr import UsdShade

    bare = [str(p.GetPath()) for p in objects if not UsdShade.MaterialBindingAPI(p).ComputeBoundMaterial()[0]]
    if not objects or not bare:
        return Check("materials", OK, {"count": len(objects), "bare": 0})
    return Check("materials", FAULT if len(bare) == len(objects) else UNSURE,
                 {"count": len(objects), "bare": len(bare), "object": bare[0]})
