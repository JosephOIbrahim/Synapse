"""Where does this come from? One question about a node, answered with the chain that made it.

    trace(node, what, budget=None, hou=None) -> facts.Answer

``node`` can be given as a path too. It is a SOP, an object (its displayed SOP), a LOP or a LOP network (its displayed LOP).
``what`` on geometry is an attribute or a group: "Cd", "primitive Cd", "group top". In Solaris it
is a prim and one of its properties: "/lights/key.inputs:exposure", "/lights/key exposure",
"/geo/chair material".

``steps`` run from the origin to the node asked about; nodes the data only passed through are
counted in ``passed``. In Solaris the last step that CREATED or CHANGED the value is the one that
sets it, and ``loses`` holds opinions that are there and don't win. ``setting`` is the parameter that
holds the value, when its number is the value and the node is shown to have written it.

A setting, or its path, with no ``what``: where the setting's own value comes from.

Nothing cooks unless ``budget.cook`` is True: a node that would have to cook gives NEEDS_COOK.
"""
from __future__ import annotations

import logging
import re
from dataclasses import replace
from typing import Any, Dict, List, Optional, Tuple

from . import walk
from .facts import (CANNOT_TELL, CREATED, CHANGED, INSIDE, NEEDS_COOK, NOT_FOUND, PARTLY, PASSED, PROVEN, REBUILT, UNKNOWN,
                    Answer, Budget, Step)

_log = logging.getLogger(__name__)
_FRIENDLY = {"color": "Cd", "colour": "Cd", "normal": "N", "normals": "N", "uvs": "uv",
             "position": "P", "positions": "P", "points": "P", "velocity": "v", "alpha": "Alpha", "material": "shop_materialpath"}
_SHADED = ("Cd", "Alpha", "N", "uv", "v")        # where the viewport picks one kind of element over another
_CLS = {"point": "point", "points": "point", "prim": "prim", "primitive": "prim", "prims": "prim",
        "vertex": "vertex", "detail": "detail", "global": "detail", "edge": "edge"}


def trace(node: Any, what: str = "", *, budget: Optional[Budget] = None, hou: Any = None) -> Answer:
    hou = walk._hou(hou)
    meter = walk.Meter(budget)
    what, asked = str(what or "").strip(), walk.find(node, hou)
    if asked.node is None:
        return _answer(meter, hou, f"{what} on {asked.name}" if what else asked.name, asked.name, NOT_FOUND,
                       notes=[f"There is no node or setting at {asked.name}."])
    if asked.parms and what in ("", "value", asked.name, asked.name.rpartition("/")[2]):
        from . import trace_parm  # noqa: PLC0415 -- it answers with this module's _answer
        return trace_parm.trace(list(asked.parms), asked.name, meter, hou)
    node = asked.node
    kind, flags = walk.category(node), []
    if kind in ("Lop",) or _is_lop_network(node):
        from . import trace_lop  # noqa: PLC0415 -- needs pxr, which only Solaris questions do
        return trace_lop.trace(node, what, meter, hou)
    if kind == "Object":
        inner = walk.result(node, 0, hou)
        if inner.node is None:
            return _answer(meter, hou, f"{what} on {node.path()}", node.path(), NOT_FOUND,
                           notes=[f"{node.path()} shows no geometry: {inner.why}."])
        flags = [f"This is about {inner.node.path()}, which has the display flag. The render flag is on "
                 f"{other.path()}." for other in inner.others]
        node = inner.node
    if walk.category(node) == "Vop":
        return _shader(node, what, meter, hou)
    if walk.category(node) != "Sop":
        return _answer(meter, hou, f"{what} on {node.path()}", node.path(), UNKNOWN,
                       notes=["Only geometry, Solaris and shader nodes can be traced."])
    answer = _sop(node, what, meter, hou)
    return replace(answer, notes=tuple(flags) + answer.notes) if flags else answer


def _is_lop_network(node: Any) -> bool:
    kids = walk.ask(node, "childTypeCategory")
    return kids is not None and kids.name() == "Lop" and walk.category(node) in ("Manager", "Object", "Sop")


def _shader(node: Any, what: str, meter: walk.Meter, hou: Any) -> Answer:
    """An input of a shader node, as "base color"."""
    from . import trace_shader  # noqa: PLC0415

    asked, name = f"{what} on {node.path()}", trace_shader.input_named(node, what)
    if not name:
        return _answer(meter, hou, asked, node.path(), NOT_FOUND, notes=[f"{node.path()} has no input called {what}."])
    engine = trace_shader.ShaderTrace(meter, hou)
    try:
        steps = engine.follow(node, name)
    except walk.OverBudget as limit:
        meter.skip(node.path(), f"stopped here: {limit}")
        return _answer(meter, hou, asked, node.path(), UNKNOWN)
    steps, _more = way_down(steps, engine.through, node)
    shown = any(s.did in (CREATED, CHANGED, REBUILT) for s in steps)
    return _answer(meter, hou, asked, node.path(), PROVEN if engine.whole and shown else PARTLY if shown else UNKNOWN, steps)


# ------------------------------------------------------------------ geometry


def wanted(what: str) -> Tuple[str, str, bool, str]:
    """(name, class or "", is a group, component or "") from "v@Cd", "primitive Cd.r", "point group top"."""
    words = what.replace("@", " @ ").split()
    if "@" in words:                    # VEX style: f@mask, v@Cd, @Cd
        words = words[words.index("@") + 1:]
    cls, group = "", False
    while len(words) > 1:
        word = words[0].lower()
        if word in _CLS:
            cls = _CLS[word]
        elif word == "group":
            group = True
        elif word not in ("the", "attribute", "attrib"):
            break
        words = words[1:]
    if len(words) > 1 and words[-1].lower() in ("group", "attribute", "attrib"):
        group = group or words[-1].lower() == "group"
        words = words[:-1]
    name = " ".join(words)
    part = re.fullmatch(r"(\w+)\.([xyzwrgba])", name)
    return (part.group(1), cls, group, part.group(2)) if part else (name, cls, group, "")


def _sop(node: Any, what: str, meter: walk.Meter, hou: Any) -> Answer:
    from . import trace_sop  # noqa: PLC0415 -- numpy
    from . import trace_values as tv  # noqa: PLC0415

    name, cls, group, part = wanted(what)
    asked = f"{what} on {node.path()}"
    cook = meter.budget.cook
    if not cook and not walk.cooked(node):
        return _answer(meter, hou, asked, node.path(), NEEDS_COOK, would_cook=would_cook(node, meter))
    reader = tv.Reader(meter, hou, cook)
    engine = trace_sop.SopTrace(reader, meter, hou)
    try:
        want, notes = _settle(reader, node, name, cls, group)
        if want is None:
            here = reader.out(node, 0, tv.Want(name, cls or "point", group))
            if not here.read:
                meter.skip(node.path(), here.why)
                return _answer(meter, hou, asked, node.path(), UNKNOWN, notes=notes)
            return _answer(meter, hou, asked, node.path(), NOT_FOUND,
                           notes=notes + _lost(reader, node, name, cls, group, here, hou))
    except walk.OverBudget as limit:
        meter.skip(node.path(), f"stopped here: {limit}")
        return _answer(meter, hou, asked, node.path(), UNKNOWN)
    if want.name != name and want.name.lower() == name.lower():
        asked = f"{what.replace(name, want.name, 1)} on {node.path()}"
    if part:
        notes.append(f"The whole of {want.name} is followed, not {part} alone.")
    here = reader.out(node, 0, want)
    if not here.read:
        meter.skip(node.path(), here.why)
        return _answer(meter, hou, asked, node.path(), UNKNOWN, notes=notes)
    if not here.carries:
        return _answer(meter, hou, asked, node.path(), NOT_FOUND,
                       notes=notes + [f"{want} is there, but the geometry is empty."])
    trail = engine.follow(node, 0, want)
    notes += engine.notes
    try:
        block = walk.block_around(node, meter=meter)
    except walk.OverBudget as limit:
        meter.skip(node.path(), f"whether it sits in a loop was not looked at to the end: {limit}")
        block = None
    except Exception:  # noqa: BLE001 -- only a remark hangs on it
        _log.debug("trace: the loop around %s could not be read", node.path(), exc_info=True)
        block = None
    if block is not None:
        notes.append(f"{node.path()} sits inside a {block.kind} that ends at {block.end.path()}. "
                     "What is read is its last pass.")
    if walk.time_dependent(node):
        notes.append("The geometry changes over time. This answer is for this frame.")
    if not cook:
        again = reader.recooked()
        if again:
            notes.append(f"Houdini worked out {again[0]}" + (f" and {len(again) - 1} more" if
                         len(again) > 1 else "") + " again to read it, though it had called it current.")
    if reader.sampled:
        (name, some, every), where = next(iter(reader.sampled.values())), list(reader.sampled)
        notes.append(f"{name} is large, so on {where[0]}" + (f" and {len(where) - 1} more" if len(where) > 1 else "") +
                     f" only {some:,} of its {every:,} values were compared, spread over all of it. They are the same. "
                     "A change to a few others would be missed.")
    steps, more = way_down(trail.steps, engine.through, node)
    told = [s for s in trail.steps if s.did != CANNOT_TELL]
    state = PROVEN if trail.whole and told and not reader.sampled else PARTLY if told else UNKNOWN
    return _answer(meter, hou, asked, node.path(), state, steps, trail.passed - more, notes)


def _settle(reader, node, name: str, cls: str, group: bool):
    """(what exactly to follow, remarks), or (None, remarks) when the node has nothing by that name."""
    from .trace_values import WORD, Want  # noqa: PLC0415

    tries = [(name, group)] + ([(name, True)] if not group else [])
    if name.lower() in _FRIENDLY and not group:
        tries.append((_FRIENDLY[name.lower()], False))
    for text, as_group in tries:
        has = reader.out(node, 0, Want(text, cls or "point", as_group)).has
        if cls and cls not in has:
            if has:
                return None, [f"{text} is there on {' and '.join(WORD[c] for c in has)}, not on {WORD[cls]}."]
            continue
        if has:
            pick = cls or next(iter(has))
            rest = [WORD[c] for c in has if c != pick]
            notes = [f"{text} is also there on {' and '.join(rest)}. This answer is about "
                     f"{WORD[pick]}."] if rest else []
            if rest and text in _SHADED and not as_group:
                notes.append(f"In the viewport the one on {WORD[next(iter(has))]} wins.")
            return Want(text, pick, as_group), notes
    close = _by_capitals(_names(reader.out(node, 0, Want(name, cls or "point", group)).geo), name)
    if len(close) == 1:                     # not among the tries above, so it differs, and only one name does
        want, notes = _settle(reader, node, close[0], cls, group)
        said = f"There is no {name}. Names count capitals, so this follows {close[0]}."
        return want, [said] + notes if want is not None else notes
    return None, []


def _by_capitals(names: List[str], name: str) -> List[str]:
    return [n for n in names if n.lower() == name.lower() and n != name]


def _names(geo: Any) -> List[str]:
    found: List[str] = []
    for method in ("pointAttribs", "primAttribs", "vertexAttribs", "globalAttribs", "pointGroups", "primGroups"):
        found += [a.name() for a in walk.ask(geo, method, ()) or ()]
    return list(dict.fromkeys(found))


def _object_look(node, name: str) -> List[str]:
    """What the object itself puts on geometry that has no color or material of its own."""
    home = walk.ask(node, "parent")
    while home is not None and walk.category(home) != "Object":
        home = walk.ask(home, "parent")
    if home is None:
        return []
    name = _FRIENDLY.get(name.lower(), name)
    if name == "Cd" and walk.ask(home.parm("use_dcolor"), "eval", 0):
        return [f"{home.path()} shows a color of its own in the viewport. That one is on the object, not on the "
                "geometry."]
    path = str(walk.ask(home.parm("shop_materialpath"), "evalAsString", "") or "")
    if name == "shop_materialpath" and path:
        return [f"{home.path()} has the material {path}, set on the object at {home.path()}/shop_materialpath."]
    return []


def _lost(reader, node, name, cls, group, here, hou) -> List[str]:
    """Remarks for something that isn't there: what is, and the last node that still had it."""
    from .trace_values import Want  # noqa: PLC0415

    names = _names(here.geo)
    notes = [f"The geometry has {', '.join(names[:12])}, and no {name}." if names else "It has no attributes at all."]
    close = _by_capitals(names, name)
    if close:
        notes.append(f"Names count capitals: did you mean {' or '.join(close)}?")
        return notes
    notes += _object_look(node, name)
    if here.packed:
        notes.append("It holds packed geometry. What is inside the packed pieces was not read.")
    want, below = Want(name, cls or "point", group), node
    for _ in range(500):
        feeds = [f for f in walk.inputs(below) if f.node is not None]
        had = None
        for feed in feeds:
            out = reader.out(feed.node, feed.output, want)
            if not out.read:
                return notes
            if (cls in out.has) if cls else out.has:
                had = feed
        if had is not None:
            notes.append(f"{had.node.path()} still has {want.name}. It is gone after {below.path()}.")
            return notes
        if not feeds:
            return notes
        below = feeds[0].node
    return notes


# ------------------------------------------------------------------ the answer


def way_down(steps: List[Step], through: Dict[str, Any], target: Any) -> Tuple[List[Step], int]:
    """The steps with the way back up put in, and how many steps that adds. ``through`` holds the
    subnets and assets whose result was followed inside. A maker three levels down with nothing after it
    would be a name with no way to it. Where a step further out follows, its path already tells;
    shader subnets are always told, as a material hides its nodes best."""
    out: List[Step] = []
    known = {s.path for s in steps}
    for i, step in enumerate(steps):
        out.append(step)
        after = steps[i + 1].path if i + 1 < len(steps) else target.path()
        place = step.path.rpartition("/")[0]
        while place and not (after == place or after.startswith(place + "/")):
            node = through.get(place)
            if node is not None and place not in known and (i + 1 == len(steps) or walk.category(node) == "Vop"):
                known.add(place)
                out.append(Step(place, walk.type_name(node), walk.label(node), PASSED,
                                "What comes out of it is made inside.", via=INSIDE, locked=walk.locked(node), placed=walk.placed(node)))
            place = place.rpartition("/")[0]
    return out, len(out) - len(steps)


def would_cook(node: Any, meter: walk.Meter, limit: int = 40) -> Tuple[str, ...]:
    """The nodes Houdini would work out to read ``node``, nearest first, as far as wires show."""
    found, todo, seen = [], [node], set()
    while todo and len(found) < limit and not meter.late:
        at = todo.pop(0)
        if at.path() in seen or walk.cooked(at):
            continue
        seen.add(at.path())
        found.append(at.path())
        todo += [f.node for f in walk.inputs(at) if f.node is not None]
        todo += [link.node for link in walk.imports(at)[0]]
    return tuple(found)


def _answer(meter, hou, asked, target, state, steps=(), passed=0, notes=(), loses=(), would_cook=()) -> Answer:
    unread, notes = tuple(meter.budget.unread), tuple(dict.fromkeys(notes))
    return Answer(asked=asked, target=target, state=state, steps=tuple(steps), passed=passed,
                  frame=walk.ask(hou, "frame"), unread=unread,
                  loses=tuple(loses), notes=notes, looked=meter.budget.used_nodes,
                  seconds=round(meter.seconds, 3), would_cook=tuple(would_cook),
                  labels=walk.labels(hou, [asked, target], steps, unread, notes, loses))
