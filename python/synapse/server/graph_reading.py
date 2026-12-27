"""Read a build_graph request the way it was plainly meant, before it is checked.

One light after a named node took a local model four tries. Its calls said what they wanted:
a wire from "/stage/chair", "source" and "target" for "from" and "to", the lists as JSON text,
"rectlight" for a light that is a rectangle. Each was refused, and each refusal cost a round.

``read`` turns those into the form the build takes. It adds nothing the call didn't name: a node
it brings in is a live one, for wiring only. What can be read two ways stays as it was sent, so
the check after it still refuses that. Pure Python: ``live`` answers what is in the network.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Tuple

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


def _path_of(spec: Dict[str, Any], parent: str) -> str:
    path = spec.get("path")
    return path if isinstance(path, str) and path else "%s/%s" % (parent.rstrip("/"), spec.get("name") or spec["id"])


def read(nodes: Any, connections: Any, display: Any, parent: str,
         live: Callable[[List[str]], Dict[str, bool]]) -> Tuple[Any, Any, Any, List[str]]:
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
    ends = [conn.get(end) for conn in connections if isinstance(conn, dict) for end in ("from", "to")]
    missing = [ref for ref in dict.fromkeys(e for e in ends if isinstance(e, str) and e) if ref not in ids]
    # A node with no type and no values, that is there already: it is listed to be wired.
    bare = [spec for spec in nodes if not spec.get("type") and not spec.get("parms") and "existing" not in spec]
    asked = list(dict.fromkeys(missing + [_path_of(spec, parent) for spec in bare]))
    there = live(asked) if asked else {}
    nodes = [dict(spec, existing=True, path=_path_of(spec, parent)) if spec in bare and there.get(_path_of(spec, parent))
             else spec for spec in nodes]
    for ref in missing:
        if there.get(ref):
            nodes.append({"id": ref, "existing": True, "path" if ref.startswith("/") else "name": ref})
    return nodes, connections, listed(display), notes
