"""Read a build_graph request the way it was plainly meant, before it is checked.

One light after a named node took a local model four tries. Its calls said what they wanted:
a wire from "/stage/chair", "source" and "target" for "from" and "to", the lists as JSON text,
"rectlight" for a light that is a rectangle. Each was refused, and each refusal cost a round.

``read`` turns those into the form the build takes. A node it brings in is a live one, for wiring
only. What can be read two ways stays as it was sent, so the check after it still refuses that.

``place`` then wires what was sent without a place. A new light with nothing above it, wired into
a node whose only input is taken, goes into that wire; a lone new light or camera goes before the
render settings, or after the node that is shown. No wire of the artist's is lost by either, and each says what it did.

Pure Python: ``live`` and ``around`` answer what is in the network.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_ENDS = {"from": ("source", "src", "from_node", "from_id"), "to": ("target", "dst", "dest", "to_node", "to_id")}
#: Lights that were nodes of their own before Houdini 22. Now they are one node with a type to pick.
_SHAPES = {
    "rectlight": "UsdLuxRectLight", "arealight": "UsdLuxRectLight", "quadlight": "UsdLuxRectLight",
    "disklight": "UsdLuxDiskLight", "spherelight": "UsdLuxSphereLight",
    "cylinderlight": "UsdLuxCylinderLight", "pointlight": "point",
}


def _as_list(value: Any) -> Any:
    """A list that was sent as its JSON text, or as one lone entry."""
    if isinstance(value, str) and value.lstrip()[:1] in ("[", "{"):
        try:
            value = json.loads(value)
        except ValueError:
            return value
    return [value] if isinstance(value, dict) and value else value


def _wire(conn: Any) -> Any:
    if not isinstance(conn, dict):
        return conn
    conn = dict(conn)
    for end, others in _ENDS.items():
        said = [conn[key] for key in others if key in conn]
        if end not in conn and len(said) == 1:
            conn[end] = said[0]
            for key in others:
                conn.pop(key, None)
    return conn


def _light(spec: Dict[str, Any], notes: List[str]) -> Dict[str, Any]:
    shape = _SHAPES.get(str(spec.get("type", "")).lower().replace("_", "").split("::")[0])
    parms = spec.get("parms", {})
    if (str(spec.get("type", "")).lower().split("::")[0] == "light" and not spec.get("existing") and isinstance(parms, dict)
            and re.fullmatch(r"(?:UsdLux)?dome(?:light)?(?:_1)?", str(parms.get("lighttype", "")), re.I)):
        notes.append("Node '%s': a light has no dome among its types, so it is a domelight" % spec.get("id"))
        return dict(spec, type="domelight", parms={k: v for k, v in parms.items() if k != "lighttype"})
    if shape is None or spec.get("existing") or not isinstance(parms, dict):
        return spec
    notes.append("Node '%s': there is no %s node, so it is a light with lighttype %s"
                 % (spec.get("id"), spec["type"], parms.get("lighttype", shape)))
    return dict(spec, type="light", parms=dict({"lighttype": shape}, **parms))


#: What the one thing asked for is as a node. Not a material: its library would be built empty.
_ASKED = {"light": "light", "camera": "camera", "null": "null"}
_LIGHT_PARM = re.compile(r"lighttype|xn__inputs(?:intensity|exposure|color)_.*", re.I)
_CAMERA_PARM = re.compile(r"(?:focalLength|focusDistance|horizontalAperture|verticalAperture)(?:_.*)?", re.I)
_LENS_OR_LIGHT = re.compile(r"(?:light|camera|cam)\Z", re.I)
_ADDS = {"materiallibrary", "assignmaterial", "karmarendersettings", "karmarenderproperties", "rendersettings", "xform",
         "editproperties", "null"}
#: "light_linker", "camera_rig": named after a light or a camera, and something else.
_NOT_ONE = {"link", "links", "linker", "mixer", "filter", "rig", "group", "xform", "transform", "edit", "settings", "target",
            "null", "parent", "merge", "switch", "instancer", "mat", "material", "geo", "stand", "body", "house"}


def _type_of(spec: Dict[str, Any], asked: Optional[str]) -> Optional[str]:
    """The type of a new node that was sent without one, from its values, its name or, for a
    single new node, the one thing the artist asked for. None when nothing says it."""
    parms = spec.get("parms") if isinstance(spec.get("parms"), dict) else {}
    names = [word.lower() for word in re.findall(r"[A-Z]?[a-z]+|[A-Z]+", str(spec.get("name") or spec["id"]))]
    said = set()
    if not _NOT_ONE & set(names):
        if names and "dome" in names:
            said.add("domelight")
        elif names and (names[-1] in ("light", "lamp", "keylight", "rimlight", "backlight", "spotlight") or names[0] == "light"):
            said.add("light")
        if names and {names[0], names[-1]} & {"cam", "camera"}:
            said.add("camera")
    if any(_CAMERA_PARM.fullmatch(name) for name in parms):
        said.add("camera")
    if any(_LIGHT_PARM.fullmatch(name) for name in parms) and "domelight" not in said:
        said.add("light")
    if not said and asked in _ASKED and not (_NOT_ONE - {asked}) & set(names):
        said.add(_ASKED[asked])
    return said.pop() if len(said) == 1 else None


def _path_of(spec: Dict[str, Any], parent: str) -> str:
    path = spec.get("path")
    return path if isinstance(path, str) and path else "%s/%s" % (parent.rstrip("/"), spec.get("name") or spec["id"])


def read(nodes: Any, connections: Any, display: Any, parent: str,
         live: Callable[[List[str]], Dict[str, bool]], asked_for: Optional[str] = None) -> Tuple[Any, Any, Any, List[str]]:
    """``nodes``, ``connections`` and ``display_node`` in the build's own form, and a line for
    each thing that was read as something else. Never raises on an odd shape: it is left as sent."""
    notes: List[str] = []
    nodes, connections = _as_list(nodes), _as_list(connections)
    if not isinstance(nodes, list) or not isinstance(connections, list) \
            or not all(isinstance(spec, dict) and isinstance(spec.get("id"), str) and spec["id"] for spec in nodes):
        return nodes, connections, display, notes
    connections = [_wire(conn) for conn in connections]
    nodes = [_light(spec, notes) for spec in nodes]
    nodes = [dict(spec, name=spec["id"]) if spec.get("existing") is True and not spec.get("name") and not spec.get("path")
             else spec for spec in nodes]

    ids = {spec["id"] for spec in nodes}
    by_path: Dict[str, List[str]] = {}
    for spec in nodes:
        by_path.setdefault(_path_of(spec, parent), []).append(spec["id"])

    def listed(ref: Any) -> Any:
        """The id of the listed node that ``ref`` names, by its name or its path."""
        if not isinstance(ref, str) or not ref or ref in ids:
            return ref
        found = by_path.get(ref if ref.startswith("/") else "%s/%s" % (parent.rstrip("/"), ref), ())
        return found[0] if len(found) == 1 else ref

    for conn in connections:
        if isinstance(conn, dict):
            conn.update({end: listed(conn[end]) for end in ("from", "to") if end in conn})
    display = listed(display)
    ends = [conn.get(end) for conn in connections if isinstance(conn, dict) for end in ("from", "to")] + [display]
    missing = [ref for ref in dict.fromkeys(e for e in ends if isinstance(e, str) and e) if ref not in ids]
    # A node with no type and no values, that is there already: it is listed to be wired.
    bare = [spec for spec in nodes if not spec.get("type") and not spec.get("parms") and "existing" not in spec]
    untyped = [spec for spec in nodes if not spec.get("type") and not spec.get("existing")]
    named = {spec["id"]: "%s/%s" % (parent.rstrip("/"), spec.get("name") or spec["id"]) for spec in untyped}
    asked = list(dict.fromkeys(missing + [_path_of(spec, parent) for spec in untyped] + list(named.values())))
    there = live(asked) if asked else {}
    nodes = [dict(spec, existing=True, path=_path_of(spec, parent)) if spec in bare and there.get(_path_of(spec, parent))
             else spec for spec in nodes]
    # A new node with no type. Only where Houdini said that nothing has its name or its path.
    one_new = sum(not spec.get("existing") for spec in nodes) == 1
    for at, spec in enumerate(nodes):
        if spec in untyped and there.get(_path_of(spec, parent)) is False and there.get(named[spec["id"]]) is False:
            kind = _type_of(spec, asked_for if one_new else None)
            if kind:
                notes.append("Node '%s' was sent without a type, so it was read as a %s" % (spec["id"], kind))
                nodes[at] = _light(dict(spec, type=kind), notes)
    for ref in missing:
        if there.get(ref):
            nodes.append({"id": ref, "existing": True, "path" if ref.startswith("/") else "name": ref})
    return nodes, connections, display, notes


# --- a place for what was sent without one ---------------------------------------------------

def _chain(tail: str, new: Dict[str, Any], into: Dict[str, List[str]]) -> Optional[List[str]]:
    """The new nodes that end in ``tail``, first to last, when they are one line with nothing
    live above it. Else None."""
    line = [tail]
    while True:
        above = into.get(line[0], [])
        if not above:
            return line
        if len(above) > 1 or above[0] not in new or above[0] in line:
            return None
        line.insert(0, above[0])


def only_adds(type_name: Any) -> bool:
    """Whether a /stage node of this type adds to the scene that comes in, so that alone, in the place
    of a wire, it takes that scene out of the picture. A cube or a sublayer can stand for what was there."""
    base = str(type_name).split("::")[0]
    return bool(_LENS_OR_LIGHT.search(base)) or base.lower() in _ADDS


def _nothing_given_up(connections, new, into) -> Any:
    """``connections`` without a ``replace`` that would cost the scene: on a wire into a new node,
    which has nothing to give up, and on one from new nodes that only add to what comes in while
    nothing feeds them."""
    def _costs(conn):
        if conn.get("replace") is not True:
            return False
        if conn["to"] in new:
            return True
        if conn["from"] not in new:
            return False
        line = _chain(conn["from"], new, into)
        return bool(line) and all(only_adds(new[name]["type"]) for name in line)

    return [{key: value for key, value in conn.items() if key != "replace"} if _costs(conn) else conn
            for conn in connections]


def _in_the_picture(nodes, connections, parent, new, live, around, any_place) -> Optional[Tuple[Any, Any, List[str]]]:
    """New lights and cameras put where the picture gets them: before the render settings that end the
    chain on display, else after the node on display.

    That is for a request that names no place, also when the call hangs them beside that chain, and for
    a call that wires them into the render settings: a Karma one has a second input, and a light in it
    is not in the picture. None when the call or the network says otherwise."""
    paths = {name: path for path, name in live.items()}
    line, start, goal = list(new), next(iter(live)) if len(live) == 1 else None, None
    if connections:
        first = [conn for conn in connections if conn["from"] not in new]
        last = [conn for conn in connections if conn["to"] not in new]
        if (len(first) > 1 or len(last) > 1 or not any_place and not last or any(conn in last for conn in first)
                or len(connections) != len(new) - 1 + len(first) + len(last)
                or any(conn.get("output") or conn.get("replace") is True or conn.get("insert") is False for conn in connections)):
            return None
        below = {conn["from"]: conn["to"] for conn in connections}
        at = first[0]["to"] if first else next((name for name in new if name not in below.values()), None)
        line = []
        while at in new and at not in line:
            line.append(at)
            at = below.get(at)
        start = paths.get(first[0]["from"]) if first else None
        goal = paths.get(last[0]["to"]) if last else None
        if len(line) != len(new) or first and not start or last and not goal:
            return None
    types = [spec["type"] for spec in new.values()]
    look = around([], types)
    shown, end = look.get("shown"), look.get("end")
    own = ["%s/%s" % (parent.rstrip("/"), spec.get("name") or name) for name, spec in new.items()]
    if (not shown and not end or not all(look.get("takes", {}).get(name) for name in types)
            or any(path in look.get("names", ()) for path in own)):
        return None
    in_chain = start is None or start in look.get("chain", ())
    if goal and (not end or goal != end[-1] or not in_chain or start == end[0]):
        return None
    if connections and (not in_chain or not end and start == shown):
        return None
    if goal and start and not any_place:            # "after the key" was said, and the call is wired so
        return None
    before, after = (end[0], end[-1]) if end and in_chain else (shown if in_chain else start, None)
    if not before:
        return None
    ids = dict(live)
    for path in (before, after):
        if path and path not in ids:
            nodes, ids[path] = nodes + [{"id": path, "existing": True, "path": path}], path
    whole = [ids[before]] + line + ([ids[after]] if after else [])
    one, who = len(line) == 1, " and ".join(line)
    if not connections:
        why = "%s sent without a wire" % ("was" if one else "were")
    elif goal:
        why = "%s wired into the render settings without the rest of the scene" % ("was" if one else "were")
    else:
        why = "would come after the render settings" if end and start in end[1:] else "would hang beside the chain on display"
    where = "between %s and %s, where the render gets %s" % (before, after, "it" if one else "them") if after else "after %s" % before
    return nodes, [{"from": a, "to": b} for a, b in zip(whole, whole[1:])], [
        "%s %s, so %s went %s" % (who, why, "it" if one else "they", where)]


def place(nodes: Any, connections: Any, display: Any, parent: str,
          around: Callable[[List[str], List[str]], Dict[str, Any]], any_place: bool = False) -> Tuple[Any, Any, List[str]]:
    """``nodes`` and ``connections`` with the wires that were left open, and a line for each.

    ``around(targets, types)`` gives ``held``: what feeds each target that has one input and has it
    taken; ``shown``: the node on display, or None when nothing can go after it; ``takes``: whether
    each type has an input; ``chain``: the node on display and all above it; ``end``: the node before the
    render settings that end that chain, and then those, last first. Only called when something was sent without a place.
    ``any_place``: the request names no place, so a light or camera without a wire may get one."""
    try:
        new = {spec["id"]: spec for spec in nodes if not spec.get("existing")}
        live = {_path_of(spec, parent): spec["id"] for spec in nodes if spec.get("existing")}
        wires = [conn for conn in connections if isinstance(conn["from"], str) and isinstance(conn["to"], str)]
        if not new or len(wires) != len(connections) or not all(isinstance(spec["type"], str) for spec in new.values()):
            return nodes, connections, []
        into: Dict[str, List[str]] = {}
        for conn in wires:
            into.setdefault(conn["to"], []).append(conn["from"])
    except (AttributeError, KeyError, TypeError):       # an odd shape: the check after this names it
        return nodes, connections, []
    connections = _nothing_given_up(connections, new, into)
    wires = list(connections)

    # "grade -> rim" and "rim -> grade", with rim to be shown: after grade, and the way back is no wire.
    def _starts_at(name: str) -> str:
        """The live node that a single line of new nodes ends in, going up from ``name``."""
        seen = []
        while name in new and name not in seen:
            seen.append(name)
            above = into.get(name, ())
            if len(above) != 1:
                return ""
            name = above[0]
        return "" if name in new else name

    back = [conn for conn in wires if conn["from"] in new and conn["to"] not in new and conn["from"] == display
            and _starts_at(conn["from"]) == conn["to"]]
    if back:
        return nodes, [conn for conn in connections if conn not in back], [
            "%s goes after %s, so the wire back into %s was left out" % (c["from"], c["to"], c["to"]) for c in back]

    if (any_place or connections) and all(_LENS_OR_LIGHT.search(spec["type"].split("::")[0]) for spec in new.values()):
        found = _in_the_picture(nodes, connections, parent, new, live, around, any_place)
        if found:
            return found
    if not connections:
        return nodes, connections, []

    # New nodes with nothing above them, into a live node.
    loose: Dict[str, List[Tuple[Dict[str, Any], List[str]]]] = {}
    for conn in wires:
        if conn["from"] in new and conn["to"] not in new and conn.get("replace") is not True \
                and conn.get("insert") is not False:
            line = _chain(conn["from"], new, into)
            if line:
                loose.setdefault(conn["to"], []).append((conn, line))
    where = {target: path for path, target in live.items()}
    loose = {target: found for target, found in loose.items()
             if target in where and len(into[target]) == len(found)}
    used = [name for found in loose.values() for _conn, line in found for name in line]
    if not loose or len(used) != len(set(used)):
        return nodes, connections, []
    look = around([where[target] for target in loose], [new[line[0]]["type"] for found in loose.values() for _c, line in found])
    notes: List[str] = []
    for target, found in loose.items():
        holder = look.get("held", {}).get(where[target])
        if not holder or not all(look.get("takes", {}).get(new[line[0]]["type"]) for _c, line in found):
            continue
        if holder not in live:
            nodes = nodes + [{"id": holder, "existing": True, "path": holder}]
            live[holder] = holder
        gone, before = [conn for conn, _line in found], live[holder]
        connections = [conn for conn in connections if not any(conn is g for g in gone)]
        for _conn, line in found:
            connections = connections + [{"from": before, "to": line[0]}]
            before = line[-1]
        connections = connections + [{"from": before, "to": target}]
        names = [name for _c, line in found for name in line]
        notes.append("%s takes the scene from one node, and %s was that, so %s went in between; %s still feeds it"
                     % (where[target], holder, " and ".join(names), holder))
    return nodes, connections, notes


_SEEN = re.compile(r"(?:camera|light|distantlight|domelight|portallight)(?:::.*)?\Z", re.I)


def left_out(shown: Any, new: Any) -> Optional[str]:
    """What to say of new lights and cameras that the picture on display doesn't get, else None.
    ``shown`` is the node on display. Read-only; a network that can't be read says nothing."""
    try:
        if shown is None:
            return None
        chain = {shown.path()} | {node.path() for node in shown.inputAncestors()}
        out = [node.path() for node in new if _SEEN.match(node.type().name()) and node.path() not in chain]
        if not out:
            return None
        one = len(out) == 1
        return ("%s %s in the network, but the picture doesn't get %s: nothing wires %s to %s, which is on display. Wire %s in there, "
                "or say that %s not in the picture yet." % (
                    " and ".join(out), "is" if one else "are", *(["it"] * 2 if one else ["them"] * 2), shown.path(),
                    "it" if one else "them", "it is" if one else "they are"))
    except Exception:  # noqa: BLE001 -- a remark only: the build itself stands
        logger.debug("build_graph: what the picture gets was not read", exc_info=True)
        return None
