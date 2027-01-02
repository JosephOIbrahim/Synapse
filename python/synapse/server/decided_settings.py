"""What the saved decisions give a value for, and how each of those settings is in the scene now.

Runs on Houdini's main thread. It reads stored values, cooks nothing and writes nothing. A decision is
followed to its node by the note that was left on it (decided_nodes). A node that only has the same path
is not taken for the decided one: ``found`` says "path" there.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional

from . import decided_nodes
from .decision_guard import _SETTINGS, _plain, _types

logger = logging.getLogger(__name__)

#: The setting that works together with another one, and is shown to stay as it is.
_BESIDE = {"exposure": ("intensity", "light_intensity"), "intensity": ("exposure", "light_exposure")}


def _home(key: str) -> str:
    """The kind of node that has this setting, for one that isn't there to be asked."""
    from ..prompts.decision_uses import _HOME
    return next((kind for kind in ("camera", "light") if key in _HOME[kind]), "")


def _ask(thing: Any, method: str, default: Any = None) -> Any:
    try:
        return getattr(thing, method)()
    except Exception:  # noqa: BLE001 -- a stand-in, or a node that can't say
        logger.debug("%s was not read", method, exc_info=True)
        return default


def key_of(parm: str) -> str:
    """"xn__inputsexposure_vya" is "exposure", "focalLength" is "focal length", "" for one without such a name."""
    name = _plain(parm)
    return next((key for key, _words, names, _home in _SETTINGS if name in names), "width" if name in ("resx",) else "")


def _kind(node) -> str:
    kind = _types(node)
    return "light" if "light" in kind or kind == "karmaskydome" else "camera" if kind.startswith("cam") or "camera" in kind else ""


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _why_not(node, parm) -> str:
    """What keeps one typed value from holding on this setting, or ""."""
    if _ask(node, "isInsideLockedHDA", False):
        return "it sits inside a locked asset"
    if _ask(parm, "isLocked", False) is True:
        return "the setting is locked"
    if _ask(parm, "keyframes", ()):
        return "the setting is animated or comes from an expression"
    name = parm.name()
    stem = name.rsplit("_", 1)[0] if name.startswith("xn__") else name
    control = next((p for p in _ask(node, "parms", ()) if p.name().startswith(stem + "_control")), None)
    if control is not None and _ask(control, "evalAsString", "set") not in ("set", "setexisting"):
        return "the setting is switched off on the node"
    return ""


def _beside(node, key: str) -> Optional[Dict[str, Any]]:
    """The other half of a light's level."""
    for parm in _ask(node, "parms", ()) if key in _BESIDE else ():
        if "_control" not in parm.name() and _plain(parm.name()) in _BESIDE[key]:
            value = _ask(parm, "eval")
            return {"key": key_of(parm.name()), "parm": parm.name(), "value": value} if _number(value) else None
    return None


def _take(hou) -> str:
    try:
        return hou.takes.currentTake().name()
    except Exception:  # noqa: BLE001
        logger.debug("the take was not read", exc_info=True)
        return ""


def _holders(hou, marked: List[tuple], path: str) -> tuple:
    """(the nodes that carry the note of this path, "note"), (the node at the path, "path") or ((), "")."""
    noted = [node for node, names in marked if path in names]
    if noted:
        return noted, "note"
    there = hou.node(path)
    return ([there], "path") if there is not None else ([], "")


def _marked(hou, nodes) -> List[tuple]:
    """(node, the paths a decision knows it by), for the nodes that carry a note of their own."""
    out = []
    for node in nodes:
        if _ask(node, "sessionId") is None or not decided_nodes._names(node):
            continue
        own = decided_nodes._names(node)
        out.append((node, [n for n in decided_nodes.names(hou, node) if n in own]))
    return out


def read(hou, decisions: List[Dict[str, Any]], doubted: Callable[[Dict, str], bool]) -> Dict[str, Any]:
    """``decisions``: the standing ones, newest first, as the decision list has them."""
    from ..panel.prompt_world import _nodes
    listed = _nodes(hou)[0]
    marked, take, hip = _marked(hou, listed), _take(hou), _ask(hou.hipFile, "path", "")
    rows, things = [], {}
    for d in decisions:
        if d.get("typed") is not True:
            continue
        for t in d.get("guards") or ():
            name = t.get("parm")
            if not name or not (_number(t.get("value")) or _number(t.get("low")) or _number(t.get("high"))):
                continue
            nodes, found = _holders(hou, marked, t["node"])
            base = {"id": d["id"], "decision": d["decision"], "why": d.get("reasoning") or "", "date": d.get("date") or "",
                    "by": d.get("decided_by") or "", "scope": d.get("scope") or "", "file": d.get("file") or "", "decided_at": t["node"], "key": key_of(name) or _plain(name),
                    "take": take, "hip": hip, **{k: t[k] for k in ("value", "low", "high") if k in t}}
            if not nodes:
                leaf = t["node"].rsplit("/", 1)[-1]
                rows.append({**base, "found": "", "node": t["node"], "name": leaf, "parm": name, "kind": _home(base["key"]), "session": None, "now": None, "beside": None, "stop": "", "doubt": False})
                things.setdefault(t["node"], {"name": leaf, "path": t["node"]})
                continue
            for node in nodes:
                real = decided_nodes.real_parm(node, name)
                parm = node.parm(real) if isinstance(real, str) else None
                now = None if parm is None else _ask(parm, "eval")
                rows.append({**base, "found": found, "node": node.path(), "name": node.name(), "parm": real, "kind": _kind(node), "session": node.sessionId(),
                             "now": now if _number(now) else None, "beside": _beside(node, base["key"]),
                             "stop": "the setting isn't there any more" if parm is None else "its value can't be read as a number" if not _number(now) else _why_not(node, parm),
                             "doubt": doubted(d, node.path())})
                things[node.path()] = {"name": node.name(), "path": node.path(), "kind": _kind(node)}
    for node in listed:
        kind = _kind(node)
        if kind and node.path() not in things:
            things[node.path()] = {"name": node.name(), "path": node.path(), "kind": kind}
    words = [d["decision"] for d in decisions if d.get("typed") is True and not d.get("guards")]
    return {"rows": rows, "things": list(things.values()), "words": words}


def about(hou, rows: List[Dict[str, Any]], unsaid: Callable[[str], bool]) -> Dict[str, str]:
    """{id: which setting a typed decision is about}, for a model that is given the artist's sentence, or "".

    "The key stays at 5.5" names no setting. The artist said which one it is when SYNAPSE asked, and
    without that answer a model wrote the number of an Exposure into the Intensity. ``unsaid``: whether
    these words leave it open which setting their number is for. What the model saved itself was
    confirmed by nobody, and where two decisions aren't settled neither value is to be used."""
    from ..panel.prompt_world import _nodes
    marked = [] if hou is None else _marked(hou, _nodes(hou)[0])
    decided = set()                                     # by the place that was saved and by the node that it is now: one light may have been renamed between two decisions
    for t in (t for d in rows if d.get("typed") is True for t in d.get("guards") or () if isinstance(t, dict) and t.get("node")):
        held = [] if hou is None else _holders(hou, marked, t["node"])[0]
        decided.update((place, key_of(str(t.get("parm") or ""))) for place in (t["node"], *(node.path() for node in held)))
    return {d["id"]: "" if d.get("typed") is not True or d.get("unsettled") else _about(hou, marked, d, unsaid, decided) for d in rows}


def _about(hou, marked: List[tuple], row: Dict[str, Any], unsaid: Callable[[str], bool], decided: set) -> str:
    guards = [t for t in row.get("guards") or () if isinstance(t, dict) and t.get("node")]
    if not guards:
        return ("The artist hasn't said which setting its number is for. Ask, and set nothing from it."
                if unsaid(row.get("decision") or "") else "")
    from ..panel.decision_action import _settings
    out, left, other_node = [], [], []
    for path, name, value, those in _settings(guards)[:_TOLD]:
        held, found = ([], "") if hou is None else _holders(hou, marked, path)
        nodes = [node.path() for node in held]
        if found == "path":
            other_node.append(path)
        where = " and ".join(nodes[:3]) or path + " (not in this scene now)"
        if not name:
            out.append("everything on %s" % where)
            continue
        key = key_of(str(those[0].get("parm") or "")) or name.replace("_", " ")
        out.append("the %s of %s, %s" % (key, where, value))
        for other in _BESIDE.get(key, ())[:1]:
            if not any((place, other) in decided for place in (path, *nodes)):        # another decision may be about that one
                left.append("the %s of %s" % (other, where))
    more = len(_settings(guards)) - _TOLD
    unsure = (" %s carries no mark of that decision, so it may be another node that has the name now. Ask before you set it." % " and ".join(dict.fromkeys(other_node))
              if other_node else "")
    return "It is about %s%s.%s%s" % (
        "; ".join(out), "; and %d more" % more if more > 0 else "",
        " It says nothing about %s: leave that as it is, unless the artist asks for it." % " or ".join(left) if left else "", unsure)


_TOLD = 4       # settings of one decision that are named
