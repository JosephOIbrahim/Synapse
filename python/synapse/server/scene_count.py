"""What the finished scene holds, counted: points, primitives, copies, lights, cameras, materials, instances.

"How many points are on it now?" was answered from the settings of a node further up, without the step below it that
takes half of them away. So the finished result is counted here, at the node that is shown, and a node the artist
names is counted beside it. What Houdini doesn't hold is cooked when that is quick and safe (server/answer_cook.py).
Else there is no number, only why, and the step that gets one. On Houdini's main thread; ``hou`` is passed in.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..dive import walk
from . import answer_cook
from .introspection import _intrinsic_count

_log = logging.getLogger(__name__)
#: Nodes counted for one question, shown objects of /obj told one by one, and objects looked at.
MOST_SPOTS, MOST_OBJECTS, MOST_INSIDE = 4, 8, 2000
#: Primitives gone through one by one, to sort them by type and to find the separate pieces.
MOST_WALKED = 20_000
MOST_PRIMS, MOST_NAMES = 50_000, 8
_CONTEXT = re.compile(r"\A\[Context: [^\]\n]*\]\n")
_PATHS = re.compile(r"(?<![\w/])/\w[\w/.-]*\w")
_WORDS = re.compile(r"[A-Za-z_]\w*")
#: Words of a question that are no node's name, though a node can have it.
_PLAIN = frozenset("a an and are at box count does down end final finished geo geometry grid have how in instances is it left lights light "
                   "camera cameras many materials material merge much network node null number objects of on or out output points point "
                   "polygons polys prims primitives scene stage that the there this to total what with".split())
_ON_STAGE = re.compile(r"\b(?:lights?|lamps?|cam(?:era)?s?|materials?|shaders?|mats|usd|stage|solaris)\b", re.I)


@dataclass
class Counted:
    """``lines``: what each place holds. ``missing``: the places that gave no number, why, and what to do."""
    lines: List[str] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)


def count(hou: Any, request: str = "", network: str = "") -> Counted:
    text = _CONTEXT.sub("", request or "")
    out = Counted()
    for node, label in _spots(hou, text, network)[:MOST_SPOTS]:
        if _inside(node) == "Object":
            _objects(hou, node, text, out)
            continue
        cooked = answer_cook.ready(node, hou, kinds=("Sop", "Lop"))
        said = "" if cooked and "not_cooked" in cooked else _holds(node, text)
        if said:
            out.lines.append("%s%s: %s" % (node.path(), label, said))
        elif cooked and "not_cooked" in cooked:
            out.missing.append("%s: %s. %s" % (node.path(), cooked["not_cooked"], cooked["next_step"]))
        else:
            out.missing.append("%s: Houdini gives no result for it" % node.path())
    return out


# ------------------------------------------------------------------ where


def _spots(hou: Any, text: str, network: str) -> List[Tuple[Any, str]]:
    """The nodes to count at: what is shown at the end first, then what the artist names."""
    net = _network(hou, network)
    kind = _inside(net)
    if kind != "Lop" and _ON_STAGE.search(text) and walk.ask(hou.node("/stage"), "displayNode") is not None \
            and not (kind == "Sop" and re.search(r"\b(?:materials?|shaders?|mats)\b", text, re.I)):
        net, kind = hou.node("/stage"), "Lop"
    named = _named(hou, text, net)
    out: List[Tuple[Any, str]] = []
    # A named object is what the question is about; a node inside one has the object's end below it.
    owners = [n for n in named if walk.category(n) == "Object" and _inside(n) == "Sop"]
    for owner in owners or ([_owner(net)] if net is not None else []):
        end = walk.ask(owner, "displayNode") if _inside(owner) in ("Sop", "Lop") else None
        if end is not None:
            out.append((end, ", the finished result shown in %s" % owner.path()))
            render = walk.ask(owner, "renderNode")
            if render is not None and render.path() != end.path():
                out.append((render, ", which is what renders, because the render flag is on it"))
        elif _inside(owner) == "Object":
            out.append((owner, ""))
    for node in named:
        if walk.category(node) not in ("Sop", "Lop"):
            continue
        end = walk.ask(_owner(node.parent()), "displayNode")
        if end is not None:
            out.append((end, ", the finished result shown in %s" % _owner(node.parent()).path()))
        out.append((node, " by itself, before any later step"))
    if net is not None and _owner(net).path() != net.path() and walk.ask(net, "displayNode") is not None:
        out.append((net.displayNode(), ", at the end of %s" % net.path()))
    seen: Dict[str, Tuple[Any, str]] = {}
    for node, label in out:
        seen.setdefault(node.path(), (node, label))
    # Naming a node in another network moves the question there.
    return sorted(seen.values(), key=lambda s: not any(_same_place(s[0], n) for n in named)) if named else list(seen.values())


def _same_place(node: Any, named: Any) -> bool:
    return node.path().startswith((named if walk.category(named) == "Object" else _owner(named.parent())).path() + "/")


def _inside(node: Any) -> str:
    return str(walk.ask(walk.ask(node, "childTypeCategory"), "name", "") or "")


def _network(hou: Any, path: str) -> Any:
    """The open network, or the nearest one around it that holds geometry, a stage or objects."""
    node = hou.node(path) if path else None
    while node is not None and _inside(node) not in ("Sop", "Lop", "Object"):
        node = walk.ask(node, "parent")
    return node if node is not None else hou.node("/obj")


def _owner(net: Any) -> Any:
    """Out of the subnets: the object, or the stage, whose end is the finished result."""
    while net is not None:
        above = walk.ask(net, "parent")
        if above is None or _inside(above) != _inside(net) or _inside(net) == "Object":
            return net
        net = above
    return net


def _named(hou: Any, text: str, net: Any) -> List[Any]:
    out = [n for n in map(hou.node, _PATHS.findall(text)) if n is not None and walk.category(n) in ("Sop", "Lop", "Object")]
    words = [w for w in dict.fromkeys(_WORDS.findall(_PATHS.sub(" ", text)))]
    near = [net] if net is not None else []
    if net is not None and _inside(net) == "Object":
        near += [c for c in walk.children(net) if _inside(c) == "Sop"][:50]
    elif net is not None:
        near.append(_owner(net))
        near.append(hou.node("/obj"))
    for word in words:
        for place in near:
            node = walk.ask(place, "node", None, word) if place is not None else None
            if node is not None and (word.lower() not in _PLAIN or word != word.lower()) \
                    and walk.category(node) in ("Sop", "Lop", "Object"):
                out.append(node)
                break
    return list({n.path(): n for n in out}.values())


# ------------------------------------------------------------------ what


def _objects(hou: Any, net: Any, text: str, out: Counted) -> None:
    """/obj as a whole: every object that is shown, also in a subnet of objects, and their sum."""
    every, todo = [], [net]
    while todo and len(every) < MOST_INSIDE:
        here = walk.children(todo.pop())
        every += here
        todo += [o for o in here if _inside(o) == "Object"]
    shown = [o for o in every if _inside(o) == "Sop" and walk.ask(o, "isObjectDisplayed", walk.ask(o, "isDisplayFlagSet", False))
             and walk.ask(o, "displayNode") is not None]
    points = prims = 0
    left: List[str] = []
    for o in shown:
        end = o.displayNode()
        cooked = answer_cook.ready(end, hou, seconds=max(.2, answer_cook.SECONDS / len(shown)))
        geo = None if cooked and "not_cooked" in cooked else walk.ask(end, "geometry")
        if geo is None:
            left.append("%s: %s" % (o.path(), "%s. %s" % (cooked["not_cooked"], cooked["next_step"]) if cooked and "not_cooked" in cooked
                                    else "Houdini gives no result for it"))
            continue
        points += _intrinsic_count(geo, "pointcount") or 0
        prims += _intrinsic_count(geo, "primitivecount") or 0
        if len(out.lines) < MOST_OBJECTS:
            out.lines.append("%s, shown object: %s" % (o.path(), _geometry(geo, text)))
    out.missing += left[:MOST_OBJECTS]
    if len(shown) > 1 and not left:
        out.lines.append("All %d shown objects of %s together: %s, %s" % (
            len(shown), net.path(), _many(points, "point"), _many(prims, "primitive")))


def _holds(node: Any, text: str) -> str:
    try:
        if walk.category(node) == "Lop":
            stage = walk.ask(node, "stage")
            return _stage(stage, text) if stage else ""
        geo = walk.ask(node, "geometry")
        return _geometry(geo, text) if geo is not None else ""
    except Exception:  # noqa: BLE001 -- hou and pxr raise many kinds; no number is better than half a one
        _log.warning("%s was not counted", node.path(), exc_info=True)
        return ""


def _many(number: int, word: str) -> str:
    return "%d %s" % (number, word if number == 1 else word[:-2] + "hes" if word.endswith("sh") else word + "s")


def _geometry(geo: Any, text: str) -> str:
    points, prims = _intrinsic_count(geo, "pointcount"), _intrinsic_count(geo, "primitivecount")
    if points is None or prims is None:
        return ""
    out = [_many(points, "point"), _many(prims, "primitive")]
    walked = tuple(geo.prims()) if prims <= MOST_WALKED else ()
    types: Dict[str, int] = {}
    for prim in walked:
        name = _type_word(prim)
        types[name] = types.get(name, 0) + 1
    if types and set(types) != {"other"}:
        out[1] += " (%s)" % ", ".join(_many(n, t) for t, n in sorted(types.items(), key=lambda t: -t[1]))
    if walked and not any("packed" in t for t in types):
        out.append("in %s" % _many(_pieces(walked), "separate connected piece"))
    for word in dict.fromkeys(_WORDS.findall(text)):
        for find, held, what in (("findPointGroup", "points", "point"), ("findPrimGroup", "prims", "primitive")):
            group = walk.ask(geo, find, None, word)
            if group is not None:
                out.append("%s in the group %s" % (_many(len(walk.ask(group, held, ()) or ()), what), word))
    if re.search(r"\b(?:materials?|shaders?|mats)\b", text, re.I) and walk.ask(geo, "findPrimAttrib", None, "shop_materialpath") is not None:
        given = {m for m in geo.primStringAttribValues("shop_materialpath") if m}
        out.append("%s assigned%s" % (_many(len(given), "material"), _names(given)))
    return ", ".join(out)


def _type_word(prim: Any) -> str:
    """"Polygon" and "PackedGeometry" as an artist says them."""
    name = str(walk.ask(walk.ask(prim, "type"), "name", "") or "")
    if name.startswith("Packed") or name == "AlembicRef":
        return "packed primitive"
    if name in ("Polygon", "Poly"):
        return "polygon" if walk.ask(prim, "isClosed", True) else "open curve"
    return {"VDB": "VDB volume", "Volume": "volume", "Agent": "agent", "NURBSCurve": "curve", "BezierCurve": "curve"}.get(name, name or "other")


def _pieces(prims: Iterable[Any]) -> int:
    """Pieces that share no point: a copied thing that isn't packed is one of them, or a few."""
    root: Dict[int, int] = {}

    def top(p: int) -> int:
        while root[p] != p:
            root[p] = root[root[p]]
            p = root[p]
        return p

    for prim in prims:
        numbers = [v.point().number() for v in prim.vertices()]
        for p in numbers:
            root.setdefault(p, p)
            root[top(p)] = top(numbers[0])
    return sum(1 for p in root if root[p] == p)


def _names(found: Iterable[str]) -> str:
    names = sorted(found)
    return " (%s%s)" % (", ".join(names[:MOST_NAMES]), ", ..." if len(names) > MOST_NAMES else "") if names else ""


def _stage(stage: Any, text: str) -> str:
    """Only what is active and loaded is gone through. A Prune hides by default (22.0.508), so what is hidden isn't
    counted either; it is told apart."""
    from pxr import Usd, UsdGeom, UsdLux, UsdShade

    under = next((p for p in map(stage.GetPrimAtPath, _PATHS.findall(text)) if p), None)
    lights: List[str] = []
    cameras: List[str] = []
    materials: List[str] = []
    dark: List[str] = []
    unseen, hidden = set(), 0
    used = set()
    meshes = shapes = points = faces = copies = instancers = instances = total = 0
    walked = iter(Usd.PrimRange(under, Usd.PrimDefaultPredicate) if under else stage.Traverse())
    for prim in walked:
        total += 1
        if total > MOST_PRIMS:
            return "more than %d prims, too many to count here" % MOST_PRIMS
        path = str(prim.GetPath())
        off = str(prim.GetPath().GetParentPath()) in unseen or prim.IsA(UsdGeom.Imageable) \
            and UsdGeom.Imageable(prim).GetVisibilityAttr().Get() == UsdGeom.Tokens.invisible
        if off:
            unseen.add(path)
        if prim.HasAPI(UsdLux.LightAPI) or prim.IsA(UsdGeom.Camera):
            (cameras if prim.IsA(UsdGeom.Camera) else dark if off else lights).append(path)
        elif prim.IsA(UsdShade.Material):
            materials.append(path)
        elif off:
            hidden += prim.IsA(UsdGeom.Gprim) or prim.IsA(UsdGeom.PointInstancer)
        elif prim.IsA(UsdGeom.PointInstancer):
            made = UsdGeom.PointInstancer(prim)
            ids, mask = made.GetProtoIndicesAttr().Get() or (), made.ComputeMaskAtTime(Usd.TimeCode.Default())
            instancers, copies = instancers + 1, copies + (sum(1 for m in mask if m) if mask else len(ids))
            walked.PruneChildren()                          # what it copies is not a thing of its own
            continue
        elif prim.IsA(UsdGeom.Mesh):
            meshes += 1
            shapes += 1
            points += len(UsdGeom.Mesh(prim).GetPointsAttr().Get() or ())
            faces += len(UsdGeom.Mesh(prim).GetFaceVertexCountsAttr().Get() or ())
        elif prim.IsA(UsdGeom.Gprim):
            shapes += 1
        instances += bool(prim.IsInstance()) and not off
        if prim.HasAPI(UsdShade.MaterialBindingAPI):
            bound = UsdShade.MaterialBindingAPI(prim).GetDirectBinding().GetMaterialPath()
            if bound:
                used.add(str(bound))
    out = [("under %s: " % under.GetPath() if under else "") + _many(len(lights), "light") + _names(lights)]
    if dark:
        out[0] += ", not counting %s%s" % (_many(len(dark), "hidden light"), _names(dark))
    out += [_many(len(cameras), "camera") + _names(cameras),
            _many(len(materials), "material") + _names(materials) + (", %d of them assigned" % len(used & set(materials)) if materials else ""),
            _many(shapes, "geometry object") + (", %d of them %s with %s and %s" % (
                meshes, "a mesh" if meshes == 1 else "meshes", _many(points, "point"), _many(faces, "face")) if meshes else "")
            + (", not counting %d hidden" % hidden if hidden else "")]
    if instancers:
        out.append("%s from %s" % (_many(copies, "copy").replace("copys", "copies"), _many(instancers, "point instancer")))
    if instances:
        out.append(_many(instances, "instanced prim"))
    return ", ".join(out + [_many(total, "prim") + " in all, hidden ones too"])
