"""What the geometry itself says about a change: measured on results Houdini already has.

Nothing here cooks. A node that isn't up to date is "not checked".
"""
from __future__ import annotations

import fnmatch
import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import code_refs, walk
from .facts import FOUND, NOT_CHECKED, Check
from .measured import READ
from .walk import ask
from .why_checks import Reasons, found, lead, not_checked, ruled_out

_log = logging.getLogger(__name__)
_CLASSES = ("point", "prim", "vertex", "global")
# Where several kinds of element hold one of these, the viewport and the renderer take the first of them.
_SHADED, _STRONGEST = ("Cd", "Alpha", "N", "uv"), ("vertex", "point", "prim", "global")
_TOPOLOGY_LIMIT = 200_000                   # vertices compared one by one when ids can't tell
_MEMBERS_LIMIT = 1_000_000                  # members of a group listed one by one
# SOPs that only touch the elements their "group" matches, and have no "all but these" toggle on.
_ONLY_THE_GROUP = {"attribwrangle", "attribvop", "color", "xform", "peak", "smooth", "normal", "attribrandomize",
                   "attribnoise", "mountain", "softpeak", "bend", "polyextrude", "polybevel", "subdivide", "blast"}


def held_geometry(node: Any) -> Any:
    """The node's geometry when Houdini has it ready, else None."""
    return ask(node, "geometry") if walk.cooked(node) else None


# ------------------------------------------------------------------ comparing two results


@dataclass(frozen=True)
class Difference:
    """What differs between two results. ``unsure`` names what could not be compared."""
    changed: Tuple[Tuple[str, str], ...] = ()       # (class, attribute) different, new or gone
    shape: str = ""                                 # "the number of points" ..., when elements differ
    unsure: str = ""

    @property
    def none(self) -> bool:
        return not (self.changed or self.shape or self.unsure)


def _attribs(geo: Any) -> Optional[Dict[Tuple[str, str], Any]]:
    out = {}
    for cls in _CLASSES:
        listed = ask(geo, f"{cls}Attribs")
        if listed is None:
            return None
        out.update({(cls, a.name()): a for a in listed})
    return out


def _count(geo: Any, cls: str) -> Optional[int]:
    if cls == "global":
        return 1
    name = {"point": "pointcount", "prim": "primitivecount", "vertex": "vertexcount"}[cls]
    value = ask(geo, "intrinsicValue", None, name)
    if value is None:
        listed = ask(geo, {"point": "points", "prim": "prims"}.get(cls, ""), None)
        value = None if listed is None else len(listed)
    return value


def _values(geo: Any, cls: str, attrib: Any, meter: walk.Meter) -> Any:
    """Something that is equal for equal values stored alike, or None."""
    size, name = ask(attrib, "size", 1) or 1, attrib.name()
    meter.values((_count(geo, cls) or 0) * size)
    held = _held(geo, cls, attrib, name)
    return None if held is None else (size, str(ask(attrib, "dataType", "")), held)


def _held(geo: Any, cls: str, attrib: Any, name: str) -> Any:
    if cls == "global":
        return ask(geo, "attribValue", None, name)
    kind = str(ask(attrib, "dataType", ""))
    if "Float" in kind:
        return ask(geo, f"{cls}FloatAttribValuesAsString", None, name)
    if "Int" in kind:
        return ask(geo, f"{cls}IntAttribValuesAsString", None, name)
    if "String" in kind:
        return ask(geo, f"{cls}StringAttribValues", None, name)
    return None


def wiring_same(a: Any, b: Any, meter: walk.Meter) -> Optional[bool]:
    """Whether the polygons use the same points, read vertex by vertex. Data ids aren't trusted."""
    count = _count(a, "vertex")
    listed = [ask(g, "prims") for g in (a, b)]
    if None in listed:
        return None
    if count is None:
        count = sum(ask(p, "numVertices", 0) or 0 for p in listed[0])
    if count > _TOPOLOGY_LIMIT:
        return None
    meter.values(count * 2)
    try:
        def points(prims):
            return [(ask(p, "intrinsicValue", None, "closed"), [v.point().number() for v in p.vertices()]) for p in prims]
        return points(listed[0]) == points(listed[1])
    except Exception:  # noqa: BLE001 -- volumes and packed prims have other shapes
        _log.debug("why: the wiring of the polygons is unread", exc_info=True)
        return None


def _only_polygons(geo: Any) -> bool:
    """Volumes, packed pieces and the like hold data that is on no attribute."""
    count = getattr(geo, "countPrimType", None)
    total = _count(geo, "prim")
    if not callable(count) or not total:
        return True
    return ask(geo, "countPrimType", None, "Poly") == total


def _groups(geo: Any, cls: str) -> Optional[Dict[str, Any]]:
    method = f"{cls}Groups"
    if not callable(getattr(geo, method, None)):
        return {}
    listed = ask(geo, method)
    return None if listed is None else {g.name(): g for g in listed}


def _size(group: Any, cls: str) -> Optional[int]:
    return ask(group, {"point": "pointCount", "prim": "primCount", "vertex": "vertexCount", "edge": "edgeCount"}[cls])


def _members(group: Any, cls: str, meter: walk.Meter) -> Optional[tuple]:
    """None also for a group too big to list: Houdini hands its members over in one go."""
    count = _size(group, cls)
    if (count or 0) > _MEMBERS_LIMIT:
        return None
    meter.values(count or 0)
    listed = ask(group, {"point": "points", "prim": "prims", "vertex": "vertices", "edge": "edges"}[cls], None)
    if listed is None:
        return None
    listed = meter.each(listed, 5000)
    if cls == "edge":
        return tuple(sorted(tuple(sorted(p.number() for p in e.points())) for e in listed))
    return tuple(e.linearNumber() if cls == "vertex" else e.number() for e in listed)


def compare(before: Any, after: Any, meter: walk.Meter) -> Difference:
    """Every attribute, count and group of two results. Never calls two results the same unless all
    of it was compared."""
    for cls, word in (("point", "points"), ("prim", "primitives"), ("vertex", "vertices")):
        a, b = _count(before, cls), _count(after, cls)
        if a is None or b is None:
            if cls != "vertex":
                return Difference(unsure=f"the number of {word}")
        elif a != b:
            return Difference(shape=f"the number of {word} goes from {a:,} to {b:,}")
    one, two = _attribs(before), _attribs(after)
    if one is None or two is None:
        return Difference(unsure="the list of attributes")
    changed, unsure = [k for k in sorted(set(one) ^ set(two))], ""
    for key in sorted(set(one) & set(two)):
        cls = key[0]
        a, b = _values(before, cls, one[key], meter), _values(after, cls, two[key], meter)
        if a is None or b is None:
            unsure = unsure or f"the values of {key[1]}"
        elif a != b:
            changed.append(key)
    for cls in ("point", "prim", "vertex", "edge"):
        a, b = _groups(before, cls), _groups(after, cls)
        if a is None or b is None:
            unsure = unsure or "the groups"
            continue
        if set(a) != set(b):
            changed += [(f"{cls} group", n) for n in sorted(set(a) ^ set(b))]
        for name in sorted(set(a) & set(b)):
            sizes = _size(a[name], cls), _size(b[name], cls)
            if None not in sizes and sizes[0] != sizes[1]:
                changed.append((f"{cls} group", name))
                continue
            left, right = _members(a[name], cls, meter), _members(b[name], cls, meter)
            if left is None or right is None:
                unsure = unsure or f"the group {name}"
            elif left != right:
                changed.append((f"{cls} group", name))
    if not changed and not unsure and not (_only_polygons(before) and _only_polygons(after)):
        unsure = "what is inside packed pieces, curves or volumes"
    if not changed and not unsure:
        wiring = wiring_same(before, after, meter)
        if wiring is None:
            unsure = "how the polygons connect the points"
        elif not wiring:
            return Difference(shape="the polygons connect the points differently")
    return Difference(tuple(changed), "", unsure)


# ------------------------------------------------------------------ groups


def _filled(group: Any, cls: str, meter: walk.Meter) -> bool:
    count = _size(group, cls)
    return bool(count) if count is not None else _members(group, cls, meter) != ()


def matches_nothing(geo: Any, text: str, meter: walk.Meter) -> Optional[bool]:
    """Whether a group field picks no element at all: True only when every word in it is a plain
    name or number and nothing on the geometry, of any class, answers to it. None: can't tell."""
    words = text.split()
    if not words:
        return False
    names: List[str] = []
    for cls in ("point", "prim", "vertex", "edge"):
        groups = _groups(geo, cls)
        if groups is None:
            return None
        names += [n for n, g in meter.each(groups.items()) if _filled(g, cls, meter)]
    counts = [_count(geo, c) for c in ("point", "prim")]
    if None in counts:
        return None
    for word in words:
        if re.fullmatch(r"\d+(?:-\d+)?(?::\d+(?:,\d+)?)?", word):
            if int(re.match(r"\d+", word).group()) < max(max(counts), _count(geo, "vertex") or 0):
                return False
            if _count(geo, "vertex") is None:
                return None
            continue
        if not re.fullmatch(r"[A-Za-z_*?][\w*?.:]*", word):
            return None
        if any(fnmatch.fnmatchcase(n, word) for n in names):
            return False
    return True


def check_group(node: Any, meter: walk.Meter, reasons: Reasons, same: Optional[Difference]) -> None:
    parm = node.parm("group")
    path = node.path()
    if parm is not None and not walk.readable(parm):
        reasons.add(not_checked("pattern", f"An expression gives the group on {path}, and it was not worked out because "
                                "that could cook.", parm.path(), "Cook the node, then ask again."))
        return
    text = str(ask(parm, "evalAsString", "") or "") if parm is not None else ""
    if parm is None or not text.strip() or walk.greyed(parm, meter.refreshed):
        reasons.default("pattern", ruled_out("pattern", f"{path} isn't limited to a group."))
        return
    feeds = [f for f in walk.inputs(node) if f.index == 0 and f.node is not None]
    geo = held_geometry(feeds[0].node) if feeds else None
    if geo is None or feeds[0].output:
        reasons.add(not_checked("pattern", f"What comes into {path} is not up to date, so the group \"{text}\" "
                                "was not tried.", path, "Cook the node, then ask again."))
        return
    nothing = matches_nothing(geo, text, meter)
    if nothing is None:
        reasons.add(not_checked("pattern", f"The group \"{text}\" on {path} is more than a name.", parm.path()))
    elif not nothing:
        reasons.add(ruled_out("pattern", f"The group \"{text}\" on {path} matches something.", parm.path(),
                              "Compared with the groups and counts of its input."))
    elif (same is not None and same.none) or _limits_itself(node):
        there = any(text.strip() in (_groups(geo, c) or {}) for c in ("point", "prim", "vertex", "edge"))
        maker = _makes_group(feeds[0].node, text.strip()) if there else None
        reasons.add(found("pattern", f"The group \"{text}\" on {path} matches nothing, so the node works on nothing.",
                          parm.path(), "Its input has that group, and nothing is in it." if there else
                          "No group on its input has that name."
                          if not text[:1].isdigit() else "Its input has fewer elements than that number.",
                          f"Look at {maker}: it makes the group and puts nothing in it." if maker else
                          f"Correct {parm.path()}, or empty it to work on everything.",
                          ground=READ if same is not None and same.none else "W10"))
    else:
        reasons.add(lead("pattern", f"The group \"{text}\" on {path} matches nothing, but the node may still "
                         "do something else.", parm.path(), fix=f"Correct {parm.path()}."))


def _makes_group(node: Any, name: str) -> str:
    """The node the group first shows up on, going up the first input, when it is empty there already.
    "" when that isn't plain, or a later node emptied it."""
    def has(n: Any) -> Optional[bool]:
        geo = held_geometry(n)
        return None if geo is None else any(name in (_groups(geo, c) or {}) for c in ("point", "prim", "vertex", "edge"))
    for _ in range(200):
        feeds = [f.node for f in walk.inputs(node) if f.node is not None]
        before = [has(n) for n in feeds]
        if None in before:
            return ""
        if not any(before):
            made = [(c, (_groups(held_geometry(node), c) or {}).get(name)) for c in ("point", "prim", "vertex", "edge")]
            return node.path() if all(_size(g, c) == 0 for c, g in made if g is not None) else ""
        node = feeds[before.index(True)]
    return ""


def _limits_itself(node: Any) -> bool:
    if walk.category(node) != "Sop" or walk.type_name(node) not in _ONLY_THE_GROUP:
        return False
    turned, over = node.parm("negate"), node.parm("class")
    if turned is not None and ask(turned, "eval", 1):
        return False
    return walk.type_name(node) != "attribwrangle" or \
        walk.token(over) not in ("", "detail", "number")


# ------------------------------------------------------------------ the node and what follows it


def check_node(node: Any, meter: walk.Meter, reasons: Reasons) -> Optional[Difference]:
    """Whether the changed node does anything to its input now."""
    path = node.path()
    feeds = walk.inputs(node)
    if not feeds or feeds[0].index != 0 or feeds[0].node is None:
        reasons.default("no_effect", ruled_out("no_effect", f"{path} makes its own geometry."))
        return None
    before = held_geometry(feeds[0].node) if not feeds[0].output else None
    after = held_geometry(node)
    if before is None or after is None:
        reasons.add(not_checked("no_effect", f"{path} or its input is not up to date, so Houdini would have to cook.",
                                path, "Cook the node, then ask again."))
        return None
    difference = compare(before, after, meter)
    if difference.none and walk.type_name(node) == "visualize":
        reasons.add(not_checked("no_effect", f"{path} only changes how the viewport draws the geometry, and that is "
                                "not read.", path))
    elif difference.none:
        reasons.add(found("no_effect", f"{path} gives out exactly what comes in, on this frame.", path,
                          "Every attribute, group and count of its result was compared with its input.",
                          f"Check the settings of {path}: as they are, it changes nothing.", ground=READ))
    elif difference.changed or difference.shape:
        what = difference.shape or "it changes " + ", ".join(n for _c, n in difference.changed[:4])
        reasons.add(ruled_out("no_effect", f"{path} does change its input: {what}.", path, "Compared with its input."))
    else:
        reasons.add(not_checked("no_effect", f"{path} could not be compared with its input: {difference.unsure} "
                                "could not be read.", path))
    return difference


def _replaces(node: Any, key: Tuple[str, str], before: Any, after: Any) -> str:
    """How ``node`` replaces the attribute whatever it was before, or "". Only for nodes whose
    settings leave no room for the old value."""
    cls, name = key
    if walk.bypassed(node):
        return ""
    finder = {"point": "findPointAttrib", "prim": "findPrimAttrib", "vertex": "findVertexAttrib",
              "global": "findGlobalAttrib"}[cls]
    if ask(before, finder, None, name) is None:
        return ""                               # it was gone before it got here
    gone = ask(after, finder, None, name) is None
    kind = walk.type_name(node)
    if kind == "attribdelete" and gone:
        return f"deletes {name}"
    if kind == "attribwrangle" and not gone and _wrangle_replaces(node, cls, name):
        return f"sets {name} anew on everything"
    if kind != "color" or name != "Cd" or gone:
        return ""
    works_on = {"detail": "global", "primitive": "prim"}.get(walk.token(node.parm("class")),
                                                            walk.token(node.parm("class")))
    plain = walk.token(node.parm("colortype")) == "0" and ask(node.parm("enable"), "eval", 0) and \
        all(walk.works_alone(p) for p in ask(node, "parmTuple", None, "color") or ())
    whole = not str(ask(node.parm("group"), "evalAsString", "x") or "").strip()
    return "sets every value of Cd to one color" if plain and whole and works_on == cls else ""


_DELETES = {"point": "ptdel", "prim": "primdel", "vertex": "vtxdel", "global": "dtldel"}


class _Has:
    """Stands for geometry that has not cooked and has the attribute, because the node above writes it."""
    def __getattr__(self, _name: str) -> Any:
        return lambda *_given: True


def _would_take(node: Any, key: Tuple[str, str], shown: Any) -> str:
    """How ``node`` takes the attribute away whatever is in it, read from its settings alone, or ""."""
    if walk.category(node) != "Sop" or walk.bypassed(node):
        return ""
    if walk.type_name(node) == "attribdelete":
        parm, turned = node.parm(_DELETES[key[0]]), node.parm("negate")
        if parm is None or not walk.works_alone(parm) or turned is not None and ask(turned, "eval", 1):
            return ""
        words = str(ask(parm, "evalAsString", "") or "").split()
        if any(w.startswith("^") for w in words):
            return ""
        return f"deletes {key[1]}" if any(fnmatch.fnmatchcase(key[1], w) for w in words) else ""
    kinds = ("color", "attribwrangle") if isinstance(shown, _Has) else ("color",)
    return _replaces(node, key, shown, shown) if shown is not None and walk.type_name(node) in kinds else ""


def taken_later(node: Any, ways: List[Tuple[Any, ...]], meter: walk.Meter, cooked: bool = True) -> List[Tuple[Any, str]]:
    """[(a later node, how it takes what ``node`` writes)], one for each way to the output. Empty unless every
    way has one and nothing before it may have used the value. Without ``cooked`` only settings are read."""
    kind = walk.type_name(node)
    where = {"detail": "global", "primitive": "prim"}.get(walk.token(node.parm("class")), walk.token(node.parm("class")))
    if kind == "attribwrangle" and not cooked and _wrangle_replaces(node, where, "Cd"):
        kind = "color"
    if kind != "color" or where not in _CLASSES or not ways:
        return []
    key, out = (where, "Cd"), {}
    for way in ways:
        for later in way:
            how = _would_take(later, key, held_geometry(later) if cooked else _Has())
            if how:
                out[later.path()] = (later, how)
                break
            if not _makes_no_use(later, "Cd", meter) and walk.type_name(later) not in ("null", "output", "subnet"):
                return []
        else:
            return []
    return list(out.values())


def _covered(geo: Any, keys: Any) -> Optional[Tuple[str, str]]:
    """(attribute, elements) when all that changed is shading that a stronger kind of element holds too."""
    hit = None
    for cls, name in sorted(keys):
        if name not in _SHADED or cls not in _STRONGEST:
            return None
        over = next((c for c in _STRONGEST[:_STRONGEST.index(cls)] if name in
                     {a.name() for a in ask(geo, f"{c}Attribs", ()) or ()}), None)
        if over is None:
            return None
        hit = hit or (name, {"vertex": "vertices", "point": "points", "prim": "primitives"}[over])
    return hit


# Attributes that nodes use without naming them in a setting. Any other one shows up in the settings.
_USED_UNNAMED = {"P", "Pw", "N", "v", "w", "up", "orient", "rot", "trans", "pivot", "pscale", "scale", "transform",
                 "instance", "rest", "uv", "id", "name", "width", "density"}
# SOPs that use no other attribute than those and the ones their settings name.
_READS_WHAT_IT_NAMES = {
    "attribcreate", "attribdelete", "attribnoise", "attribpromote", "attribute", "bend", "blast",
    "color", "connectivity", "enumerate", "facet", "groupdelete", "grouprename", "matchaxis",
    "matchsize", "measure", "merge", "mountain", "name", "normal", "null", "object_merge", "output", "peak",
    "polyextrude", "rest", "reverse", "smooth", "sort", "subdivide", "switch", "twist", "uvproject", "uvtransform",
    "uvunwrap", "xform"}
_VARIABLE = re.compile(r"\$(?!(?:F|FF|T|OS|HIP|HIPNAME|JOB)\b|F\d)\w")
# With none of these in the code, every attribute name it uses stands there as a plain text.
_MAKES_TEXT = {"string", "dict", "chs", "chsraw", "chdict", "sprintf", "strcat", "concat", "join", "itoa", "chr",
               "tolower", "toupper", "re_replace", "replace", "detailintrinsic"}
_ASKS_BY_NAME = {a + b for a in ("point", "prim", "vertex", "detail") for b in ("", "attrib")}


def leaves_alone(node: Any, name: str, meter: walk.Meter) -> bool:
    """Whether the node surely has nothing to do with the attribute. A Color writes Cd, and none of its settings says so."""
    return (name != "Cd" or walk.type_name(node) != "color" or walk.bypassed(node)) and _makes_no_use(node, name, meter)


def _makes_no_use(node: Any, name: str, meter: walk.Meter) -> bool:
    """Whether nothing the node does can depend on the attribute that comes in."""
    kind = walk.type_name(node)
    if walk.category(node) == "Sop" and walk.bypassed(node):
        return True
    if walk.category(node) != "Sop" or name in _USED_UNNAMED:
        return False
    if walk.is_container(node) or kind not in _READS_WHAT_IT_NAMES | {"attribwrangle"}:
        return False
    return all(_silent_on(parm, name, kind, meter) for parm in ask(node, "parms", ()) or ())


# SOPs that write no attribute but the ones their settings name; a Color writes Cd.
_WRITES_WHAT_IT_NAMES = {
    "attribcreate", "attribdelete", "attribnoise", "attribpromote", "attribrandomize", "attribute", "attribwrangle", "blast",
    "color", "connectivity", "enumerate", "groupcreate", "groupdelete", "grouprename", "measure", "merge", "name", "null",
    "object_merge", "output", "rest", "sort", "switch", "uvproject", "uvtransform", "uvunwrap"}


def leaves_unwritten(node: Any, name: str, meter: walk.Meter) -> bool:
    """Whether the node surely sets no value of the attribute, whether it reads it or not."""
    kind = walk.type_name(node)
    if walk.category(node) != "Sop" or walk.is_container(node):
        return False
    if walk.bypassed(node):
        return True
    return kind in _WRITES_WHAT_IT_NAMES and not (kind == "color" and name == "Cd") and \
        all(_silent_on(parm, name, kind, meter) for parm in ask(node, "parms", ()) or ())


def _silent_on(parm: Any, name: str, kind: str, meter: walk.Meter) -> bool:
    code = parm.name() == "snippet"
    if code and kind == "attribwrangle":
        words = _words(str(ask(parm, "unexpandedString", "") or "#include"))
        return words is not None and not any(name in text for _kind, text, _a, _b in words)
    for text in code_refs.written(parm):            # $CR in an expression is Cd without its name
        if name in text.text or _VARIABLE.search(text.text):
            return False
    text = ask(parm, "unexpandedString")
    if not isinstance(text, str) or not text or parm.name() in ("exportlist", "vex_exportlist") or \
            walk.greyed(parm, meter.refreshed):
        return True
    pattern = any(c in text for c in "*?@`[") and not walk.untouched(parm)
    return not pattern and not re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text)


def _spelled_out(words: list, at: int) -> bool:
    """Whether the attribute a call asks for stands there as a plain text: point(0, "Cd", @ptnum)."""
    if words[at:at + 1] and words[at][1] != "(":
        return True                                     # not a call
    depth = 0
    for i in range(at, len(words)):
        depth += {"(": 1, "[": 1, "{": 1, ")": -1, "]": -1, "}": -1}.get(words[i][1], 0)
        if depth == 1 and words[i][1] == ",":
            return [w[0] for w in words[i + 1:i + 2]] == ["text"] and words[i + 2:i + 3] != [] and words[i + 2][1] in ",)"
        if not depth:
            break
    return False


def _words(snippet: str) -> Optional[list]:
    """The code's words without comments, or None when it can name an attribute without spelling it."""
    words, _plain = code_refs._tokens(snippet, code_refs.VEX)
    for i, (kind, text, _start, _end) in enumerate(words):
        if kind == "line" or "`" in text or kind == "name" and text in _MAKES_TEXT:
            return None
        beside = [w for w in (words[i - 1] if i else None, *words[i + 1:i + 2]) if w]
        if kind == "text" and ("\\" in text or any(w[1] == "+" or w[0] == "text" for w in beside)):
            return None
        if kind == "name" and text in ("s", "d") and [w[1] for w in words[i + 1:i + 2]] == ["@"]:
            return None                                 # a text or dictionary attribute
        if kind == "name" and text in _ASKS_BY_NAME and not _spelled_out(words, i + 1):
            return None
    return words


def _wrangle_replaces(node: Any, cls: str, name: str) -> bool:
    """A wrangle on everything that names the attribute once, to set it: "v@Cd = {1, 0, 0};", at a place
    that always runs."""
    over = walk.token(node.parm("class"))
    works_on = {"primitive": "prim", "detail": "global"}.get(over, over)
    words = _words(str(ask(node.parm("snippet"), "unexpandedString", "") or ""))
    if works_on != cls or words is None or str(ask(node.parm("group"), "evalAsString", "x") or "").strip():
        return False
    exports = node.parm("vex_exportlist") or node.parm("exportlist")
    if exports is not None and str(ask(exports, "evalAsString", "")) != "*":
        return False
    place, hits = code_refs._Place(), []
    for i, (kind, text, _start, _end) in enumerate(words):
        if name in text:
            after = [w[1] for w in words[i + 1:i + 3]]
            hits.append(kind == "name" and text == name and i > 0 and words[i - 1][1] == "@" and place.runs
                        and after[:1] == ["="] and after[1:] != ["="])
        place.token(kind, text)
    return hits == [True]


def check_later(node: Any, ways: Optional[List[Tuple[Any, ...]]], difference: Optional[Difference],
                meter: walk.Meter, reasons: Reasons) -> None:
    """Whether something further down replaces all that the node changed. ``ways`` holds the nodes
    after it, in order, for every way to the output; None when a way isn't only nodes. The change is
    gone only when it is gone on each of them."""
    path = node.path()
    if difference is None or difference.shape or difference.unsure or not difference.changed:
        reasons.default("overwritten", not_checked(
            "overwritten", f"What {path} changes could not be reduced to attributes that can be followed."))
        return
    keys = [k for k in difference.changed if k[0] in _CLASSES]
    if len(keys) != len(difference.changed) or not ways:
        reasons.default("overwritten", not_checked(
            "overwritten", "The change goes on by ways that were not followed." if not ways else
            f"{path} changes groups, and those were not followed."))
        return
    said = [_gone_on(node, way, keys, meter) for way in ways]
    left = [c for c in said if c.state != FOUND]
    if left:
        reasons.default("overwritten", next((c for c in left if c.state == NOT_CHECKED), left[0]))
        return
    for check in dict.fromkeys(said):
        reasons.add(check)


def _rows(values: Any, size: int) -> Any:
    """One entry per element from what ``_values`` holds."""
    if isinstance(values, (bytes, bytearray)):
        return np.frombuffer(values, np.uint32).reshape(-1, size)
    if isinstance(values, (tuple, list)) and size > 1 and len(values) % size == 0:
        return [tuple(values[i:i + size]) for i in range(0, len(values), size)]
    return list(values) if isinstance(values, (tuple, list)) else [values]


def _of(geo: Any, key: Tuple[str, str], meter: walk.Meter) -> Any:
    """(size, rows) of an attribute, () when the geometry has none, None when it can't be read."""
    listed = _attribs(geo)
    if listed is None:
        return None
    if key not in listed:
        return ()
    held = _values(geo, key[0], listed[key], meter)
    return None if held is None else (held[:2], [held[2]] if key[0] == "global" else _rows(held[2], held[0]))


def _made(node: Any, key: Tuple[str, str], meter: walk.Meter) -> Any:
    """(kind, all values, which of them the node wrote, whether that is all it wrote): those of the elements
    that differ from its input. () when what it did was to take the attribute away, None when that can't be told."""
    feeds = [f for f in walk.inputs(node) if f.index == 0 and f.node is not None and not f.output]
    before, after = held_geometry(feeds[0].node) if feeds else None, held_geometry(node)
    if before is None or after is None:
        return None
    old, new = _of(before, key, meter), _of(after, key, meter)
    if old is None or not new:
        return new
    if not old or old[0] != new[0] or len(old[1]) != len(new[1]):
        return (new[0], new[1], *_filled_in(node, before, key, new[1], meter))
    elif isinstance(new[1], np.ndarray):
        mine = (new[1] != old[1]).any(axis=1)
    else:
        mine = np.array([a != b for a, b in zip(old[1], new[1])], bool)
    return (new[0], new[1], mine, True) if mine.any() else None


def _filled_in(node: Any, before: Any, key: Tuple[str, str], rows: Any, meter: walk.Meter) -> Tuple[Any, bool]:
    """(which elements of a new attribute the node wrote, whether that is certain). The others hold what Houdini
    fills in: its group says which they are, else any value that isn't 0 or 1 was written."""
    text = str(ask(node.parm("group"), "evalAsString", "") or "").strip() if node.parm("group") is not None else ""
    group = (_groups(before, key[0]) or {}).get(text)
    members = _members(group, key[0], meter) if group is not None and not ask(node.parm("negate"), "eval", 0) else None
    if members:
        mine = np.zeros(len(rows), bool)
        mine[list(members)] = True
        return mine, True
    mine = np.array([bool(set(np.asarray(r).tolist()) - {0, 0x3F800000, 1}) if isinstance(rows, np.ndarray) else bool(r)
                     for r in rows], bool)
    return (mine, False) if mine.any() else (np.ones(len(rows), bool), False)


def _words_of(rows: Any) -> list:
    return [r.tobytes() for r in rows] if isinstance(rows, np.ndarray) else [str(r) for r in rows]


def _kept(node: Any, way: Tuple[Any, ...], key: Tuple[str, str], meter: walk.Meter) -> Tuple[Optional[bool], Any]:
    """(whether what the node wrote is still on the last result, the node that took it off). The elements are
    followed by number while their count stays, and by place where a node deletes or adds some. None when
    the values are there and might as well be another element's."""
    made = _made(node, key, meter)
    if made is None:
        return None, None
    if made and max([len(made[1]), *(_count(held_geometry(n), key[0]) or 0 for n in way)]) > _TOPOLOGY_LIMIT:
        return None, None                               # element by element takes too long
    if not made:                                        # taken away here
        back = _of(held_geometry(way[-1] if way else node), key, meter)
        return (True if back == () else None), None
    kind, rows, mine, sure = made
    plain, cut = not sure and mine.all(), False         # nothing sets what was written apart from what was filled in
    wrote, here, lost = {w for w, m in zip(_words_of(rows), mine) if m}, held_geometry(node), False
    for later in way:
        geo = held_geometry(later)
        now = _of(geo, key, meter)
        if now is None or now and now[0] != kind:
            return None, None
        if not now:
            return False, later
        cut = cut or len(now[1]) != len(rows)
        if wrote.isdisjoint(_words_of(now[1])):
            return (False, later) if sure or not len(now[1]) else (None, None)
        if not lost:
            mine, lost, gone = _followed(here, geo, key, rows, now[1], mine, walk.type_name(later), meter)
            if gone:
                return (False, later) if sure else (None, None)
        here, rows = geo, now[1]
    return (None if lost or plain and cut else True), None


def _followed(before: Any, after: Any, key: Tuple[str, str], old: Any, new: Any, mine: Any, kind: str,
              meter: walk.Meter) -> Tuple[Any, bool, bool]:
    """(which elements hold the change after one more node, whether that can't be told, whether they are gone)"""
    if len(old) == len(new):
        same = kind not in ("sort", "reverse", "blast", "merge", "object_merge", "switch") or key[0] == "global" or \
            _count(before, key[0]) == _count(after, key[0]) and _words_of(old) == _words_of(new) and mine.all()
        return mine, not same, False
    places = [_of(g, ("point", "P"), meter) for g in (before, after)] if key[0] == "point" else [None, None]
    if not places[0] or not places[1]:
        return mine, True, False
    was, now = _words_of(places[0][1]), _words_of(places[1][1])
    moved = {p for p, m in zip(was, mine) if m}
    if moved & {p for p, m in zip(was, mine) if not m}:         # two at one place, and only one was changed
        return mine, True, False
    left = np.array([p in moved for p in now], bool)
    if left.any():
        return left, len(now) > len(was) and len(set(now)) < len(now), False
    return mine, True, set(now) <= set(was)


def _gone_on(node: Any, way: Tuple[Any, ...], keys: list, meter: walk.Meter) -> Check:
    """What one way does with the change. FOUND only when nothing on it made use of the old values, or
    when all that may have used them is replaced as well."""
    path, left, before = node.path(), set(keys), held_geometry(node)
    doubt: Optional[Check] = None
    grouped: Optional[Check] = None
    for later in way:
        if walk.category(later) != "Sop":
            return doubt or not_checked("overwritten", f"{later.path()} isn't geometry, so nothing after it was "
                                        "compared.", later.path())
        after = held_geometry(later)
        if before is None or after is None:
            return doubt or not_checked("overwritten", f"{later.path()} is not up to date, so nothing after it was "
                                        "compared.", later.path())
        wiped = {k: _replaces(later, k, before, after) for k in left}
        rule = {"color": "W11", "attribwrangle": "W22"}.get(walk.type_name(later), READ)
        if not all(wiped[k] or leaves_alone(later, k[1], meter) for k in left):
            step = compare(before, after, meter)
            groups = [k for k in step.changed if k[0] not in _CLASSES]
            if groups and not step.shape and not step.unsure:       # it only sorts elements into groups
                step = Difference(tuple(k for k in step.changed if k not in groups))
                if not (walk.type_name(later) == "groupcreate" and all(n not in ("P", "N") for _c, n in left)):
                    grouped = grouped or not_checked("overwritten", f"{later.path()} changes the group {groups[0][1]}. Whether it "
                                                     "looks at the old values for that can't be told by looking.", later.path())
            if step.shape or step.unsure:
                return doubt or not_checked("overwritten", f"{later.path()} rebuilds the geometry, so values can't be "
                                            "followed past it.", later.path())
            mixed = [k for k in step.changed if not wiped.get(k)]
            if mixed:
                what = ", ".join(n for _c, n in step.changed[:3])
                doubt = doubt or not_checked("overwritten", f"{later.path()} also changes {what}. Whether it uses or "
                                             "replaces the old values can't be told by looking.", later.path())
                left |= set(mixed)              # these may hold something of the change now
        # A color node may give out the very values that came in: still a full replacement.
        done = sorted(k for k in left if wiped.get(k))
        left -= set(done)
        if not left:
            return _replaced(node, later, done, wiped, before, after, rule, meter, doubt) if doubt or not grouped else grouped
        before = after
    end = doubt or _at_the_end(node, way, left, before, meter)
    return grouped if grouped and end.state == FOUND else end


def _at_the_end(node: Any, way: Tuple[Any, ...], left: set, shown: Any, meter: walk.Meter) -> Check:
    """No node on the way replaced the change. Whether it is on what is seen is read there."""
    path, last = node.path(), (way[-1] if way else node).path()
    kept = {k: _kept(node, way, k, meter) for k in sorted(left)}
    names = ", ".join(dict.fromkeys(n for _c, n in kept))
    if all(still is False for still, _by in kept.values()):
        by = max((by for _still, by in kept.values()), key=way.index).path()
        return found("overwritten", f"Nothing of the {names} that {path} sets is left after {by}, so the change isn't in "
                     "what you see.", by, f"The elements it changes were looked for in the result of {by}.",
                     f"Look at what {by} removes.", ground=READ)
    covered = _covered(shown, left)
    if covered:
        name, cls = covered
        return found("overwritten", f"{path} changes {name}, but the geometry that is shown has {name} on its {cls} too, "
                     "and that one is used.", last, "Read from the attributes of the output.",
                     f"Set {name} on the {cls}, or delete it there.", ground="W19")
    seen = ", ".join(dict.fromkeys(n for (_c, n), (still, _by) in kept.items() if still))
    if not seen:
        return not_checked("overwritten", f"Whether the {names} that {path} sets is still there at {last} can't be told: "
                           "elements were added or removed on the way.", last)
    return ruled_out("overwritten", f"The change of {seen} at {path} is there at {last}.", path,
                     "Followed node by node, values compared.")


def _replaced(node, last, done: list, wiped: dict, before: Any, after: Any, rule: str, meter, doubt=None) -> Check:
    name, how = done[-1][1], wiped[done[-1]]
    if rule == "W22" and set(done) <= set(compare(before, after, meter).changed):
        rule = READ                 # other values than came in: its code does write them, whatever it may list
    same = compare(held_geometry(node), after, meter)
    if not same.changed and not same.shape:
        return ruled_out("overwritten", f"{last.path()} {how}, but the values come out the same.", last.path())
    return found("overwritten", f"{last.path()} comes after {node.path()} and {how}, so the change is gone there.",
                 last.path(), f"Nothing between {node.path()} and {last.path()} uses {name}." if doubt is None else
                 f"Every attribute that differs between {node.path()} and {last.path()} is replaced by then.",
                 f"Change {last.path()} instead, or move {node.path()} after it.", ground=rule)
