"""Finds the nodes a saved decision is about after they were renamed or rewired.

A decision records node paths. When one is saved, each of its nodes also gets a
small note in its user data holding the path it was recorded under. The note
travels with the node: through a rename, a rename of the network above it, a
save and a load. So an edit to ``/stage/hero`` can be matched with a decision
that was about ``/stage/key``.

A wire that already exists is compared too. :func:`resolve` turns "connect B to
the merge's first input" into what it takes away: every node that fed the merge
through that input and no longer would. Inserting a node into a wire takes
nothing away.

Runs on Houdini's main thread. Only :func:`mark` writes.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, Iterable, List

from . import wiring

logger = logging.getLogger(__name__)

KEY = "synapse_decided_as"
#: Nodes looked at below a deleted network, and above a replaced wire.
_WALK = 2000


def _note(node) -> Dict[str, Any]:
    raw = node.userData(KEY)
    try:
        note = json.loads(raw) if isinstance(raw, str) and raw else {}
    except ValueError:
        note = {}
    return note if isinstance(note, dict) else {}


def _names(node) -> List[str]:
    names = _note(node).get("names")
    return [n for n in names if isinstance(n, str)] if isinstance(names, list) else []


def _is_copy(hou, node) -> bool:
    """The node the note was written on is still here, and it isn't this one. Session
    ids are new after a load; then the paths alone decide, in :func:`names`."""
    first = _note(node).get("session")
    if not isinstance(first, int) or first == node.sessionId():
        return False
    owner = hou.nodeBySessionId(first)
    return owner is not None and _note(owner).get("session") == first


def names(hou, node) -> List[str]:
    """The node's path, then every path a decision may know it by. A copy of a
    decided node carries the note as well; it isn't the decided node while the
    original is still in place."""
    path = node.path()
    out = [path]
    for name in [] if _is_copy(hou, node) else _names(node):
        holder = hou.node(name) if name != path else None
        if name not in out and (holder is None or name not in _names(holder)):
            out.append(name)
    return out


def _is_wire(target) -> bool:
    """A decision about a wire. Its value is the node that feeds it, which can be renamed too."""
    return str(target.get("parm") or "").startswith("input ")


def mark(hou, targets: Iterable[Dict[str, Any]]) -> None:
    """Leave the note on the nodes of a new decision. Adds no step to the undo list."""
    from .main_thread import quiet_history
    ends = [p for t in targets for p in (t.get("node"), t.get("value") if _is_wire(t) else None)]
    for path in dict.fromkeys(p for p in ends if isinstance(p, str)):
        try:
            node = hou.node(path)
            if node is None:
                continue
            known = [] if _is_copy(hou, node) else _names(node)
            if path in known and _note(node).get("session") == node.sessionId():
                continue
            with quiet_history(hou):
                node.setUserData(KEY, json.dumps({"session": node.sessionId(), "names": known + [path] * (path not in known)}))
        except Exception as exc:  # noqa: BLE001 -- the decision itself is saved
            logger.warning("%s can't be followed through a rename: %s", path, exc)


def marked(hou) -> Dict[int, Any]:
    """{session id: node} of every node that carries a note."""
    return {n.sessionId(): n for n in hou.node("/").allSubChildren(True, False) if n.userData(KEY) is not None}


def release(hou, known) -> Dict[str, str]:
    """Take the notes off nodes that aren't in ``known``: a merge brought them in, and a decision of
    this scene is not about them. Returns {path a decision has there: path here}."""
    from .main_thread import quiet_history
    moved: Dict[str, str] = {}
    for session, node in marked(hou).items():
        if session in known:
            continue
        moved.update(dict.fromkeys(_names(node), node.path()))
        with quiet_history(hou):
            node.destroyUserData(KEY)
    return moved


def real_parm(node, name: Any) -> Any:
    """The parameter a write of ``name`` lands on: "exposure" is written into the light's
    encoded one, so a decision about that one is about this name too."""
    if not isinstance(name, str) or node.parm(name) is not None or node.parmTuple(name) is not None:
        return name
    from ..core.aliases import USD_PARM_ALIASES
    from .handler_helpers import _repair_parm_name
    known = USD_PARM_ALIASES.get(name.lower())
    if known and (node.parm(known) is not None or node.parmTuple(known) is not None):
        return known
    return _repair_parm_name(node, name) or name


def _with_todays(node, edit: Dict[str, Any]) -> Dict[str, Any]:
    """The edit with ``was``, today's value, for a light's Intensity: written again, it changes nothing."""
    parm = node.parm(edit["parm"]) if "intensity" in str(edit.get("parm") or "").lower() else None
    if parm is None:
        return edit
    try:
        return {**edit, "was": parm.evalAsString() if "control" in edit["parm"] else parm.eval()}
    except Exception:  # noqa: BLE001 -- then it counts as a change
        logger.debug("today's value of %s was not read", edit["parm"], exc_info=True)
        return edit


def _above(node, skip_input=None) -> Dict[str, Any]:
    """{path: node} for everything that feeds ``node``, nearest first."""
    found: Dict[str, Any] = {}
    todo = [n for i, n in enumerate(node.inputs() or ()) if n is not None and i != skip_input]
    while todo and len(found) < _WALK:
        here = todo.pop(0)
        if here.path() not in found:
            found[here.path()] = here
            todo.extend(n for n in here.inputs() or () if n is not None)
    return found


def _rewired(hou, edit) -> List[Dict[str, Any]]:
    target, new = hou.node(edit["node"]), str(edit.get("source") or "")
    feeds = [n for n in map(hou.node, edit.get("feeds") or [new]) if n is not None]
    if target is None or (not feeds and "feeds" not in edit):
        return []
    index = wiring.input_index(target, edit.get("input", 0))
    inputs = list(target.inputs() or ())
    before = inputs[index] if index < len(inputs) else None
    if before is None or before.path() == new:
        return []
    kept = {new, *_above(target, skip_input=index)}
    for node in feeds:
        kept.update((node.path(), *_above(node)))
    gone = {before.path(): before, **_above(before)}
    source = hou.node(new)
    wire = {"op": "rewire", "on": target.path(), "value": new}
    return [{**wire, "node": target.path(), "names": names(hou, target), "parm": "input %d" % index,
             "values": names(hou, source) if source is not None else [new]}] + [
        {**wire, "node": path, "names": names(hou, node)} for path, node in gone.items() if path not in kept]


def _on_prim(hou, edit) -> List[Dict[str, Any]]:
    """The same value on the nodes in /stage that make this prim. An override further down
    the network changes what renders as much as the node's own parameter does."""
    from ..panel.prompt_world import _nodes
    said = str(edit.get("parm") or "").rsplit(":", 1)[-1]
    out = []
    for node in _nodes(hou)[0]:
        where = node.parm("primpath") if node.path().startswith("/stage/") else None
        if where is None or where.evalAsString() not in (edit["prim"], "/$OS") or (
                where.evalAsString() == "/$OS" and edit["prim"] != "/" + node.name()):
            continue
        name = real_parm(node, said)
        if node.parm(name) is not None or node.parmTuple(name) is not None:
            out.append(_with_todays(node, {"op": "set_parm", "node": node.path(), "parm": name, "value": edit.get("value"), "names": names(hou, node)}))
    return out


def resolve(hou, edits: Any) -> List[Dict[str, Any]]:
    """The same edits, each with every name a decision may know its node by."""
    out: List[Dict[str, Any]] = []
    for edit in edits if isinstance(edits, (list, tuple)) else ():
        if not isinstance(edit, dict) or not isinstance(edit.get("node"), str):
            continue
        try:
            if edit.get("prim"):
                out.extend(_on_prim(hou, edit))
                continue
            if edit.get("op") == "rewire":
                out.extend(_rewired(hou, edit))
                continue
            node = hou.node(edit["node"])
            if node is not None:
                edit = {**edit, "names": names(hou, node)}
                if edit.get("op") == "set_parm":
                    edit["parm"] = real_parm(node, edit.get("parm"))
                    edit = _with_todays(node, edit)
                if edit.get("op") == "delete" and node.isNetwork():
                    inside = node.allSubChildren(recurse_in_locked_nodes=False)[:_WALK]
                    edit["names"] += [name for child in inside if _names(child) for name in names(hou, child)[1:]]
            elif edit.get("op") == "set_parm":
                edit = {**edit, "gone": True}       # a graph that makes the light anew
        except Exception as exc:  # noqa: BLE001 -- a node that can't be read is checked by its path
            logger.warning("%s was checked by its path only: %s", edit["node"], exc)
        if edit.get("op") != "rewire":
            out.append(edit)
    return out
