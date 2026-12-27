"""Which LOP sets this value on the stage, and which opinions lose.

Two ways of looking are held against each other. One reads the finished value after each node,
going up: the node where it becomes what it is now is the one that sets it. The other asks USD for
the opinions behind the value, strongest first. When they don't agree, the answer is "can't tell".

Asking an upstream LOP for its stage moves a downstream stage already in hand, so everything a
node says is copied into a ``Seen`` before the next node is asked.
"""
from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Optional, Tuple

from ..core import lens
from . import walk
from .facts import (CANNOT_TELL, CHANGED, CREATED, IMPORT, INSIDE, NEEDS_COOK, NOT_FOUND, OPAQUE,
                    PARTLY, PASSED, PROVEN, UNKNOWN, WIRE, Answer, Step)
from .trace import _answer, way_down, would_cook
from .why_graph import shipped

_log = logging.getLogger(__name__)
ATTR, REL, MATERIAL, TRANSFORM, VISIBILITY, PRIM = "attribute", "links", "material", "transform", \
    "visibility", "prim"
_KINDS = {"material": MATERIAL, "materials": MATERIAL, "shader": MATERIAL, "binding": MATERIAL,
          "material binding": MATERIAL, "material:binding": MATERIAL, "transform": TRANSFORM,
          "xform": TRANSFORM, "translate": TRANSFORM, "translation": TRANSFORM, "rotation": TRANSFORM,
          "rotate": TRANSFORM, "scale": TRANSFORM, "position": TRANSFORM, "placement": TRANSFORM,
          "visibility": VISIBILITY, "visible": VISIBILITY, "": PRIM, "prim": PRIM}
_FRIENDLY = {"cd": "primvars:displayColor", "color": "inputs:color", "temperature": "inputs:colorTemperature",
             "colortemperature": "inputs:colorTemperature", "uv": "primvars:st", "uvs": "primvars:st",
             "texture": "inputs:texture:file", "p": "points", "n": "normals", "cone": "inputs:shaping:cone:angle"}
# USD's names for what SOPs hold, for the way from a SOP Import into the geometry.
_TO_SOP = {"points": "P", "normals": "N", "primvars:displayColor": "Cd", "primvars:st": "uv",
           "primvars:displayOpacity": "Alpha", "velocities": "v", "widths": "width"}
# What they give at this frame may be what came in at another one.
_OTHER_TIME = {"timeshift", "cache", "retimeinstances"}
# They put prims somewhere else on the stage, or bring in prims from other inputs or stages.
_MOVERS = {"duplicate", "restructurescenegraph", "modifypaths", "relocate", "graftstages", "graftbranches",
           "copyproperty", "copytopoints", "pointinstancer", "extractinstances", "splitscene",
           "layerreplace", "componentmaterial", "componentoutput"}
# They make prims from geometry or objects.
_FROM_GEOMETRY = {"sopimport": "the geometry it names", "sopcreate": "the SOPs inside it",
                  "sopmodify": "the SOPs inside it", "componentgeometry": "the SOPs inside it",
                  "sceneimport": "the objects under /obj", "sopcrowdimport": "the geometry it names",
                  "sopimportapexscene": "the geometry it names"}


@dataclass(frozen=True)
class Ask:
    """A prim and what is asked about it."""
    prim: str
    kind: str
    name: str = ""                      # the property's own name, for ATTR and REL

    def __str__(self) -> str:
        return {ATTR: self.name, REL: self.name, MATERIAL: "the material", TRANSFORM: "the transform",
                VISIBILITY: "the visibility", PRIM: "the prim"}[self.kind]


@dataclass(frozen=True)
class Opinion:
    """One place that says something about the value."""
    key: Any
    text: str
    file: str = ""                      # the file on disk it stands in, "" when made in the scene
    path: str = ""                      # with the variant it sits in, as "/chair{look=red}.x"
    layer: str = field(default="", compare=False)       # which layer it stands in


@dataclass(frozen=True)
class Seen:
    """What one node's stage says, copied out."""
    state: str = "read"                 # "read", "uncooked" or "failed"
    why: str = ""
    there: bool = False                 # the prim is on the stage and active
    set: bool = False                   # some opinion gives the value; False: USD's own default
    key: Any = None                     # compares equal exactly when the values are equal
    text: str = ""
    opinions: Tuple[Opinion, ...] = ()
    rows: Any = field(default=None, compare=False)      # numpy, for arrays
    mm: Any = field(default=None, compare=False)        # a lens in millimetres, as its parameter holds it

    @property
    def read(self) -> bool:
        return self.state == "read"

    @property
    def mark(self) -> tuple:
        return (self.there, self.set, self.key)


# ------------------------------------------------------------------ reading a stage


def _key(value: Any) -> Tuple[Any, str, Any]:
    """(something to compare, in words, numbers for an array)"""
    import numpy as np  # noqa: PLC0415
    from pxr import Sdf  # noqa: PLC0415

    if value is None:
        return None, "nothing", None
    if isinstance(value, Sdf.ValueBlock):
        return "blocked", "blocked", None
    if isinstance(value, bool):
        return value, "on" if value else "off", None
    if isinstance(value, (int, float)):
        return float(value), _num(value), None
    if isinstance(value, (str, Sdf.Path)):
        return str(value), str(value), None
    if isinstance(value, Sdf.AssetPath):
        return value.path, value.path, None
    if type(value).__module__.endswith("Vt._vt") or type(value).__name__.endswith("Array"):
        try:
            rows = np.array(value)
        except Exception:  # noqa: BLE001 -- text and tokens
            _log.debug("trace: a value is compared as text", exc_info=True)
            rows = np.array([str(v) for v in value])
        if rows.dtype.kind == "O":
            rows = np.array([str(v) for v in value])
        if rows.dtype.kind in "US":
            names = sorted(set(rows.tolist()))
            return tuple(rows.tolist()), ", ".join(names[:3]) + (" ..." if len(names) > 3 else ""), None
        rows = rows.reshape(len(rows), -1)
        digest = hashlib.blake2b(rows.tobytes(), digest_size=16).hexdigest()
        return (rows.shape, digest), _range(rows), rows
    try:
        flat = tuple(float(x) for row in value for x in (row if hasattr(row, "__len__") else (row,)))
        return flat, ", ".join(_num(x) for x in flat[:4]) + (" ..." if len(flat) > 4 else ""), None
    except TypeError:
        return repr(value), str(value), None


def _num(x: Any) -> str:
    text = f"{float(x):.4g}"
    return "0" if text == "-0" else text


def _range(rows: Any) -> str:
    if not len(rows):
        return "empty"
    low, high = rows.min(axis=0), rows.max(axis=0)
    if (low == high).all():
        return ", ".join(_num(x) for x in low[:4]) + f" on all {len(rows):,}"
    return ", ".join(_num(a) if a == b else f"{_num(a)} to {_num(b)}" for a, b in zip(low[:4], high[:4]))


def _file_of(layer: Any) -> str:
    return "" if layer.anonymous else (layer.realPath or layer.identifier)


def _opinions(prop: Any, time: Any, wired: bool = False) -> Tuple[Opinion, ...]:
    """The property's opinions, strongest first, leaving out specs that say nothing. ``wired``: only
    what the specs say about where the attribute is connected to."""
    from pxr import Sdf  # noqa: PLC0415

    found = []
    for spec in prop.GetPropertyStack(time):
        if wired:
            if not spec.HasInfo("connectionPaths"):
                continue
            key, text = _fed(spec.connectionPathList.GetAddedOrExplicitItems())
        elif isinstance(spec, Sdf.RelationshipSpec):
            if not spec.HasInfo("targetPaths"):
                continue
            targets = tuple(str(p) for p in spec.targetPathList.GetAddedOrExplicitItems())
            key, text = targets, ", ".join(targets) or "nothing"
        else:
            times = spec.layer.ListTimeSamplesForPath(spec.path)
            if times:
                key, text = ("animated", tuple(times)), f"{len(times)} keys over time"
            elif spec.HasInfo("default"):
                key, text, _ = _key(spec.default)
            else:
                continue
        found.append(Opinion(key, text, _file_of(spec.layer), str(spec.path),
                             spec.layer.identifier))
    return tuple(found)


def _fed(paths: Any) -> Tuple[tuple, str]:
    names = tuple(str(p) for p in paths)
    return ("fed", names), "fed by " + ", ".join(names) if names else "not connected"


def _hiders(prim: Any, time: Any) -> List[Any]:
    """The visibility settings that hide this prim, from the top of the stage down to its own."""
    from pxr import UsdGeom  # noqa: PLC0415

    found = []
    while prim and not prim.IsPseudoRoot():
        attr = UsdGeom.Imageable(prim).GetVisibilityAttr() if prim.IsA(UsdGeom.Imageable) else None
        if attr and attr.Get(time) == "invisible":
            found.insert(0, attr)
        prim = prim.GetParent()
    return found


def _transform_text(matrix: Any) -> str:
    from pxr import Gf  # noqa: PLC0415

    parts = Gf.Transform(matrix)
    move, scale = parts.GetTranslation(), parts.GetScale()
    turn = parts.GetRotation()
    said = ["at " + ", ".join(_num(round(x, 6)) for x in move)]
    if abs(turn.angle) > 1e-4:
        said.append(f"turned {_num(turn.angle)} degrees")
    if any(abs(x - 1) > 1e-6 for x in scale):
        said.append("scaled " + ", ".join(_num(x) for x in scale))
    return ", ".join(said)


def look(stage: Any, ask: Ask, frame: float) -> Seen:
    """Everything one question needs from a stage, copied out."""
    from pxr import Usd, UsdGeom, UsdShade  # noqa: PLC0415

    prim, time = stage.GetPrimAtPath(ask.prim), Usd.TimeCode(frame)
    if not prim or not prim.IsActive() or not prim.IsDefined():
        why = "" if not prim else "it is switched off (inactive)" if not prim.IsActive() else \
            "it is only an edit on a prim that nothing defines"
        return Seen(why=why)
    if ask.kind == PRIM:
        return Seen(there=True, set=True, key=str(prim.GetTypeName()),
                    text=str(prim.GetTypeName()) or "a prim")
    if ask.kind == TRANSFORM:
        matrix = UsdGeom.Imageable(prim).ComputeLocalToWorldTransform(time)
        key = tuple(round(x, 9) for row in matrix for x in row)
        return Seen(there=True, set=True, key=key, text=_transform_text(matrix))
    if ask.kind == VISIBILITY:
        shown = str(UsdGeom.Imageable(prim).ComputeVisibility(time))
        by = [str(a.GetPrim().GetPath()) for a in _hiders(prim, time)] if shown == "invisible" else []
        text = "visible" if shown != "invisible" else "hidden" if by in ([], [ask.prim]) else \
            "hidden by " + " and ".join(by)
        return Seen(there=True, set=True, key=(shown, *by), text=text)
    if ask.kind == MATERIAL:
        material, rel = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial(UsdShade.Tokens.full)
        if not material:
            return Seen(there=True, text="no material")
        path = str(material.GetPath())
        return Seen(there=True, set=True, key=(path, str(rel.GetPath()) if rel else ""), text=path,
                    opinions=_opinions(rel, time) if rel else ())
    if ask.kind == REL:
        rel = prim.GetRelationship(ask.name)
        targets = tuple(str(p) for p in rel.GetTargets()) if rel else ()
        return Seen(there=True, set=bool(rel) and rel.HasAuthoredTargets(), key=targets,
                    text=", ".join(targets) or "nothing", opinions=_opinions(rel, time) if rel else ())
    attr = prim.GetAttribute(ask.name)
    if not attr:
        return Seen(there=True, text="not set")
    wires = attr.GetConnections()
    if wires:                           # whatever number stands there too isn't used
        key, text = _fed(wires)
        return Seen(there=True, set=True, key=key, text=text, opinions=_opinions(attr, time, wired=True))
    value = attr.Get(time)
    key, text, rows = _key(value)
    mm = lens.millimetres(prim, ask.name, value, time)
    if mm is not None:
        text = f"{_num(mm)} mm"
    opinions = _opinions(attr, time)
    if mm is not None:
        opinions = tuple(o if (one := lens.millimetres(prim, ask.name, o.key, time)) is None
                         else replace(o, text=f"{_num(one)} mm") for o in opinions)
    blocked = bool(opinions) and opinions[0].key == "blocked"
    if blocked:
        text = f"blocked, so it falls back to {text}"
    return Seen(there=True, set=bool(attr.HasAuthoredValue()) or blocked, key=("blocked", key) if blocked else key,
                text=text, opinions=opinions, rows=rows, mm=mm)


# ------------------------------------------------------------------ what was asked


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def parse(what: str) -> Tuple[str, str]:
    """(prim path or "", property as typed) from "/lights/key.inputs:exposure", "/lights/key exposure",
    "exposure on /lights/key"."""
    found = re.search(r"/[A-Za-z_][\w/]*", what)
    if not found:
        return "", what.strip(" .")
    prim, rest = found.group(0).rstrip("/"), what[found.end():]
    if rest.startswith("."):
        return prim, rest[1:].strip()
    words = (what[:found.start()] + " " + rest).split()
    return prim, " ".join(w for w in words if w.lower() not in ("on", "of", "for", "the", "at"))


def _property(prim: Any, text: str) -> Tuple[Optional[Ask], List[str]]:
    """The property ``text`` means on this prim, or None with the names that come close."""
    path = str(prim.GetPath())
    kind = _KINDS.get(text.lower())
    if kind is not None:
        return Ask(path, kind), []
    names = list(prim.GetPropertyNames())
    wanted = _squash(text)
    if f"inputs:{text}" in names and _is_light(prim):       # lights read this one, not an older plain "exposure"
        return Ask(path, ATTR, f"inputs:{text}"), []
    for tries in ([n for n in names if n == text],
                  [n for n in names if n == _FRIENDLY.get(wanted)],
                  [n for n in names if _squash(n) in (wanted, "inputs" + wanted, "primvars" + wanted)],
                  [n for n in names if _squash(n.rsplit(":", 1)[-1]) == wanted],
                  [n for n in names if wanted == "color" and n == "primvars:displayColor"]):
        if len(tries) == 1:
            kind = ATTR if prim.GetAttribute(tries[0]) else REL
            return Ask(path, kind, tries[0]), []
        if tries:
            return None, tries
    return None, [n for n in names if wanted and wanted in _squash(n)][:8]


def _is_light(prim: Any) -> bool:
    from pxr import UsdLux  # noqa: PLC0415

    return prim.HasAPI(UsdLux.LightAPI)


def _inherited(prim: Any, text: str) -> Tuple[Optional[Ask], List[str]]:
    """A primvar a parent holds for the prims below it, when the prim has no value of its own."""
    from pxr import UsdGeom  # noqa: PLC0415

    name = "primvars:displayColor" if text.lower() == "color" else _FRIENDLY.get(_squash(text), text)
    for full in (name, "primvars:" + name):
        own = prim.GetAttribute(full)
        if not full.startswith("primvars:") or full == "primvars:" or (own and own.HasAuthoredValue()):
            continue
        found = UsdGeom.PrimvarsAPI(prim).FindPrimvarWithInheritance(full)
        if found and found.HasAuthoredValue():
            home = str(found.GetAttr().GetPrim().GetPath())
            return Ask(home, ATTR, full), [f"{prim.GetPath()} has no {full} of its own. It takes the one of "
                                           f"its parent {home}, so this answer is about that."]
    return None, []


_MOST = 300_000                         # primitives looked through for one name


class TooBig(Exception):
    """The stage was not looked through to the end. Its text says so, and what to type instead."""


def _having(prims: Any, text: str, meter: walk.Meter) -> List[Ask]:
    """What ``text`` means on each of these prims that has it. A stage has few kinds of prims and many of
    each, so a list of names is only looked at once."""
    hits: List[Ask] = []
    known: Dict[tuple, bool] = {}
    try:
        for count, prim in enumerate(meter.each(prims)):
            if count >= _MOST:
                raise walk.OverBudget(f"more than {_MOST:,} primitives")
            kind = (tuple(prim.GetPropertyNames()), _is_light(prim))
            if known.get(kind) is False:
                continue
            ask, _ = _property(prim, text)
            known[kind] = ask is not None
            if ask is not None:
                hits.append(ask)
    except walk.OverBudget as limit:
        some = f" {hits[0].prim} has it, and others may too." if hits else ""
        raise TooBig(f"The stage was not looked through to the end for {text} ({limit}).{some} Name the "
                     f"primitive, as /lights/key {text}.") from None
    return hits


def _left_out(stage: Any, path: str) -> List[str]:
    """What this stage leaves out, and so isn't part of any answer."""
    found = []
    muted = walk.ask(stage, "GetMutedLayers", ()) or ()
    if muted:
        found.append(f"{len(muted)} layer{'s are' if len(muted) > 1 else ' is'} muted, so nothing in "
                     f"{'them' if len(muted) > 1 else 'it'} counts: {', '.join(muted[:3])}.")
    from pxr import Sdf  # noqa: PLC0415

    at = Sdf.Path(path) if path else None
    while at and at != Sdf.Path.absoluteRootPath:
        prim = stage.GetPrimAtPath(at)
        if prim and prim.HasPayload() and not prim.IsLoaded():
            found.append(f"The payload of {at} is not loaded, so what it holds couldn't be read.")
        at = at.GetParentPath()
    return found


def _remarks(stage: Any, ask: Ask, meter: walk.Meter) -> List[str]:
    """What the finished stage adds to the answer: where a binding stands, and what the prims below have."""
    from pxr import Usd, UsdShade  # noqa: PLC0415

    prim = stage.GetPrimAtPath(ask.prim)
    if not prim:
        return []
    if ask.kind == ATTR and _is_light(prim) and ask.name.startswith("inputs:"):
        plain = prim.GetAttribute(ask.name[7:])
        if plain and plain.HasAuthoredValue():
            return [f"{ask.prim} also has a plain {ask.name[7:]}, an older name. This answer is about {ask.name}."]
    if ask.kind != MATERIAL:
        return []
    found = []
    _material, rel = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial(UsdShade.Tokens.full)
    home = str(rel.GetPrim().GetPath()) if rel else ask.prim
    if home != ask.prim:
        found.append(f"The material is bound on {home}, a parent of {ask.prim}.")
    own = []
    try:
        for count, below in enumerate(meter.each(Usd.PrimRange(prim, Usd.TraverseInstanceProxies()))):
            if count >= _MOST:
                raise walk.OverBudget(f"more than {_MOST:,} primitives")
            if below != prim and any(r.GetName().startswith("material:binding") and r.GetTargets()
                                     for r in below.GetRelationships()):
                own.append(str(below.GetPath()))
                if len(own) > 3:
                    break
    except walk.OverBudget as limit:
        found.append(f"Not every prim below it was looked at for a material of its own ({limit}).")
    if own:
        found.append(f"Some prims below it have a material bound on themselves: {', '.join(own[:3])}"
                     f"{' ...' if len(own) > 3 else ''}.")
    return found


def _of_material(stage: Any, prim: Any, text: str, meter: walk.Meter) -> Optional[Tuple[Ask, List[str]]]:
    """"/chair base color" is about the material /chair wears."""
    from pxr import UsdShade  # noqa: PLC0415

    material, _rel = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial(UsdShade.Tokens.full)
    if not material or material.GetPrim() == prim:
        return None
    home = str(material.GetPath())
    ask, notes = settle(stage, f"{home} {text}", meter)
    return None if ask is None else (ask, [f"{prim.GetPath()} wears the material {home}, so this is about that.", *notes])


def settle(stage: Any, what: str, meter: walk.Meter) -> Tuple[Optional[Ask], List[str]]:
    """(what to follow, remarks). Without a prim, the one prim on the stage that has it. Raises ``TooBig``
    when that takes a look at more prims than one question may."""
    from pxr import Usd  # noqa: PLC0415

    path, text = parse(what)
    if path:
        prim = stage.GetPrimAtPath(path)
        if not prim:
            return None, []
        ask, close = _property(prim, text)
        if text and (ask is None or ask.kind == ATTR):
            above, remark = _inherited(prim, ask.name if ask else text)
            if above is not None:
                return above, remark
        if ask is None and prim.GetTypeName() == "Material":    # the value sits on a shader inside
            hits = _having((p for p in Usd.PrimRange(prim, Usd.TraverseInstanceProxies()) if p != prim), text, meter)
            if len(hits) == 1:
                return hits[0], [f"{hits[0].name} is on {hits[0].prim}."]
            close = close or [f"{a.prim}.{a.name}" for a in hits]
        if ask is None and text:
            found = _of_material(stage, prim, text, meter)
            if found is not None:
                return found
        if ask is None:
            return None, [f"{path} has no property {text}." + (f" Close: {', '.join(close)}." if close else "")]
        return ask, []
    if not text or _KINDS.get(text.lower()) is not None:
        return None, ["Which prim? Give its path, as /lights/key."]
    hits = _having(stage.Traverse(Usd.TraverseInstanceProxies()), text, meter)
    if len(hits) == 1:
        return hits[0], [f"Only {hits[0].prim} has {hits[0].name}."]
    if hits:
        some = ", ".join(a.prim for a in hits[:6])
        return None, [f"{len(hits)} prims have {text}: {some}{' ...' if len(hits) > 6 else ''}. Which one?"]
    return None, [f"No prim on the stage has {text}."]


# ------------------------------------------------------------------ the way up


@dataclass
class Trail:
    steps: List[Step] = field(default_factory=list)     # nearest first while it is built
    loses: List[Step] = field(default_factory=list)
    passed: int = 0
    whole: bool = True
    setter: str = ""                                    # the node that sets the value as it is


class LopTrace:
    def __init__(self, meter: walk.Meter, hou: Any):
        self.meter, self.hou = meter, hou
        self.frame = float(walk.ask(hou, "frame", 1.0))
        self.notes: List[str] = []
        self.through: Dict[str, Any] = {}       # subnets and assets the way goes into
        self._seen: Dict[tuple, Seen] = {}
        self._cooks: Dict[str, tuple] = {}

    # -- reading ---------------------------------------------------------------------------------
    def current(self, node: Any, asked_by_clean: bool = False) -> bool:
        if self.meter.budget.cook or walk.cooked(node):
            return True
        if walk.type_name(node) not in walk.ALWAYS_DIRTY:
            return False
        return asked_by_clean or walk.held_below(node)

    def stage(self, node: Any, output: int) -> Any:
        """The node's stage now. Only good until another node is asked for its own."""
        self._cooks.setdefault(node.path(), (node, walk.ask(node, "cookCount", 0) or 0))
        return node.stage(output_index=output) if output else node.stage()

    def see(self, node: Any, output: int, ask: Ask, below_clean: bool = False) -> Seen:
        key = (node.path(), output, ask)
        if key not in self._seen:
            self.meter.look(node)
            if not self.current(node, below_clean):
                self._seen[key] = Seen("uncooked", "Houdini would have to cook it first")
            else:
                try:
                    stage = self.stage(node, output)
                    seen = look(stage, ask, self.frame) if stage is not None else \
                        Seen("failed", walk.no_result(node, self.meter))
                    if seen.rows is not None:
                        self.meter.values(int(seen.rows.size))
                except walk.OverBudget:
                    raise
                except Exception as error:  # noqa: BLE001 -- hou and pxr errors alike
                    _log.debug("trace: %s could not be read", node.path(), exc_info=True)
                    seen = Seen("failed", walk.no_result(node, self.meter, error))
                self._seen[key] = seen
        return self._seen[key]

    def recooked(self) -> List[str]:
        return sorted(p for p, (n, was) in self._cooks.items() if (walk.ask(n, "cookCount", 0) or 0) > was)

    # -- following --------------------------------------------------------------------------------
    def follow(self, node: Any, output: int, ask: Ask) -> Trail:
        trail, via, seen = Trail(), WIRE, set()
        while True:
            key = (node.path(), output)
            if key in seen:
                self.meter.skip(node.path(), "the links lead back to it")
                trail.whole = False
                return trail
            seen.add(key)
            shown = len(trail.steps)
            try:
                go = self._node(node, output, ask, trail, via)
            except walk.OverBudget as limit:
                self.meter.skip(node.path(), f"stopped here: {limit}")
                self._add(trail, node, None, CANNOT_TELL, f"The question reached its limit here: {limit}.", via)
                trail.whole = False
                return trail
            if go is None:
                return trail
            node, output, hop = go
            if len(trail.steps) > shown:        # the way in is told on the next step shown
                via = WIRE
            via = hop if hop != WIRE else via

    def _add(self, trail, node, here: Optional[Seen], did, proof, via, before="", setting="", front=False) -> Step:
        step = Step(path=node.path(), type=walk.type_name(node), label=walk.label(node), did=did, proof=proof,
                    value=here.text if here else "", before=before, via=via, setting=setting,
                    locked=walk.locked(node), placed=walk.placed(node))
        trail.steps.append(step)
        if not trail.setter and (did in (CREATED, CHANGED, OPAQUE) or front):
            trail.setter = step.path
        return step

    def _stop(self, trail, node, here, why, via, did=CANNOT_TELL) -> None:
        self.meter.skip(node.path(), why)
        self._add(trail, node, here, did, why[0].upper() + why[1:] + ".", via)
        trail.whole = False

    def _node(self, node, output, ask, trail, via):
        """What one node did. Gives the next (node, output, how) or None at the end."""
        here = self.see(node, output, ask, below_clean=True)
        if not here.read:
            return self._stop(trail, node, None, f"it couldn't be read: {here.why}", via)
        if not here.there:
            return self._stop(trail, node, here, f"{ask.prim} is not on its stage", via)
        feeds = [f for f in walk.inputs(node) if f.node is not None]
        name = walk.type_name(node)
        if walk.bypassed(node):
            feeds = feeds[:1]
        elif feeds and self._reads_disk(node, here, ask, feeds, trail):
            return self._from_disk(node, here, ask, feeds, trail, via)
        elif name == "fetch":
            links, missing = walk.imports(node)
            if len(links) == 1 and not missing:
                target = links[0].node
                if self.see(target, 0, ask, True).mark == here.mark:
                    trail.passed += 1
                    return target, 0, IMPORT
            return self._stop(trail, node, here, "what it fetches couldn't be followed", via)
        elif name == "switch":
            return self._switch(node, here, ask, feeds, trail, via)
        elif name == "merge" and len(feeds) > 1:
            return self._merge(node, here, ask, feeds, trail, via)
        elif walk.is_container(node, self.hou) and not walk.block_kind(node):
            inner = walk.result(node, output, self.hou)
            inside = self.see(inner.node, inner.output, ask, True) if inner.node is not None else None
            if inside is not None and inside.read and inside.mark == here.mark:
                self.through[node.path()] = node
                return inner.node, inner.output, INSIDE
            why = inner.why or (inside.why if inside and not inside.read else "") or \
                "its inner result is not what comes out of it"
            self.notes.append(f"The inside of {node.path()} couldn't be followed: {why}.")
            on = self._plain(node, here, ask, feeds, trail, via)
            if not shipped(node):
                trail.whole = False                 # it is made in there, or could be set again there
            return on
        return self._plain(node, here, ask, feeds, trail, via)

    # -- caches ---------------------------------------------------------------------------------------
    def _reads_disk(self, node, here: Seen, ask: Ask, feeds, trail) -> bool:
        """Whether the value may come out of a file this node loads. A node that loads only a part
        of what it gives lets the rest through, and then the edits behind the value are the same."""
        disk = walk.disk(node)
        if disk.on is not None or walk.is_container(node, self.hou):
            return bool(disk.on)
        above = self.see(feeds[0].node, feeds[0].output, ask, True)
        if not (above.read and above.mark == here.mark and here.opinions and here.opinions == above.opinions):
            return True
        if [o.layer for o in here.opinions] != [o.layer for o in above.opinions]:
            trail.whole = False         # the same edits in another layer: copied on, or loaded
            self.meter.skip(node.path(), f"{disk.why}. The value is the same before and after it")
        return False

    def _from_disk(self, node, here, ask, feeds, trail, via) -> None:
        """The file is where the value comes from, whatever is wired in holds."""
        disk = walk.disk(node)
        if disk.on is None:
            return self._stop(trail, node, here, f"{disk.why}. What is wired in wasn't followed", via)
        self._add(trail, node, here, CREATED, disk.says, via, setting=disk.held or disk.parm)
        self.notes += disk.notes(node, feeds[0].node)
        return None

    # -- an ordinary node ---------------------------------------------------------------------------
    def _plain(self, node, here: Seen, ask: Ask, feeds, trail: Trail, via):
        outs = [(f, self.see(f.node, f.output, ask, True)) for f in feeds]
        for feed, seen in outs:
            if not seen.read:
                self.meter.skip(feed.node.path(), seen.why)
        main = next(((f, s) for f, s in outs if f.index == 0), None)
        if main is None or main[0] is None:
            others = [(f, s) for f, s in outs if s.read and s.there and s.mark == here.mark]
            if others:
                return self._stop(trail, node, here, "it is only on a side input, and how it got here "
                                                     "can't be told", via)
            return self._sets(node, here, Seen(), ask, trail, via, None, feeds)
        feed, above = main
        if not above.read:
            return self._stop(trail, node, here, f"input {feed.index + 1} couldn't be read: {above.why}", via)
        if above.mark == here.mark:
            if not self._silent(node, here, above, ask, trail, via):
                return None
            return feed.node, feed.output, WIRE
        brought = [f for f, s in outs if f.index and s.read and s.mark == here.mark and s.set]
        if len(brought) == 1 and not (above.there and above.set):
            trail.passed += 1
            return brought[0].node, brought[0].output, WIRE
        if brought:
            return self._stop(trail, node, here, "the value is also on another input, and which one won "
                                                 "can't be told", via)
        return self._sets(node, here, above, ask, trail, via, feed, feeds)

    def _sets(self, node, here, above, ask, trail, via, feed, feeds):
        """The value is different after this node than before it: this node is why."""
        if ask.kind == ATTR and here.opinions and not self._agree(here):
            return self._stop(trail, node, here, "the value on the stage and the edit that should win "
                                                 "don't agree here", via)
        sop = self._from_sops(node, here, ask)
        if sop is not None and not (above.there and above.set):
            steps, whole, proof = sop
            self._add(trail, node, here, PASSED if steps else CREATED, proof, via, front=True)
            trail.steps += steps[::-1]
            trail.whole = trail.whole and whole
            return None
        kind = walk.type_name(node)
        if kind in _OTHER_TIME and feeds:
            return self._stop(trail, node, here, "it can give the stage of another frame, and only this frame was "
                                                 f"read. Where {ask} was set above it wasn't followed", via, OPAQUE)
        moved = self._from_another_place(node, here, ask, trail, via, feeds)
        if moved:
            return None
        fresh = not above.there or (not above.set and ask.kind not in (TRANSFORM, VISIBILITY))
        top = here.opinions[0] if here.opinions else None
        new = top is not None and top not in above.opinions
        if not above.there:
            proof = f"{ask.prim} is on the stage after this node and not before it" + \
                (", with this value." if ask.kind == ATTR else ".")
        elif not here.set:
            proof = f"{_cap(ask)} had a value before this node and has none after it."
        elif fresh:
            proof = f"{_cap(ask)} is set after this node and not before it."
        else:
            proof = f"{_cap(ask)} was read before and after this node, and it differs."
        if new and top.file:
            proof += f" The value is written in the file {top.file}."
            self.notes.append("What wrote the value into the file is not in this scene.")
        variant = re.search(r"\{([^={}]+)=([^{}]*)\}", top.path) if new else None
        if variant:
            proof += f" It sits in the {variant.group(1)} variant {variant.group(2)}."
        kind_here = here.key[0] if isinstance(here.key, tuple) and here.key else None
        if kind_here == "blocked":
            proof += " This node blocks the value."
        if walk.block_kind(node):
            self._add(trail, node, here, OPAQUE, proof + " It is a loop, taken as one step.", via, before=above.text)
        elif self._from_shaders(node, here, ask, CREATED if fresh else CHANGED, trail, via):
            pass
        else:
            self._add(trail, node, here, CREATED if fresh else CHANGED, proof, via,
                      before=above.text if not fresh else "", setting=self._setting(node, here, ask))
            unsure = self._unsure_origin(kind, here, ask, new, feeds, sop is None)
            if unsure:
                self.meter.skip(node.path(), unsure)
                trail.whole = False
        if fresh or feed is None:
            return None
        return feed.node, feed.output, WIRE

    def _from_shaders(self, node, here: Seen, ask: Ask, did: str, trail, via) -> bool:
        """The library writes what the shader nodes inside it hold, so the answer is one of those."""
        from . import trace_shader  # noqa: PLC0415

        if ask.kind != ATTR or not here.set or not ask.name.startswith("inputs:") or \
                not trace_shader.holds_shaders(node):
            return False
        made = trace_shader.from_library(node, ask.prim, ask.name[7:], here.key, did, self.meter, self.hou)
        if isinstance(made, str):
            self.meter.skip(node.path(), made)
            trail.whole = False         # the library is right, and it isn't where the number is
            return False
        steps, through, whole = made
        self.through.update(through)
        self._add(trail, node, here, PASSED, f"It puts its shaders on the stage. {ask.prim} is one of them.", via,
                  front=True)
        trail.steps += steps[::-1]
        trail.whole = trail.whole and whole
        return True

    def _from_another_place(self, node, here, ask, trail, via, feeds) -> bool:
        """The winning opinion stands at another place on the stage, and that place came in on an input:
        the node put it here, and the way goes on there. Only for the very same layer and place."""
        if ask.kind != ATTR or not here.opinions or here.opinions[0].file:
            return False
        top = here.opinions[0]
        place = _place(top.path)
        for feed in feeds:
            source = Ask(place, ATTR, ask.name)
            if place == ask.prim and feed.index == 0:
                continue
            seen = self.see(feed.node, feed.output, source, True)
            if not (seen.read and seen.opinions and (seen.opinions[0].layer, seen.opinions[0].path)
                    == (top.layer, top.path) and seen.key == here.key):
                continue
            self._add(trail, node, here, PASSED, f"It brings {place} here as {ask.prim}. The value is set there.", via)
            above = self.follow(feed.node, feed.output, source)
            trail.steps += above.steps
            trail.loses += above.loses
            trail.passed += above.passed
            trail.whole = trail.whole and above.whole
            trail.setter = trail.setter or above.setter
            return True
        return False

    def _unsure_origin(self, kind, here, ask, new, feeds, not_from_sops) -> str:
        """Why a value that is new after this node may still have been set somewhere else, or ""."""
        if any(f.index for f in feeds):
            return "it has other inputs too, and what it took from them wasn't followed"
        if kind in _FROM_GEOMETRY and not_from_sops and ask.kind != PRIM:
            return f"whether this comes from {_FROM_GEOMETRY[kind]} or from its own settings wasn't followed"
        if kind in _MOVERS:
            return "it can bring in prims from another place, and whether the value was set there first wasn't followed"
        top = here.opinions[0] if here.opinions else None
        if ask.kind == ATTR and new and not top.file and _place(top.path) != ask.prim and feeds:
            before = self.see(feeds[0].node, feeds[0].output, Ask(_place(top.path), ATTR, ask.name), True)
            if before.read and before.set and before.key == here.key:
                return f"the value stands on {_place(top.path)}, which had it before this node"
        return ""

    @staticmethod
    def _agree(here: Seen) -> bool:
        top = here.opinions[0].key
        if isinstance(top, tuple) and top and top[0] == "animated":
            return True
        if top == "blocked":
            return isinstance(here.key, tuple) and bool(here.key) and here.key[0] == "blocked"
        return top == here.key

    def _silent(self, node, here, above, ask, trail, via) -> bool:
        """The value is the same before and after. The node may still have written it. False when
        that can't be told and the trace has to end here."""
        now, was = here.opinions, above.opinions
        setting = self._setting(node, here, ask)
        more = len(now) > len(was)
        writes = bool(setting) and self._targets(node, ask)
        on_top = False
        if more and was and now[1:] == was:
            # One more opinion with the same number. The numbers don't say whether it came in over
            # the old one or under it; the layers they stand in do.
            layers, before = [o.layer for o in now], [o.layer for o in was]
            on_top = layers[1:] == before and layers[0] not in before
            if not on_top and not writes and layers[0] != before[0]:
                self._stop(trail, node, here, "it adds the same value once more, and whether that is over "
                                              "the one that comes in or under it can't be told", via)
                return False
        if on_top or (writes and not (more and now[1:] != was)):
            self._add(trail, node, here, PASSED, "It writes the same value again, over the one that comes "
                      "in. This is the one to change.", via, setting=setting, front=True)
            return True
        trail.passed += 1
        if more:
            fresh = [o for o in now if o not in was] or [now[0]]
            trail.loses.append(Step(node.path(), walk.type_name(node), walk.label(node), CREATED,
                                    "It writes this value too, and another one wins over it.", value=fresh[0].text,
                                    setting="", locked=walk.locked(node), placed=walk.placed(node)))
        elif walk.type_name(node) in ("pythonscript", "attribwrangle") and ask.kind in (ATTR, MATERIAL) \
                and not walk.bypassed(node) and self._may_target(node, ask) and not self._elsewhere(node, now, was):
            trail.whole = False
            self.notes.append(f"{node.path()} also edits {ask.prim} with code. If it writes the same value, "
                              "that can't be seen." if self._targets(node, ask) else
                              f"{node.path()} runs code, and Houdini doesn't list what code edits. If it writes "
                              "the same value, that can't be seen.")
        return True

    def _elsewhere(self, node, now, was) -> bool:
        """Whether the opinion that wins stands in a layer this node doesn't edit, so that it can't
        have written it. Nodes often share one layer, and then a second writing leaves no mark."""
        if not now or [o.layer for o in now] != [o.layer for o in was]:
            return not now
        self.stage(node, 0)
        layer = walk.ask(node, "activeLayer")
        return layer is not None and layer.identifier != now[0].layer

    def _targets(self, node, ask) -> bool:
        """Whether the node says this prim is one it edits."""
        if str(walk.ask(node.parm("primpath"), "evalAsString", "")) == ask.prim:
            return True
        return any(str(p) == ask.prim for p in walk.ask(node, "lastModifiedPrims", ()) or ())

    def _may_target(self, node, ask) -> bool:
        """Whether code may edit this prim. Houdini lists no prims for a Python LOP (measured, 22.0.508), so an
        empty list shows nothing, unless the code calls nothing that could write."""
        if self._targets(node, ask):
            return True
        if walk.ask(node, "lastModifiedPrims", ()) or walk.type_name(node) != "pythonscript":
            return False
        text = walk.ask(node.parm("python"), "unexpandedString")
        return text is None or _may_write(str(text), ask)

    # -- several inputs ----------------------------------------------------------------------------------
    def _switch(self, node, here, ask, feeds, trail, via):
        outs = [(f, self.see(f.node, f.output, ask, True)) for f in feeds]
        choice = walk.chosen_input(node)
        like = [f for f, s in outs if s.read and s.mark == here.mark and s.opinions == here.opinions]
        if choice is not None and choice.index is not None:
            pick = next((f for f in like if f.index == choice.index), None)
        else:
            pick = like[0] if len(like) == 1 and all(s.read for _, s in outs) else None
        if pick is None:
            return self._stop(trail, node, here, "which input it takes can't be told from the values", via)
        trail.passed += 1
        return pick.node, pick.output, WIRE

    def _merge(self, node, here, ask, feeds, trail, via):
        outs = [(f, self.see(f.node, f.output, ask, True)) for f in feeds]
        for feed, seen in outs:
            if not seen.read:
                self.meter.skip(feed.node.path(), seen.why)
        if any(not s.read for _, s in outs):
            return self._stop(trail, node, here, "one of its inputs couldn't be read", via)
        having = [(f, s) for f, s in outs if s.there and (s.set or ask.kind == ATTR and not here.set)]
        like = [(f, s) for f, s in having if s.mark == here.mark]
        if not like:
            return self._stop(trail, node, here, "what it joins doesn't give this value on any one input", via)
        if len(having) == 1:
            trail.passed += 1
            return like[0][0].node, like[0][0].output, WIRE
        found = [self.follow(f.node, f.output, ask) for f, _ in like]
        first = found[0]
        if any(t.setter != first.setter or not t.setter for t in found):
            some = " and ".join(sorted({t.setter or "one that couldn't be told" for t in found}))
            return self._stop(trail, node, here, "more than one branch sets this same value, and which one "
                                                 f"wins can't be told: {some}", via)
        chain = {s.path for t in found for s in t.steps}
        for feed, seen in having:
            if seen.mark == here.mark:
                continue
            other = self.follow(feed.node, feed.output, ask)
            loser = next((s for s in other.steps if s.path == other.setter), None)
            if loser is not None and loser.path not in chain:
                trail.loses.append(loser)
        self._add(trail, node, here, PASSED, f"{len(having)} branches have {ask}, and the one through "
                  f"input {like[0][0].index + 1} wins.", via)
        trail.steps += first.steps
        trail.loses += first.loses
        trail.passed += first.passed
        trail.whole = trail.whole and all(t.whole for t in found)
        trail.setter = trail.setter or first.setter        # a node further down may have set it over
        return None

    # -- into the geometry -----------------------------------------------------------------------------------
    def _from_sops(self, node, here: Seen, ask: Ask):
        """(steps in the SOPs origin first, whether they reach it, proof) for a value a SOP Import
        brought in, or None when it isn't one."""
        if walk.type_name(node) != "sopimport" or ask.kind != ATTR or here.rows is None:
            return None
        links, _missing = walk.imports(node)
        name = _TO_SOP.get(ask.name) or (ask.name.split(":", 1)[1] if ask.name.startswith("primvars:") else "")
        if not links or not name:
            return None
        from . import trace_sop, trace_values as tv  # noqa: PLC0415

        target = links[0].node
        if walk.category(target) == "Object":
            inner = walk.result(target, 0, self.hou)
            if inner.node is None:
                return None
            target = inner.node
        reader = tv.Reader(self.meter, self.hou, self.meter.budget.cook)
        for cls in tv.CLASSES:
            want = tv.Want(name, cls)
            out = reader.out(target, 0, want)
            if not out.read:
                self.meter.skip(target.path(), out.why)
                return [], False, f"It brings in the geometry of {target.path()}, which couldn't be read."
            if out.carries and not out.values.text and _drawn(here.rows, out.values.rows):
                engine = trace_sop.SopTrace(reader, self.meter, self.hou)
                trail = engine.follow(target, 0, want)
                self.notes += engine.notes
                self.through.update(engine.through)
                steps = trail.steps
                if steps:
                    steps = steps[:-1] + [trace_sop._with(steps[-1], via=IMPORT)]
                return steps, trail.whole, f"It brings in the geometry of {target.path()}, and the values " \
                                           f"are the {name} there."
        self.meter.skip(target.path(), f"its {name} is not what came into the stage")
        return [], False, f"It brings in the geometry of {target.path()}, and no {name} there has these values."

    # -- settings ---------------------------------------------------------------------------------------------
    def _setting(self, node, here: Seen, ask: Ask) -> str:
        """The parameter that holds the value, when its number is the value on the stage."""
        if walk.bypassed(node) or not here.set:
            return ""
        if ask.kind == MATERIAL:
            hits = []
            for i in range(1, 1 + int(walk.ask(node.parm("nummaterials"), "eval", 0) or 0)):
                parm = node.parm(f"matspecpath{i}")
                if parm is not None and str(walk.ask(parm, "evalAsString", "")) == here.text:
                    hits.append(parm)
            return walk.holder(hits[0]).parm.path() if len(hits) == 1 else ""
        if ask.kind != ATTR:
            return ""
        from .trace_sop import _held_by  # noqa: PLC0415

        for group in walk.ask(node, "parmTuples", ()) or ():
            if not _names_property(group.name(), ask.name, self.hou):
                continue
            control = next((p for p in walk.ask(node, "parms", ()) or ()
                            if p.name().startswith(group.name().rsplit("_", 1)[0] + "_control")), None)
            if control is not None and str(walk.ask(control, "evalAsString", "set")) not in ("set", "setexisting"):
                continue
            parms = list(group)
            typed = tuple(walk.ask(p, "eval") for p in parms)
            if any(v is None for v in typed):
                continue
            now = here.key if isinstance(here.key, tuple) else (here.key,)
            if len(now) == len(typed) and all(_close(a, b) for a, b in zip(now, typed)) or (
                    here.mm is not None and len(typed) == 1 and _close(here.mm, typed[0])):
                return _held_by(parms, group)
        return ""


# Calls that can write a property without its name standing in the code: by a name worked out, a copy, a loop.
_UNNAMED = re.compile(r"""(?x) \b(?:Create|Get)(?:Attribute|Property|Primvar)\w*\(\s*[^"')\s] | (?:Attributes|Properties|Primvars)\w*\(
    | \b(?:exec|eval|getattr|setattr|__import__|open)\s*\( | \b(?:Sdf|Layer|Copy|Transfer|Import|Duplicate|Flatten)\w*
    | \bAdd(?:Reference|Payload|Inherit|Specialize)\b | SubLayer | VariantEditContext | \bimport\s+(?!hou\b)\w
    | (?:Create|Get)(?:Attribute|Property|Primvar)\w*\([^)]*[+%{] | \.eval\w*\(""")


def _may_write(code: str, ask: Ask) -> bool:
    """Whether Python code could set the property asked about. Not when nothing in it names the property and
    nothing in it could write one without naming it."""
    code = re.sub(r"#.*|\bfrom\s+pxr\s+import\b", "", code)
    name = "bind" if ask.kind == MATERIAL else ask.name.rsplit(":", 1)[-1]
    return name.lower() in code.lower() or bool(_UNNAMED.search(code))


def _place(spec_path: str) -> str:
    """The prim an opinion stands on: "/chair" for "/chair{look=red}.size"."""
    return re.sub(r"\{[^{}]*\}", "", spec_path).split(".", 1)[0]


def _close(a: Any, b: Any) -> bool:
    if isinstance(a, str) or isinstance(b, str):
        return str(a) == str(b)
    try:
        return abs(float(a) - float(b)) <= 1e-6 * max(1.0, abs(float(a)))
    except (TypeError, ValueError):
        return False


def _names_property(parm: str, prop: str, hou: Any) -> bool:
    """Whether a parameter stands for a USD property: xn__inputsexposure_vya is inputs:exposure."""
    if parm == prop:
        return True
    if not parm.startswith("xn__") or "_control_" in parm:
        return False
    decoded = walk.ask(getattr(hou, "text", None), "decodeParm", None, parm)
    if decoded and decoded != parm:
        return decoded == prop
    return parm[4:].rsplit("_", 1)[0] == re.sub(r"\W", "", prop)


def _drawn(usd_rows: Any, sop_rows: Any) -> bool:
    """Whether every value on the stage is one the geometry holds."""
    import numpy as np  # noqa: PLC0415

    if usd_rows.shape[1] != sop_rows.shape[1] or not len(usd_rows):
        return False
    if usd_rows.shape == sop_rows.shape and np.array_equal(usd_rows, sop_rows):
        return True
    there = {r.tobytes() for r in np.unique(np.ascontiguousarray(sop_rows, np.float32), axis=0)}
    return all(r.tobytes() in there for r in np.unique(np.ascontiguousarray(usd_rows, np.float32), axis=0))


def _cap(ask: Ask) -> str:
    text = str(ask)
    return text[0].upper() + text[1:] if text.startswith("the ") else text


# ------------------------------------------------------------------ the question


def trace(node: Any, what: str, meter: walk.Meter, hou: Any) -> Answer:
    if walk.category(node) != "Lop":
        shown = walk.ask(node, "displayNode")
        if shown is None:
            return _answer(meter, hou, f"{what} on {node.path()}", node.path(), NOT_FOUND,
                           notes=[f"{node.path()} has no node with the display flag."])
        node = shown
    asked = f"{what} on {node.path()}"
    engine = LopTrace(meter, hou)
    if not engine.current(node):
        return _answer(meter, hou, asked, node.path(), NEEDS_COOK, would_cook=would_cook(node, meter))
    try:
        stage = engine.stage(node, 0)
        if stage is None:
            raise RuntimeError("it gives no stage")
        ask, notes = settle(stage, what, meter)
        left_out = _left_out(stage, parse(what)[0])
        if ask is not None:
            notes = notes + _remarks(stage, ask, meter)
    except TooBig as says:
        meter.skip(node.path(), "its stage was not looked through to the end")
        return _answer(meter, hou, asked, node.path(), UNKNOWN, notes=[str(says)])
    except Exception as error:  # noqa: BLE001
        _log.debug("trace: no stage from %s", node.path(), exc_info=True)
        meter.skip(node.path(), f"its stage couldn't be read: {error}")
        return _answer(meter, hou, asked, node.path(), UNKNOWN)
    if ask is None:
        path, _ = parse(what)
        lost = _gone(engine, node, Ask(path, PRIM)) if path and not notes else []
        state = UNKNOWN if left_out else \
            NOT_FOUND if path or not notes or notes[0].startswith("No prim") else UNKNOWN
        if path and not notes and not lost:
            notes = [f"{path} is not on the stage."]
        return _answer(meter, hou, asked, node.path(), state, notes=notes + lost + left_out)
    notes += left_out
    try:
        here = engine.see(node, 0, ask)
        if here.read and not here.there:
            return _answer(meter, hou, asked, node.path(), NOT_FOUND,
                           notes=notes + [f"{ask.prim}: {here.why or 'it is not on the stage'}."]
                           + _gone(engine, node, Ask(ask.prim, PRIM)))
        if here.read and not here.set and not here.opinions:
            earlier = _gone(engine, node, ask)
            if not earlier:
                return _answer(meter, hou, asked, node.path(), NOT_FOUND, notes=notes + [
                    f"No node sets {ask} on {ask.prim}. It reads {here.text}"
                    + (", which is USD's default." if ask.kind == ATTR else ".")])
    except walk.OverBudget as limit:
        meter.skip(node.path(), f"stopped here: {limit}")
        return _answer(meter, hou, asked, node.path(), UNKNOWN, notes=notes)
    trail = engine.follow(node, 0, ask)
    notes += engine.notes
    if ask.kind == TRANSFORM:
        notes.append("This is where the prim ends up in the world, so a move of a parent counts too.")
    if walk.time_dependent(node):
        notes.append("The stage changes over time. This answer is for this frame.")
    again = [] if meter.budget.cook else engine.recooked()
    if again:
        notes.append(f"Houdini worked out {again[0]} again to read it, though it had called it current.")
    steps, _more = way_down(trail.steps[::-1], engine.through, node)
    loses = _losing(here, steps, trail)
    told = [s for s in steps if s.did != CANNOT_TELL]
    state = PROVEN if trail.whole and told else PARTLY if any(
        s.did in (CREATED, CHANGED, OPAQUE) or s.path == trail.setter for s in told) else UNKNOWN
    return _answer(meter, hou, asked, node.path(), state, steps, trail.passed, notes, loses)


def _losing(here: Seen, steps: List[Step], trail: Trail) -> List[Step]:
    """Opinions still there that don't win: earlier steps whose value USD still lists below the
    strongest, and the ones met on the way that never won."""
    weaker = [o.text for o in here.opinions[1:]]
    found = list(trail.loses)
    for step in steps:
        if step.did in (CREATED, CHANGED) and step.path != trail.setter and step.value in weaker:
            weaker.remove(step.value)
            found.append(step)
    known, out = set(), []
    for step in found:
        if step.path not in known and step.path != trail.setter:
            known.add(step.path)
            out.append(step)
    return out


def _gone(engine: LopTrace, node: Any, ask: Ask) -> List[str]:
    """Where something that isn't there now was last there."""
    below = node
    try:
        for _ in range(500):
            feeds = [f for f in walk.inputs(below) if f.node is not None]
            for feed in feeds:
                seen = engine.see(feed.node, feed.output, ask, True)
                if seen.read and seen.there and seen.set:
                    what = ask.prim if ask.kind == PRIM else f"{ask} on {ask.prim}"
                    return [f"{feed.node.path()} still has {what}. It is gone after {below.path()}."]
            if not feeds:
                return []
            below = feeds[0].node
    except walk.OverBudget as limit:
        engine.meter.skip(below.path(), f"what is above it was not searched for an earlier {ask}: {limit}")
    return []
