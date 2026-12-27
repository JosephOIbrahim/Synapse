"""Read a build_graph request the way it was plainly meant, before it is checked.

One light after a named node took a local model four tries. Its calls said what they wanted:
a wire from "/stage/chair", "source" and "target" for "from" and "to", the lists as JSON text,
"rectlight" for a light that is a rectangle. Each was refused, and each refusal cost a round.

``read`` turns those into the form the build takes. A node it brings in is a live one, for wiring
only. What can be read two ways stays as it was sent, so the check after it still refuses that.

``place`` then wires what was sent without a place. A new light with nothing above it, wired into
a node whose only input is taken, goes into that wire; a lone new node goes after the one that is
shown. No wire of the artist's is lost by either, and each says what it did.

Pure Python: ``live`` and ``around`` answer what is in the network.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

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
                nodes[at] = dict(spec, type=kind)
                notes.append("Node '%s' was sent without a type, so it was read as a %s" % (spec["id"], kind))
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


def place(nodes: Any, connections: Any, display: Any, parent: str,
          around: Callable[[List[str], List[str]], Dict[str, Any]], any_place: bool = False) -> Tuple[Any, Any, List[str]]:
    """``nodes`` and ``connections`` with the wires that were left open, and a line for each.

    ``around(targets, types)`` gives ``held``: what feeds each target that has one input and has it
    taken; ``shown``: the node on display, or None when nothing can go after it; ``takes``: whether
    each type has an input. Only called when something was sent without a place.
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

    if not connections:
        if not any_place or not all(_LENS_OR_LIGHT.search(spec["type"].split("::")[0]) for spec in new.values()):
            return nodes, connections, []
        types = [spec["type"] for spec in new.values()]
        look = around([], types)
        shown = look.get("shown")
        own = ["%s/%s" % (parent.rstrip("/"), spec.get("name") or only) for only, spec in new.items()]
        after = next(iter(live)) if len(live) == 1 else shown
        if (not after or not shown or not all(look.get("takes", {}).get(name) for name in types)
                or any(path in look.get("names", ()) for path in own)):
            return nodes, connections, []
        if after not in live:
            nodes = nodes + [{"id": after, "existing": True, "path": after}]
        line = [live.get(after, after)] + list(new)
        return nodes, [{"from": before, "to": this} for before, this in zip(line, line[1:])], [
            "%s sent without a wire, so %s went after %s"
            % (" and ".join(new) + (" was" if len(new) == 1 else " were"), "it" if len(new) == 1 else "they", after)]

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
        notes.append("%s has one input, and %s was in it, so %s went in between; %s still feeds it"
                     % (where[target], holder, " and ".join(names), holder))
    return nodes, connections, notes
