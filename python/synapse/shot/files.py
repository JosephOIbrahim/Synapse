"""The textures and other files a shot names that this computer can't find.

The asset resolver decides, in the layer that names the file, as it does for a render. Where it can't decide
(a web address, a name with a part a renderer fills in) the answer is "maybe". Files are looked for, never opened.
"""
from __future__ import annotations

import os
import re
from typing import Any, Callable, Dict, Iterator, List, NamedTuple, Optional, Tuple

FOUND, GONE, MAYBE = "found", "gone", "maybe"
_SCHEME = re.compile(r"[A-Za-z][\w+.-]+:")              # two letters at least: "C:" is a drive
_TILE = re.compile(r"<udim>|%\(udim\)d", re.I)
_UV = re.compile(r"<uvtile>", re.I)
_FRAME = re.compile(r"\$F{1,2}(\d?)(?![A-Za-z])|<F(\d?)>|%0?(\d?)d|(#+)")
_FILLED_IN = re.compile(r"[$`<{*~]|%\d*d|#{2,}")        # a renderer or Houdini fills this in
_ROOTED = re.compile(r"[\\/]|[A-Za-z]:")                  # a name that says where it starts
_KARMA = ("mtlx", "kma", "karma")
_MADE_FROM = (".rat", ".tx")                             # what a renderer may read in place of the file named


class Lost(NamedTuple):
    path: str                           # the prim that names it
    file: str
    setting: str
    sure: bool


class Files:
    """``there(name)`` says whether an ``op:`` name stands for something in the open scene, None when unknown.
    ``find(name)`` says whether Houdini finds a relative name on its search path."""

    def __init__(self, stage: Any, when: Any, there: Optional[Callable] = None, tick: Callable = lambda: None,
                 find: Optional[Callable] = None):
        self.stage, self.when, self.there, self.tick, self.find = stage, when, there, tick, find
        self._folders: Dict[str, Tuple[str, ...]] = {}

    # -- one file ----------------------------------------------------------------------------

    def state(self, name: str, resolved: str = "", layer: Any = None) -> str:
        if not name or resolved:
            return FOUND
        if name.startswith("op:"):
            return FOUND if self.there is not None and self.there(name) else MAYBE
        if _SCHEME.match(name):
            return MAYBE
        # Nothing says where a relative name starts in a layer that was never saved.
        lost = MAYBE if not _ROOTED.match(name) and not (layer and layer.realPath) else GONE
        tiles = _TILE.search(name) or _UV.search(name)
        rest = _UV.sub("", _TILE.sub("", name))
        if tiles and not _FILLED_IN.search(rest):
            return FOUND if self._a_tile(name, layer) else lost
        if self._exists(name, layer) or self._searched(name):
            return FOUND
        if _FILLED_IN.search(rest):
            now = _FRAME.sub(self._at_this_frame, name)
            return FOUND if now != name and (self._exists(now, layer) or self._searched(now)) else MAYBE
        stem = os.path.splitext(name)[0]
        if any(self._exists(base + end, layer) for base in (name, stem) for end in _MADE_FROM):
            return MAYBE
        return lost

    def _searched(self, name) -> bool:
        return self.find is not None and not _ROOTED.match(name) and bool(self.find(name))

    def _at_this_frame(self, found) -> str:
        digits = next((g for g in found.groups() if g), "")
        return str(int(self.when.GetValue())).zfill(len(digits) if digits.startswith("#") else int(digits or 1))

    @staticmethod
    def _place(name, layer) -> str:
        return layer.ComputeAbsolutePath(name) if layer else name

    def _exists(self, name, layer) -> bool:
        from pxr import Ar

        place = self._place(name, layer)
        return bool(Ar.GetResolver().Resolve(place)) or os.path.exists(place)

    def _a_tile(self, name, layer) -> bool:
        from pxr import UsdShade

        tools = getattr(UsdShade, "UdimUtils", None)
        if tools is not None and _TILE.search(name) and tools.ResolveUdimPath(_TILE.sub("<UDIM>", name), layer):
            return True
        folder, last = os.path.split(self._place(name, layer))
        if folder not in self._folders:
            self.tick()
            self._folders[folder] = tuple(os.listdir(folder)) if os.path.isdir(folder) else ()
        parts = re.split("(%s|%s)" % (_TILE.pattern, _UV.pattern), last, flags=re.I)
        like = re.compile("".join(re.escape(p) if not i % 2 else r"u\d+_v\d+" if _UV.fullmatch(p) else r"\d{4}"
                                  for i, p in enumerate(parts)) + r"\Z", re.I if os.name == "nt" else 0)
        return any(like.match(f) for f in self._folders[folder])

    def named_by(self, attr: Any, sure: bool = True) -> Iterator[Lost]:
        """The files one attribute names and nobody finds."""
        from pxr import Sdf

        if attr.GetTypeName() not in (Sdf.ValueTypeNames.Asset, Sdf.ValueTypeNames.AssetArray):
            return
        value = attr.Get(self.when)
        if value is None:
            return
        layer = said_in(attr, self.when)
        for asset in [value] if isinstance(value, Sdf.AssetPath) else list(value):
            state = self.state(asset.path, asset.resolvedPath, layer)
            if state != FOUND:
                yield Lost(str(attr.GetPrim().GetPath()), asset.path, attr.GetName().removeprefix("inputs:"),
                           sure and state == GONE)

    # -- everything that names files -------------------------------------------------------------

    def of_material(self, path: str) -> List[Lost]:
        """Of the shaders that something reads: one left over beside the network doesn't render. Karma's own
        network has the last word; what only a preview or another renderer reads is a "maybe"."""
        from pxr import UsdShade

        by_context: Dict[str, list] = {}
        for output in UsdShade.Material(self.stage.GetPrimAtPath(path)).GetOutputs():
            sources = UsdShade.Utils.GetValueProducingAttributes(output, True)
            if sources:
                name = output.GetBaseName()
                by_context.setdefault(name.split(":")[0] if ":" in name else "", []).extend(sources)
        first = [c for c in by_context if c in _KARMA] or [c for c in by_context if not c] or list(by_context)
        found, told = [], set()
        for context in first + [c for c in by_context if c not in first]:
            for lost in self._behind(by_context[context], context in first):
                if lost.file not in told:
                    told.add(lost.file)
                    found.append(lost)
        return found

    def _behind(self, sources, sure) -> Iterator[Lost]:
        from pxr import UsdShade

        todo, met = [a.GetPrim() for a in sources], set()
        while todo:
            prim = todo.pop()
            if prim.GetPath() in met:
                continue
            met.add(prim.GetPath())
            self.tick()
            for given in UsdShade.ConnectableAPI(prim).GetInputs():
                for attr in UsdShade.Utils.GetValueProducingAttributes(given):
                    if UsdShade.Output.IsOutput(attr):
                        todo.append(attr.GetPrim())
                    else:
                        yield from self.named_by(attr, sure)

    def of_prim(self, prim: Any) -> List[Lost]:
        """Of a light, a light filter or a volume's field: whatever file it names itself."""
        self.tick()
        return [lost for attr in prim.GetAuthoredAttributes() for lost in self.named_by(attr)]

    def of_volume(self, prim: Any) -> List[Lost]:
        fields = [self.stage.GetPrimAtPath(p) for rel in prim.GetRelationships() if rel.GetName().startswith("field:")
                  for p in rel.GetForwardedTargets()]
        return [lost for field in fields if field for lost in self.of_prim(field)]

    def of_light(self, prim: Any) -> List[Lost]:
        filters = prim.GetRelationship("light:filters")
        targets = [self.stage.GetPrimAtPath(p) for p in filters.GetForwardedTargets()] if filters else []
        return [lost for p in [prim, *targets] if p for lost in self.of_prim(p)]

    def of_stage(self) -> Tuple[List[Lost], List[Tuple[str, str]]]:
        """``(files a reference, a payload or a sublayer names that aren't there, [(prim path, why it isn't read)])``."""
        lost, unread = [], []
        for error in self.stage.GetCompositionErrors():
            self.tick()
            path = re.search(r"<([^<>]*)>\s*$", str(error.rootSite))
            path = path.group(1) if path else ""
            kind, said = type(error).__name__, str(error)
            if path not in ("", "/") and not self._shown(path):
                continue
            named = re.search(r"(?:asset|sublayer) @+([^@]+)@", said)
            if kind in ("ErrorInvalidAssetPath", "ErrorInvalidSublayerPath") and named:
                file, prim = named.group(1), self.stage.GetPrimAtPath(path or "/")
                state, path = self.state(file), "" if path == "/" else path
                if state == FOUND:      # damaged, or of a kind that this build has no reader for
                    unread.append((path, "%s is there, but it can't be opened" % file))
                    continue
                lost.append(Lost(path, file, "sublayer" if "Sublayer" in kind else "reference",
                                 state == GONE and not _shades(prim)))
            elif kind != "ErrorMutedAssetPath" and path:
                unread.append((path, "what it brings in could not be put together"))
        return lost, unread

    def _shown(self, path) -> bool:
        from pxr import UsdGeom

        prim = self.stage.GetPrimAtPath(path)
        while prim and not prim.IsPseudoRoot():
            if not prim.IsActive() or prim.GetName().startswith("__"):
                return False
            image = UsdGeom.Imageable(prim)
            if image:
                return image.ComputeVisibility(self.when) != "invisible" and image.ComputePurpose() != "guide"
            prim = prim.GetParent()
        return True


def said_in(attr, when):
    """The layer that gives the attribute its value. A stronger one may say something else about it, as its color space."""
    return next((spec.layer for spec in attr.GetPropertyStack(when)
                 if spec.HasDefaultValue() or spec.layer.GetNumTimeSamplesForPath(spec.path)), None)


def _shades(prim) -> bool:
    """Whether it is part of a material, which may be one that nothing shown uses."""
    while prim and not prim.IsPseudoRoot():
        if prim.GetTypeName() in ("Material", "NodeGraph", "Shader"):
            return True
        prim = prim.GetParent()
    return False
