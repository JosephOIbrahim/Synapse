"""A look as plain data: every composed value on the frozen list ``report.COMPARED``, at one frame.

``read`` takes a pxr stage and changes nothing on it. Only what a render would use is kept: the
winning value and never who wrote it, shaders a material really uses, and settings that differ from
the default of their schema. So two stages with the same look give the same data, however their
layers are cut. ``mark_file`` keeps it on disk, ``compare`` holds two of them against each other.
"""
from __future__ import annotations

import hashlib
import ntpath
import posixpath
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional, Tuple

ASK_EVERY = .1             # seconds between two questions whether the artist pressed Esc
BATCH = 256                # shapes asked for their material at once: the question shares work
LONG = 512                 # numbers in one setting; a longer list is kept as its fingerprint
NOT_LOADED = "it isn't loaded"
CUT = "reading stopped before it"

# What a prim is to an artist. GROUP holds others, and PART is a few faces of a shape.
OBJECT, LIGHT, CAMERA, MATERIAL, GROUP, PART = "object", "light", "camera", "material", "group", "part"
FILTER = "light filter"
RENDER, PASS, FILES = "render settings", "pass", "file"

# Not a setting: its place and whether it shows are kept apart, the rest is for the viewport.
_APART = re.compile(r"^(xformOp|visibility$|purpose$|extent$|extentsHint$|houdini:|userProperties:|guideRadius$"
                    r"|proxyPrim$|collection:|primvars:displayColor|primvars:displayOpacity)")
# On a mesh that is a light, only these are the light's. Its points aren't.
_OF_LIGHT = re.compile(r"^(inputs:|light:|karma:|primvars:karma:|ri:|primvars:ri:|treatAs)")
# Where a render is written, not how it looks.
_OUTPUT = re.compile(r"(^outputs:|productName$|file_?name$)", re.IGNORECASE)


@dataclass
class Look:
    """``prims``: {path: what is known of it}. Keys that say nothing special are left out:
    kind, type, off (deactivated), hidden, purpose, place, set, links, targets, files, variants,
    material, by (the prim the material was given to), out (a material's shaders),
    copies (of an instancer: how many, and a fingerprint of which).
    ``shaders``: {path: {"id": which shader, "in": {input: value or wire}}}."""
    frame: float = 0.0
    prims: Dict[str, dict] = field(default_factory=dict)
    shaders: Dict[str, dict] = field(default_factory=dict)
    finished: bool = False
    stopped: bool = False
    unread: Tuple[Tuple[str, str], ...] = ()


class Clock:
    """Asks ``stopped`` now and then, because asking costs time too."""

    def __init__(self, stopped: Optional[Callable[[], bool]]):
        self._ask, self._next = stopped, 0.0

    def stop(self) -> bool:
        if self._ask is None or time.perf_counter() < self._next:
            return False
        answer = bool(self._ask())
        self._next = time.perf_counter() + ASK_EVERY
        return answer


def read(stage, frame: float, stopped=None) -> Look:
    """The look of ``stage``. Cut short by ``stopped``, it holds what was read until then."""
    return _Reader(stage, frame, Clock(stopped)).look()


def fingerprint(path: str) -> str:
    """A file's place, without naming a folder that the scene itself doesn't name."""
    tidy = ntpath.normcase(ntpath.normpath(path)) if re.match(r"^([A-Za-z]:|[\\/]{2})", path) else posixpath.normpath(path)
    return hashlib.sha1(tidy.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def absolute(path: str) -> bool:
    return bool(re.match(r"^([A-Za-z]:[\\/]|[\\/]|[a-z]+://)", path))


class _Reader:
    def __init__(self, stage, frame, clock):
        from pxr import Sdf, Usd, UsdGeom, UsdLux, UsdRender, UsdShade, UsdVol
        self.Sdf, self.Usd, self.Geom, self.Lux = Sdf, Usd, UsdGeom, UsdLux
        self.Render, self.Shade, self.Vol = UsdRender, UsdShade, UsdVol
        self.stage, self.clock, self.when = stage, clock, Usd.TimeCode(float(frame))
        self.found = Look(frame=float(frame))
        self.kinds: Dict[Any, str] = {}
        self.waiting: list = []                         # shapes whose material isn't asked for yet
        self.own_layers = {l.identifier for l in stage.GetLayerStack()}

    def look(self) -> Look:
        Usd, found, unread = self.Usd, self.found, []
        walk = iter(Usd.PrimRange.Stage(self.stage, Usd.TraverseInstanceProxies(Usd.PrimIsDefined & ~Usd.PrimIsAbstract)))
        for prim in walk:
            if self.clock.stop():
                found.stopped = True
                unread += self._rest(prim)
                break
            path = str(prim.GetPath())
            kind = self._kind(prim)
            if path.startswith("/HoudiniLayerInfo") or not kind:    # a shader is read with its material
                walk.PruneChildren()
                continue
            if not prim.IsLoaded() and prim.HasAuthoredPayloads():
                unread.append((path, NOT_LOADED))
            found.prims[path] = self._prim(prim, path, kind)
            if len(self.waiting) >= BATCH:
                self._materials()
        self._materials()
        found.unread, found.finished = tuple(unread), not unread
        return found

    def _rest(self, prim):
        """What a stop at ``prim`` leaves unread: it, and all that comes after it."""
        rest = [(str(prim.GetPath()), CUT)]
        while prim and not prim.IsPseudoRoot():
            after = prim.GetNextSibling()
            if after:
                rest.append((str(prim.GetParent().GetPath()), "only part of it was read"))
            prim = prim.GetParent()
        return rest

    def _kind(self, prim) -> str:
        key = prim.GetTypeName(), tuple(prim.GetAppliedSchemas())
        if key not in self.kinds:
            self.kinds[key] = self._ask_kind(prim, key[0])
        return self.kinds[key]

    def _ask_kind(self, prim, name) -> str:
        Geom, Render, Shade, Skel = self.Geom, self.Render, self.Shade, ("SkelRoot", "Skeleton")
        if prim.HasAPI(self.Lux.LightAPI):
            return LIGHT
        if prim.IsA(self.Lux.LightFilter):
            return FILTER
        if prim.IsA(Geom.Camera):
            return CAMERA
        if prim.IsA(Shade.Material):
            return MATERIAL
        if prim.IsA(Shade.Shader) or prim.IsA(Shade.NodeGraph):
            return ""
        if prim.IsA(Render.Var) or prim.IsA(Render.Pass):
            return PASS
        if prim.IsA(Render.SettingsBase):
            return RENDER
        if prim.IsA(Geom.Subset):
            return PART
        if prim.IsA(self.Vol.FieldBase):
            return FILES
        if prim.IsA(Geom.Boundable) and name not in Skel:
            return OBJECT
        # A type this USD doesn't know may be an object of some renderer, so it isn't passed over.
        return OBJECT if name and not prim.GetPrimTypeInfo().GetSchemaTypeName() else GROUP

    # -- one prim ----------------------------------------------------------------------

    def _prim(self, prim, path, kind) -> dict:
        Geom = self.Geom
        entry: Dict[str, Any] = {"kind": kind, "type": str(prim.GetTypeName())}
        over = self.found.prims.get(path.rpartition("/")[0], {})
        if not prim.IsActive():
            entry["off"] = 1
        hidden, purpose = over.get("hidden") or entry.get("off"), over.get("purpose")
        if prim.IsA(Geom.Imageable):
            image = Geom.Imageable(prim)
            hidden = hidden or image.GetVisibilityAttr().Get(self.when) == Geom.Tokens.invisible
            wanted = image.GetPurposeAttr()
            if wanted.HasAuthoredValue():
                purpose = str(wanted.Get())
            if prim.IsA(Geom.Xformable):
                self._place(prim, entry)
        if hidden:
            entry["hidden"] = 1
        if purpose and purpose != "default":
            entry["purpose"] = purpose
        if kind in (OBJECT, GROUP):
            self._of_object(prim, entry)
        if kind in (LIGHT, FILTER, CAMERA, RENDER, PASS, FILES):
            self._settings(prim, entry, kind)
        elif kind == MATERIAL:
            self._terminals(prim, entry)
        elif kind == PART or prim.IsA(Geom.Gprim):
            self.waiting.append((prim, entry))
        if not prim.IsInstanceProxy():
            if prim.HasAuthoredReferences() or prim.HasAuthoredPayloads():
                files = self._files(prim)
                if files:
                    entry["files"] = files
            if prim.HasVariantSets():
                sets = prim.GetVariantSets()
                entry["variants"] = {name: sets.GetVariantSelection(name) for name in sorted(sets.GetNames())}
        return entry

    def _of_object(self, prim, entry):
        """What an object, or a group for all in it, says to the renderer about itself, and which
        copies an instancer places. Only what is written is asked for: most shapes say nothing."""
        kept, written = {}, prim.GetAuthoredPropertyNames()
        for name in written:
            if name.startswith("primvars:karma:") or name in ("subdivisionScheme", "doubleSided"):
                attr = prim.GetAttribute(name)          # nothing for a relationship
                value = self._value(attr) if attr else None
                if value is None:
                    continue
                fallback = plain(prim.GetPrimDefinition().GetAttributeFallbackValue(name))
                if value != fallback:
                    kept[name] = [value] if fallback is None else [value, fallback]
        if kept:
            entry["set"] = kept
        if "protoIndices" in written and prim.IsA(self.Geom.PointInstancer):
            copies = self.Geom.PointInstancer(prim)
            which = copies.GetProtoIndicesAttr().Get(self.when)
            off = prim.GetMetadata("inactiveIds")
            entry["copies"] = [len(which or ()), _print("\n".join((
                str([str(p) for p in copies.GetPrototypesRel().GetForwardedTargets()]), str(which),
                str(copies.GetInvisibleIdsAttr().Get(self.when) or []), str(sorted(off.ApplyOperations([])) if off else []))))]

    def _place(self, prim, entry):
        moves = self.Geom.Xformable(prim)
        if not moves.GetXformOpOrderAttr().HasAuthoredValue():
            return
        matrix = moves.GetLocalTransformation(self.when)
        # Older and newer USD differ: one gives the matrix alone, one adds whether the parent is left out.
        if isinstance(matrix, tuple):
            matrix = matrix[0]
        entry["place"] = [float(v) for row in matrix for v in row]
        if moves.GetResetXformStack():
            entry["alone"] = 1                          # it doesn't follow its group

    def _settings(self, prim, entry, kind):
        definition = prim.GetPrimDefinition()
        light = kind == LIGHT and not (prim.IsA(self.Lux.BoundableLightBase) or prim.IsA(self.Lux.NonboundableLightBase))
        kept, targets = {}, {}
        for attr in prim.GetAttributes():
            name = attr.GetName()
            if _APART.match(name) or light and not _OF_LIGHT.match(name):
                continue
            if kind in (RENDER, PASS) and _OUTPUT.search(name):
                continue
            value = self._value(attr)
            fallback = plain(definition.GetAttributeFallbackValue(name))
            wires = [str(p) for p in attr.GetConnections()] if attr.HasAuthoredConnections() else []
            if wires:
                kept[name] = [{"wires": wires}]
            elif value is not None and value != fallback:
                kept[name] = [value] if fallback is None else [value, fallback]
        for rel in prim.GetRelationships():
            name = rel.GetName()
            if _APART.match(name) or name.startswith("material:binding") or light and not _OF_LIGHT.match(name):
                continue
            to = sorted(str(p) for p in rel.GetForwardedTargets())
            if to:
                targets[name] = to
        if kept:
            entry["set"] = kept
        if targets:
            entry["targets"] = targets
        if kind == LIGHT:
            api = self.Lux.LightAPI(prim)
            entry["links"] = {"light link": self._links(api.GetLightLinkCollectionAPI()),
                              "shadow link": self._links(api.GetShadowLinkCollectionAPI())}
        if kind == FILTER:
            api = self.Lux.LightFilter(prim)
            entry["links"] = {"filter link": self._links(api.GetFilterLinkCollectionAPI())}
        if kind == CAMERA:
            entry["mm"] = self._millimetres(prim)

    def _millimetres(self, prim) -> float:
        """USD counts a lens in tenths of a scene unit, an artist in millimetres. A camera brought in
        from a scene with other units keeps its numbers, so the film back tells which it is."""
        factor = 100 * self.Geom.GetStageMetersPerUnit(self.stage)
        back = self.Geom.Camera(prim).GetHorizontalApertureAttr().Get(self.when) or 0
        return factor if 1 <= back * factor <= 200 else 1.0

    def _links(self, collection) -> str:
        """What a light reaches, in words that are the same for every way to write it."""
        query = collection.ComputeMembershipQuery()
        if not query.UsesPathExpansionRuleMap():
            return str(collection.GetMembershipExpressionAttr().Get())
        rules = {str(p): str(r) for p, r in query.GetAsPathExpansionRuleMap().items()}
        kept = {p: r for p, r in rules.items() if r != _over(p, rules)}
        reached = ["everything" if p == "/" else p + (" alone" if r == "explicitOnly" else "")
                   for p, r in sorted(kept.items()) if r != "exclude"]
        but = [p for p, r in sorted(kept.items()) if r == "exclude"]
        return (", ".join(reached) or "nothing") + (" but not " + ", ".join(but) if but else "")

    def _files(self, prim):
        """The files this prim brings in, as the shot's own layers name them. A file that such a file
        brings in is that file's business."""
        found = []
        for key in ("references", "payload"):
            items, layers = [], {}
            for spec in reversed(prim.GetPrimStack()):              # the strongest has the last word
                if spec.layer.identifier in self.own_layers and spec.HasInfo(key):
                    items = spec.GetInfo(key).ApplyOperations(items) or []
                    layers.update({i.assetPath: spec.layer for i in items if i.assetPath not in layers})
            for item in items:
                path = item.assetPath.split(":SDF_FORMAT_ARGS:")[0]
                # Houdini hands over its own geometry under names it makes up
                if path and not path.startswith(("op:", "anon:")):
                    found.append(self._file(path, layers[item.assetPath]))
        return found

    def _file(self, path, layer=None, resolved=""):
        kept = {"file": path}
        if not absolute(path) and not path.startswith(("op:", "anon:")):
            if not resolved and layer is not None and not layer.anonymous:
                resolved = self.Sdf.ComputeAssetPathRelativeToLayer(layer, path)
            if resolved and absolute(resolved):
                kept["at"] = fingerprint(resolved)
        return kept

    def _value(self, attr):
        value = attr.Get(self.when)
        if isinstance(value, self.Sdf.AssetPath):
            layer = None
            if value.path and not value.resolvedPath and not absolute(value.path):
                stack = attr.GetPropertyStack(self.when)
                layer = stack[0].layer if stack else None
            return self._file(value.path, layer, value.resolvedPath)
        return plain(value)

    # -- materials ---------------------------------------------------------------------

    def _materials(self):
        waiting, self.waiting = self.waiting, []
        if not waiting:
            return
        api = self.Shade.MaterialBindingAPI
        materials, given = api.ComputeBoundMaterials([prim for prim, _ in waiting], self.Shade.Tokens.full)
        for (prim, entry), material, rel in zip(waiting, materials, given):
            if not material:
                entry["material"] = ""
                continue
            entry["material"] = str(material.GetPath())
            site = str(rel.GetPrim().GetPath())
            if site != str(prim.GetPath()) and ":collection:" not in rel.GetName():
                entry["by"] = site

    def _terminals(self, prim, entry):
        out = {}
        for output in self.Shade.Material(prim).GetOutputs():
            context, _, kind = output.GetBaseName().rpartition(":")
            for wire in self._wires(output):
                out.setdefault(kind, {})[context] = wire
        entry["out"] = out

    def _wires(self, port) -> list:
        """The shader outputs behind an input or output, past every group and interface between."""
        wires = []
        for attr in port.GetValueProducingAttributes():
            if self.Shade.Utils.GetType(attr.GetName()) == self.Shade.AttributeType.Output:
                shader = attr.GetPrim()
                self._shader(shader)
                wires.append([str(shader.GetPath()), attr.GetName().partition(":")[2]])
        return wires

    def _shader(self, prim):
        todo = [prim]                                   # not by recursion: networks can be deep
        while todo:
            prim = todo.pop()
            path = str(prim.GetPath())
            if path in self.found.shaders:
                continue
            inputs: Dict[str, dict] = {}
            self.found.shaders[path] = {"id": self._shader_id(prim), "in": inputs}
            for port in self.Shade.ConnectableAPI(prim).GetInputs():
                kept = self._input(port, path, todo)
                if kept:
                    inputs[port.GetBaseName()] = kept

    def _input(self, port, path, todo) -> dict:
        attr = port.GetAttr()
        sources, wires = port.GetValueProducingAttributes(), []
        for source in sources:
            if self.Shade.Utils.GetType(source.GetName()) == self.Shade.AttributeType.Output:
                todo.append(source.GetPrim())
                wires.append([str(source.GetPrim().GetPath()), source.GetName().partition(":")[2]])
        if wires:
            return {"wires": wires}
        if not sources:
            # Wired to something that isn't there, or to an interface that was never set
            lost = [str(p) for p in attr.GetConnections() if not self.stage.GetPrimAtPath(p.GetPrimPath())]
            return {"wires": [[p, ""] for p in lost]} if lost else {}
        source = sources[0]
        value = self._value(source)
        if value is None:
            return {}
        kept = {"value": value}
        if source != attr:                              # set on the material, not on the shader
            kept["on"] = [str(source.GetPrim().GetPath()), source.GetName().partition(":")[2]]
        space = str(source.GetColorSpace() or attr.GetColorSpace())
        if space and space != "auto":
            kept["space"] = space
        return kept

    def _shader_id(self, prim) -> str:
        named = self.Shade.Shader(prim).GetIdAttr().Get()
        if named:
            return str(named)
        kept = []
        for attr in prim.GetAttributes():
            if attr.GetName().startswith("info:") and attr.GetName() != "info:implementationSource":
                value = attr.Get()
                kept.append(value.path if isinstance(value, self.Sdf.AssetPath) else str(value))
        return " ".join(k for k in kept if k)


def _over(path, rules) -> str:
    """The rule that reaches ``path`` from above it."""
    while path != "/":
        path = path.rpartition("/")[0] or "/"
        if path in rules:
            return "exclude" if rules[path] == "explicitOnly" else rules[path]
    return "exclude"


def _print(text) -> str:
    """The fingerprint that stands for a long list."""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def plain(value):
    """A USD value as JSON has it. None stays None: there is no value."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    path = getattr(value, "path", None)
    if isinstance(path, str) and hasattr(value, "resolvedPath"):
        return {"file": path}
    if hasattr(value, "GetReal") and hasattr(value, "GetImaginary"):
        return [float(value.GetReal()), *(float(v) for v in value.GetImaginary())]
    try:
        count = len(value)
    except TypeError:
        return float(value) if hasattr(value, "__float__") else str(value)
    if count > LONG:
        return {"count": count, "print": _print(str(value))}
    return [plain(v) for v in value]
