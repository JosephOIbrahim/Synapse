"""What is wrong with a shot before it renders, read from the stage the render node gets.

The stage is the caller's own copy with every payload loaded (``source.stage``). The reading is that of
``sight.shot``, with other rules about what to do with it: no time limit, a stopped read keeps what it read, and
whatever was judged by a box, or not at all, never stands under "will bite".

Not looked at: whether another object hides one, and what a renderer adds while it renders (displacement).
"""
from __future__ import annotations

import gc
import math
import time
from typing import Any, Callable, List, Optional, Tuple

from ..sight import shot as sight
from ..sight.framing import _lens
from .files import Files
from .report import (BARE, BOX, BROKEN, CLIPPED, FILE, LIGHT_MISSES, LINKED_TO_NOTHING, NO_CAMERA, NO_LIGHT,
                     NO_OBJECTS, NOT_CHECKED, PART, PROXY, SEES_NOTHING, STANDS_IN, UNSURE, WILL_BITE, Line, Report)

ASK_EVERY = .1                          # seconds between two looks at whether Esc was pressed
AT_ONCE = 32                            # objects whose materials are asked for in one go
LOOK_AGAIN = 2000                       # objects whose own points are held against a box that may be out of date
NOT_REACHED = "the read was stopped before it"


class _Stopped(Exception):
    pass


class _Broken(ValueError):
    pass


# What a shape that was put together wrongly raises somewhere in its arrays.
_BAD_SHAPE = (ArithmeticError, IndexError, RuntimeError, TypeError, ValueError)    # RuntimeError: pxr's own


def read(stage: Any, *, frame: float, camera: str = "", settings: str = "",
         stopped: Optional[Callable[[], bool]] = None, there: Optional[Callable] = None,
         find: Optional[Callable] = None) -> Report:
    """``camera`` and ``settings``: what the render node says over the stage. ``there``, ``find``: see ``files.Files``."""
    # Python's clean-up walks every prim held here again and again: up to 0.8 s at a time on 200,000 shapes.
    cleaning = gc.isenabled()
    gc.disable()
    try:
        return _Shot(stage, frame, settings, stopped, there, find).report(camera)
    finally:
        if cleaning:
            gc.enable()


class _Shot(sight._Reader):
    def __init__(self, stage, frame, settings, stopped, there, find):
        super().__init__(stage, frame, math.inf, None)
        self.named_settings, self.stopped, self._asked = settings, stopped, 0.0
        self.files = Files(stage, self.when, there, self.tick, find)
        self.lines: List[Line] = []
        self.unread = {}                # path -> why
        self.checked = set()            # meshes whose numbers fit together
        self.faceless = False           # something in the shot has no place we know
        self.vague_camera = False
        self.scaled_camera = False
        self.unknown = []               # prims of a type this USD doesn't know, and procedurals without a place
        self.seen_through = set()       # cameras: named when unread, but no object
        self.smooth = False
        self.meshes_light = False
        self.everything, self.volumes = [], []
        self._bound_above = {}

    def tick(self):
        now = time.perf_counter()
        if self.stopped is not None and now - self._asked > ASK_EVERY:
            self._asked = now
            if self.stopped():
                raise _Stopped

    def line(self, group, kind, path, target="", **more):
        self.lines.append(Line(group, kind, path, target, **more))

    # -- the whole read -------------------------------------------------------------------

    def report(self, camera) -> Report:
        done, total, stopped, left = set(), 0, False, []
        steps, no_aim, lens_path = ["where the lights point", "missing files"], [], ""
        try:
            objects, lights, cameras, stand_ins, picture = self.walk()
            objects = [o for o in objects if self.safely(o, self.is_object, True)]
            total = len(objects) + len(set(self.unknown) - {o.path for o in objects})
            left, self.everything = objects, objects
            for path, how in stand_ins:
                if how == sight.UNLOADED:
                    self.leave(path, "its file could not be loaded")
                else:
                    self.line(STANDS_IN, BOX if how == sight.BOX else PROXY, path)
            lens_path, lens = self.lens(camera, cameras, picture)
            things = []
            for start in range(0, len(objects), AT_ONCE):
                some = objects[start:start + AT_ONCE]
                shown = [thing for thing in some if self.safely(thing, self.has_size, False)]
                materials = self.materials([thing for thing in shown if not thing.boxed])
                for thing in some:
                    self.tick()
                    seen = self.safely(thing, lambda o: self.look(o, materials.get(o.path, ("", "")), lens), None) \
                        if thing in shown else None
                    left = objects[len(things) + 1:]
                    things.append(seen)
                    done |= {thing.path} if seen is not None else set()
                    total -= seen is None and thing.path not in self.unread
            self.missing_references()
            self.whole_shot(objects, things, lens, lens_path)
            no_aim = self.lights(objects, lights)
            steps.pop(0)
            self.missing_files(lights)
            steps.pop(0)
        except _Stopped:
            stopped = True
        partly, beside = self.not_whole(done)
        rank = (WILL_BITE, UNSURE, STANDS_IN).index
        return Report(lines=tuple(sorted(dict.fromkeys(self.lines), key=lambda x: rank(x.group))), frame=self.when.GetValue(),
                      camera=lens_path, read=len(done - partly), total=total + len(beside), finished=not stopped,
                      unread=(*self.unread.items(), *((p, NOT_REACHED) for p in self.gaps(left if stopped else []))),
                      not_checked=(*NOT_CHECKED, *steps), no_aim=tuple(no_aim), stopped=stopped)

    def not_whole(self, done):
        """The objects in ``done`` that hold something unread, and what is unread outside of every object."""
        partly, beside, objects = set(), set(), {o.path for o in self.everything} | set(self.unknown)
        for path in self.unread:
            above = path
            while above and above not in objects:
                above = above.rpartition("/")[0]
            if above:
                partly.add(above)
            elif path not in self.seen_through:
                beside.add(path)
        return partly & done, beside

    def gaps(self, left) -> List[str]:
        """The highest prims that hold only objects nobody read: "/set/trees", not each of its trees."""
        left = {str(o.root.GetPath()): o.root.GetPath() for o in left}
        read_ = set()
        for path in (o.root.GetPath() for o in self.everything):
            if str(path) not in left:
                while path.pathElementCount:
                    read_.add(path)
                    path = path.GetParentPath()
        tops = {}
        for path in left.values():
            while path.GetParentPath().pathElementCount and path.GetParentPath() not in read_:
                path = path.GetParentPath()
            tops[str(path)] = None
        return list(tops)

    def leave(self, path, why, placed=False):
        said = self.unread.setdefault(str(path), why)
        if not path and why not in said:            # the shot itself, for each layer that doesn't open
            self.unread[path] = "%s; %s" % (said, why)
        self.faceless = self.faceless or not placed

    # -- what there is ---------------------------------------------------------------------

    def typed(self, prim) -> bool:
        """A type nobody knows was not read, and neither was a procedural. What is under one still is."""
        procedural = _procedural(prim)
        if not procedural and not prim.GetPrimTypeInfo().GetSchemaType().isUnknown:
            return super().typed(prim)
        if not _helper(prim) and self.renders(prim):
            why = "it is made while rendering, by a procedural" if procedural \
                else "of a type this Houdini doesn't know (%s)" % prim.GetTypeName()
            self.unknown.append(str(prim.GetPath()))
            self.leave(prim.GetPath(), why)
        return True

    def renders(self, prim) -> bool:
        """False when it is hidden at the frame, or set to a purpose that doesn't render."""
        from pxr import UsdGeom

        hidden = prim.GetAttribute("visibility")
        if hidden and hidden.Get(self.when) == UsdGeom.Tokens.invisible:
            return False
        while prim and not prim.IsPseudoRoot():
            purpose = prim.GetAttribute("purpose")
            if purpose and purpose.HasAuthoredValue():
                return purpose.Get() not in (UsdGeom.Tokens.proxy, UsdGeom.Tokens.guide)
            prim = prim.GetParent()
        return True

    def safely(self, thing, ask, otherwise):
        """``ask(thing)``. A shape that was put together wrongly is named, and the read goes on."""
        try:
            return ask(thing)
        except _BAD_SHAPE as error:
            why = str(error) if isinstance(error, _Broken) else "it is put together wrongly, so it couldn't be read"
            self.leave(thing.path, why)
            thing.parts, thing.corners = [], None
            return otherwise

    def leave_out(self, prim) -> bool:
        from pxr import UsdGeom, UsdLux

        if _helper(prim):
            return True
        if _procedural(prim):
            self.leave(prim.GetPath(), "it is made while rendering, by a procedural")
            return True
        if prim.IsA(UsdGeom.Gprim) and prim.HasAPI(UsdLux.LightAPI):
            self.meshes_light = True
        return False

    def is_object(self, thing) -> bool:
        """Takes the parts out that can't be read, and names them. False when nothing of it is a shape."""
        from pxr import UsdGeom

        self.tick()
        if thing.boxed:
            return True
        kept, closed = [], {}
        for part in thing.parts:
            prim, why = part.prim, ""
            if prim.IsA(UsdGeom.PointInstancer):
                why = self.unreadable_copies(prim)
                if not why and not self.used(prim):
                    continue            # no copy of it shows
            elif prim.IsA("Volume"):
                why = "a volume, and what is inside it isn't read"
            elif prim.IsA("Skeleton"):
                continue
            elif not prim.IsA(UsdGeom.Gprim):
                why = "a %s, which isn't read" % (prim.GetTypeName() or "prim without a type")
            if why:
                closed[str(prim.GetPath())] = why
                self.volumes += [prim] if prim.IsA("Volume") else []
                self.faceless = self.faceless or not prim.IsA("Volume")
            else:
                kept.append(part)
        thing.parts = kept
        if closed and not kept:         # the object itself, where nothing of it is read
            closed = {thing.path: next(iter(closed.values()))}
        self.unread.update(closed)
        return bool(kept or closed)

    def unreadable_copies(self, prim) -> str:
        from pxr import Usd, UsdGeom

        roots = UsdGeom.PointInstancer(prim).GetPrototypesRel().GetForwardedTargets()
        prims = [self.stage.GetPrimAtPath(p) for p in roots]
        kinds = UsdGeom.PointInstancer(prim).GetProtoIndicesAttr().Get(self.when) or ()
        if len(kinds) and (not all(prims) or max(kinds) >= len(prims)):
            return "copies of something that isn't on the stage"
        for root in self.used(prim):
            for count, below in enumerate(Usd.PrimRange(root, Usd.TraverseInstanceProxies())):
                if not count % 256:
                    self.tick()
                if below.IsA("Volume") or _procedural(below) or \
                        below.GetTypeName() and below.GetPrimTypeInfo().GetSchemaType().isUnknown:
                    return "copies of something that isn't read (%s)" % below.GetPath()
        return ""

    # -- the camera ------------------------------------------------------------------------

    def render_camera(self, settings) -> tuple:
        from pxr import UsdRender

        named = self.stage.GetPrimAtPath(self.named_settings) if self.named_settings else None
        if named and named.IsA(UsdRender.Settings):
            return self.camera_of(named)
        if not UsdRender.Settings.GetStageRenderSettings(self.stage):
            self.vague_camera = len({c for c in (self.camera_of(s)[0] for s in settings) if c}) > 1
        return super().render_camera(settings)

    def late_faces(self, thing) -> tuple:
        """The faces of an object that was already counted as read."""
        self.tick()
        found = self.safely(thing, self.faces, None)
        if found is None:
            return self.np.zeros((0, 3, 3)), False
        return found

    def lens(self, override, cameras, picture) -> Tuple[str, Any]:
        from pxr import UsdGeom

        rendered, aspect, policy = picture
        path = override or rendered or (cameras[0] if len(cameras) == 1 else "")
        self.vague_camera = self.vague_camera and not override
        prim = self.stage.GetPrimAtPath(path) if path.startswith("/") else None
        if not prim or not prim.IsActive() or not prim.IsA(UsdGeom.Camera):
            self.line(UNSURE, NO_CAMERA, path)
            return "", None
        m = self.np.array(UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(self.when), float)[:3, :3]
        self.scaled_camera = not self.np.allclose(self.np.linalg.norm(m, axis=1), 1, atol=1e-4)
        if self.np.linalg.det(m) < 0:   # mirrored: which way it looks isn't known either
            self.vague_camera = True
        if any("lensshader" in a.GetName().lower().replace("_", "") and a.Get(self.when) for a in prim.GetAuthoredAttributes()):
            self.vague_camera = True    # it bends the picture in a way nobody here knows
        try:
            return path, _lens(prim, self.when, aspect, policy)
        except ValueError:              # a lens without a size
            self.seen_through.add(path)
            self.leave(path, "its lens has no size, so what it sees isn't checked", placed=True)
            return path, None

    # -- one object -------------------------------------------------------------------------

    def look(self, thing, material, lens):
        """Its lines, and what the camera sees of it."""
        for part in thing.parts:
            self.sound(part.prim)
        seen = self.thing(thing, material, lens)
        if not thing.boxed:
            self.shading(thing, *material)
        if seen.view == sight.CLIPPED and not self.off_camera(thing):
            sure = seen.sure and not (self.vague_camera or self.scaled_camera) and self.still_cut(thing, lens)
            self.line(WILL_BITE if sure else UNSURE, CLIPPED, thing.path, seen.cut, whole=seen.whole)
        return seen

    def corners(self, thing):
        from pxr import Tf

        try:
            return super().corners(thing)
        except Tf.ErrorException:       # copies of something that is gone, somewhere below it
            prims = [p.prim for p in thing.parts if not p.prim.IsA("PointInstancer")]
            boxes = [self.boxes.ComputeWorldBound(p).ComputeAlignedRange() for p in prims]
            found = [[*b.GetCorner(i)] for b in boxes if not b.IsEmpty() for i in range(8)]
            if not found:
                return None
            low, high = self.np.min(found, axis=0), self.np.max(found, axis=0)
            return self.np.array([[(low, high)[i >> axis & 1][axis] for axis in range(3)] for i in range(8)])

    def has_size(self, thing) -> bool:
        """False when it isn't read, or has nothing in it to render."""
        self.tick()
        thing.corners = self.corners(thing)
        if not thing.parts:
            return False
        if thing.corners is not None and self.np.isfinite(thing.corners).all():
            return bool(self.np.ptp(thing.corners, axis=0).any())      # scaled to nothing, it isn't there
        if thing.corners is not None or not all(_no_points(p.prim, self.when) for p in thing.parts):
            self.leave(thing.path, "how large it is could not be worked out")
        thing.corners = None
        return False

    def triangles(self, prim) -> tuple:
        self.sound(prim)
        return super().triangles(prim)

    def sound(self, prim):
        """Raises for a mesh whose numbers don't fit together. NumPy takes some of those without a word."""
        from pxr import UsdGeom

        mould = prim.GetPrimInPrototype() if prim.IsInstanceProxy() else prim
        if not prim.IsA(UsdGeom.Mesh) or mould.GetPath() in self.checked:
            return
        np, mesh = self.np, UsdGeom.Mesh(prim)
        points, counts, index = (np.asarray(a.Get(self.when) or ()) for a in (
            mesh.GetPointsAttr(), mesh.GetFaceVertexCountsAttr(), mesh.GetFaceVertexIndicesAttr()))
        if len(counts) and counts.min() < 0 or counts.sum() != len(index):
            raise _Broken("its face counts don't add up, so it couldn't be read")
        if len(index) and (index.min() < 0 or index.max() >= len(points)):
            raise _Broken("a face of it uses a point it doesn't have, so it couldn't be read")
        if not np.isfinite(points).all():
            raise _Broken("some of its points aren't numbers, so it couldn't be read")
        self.checked.add(mould.GetPath())

    def shading(self, thing, how, why):
        if how == sight.BROKEN:
            self.line(WILL_BITE, BROKEN, thing.path, why)
        elif how == sight.SOME:
            self.line(UNSURE, PART, thing.path)
        elif how == sight.BARE and not self.needs_none(thing):
            self.line(WILL_BITE, BARE, thing.path)

    def materials(self, objects) -> dict:
        """As ``sight`` reads them. Bare copies of an instancer that has a material itself are not surely bare:
        a renderer may give them that one."""
        from pxr import UsdShade

        out = super().materials(objects)
        for thing in objects:
            if out[thing.path][0] == sight.BARE and any(
                    self.answer(p.prim, UsdShade.MaterialBindingAPI(p.prim).ComputeBoundMaterial(
                        UsdShade.Tokens.full)[0])[0] in (sight.BOUND, sight.SOME)
                    for p in thing.parts if p.prim.IsA("PointInstancer")):
                out[thing.path] = sight.SOME, ""
        return out

    def answer(self, prim, material) -> tuple:
        """As ``sight`` reads it, and two more ways to have a material that ends up on nothing: bound through a
        collection to one that isn't there, or bound in a way the render may not use."""
        from pxr import UsdShade

        how, why = super().answer(prim, material)
        if how == sight.BROKEN and material is not None and not material:
            return how, self.overruling(prim) or why
        if how != sight.BARE:
            return how, why
        at = prim
        while at and not at.IsPseudoRoot():
            for_preview, groups = self.bound_at(at)
            for query, target in groups:
                if query.IsPathIncluded(prim.GetPath()):
                    return sight.BROKEN, target
            if for_preview:
                return sight.SOME, ""
            at = at.GetParent()
        if any(c.IsA("GeomSubset") and UsdShade.MaterialBindingAPI(c).GetDirectBinding().GetMaterialPath()
               for c in prim.GetFilteredChildren(_live())):
            return sight.SOME, ""       # in a family of its own, which a renderer may pass over
        return how, why

    def overruling(self, prim) -> str:
        """The missing material that a parent binds over what is bound below it."""
        from pxr import UsdShade

        while prim and not prim.IsPseudoRoot():
            for purpose in (UsdShade.Tokens.full, UsdShade.Tokens.allPurpose):
                path = UsdShade.MaterialBindingAPI(prim).GetDirectBinding(purpose).GetMaterialPath()
                if path and not UsdShade.Material(self.stage.GetPrimAtPath(path)):
                    return str(path)
            prim = prim.GetParent()
        return ""

    def bound_at(self, prim) -> tuple:
        """``(whether a material for previews only is bound here, [(which prims, the material's path)])``."""
        from pxr import UsdShade

        path = prim.GetPath()
        if path not in self._bound_above:
            api, groups = UsdShade.MaterialBindingAPI(prim), []
            for purpose in (UsdShade.Tokens.full, UsdShade.Tokens.allPurpose):
                for rel in api.GetCollectionBindingRels(purpose):
                    bound = api.CollectionBinding(rel)
                    if bound.GetMaterialPath() and bound.GetCollection():
                        groups.append((bound.GetCollection().ComputeMembershipQuery(), str(bound.GetMaterialPath())))
            self._bound_above[path] = bool(api.GetDirectBinding(UsdShade.Tokens.preview).GetMaterialPath()), groups
        return self._bound_above[path]

    def needs_none(self, thing) -> bool:
        """A holdout only cuts a hole in the picture, and what the camera is told to pass over has no look."""
        return self.off_camera(thing) or all(_karma(p.prim, "holdoutmode") not in (None, 0, "", "0", "none", "off")
                                             for p in thing.parts)

    def off_camera(self, thing) -> bool:
        told = [_karma(p.prim, "rendervisibility") for p in thing.parts]
        return bool(told) and all(isinstance(t, str) and (not t.strip() or "-primary" in t) for t in told)

    def still_cut(self, thing, lens) -> bool:
        """A mesh that is smoothed when it renders shrinks away from the points it is drawn with. True when the
        clipping meets the smooth surface as well."""
        from pxr import UsdGeom

        if not any(p.prim.IsA(UsdGeom.Mesh) and UsdGeom.Mesh(p.prim).GetSubdivisionSchemeAttr().Get(self.when) != "none"
                   for p in thing.parts):
            return True
        kept, self.smooth = [p.faces for p in thing.parts], True
        try:
            for part in thing.parts:
                part.faces = None
            eye = self.to_camera(self.faces(thing)[0].reshape(-1, 3), lens).reshape(-1, 3, 3)
        finally:
            self.smooth = False
            for part, faces in zip(thing.parts, kept):
                part.faces = faces
        return self.touches(eye, lens, 0.0, lens.near) or self.touches(eye, lens, lens.far, self.np.inf)

    def settled(self, mesh, points, counts, index):
        scheme = mesh.GetSubdivisionSchemeAttr().Get(self.when)
        return _smooth(self.np, points, counts, index) if self.smooth and scheme != "none" else points

    # -- the shot as a whole -------------------------------------------------------------------

    def whole_shot(self, objects, things, lens, camera):
        there = [(o, t) for o, t in zip(objects, things) if t is not None and t.view != sight.EMPTY]
        if not objects and not self.unread and not self.meshes_light:
            self.line(UNSURE, NO_OBJECTS, "")
        if lens is None or not there or any(sight._seen(t) for _, t in there):
            return
        doubt = len(there) > LOOK_AGAIN and any(map(_loose, (o for o, _ in there[LOOK_AGAIN:]))) \
            or any(_box_of_copies(o) for o, _ in there)
        for o, t in there[:LOOK_AGAIN]:
            if t.view != sight.OUT:
                continue
            faces, own = self.late_faces(o)
            if own and self.in_picture(faces, lens):
                return                  # the box it carries is out of date
            for part in o.parts:        # so may the box of curves or points be: ask the points
                if _loose(part):
                    where = self.points_box(part.prim, lens)
                    if where == sight.IN:
                        return
                    doubt = doubt or where != sight.OUT
        # Out by its box is out, unless a skeleton moves it. What wasn't read could be in the picture.
        # What a scaled camera clips is not known.
        sure = not (doubt or self.unread or self.faceless or self.vague_camera) \
            and not (self.scaled_camera and any(t.view == sight.CLIPPED for _, t in there)) and all(
            t.sure or t.view == sight.OUT and not any(p.posed for p in o.parts) for o, t in there)
        self.line(WILL_BITE if sure else UNSURE, SEES_NOTHING, camera)

    def points_box(self, prim, lens) -> str:
        """Where the box of the points (with their widths) lies: ``IN`` or ``OUT`` of the picture, else ""."""
        from pxr import UsdGeom

        np = self.np
        self.tick()
        points = np.asarray(UsdGeom.PointBased(prim).GetPointsAttr().Get(self.when) or (), float)
        if not len(points):
            return ""
        widths = next((w for w in (a.Get(self.when) for a in map(prim.GetAttribute, ("primvars:widths", "widths")) if a)
                       if w), None)
        pad = .5 * (max(widths) if widths else 1.0)     # without widths, as if each were one unit wide
        low, high = points.min(axis=0) - pad, points.max(axis=0) + pad
        m = np.array(self.places.GetLocalToWorldTransform(prim), float)
        corners = np.array([[(low, high)[i >> axis & 1][axis] for axis in range(3)] for i in range(8)])
        eye = self.to_camera(corners @ m[:3, :3] + m[3, :3], lens)
        sides, depth = self.sides(eye, lens), eye[:, 2]
        if not np.isfinite(eye).all():
            return ""
        if (sides < 0).all(axis=0).any() or depth.max() < lens.near or depth.min() > lens.far:
            return sight.OUT
        return sight.IN if (sides >= 0).all() and depth.min() >= lens.near and depth.max() <= lens.far else ""

    def in_picture(self, faces, lens) -> bool:
        eye = self.to_camera(faces.reshape(-1, 3), lens).reshape(-1, 3, 3)
        return self.touches(eye, lens, lens.near, lens.far)

    def lights(self, objects, lights) -> List[str]:
        """The lines about lights. Gives the lights that have no aim to check."""
        no_aim, count = [], 0
        for prim in lights:
            self.tick()
            path = str(prim.GetPath())
            reached, maybe = self.linked(prim, objects)
            if not reached and not maybe and objects:
                self.line(UNSURE, LINKED_TO_NOTHING, path)
                continue
            count += 1
            way = self.aim(prim)
            if way is None:
                no_aim.append(path)
                continue
            boxed = [o for o in reached if o.corners is not None]
            if prim.GetAttribute("inputs:intensity") and prim.GetAttribute("inputs:intensity").Get(self.when) == 0:
                continue                # its aim changes nothing
            if not boxed or any(((o.corners - way[0]) @ way[1]).max() > 0 for o in boxed):
                continue
            if any(own and len(faces) and ((faces.reshape(-1, 3) - way[0]) @ way[1]).max() > 0
                   for faces, own in map(self.late_faces, boxed[:LOOK_AGAIN])):
                continue
            sure = not (maybe or self.faceless or self.boxless() or any(_loose(o) or _box_of_copies(o) for o in boxed)) and not any(p.posed for o in boxed for p in o.parts)
            self.line(WILL_BITE if sure else UNSURE, LIGHT_MISSES, path)
        if not count and not self.copied_lights:
            self.line(UNSURE, NO_LIGHT, "")
        return no_aim

    def boxless(self) -> bool:
        """Whether something unread has no box at all, so it could be anywhere."""
        return any(self.boxes.ComputeWorldBound(p).ComputeAlignedRange().IsEmpty() for p in self.volumes)

    def aim(self, prim) -> Optional[tuple]:
        """``(where it stands, where it points)``; None for one without a side it leaves dark."""
        from pxr import UsdLux

        np = self.np
        one = prim.GetAttribute("inputs:karma:light:singlesided")
        if one and one.HasAuthoredValue() and one.Get(self.when) is False:
            return None                 # it shines both ways
        cone = prim.GetAttribute("inputs:shaping:cone:angle")
        spot = bool(cone and cone.HasAuthoredValue() and cone.Get(self.when) < 90)
        if prim.IsA(UsdLux.DistantLight) or not (prim.IsA(UsdLux.RectLight) or prim.IsA(UsdLux.DiskLight) or spot) \
                or "Dome" in str(prim.GetTypeName()):
            return None
        m = np.array(self.places.GetLocalToWorldTransform(prim), float)
        return m[3, :3], -m[2, :3] / (np.linalg.norm(m[2, :3]) or 1.0)

    def linked(self, prim, objects) -> Tuple[list, bool]:
        """``(the objects its links reach, whether they also reach something that wasn't read)``."""
        from pxr import UsdLux

        links = UsdLux.LightAPI(prim).GetLightLinkCollectionAPI()
        query = links.ComputeMembershipQuery() if links else None
        if query is None or links.GetIncludeRootAttr().Get() is not False and not query.HasExcludes() \
                and not links.GetIncludesRel().GetTargets() and not _expression(links):
            return objects, False
        if _expression(links):
            return objects, True        # a pattern, which isn't worked out here
        found = []
        for thing in objects:
            self.tick()
            for p in [thing.root, *(p.prim for p in thing.parts)]:
                if query.IsPathIncluded(p.GetPath()) or p.IsA("PointInstancer") and any(
                        query.IsPathIncluded(q.GetPath()) for q in self.prototypes(p)):
                    found.append(thing)
                    break
        return found, any(query.IsPathIncluded(path) for path in self.unread)

    # -- files -------------------------------------------------------------------------------

    def missing_references(self):
        lost, unread = self.files.of_stage()
        for path, why in unread:
            self.leave(path, why)
        for one in lost:
            self.faceless = True
            self.line(WILL_BITE if one.sure else UNSURE, FILE, one.path, one.file, setting=one.setting)

    def missing_files(self, lights):
        from pxr import UsdShade

        lost = [one for path in self.working for one in self.files.of_material(path)]
        lost += [one for light in lights for one in self.files.of_light(light)]
        for prim in self.volumes:       # what is inside one isn't read, but its material and its files can be missing
            lost += self.files.of_volume(prim)
            how, why = self.answer(prim, UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial(UsdShade.Tokens.full)[0])
            if how == sight.BROKEN:
                self.line(UNSURE, BROKEN, str(prim.GetPath()), why)
        for one in lost:
            self.line(WILL_BITE if one.sure else UNSURE, FILE, one.path, one.file, setting=one.setting)


def _live():
    from pxr import Usd
    return Usd.TraverseInstanceProxies(Usd.PrimIsActive)


def _expression(links) -> bool:
    attr = getattr(links, "GetMembershipExpressionAttr", lambda: None)()
    return bool(attr and attr.HasAuthoredValue() and str(attr.Get() or ""))


def _helper(prim) -> bool:
    """Houdini's and USD's own."""
    return (prim.GetName().startswith("__") or prim.GetTypeName() == "HoudiniLayerInfo") and prim.GetParent().IsPseudoRoot()


def _loose(thing_or_part) -> bool:
    """Curves, points and patches: built of points, with a box of their own that may be out of date."""
    from pxr import UsdGeom

    return any(p.prim.IsA(UsdGeom.PointBased) and not p.prim.IsA(UsdGeom.Mesh)
               for p in getattr(thing_or_part, "parts", [thing_or_part]))


def _box_of_copies(thing) -> bool:
    """Whether its box is one written on an instancer, which may be out of date as well."""
    return any(p.prim.GetTypeName() == "PointInstancer" and p.prim.GetAttribute("extent").HasAuthoredValue() for p in thing.parts)


def _procedural(prim) -> bool:
    if "Procedural" in str(prim.GetTypeName()):
        return True
    if any("Procedural" in name for name in prim.GetAppliedSchemas()):
        return True
    written = prim.GetMetadata("apiSchemas")        # with the ones this build doesn't know
    return bool(written) and any("Procedural" in name for name in written.GetAppliedItems())


def _karma(prim, name):
    from pxr import UsdGeom
    said = UsdGeom.PrimvarsAPI(prim).FindPrimvarWithInheritance("karma:object:" + name)
    return said.Get() if said and said.HasValue() else None


def _no_points(prim, when) -> bool:
    points = prim.GetAttribute("points")
    return bool(points) and not points.Get(when)


def _smooth(np, points, counts, index):
    """Where Catmull-Clark takes each point of a mesh in the end. A point on an open edge stays where it is."""
    ends = np.cumsum(counts)
    face = np.repeat(np.arange(len(counts)), counts)
    at = np.arange(len(index))
    after = np.where(at + 1 == ends[face], ends[face] - counts[face], at + 1)
    before = np.where(at == ends[face] - counts[face], ends[face] - 1, at - 1)
    middle = np.zeros((len(counts), 3))
    np.add.at(middle, face, points[index])
    middle /= np.maximum(counts, 1)[:, None]
    n = np.bincount(index, minlength=len(points)).astype(float)
    near, faces = np.zeros_like(points), np.zeros_like(points)
    np.add.at(near, index, points[index[after]] + points[index[before]])
    np.add.at(faces, index, middle[face])
    # An edge seen from one side only is open.
    edges = np.sort(np.stack([index, index[after]], axis=1), axis=1)
    pairs, seen = np.unique(edges, axis=0, return_counts=True)
    fixed = n == 0
    fixed[pairs[seen != 2].ravel()] = True
    m = np.maximum(n, 1)[:, None]
    moved = ((m - 1) * points + 2 * near / (2 * m) + 4 * faces / m) / (m + 5)
    return np.where(fixed[:, None], points, moved)
