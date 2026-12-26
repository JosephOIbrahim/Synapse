"""The shot as it stands, read from the stage: what a reply can be held against.

``read(stage)`` lists every object with its material and whether the camera sees it,
every light with where it points, and everything shown by a stand-in. It states facts.
Only what is wrong whatever the shot is about counts as a fault (``checks``).

Reads one stage the caller already has: never writes, cooks or loads. In Houdini that
is the main thread, so it stops at ``seconds`` and then says it could not tell, rather
than answer from half a scene.

An object is what an artist would name: the nearest component, else the prim that brings
in a file, else the shape itself. ``pxr`` and NumPy load when a stage is read.

Known limits: whether another object hides one from the camera is not looked at. A shape
without faces of its own (curves, volumes, copies) is judged by its box and answers "may
be", and so is a character moved by a skeleton. A light's aim is its axis, whatever its spread. A plain box modeled as geometry
carries no mark, so it is not known to be a stand-in.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field, replace

from .contract import FAULT, OK, UNSURE, Check
from .framing import _fallback, _lens

logger = logging.getLogger(__name__)

SECONDS = 2.0              # Houdini waits this long at most. 3,000 assets took about that
MAX_FACES = 400_000        # of one shape; more and its box stands in for it
MANY_CLIPS = 20_000        # faces that need cutting one by one, for one question
SAME_SPACE = .25           # how far a proxy's box may be off its asset's, as a part of its size
MOST_BESIDE = 64           # things under one parent; with more it is a group, not one asset

# Material of an object.
BOUND, SOME, BARE, BROKEN = "bound", "some", "bare", "broken"      # "" when it has no shape to ask
# Object against the camera.
IN, PARTLY, OUT, CLIPPED, EMPTY = "in", "partly", "out", "clipped", "empty"      # EMPTY: it has no size
# Stand-ins.
BOX, UNLOADED, PROXY = "box", "unloaded", "proxy"


@dataclass(frozen=True)
class Thing:
    path: str
    parts: int
    material: str
    why: str = ""              # BROKEN: the material path that does not work
    view: str = ""             # "" when there is no camera
    sure: bool = True          # False when only its box was looked at
    cut: str = ""              # CLIPPED: "near" or "far"
    whole: bool = False        # CLIPPED: nothing of it is left in the picture
    depth: tuple = (0.0, 0.0)
    instancer: bool = False    # every shape of it is a point instancer


@dataclass(frozen=True)
class Light:
    path: str
    kind: str
    directed: bool = False     # it has a side it does not light
    aims: str = ""             # the first object its axis meets
    sure: bool = True          # False when the axis only met that object's box
    misses: bool = False       # every object is behind it
    at_camera: bool = False
    in_front: tuple = ()       # objects it stands in front of, in the picture
    untouched: bool = False    # brightness never set
    off: bool = False          # intensity 0


@dataclass(frozen=True)
class Shot:
    things: tuple = ()
    lights: tuple = ()
    stand_ins: tuple = ()      # (path, how)
    camera: str = ""
    cameras: tuple = ()
    lost_camera: str = ""      # the one to look through, which is not a camera here
    near: float = 0.0
    far: float = 0.0
    copied_lights: bool = False    # some light is inside what is copied, and not in ``lights``
    why: str = ""              # could not be read, or not in time
    took_ms: float = 0.0
    copies: int = 0                # shown copies of all instancers
    hidden: tuple = ()             # (path, "hidden" or "off"), the top of each branch left out
    guides: tuple = ()             # shapes set to guide purpose, which are not listed


class _TooLong(Exception):
    pass


def read(stage, camera: str = "", *, frame=None, seconds: float = SECONDS, loaded=None) -> Shot:
    """The shot on ``stage``. Without ``camera``, the render settings' own, or the only
    one there is. ``loaded(path)`` says whether the viewport shows a payload, for a
    viewer that leaves some out. Never raises."""
    start = time.perf_counter()
    if not stage:                  # OpenUSD ends the whole program when asked to walk None
        return Shot(why="there is no scene to read")
    try:
        return _Reader(stage, frame, start + seconds, loaded).shot(camera, start)
    except _TooLong:
        why = "it was not read to the end within %.3g s" % seconds
    except Exception:  # noqa: BLE001 -- "could not tell" is the answer
        logger.warning("the shot could not be read", exc_info=True)
        why = "reading it stopped because of a problem"
    return Shot(why=why, took_ms=_ms(start))


def checks(shot: Shot) -> tuple:
    """What is wrong whatever the shot is about, as ``Check``s. An empty scene, or one
    without a camera or a light, may be work in progress and is UNSURE."""
    if shot.why:
        return (Check("shot", UNSURE, {"why": shot.why}),)
    found = []
    if not shot.things:
        return (Check("objects", UNSURE, {"count": 0}),)
    for thing in shot.things:
        if thing.material in (BARE, BROKEN):
            found.append(Check("material", FAULT, {"object": thing.path, "why": thing.why}))
        elif thing.material == SOME:
            found.append(Check("material", UNSURE, {"object": thing.path}))
        if thing.view == CLIPPED:
            found.append(Check("clipping", FAULT if thing.sure else UNSURE, {"object": thing.path, "cut": thing.cut}))
    if not shot.camera:
        found.append(Check("camera", UNSURE, {"count": len(shot.cameras)}))
    elif not any(_seen(t) for t in shot.things):
        found.append(Check("sees_nothing", FAULT, {"camera": shot.camera}))
    if not shot.lights:
        found.append(Check("lights", UNSURE, {"count": 0}))
    found += [Check("light_misses", FAULT, {"light": light.path}) for light in shot.lights if light.misses]
    found += [Check("stand_in", FAULT, {"object": path, "how": how}) for path, how in shot.stand_ins]
    return tuple(found) or (Check("shot", OK, {}),)


def _seen(thing) -> bool:
    return thing.view in (IN, PARTLY) or thing.view == CLIPPED and not thing.whole


def _ms(start) -> float:
    return 1000 * (time.perf_counter() - start)


# -- reading ----------------------------------------------------------------------

@dataclass
class _Part:
    prim: object
    faces: object = None       # triangles in the world, (n, 3, 3), once asked for
    own: bool = True
    posed: bool = False        # by a skeleton, which is not worked out here


@dataclass
class _Object:
    path: str
    root: object
    parts: list = field(default_factory=list)
    boxed: bool = False        # drawn as a box, so its own faces say nothing
    corners: object = None


class _Reader:
    def __init__(self, stage, frame, deadline, loaded):
        import numpy
        from pxr import Usd, UsdGeom

        self.np, self.stage, self.deadline, self.loaded = numpy, stage, deadline, loaded
        self.when = Usd.TimeCode.EarliestTime() if frame is None else Usd.TimeCode(float(frame))
        self.proxy_boxes = None
        self.boxes = UsdGeom.BBoxCache(
            self.when, [UsdGeom.Tokens.default_, UsdGeom.Tokens.render], useExtentsHint=True)
        self.places = UsdGeom.XformCache(self.when)
        self._owners = {}
        self.copied_lights = False
        self.hidden = []
        self.guides = []
        self.working = {}      # material path -> whether it has a shader

    def leave_out(self, prim) -> bool:
        """For a reader that takes less in: True, and neither ``prim`` nor what is below it is read."""
        return False

    def typed(self, prim) -> bool:
        """A typed prim without a place. True: what is below it is read. A reader may look closer."""
        return prim.IsA("Scope")

    def settled(self, mesh, points, counts, index):
        """For a reader that looks closer: where the surface of ``mesh`` lies."""
        return points

    def tick(self):
        if time.perf_counter() > self.deadline:
            raise _TooLong

    def shot(self, camera, start) -> Shot:
        objects, lights, cameras, stand_ins, render_camera = self.walk()
        render_camera, aspect, policy = render_camera
        from pxr import UsdGeom
        camera = camera or render_camera or (cameras[0] if len(cameras) == 1 else "")
        lens, lost = None, ""
        if camera:
            prim = self.stage.GetPrimAtPath(camera)
            if prim and prim.IsActive() and prim.IsA(UsdGeom.Camera):
                # What is rendered is not the lens's own shape when the picture's is another.
                lens = _lens(prim, self.when, *((aspect, policy) if camera == render_camera else (0.0, "")))
            else:
                camera, lost = "", camera
        # An instancer without a copy that shows holds nothing, as a hidden object does.
        objects = [o for o in objects if o.boxed or any(
            not p.prim.IsA(UsdGeom.PointInstancer) or self.used(p.prim) for p in o.parts)]
        materials = self.materials(objects)
        for thing in objects:
            self.tick()
            thing.corners = self.corners(thing)
        things = tuple(replace(self.thing(o, materials[o.path], lens), instancer=bool(o.parts) and all(
            p.prim.IsA(UsdGeom.PointInstancer) for p in o.parts)) for o in objects)
        copies = sum(self.shown_copies(p.prim) for o in objects for p in o.parts
                     if p.prim.IsA(UsdGeom.PointInstancer))
        return Shot(things, tuple(self.light(p, objects, things, lens) for p in lights), tuple(stand_ins), camera,
                    tuple(cameras), lost, lens.near if lens else 0.0, lens.far if lens else 0.0, self.copied_lights, "", _ms(start),
                    copies, tuple(self.hidden), tuple(self.guides))

    def walk(self):
        """One pass over what is active. Hidden branches are left out whole."""
        from pxr import Usd, UsdGeom, UsdLux, UsdRender, UsdSkel

        tokens = UsdGeom.Tokens
        live = Usd.PrimIsDefined & ~Usd.PrimIsAbstract
        objects, lights, cameras, stand_ins = {}, [], [], []
        proxies, real, settings, skeleton = {}, [], [], None
        walk = iter(Usd.PrimRange.Stage(self.stage, Usd.TraverseInstanceProxies(live)))
        for count, prim in enumerate(walk):
            if not count % 256:
                self.tick()
            if not prim.IsActive():
                self.hidden.append((str(prim.GetPath()), "off"))
                walk.PruneChildren()
                continue
            if prim.IsA(UsdRender.Settings):
                settings.append(prim)
                continue
            if prim.IsA(UsdGeom.Imageable):
                shown = prim.GetAttribute("visibility")
                if shown.HasAuthoredValue() and shown.Get(self.when) == tokens.invisible:
                    cameras += self.cameras_in(prim)       # a hidden camera still works
                    self.hidden.append((str(prim.GetPath()), "hidden"))
                    walk.PruneChildren()
                    continue
            elif prim.GetTypeName():
                if not self.typed(prim):
                    walk.PruneChildren()   # shaders and other things without a place
                continue
            if self.leave_out(prim):
                walk.PruneChildren()
                continue
            if prim.HasAuthoredPayloads() and (not prim.IsLoaded() or self.loaded and not self.loaded(str(prim.GetPath()))):
                stand_ins.append((str(prim.GetPath()), UNLOADED))
                walk.PruneChildren()
                continue
            if prim.IsModel() and self.drawn_as_box(prim):
                path = str(prim.GetPath())
                stand_ins.append((path, BOX))
                objects[path] = _Object(path, prim, [_Part(prim)], True)
                cameras += self.cameras_in(prim)
                walk.PruneChildren()
                continue
            if prim.HasAPI(UsdLux.LightAPI):
                lights.append(prim)
                continue
            if prim.IsA(UsdGeom.Camera):
                cameras.append(str(prim.GetPath()))
                continue
            if prim.IsA(UsdSkel.Root):         # holds shapes, and is none itself
                skeleton = prim.GetPath()
                continue
            if not prim.IsA(UsdGeom.Boundable):
                continue
            if prim.IsA(UsdGeom.PointInstancer):
                walk.PruneChildren()       # its prototypes are asked about with it
            purpose = UsdGeom.Imageable(prim).ComputePurpose()
            if purpose == tokens.guide:
                self.guides.append(str(prim.GetPath()))
                continue
            root = self.owner(prim)
            path = str(root.GetPath())
            if purpose == tokens.proxy:
                top = prim                 # as high as it is still the proxy
                while UsdGeom.Imageable(top.GetParent()) and UsdGeom.Imageable(top.GetParent()).ComputePurpose() == purpose:
                    top = top.GetParent()
                proxies.setdefault(path, top)
                continue
            real.append((prim.GetPath(), purpose == tokens.render))
            objects.setdefault(path, _Object(path, root)).parts.append(
                _Part(prim, posed=skeleton is not None and prim.GetPath().HasPrefix(skeleton)))
        # What renders often stands beside its proxy, under a parent that says nothing of it.
        alone = {path: top for path, top in proxies.items() if path not in objects}
        beside = self.beside(real) if alone else None
        stand_ins += [(path, PROXY) for path, top in alone.items() if not self.has_real(top, *beside)]
        return list(objects.values()), lights, cameras, stand_ins, self.render_camera(settings)

    def beside(self, real) -> tuple:
        """Where the real shapes are: every place above one made only for renders, and
        ``{place: the children that hold a shape}``."""
        renders, holds = set(), {}
        for count, (path, render) in enumerate(real):
            if not count % 256:
                self.tick()
            while path.pathElementCount:
                child, path = path, path.GetParentPath()
                if render and path.pathElementCount:
                    renders.add(path)
                holds.setdefault(path, set()).add(child)
        return renders, holds

    def has_real(self, top, renders, holds) -> bool:
        """True when what a proxy stands for is beside it. A shape for every purpose says
        nothing about that, so it has to fill the same space: the next chair doesn't."""
        from pxr import UsdGeom

        place = top.GetPath().GetParentPath()
        if place in renders:
            return True
        near = holds.get(place, ())
        if not near or len(near) > MOST_BESIDE:
            return False
        self.tick()
        if self.proxy_boxes is None:
            self.proxy_boxes = UsdGeom.BBoxCache(self.when, [UsdGeom.Tokens.proxy], useExtentsHint=True)
        own = self.proxy_boxes.ComputeWorldBound(top).ComputeAlignedRange()
        if own.IsEmpty():
            return False
        slack = SAME_SPACE * own.GetSize().GetLength()
        for path in list(near) + ([place] if place.pathElementCount else []):       # or in several pieces
            box = self.boxes.ComputeWorldBound(self.stage.GetPrimAtPath(path)).ComputeAlignedRange()
            if not box.IsEmpty() and all(abs(a - b) <= slack for a, b in zip(
                    (*box.GetMin(), *box.GetMax()), (*own.GetMin(), *own.GetMax()))):
                return True
        return False

    def cameras_in(self, prim) -> list:
        from pxr import Usd, UsdGeom

        found = []
        for count, p in enumerate(Usd.PrimRange(prim, Usd.TraverseInstanceProxies())):
            if not count % 256:
                self.tick()
            if p.IsA(UsdGeom.Camera):
                found.append(str(p.GetPath()))
        return found

    def render_camera(self, settings) -> tuple:
        """The camera of the render settings the stage names, else of the first that has one,
        with the shape of the picture (0 when none is set) and how the lens is fitted to it."""
        from pxr import UsdRender

        chosen = UsdRender.Settings.GetStageRenderSettings(self.stage)
        for prim in ([chosen.GetPrim()] if chosen else []) + settings:
            found = self.camera_of(prim)
            if found[0]:
                return found
        return "", 0.0, ""

    def camera_of(self, settings) -> tuple:
        """The camera one render settings prim names, "" when none, and the picture as ``render_camera`` gives it."""
        from pxr import UsdRender

        made = UsdRender.Settings(settings)
        products = [self.stage.GetPrimAtPath(p) for p in made.GetProductsRel().GetForwardedTargets()]
        for owner in [UsdRender.Product(p) for p in products if p] + [made]:    # a product has the last word
            named = owner.GetCameraRel().GetForwardedTargets()
            if named:
                # The camera may be on the settings and the size on what they render.
                renders = [owner] if owner is not made else [UsdRender.Product(p) for p in products[:1] if p]
                return (str(named[0]), *self.picture(*renders, made))
        return "", 0.0, ""

    def picture(self, *owners) -> tuple:
        """Width over height, and the fit: from the first of ``owners`` that has its own word."""
        def told(name):
            attrs = [a for a in (o.GetPrim().GetAttribute(name) for o in owners) if a]
            return next((a for a in attrs if a.HasAuthoredValue()), attrs[-1] if attrs else None)
        size, pixel, fit = map(told, ("resolution", "pixelAspectRatio", "aspectRatioConformPolicy"))
        size = size.Get(self.when) if size and size.HasAuthoredValue() else None
        if not size or min(size) <= 0:
            return 0.0, ""
        return size[0] * (pixel.Get(self.when) or 1.0) / size[1], str(fit.Get(self.when))

    def drawn_as_box(self, prim) -> bool:
        from pxr import UsdGeom

        model = UsdGeom.ModelAPI(prim)
        applies = model.GetModelApplyDrawModeAttr().Get() if model.GetModelApplyDrawModeAttr() else None
        if not (applies or prim.IsComponent()):
            return False
        return model.ComputeModelDrawMode() in (UsdGeom.Tokens.bounds, UsdGeom.Tokens.cards, UsdGeom.Tokens.origin)

    def owner(self, prim):
        """The prim an artist would name for this shape."""
        from pxr import Usd

        trail, at, found = [], prim, None
        brings = None
        while at and not at.IsPseudoRoot():
            path = at.GetPath()
            if path in self._owners:
                found = self._owners[path]
                break
            trail.append(path)
            # Its own word, not IsComponent(): that is False when a parent has no kind.
            if Usd.ModelAPI(at).GetKind() == "component":
                found = at
                break
            if brings is None and (at.HasAuthoredReferences() or at.HasAuthoredPayloads()) \
                    and Usd.ModelAPI(at).GetKind() not in ("group", "assembly"):
                brings = at
            at = at.GetParent()
        # A component above wins over the file it came in with.
        if found is None:
            found = brings
        elif brings is not None and Usd.ModelAPI(found).GetKind() != "component":
            found = brings
        for path in trail[1:]:     # what a parent answers holds for its other children
            if found is not None and path.HasPrefix(found.GetPath()):
                self._owners[path] = found
        return found or prim

    # -- materials

    def materials(self, objects) -> dict:
        from pxr import UsdGeom, UsdShade

        api = UsdShade.MaterialBindingAPI
        prims, owner = [], []
        for thing in objects:
            for part in thing.parts:
                many = (self.shapes(part.prim, True) if thing.boxed else self.prototypes(part.prim)
                        if part.prim.IsA(UsdGeom.PointInstancer) else [part.prim])
                prims += many
                owner += [thing.path] * len(many)
        self.tick()
        got = api.ComputeBoundMaterials(prims, UsdShade.Tokens.full)[0] if prims else []
        self.tick()
        answers = {thing.path: [] for thing in objects}
        for prim, path, material in zip(prims, owner, got):
            answers[path].append(self.answer(prim, material))
        out = {}
        for thing in objects:
            have = answers[thing.path]
            broken = next((why for a, why in have if a == BROKEN), "")
            kinds = {a for a, _ in have}
            out[thing.path] = (("", "") if not have else (BROKEN, broken) if broken
                               else (kinds.pop(), "") if len(kinds) == 1 else (SOME, ""))
        return out

    def works(self, material) -> tuple:
        path = str(material.GetPath())
        if path not in self.working:
            self.working[path] = self.shades(material)
        return (BOUND, "") if self.working[path] else (BROKEN, path)

    def answer(self, prim, material) -> tuple:
        from pxr import UsdGeom, UsdShade

        subsets = UsdShade.MaterialBindingAPI(prim).GetMaterialBindSubsets() if prim.IsA("Mesh") else ()
        if subsets:
            parts = [UsdShade.MaterialBindingAPI(p.GetPrim()).ComputeBoundMaterial(UsdShade.Tokens.full)[0] for p in subsets]
            if any(parts):
                if UsdGeom.Subset.GetUnassignedIndices(
                        UsdGeom.Imageable(prim), "face", UsdShade.Tokens.materialBind, self.when):
                    parts.append(material)         # the faces in no subset have the mesh's own
                told = [self.works(m) for m in parts if m]
                broken = next((a for a in told if a[0] == BROKEN), None)
                return broken or ((BOUND, "") if len(told) == len(parts) else (SOME, ""))
        if material:
            return self.works(material)
        at = prim
        while at and not at.IsPseudoRoot():
            for purpose in (UsdShade.Tokens.full, UsdShade.Tokens.allPurpose):
                named = UsdShade.MaterialBindingAPI(at).GetDirectBinding(purpose).GetMaterialPath()
                if named:
                    return BROKEN, str(named)
            at = at.GetParent()
        return BARE, ""

    @staticmethod
    def shades(material) -> bool:
        """Whether anything is wired to what a renderer reads, for any renderer."""
        from pxr import UsdShade

        return any(UsdShade.Utils.GetValueProducingAttributes(output, True) for output in material.GetOutputs()
                   if not output.GetBaseName().endswith("displacement"))

    def used(self, prim) -> list:
        """The prototypes of an instancer that some shown copy uses."""
        from pxr import UsdGeom

        copies = UsdGeom.PointInstancer(prim)
        kinds = copies.GetProtoIndicesAttr().Get(self.when) or ()
        shown = copies.ComputeMaskAtTime(self.when)        # empty when every copy shows
        kinds = {k for i, k in enumerate(kinds) if not shown or shown[i]}
        roots = [self.stage.GetPrimAtPath(path) for path in copies.GetPrototypesRel().GetForwardedTargets()]
        return [root for i, root in enumerate(roots) if root and i in kinds]

    def shown_copies(self, prim) -> int:
        from pxr import UsdGeom

        copies = UsdGeom.PointInstancer(prim)
        kinds = copies.GetProtoIndicesAttr().Get(self.when) or ()
        shown = copies.ComputeMaskAtTime(self.when)        # empty when every copy shows
        return sum(bool(s) for s in shown) if shown else len(kinds)

    def prototypes(self, prim) -> list:
        """The shapes of what is copied."""
        return [p for root in self.used(prim) for p in self.shapes(root)]

    def shapes(self, root, seen=False) -> list:
        """What renders at or below ``root``. ``seen`` says that ``root`` has to show where
        it stands; a prototype is often hidden there, and only what is hidden in it counts."""
        from pxr import Usd, UsdGeom, UsdLux

        tokens, found = UsdGeom.Tokens, []
        if seen and UsdGeom.Imageable(root) and UsdGeom.Imageable(root).ComputeVisibility(self.when) == tokens.invisible:
            return found
        walk = iter(Usd.PrimRange(root, Usd.TraverseInstanceProxies()))
        for p in walk:
            hidden = p.GetAttribute("visibility")
            if p != root and hidden and hidden.Get(self.when) == tokens.invisible:
                walk.PruneChildren()
            elif p.IsA(UsdGeom.PointInstancer):
                walk.PruneChildren()
                found += self.prototypes(p)
            elif not seen and p.HasAPI(UsdLux.LightAPI):
                self.copied_lights = True
            elif p.IsA(UsdGeom.Gprim) and UsdGeom.Imageable(p).ComputePurpose() in ("default", "render"):
                found.append(p)
        return found

    # -- where things are

    def corners(self, thing):
        """The object's box in the world, 8 points, or None when it has no size."""
        box = self.boxes.ComputeWorldBound(thing.root)
        if box.GetRange().IsEmpty():           # such as a skeleton's root nobody gave a size
            from pxr import Gf
            both = Gf.Range3d()
            for part in thing.parts:
                both.UnionWith(self.boxes.ComputeWorldBound(part.prim).ComputeAlignedRange())
            box = Gf.BBox3d(both)
        if box.GetRange().IsEmpty():
            return None
        m = box.GetMatrix()
        return self.np.array([m.Transform(box.GetRange().GetCorner(i)) for i in range(8)], float)

    def thing(self, thing, material, lens) -> Thing:
        answer, why = material
        np = self.np
        if lens is None or thing.corners is None or not np.ptp(thing.corners, axis=0).any():
            return Thing(thing.path, len(thing.parts), answer, why, EMPTY if lens else "", False)
        eye = self.to_camera(thing.corners, lens)
        depth = (float(eye[:, 2].min()), float(eye[:, 2].max()))
        posed = any(p.posed for p in thing.parts)
        def told(view, sure=True, **more):  # noqa: E306
            return Thing(thing.path, len(thing.parts), answer, why, view, sure and not posed, depth=depth, **more)

        sides = self.sides(eye, lens)
        if (sides < 0).all(axis=0).any() or depth[1] <= 0:
            return told(OUT)
        inside = bool((sides >= 0).all())
        if inside and depth[0] >= lens.near and depth[1] <= lens.far:
            return told(IN)
        # The box can't settle it. Ask the faces.
        self.tick()
        faces, own = self.faces(thing)
        eye = self.to_camera(faces.reshape(-1, 3), lens).reshape(-1, 3, 3)
        shown = self.touches(eye, lens, lens.near, lens.far)
        near = self.touches(eye, lens, 0.0, lens.near)
        far = self.touches(eye, lens, lens.far, np.inf)
        if near or far:
            return told(CLIPPED, sure=own, cut="near" if near else "far", whole=not shown)
        if not shown:
            return told(OUT, sure=own)
        # The box can stick out of the frame where the shape doesn't.
        inside = inside or own and bool((self.sides(eye, lens) >= 0).all())
        return told(IN if inside else PARTLY, sure=own)

    def to_camera(self, points, lens):
        """x, y and the depth in front of the camera."""
        m = self.np.array(lens.world).reshape(4, 4)
        out = points @ m[:3, :3] + m[3, :3]
        out[:, 2] *= -1
        return out

    def sides(self, eye, lens):
        """How far inside each side of the frame, (n, 4); negative is past it."""
        x, y, d = eye[..., 0], eye[..., 1], eye[..., 2]
        d = self.np.ones_like(d) if lens.flat else d
        return self.np.stack([x - lens.left * d, lens.right * d - x, lens.top * d - y, y - lens.bottom * d], axis=-1)

    def touches(self, tris, lens, near, far, behind=None) -> bool:
        """Whether any triangle has a part in the frame between two depths, and inside
        the outline ``behind`` when there is one. Exact."""
        np = self.np
        if not len(tris) or near >= far:
            return False
        d = tris[..., 2]
        walls = [self.sides(tris, lens), (d - near)[..., None]]
        if np.isfinite(far):
            walls.append((far - d)[..., None])
        if behind is not None:
            x, y = tris[..., 0], tris[..., 1]
            walls.append(np.stack([a * x + b * y + c * (1.0 if lens.flat else d) for a, b, c in behind], axis=-1))
        walls = np.concatenate(walls, axis=-1)          # (n, 3, planes)
        if (walls > 0).all(axis=2).any():
            return True
        maybe = np.flatnonzero(~(walls <= 0).all(axis=1).any(axis=1))
        for n, i in enumerate(maybe[:MANY_CLIPS]):
            if not n % 512:
                self.tick()
            corners = [list(row) for row in walls[i]]    # clipping only needs the distances
            for plane in range(walls.shape[2]):
                kept = []
                for a, b in zip(corners, corners[1:] + corners[:1]):
                    if a[plane] >= 0:
                        kept.append(a)
                    if (a[plane] > 0) != (b[plane] > 0) and a[plane] != b[plane]:
                        t = a[plane] / (a[plane] - b[plane])
                        if 0 < t < 1:
                            kept.append([p + t * (q - p) for p, q in zip(a, b)])
                corners = kept
                if len(corners) < 3:
                    break
            if len(corners) >= 3:
                return True
        return False

    def faces(self, thing) -> tuple:
        """``(triangles in the world, True when they are its own)``."""
        np = self.np
        if thing.boxed:
            return thing.corners[_box_faces(np)], False
        for part in thing.parts:
            if part.faces is None:
                self.tick()
                part.faces, part.own = self.triangles(part.prim)
        some = [p.faces for p in thing.parts if len(p.faces)]
        return (np.concatenate(some) if some else np.zeros((0, 3, 3))), all(p.own for p in thing.parts)

    def triangles(self, prim) -> tuple:
        from pxr import UsdGeom

        np, own = self.np, True
        local = None
        if prim.IsA(UsdGeom.Mesh):
            mesh = UsdGeom.Mesh(prim)
            points = mesh.GetPointsAttr().Get(self.when)
            counts = mesh.GetFaceVertexCountsAttr().Get(self.when)
            index = mesh.GetFaceVertexIndicesAttr().Get(self.when)
            if points and counts and index and len(counts) <= MAX_FACES:
                points, counts, index = np.array(points, float), np.array(counts), np.array(index)
                points = self.settled(mesh, points, counts, index)
                first = np.repeat(np.cumsum(counts) - counts, np.maximum(counts - 2, 0))
                many = np.maximum(counts - 2, 0)
                step = np.arange(many.sum()) - np.repeat(np.cumsum(many) - many, many)
                local = points[index[np.stack([first, first + step + 1, first + step + 2], axis=1)]]
        elif prim.IsA(UsdGeom.Sphere):
            local = _round(np) * UsdGeom.Sphere(prim).GetRadiusAttr().Get(self.when)
        if local is None:
            box = self.boxes.ComputeUntransformedBound(prim)
            if box.GetRange().IsEmpty():
                return np.zeros((0, 3, 3)), False
            corners = np.array([box.GetMatrix().Transform(box.GetRange().GetCorner(i)) for i in range(8)], float)
            local, own = corners[_box_faces(np)], bool(prim.IsA(UsdGeom.Cube))
        m = np.array(self.places.GetLocalToWorldTransform(prim), float)
        return local @ m[:3, :3] + m[3, :3], own

    # -- lights

    def light(self, prim, objects, things, lens) -> Light:
        from pxr import UsdLux

        self.tick()
        np = self.np
        api = UsdLux.LightAPI(prim)
        at = [a for a in (prim.GetAttribute("inputs:intensity") or api.GetIntensityAttr(), api.GetExposureAttr()) if a]
        path, kind = str(prim.GetPath()), str(prim.GetTypeName())
        untouched = all(_fallback(prim, a, self.when) for a in at)
        off = bool(at) and at[0].Get(self.when) == 0
        if prim.IsA(UsdLux.DomeLight) or kind.startswith("DomeLight") or prim.IsA(UsdLux.DistantLight):
            return Light(path, kind, untouched=untouched, off=off)
        cone = prim.GetAttribute("inputs:shaping:cone:angle")
        spot = bool(cone and cone.HasAuthoredValue() and cone.Get(self.when) < 90)
        directed = prim.IsA(UsdLux.RectLight) or prim.IsA(UsdLux.DiskLight) or spot
        m = np.array(self.places.GetLocalToWorldTransform(prim), float)
        origin = m[3, :3]
        axis = -m[2, :3] / (np.linalg.norm(m[2, :3]) or 1.0)
        boxed = [(o, o.corners) for o in objects if o.corners is not None]
        misses, aims, sure, at_camera = False, "", True, False
        if directed and boxed:
            misses = all(((c - origin) @ axis).max() <= 0 for _, c in boxed)
            aims, sure = ("", True) if misses else self.first_hit(origin, axis, boxed)
            if lens is not None:
                eye = np.linalg.inv(np.array(lens.world).reshape(4, 4))[3, :3] - origin
                at_camera = float(eye @ axis) > .9 * float(np.linalg.norm(eye))
        front = self.in_front(prim, m, boxed, things, lens) if lens is not None else ()
        return Light(path, kind, directed, aims, sure, misses, at_camera, front, untouched, off)

    def first_hit(self, origin, axis, boxed) -> tuple:
        """The first object on the line, and whether its own shape was met, not its box."""
        np = self.np
        best, name, sure = np.inf, "", True
        sides = np.stack([corners for _, corners in boxed])[:, _box_faces(np)]        # (objects, 12, 3, 3)
        meets = np.isfinite(_ray(np, origin, axis, sides.reshape(-1, 3, 3))).reshape(-1, 12).any(axis=1)
        for i in np.flatnonzero(meets):
            self.tick()
            thing = boxed[i][0]
            faces, own = self.faces(thing)
            hit = _ray(np, origin, axis, faces).min(initial=np.inf)
            if hit < best:
                best, name, sure = hit, thing.path, own and not any(p.posed for p in thing.parts)
        return name, sure

    def in_front(self, prim, m, boxed, things, lens) -> tuple:
        """The objects the light's own shape stands before, as the camera sees them."""
        np = self.np
        def size(name, rest):  # noqa: E306
            attr = prim.GetAttribute("inputs:" + name)
            value = attr.Get(self.when) if attr else None
            return rest if value is None else float(value)

        turn = np.linspace(0, 2 * np.pi, 24, endpoint=False)
        ring = np.stack([np.cos(turn), np.sin(turn), 0 * turn], axis=1)
        if prim.GetAttribute("inputs:width"):
            shape = np.array([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)]) * (size("width", 1) / 2, size("height", 1) / 2, 0)
        elif prim.GetAttribute("inputs:length"):
            tube = ring[:, [2, 0, 1]] * size("radius", .5)
            shape = np.concatenate([tube + (end * size("length", 1) / 2, 0, 0) for end in (-1, 1)])
        elif "Disk" in str(prim.GetTypeName()):
            shape = ring * size("radius", .5)
        else:
            shape = _round(np).reshape(-1, 3) * size("radius", .5)
        eye = self.to_camera(shape @ m[:3, :3] + m[3, :3], lens)
        if eye[:, 2].min() < lens.near or self.in_frame(eye, lens) is None:
            return ()
        outline = _outline(eye[:, :2] if lens.flat else eye[:, :2] / eye[:, 2:])
        if len(outline) < 3:
            return ()                  # seen from the side
        found = []
        by_path = {t.path: t for t in things}
        for thing, box in boxed:
            if not _seen(by_path[thing.path]) or self.to_camera(box, lens)[:, 2].max() <= eye[:, 2].max():
                continue
            self.tick()
            faces, own = self.faces(thing)
            if own and self.touches(self.to_camera(faces.reshape(-1, 3), lens).reshape(-1, 3, 3), lens,
                                    float(eye[:, 2].max()), lens.far, outline):
                found.append(thing.path)
        return tuple(found)

    def in_frame(self, eye, lens):
        """Its rectangle in the picture, cut to the frame, or None."""
        np = self.np
        ahead = eye[eye[:, 2] > 1e-9]
        if len(ahead) < len(eye):
            return None
        d = np.ones(len(eye)) if lens.flat else eye[:, 2]
        x = (eye[:, 0] / d - lens.left) / (lens.right - lens.left)
        y = (eye[:, 1] / d - lens.bottom) / (lens.top - lens.bottom)
        box = max(0, x.min()), max(0, y.min()), min(1, x.max()), min(1, y.max())
        return box if box[0] < box[2] and box[1] < box[3] else None


def _outline(points) -> list:
    """The convex outline of 2D points as (a, b, c) for each side: a*x + b*y + c is above 0 inside."""
    rows = sorted(set(map(tuple, points.round(9).tolist())))
    def half(rows):  # noqa: E306
        kept = []
        for p in rows:
            while len(kept) > 1 and ((kept[-1][0] - kept[-2][0]) * (p[1] - kept[-2][1])
                                     - (kept[-1][1] - kept[-2][1]) * (p[0] - kept[-2][0])) <= 1e-12:
                kept.pop()
            kept.append(p)
        return kept[:-1]
    ring = half(rows) + half(rows[::-1])
    return [(p[1] - q[1], q[0] - p[0], p[0] * q[1] - p[1] * q[0]) for p, q in zip(ring, ring[1:] + ring[:1])]


def _box_faces(np):
    """Triangles over corners numbered as Gf.Range3d.GetCorner does: x, then y, then z."""
    return np.array([(0, 1, 3), (0, 3, 2), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4),
                     (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 3, 7), (1, 7, 5)])


def _round(np, across=24, up=12):
    """A sphere of radius 1 in flat faces, so never larger than the real one."""
    a = np.linspace(0, 2 * np.pi, across + 1)
    b = np.linspace(0, np.pi, up + 1)
    grid = np.stack([np.sin(b)[:, None] * np.cos(a), np.sin(b)[:, None] * np.sin(a),
                     np.repeat(np.cos(b)[:, None], across + 1, axis=1)], axis=-1)
    p, q, r, s = grid[:-1, :-1], grid[1:, :-1], grid[1:, 1:], grid[:-1, 1:]
    return np.concatenate([np.stack([p, q, r], axis=2).reshape(-1, 3, 3), np.stack([p, r, s], axis=2).reshape(-1, 3, 3)])


def _ray(np, origin, axis, tris):
    """The distance along the ray to each triangle, infinity where it misses."""
    a, e1, e2 = tris[:, 0], tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
    p = np.cross(axis, e2)
    det = (e1 * p).sum(axis=1)
    ok = np.abs(det) > 1e-30
    det = np.where(ok, det, 1.0)
    s = origin - a
    u = (s * p).sum(axis=1) / det
    q = np.cross(s, e1)
    v = (q @ axis) / det
    t = (e2 * q).sum(axis=1) / det
    hit = ok & (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9) & (t > 1e-9)
    return np.where(hit, t, np.inf)
